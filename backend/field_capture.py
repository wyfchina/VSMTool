"""现场采集（PWA 离线包）解析、草图骨架生成、待核实清单与工厂补录表引擎。"""

from __future__ import annotations

import base64
import json
import zipfile
from io import BytesIO
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from openpyxl import Workbook

from backend.excel_io import _style_sheet, write_buffer_sheet, write_process_sheet
from backend.schemas import (
    FieldCapturePayload,
    FieldCardIn,
    Position,
    VerificationChecklistOut,
    VerificationItemOut,
    VsmEdge,
    VsmGraph,
    VsmKpiOut,
    VsmNode,
)

if TYPE_CHECKING:
    from backend.models import Alternative, FieldEvidence

MAX_CAPTURE_BYTES = 50 * 1024 * 1024
MAX_ZIP_ENTRIES = 200
MAX_ZIP_UNCOMPRESSED_BYTES = 80 * 1024 * 1024


def _is_safe_zip_member(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or ":" in name:
        return False
    parts = PurePosixPath(name).parts
    if not parts or any(p in {"", ".", ".."} for p in parts):
        return False
    return True


def _decode_base64_blob(raw_b64: str) -> bytes:
    cleaned = raw_b64.strip()
    if "," in cleaned and cleaned.startswith("data:"):
        cleaned = cleaned.split(",", 1)[1]
    return base64.b64decode(cleaned, validate=True)


def parse_field_capture_bytes(
    raw_bytes: bytes, filename: str
) -> tuple[FieldCapturePayload, dict[str, bytes]]:
    """安全解析 .vsmfield.zip 或 .vsmfield.json 采集包，返回结构化载荷与附件字节映射。"""
    if not raw_bytes:
        raise ValueError("上传的现场采集包为空")
    if len(raw_bytes) > MAX_CAPTURE_BYTES:
        raise ValueError("现场采集包体积超过 50 MB 上限")

    lower_name = (filename or "").lower()
    is_zip = lower_name.endswith(".zip") or raw_bytes[:4] == b"PK\x03\x04"

    media_map: dict[str, bytes] = {}
    if not is_zip:
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"无法解析 JSON 采集包：{exc}") from exc
        payload = FieldCapturePayload.model_validate(parsed)
        for card in payload.cards:
            for att in card.attachments:
                if att.dataBase64:
                    try:
                        media_map[att.id] = _decode_base64_blob(att.dataBase64)
                    except Exception as exc:
                        raise ValueError(f"附件 {att.name} Base64 解码失败：{exc}") from exc
        return payload, media_map

    try:
        zf = zipfile.ZipFile(BytesIO(raw_bytes))
    except Exception as exc:
        raise ValueError(f"无效的 ZIP 采集包：{exc}") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError(f"ZIP 文件条目数过多（超过 {MAX_ZIP_ENTRIES} 项）")

        total_uncompressed = 0
        entries_by_name: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            if info.is_dir():
                continue
            if not _is_safe_zip_member(info.filename):
                raise ValueError(f"检测到不安全的压缩包路径：{info.filename}")
            total_uncompressed += max(0, int(info.file_size))
            if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise ValueError("解压后总体积超过 80 MB 安全上限")
            entries_by_name[info.filename] = info

        capture_info = entries_by_name.get("capture.json")
        if capture_info is None:
            json_candidates = [
                info
                for name, info in entries_by_name.items()
                if "/" not in name and name.lower().endswith(".json")
            ]
            if len(json_candidates) == 1:
                capture_info = json_candidates[0]
        if capture_info is None:
            raise ValueError("ZIP 采集包中缺少 capture.json")

        try:
            capture_raw = zf.read(capture_info).decode("utf-8")
            payload = FieldCapturePayload.model_validate(json.loads(capture_raw))
        except Exception as exc:
            raise ValueError(f"capture.json 解析失败：{exc}") from exc

        for card in payload.cards:
            for att in card.attachments:
                matched_info: zipfile.ZipInfo | None = None
                if att.zipPath and att.zipPath in entries_by_name:
                    matched_info = entries_by_name[att.zipPath]
                else:
                    prefix = f"media/{att.id}"
                    for member_name, info in entries_by_name.items():
                        if member_name == prefix or member_name.startswith(f"{prefix}."):
                            matched_info = info
                            break
                if matched_info is not None:
                    media_map[att.id] = zf.read(matched_info)
                elif att.dataBase64:
                    try:
                        media_map[att.id] = _decode_base64_blob(att.dataBase64)
                    except Exception as exc:
                        raise ValueError(f"附件 {att.name} Base64 解码失败：{exc}") from exc

    return payload, media_map


