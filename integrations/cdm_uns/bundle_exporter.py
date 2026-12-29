"""VSMTool 只读导出为 CDM_UNS 标准 `AnchorBundle`（sc-cdm-core >= 0.3.0）。

覆盖：
- 模式 A/C/D 数据出口：站点、制造角色、工序定义、物料主档、局部 BOM、
  支持并行/合流拓扑的 BOP 工艺路线、班次日历（支持 `24:00`）与需求订单；
- 外挂视图隔离：`vsm_canvas`、`planning_scenario`（剥离计划产量与周期单位）、
  `vsm4_info`、`field_evidence` 与未批准 `assumptions`；
- 严格来源映射（`map_external_origin`）与生产/非生产隔离；
- `ExternalIdMap` 双向验真、`sc-cdm-canonical-json/v1` 分视图哈希回执与离线全量验签。
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from sc_cdm_core import (
    ANCHOR_BUNDLE_VERSION,
    ExternalIdLookup,
    build_hash_receipt,
    canonicalize_anchors,
    map_external_origin,
    verify_anchor_bundle_local,
)

DEFAULT_SOURCE_SYSTEM = "VSMTool"
KNOWN_VSM_ORIGINS = frozenset({"system_export", "stopwatch", "estimate"})


class VsmCdmExportError(Exception):
    """VSMTool 导出 `AnchorBundle` 失败异常。"""

    def __init__(self, code: str, message: str, *, details: Any = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = details


def _slug(value: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")
    return cleaned or fallback


def _to_rfc3339(raw: Any) -> str:
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if "T" not in text and " " in text:
            text = text.split(".")[0].replace(" ", "T")
        if text.endswith(("Z", "z")) or re.search(r"[+-]\d{2}:\d{2}$", text):
            return text
        return f"{text}+08:00"
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _hhmm(hour: float, *, allow_24: bool = False) -> str:
    if allow_24 and abs(hour - 24.0) < 1e-9:
        return "24:00"
    total_minutes = int(round(float(hour) * 60))
    total_minutes = max(0, min(total_minutes, 23 * 60 + 59))
    return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def _infer_material_class(
    display_name: str,
    *,
    is_finished: bool,
    incoming_from_supplier: set[str],
    consumed_as_assembly_input: set[str],
) -> str:
    if is_finished:
        return "finished_good"
    if display_name in incoming_from_supplier:
        return "raw_material"
    if display_name in consumed_as_assembly_input:
        return "wip"
    return "wip"


def _toposort_process_nodes(
    process_ids: list[str],
    edges: list[dict[str, Any]],
    nodes_by_id: dict[str, dict[str, Any]],
) -> tuple[list[str], dict[str, list[str]]]:
    """根据 `push`/`pull` 有向边（自动穿透中间库存节点）推导工序 DAG 拓扑。"""
    proc_set = set(process_ids)
    adj: dict[str, list[str]] = {}
    for edge in edges:
        flow_kind = (edge.get("data") or {}).get("flowKind")
        if flow_kind not in ("push", "pull"):
            continue
        src, tgt = edge.get("source"), edge.get("target")
        if isinstance(src, str) and isinstance(tgt, str):
            adj.setdefault(src, []).append(tgt)

    preds_by_proc: dict[str, list[str]] = {pid: [] for pid in process_ids}
    for src_proc in process_ids:
        visited: set[str] = set()
        queue: deque[str] = deque(adj.get(src_proc, []))
        while queue:
            cur = queue.popleft()
            if cur in visited or cur == src_proc:
                continue
            visited.add(cur)
            if cur in proc_set:
                if src_proc not in preds_by_proc[cur]:
                    preds_by_proc[cur].append(src_proc)
                continue
            cur_type = (nodes_by_id.get(cur) or {}).get("type")
            if cur_type == "inventory":
                for nxt in adj.get(cur, []):
                    if nxt not in visited:
                        queue.append(nxt)

    # Kahn 拓扑排序，保持节点原始顺序的确定性 tie-break
    order_index = {pid: idx for idx, pid in enumerate(process_ids)}
    indegree = {pid: len(preds_by_proc[pid]) for pid in process_ids}
    ready = sorted([pid for pid in process_ids if indegree[pid] == 0], key=lambda pid: order_index[pid])
    succs: dict[str, list[str]] = {pid: [] for pid in process_ids}
    for pid, preds in preds_by_proc.items():
        for p in preds:
            succs[p].append(pid)

    ordered: list[str] = []
    while ready:
        cur = ready.pop(0)
        ordered.append(cur)
        for nxt in sorted(succs[cur], key=lambda pid: order_index[pid]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=lambda pid: order_index[pid])

    # 如有环或孤立节点，按原始顺序补齐
    for pid in process_ids:
        if pid not in ordered:
            ordered.append(pid)
    return ordered, preds_by_proc


def _estimate_planned_volumes(
    *,
    main_demand_qty: float,
    finished_mat_id: str,
    materials_by_id: dict[str, dict[str, Any]],
    bom_components: list[dict[str, Any]],
    nodes_by_id: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    mat_id_by_name: dict[str, str],
) -> dict[str, float]:
    """按需求量 × BOM 系数及工艺邻接边推导各物料日计划量（仅写入 planning_scenario）。"""
    volumes: dict[str, float] = {finished_mat_id: float(main_demand_qty)}
    for comp in bom_components:
        cid = comp["componentMaterialRef"]["id"]
        volumes[cid] = float(main_demand_qty) * float(comp["qtyPerParent"])

    # 沿上游边反向传播 1:1 物料需求量
    changed = True
    while changed:
        changed = False
        for edge in edges:
            ed = edge.get("data") or {}
            if ed.get("flowKind") not in ("push", "pull", "transport"):
                continue
            src_name = (nodes_by_id.get(edge.get("source", "")) or {}).get("data", {}).get("productName", "")
            tgt_name = (nodes_by_id.get(edge.get("target", "")) or {}).get("data", {}).get("productName", "")
            src_mid = mat_id_by_name.get(src_name)
            tgt_mid = mat_id_by_name.get(tgt_name)
            if src_mid and tgt_mid and src_mid != tgt_mid:
                if src_mid not in volumes and tgt_mid in volumes:
                    mult = float(ed.get("bomMultiplier") or 1.0)
                    volumes[src_mid] = volumes[tgt_mid] * mult
                    changed = True
                elif tgt_mid not in volumes and src_mid in volumes:
                    mult = float(ed.get("bomMultiplier") or 1.0)
                    if mult > 0:
                        volumes[tgt_mid] = volumes[src_mid] / mult
                        changed = True

    for mid in materials_by_id:
        volumes.setdefault(mid, float(main_demand_qty))
    return volumes


def export_vsm_snapshot_to_bundle(
    snapshot: dict[str, Any],
    *,
    revision: str = "rev-001",
    connector_approved: bool = False,
    allow_non_production: bool = False,
    as_of: str | None = None,
    scenario_name: str = "vsm-baseline",
) -> dict[str, Any]:
    """将 VSMTool 内存快照字典导出为经过离线全量验签的 `AnchorBundle`。"""
    if not isinstance(snapshot, dict):
        raise VsmCdmExportError("E_VSM_SNAPSHOT_INVALID", "snapshot 必须是字典")
    project = snapshot.get("project") or {}
    alternative = snapshot.get("alternative") or {}
    graph = snapshot.get("graph") or {}
    nodes: list[dict[str, Any]] = list(graph.get("nodes") or [])
    edges: list[dict[str, Any]] = list(graph.get("edges") or [])
    products: list[dict[str, Any]] = list(snapshot.get("products") or [])
    shift_calendars: list[dict[str, Any]] = list(snapshot.get("shiftCalendars") or [])
    vsm4_model: dict[str, Any] | None = snapshot.get("informationFlowModel")
    field_evidences: list[dict[str, Any]] = list(snapshot.get("fieldEvidences") or [])

    if not nodes:
        raise VsmCdmExportError("E_VSM_SNAPSHOT_EMPTY", "VSM 方案不含任何节点，无法导出主锚点")

    project_id = str(project.get("id") or "project-default")
    project_name = str(project.get("name") or "VSM 项目")
    alt_id = str(alternative.get("id") or "alt-default")
    project_time = _to_rfc3339(project.get("updated_at") or alternative.get("updated_at"))
    resolved_as_of = _to_rfc3339(as_of or project_time)
    nodes_by_id: dict[str, dict[str, Any]] = {str(n["id"]): n for n in nodes if "id" in n}

    def origin_for(node_data: dict[str, Any]) -> tuple[str, str]:
        raw = node_data.get("dataSource")
        marker = str(raw) if raw in KNOWN_VSM_ORIGINS else "system_export"
        return map_external_origin(
            "vsmtool", marker, connector_approved=connector_approved
        )

    default_origin, default_authority = map_external_origin(
        "vsmtool", "system_export", connector_approved=connector_approved
    )

    external_id_maps: list[dict[str, Any]] = []

    def register_map(
        external_id: str,
        external_version: str,
        mapping_ref: str,
        target_ref: dict[str, str],
    ) -> None:
        external_id_maps.append(
            {
                "externalSystem": DEFAULT_SOURCE_SYSTEM,
                "externalId": str(external_id),
                "externalVersion": str(external_version),
                "mappingRef": str(mapping_ref),
                "targetRef": dict(target_ref),
                "status": "ACTIVE",
            }
        )

    def base_entity(
        kind: str,
        ident: str,
        source_record_id: str,
        external_version: str,
        mapping_ref: str,
        *,
        data_origin: str,
        authority_status: str,
        standard_entity: str,
        mapping_type: str = "profile_subset",
    ) -> dict[str, Any]:
        return {
            "kind": kind,
            "id": ident,
            "revision": revision,
            "externalVersion": external_version,
            "mappingRef": mapping_ref,
            "dataOrigin": data_origin,
            "authorityStatus": authority_status,
            "temporalGroup": "historical_current_state",
            "sourceSystem": DEFAULT_SOURCE_SYSTEM,
            "sourceRecordId": source_record_id,
            "occurredAt": project_time,
            "receivedAt": project_time,
            "recordedAt": project_time,
            "standardMapping": {
                "sourceStandard": "VSMTool VSM / ISA-95",
                "standardEntity": standard_entity,
                "mappingType": mapping_type,
            },
        }

    # --- 1) Site（主工厂 + 供应商 + 客户） ---
    sites: list[dict[str, Any]] = []
    plant_site_id = f"site-{_slug(project_id)[:18]}-plant" if not project_id.startswith("site-") else project_id
    plant_site_id = "site-plant"
    site_id_by_node: dict[str, str] = {}

    plant_obj = base_entity(
        "Site",
        plant_site_id,
        f"vsmtool:sqlite/projects/{project_id}",
        project_id,
        f"vsmtool:sqlite/projects/{project_id}",
        data_origin=default_origin,
        authority_status=default_authority,
        standard_entity="Site / EnterpriseHierarchy",
    )
    plant_obj.update(
        {
            "siteCode": f"VSM-{_slug(project_id)[:12].upper()}-PLANT",
            "displayName": project_name,
            "siteType": "FACTORY",
        }
    )
    sites.append(plant_obj)
    register_map(
        f"project:{project_id}",
        project_id,
        f"vsmtool:sqlite/projects/{project_id}",
        {"kind": "Site", "id": plant_site_id, "revision": revision},
    )

    customer_site_id: str | None = None
    for n in nodes:
        ntype = n.get("type")
        nid = str(n["id"])
        nd = n.get("data") or {}
        if ntype in ("supplier", "customer"):
            sid = f"site-{_slug(nid)}"
            site_id_by_node[nid] = sid
            d_origin, auth = origin_for(nd)
            s_obj = base_entity(
                "Site",
                sid,
                f"vsmtool:graph/nodes/{nid}",
                nid,
                f"vsmtool:alternative/{alt_id}#node/{nid}",
                data_origin=d_origin,
                authority_status=auth,
                standard_entity="Site / EnterpriseHierarchy",
            )
            s_obj.update(
                {
                    "siteCode": _slug(nid).upper(),
                    "displayName": str(nd.get("label") or nid),
                    "siteType": "SUPPLIER" if ntype == "supplier" else "CUSTOMER",
                }
            )
            sites.append(s_obj)
            register_map(
                f"node:{nid}",
                alt_id,
                f"vsmtool:alternative/{alt_id}#node/{nid}",
                {"kind": "Site", "id": sid, "revision": revision},
            )
            if ntype == "customer" and customer_site_id is None:
                customer_site_id = sid
        elif ntype == "control_center":
            site_id_by_node[nid] = plant_site_id

    if customer_site_id is None:
        customer_site_id = plant_site_id

    # --- 2) ManufacturingRole & OperationDefinition ---
    roles: list[dict[str, Any]] = []
    operations: list[dict[str, Any]] = []
    role_id_by_node: dict[str, str] = {}
    op_id_by_node: dict[str, str] = {}
    process_node_ids: list[str] = []

    enterprise_slug = f"vsm-{_slug(project_id)[:12]}"
    for n in nodes:
        ntype = n.get("type")
        if ntype not in ("process", "assembly_process", "inventory"):
            continue
        nid = str(n["id"])
        nd = n.get("data") or {}
        d_origin, auth = origin_for(nd)
        r_slug = _slug(nid)
        rid = f"role-{r_slug}"
        role_id_by_node[nid] = rid
        role_obj = base_entity(
            "ManufacturingRole",
            rid,
            f"vsmtool:graph/nodes/{nid}",
            nid,
            f"vsmtool:alternative/{alt_id}#node/{nid}",
            data_origin=d_origin,
            authority_status=auth,
            standard_entity="ManufacturingRole / WorkCenter",
            mapping_type="enterprise_extension",
        )
        role_obj.update(
            {
                "roleCode": r_slug,
                "displayName": str(nd.get("label") or nid),
                "hierarchyScope": {
                    "enterprise": enterprise_slug,
                    "site": "plant-main",
                    "area": "production-line",
                },
            }
        )
        roles.append(role_obj)
        register_map(
            f"role:{nid}",
            alt_id,
            f"vsmtool:alternative/{alt_id}#node/{nid}",
            {"kind": "ManufacturingRole", "id": rid, "revision": revision},
        )

        if ntype in ("process", "assembly_process"):
            process_node_ids.append(nid)
            op_id = f"op-{r_slug}"
            op_id_by_node[nid] = op_id
            op_obj = base_entity(
                "OperationDefinition",
                op_id,
                f"vsmtool:graph/nodes/{nid}",
                nid,
                f"vsmtool:alternative/{alt_id}#node/{nid}",
                data_origin=d_origin,
                authority_status=auth,
                standard_entity="OperationDefinition / ProcessSegment",
                mapping_type="enterprise_extension",
            )
            op_obj.update(
                {
                    "operationCode": f"OP-{r_slug.upper()}",
                    "operationName": str(nd.get("label") or nid),
                }
            )
            if nd.get("cycleTimeSec") is not None:
                op_obj["standardCycleTimeSec"] = float(nd["cycleTimeSec"])
            if nd.get("changeoverTimeSec") is not None:
                op_obj["standardChangeoverSec"] = float(nd["changeoverTimeSec"])
            if nd.get("yieldPct") is not None:
                op_obj["standardYieldRate"] = max(0.0, min(1.0, float(nd["yieldPct"]) / 100.0))
            operations.append(op_obj)
            register_map(
                f"op:{nid}",
                alt_id,
                f"vsmtool:alternative/{alt_id}#node/{nid}",
                {"kind": "OperationDefinition", "id": op_id, "revision": revision},
            )

    # --- 3) MaterialDefinition（严禁包含 plannedVolumePerPeriod / periodUnit） ---
    supplier_node_ids = {str(n["id"]) for n in nodes if n.get("type") == "supplier"}
    incoming_from_supplier: set[str] = set()
    consumed_as_assembly_input: set[str] = set()
    for e in edges:
        src = str(e.get("source") or "")
        tgt = str(e.get("target") or "")
        ed = e.get("data") or {}
        tgt_pn = str((nodes_by_id.get(tgt) or {}).get("data", {}).get("productName") or "").strip()
        src_pn = str((nodes_by_id.get(src) or {}).get("data", {}).get("productName") or "").strip()
        if src in supplier_node_ids and tgt_pn:
            incoming_from_supplier.add(tgt_pn)
        if ed.get("bomMultiplier") is not None and src_pn:
            consumed_as_assembly_input.add(src_pn)

    primary_product = products[0] if products else {
        "id": f"prod-{_slug(project_id)}",
        "name": project_name,
        "sku_code": f"SKU-{_slug(project_id)[:10].upper()}",
        "daily_demand": float(alternative.get("customer_demand_per_day") or project.get("customer_demand_per_day") or 100.0),
        "mix_ratio": 1.0,
    }
    sku_code = str(primary_product.get("sku_code") or _slug(str(primary_product.get("name") or "product")).upper())
    finished_display = str(primary_product.get("name") or sku_code)
    finished_mat_id = f"mat-{_slug(sku_code)}"

    materials_by_id: dict[str, dict[str, Any]] = {}
    mat_id_by_name: dict[str, str] = {}

    fin_obj = base_entity(
        "MaterialDefinition",
        finished_mat_id,
        f"vsmtool:sqlite/products/{primary_product.get('id', finished_mat_id)}",
        str(primary_product.get("id", finished_mat_id)),
        f"vsmtool:sqlite/products/{primary_product.get('id', finished_mat_id)}",
        data_origin=default_origin,
        authority_status=default_authority,
        standard_entity="MaterialDefinition / ProductDefinition",
    )
    fin_obj.update(
        {
            "materialCode": f"FIN-{_slug(sku_code).upper()}",
            "displayName": finished_display,
            "materialClass": "finished_good",
        }
    )
    materials_by_id[finished_mat_id] = fin_obj
    mat_id_by_name[finished_display] = finished_mat_id
    mat_id_by_name[sku_code] = finished_mat_id
    register_map(
        f"product:{primary_product.get('id', finished_mat_id)}",
        str(primary_product.get("id", finished_mat_id)),
        f"vsmtool:sqlite/products/{primary_product.get('id', finished_mat_id)}",
        {"kind": "MaterialDefinition", "id": finished_mat_id, "revision": revision},
    )

    used_mat_ids: set[str] = {finished_mat_id}
    for seq_idx, n in enumerate(nodes, start=1):
        nd = n.get("data") or {}
        pn = str(nd.get("productName") or "").strip()
        if not pn or pn in mat_id_by_name:
            continue
        base_slug = _slug(pn, f"part-{seq_idx}")
        mid = f"mat-{base_slug}"
        if mid in used_mat_ids:
            mid = f"mat-{base_slug}-{seq_idx}"
        used_mat_ids.add(mid)
        mclass = _infer_material_class(
            pn,
            is_finished=False,
            incoming_from_supplier=incoming_from_supplier,
            consumed_as_assembly_input=consumed_as_assembly_input,
        )
        prefix = "RAW" if mclass == "raw_material" else "WIP"
        d_origin, auth = origin_for(nd)
        m_obj = base_entity(
            "MaterialDefinition",
            mid,
            f"vsmtool:graph/nodes/{n['id']}",
            str(n["id"]),
            f"vsmtool:alternative/{alt_id}#node/{n['id']}",
            data_origin=d_origin,
            authority_status=auth,
            standard_entity="MaterialDefinition / ProductDefinition",
        )
        m_obj.update(
            {
                "materialCode": f"{prefix}-{base_slug.upper()}-{seq_idx:02d}",
                "displayName": pn,
                "materialClass": mclass,
            }
        )
        materials_by_id[mid] = m_obj
        mat_id_by_name[pn] = mid

    materials = [materials_by_id[k] for k in sorted(materials_by_id)]

    # --- 4) BOMDefinition（从合流边 bomMultiplier 重建局部 BOM） ---
    bom_components: list[dict[str, Any]] = []
    bom_parent_mat_id: str | None = None
    bom_anchor_node: str | None = None
    seen_comp_ids: set[str] = set()
    for e in edges:
        ed = e.get("data") or {}
        if ed.get("bomMultiplier") is None:
            continue
        src_pn = str((nodes_by_id.get(str(e.get("source"))) or {}).get("data", {}).get("productName") or "").strip()
        tgt_pn = str((nodes_by_id.get(str(e.get("target"))) or {}).get("data", {}).get("productName") or "").strip()
        comp_mid = mat_id_by_name.get(src_pn)
        if comp_mid is None or comp_mid in seen_comp_ids:
            continue
        seen_comp_ids.add(comp_mid)
        if bom_parent_mat_id is None:
            bom_parent_mat_id = mat_id_by_name.get(tgt_pn) or finished_mat_id
            bom_anchor_node = str(e.get("target"))
        bom_components.append(
            {
                "componentMaterialRef": {"kind": "MaterialDefinition", "id": comp_mid, "revision": revision},
                "qtyPerParent": float(ed["bomMultiplier"]),
                "uom": "件",
            }
        )

    boms: list[dict[str, Any]] = []
    if bom_components:
        bom_id = f"bom-{_slug(sku_code)}"
        parent_id = bom_parent_mat_id or finished_mat_id
        bom_obj = base_entity(
            "BOMDefinition",
            bom_id,
            f"vsmtool:alternative/{alt_id}#edges",
            f"{alt_id}:bom",
            f"vsmtool:alternative/{alt_id}#node/{bom_anchor_node or 'assembly'}",
            data_origin=default_origin,
            authority_status=default_authority,
            standard_entity="BOMDefinition / BillOfMaterials",
            mapping_type="enterprise_extension",
        )
        bom_obj.update(
            {
                "bomCode": f"BOM-{_slug(sku_code).upper()}",
                "parentMaterialRef": {"kind": "MaterialDefinition", "id": parent_id, "revision": revision},
                "components": bom_components,
            }
        )
        boms.append(bom_obj)

    # --- 5) BOPRoute（自动拓扑排序 + 并行/合流 DAG 标识） ---
    ordered_procs, preds_by_proc = _toposort_process_nodes(process_node_ids, edges, nodes_by_id)
    routes: list[dict[str, Any]] = []
    if ordered_procs:
        # 识别共享同一直接后继的并行前驱组
        children_by_proc: dict[str, list[str]] = {pid: [] for pid in ordered_procs}
        for pid, preds in preds_by_proc.items():
            for p in preds:
                children_by_proc[p].append(pid)
        parallel_group_by_proc: dict[str, str] = {}
        for pid, preds in preds_by_proc.items():
            if len(preds) >= 2:
                group_name = f"parallel-to-{_slug(pid)}"
                for p in preds:
                    parallel_group_by_proc.setdefault(p, group_name)

        route_ops: list[dict[str, Any]] = []
        for idx, pid in enumerate(ordered_procs, start=1):
            step: dict[str, Any] = {
                "sequenceNo": idx * 10,
                "operationRef": {"kind": "OperationDefinition", "id": op_id_by_node[pid], "revision": revision},
            }
            if pid in parallel_group_by_proc:
                step["parallelGroup"] = parallel_group_by_proc[pid]
            preds = preds_by_proc.get(pid) or []
            if preds:
                step["predecessorOperationRefs"] = [
                    {"kind": "OperationDefinition", "id": op_id_by_node[p], "revision": revision}
                    for p in preds
                ]
            route_ops.append(step)

        route_id = f"bop-{_slug(sku_code)}"
        route_obj = base_entity(
            "BOPRoute",
            route_id,
            f"vsmtool:sqlite/alternatives/{alt_id}",
            alt_id,
            f"vsmtool:alternative/{alt_id}#graph",
            data_origin=default_origin,
            authority_status=default_authority,
            standard_entity="BOPRoute / WorkMaster",
            mapping_type="enterprise_extension",
        )
        route_obj.update(
            {
                "routeCode": f"BOP-{_slug(sku_code).upper()}",
                "productCode": sku_code,
                "materialRef": {"kind": "MaterialDefinition", "id": finished_mat_id, "revision": revision},
                "operations": route_ops,
            }
        )
        routes.append(route_obj)

    # --- 6) CalendarProfile（保留 24:00） ---
    calendars_out: list[dict[str, Any]] = []
    if shift_calendars:
        cal = shift_calendars[0]
        raw_shifts = cal.get("shifts_json")
        shifts_doc = json.loads(raw_shifts) if isinstance(raw_shifts, str) else (raw_shifts or {})
        cal_shifts: list[dict[str, Any]] = []
        for idx, sh in enumerate(shifts_doc.get("shifts") or [], start=1):
            start_h = float(sh["start_hour"])
            end_h = float(sh["end_hour"])
            pause = int(round(float(sh.get("pause_minutes", 0.0))))
            dur = round((end_h - start_h) - pause / 60.0, 2)
            cal_shifts.append(
                {
                    "shiftCode": f"SHIFT-{idx}",
                    "startHHMM": _hhmm(start_h),
                    "endHHMM": _hhmm(end_h, allow_24=True),
                    "breakMinutes": pause,
                    "durationHours": dur,
                }
            )
        if cal_shifts:
            cal_id = f"cal-{_slug(str(cal.get('id') or 'default'))[:18]}"
            cal_obj = base_entity(
                "CalendarProfile",
                cal_id,
                f"vsmtool:sqlite/shift_calendars/{cal.get('id', 'default')}",
                str(cal.get("id", "default")),
                f"vsmtool:sqlite/shift_calendars/{cal.get('id', 'default')}",
                data_origin=default_origin,
                authority_status=default_authority,
                standard_entity="CalendarProfile / WorkCalendar",
            )
            cal_obj.update(
                {
                    "calendarCode": f"CAL-{_slug(str(cal.get('name') or 'DEFAULT'))[:12].upper()}",
                    "displayName": str(cal.get("name") or "标准班次"),
                    "workdaysPerWeek": int(shifts_doc.get("workdays_per_week") or 5),
                    "shifts": cal_shifts,
                    "effectiveHoursPerDay": round(sum(float(s["durationHours"]) for s in cal_shifts), 2),
                }
            )
            calendars_out.append(cal_obj)

    # --- 7) OrderDemand ---
    created_dt = datetime.fromisoformat(project_time)
    due_dt = created_dt + timedelta(days=1)
    demand_qty = float(
        primary_product.get("daily_demand")
        or alternative.get("customer_demand_per_day")
        or project.get("customer_demand_per_day")
        or 100.0
    )
    demand_obj = base_entity(
        "OrderDemand",
        f"demand-daily-{_slug(sku_code)}",
        f"vsmtool:sqlite/products/{primary_product.get('id', finished_mat_id)}",
        str(primary_product.get("id", finished_mat_id)),
        f"vsmtool:sqlite/products/{primary_product.get('id', finished_mat_id)}",
        data_origin=default_origin,
        authority_status=default_authority,
        standard_entity="OrderDemand / ProductDemand",
        mapping_type="enterprise_extension",
    )
    demand_obj.update(
        {
            "traceId": f"TRACE-{sku_code}-DAILY",
            "customerSiteRef": {"kind": "Site", "id": customer_site_id, "revision": revision},
            "materialRef": {"kind": "MaterialDefinition", "id": finished_mat_id, "revision": revision},
            "qty": demand_qty,
            "uom": "件",
            "createdAt": created_dt.isoformat(timespec="seconds"),
            "dueAt": due_dt.isoformat(timespec="seconds"),
        }
    )
    demands = [demand_obj]

    anchors: dict[str, list[dict[str, Any]]] = {
        "Site": sites,
        "ManufacturingRole": roles,
        "PhysicalAsset": [],
        "MaterialDefinition": materials,
        "BOMDefinition": boms,
        "BOPRoute": routes,
        "OperationDefinition": operations,
        "CalendarProfile": calendars_out,
        "OrderDemand": demands,
        "WorkOrder": [],
    }

    # --- G6 来源隔离硬门禁 ---
    if not allow_non_production:
        non_prod = [
            f"{kind}:{item['id']} ({item.get('dataOrigin')})"
            for kind, items in anchors.items()
            for item in items
            if item.get("dataOrigin") != "production"
        ]
        if non_prod:
            raise VsmCdmExportError(
                "E_NON_PRODUCTION_FORBIDDEN",
                f"默认禁止导出非生产来源主锚点：{', '.join(non_prod)}",
                details={"nonProductionAnchors": non_prod},
            )

    # --- 8) 专业外挂视图与未批准假设 ---
    def ref_for_node(node_id: str) -> dict[str, str] | None:
        if node_id in op_id_by_node:
            return {"kind": "OperationDefinition", "id": op_id_by_node[node_id], "revision": revision}
        if node_id in role_id_by_node:
            return {"kind": "ManufacturingRole", "id": role_id_by_node[node_id], "revision": revision}
        if node_id in site_id_by_node:
            return {"kind": "Site", "id": site_id_by_node[node_id], "revision": revision}
        return None

    vsm_canvas_records: list[dict[str, Any]] = []
    for seq, n in enumerate(nodes, start=1):
        nid = str(n["id"])
        tref = ref_for_node(nid)
        if tref is None:
            continue
        nd = n.get("data") or {}
        pos = n.get("position") or {}
        vsm_canvas_records.append(
            {
                "targetRef": tref,
                "canvas_nodeId": nid,
                "canvas_nodeType": n.get("type"),
                "canvas_x": float(pos.get("x", 0.0)),
                "canvas_y": float(pos.get("y", 0.0)),
                "vsm_label": str(nd.get("label") or ""),
                "vsm_productName": str(nd.get("productName") or ""),
                "vsm_sequence": seq,
                "vsm_dataSource": str(nd.get("dataSource") or "未标记"),
            }
        )

    vsm_flow_edges: list[dict[str, Any]] = []
    for e in edges:
        ed = e.get("data") or {}
        item: dict[str, Any] = {
            "edgeId": str(e.get("id") or ""),
            "source": str(e.get("source") or ""),
            "target": str(e.get("target") or ""),
            "flowKind": ed.get("flowKind"),
            "label": str(ed.get("label") or ""),
        }
        for opt in ("bomMultiplier", "transitDays"):
            if opt in ed:
                item[opt] = ed[opt]
        vsm_flow_edges.append(item)

    domain_views: dict[str, Any] = {
        "vsm_canvas": {
            "viewDomain": "vsm_canvas",
            "schemaVersion": "0.3.0",
            "vsm_flow_edges": vsm_flow_edges,
            "records": vsm_canvas_records,
        }
    }

    # planning_scenario 视图：计划产量与周期单位严格外挂，绝不写入 MaterialDefinition
    planned_volumes = _estimate_planned_volumes(
        main_demand_qty=demand_qty,
        finished_mat_id=finished_mat_id,
        materials_by_id=materials_by_id,
        bom_components=bom_components,
        nodes_by_id=nodes_by_id,
        edges=edges,
        mat_id_by_name=mat_id_by_name,
    )
    domain_views["planning_scenario"] = {
        "viewDomain": "planning_scenario",
        "schemaVersion": "0.3.0",
        "scenario_name": scenario_name,
        "records": [
            {
                "targetRef": {"kind": "MaterialDefinition", "id": mid, "revision": revision},
                "planning_plannedVolumePerPeriod": round(float(planned_volumes[mid]), 4),
                "planning_periodUnit": "per_day",
                "scenario_source": "OrderDemand_x_BOM_projection",
            }
            for mid in sorted(materials_by_id)
        ],
    }

    if isinstance(vsm4_model, dict):
        vsm4_records: list[dict[str, Any]] = []
        for col in vsm4_model.get("columns") or []:
            tref = ref_for_node(str(col.get("node_id") or ""))
            if tref is None:
                continue
            vsm4_records.append(
                {
                    "targetRef": tref,
                    "vsm4_nodeId": col.get("node_id"),
                    "vsm4_nodeType": col.get("node_type"),
                    "vsm4_label": col.get("label"),
                    "vsm4_operators": col.get("operators"),
                    "vsm4_shifts": col.get("shifts"),
                    "vsm4_comment": col.get("comment", ""),
                    "vsm4_attributes": col.get("attributes", []),
                }
            )
        if vsm4_records:
            domain_views["vsm4_info"] = {
                "viewDomain": "vsm4_info",
                "schemaVersion": "0.3.0",
                "vsm4_laneGroups": vsm4_model.get("lane_groups", []),
                "vsm4_lanes": vsm4_model.get("lanes", []),
                "vsm4_links": vsm4_model.get("links", []),
                "records": vsm4_records,
            }

    evidence_records: list[dict[str, Any]] = []
    for pid in process_node_ids:
        nd = nodes_by_id[pid].get("data") or {}
        pos = nodes_by_id[pid].get("position") or {}
        evidence_records.append(
            {
                "targetRef": {"kind": "OperationDefinition", "id": op_id_by_node[pid], "revision": revision},
                "evidenceType": "process_card_parameters",
                "pos_x": float(pos.get("x", 0.0)),
                "pos_y": float(pos.get("y", 0.0)),
                "cycleTimeSec": nd.get("cycleTimeSec"),
                "changeoverTimeSec": nd.get("changeoverTimeSec"),
                "batchSize": nd.get("batchSize"),
                "transferQuantity": nd.get("transferQuantity"),
                "machines": nd.get("machines"),
                "operators": nd.get("operators"),
                "uptimePct": nd.get("uptimePct"),
                "yieldPct": nd.get("yieldPct"),
                "sourceMarker": nd.get("dataSource"),
                "sourceNote": nd.get("dataSourceNote", ""),
            }
        )
    if field_evidences:
        for ev in field_evidences:
            tref = ref_for_node(str(ev.get("node_id") or ""))
            if tref is None:
                continue
            evidence_records.append(
                {
                    "targetRef": tref,
                    "evidenceType": "field_evidence_record",
                    "evidenceId": ev.get("id"),
                    "sourceNote": ev.get("note", ""),
                }
            )
    if evidence_records:
        domain_views["field_evidence"] = {
            "viewDomain": "field_evidence",
            "schemaVersion": "0.3.0",
            "records": evidence_records,
        }

    assumptions = {
        "schemaVersion": "0.3.0",
        "assumptions": [
            {
                "assumptionId": f"asm-{_slug(sku_code)}-daily-demand",
                "assumptionKey": "conceptualDailyDemand",
                "targetRef": {"kind": "MaterialDefinition", "id": finished_mat_id, "revision": revision},
                "value": demand_qty,
                "unit": "件/天",
                "authorityStatus": "candidate_not_approved",
                "temporalGroup": "projected_suggestion",
                "dataOrigin": default_origin,
                "rationale": f"来自 VSMTool 产品 {sku_code} 日需求配置（未批准规划假设）。",
            },
            {
                "assumptionId": f"asm-{_slug(sku_code)}-mix-ratio",
                "assumptionKey": "conceptualMixRatio",
                "targetRef": {"kind": "MaterialDefinition", "id": finished_mat_id, "revision": revision},
                "value": float(primary_product.get("mix_ratio", 1.0)),
                "unit": "ratio",
                "authorityStatus": "candidate_not_approved",
                "temporalGroup": "projected_suggestion",
                "dataOrigin": default_origin,
                "rationale": f"来自 VSMTool 产品 {sku_code} 混料占比（未批准规划假设）。",
            },
        ],
    }

    # --- 9) 规范化主锚点、校验映射、计算含包头哈希回执并执行离线全量验签 ---
    canonical_anchors = canonicalize_anchors(anchors)
    lookup = ExternalIdLookup.from_records(external_id_maps)
    canonical_maps = lookup.to_records()
    bundle: dict[str, Any] = {
        "bundleVersion": ANCHOR_BUNDLE_VERSION,
        "siteId": plant_site_id,
        "temporalGroup": "historical_current_state",
        "asOf": resolved_as_of,
        "anchors": canonical_anchors,
        "relations": [],
        "externalIdMaps": canonical_maps,
        "domainViews": domain_views,
        "assumptions": assumptions,
    }
    bundle["hashReceipt"] = build_hash_receipt(
        canonical_anchors,
        assumptions=assumptions,
        domain_views=domain_views,
        envelope=bundle,
    )

    local_check = verify_anchor_bundle_local(bundle)
    if not local_check.passed:
        raise VsmCdmExportError(
            "E_ANCHOR_BUNDLE_INVALID",
            "；".join(local_check.errors),
            details=local_check.to_dict(),
        )
    return bundle


def export_project_from_sqlite(
    db_path: Path,
    *,
    project_id: str | None = None,
    project_name_like: str | None = None,
    alternative_id: str | None = None,
    revision: str = "rev-001",
    connector_approved: bool = False,
    allow_non_production: bool = False,
    as_of: str | None = None,
    scenario_name: str = "vsm-baseline",
) -> dict[str, Any]:
    """严格只读地从 VSMTool SQLite 库读取项目与主方案并导出 `AnchorBundle`。"""
    resolved = Path(db_path).resolve()
    if not resolved.is_file():
        raise VsmCdmExportError("E_DB_NOT_FOUND", f"未找到 VSMTool 数据库文件：{resolved}")

    uri = f"file:{resolved.as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        if project_id:
            project_row = con.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        elif project_name_like:
            project_row = con.execute(
                "SELECT * FROM projects WHERE name LIKE ? ORDER BY updated_at DESC LIMIT 1",
                (f"%{project_name_like}%",),
            ).fetchone()
        else:
            project_row = con.execute("SELECT * FROM projects ORDER BY updated_at DESC LIMIT 1").fetchone()
        if project_row is None:
            raise VsmCdmExportError("E_PROJECT_NOT_FOUND", "未找到匹配的 VSMTool 项目")

        if alternative_id:
            alt_row = con.execute(
                "SELECT * FROM alternatives WHERE project_id = ? AND id = ?",
                (project_row["id"], alternative_id),
            ).fetchone()
        else:
            alt_row = con.execute(
                "SELECT * FROM alternatives WHERE project_id = ? ORDER BY is_main DESC, sort_index ASC LIMIT 1",
                (project_row["id"],),
            ).fetchone()
        if alt_row is None:
            raise VsmCdmExportError("E_ALTERNATIVE_NOT_FOUND", "项目下未找到可导出的方案")

        products = [
            dict(r)
            for r in con.execute("SELECT * FROM products WHERE project_id = ?", (project_row["id"],)).fetchall()
        ]
        calendars = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM shift_calendars WHERE project_id = ?", (project_row["id"],)
            ).fetchall()
        ]
        vsm4_row = con.execute(
            "SELECT * FROM information_flow_models WHERE alternative_id = ?", (alt_row["id"],)
        ).fetchone()
        vsm4_doc = json.loads(vsm4_row["model_json"]) if vsm4_row and vsm4_row["model_json"] else None
        ev_rows = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM field_evidences WHERE alternative_id = ?", (alt_row["id"],)
            ).fetchall()
        ]
        graph = json.loads(alt_row["graph_json"])
    finally:
        con.close()

    snapshot = {
        "project": dict(project_row),
        "alternative": dict(alt_row),
        "graph": graph,
        "products": products,
        "shiftCalendars": calendars,
        "informationFlowModel": vsm4_doc,
        "fieldEvidences": ev_rows,
    }
    return export_vsm_snapshot_to_bundle(
        snapshot,
        revision=revision,
        connector_approved=connector_approved,
        allow_non_production=allow_non_production,
        as_of=as_of,
        scenario_name=scenario_name,
    )