def _flow_edge_attrs(flow_to_next: str) -> tuple[str, str]:
    if flow_to_next in {"push", "pull", "fifo"}:
        return flow_to_next, ""
    return "push", "待核实流向"


def _default_card_label(card: FieldCardIn, idx: int) -> str:
    if card.name.strip():
        return card.name.strip()
    defaults = {
        "process": f"工序 {idx}",
        "inventory": f"库存 {idx}",
        "supermarket": f"超市 {idx}",
        "transport": f"厂内搬运 {idx}",
        "observation": f"现场观察 {idx}",
    }
    return defaults.get(card.kind, f"节点 {idx}")


def build_skeleton_graph(payload: FieldCapturePayload) -> tuple[VsmGraph, dict[str, str]]:
    """将现场卡片序列转换为可编辑的 VSM 现状草图骨架，并返回 card_id -> node_id 映射。"""
    nodes: list[VsmNode] = []
    edges: list[VsmEdge] = []
    card_id_to_node_id: dict[str, str] = {}

    merge_targets = {
        card.mergeIntoCardId
        for card in payload.cards
        if card.mergeIntoCardId and card.branch.strip() != "主线"
    }

    branch_order: list[str] = []
    seen_branches: set[str] = set()
    for b in ["主线", *payload.branches, *(c.branch for c in payload.cards)]:
        name = (b or "主线").strip() or "主线"
        if name not in seen_branches:
            seen_branches.add(name)
            branch_order.append(name)

    cards_by_branch: dict[str, list[FieldCardIn]] = {b: [] for b in branch_order}
    for card in payload.cards:
        b = (card.branch or "主线").strip() or "主线"
        cards_by_branch.setdefault(b, []).append(card)

    active_branches = [b for b in branch_order if b == "主线" or cards_by_branch.get(b)]

    sup_main = VsmNode(
        id="sup_main",
        type="supplier",
        position=Position(x=80, y=150),
        data={
            "label": f"{payload.factoryName.strip()}原料供应" if payload.factoryName.strip() else "上游供应商",
            "deliveryFrequencyDays": 7,
            "batchSize": 500,
            "reliabilityPct": 95,
            "dataSource": "estimate",
            "dataSourceNote": "现场草图默认供应商占位，待与采购/计划核实",
        },
    )
    cust_main = VsmNode(
        id="cust_main",
        type="customer",
        position=Position(x=1080, y=150),
        data={
            "label": f"{payload.productFamily.strip()}客户需求" if payload.productFamily.strip() else "客户",
            "dailyDemand": 400,
            "shiftCount": 1,
            "packSize": 20,
            "dataSource": "estimate",
            "dataSourceNote": "现场草图默认需求占位，待向计划部核实日需求与班次",
        },
    )
    ctrl_main = VsmNode(
        id="ctrl_main",
        type="control",
        position=Position(x=520, y=40),
        data={
            "label": "生产控制中心（待核实）",
            "systemType": "ERP/人工",
            "planningHorizon": "待核实",
            "dispositionIntervalHours": 0,
            "extraLotSize": 0,
            "dataSource": "estimate",
            "dataSourceNote": "现场草图占位，待核实真实排程机制",
        },
    )
    nodes.extend([sup_main, cust_main, ctrl_main])

    branch_material_chains: dict[str, list[tuple[VsmNode, FieldCardIn]]] = {}
    first_main_process_id: str | None = None
    last_main_process_id: str | None = None
    global_idx = 0

    for b_idx, branch_name in enumerate(active_branches):
        branch_cards = cards_by_branch.get(branch_name, [])
        base_y = 420 if branch_name == "主线" else 640 + max(0, b_idx - 1) * 190
        step_x = 230
        mat_pos_idx = 0
        chain: list[tuple[VsmNode, FieldCardIn]] = []
        last_material_node: VsmNode | None = None

        if branch_name != "主线" and branch_cards:
            sup_branch_id = f"sup_branch_{b_idx}"
            sup_branch = VsmNode(
                id=sup_branch_id,
                type="supplier",
                position=Position(x=80, y=base_y - 110),
                data={
                    "label": f"{branch_name}供应源",
                    "deliveryFrequencyDays": 7,
                    "batchSize": 200,
                    "reliabilityPct": 95,
                    "dataSource": "estimate",
                    "dataSourceNote": f"支线「{branch_name}」草图供应占位，待核实",
                },
            )
            nodes.append(sup_branch)
        else:
            sup_branch_id = "sup_main"

        for card in branch_cards:
            global_idx += 1
            label = _default_card_label(card, global_idx)

            if card.kind == "observation":
                kz_id = f"kaizen_fc_{global_idx}"
                anchor_x = last_material_node.position.x if last_material_node else 260 + mat_pos_idx * step_x
                anchor_y = max(180, base_y - 175)
                kz_node = VsmNode(
                    id=kz_id,
                    type="kaizen",
                    position=Position(x=anchor_x, y=anchor_y),
                    data={
                        "label": label,
                        "priority": card.severity,
                        "owner": "现场改善",
                        "text": card.notes.strip() or label,
                        "fieldNotes": card.notes.strip(),
                    },
                )
                nodes.append(kz_node)
                card_id_to_node_id[card.id] = kz_id
                continue

            x_pos = 240 + mat_pos_idx * step_x
            mat_pos_idx += 1
            node_id = f"fc_{card.kind}_{global_idx}"

            if card.kind == "process":
                ntype = "assembly_process" if card.id in merge_targets else "process"
                samples = [round(float(s), 2) for s in card.ctSamplesSec if float(s) > 0]
                if samples:
                    avg_ct = round(sum(samples) / len(samples), 2)
                    ds_kind = "stopwatch"
                    sample_preview = ", ".join(str(s) for s in samples[:8])
                    suffix = "..." if len(samples) > 8 else ""
                    ds_note = f"现场秒表实测 {len(samples)} 件（样本：{sample_preview}{suffix} s）"
                    pending_fields = ["changeoverTimeSec", "batchSize", "uptimePct", "yieldPct"]
                else:
                    avg_ct = 0.0
                    ds_kind = "estimate"
                    ds_note = "现场草图未测周期，待补录"
                    pending_fields = [
                        "cycleTimeSec",
                        "changeoverTimeSec",
                        "batchSize",
                        "uptimePct",
                        "yieldPct",
                    ]
                node = VsmNode(
                    id=node_id,
                    type=ntype,  # type: ignore[arg-type]
                    position=Position(x=x_pos, y=base_y - 75),
                    data={
                        "label": label,
                        "productName": payload.productFamily.strip() or "主产品",
                        "isValueAdding": True,
                        "cycleTimeSec": avg_ct,
                        "changeoverTimeSec": 0,
                        "batchSize": 1,
                        "bomMultiplier": 2 if ntype == "assembly_process" else 1,
                        "machines": card.machines if card.machines is not None else 1,
                        "operators": card.operators if card.operators is not None else 1,
                        "uptimePct": 100,
                        "yieldPct": 100,
                        "dataSource": ds_kind,
                        "dataSourceNote": ds_note,
                        "fieldCtSamplesSec": samples,
                        "fieldNotes": card.notes.strip(),
                        "fieldPendingFields": pending_fields,
                    },
                )
                if branch_name == "主线":
                    if first_main_process_id is None:
                        first_main_process_id = node_id
                    last_main_process_id = node_id
            elif card.kind in {"inventory", "supermarket"}:
                has_qty = card.wipQuantity is not None and card.wipQuantity > 0
                qty_val = float(card.wipQuantity) if card.wipQuantity is not None else 0.0
                formula = card.wipFormulaNote.strip()
                note_parts = []
                if formula:
                    note_parts.append(f"现场清点（{formula}）")
                elif has_qty:
                    note_parts.append("现场目视清点快照，待与 WMS/近月均值对账")
                else:
                    note_parts.append("现场未清点数量，待核实")
                node_data: dict[str, object] = {
                    "label": label,
                    "productName": payload.productFamily.strip() or "主产品",
                    "quantity": qty_val,
                    "maxCapacity": -1,
                    "isFifo": False,
                    "dataSource": "estimate",
                    "dataSourceNote": "；".join(note_parts),
                    "fieldNotes": card.notes.strip(),
                    "fieldPendingFields": ["quantity"] if not has_qty else [],
                }
                if card.kind == "supermarket":
                    node_data["safetyStock"] = 0
                    node_data["reorderPoint"] = 0
                    node_data["kanbanCards"] = 0
                    node_data["fieldPendingFields"] = [
                        *(node_data["fieldPendingFields"] if isinstance(node_data["fieldPendingFields"], list) else []),
                        "safetyStock",
                        "kanbanCards",
                    ]
                node = VsmNode(
                    id=node_id,
                    type=card.kind,  # type: ignore[arg-type]
                    position=Position(x=x_pos, y=base_y - 52),
                    data=node_data,
                )
            else:  # transport
                node = VsmNode(
                    id=node_id,
                    type="internal_transport",
                    position=Position(x=x_pos, y=base_y - 52),
                    data={
                        "label": label,
                        "transportationTimeMin": 5,
                        "wayBackTimeMin": 5,
                        "numberOfTransporters": 1,
                        "tripsPerDay": 8,
                        "vehicleCapacity": 1,
                        "dataSource": "estimate",
                        "dataSourceNote": card.transportNote.strip() or "现场草图搬运占位，待核实频次与耗时",
                        "fieldNotes": card.notes.strip(),
                    },
                )

            nodes.append(node)
            card_id_to_node_id[card.id] = node_id
            chain.append((node, card))
            last_material_node = node

        branch_material_chains[branch_name] = chain

        if not chain:
            continue

        # 上游供应 -> 本支线首个节点
        first_node, _ = chain[0]
        edges.append(
            VsmEdge(
                id=f"e_{sup_branch_id}_{first_node.id}",
                source=sup_branch_id,
                target=first_node.id,
                data={"flowKind": "transport", "transitDays": 0, "label": "待核实来料"},
            )
        )

        # 链内顺序连线
        for i in range(len(chain) - 1):
            src_node, src_card = chain[i]
            dst_node, _ = chain[i + 1]
            flow_kind, edge_label = _flow_edge_attrs(src_card.flowToNext)
            edges.append(
                VsmEdge(
                    id=f"e_{src_node.id}_{dst_node.id}",
                    source=src_node.id,
                    target=dst_node.id,
                    data={"flowKind": flow_kind, "label": edge_label},
                )
            )

        # 链尾去向
        tail_node, tail_card = chain[-1]
        tail_flow, tail_label = _flow_edge_attrs(tail_card.flowToNext)
        if branch_name == "主线":
            edges.append(
                VsmEdge(
                    id=f"e_{tail_node.id}_cust_main",
                    source=tail_node.id,
                    target="cust_main",
                    data={"flowKind": "transport", "transitDays": 0, "label": "待核实发货"},
                )
            )
        else:
            target_id = None
            if tail_card.mergeIntoCardId and tail_card.mergeIntoCardId in card_id_to_node_id:
                target_id = card_id_to_node_id[tail_card.mergeIntoCardId]
            elif last_main_process_id:
                target_id = last_main_process_id
            else:
                target_id = "cust_main"
            edges.append(
                VsmEdge(
                    id=f"e_{tail_node.id}_{target_id}",
                    source=tail_node.id,
                    target=target_id,
                    data={"flowKind": tail_flow, "label": tail_label or f"{branch_name}汇入"},
                )
            )

    # 调整右侧客户与生产控制中心横向位置
    max_x = max((n.position.x for n in nodes if n.id not in {"cust_main", "ctrl_main"}), default=600)
    cust_main.position.x = max_x + 250
    ctrl_main.position.x = round((80 + cust_main.position.x) / 2)

    main_chain = branch_material_chains.get("主线", [])
    info_target = first_main_process_id or (main_chain[0][0].id if main_chain else None)
    if info_target:
        edges.append(
            VsmEdge(
                id=f"e_ctrl_{info_target}",
                source="ctrl_main",
                target=info_target,
                data={"flowKind": "info_manual", "label": "排程方式待核实"},
            )
        )

    return VsmGraph(nodes=nodes, edges=edges), card_id_to_node_id


def build_verification_checklist(
    alt: Alternative,
    graph: VsmGraph,
    evidences: list[FieldEvidence],
) -> VerificationChecklistOut:
    """根据当前图谱与已挂载现场证据动态生成待核实清单。"""
    items: list[VerificationItemOut] = []
    is_field_draft = "[现场草图]" in (alt.description or "") or any(
        bool(n.data.get("fieldPendingFields")) or bool(n.data.get("fieldCtSamplesSec"))
        for n in graph.nodes
    )

    customer_nodes = [n for n in graph.nodes if n.type == "customer"]
    if "[现场草图]" in (alt.description or "") and any(
        str(n.data.get("dataSource") or "") != "system_export" for n in customer_nodes
    ):
        items.append(
            VerificationItemOut(
                id="alt:demand_shift",
                node_id=customer_nodes[0].id if customer_nodes else None,
                node_label=str(customer_nodes[0].data.get("label") or "客户") if customer_nodes else "方案全局",
                node_type="customer",
                field_key="customer_demand_per_day",
                field_label="日客户需求量与班次工时",
                severity="high",
                status="unverified",
                current_value=f"{alt.customer_demand_per_day:g} 件/天 · {alt.available_time_sec_per_day / 3600:g} h/天",
                suggested_owner="计划部",
                reason="现场草图使用默认日需求与单班工时占位，需核实近 3 个月日均订单及实际开班时间",
            )
        )

    for node in graph.nodes:
        d = node.data
        label = str(d.get("label") or node.id)
        ds = str(d.get("dataSource") or "").strip()

        if node.type in {"process", "assembly_process"}:
            ct = float(d.get("cycleTimeSec") or 0)
            if ct <= 0:
                items.append(
                    VerificationItemOut(
                        id=f"{node.id}:cycleTimeSec",
                        node_id=node.id,
                        node_label=label,
                        node_type=node.type,
                        field_key="cycleTimeSec",
                        field_label="周期时间 CT (秒)",
                        severity="high",
                        status="missing",
                        current_value="未测 (0 秒)",
                        suggested_owner="现场 IE / 工艺",
                        reason="缺少单件加工周期实测，静态负荷与瓶颈识别无法成立",
                    )
                )

            if ds != "system_export":
                co = float(d.get("changeoverTimeSec") or 0)
                batch = float(d.get("batchSize") or 1)
                uptime = float(d.get("uptimePct") or 100)
                yld = float(d.get("yieldPct") or 100)

                if co <= 0:
                    items.append(
                        VerificationItemOut(
                            id=f"{node.id}:changeoverTimeSec",
                            node_id=node.id,
                            node_label=label,
                            node_type=node.type,
                            field_key="changeoverTimeSec",
                            field_label="换型时间 CO (秒)",
                            severity="medium",
                            status="unverified",
                            current_value=f"{co:g} 秒",
                            suggested_owner="计划部 / 现场班组",
                            reason="现场观察难以完整覆盖多型号切换，需核实平均换型耗时或二维换型矩阵",
                        )
                    )
                if batch <= 1:
                    items.append(
                        VerificationItemOut(
                            id=f"{node.id}:batchSize",
                            node_id=node.id,
                            node_label=label,
                            node_type=node.type,
                            field_key="batchSize",
                            field_label="生产批量 (件)",
                            severity="medium",
                            status="unverified",
                            current_value=f"{batch:g} 件",
                            suggested_owner="计划部",
                            reason="需核实工单经济批量（决定 EPEI 与换型时间分摊）",
                        )
                    )
                if uptime >= 100:
                    items.append(
                        VerificationItemOut(
                            id=f"{node.id}:uptimePct",
                            node_id=node.id,
                            node_label=label,
                            node_type=node.type,
                            field_key="uptimePct",
                            field_label="设备可用率 (%)",
                            severity="medium",
                            status="unverified",
                            current_value=f"{uptime:g}%",
                            suggested_owner="设备部",
                            reason="目前为 100% 理想默认，需从设备台账导出非计划停机与 MTTR 数据",
                        )
                    )
                if yld >= 100:
                    items.append(
                        VerificationItemOut(
                            id=f"{node.id}:yieldPct",
                            node_id=node.id,
                            node_label=label,
                            node_type=node.type,
                            field_key="yieldPct",
                            field_label="一次良率 (%)",
                            severity="medium",
                            status="unverified",
                            current_value=f"{yld:g}%",
                            suggested_owner="品质部",
                            reason="目前为 100% 理想默认，需核实近月返工率与报废率",
                        )
                    )
                if node.type == "assembly_process":
                    items.append(
                        VerificationItemOut(
                            id=f"{node.id}:bomMultiplier",
                            node_id=node.id,
                            node_label=label,
                            node_type=node.type,
                            field_key="bomMultiplier",
                            field_label="合流 BOM 消耗倍率",
                            severity="medium",
                            status="unverified",
                            current_value=f"×{float(d.get('bomMultiplier') or 2):g}",
                            suggested_owner="工程 / BOM 维护",
                            reason="存在支线合流，需核实各上游支线物料的单台消耗倍率",
                        )
                    )

        elif node.type in {"inventory", "supermarket", "fifo_lane"}:
            qty = float(d.get("quantity") or 0)
            if qty <= 0:
                items.append(
                    VerificationItemOut(
                        id=f"{node.id}:quantity",
                        node_id=node.id,
                        node_label=label,
                        node_type=node.type,
                        field_key="quantity",
                        field_label="当前在制品数量 (件)",
                        severity="high",
                        status="missing",
                        current_value="0 件（未清点）",
                        suggested_owner="仓库 / 车间班组",
                        reason="库存数量缺失将导致非增值等待时间（PLT）被严重低估",
                    )
                )
            elif ds != "system_export":
                items.append(
                    VerificationItemOut(
                        id=f"{node.id}:quantity_reconcile",
                        node_id=node.id,
                        node_label=label,
                        node_type=node.type,
                        field_key="quantity",
                        field_label="在制品口径对账",
                        severity="medium",
                        status="unverified",
                        current_value=f"{qty:g} 件（现场快照）",
                        suggested_owner="仓库 / 计划部",
                        reason="现场目测为瞬时截面，建议与 WMS/月度平均在制水平核对",
                    )
                )

            if node.type == "supermarket" and (
                float(d.get("safetyStock") or 0) <= 0 or float(d.get("kanbanCards") or 0) <= 0
            ):
                items.append(
                    VerificationItemOut(
                        id=f"{node.id}:supermarket_rules",
                        node_id=node.id,
                        node_label=label,
                        node_type=node.type,
                        field_key="safetyStock",
                        field_label="超市安全库存与看板张数",
                        severity="medium",
                        status="missing",
                        current_value=f"安全库存 {float(d.get('safetyStock') or 0):g} · 看板 {int(d.get('kanbanCards') or 0)} 张",
                        suggested_owner="计划部 / 物料组",
                        reason="拉动超市需明确安全库存与看板张数以支持后续 DES 补货仿真",
                    )
                )

    for edge in graph.edges:
        if str(edge.data.get("label") or "").strip() == "待核实流向":
            items.append(
                VerificationItemOut(
                    id=f"edge:{edge.id}:flowKind",
                    node_id=edge.source,
                    node_label=f"{edge.source} → {edge.target}",
                    node_type="edge",
                    field_key="flowKind",
                    field_label="物料流转方式（推/拉/FIFO）",
                    severity="low",
                    status="unverified",
                    current_value="默认推式（待核实）",
                    suggested_owner="生产主管",
                    reason="现场采集时流向标记为不确定，需确认实际为推式排程、看板拉动还是 FIFO",
                )
            )

    severity_rank = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda item: (severity_rank.get(item.severity, 9), item.node_label, item.field_label))

    photo_count = sum(1 for ev in evidences if ev.kind == "photo")
    audio_count = sum(1 for ev in evidences if ev.kind == "audio")
    return VerificationChecklistOut(
        alternative_id=alt.id,
        is_field_draft=is_field_draft,
        total_items=len(items),
        high_priority_count=sum(1 for i in items if i.severity == "high"),
        missing_count=sum(1 for i in items if i.status == "missing"),
        unverified_count=sum(1 for i in items if i.status == "unverified"),
        photo_count=photo_count,
        audio_count=audio_count,
        items=items,
    )


def export_verification_xlsx(
    alt: Alternative,
    graph: VsmGraph,
    checklist: VerificationChecklistOut,
    kpis: VsmKpiOut | None = None,
) -> bytes:
    """导出《工厂待核实补录表.xlsx》：含「待核实清单」与标准可回填的「工序参数」「库存与超市」。"""
    wb = Workbook()

    ws_chk = wb.active
    ws_chk.title = "待核实清单"
    ws_chk.append(
        [
            "序号",
            "节点ID",
            "节点名称",
            "节点类型",
            "优先级",
            "待核实项",
            "状态",
            "当前值",
            "建议对接部门",
            "核实说明（请在后两张表补录并标数据来源=system_export）",
        ]
    )
    sev_label = {"high": "高", "medium": "中", "low": "低"}
    status_label = {"missing": "缺失", "unverified": "待对账"}
    for idx, item in enumerate(checklist.items, start=1):
        ws_chk.append(
            [
                idx,
                item.node_id or "-",
                item.node_label,
                item.node_type,
                sev_label.get(item.severity, item.severity),
                item.field_label,
                status_label.get(item.status, item.status),
                item.current_value,
                item.suggested_owner,
                item.reason,
            ]
        )
    _style_sheet(ws_chk)

    ws_proc = wb.create_sheet("工序参数")
    write_process_sheet(ws_proc, graph, kpis)

    ws_inv = wb.create_sheet("库存与超市")
    write_buffer_sheet(ws_inv, graph)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
