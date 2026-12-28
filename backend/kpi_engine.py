"""静态价值流图（VSM）指标计算引擎。

所有时间统一以秒（s）为计算基准：
- 客户节拍 Takt Time = 日有效工时 / 日客户需求
- 工序有效周期 CT_eff = CT / (机台数 * 可用率 * 良率) + CO / (批量 * 机台数)
- 库存/超市等待天数 = WIP / 日客户需求
- 总前置期 PLT = VA + NVA，增值比 VA% = VA / PLT * 100
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from typing import Literal

from backend.schemas import (
    CapacityConstraintOut,
    DataSourceSummaryOut,
    FormulaDeviationNoticeOut,
    ProcessMetricOut,
    ProductCapacityOut,
    ProductOut,
    ProductTimelineOut,
    StreamTimelineOut,
    TimelineSegmentOut,
    ValidationWarningOut,
    VsmGraph,
    VsmKpiOut,
    VsmNode,
    WorkerPoolMetricOut,
)

MATERIAL_FLOW_KINDS = {"push", "pull", "fifo", "transport"}
DATA_SOURCE_NODE_TYPES = {
    "supplier",
    "customer",
    "process",
    "assembly_process",
    "lead_process",
    "inventory",
    "supermarket",
    "fifo_lane",
    "transport_node",
    "internal_transport",
}
VALID_DATA_SOURCES = {"system_export", "stopwatch", "estimate"}


def _to_float(value: object, default: float) -> float:
    try:
        v = float(value)  # type: ignore[arg-type]
        if v != v:  # NaN
            return default
        return v
    except (TypeError, ValueError):
        return default


def _to_int(value: object, default: int) -> int:
    try:
        return int(round(float(value)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _order_material_nodes(graph: VsmGraph) -> list[VsmNode]:
    """按物料流拓扑顺序排列已连入物料流的节点，同层按画布 X 坐标从左到右排序；未连入物料流的孤立节点不计入统计。"""
    material_types = {
        "supplier",
        "customer",
        "process",
        "assembly_process",
        "lead_process",
        "inventory",
        "supermarket",
        "fifo_lane",
        "transport_node",
        "internal_transport",
    }
    all_nodes = [n for n in graph.nodes if n.type in material_types]
    if not all_nodes:
        return []

    all_node_map = {n.id: n for n in all_nodes}
    connected_ids: set[str] = set()
    material_edges = []

    for edge in graph.edges:
        flow_kind = str(edge.data.get("flowKind", "push"))
        if flow_kind not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source in all_node_map and edge.target in all_node_map and edge.source != edge.target:
            connected_ids.add(edge.source)
            connected_ids.add(edge.target)
            material_edges.append(edge)

    nodes = [n for n in all_nodes if n.id in connected_ids]
    if not nodes:
        return []

    node_map = {n.id: n for n in nodes}
    adj: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = {n.id: 0 for n in nodes}

    for edge in material_edges:
        adj[edge.source].append(edge.target)
        indeg[edge.target] += 1

    # Kahn 算法 + X 坐标优先队列（用排序列表保持确定性）
    ready = sorted(
        [nid for nid, deg in indeg.items() if deg == 0],
        key=lambda nid: (node_map[nid].position.x, node_map[nid].position.y, nid),
    )
    ordered_ids: list[str] = []
    q = deque(ready)

    while q:
        curr = q.popleft()
        ordered_ids.append(curr)
        newly_ready: list[str] = []
        for nxt in adj[curr]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                newly_ready.append(nxt)
        if newly_ready:
            merged = sorted(
                list(q) + newly_ready,
                key=lambda nid: (node_map[nid].position.x, node_map[nid].position.y, nid),
            )
            q = deque(merged)

    # 若存在环，补齐剩余节点
    if len(ordered_ids) < len(nodes):
        seen = set(ordered_ids)
        remaining = sorted(
            [n.id for n in nodes if n.id not in seen],
            key=lambda nid: (node_map[nid].position.x, node_map[nid].position.y, nid),
        )
        ordered_ids.extend(remaining)

    return [node_map[nid] for nid in ordered_ids]


def _compute_bom_multipliers(
    graph: VsmGraph,
    ordered_nodes: list[VsmNode],
    products: list[ProductOut] | None = None,
) -> dict[str, float]:
    """沿物料流逆向传播工序 BOM 消耗配比与下游良率放大系数（连线显式 bomMultiplier 优先于下游节点默认倍率）。"""
    ordered_ids = [n.id for n in ordered_nodes]
    id_set = set(ordered_ids)
    out_edges: dict[str, list[tuple[str, float | None]]] = defaultdict(list)
    seen_idx: dict[tuple[str, str], int] = {}
    for edge in graph.edges:
        if str(edge.data.get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source in id_set and edge.target in id_set and edge.source != edge.target:
            raw_edge_bom = (edge.data or {}).get("bomMultiplier")
            edge_bom: float | None = None
            if raw_edge_bom is not None and raw_edge_bom != "":
                parsed = _to_float(raw_edge_bom, -1.0)
                if parsed > 0:
                    edge_bom = max(0.1, parsed)
            pair = (edge.source, edge.target)
            if pair not in seen_idx:
                seen_idx[pair] = len(out_edges[edge.source])
                out_edges[edge.source].append((edge.target, edge_bom))
            elif edge_bom is not None and out_edges[edge.source][seen_idx[pair]][1] is None:
                out_edges[edge.source][seen_idx[pair]] = (edge.target, edge_bom)

    node_map = {n.id: n for n in ordered_nodes}
    mult: dict[str, float] = {nid: 1.0 for nid in ordered_ids}
    for nid in reversed(ordered_ids):
        succs = out_edges.get(nid, [])
        if not succs:
            mult[nid] = 1.0
            continue
        total_req = 0.0
        for target_id, edge_bom in succs:
            t_node = node_map[target_id]
            if edge_bom is not None:
                bom = edge_bom
            else:
                if t_node.type == "assembly_process":
                    bom = max(0.1, _to_float((t_node.data or {}).get("bomMultiplier"), 2.0))
                elif t_node.type == "process":
                    bom = max(0.1, _to_float((t_node.data or {}).get("bomMultiplier"), 1.0))
                else:
                    bom = 1.0
            # 下游良率损失向上游传导：下游产出 1 件合格品需要上游供应 1 / yield 件
            t_yld = 1.0
            if t_node.type in {"process", "assembly_process"}:
                _, t_yld_pct, _ = _resolve_process_product_entries(t_node.data or {}, products)
                t_yld = max(0.01, min(1.0, t_yld_pct / 100.0))
            # 分叉后继代表按产品或按策略分流（并非同一成品同时消耗多条支路），取下游消耗倍率最大值
            total_req = max(total_req, (mult[target_id] * bom) / t_yld)
        mult[nid] = max(0.1, total_req)
    return mult


def _resolve_process_product_entries(
    data: dict,
    products: list[ProductOut] | None,
    routed_weight_map: dict[str, float] | None = None,
) -> tuple[float, float, dict[str, float]]:
    """若节点维护多产品明细表，按流经产品需求权重计算加权平均 CT 与良率，并输出各产品 CT 拆分。"""
    base_ct = max(0.0, _to_float(data.get("cycleTimeSec"), 0.0))
    # 整改 A5（P1-06）：良率下限由 1% 放宽到 0——良率 0 必须真实反映为「无合格产出」，
    # 不能再被静默抬到 1%（静态产能随之置 0，见 _node_good_yield_degenerate）
    base_yld = min(100.0, max(0.0, _to_float(data.get("yieldPct"), 100.0)))
    entries = data.get("productEntries")
    if not isinstance(entries, list) or not entries:
        return base_ct, base_yld, {}

    weight_map: dict[str, float] = {}
    if products:
        for p in products:
            w = max(0.01, float(p.mix_ratio))
            for k in (p.name, p.sku_code, p.id):
                if k:
                    weight_map[k] = w

    ct_sum = 0.0
    yld_sum = 0.0
    w_sum = 0.0
    breakdown: dict[str, float] = {}
    for row in entries:
        if not isinstance(row, dict):
            continue
        pname = str(row.get("productName") or "").strip()
        if not pname:
            continue
        rct = max(0.0, _to_float(row.get("cycleTimeSec"), base_ct))
        ryld = min(100.0, max(0.0, _to_float(row.get("yieldPct"), base_yld)))
        if routed_weight_map and pname in routed_weight_map:
            rw = max(1e-6, routed_weight_map[pname])
        else:
            rw = weight_map.get(pname, 1.0)
        breakdown[pname] = round(rct, 2)
        ct_sum += rct * rw
        yld_sum += ryld * rw
        w_sum += rw

    if w_sum <= 0 or not breakdown:
        return base_ct, base_yld, {}
    return ct_sum / w_sum, yld_sum / w_sum, breakdown


def _split_product_tokens(raw: str) -> list[str]:
    """拆分节点 productName 文本中的多个产品名（支持逗号、斜杠、分号分隔）。"""
    cleaned = raw.replace("，", ",").replace("；", ";").replace(";", ",").replace("/", ",")
    return [tok.strip() for tok in cleaned.split(",") if tok.strip()]


def _has_bom_merge(ordered_nodes: list[VsmNode], graph: VsmGraph | None = None) -> bool:
    """判断物料流是否含需要按合流 BOM 消耗约束（装配工序、节点/连线 bomMultiplier != 1）。"""
    ordered_ids = {n.id for n in ordered_nodes}
    for node in ordered_nodes:
        if node.type == "assembly_process":
            return True
        bom = _to_float((node.data or {}).get("bomMultiplier"), 1.0)
        if abs(bom - 1.0) > 1e-9:
            return True
    if graph is not None:
        for edge in graph.edges:
            if str(edge.data.get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
                continue
            if edge.source in ordered_ids and edge.target in ordered_ids:
                eb = (edge.data or {}).get("bomMultiplier")
                if eb is not None and eb != "" and _to_float(eb, -1.0) > 0:
                    return True
    return False


def _build_product_catalog(
    ordered_nodes: list[VsmNode],
    demand: float,
    products: list[ProductOut] | None,
    graph: VsmGraph | None = None,
) -> list[tuple[str, set[str], float]]:
    """提取全图产品族目录：[(规范名, 别名集合, 日需求量)]；仅当 >= 2 种产品时启用按产品路由。"""
    catalog: list[tuple[str, set[str], float]] = []
    if products and len(products) >= 2:
        total_mix = sum(max(0.01, float(p.mix_ratio)) for p in products)
        for p in products:
            share = max(0.01, float(p.mix_ratio)) / total_mix
            p_dem = float(p.daily_demand) if p.daily_demand > 0 else demand * share
            aliases = {k for k in (p.name, p.sku_code, p.id) if k}
            catalog.append((p.name, aliases, max(p_dem, 1e-6)))
        return catalog

    seen_names: list[str] = []
    for node in ordered_nodes:
        entries = (node.data or {}).get("productEntries")
        if isinstance(entries, list):
            for row in entries:
                if isinstance(row, dict):
                    pn = str(row.get("productName") or "").strip()
                    if pn and pn not in seen_names:
                        seen_names.append(pn)
    if len(seen_names) >= 2:
        p_dem = demand / len(seen_names)
        for pn in seen_names:
            catalog.append((pn, {pn}, max(p_dem, 1e-6)))
    if not catalog and not _has_bom_merge(ordered_nodes, graph):
        # 单产品且无 BOM/装配合流：构造单一默认产品，使并行支路能按产能权重分流
        catalog.append(("__default__", {"__default__"}, max(demand, 1e-6)))
    return catalog


def _resolve_node_accepted_products(
    node: VsmNode,
    catalog: list[tuple[str, set[str], float]],
) -> tuple[set[str], bool]:
    """返回节点承接的产品规范名集合及是否显式声明了子集约束。未声明或使用阶段别名时视为承接全部产品。"""
    if not catalog:
        return set(), False
    all_names = {c[0] for c in catalog}
    alias_to_canon: dict[str, str] = {}
    for canon, aliases, _ in catalog:
        alias_to_canon[canon] = canon
        for a in aliases:
            alias_to_canon[a] = canon

    data = node.data or {}
    entries = data.get("productEntries")
    if isinstance(entries, list) and entries:
        matched: set[str] = set()
        for row in entries:
            if isinstance(row, dict):
                pn = str(row.get("productName") or "").strip()
                if pn in alias_to_canon:
                    matched.add(alias_to_canon[pn])
        if matched:
            return matched, True

    raw_pname = str(data.get("productName") or "").strip()
    if raw_pname:
        matched = set()
        for tok in _split_product_tokens(raw_pname):
            if tok in alias_to_canon:
                matched.add(alias_to_canon[tok])
        if matched:
            return matched, True

    return all_names, False


def _resolve_foreign_occupancy_sec(
    data: dict,
    node_avail_sec: float,
    machines: int,
    uptime: float,
    yld: float,
) -> float:
    """计算共享设备承接外部/其他产品订单的每日有效工时占用（秒）。"""
    orders = data.get("foreignOrders")
    if not isinstance(orders, list) or not orders:
        return 0.0
    denom = max(1e-6, machines * uptime * yld)
    total_sec = 0.0
    for row in orders:
        if not isinstance(row, dict):
            continue
        mode = str(row.get("mode") or "demand_ct")
        if mode == "time_share":
            occ_min = _to_float(row.get("dailyOccupiedMin"), 0.0)
            if occ_min > 0:
                total_sec += occ_min * 60.0
            else:
                occ_pct = min(100.0, max(0.0, _to_float(row.get("occupiedPct"), 0.0)))
                total_sec += node_avail_sec * (occ_pct / 100.0)
        else:
            f_dem = max(0.0, _to_float(row.get("dailyDemand"), 0.0))
            f_ct = max(0.0, _to_float(row.get("cycleTimeSec"), 0.0))
            f_co = max(0.0, _to_float(row.get("changeoverTimeSec"), 0.0))
            if f_dem > 0 and f_ct > 0:
                total_sec += (f_dem * f_ct) / denom + (f_co / max(1, machines))
    return min(node_avail_sec, max(0.0, total_sec))


def _estimate_node_static_cap(
    node: VsmNode,
    bom_mult: float,
    shift_calendars: dict[str, float] | None,
    avail_sec: float,
    products: list[ProductOut] | None,
    adj: dict[str, list[str]],
    node_map: dict[str, VsmNode],
    depth: int = 0,
) -> float:
    """估算节点静态日产能（件/天），用于并行多后继节点的按策略静态分摊。"""
    data = node.data or {}
    if node.type in {"process", "assembly_process"}:
        ct, yld_pct, _ = _resolve_process_product_entries(data, products)
        co = _resolve_changeover_sec(data, products)
        batch = max(1.0, _to_float(data.get("batchSize"), 1.0))
        machines = max(1, _to_int(data.get("machines"), 1))
        uptime = min(100.0, max(1.0, _to_float(data.get("uptimePct"), 100.0))) / 100.0
        yld = yld_pct / 100.0
        cal_id = str(data.get("shiftCalendarId") or "")
        n_avail = (
            max(60.0, float(shift_calendars[cal_id]))
            if (shift_calendars and cal_id in shift_calendars)
            else avail_sec
        )
        co_unit = co / (batch * machines) if co > 0 else 0.0
        # 整改 A5（P1-06）：良率 ≤ 0 或报废率 ≥ 100% 时静态产能为 0（并避免 yld = 0 除零）
        if _node_good_yield_degenerate(data, yld_pct):
            return 0.0
        eff = (max(0.1, ct) / (machines * uptime * yld)) + co_unit
        f_sec = _resolve_foreign_occupancy_sec(data, n_avail, machines, uptime, yld)
        rem_avail = max(0.0, n_avail - f_sec)
        return (rem_avail / eff) / max(0.1, bom_mult)
    if node.type == "lead_process":
        lt_min = _to_float(data.get("leadTimeMin"), -1.0)
        lead_sec = max(1.0, lt_min * 60.0) if lt_min >= 0 else max(1.0, _to_float(data.get("leadTimeSec"), 60.0))
        conc = max(1, _to_int(data.get("maxConcurrency"), 20))
        return (avail_sec / lead_sec) * conc
    succs = adj.get(node.id, [])
    if depth < 2 and len(succs) == 1 and succs[0] in node_map:
        return _estimate_node_static_cap(
            node_map[succs[0]], 1.0, shift_calendars, avail_sec, products, adj, node_map, depth + 1
        )
    return 1e9


def _propagate_product_demands(
    graph: VsmGraph,
    ordered_nodes: list[VsmNode],
    catalog: list[tuple[str, set[str], float]],
    bom_mults: dict[str, float],
    shift_calendars: dict[str, float] | None,
    avail_sec: float,
    products: list[ProductOut] | None,
) -> tuple[dict[str, dict[str, float]], dict[str, set[str]], dict[str, bool]]:
    """沿物料流拓扑按产品承接声明与退出策略向下传播各节点承接的日需求。"""
    accepted_by_node: dict[str, set[str]] = {}
    explicit_by_node: dict[str, bool] = {}
    for node in ordered_nodes:
        acc, is_exp = _resolve_node_accepted_products(node, catalog)
        accepted_by_node[node.id] = acc
        explicit_by_node[node.id] = is_exp

    node_prod_demands: dict[str, dict[str, float]] = {n.id: {} for n in ordered_nodes}
    if not ordered_nodes or not catalog:
        return node_prod_demands, accepted_by_node, explicit_by_node

    node_map = {n.id: n for n in ordered_nodes}
    connected_ids = set(node_map.keys())
    adj: dict[str, list[str]] = defaultdict(list)
    seen_edges: set[tuple[str, str]] = set()
    indeg: dict[str, int] = {nid: 0 for nid in connected_ids}
    for edge in graph.edges:
        if str(edge.data.get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source in connected_ids and edge.target in connected_ids and edge.source != edge.target:
            pair = (edge.source, edge.target)
            if pair not in seen_edges:
                seen_edges.add(pair)
                adj[edge.source].append(edge.target)
                indeg[edge.target] += 1

    for u in adj:
        adj[u].sort(key=lambda nid: (node_map[nid].position.y, node_map[nid].position.x, nid))

    has_product_entries = any(
        isinstance((n.data or {}).get("productEntries"), list) and bool((n.data or {}).get("productEntries"))
        for n in ordered_nodes
    )
    has_branching = any(
        len(adj.get(n.id, [])) >= 2 or indeg.get(n.id, 0) >= 2
        for n in ordered_nodes
    )
    if not has_product_entries and not has_branching:
        is_stage_chain = any(
            len(adj.get(u, [])) == 1
            and explicit_by_node.get(u, False)
            and explicit_by_node.get(adj[u][0], False)
            and accepted_by_node[u].isdisjoint(accepted_by_node[adj[u][0]])
            for u in adj
        )
        if is_stage_chain:
            all_names = {c[0] for c in catalog}
            for nid in accepted_by_node:
                accepted_by_node[nid] = set(all_names)
                explicit_by_node[nid] = False
            return {}, accepted_by_node, explicit_by_node

    all_sources = sorted(
        [nid for nid, deg in indeg.items() if deg == 0],
        key=lambda nid: (node_map[nid].position.y, node_map[nid].position.x, nid),
    )

    cap_cache: dict[str, float] = {
        n.id: _estimate_node_static_cap(
            n, bom_mults.get(n.id, 1.0), shift_calendars, avail_sec, products, adj, node_map
        )
        for n in ordered_nodes
    }

    # 为防止多个产品或重复路由超出并行工位产能，记录每个节点已被前面产品占用的容量
    cap_used: dict[str, float] = defaultdict(float)

    for canon, _aliases, p_dem in catalog:
        p_sources = [sid for sid in all_sources if canon in accepted_by_node[sid]]
        if not p_sources:
            p_sources = list(all_sources)
        p_flow: dict[str, float] = defaultdict(float)
        reached: set[str] = set()
        if p_sources:
            init_share = p_dem / len(p_sources)
            for sid in p_sources:
                if canon in accepted_by_node[sid]:
                    p_flow[sid] += init_share
                    reached.add(sid)

        for node in ordered_nodes:
            nid = node.id
            if nid in reached:
                for nxt in adj.get(nid, []):
                    if canon in accepted_by_node[nxt]:
                        reached.add(nxt)
            inflow = p_flow.get(nid, 0.0)
            if inflow <= 0.0:
                continue
            eligible = [v for v in adj.get(nid, []) if canon in accepted_by_node[v]]
            if not eligible:
                continue
            if len(eligible) == 1:
                v = eligible[0]
                p_flow[v] += inflow
                cap_used[v] += inflow
                continue

            strategy = str((node.data or {}).get("exitStrategy") or "first_free")
            if strategy == "start_with_1":
                rem = inflow
                for idx_v, v in enumerate(eligible):
                    if idx_v == len(eligible) - 1:
                        p_flow[v] += rem
                        cap_used[v] += rem
                        rem = 0.0
                    else:
                        avail_cap = max(0.0, cap_cache[v] - cap_used[v])
                        take = min(rem, avail_cap)
                        if take > 0:
                            p_flow[v] += take
                            cap_used[v] += take
                            rem -= take
            else:
                # 均等/轮询/首个空闲按各并行后继产能权重分摊（当含无限大占位产能时退化为均分）
                raw_caps = [max(1.0, cap_cache[v]) for v in eligible]
                if any(c >= 1e8 for c in raw_caps):
                    weights = [1.0 for _ in eligible]
                else:
                    weights = raw_caps
                w_sum = sum(weights)
                for v, w in zip(eligible, weights):
                    share = inflow * (w / w_sum)
                    p_flow[v] += share
                    cap_used[v] += share

        for node in ordered_nodes:
            nid = node.id
            if nid not in reached and canon in accepted_by_node[nid]:
                # 仅对无上游起点的孤立环路节点按目录需求兜底
                node_prod_demands[nid][canon] = p_dem
            elif p_flow.get(nid, 0.0) > 0:
                node_prod_demands[nid][canon] = p_flow[nid]

    return node_prod_demands, accepted_by_node, explicit_by_node


def _resolve_changeover_sec(data: dict, products: list[ProductOut] | None) -> float:
    """解析工序换型耗时：支持固定简单换型与产品二维换型矩阵加权均值。"""
    simple_co = max(0.0, _to_float(data.get("changeoverTimeSec"), 0.0))
    if str(data.get("setupMode") or "simple") != "matrix":
        return simple_co
    matrix = data.get("setupMatrix")
    if not isinstance(matrix, dict) or not matrix:
        return simple_co

    weight_map: dict[str, float] = {}
    if products:
        for p in products:
            w = max(0.01, float(p.mix_ratio))
            for key in (p.name, p.sku_code, p.id):
                if key:
                    weight_map[key] = w

    weighted_sum = 0.0
    weight_total = 0.0
    plain_vals: list[float] = []
    for src, targets in matrix.items():
        if not isinstance(targets, dict):
            continue
        for dst, raw_val in targets.items():
            if src == dst:
                continue
            val = max(0.0, _to_float(raw_val, -1.0))
            if val < 0:
                continue
            plain_vals.append(val)
            if src in weight_map and dst in weight_map:
                pair_w = weight_map[src] * weight_map[dst]
                weighted_sum += val * pair_w
                weight_total += pair_w

    if weight_total > 0:
        return weighted_sum / weight_total
    if plain_vals:
        return sum(plain_vals) / len(plain_vals)
    return simple_co


def _extract_material_stream_paths(
    graph: VsmGraph,
    ordered_nodes: list[VsmNode],
    max_streams: int = 24,
) -> list[list[VsmNode]]:
    """按物料流有向图提取全部独立起点→终点路径（支持多供应商并行与汇入组装，含防环与上限保护）。"""
    if not ordered_nodes:
        return []

    node_map = {n.id: n for n in ordered_nodes}
    connected_ids = set(node_map.keys())
    adj: dict[str, list[str]] = defaultdict(list)
    seen_edges: set[tuple[str, str]] = set()
    indeg: dict[str, int] = {nid: 0 for nid in connected_ids}

    for edge in graph.edges:
        flow_kind = str(edge.data.get("flowKind", "push"))
        if flow_kind not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source in connected_ids and edge.target in connected_ids and edge.source != edge.target:
            pair = (edge.source, edge.target)
            if pair not in seen_edges:
                seen_edges.add(pair)
                adj[edge.source].append(edge.target)
                indeg[edge.target] += 1

    for u in adj:
        adj[u].sort(key=lambda nid: (node_map[nid].position.y, node_map[nid].position.x, nid))

    sources = sorted(
        [nid for nid, deg in indeg.items() if deg == 0],
        key=lambda nid: (node_map[nid].position.y, node_map[nid].position.x, nid),
    )

    paths: list[list[VsmNode]] = []
    visited: set[str] = set()

    def _dfs(curr: str, path: list[str], on_path: set[str]) -> None:
        if len(paths) >= max_streams:
            return
        visited.add(curr)
        next_nodes = [v for v in adj.get(curr, []) if v not in on_path]
        if not next_nodes:
            paths.append([node_map[nid] for nid in path])
            return
        for nxt in next_nodes:
            if len(paths) >= max_streams:
                break
            path.append(nxt)
            on_path.add(nxt)
            _dfs(nxt, path, on_path)
            on_path.remove(nxt)
            path.pop()

    for src in sources:
        if len(paths) >= max_streams:
            break
        _dfs(src, [src], {src})

    while len(paths) < max_streams:
        remaining = sorted(
            [nid for nid in connected_ids if nid not in visited],
            key=lambda nid: (node_map[nid].position.x, node_map[nid].position.y, nid),
        )
        if not remaining:
            break
        root = remaining[0]
        _dfs(root, [root], {root})

    return paths


def _resolve_measurement_endpoints(
    ordered_nodes: list[VsmNode],
) -> tuple[str | None, str | None, str | None]:
    """若拓扑中存在唯一的度量起点与度量终点且顺序合法，返回 (起点ID, 终点ID, 展示标签)。"""
    starts = [
        (idx, n)
        for idx, n in enumerate(ordered_nodes)
        if str((n.data or {}).get("measurementPoint") or "none") in {"start", "both"}
    ]
    ends = [
        (idx, n)
        for idx, n in enumerate(ordered_nodes)
        if str((n.data or {}).get("measurementPoint") or "none") in {"end", "both"}
    ]
    if len(starts) == 1 and len(ends) == 1:
        si, s_node = starts[0]
        ei, e_node = ends[0]
        if si <= ei:
            s_lbl = str((s_node.data or {}).get("label") or s_node.id)
            e_lbl = str((e_node.data or {}).get("label") or e_node.id)
            return s_node.id, e_node.id, f"{s_lbl} → {e_lbl}"
    return None, None, None


def _slice_path_for_measurement(
    path: list[VsmNode],
    start_id: str | None,
    end_id: str | None,
) -> list[VsmNode]:
    """若存在成对度量起终点，截取路径中从起点到终点的子段；不经过起终点则返回空。"""
    if start_id is None or end_id is None:
        return path
    id_to_idx = {n.id: idx for idx, n in enumerate(path)}
    p_si = id_to_idx.get(start_id)
    p_ei = id_to_idx.get(end_id)
    if p_si is None or p_ei is None or p_si > p_ei:
        return []
    return path[p_si : p_ei + 1]


def _resolve_measurement_range(
    ordered_nodes: list[VsmNode],
) -> tuple[set[str] | None, str | None]:
    """若拓扑中存在唯一的度量起点与度量终点且顺序合法，返回区间节点集合及展示标签。"""
    start_id, end_id, label = _resolve_measurement_endpoints(ordered_nodes)
    if start_id is None or end_id is None:
        return None, None
    ordered_ids = [n.id for n in ordered_nodes]
    si = ordered_ids.index(start_id)
    ei = ordered_ids.index(end_id)
    return set(ordered_ids[si : ei + 1]), label


def _network_max_flow(
    ordered_nodes: list[VsmNode],
    material_edges: list[tuple[str, str]],
    node_caps: dict[str, float],
    limit: float | None = None,
) -> tuple[float, dict[str, float]] | None:
    """节点容量拆分为 in -> out 的物料网络最大流。

    返回 (总流量, 各有限容量节点的使用量)；无起止节点或存在无有限容量约束的通路时返回 None（退化）。
    `limit` 用于按品种需求上限截断总流量。
    """
    ids = [n.id for n in ordered_nodes]
    idx = {nid: i for i, nid in enumerate(ids)}
    n = len(ids)
    if n == 0:
        return None
    BIG = 1e12
    node_cap = {nid: float(node_caps.get(nid, BIG)) for nid in ids}

    total = 2 * n + 2
    S, T = 2 * n, 2 * n + 1
    residual = [[0.0] * total for _ in range(total)]

    def add(u: int, v: int, c: float) -> None:
        residual[u][v] += c

    # 节点容量拆分为 in -> out
    for nid, i in idx.items():
        add(i, i + n, node_cap[nid])

    indeg: set[str] = set()
    outdeg: set[str] = set()
    for u, v in material_edges:
        if u in idx and v in idx:
            add(idx[u] + n, idx[v], BIG)
            outdeg.add(u)
            indeg.add(v)

    sources = [idx[nid] for nid in ids if nid not in indeg]
    sinks = [idx[nid] for nid in ids if nid not in outdeg]
    if not sources or not sinks:
        return None
    for i in sources:
        add(S, i, BIG)
    for i in sinks:
        add(i + n, T, BIG)

    flow = 0.0
    while True:
        if limit is not None and flow >= limit - 1e-9:
            break
        parent = [-1] * total
        parent[S] = S
        q: deque[int] = deque([S])
        while q:
            u = q.popleft()
            for v in range(total):
                if parent[v] == -1 and residual[u][v] > 1e-9:
                    parent[v] = u
                    if v == T:
                        q.clear()
                        break
                    q.append(v)
        if parent[T] == -1:
            break
        v = T
        path_cap = BIG
        while v != S:
            u = parent[v]
            path_cap = min(path_cap, residual[u][v])
            v = u
        if path_cap >= BIG * 0.5:
            return None  # 无有限容量约束，退化
        if limit is not None:
            path_cap = min(path_cap, max(0.0, limit - flow))
        v = T
        while v != S:
            u = parent[v]
            residual[u][v] -= path_cap
            residual[v][u] += path_cap
            v = u
        flow += path_cap

    usage: dict[str, float] = {}
    for nid, i in idx.items():
        cap = node_cap[nid]
        if cap < BIG * 0.5:
            usage[nid] = max(0.0, cap - residual[i][i + n])
    return flow, usage


def _compute_split_network_capacity(
    ordered_nodes: list[VsmNode],
    material_edges: list[tuple[str, str]],
    process_capacity: dict[str, float],
) -> float | None:
    """按物料流网络最大流估算系统日产能（件/天）。

    仅用于无 BOM/装配合流的纯串并联分流拓扑；遇到退化或无起止节点时返回 None 由调用方回退。
    """
    res = _network_max_flow(ordered_nodes, material_edges, process_capacity)
    return None if res is None else res[0]


def _material_edges(ordered_nodes: list[VsmNode], graph: VsmGraph) -> list[tuple[str, str]]:
    """已连入物料流的边（源与目标均在统计节点集合内）。"""
    ordered_ids = {n.id for n in ordered_nodes}
    return [
        (e.source, e.target)
        for e in graph.edges
        if str(e.data.get("flowKind", "push")) in MATERIAL_FLOW_KINDS
        and e.source in ordered_ids
        and e.target in ordered_ids
        and e.source != e.target
    ]


def _collect_node_capacities(
    ordered_nodes: list[VsmNode],
    process_metrics: list[ProcessMetricOut],
    avail_sec: float,
) -> dict[str, float]:
    """静态网络中的有限容量节点：工序取 daily_capacity；lead_process 按 leadTime×并发折算（与 DES 口径一致）。"""
    caps: dict[str, float] = {p.node_id: float(p.daily_capacity) for p in process_metrics}
    for node in ordered_nodes:
        if node.type != "lead_process":
            continue
        data = node.data or {}
        lt_min = _to_float(data.get("leadTimeMin"), -1.0)
        lead_sec = max(1.0, lt_min * 60.0) if lt_min >= 0 else max(1.0, _to_float(data.get("leadTimeSec"), 60.0))
        conc = max(1, min(60, _to_int(data.get("maxConcurrency"), 20)))
        caps[node.id] = (avail_sec / lead_sec) * conc
    return caps


def _resolve_system_capacity(
    ordered_nodes: list[VsmNode],
    graph: VsmGraph,
    process_metrics: list[ProcessMetricOut],
    node_caps: dict[str, float] | None = None,
) -> tuple[float, str]:
    """返回 (系统日产能, 口径)。口径：network_max_flow / min_fallback（BOM、合流或退化）/ unavailable。"""
    if not process_metrics:
        return 0.0, "unavailable"
    base = min(p.daily_capacity for p in process_metrics)
    if _has_bom_merge(ordered_nodes, graph):
        return base, "min_fallback"
    caps = node_caps if node_caps is not None else {p.node_id: p.daily_capacity for p in process_metrics}
    cap = _compute_split_network_capacity(ordered_nodes, _material_edges(ordered_nodes, graph), caps)
    if cap is None:
        return base, "min_fallback"
    return cap, "network_max_flow"


def _resolve_system_daily_capacity(
    ordered_nodes: list[VsmNode],
    graph: VsmGraph,
    process_metrics: list[ProcessMetricOut],
) -> float:
    """计算系统日产能：纯分流拓扑取网络最大流，含 BOM/合流约束时退回单工序最小值。"""
    return _resolve_system_capacity(ordered_nodes, graph, process_metrics)[0]


def _resolve_edge_bom_map(
    ordered_nodes: list[VsmNode], graph: VsmGraph
) -> dict[tuple[str, str], float]:
    """物料边的 BOM 消耗倍率（与 DES 一致）：连线显式值优先，否则取下游节点默认值（装配 2、工序 1）。"""
    id_set = {n.id for n in ordered_nodes}
    node_map = {n.id: n for n in ordered_nodes}
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    explicit: dict[tuple[str, str], float] = {}
    for edge in graph.edges:
        if str(edge.data.get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source not in id_set or edge.target not in id_set or edge.source == edge.target:
            continue
        pair = (edge.source, edge.target)
        if pair not in seen:
            seen.add(pair)
            pairs.append(pair)
        raw = (edge.data or {}).get("bomMultiplier")
        if raw is not None and raw != "" and pair not in explicit:
            parsed = _to_float(raw, -1.0)
            if parsed > 0:
                explicit[pair] = parsed

    out: dict[tuple[str, str], float] = {}
    for pair in pairs:
        if pair in explicit:
            out[pair] = max(0.1, explicit[pair])
            continue
        t_node = node_map[pair[1]]
        if t_node.type == "assembly_process":
            bom = _to_float((t_node.data or {}).get("bomMultiplier"), 2.0)
        elif t_node.type == "process":
            bom = _to_float((t_node.data or {}).get("bomMultiplier"), 1.0)
        else:
            bom = 1.0
        out[pair] = max(0.1, bom)
    return out


def _product_yield_pct(data: dict, aliases: set[str], fallback_pct: float) -> float:
    """节点对指定品种的良率（%）：优先取产品明细行，否则用节点基准良率。"""
    entries = data.get("productEntries")
    if isinstance(entries, list):
        for row in entries:
            if isinstance(row, dict) and str(row.get("productName") or "").strip() in aliases:
                return min(100.0, max(0.0, _to_float(row.get("yieldPct"), fallback_pct)))
    return fallback_pct


def _node_good_yield_degenerate(data: dict, yield_pct: float) -> bool:
    """整改 A5（P1-06）：良率 ≤ 0 或报废率 ≥ 100% 的工序不产出任何合格品。

    这类退化节点的静态日产能必须为 0（同时避免除零），不能再被 1% / 5% 的静默下限
    抬成看似可用的产能；0 < 良率 < 100% 的既有静态语义保持不变。
    """
    if yield_pct <= 0.0:
        return True
    return _to_float(data.get("scrapRatePct"), 0.0) >= 100.0


def _node_label(node: VsmNode) -> str:
    return str((node.data or {}).get("label") or node.id)


def _compute_demand_deliverable(
    ordered_nodes: list[VsmNode],
    graph: VsmGraph,
    catalog: list[tuple[str, set[str], float]],
    accepted_by_node: dict[str, set[str]],
    explicit_by_node: dict[str, bool],
    process_metrics: list[ProcessMetricOut],
    bom_mults: dict[str, float],
    avail_sec: float,
    products: list[ProductOut] | None,
) -> dict | None:
    """按当前需求结构计算可交付量（件/天），削减规则为按瓶颈分组同比例（注水 / 最大最小公平）。

    步骤：
    1. 逐品种从交付终点逆向推导各节点需要承担的物理流量：计入品种路径（显式承接声明）、
       合流 BOM 配比（与 DES 一致按 max(1, round(倍率)) 取整）与下游良率损耗；
       普通合流（不要求齐料）按各上游产能权重分摊。
    2. 以节点自身单位产能为约束，对所有品种做最大最小公平注水：先求所有未固定品种的共同满足率，
       触及产能上限的节点所约束的品种按该满足率固定，其余品种继续在剩余产能上注水。

    不纳入：供应商日供能力、换型时间波动、缓冲与在制品、start_with_1 优先级、欠交补交。
    返回 {"total", "products": [...], "constraints": [...]}；无节点或无工序时返回 None。
    """
    if not ordered_nodes or not process_metrics or not catalog:
        return None

    INF = 1e12
    node_map = {n.id: n for n in ordered_nodes}
    ids = [n.id for n in ordered_nodes]
    edge_bom = _resolve_edge_bom_map(ordered_nodes, graph)

    succ: dict[str, list[str]] = {nid: [] for nid in ids}
    pred: dict[str, list[str]] = {nid: [] for nid in ids}
    for u, v in edge_bom:
        succ[u].append(v)
        pred[v].append(u)
    order_key = lambda nid: (node_map[nid].position.y, node_map[nid].position.x, nid)  # noqa: E731
    for nid in ids:
        succ[nid].sort(key=order_key)
        pred[nid].sort(key=order_key)

    # 物料子图拓扑序（Kahn）；存在环时退回给定顺序（与既有静态传播一致）
    indeg = {nid: len(pred[nid]) for nid in ids}
    queue: deque[str] = deque([nid for nid in ids if indeg[nid] == 0])
    topo: list[str] = []
    while queue:
        u = queue.popleft()
        topo.append(u)
        for v in succ[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    if len(topo) < len(ids):
        topo = list(ids)

    # 节点自身单位的日产能：process_metrics.daily_capacity 已按节点 BOM 倍率折算为成品单位，这里还原
    pm_by_id = {p.node_id: p for p in process_metrics}
    cap: dict[str, float] = {}
    for nid in ids:
        node = node_map[nid]
        if nid in pm_by_id:
            cap[nid] = max(0.0, float(pm_by_id[nid].daily_capacity) * float(bom_mults.get(nid, 1.0)))
        elif node.type == "lead_process":
            data = node.data or {}
            lt_min = _to_float(data.get("leadTimeMin"), -1.0)
            lead_sec = max(1.0, lt_min * 60.0) if lt_min >= 0 else max(1.0, _to_float(data.get("leadTimeSec"), 60.0))
            conc = max(1, min(60, _to_int(data.get("maxConcurrency"), 20)))
            cap[nid] = (avail_sec / lead_sec) * conc
        else:
            cap[nid] = INF

    def eligible(nid: str, canon: str) -> bool:
        if not explicit_by_node.get(nid):
            return True
        return canon in accepted_by_node.get(nid, set())

    base_yield_pct: dict[str, float] = {}
    for nid in ids:
        node = node_map[nid]
        if node.type in {"process", "assembly_process"}:
            _ct, yld_pct, _bd = _resolve_process_product_entries(node.data or {}, products)
            base_yield_pct[nid] = yld_pct
        else:
            base_yield_pct[nid] = 100.0

    demands = {c[0]: float(c[2]) for c in catalog}
    aliases_by_canon = {c[0]: c[1] for c in catalog}
    req: dict[str, dict[str, float]] = {nid: {} for nid in ids}
    no_path: set[str] = set()

    for canon, _aliases, p_dem in catalog:
        if p_dem <= 0:
            continue
        terms = [
            nid
            for nid in ids
            if eligible(nid, canon)
            and pred[nid]
            and not [v for v in succ[nid] if eligible(v, canon)]
        ]
        cust_terms = [nid for nid in terms if node_map[nid].type == "customer"]
        if cust_terms:
            terms = cust_terms
        if not terms:
            no_path.add(canon)
            continue

        share = p_dem / len(terms)
        for nid in terms:
            req[nid][canon] = req[nid].get(canon, 0.0) + share

        for nid in reversed(topo):
            need_out = req[nid].get(canon, 0.0)
            if need_out <= 0:
                continue
            preds = [u for u in pred[nid] if eligible(u, canon)]
            if not preds:
                continue
            yld = max(0.01, min(1.0, _product_yield_pct(node_map[nid].data or {}, aliases_by_canon[canon], base_yield_pct[nid]) / 100.0))
            boms = {u: edge_bom.get((u, nid), 1.0) for u in preds}
            assembly_like = node_map[nid].type == "assembly_process" or any(
                abs(b - 1.0) > 1e-9 for b in boms.values()
            )
            if assembly_like or len(preds) == 1:
                for u in preds:
                    qty = max(1, int(round(boms[u])))
                    req[u][canon] = req[u].get(canon, 0.0) + need_out * qty / yld
            else:
                total_in = need_out / yld
                weights = [cap[u] if cap[u] < INF * 0.5 else 1.0 for u in preds]
                w_sum = sum(weights)
                for u, w in zip(preds, weights):
                    take = total_in * (w / w_sum) if w_sum > 0 else total_in / len(preds)
                    req[u][canon] = req[u].get(canon, 0.0) + take

        reached_source = sum(req[nid].get(canon, 0.0) for nid in ids if not pred[nid])
        if reached_source <= 1e-9:
            no_path.add(canon)

    # 注水：按瓶颈分组同比例削减
    free = [c[0] for c in catalog if demands[c[0]] > 0 and c[0] not in no_path]
    fixed: dict[str, float] = {}
    constraints: list[dict] = []
    binding_labels: dict[str, list[str]] = {c[0]: [] for c in catalog}
    limited_nodes = [nid for nid in ids if cap[nid] < INF * 0.5]

    for _round in range(len(free) + 2):
        if not free:
            break
        residual: dict[str, float] = {}
        for nid in limited_nodes:
            used = sum(fixed.get(p, 0.0) * req[nid].get(p, 0.0) for p in fixed)
            residual[nid] = max(0.0, cap[nid] - used)

        r = 1.0
        binding: list[str] = []
        for nid in limited_nodes:
            load = sum(req[nid].get(p, 0.0) for p in free)
            if load <= 1e-12:
                continue
            r_n = residual[nid] / load
            if r_n < r - 1e-12:
                r = r_n
                binding = [nid]
            elif abs(r_n - r) <= 1e-12 and r < 1.0 - 1e-12:
                binding.append(nid)

        if r >= 1.0 - 1e-9:
            for p in free:
                fixed[p] = 1.0
            free = []
            break

        r = max(0.0, r)
        group = [p for p in free if any(req[nid].get(p, 0.0) > 0 for nid in binding)]
        if not group:
            group = list(free)
            binding = list(limited_nodes)
        for nid in binding:
            entry = next((c for c in constraints if c["node_id"] == nid), None)
            if entry is None:
                full_load = sum(req[nid].get(p, 0.0) for p in demands)
                entry = {
                    "node_id": nid,
                    "label": _node_label(node_map[nid]),
                    "node_type": node_map[nid].type,
                    "capacity_per_day": cap[nid],
                    "required_per_day": full_load,
                    "utilization_pct": (full_load / cap[nid] * 100.0) if cap[nid] > 0 else 0.0,
                    "products": [],
                    "fill_rate_pct": r * 100.0,
                }
                constraints.append(entry)
            for p in group:
                if p not in entry["products"]:
                    entry["products"].append(p)
        for p in group:
            fixed[p] = r
            for nid in binding:
                lbl = _node_label(node_map[nid])
                if lbl not in binding_labels[p]:
                    binding_labels[p].append(lbl)
        free = [p for p in free if p not in group]

    products_out: list[dict] = []
    for canon, _aliases, p_dem in catalog:
        if canon in no_path:
            ratio = 0.0
            note = "无可行路径"
        else:
            ratio = min(1.0, max(0.0, fixed.get(canon, 1.0)))
            note = ""
        deliverable = p_dem * ratio if p_dem > 0 else 0.0
        restricted = any(
            explicit_by_node.get(nid) and canon not in accepted_by_node.get(nid, set()) for nid in ids
        )
        products_out.append(
            {
                "product_name": canon,
                "daily_demand": p_dem,
                "attainable": deliverable,
                "gap": max(0.0, p_dem - deliverable),
                "restricted": restricted,
                "fill_rate_pct": ratio * 100.0 if p_dem > 0 else 100.0,
                "binding_labels": binding_labels.get(canon, []),
                "note": note,
            }
        )

    return {
        "total": sum(p["attainable"] for p in products_out),
        "products": products_out,
        "constraints": constraints,
    }


def _resolve_customer_takt_avail_sec(
    graph: VsmGraph,
    shift_calendars: dict[str, float] | None,
    fallback_avail_sec: float,
) -> tuple[float, str, str | None]:
    """顶层客户节拍采用的日有效工时及其来源（#32）。

    客户节点绑定有效班次日历时优先用该日历的日有效工时；多个客户节点绑定不同日历
    时按各节点 dailyDemand 加权平均（权重全为 0 时取最小值，即最严口径）；未绑定
    则回退方案默认工时（与既有行为完全一致）。返回 (日有效工时, 口径标识, 说明或 None)。
    """
    if not shift_calendars:
        return fallback_avail_sec, "alternative_default", None

    bound: list[tuple[str, float, float]] = []
    for node in graph.nodes:
        if node.type != "customer":
            continue
        data = node.data or {}
        cal_id = str(data.get("shiftCalendarId") or "").strip()
        if not cal_id or cal_id not in shift_calendars:
            continue
        sec = max(1.0, float(shift_calendars[cal_id]))
        weight = max(0.0, _to_float(data.get("dailyDemand"), 0.0))
        bound.append((str(data.get("label") or node.id), sec, weight))

    if not bound:
        return fallback_avail_sec, "alternative_default", None

    distinct = {round(sec, 6) for _label, sec, _weight in bound}
    if len(distinct) == 1:
        return bound[0][1], "customer_calendar", None

    detail = "、".join(
        f"{label} {sec:.0f} 秒/天（需求 {weight:.0f} 件/天）" for label, sec, weight in bound
    )
    total_weight = sum(weight for _label, _sec, weight in bound)
    if total_weight > 0:
        sec = sum(s * w for _label, s, w in bound) / total_weight
        return (
            sec,
            "customer_calendar_weighted",
            f"多个客户节点绑定了不同的班次日历，顶层客户节拍按各节点日需求加权平均：{detail}",
        )
    sec = min(s for _label, s, _weight in bound)
    return (
        sec,
        "customer_calendar_min",
        f"多个客户节点绑定了不同的班次日历且均未填写日需求，顶层客户节拍取最小日有效工时（最严口径）：{detail}",
    )


def calculate_vsm_kpis(
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    shift_calendars: dict[str, float] | None = None,
    products: list[ProductOut] | None = None,
) -> VsmKpiOut:
    """计算给定 VSM 图谱的完整静态指标、山积图数据与时间阶梯线。"""
    demand = max(customer_demand_per_day, 1e-6)
    avail_sec = max(available_time_sec_per_day, 1.0)
    # #32：顶层客户节拍优先按客户节点绑定的班次日历；未绑定时回退方案默认工时。
    # 其余口径（未绑定日历的节点节拍、需求传递、产能计算）仍使用方案级 avail_sec。
    takt_avail_sec, takt_basis, takt_basis_note = _resolve_customer_takt_avail_sec(
        graph, shift_calendars, avail_sec
    )
    takt_time_sec = takt_avail_sec / demand

    ordered_nodes = _order_material_nodes(graph)
    node_map = {n.id: n for n in graph.nodes}
    bom_mults = _compute_bom_multipliers(graph, ordered_nodes, products=products)
    catalog = _build_product_catalog(ordered_nodes, demand, products, graph)
    node_prod_demands, accepted_by_node, explicit_by_node = _propagate_product_demands(
        graph=graph,
        ordered_nodes=ordered_nodes,
        catalog=catalog,
        bom_mults=bom_mults,
        shift_calendars=shift_calendars,
        avail_sec=avail_sec,
        products=products,
    )
    stream_paths = _extract_material_stream_paths(graph, ordered_nodes)
    start_id, end_id, measurement_range_label = _resolve_measurement_endpoints(ordered_nodes)

    process_metrics: list[ProcessMetricOut] = []
    node_segment_map: dict[str, TimelineSegmentOut] = {}
    node_raw_sec_map: dict[str, float] = {}

    # 识别共享工人池及其连线映射
    pool_nodes = {n.id: n for n in graph.nodes if n.type == "worker_pool"}
    pool_by_label = {
        str((n.data or {}).get("label") or n.id): n.id
        for n in pool_nodes.values()
    }
    edge_pool_map: dict[str, str] = {}
    for e in graph.edges:
        if e.source in pool_nodes and e.target not in pool_nodes:
            edge_pool_map[e.target] = e.source
        elif e.target in pool_nodes and e.source not in pool_nodes:
            edge_pool_map[e.source] = e.target

    pool_allocations: dict[str, list[tuple[str, float]]] = defaultdict(list)

    ds_counts = {"system_export": 0, "stopwatch": 0, "estimate": 0, "unset": 0}
    proc_shift_secs: list[float] = []
    matrix_ratios: list[tuple[str, float]] = []
    bounded_buffers: list[tuple[str, float]] = []

    total_wip_units = 0.0
    total_operators = 0
    inventory_count = 0

    # 记录每条外部运输边（带 transitDays > 0），按边对挂载到经过该边的流向路径
    transport_edges_by_pair: dict[tuple[str, str], list[tuple[str, str, float]]] = defaultdict(list)
    for edge in graph.edges:
        if str(edge.data.get("flowKind", "")) == "transport":
            transit_days = max(0.0, _to_float(edge.data.get("transitDays"), 0.0))
            if transit_days > 0 and edge.source in node_map and edge.target in node_map:
                edge_label = str(edge.data.get("label") or "外部运输在途")
                transport_edges_by_pair[(edge.source, edge.target)].append((edge.id, edge_label, transit_days))

    for node in ordered_nodes:
        data = node.data or {}
        label = str(data.get("label") or node.id)
        node_mult = bom_mults.get(node.id, 1.0)
        if catalog and node_prod_demands:
            routed_base = sum(node_prod_demands.get(node.id, {}).values())
            node_demand = routed_base * node_mult
            routed_weight_map: dict[str, float] | None = {}
            node_pd = node_prod_demands.get(node.id, {})
            for canon, aliases, _ in catalog:
                w = node_pd.get(canon, 0.0)
                if w > 0:
                    routed_weight_map[canon] = w
                    for a in aliases:
                        routed_weight_map[a] = w
            if explicit_by_node.get(node.id):
                accepted_list = [c[0] for c in catalog if c[0] in accepted_by_node.get(node.id, set())]
            else:
                accepted_list = [c[0] for c in catalog if c[0] in node_pd]
        else:
            routed_base = demand
            node_demand = demand * node_mult
            routed_weight_map = None
            accepted_list = []

        raw_ds = str(data.get("dataSource") or "").strip()
        node_ds = raw_ds if raw_ds in VALID_DATA_SOURCES else "unset"
        node_ds_note = str(data.get("dataSourceNote") or "").strip()
        if node.type in DATA_SOURCE_NODE_TYPES:
            ds_counts[node_ds] += 1

        if node.type in {"process", "assembly_process"}:
            ct, yield_pct, prod_ct_breakdown = _resolve_process_product_entries(data, products, routed_weight_map)
            co = _resolve_changeover_sec(data, products)
            batch = max(1.0, _to_float(data.get("batchSize"), 1.0))
            machines = max(1, _to_int(data.get("machines"), 1))
            operators = max(0, _to_int(data.get("operators"), 1))
            uptime_pct = min(100.0, max(1.0, _to_float(data.get("uptimePct"), 100.0)))
            is_va = bool(data.get("isValueAdding", True))

            cal_id = str(data.get("shiftCalendarId") or "")
            node_avail_sec = (
                max(60.0, float(shift_calendars[cal_id]))
                if (shift_calendars and cal_id in shift_calendars)
                else avail_sec
            )
            proc_shift_secs.append(node_avail_sec)
            node_takt = (node_avail_sec / node_demand) if node_demand > 0 else 0.0

            if str(data.get("setupMode") or "simple") == "matrix" and isinstance(data.get("setupMatrix"), dict):
                vals: list[float] = []
                for sk, row in data["setupMatrix"].items():
                    if isinstance(row, dict):
                        for dk, rv in row.items():
                            if sk != dk:
                                v = _to_float(rv, -1.0)
                                if v > 0:
                                    vals.append(v)
                if len(vals) >= 2 and min(vals) > 0:
                    matrix_ratios.append((label, max(vals) / min(vals)))

            uptime = uptime_pct / 100.0
            yld = yield_pct / 100.0

            net_process_sec = ct / machines
            changeover_per_unit_sec = co / (batch * machines) if co > 0 else 0.0
            if _node_good_yield_degenerate(data, yield_pct):
                # 整改 A5（P1-06）：良率 ≤ 0 或报废率 ≥ 100% 的工序不产出合格品 → 有效周期置 0，
                # 静态日产能随之为 0（同时避免 yld = 0 除零）
                effective_cycle_sec = 0.0
            else:
                effective_cycle_sec = (ct / (machines * uptime * yld)) + changeover_per_unit_sec
            loss_sec = max(0.0, effective_cycle_sec - net_process_sec - changeover_per_unit_sec)
            foreign_sec = _resolve_foreign_occupancy_sec(data, node_avail_sec, machines, uptime, yld)
            foreign_load_pct = (foreign_sec / node_avail_sec) * 100.0 if node_avail_sec > 0 else 0.0
            foreign_equiv_sec = (foreign_sec / node_demand) if node_demand > 0 else 0.0
            vsm_load_pct = (effective_cycle_sec / node_takt) * 100.0 if node_takt > 0 else 0.0
            load_ratio_pct = vsm_load_pct + foreign_load_pct
            oee_pct = uptime * yld * 100.0
            rem_avail_sec = max(0.0, node_avail_sec - foreign_sec)
            daily_capacity = ((rem_avail_sec / effective_cycle_sec) / node_mult) if effective_cycle_sec > 0 else 0.0
            epei_days = (batch / node_demand) if node_demand > 0 else 0.0

            shared_grp = str(data.get("sharedWorkerGroup") or "").strip()
            assigned_pool_id: str | None = None
            if shared_grp in pool_nodes:
                assigned_pool_id = shared_grp
            elif shared_grp in pool_by_label:
                assigned_pool_id = pool_by_label[shared_grp]
            elif node.id in edge_pool_map:
                assigned_pool_id = edge_pool_map[node.id]

            if assigned_pool_id is not None:
                portion = _to_float(data.get("workingTimePortionPct"), 0.0)
                if portion <= 0:
                    portion = 50.0
                pool_allocations[assigned_pool_id].append((label, portion))
            else:
                total_operators += operators
            va_sec = ct
            node_raw_sec_map[node.id] = va_sec
            node_segment_map[node.id] = TimelineSegmentOut(
                id=node.id,
                label=label,
                kind="va" if is_va else "nva",
                node_type=node.type,
                duration_sec=round(va_sec, 2),
                duration_days=round(va_sec / avail_sec, 5),
                quantity=None,
            )

            process_metrics.append(
                ProcessMetricOut(
                    node_id=node.id,
                    label=label,
                    cycle_time_sec=round(ct, 2),
                    changeover_time_sec=round(co, 2),
                    batch_size=round(batch, 2),
                    machines=machines,
                    operators=operators,
                    uptime_pct=round(uptime_pct, 2),
                    yield_pct=round(yield_pct, 2),
                    net_process_sec=round(net_process_sec, 2),
                    changeover_per_unit_sec=round(changeover_per_unit_sec, 2),
                    loss_sec=round(loss_sec, 2),
                    effective_cycle_sec=round(effective_cycle_sec, 2),
                    load_ratio_pct=round(load_ratio_pct, 2),
                    exceeds_takt=load_ratio_pct > 100.0 + 1e-4,
                    oee_pct=round(oee_pct, 2),
                    daily_capacity=round(daily_capacity, 1),
                    epei_days=round(epei_days, 3),
                    is_value_adding=is_va,
                    node_takt_time_sec=round(node_takt, 2),
                    bom_multiplier=round(node_mult, 3),
                    process_kind=node.type,
                    product_ct_breakdown=prod_ct_breakdown,
                    data_source=node_ds,
                    data_source_note=node_ds_note,
                    accepted_products=accepted_list,
                    routed_daily_demand=round(routed_base, 1),
                    foreign_load_pct=round(foreign_load_pct, 2),
                    foreign_equiv_sec_per_unit=round(foreign_equiv_sec, 2),
                    foreign_occupied_min_per_day=round(foreign_sec / 60.0, 1),
                    va_time_sec=round(va_sec, 2),
                )
            )

        elif node.type == "lead_process":
            lt_min = _to_float(data.get("leadTimeMin"), -1.0)
            lead_sec = (
                max(0.0, lt_min * 60.0)
                if lt_min >= 0
                else max(0.0, _to_float(data.get("leadTimeSec"), 0.0))
            )
            is_va = bool(data.get("isValueAdding", True))
            if lead_sec > 0:
                node_raw_sec_map[node.id] = lead_sec
                node_segment_map[node.id] = TimelineSegmentOut(
                    id=node.id,
                    label=label,
                    kind="va" if is_va else "nva",
                    node_type="lead_process",
                    duration_sec=round(lead_sec, 2),
                    duration_days=round(lead_sec / avail_sec, 5),
                    quantity=None,
                )

        elif node.type in {"inventory", "supermarket", "fifo_lane"}:
            entries = data.get("productEntries")
            if isinstance(entries, list) and entries:
                qty_sum = sum(
                    max(0.0, _to_float(r.get("quantity"), 0.0))
                    for r in entries
                    if isinstance(r, dict)
                )
                qty = qty_sum if qty_sum > 0 else max(0.0, _to_float(data.get("quantity"), 0.0))
            else:
                qty = max(0.0, _to_float(data.get("quantity"), 0.0))
            delay_sec = max(0.0, _to_float(data.get("delayTimeSec"), 0.0))
            wait_days = (qty / node_demand) if node_demand > 0 else 0.0
            wait_sec = wait_days * avail_sec + delay_sec
            total_wait_days = wait_sec / avail_sec
            max_cap = _to_float(data.get("maxCapacity"), -1.0)
            if node.type in {"fifo_lane", "supermarket"} and max_cap <= 0:
                max_cap = 50.0 if node.type == "fifo_lane" else 400.0
            if max_cap > 0 and node_demand > 0:
                cap_days = max_cap / max(node_demand, 1e-6)
                if cap_days < 0.15:
                    bounded_buffers.append((label, cap_days))

            inventory_count += 1
            total_wip_units += qty
            node_raw_sec_map[node.id] = wait_sec
            node_segment_map[node.id] = TimelineSegmentOut(
                id=node.id,
                label=label,
                kind="nva",
                node_type=node.type,
                duration_sec=round(wait_sec, 2),
                duration_days=round(total_wait_days, 3),
                quantity=round(qty, 1),
            )

        elif node.type in {"transport_node", "internal_transport"}:
            t_min = _to_float(data.get("transportationTimeMin"), -1.0)
            if t_min > 0:
                transit_sec = t_min * 60.0
                transit_days = transit_sec / avail_sec
            else:
                transit_days = max(0.0, _to_float(data.get("transitDays"), 0.5))
                transit_sec = transit_days * avail_sec
            if transit_sec > 0:
                node_raw_sec_map[node.id] = transit_sec
                node_segment_map[node.id] = TimelineSegmentOut(
                    id=node.id,
                    label=label,
                    kind="nva",
                    node_type=node.type,
                    duration_sec=round(transit_sec, 2),
                    duration_days=round(transit_days, 3),
                    quantity=None,
                )

    # 按流向路径拆分组时序（多供应商并行或多路汇合时保留各自独立时间梯）
    raw_stream_rows: list[tuple[str, str, str, str, list[TimelineSegmentOut], float, float]] = []
    for full_path in stream_paths:
        measured_path = _slice_path_for_measurement(full_path, start_id, end_id)
        if not measured_path:
            continue
        segs: list[TimelineSegmentOut] = []
        s_va = 0.0
        s_nva = 0.0
        for idx, p_node in enumerate(measured_path):
            seg = node_segment_map.get(p_node.id)
            if seg is not None:
                segs.append(seg)
                raw_sec = node_raw_sec_map.get(p_node.id, seg.duration_sec)
                if seg.kind == "va":
                    s_va += raw_sec
                else:
                    s_nva += raw_sec
            if idx + 1 < len(measured_path):
                nxt_node = measured_path[idx + 1]
                for edge_id, edge_label, transit_days in transport_edges_by_pair.get((p_node.id, nxt_node.id), []):
                    transit_sec = transit_days * avail_sec
                    s_nva += transit_sec
                    segs.append(
                        TimelineSegmentOut(
                            id=edge_id,
                            label=edge_label,
                            kind="nva",
                            node_type="transport",
                            duration_sec=round(transit_sec, 2),
                            duration_days=round(transit_days, 3),
                            quantity=None,
                        )
                    )
        if not segs:
            continue
        src_node = full_path[0]
        tgt_node = full_path[-1]
        src_lbl = str((src_node.data or {}).get("label") or src_node.id)
        tgt_lbl = str((tgt_node.data or {}).get("label") or tgt_node.id)
        raw_stream_rows.append((src_node.id, src_lbl, tgt_node.id, tgt_lbl, segs, s_va, s_nva))

    label_totals: dict[str, int] = defaultdict(int)
    for _src_id, src_lbl, _tgt_id, tgt_lbl, _segs, _sva, _snva in raw_stream_rows:
        label_totals[f"{src_lbl} → {tgt_lbl}"] += 1
    label_seen: dict[str, int] = defaultdict(int)

    stream_timelines: list[StreamTimelineOut] = []
    for idx, (src_id, src_lbl, tgt_id, tgt_lbl, segs, s_va, s_nva) in enumerate(raw_stream_rows, start=1):
        base_lbl = f"{src_lbl} → {tgt_lbl}"
        if label_totals[base_lbl] > 1:
            label_seen[base_lbl] += 1
            disp_lbl = f"{base_lbl} ({label_seen[base_lbl]})"
        else:
            disp_lbl = base_lbl
        s_plt = s_va + s_nva
        s_days = s_plt / avail_sec
        s_va_ratio = (s_va / s_plt) * 100.0 if s_plt > 0 else 0.0
        s_flow_grade = (s_plt / s_va) if s_va > 0 else 0.0
        stream_timelines.append(
            StreamTimelineOut(
                stream_id=f"stream-{idx}",
                label=disp_lbl,
                source_node_id=src_id,
                source_label=src_lbl,
                target_node_id=tgt_id,
                target_label=tgt_lbl,
                is_critical=False,
                total_va_sec=round(s_va, 2),
                total_nva_sec=round(s_nva, 2),
                total_lead_time_sec=round(s_plt, 2),
                total_lead_time_days=round(s_days, 3),
                va_ratio_pct=round(s_va_ratio, 3),
                static_flow_grade=round(s_flow_grade, 2),
                segments=segs,
            )
        )

    if stream_timelines:
        critical = max(stream_timelines, key=lambda st: (st.total_lead_time_sec, st.total_va_sec))
        critical.is_critical = True
        total_va_sec = critical.total_va_sec
        total_nva_sec = critical.total_nva_sec
        total_lead_time_sec = critical.total_lead_time_sec
        total_lead_time_days = critical.total_lead_time_days
        va_ratio_pct = critical.va_ratio_pct
        static_flow_grade = critical.static_flow_grade
        timeline_segments = list(critical.segments)
    else:
        total_va_sec = 0.0
        total_nva_sec = 0.0
        total_lead_time_sec = 0.0
        total_lead_time_days = 0.0
        va_ratio_pct = 0.0
        static_flow_grade = 0.0
        timeline_segments = []

    bottleneck_node_id: str | None = None
    bottleneck_label: str | None = None
    bottleneck_effective_ct_sec = 0.0
    line_balance_efficiency_pct = 0.0
    theoretical_daily_capacity = 0.0
    unconstrained_daily_capacity = 0.0
    capacity_basis = "unavailable"
    product_capacity: list[ProductCapacityOut] = []
    bottleneck_constraints: list[CapacityConstraintOut] = []
    takt_attainment_pct = 0.0

    if process_metrics:
        node_caps = _collect_node_capacities(ordered_nodes, process_metrics, avail_sec)
        bn = max(process_metrics, key=lambda p: p.load_ratio_pct)
        bottleneck_node_id = bn.node_id
        bottleneck_label = bn.label
        bottleneck_effective_ct_sec = bn.effective_cycle_sec
        if bn.load_ratio_pct > 0:
            sum_load = sum(p.load_ratio_pct for p in process_metrics)
            line_balance_efficiency_pct = (sum_load / (len(process_metrics) * bn.load_ratio_pct)) * 100.0
        elif bottleneck_effective_ct_sec > 0:
            sum_eff_ct = sum(p.effective_cycle_sec for p in process_metrics)
            line_balance_efficiency_pct = (
                sum_eff_ct / (len(process_metrics) * bottleneck_effective_ct_sec)
            ) * 100.0

        if bn.load_ratio_pct > 0 or bottleneck_effective_ct_sec > 0:
            # 诊断参考：不限品种的设备理论总产能（保留原网络最大流 / BOM 折算最小值口径）
            unconstrained_daily_capacity, legacy_basis = _resolve_system_capacity(
                ordered_nodes, graph, process_metrics, node_caps
            )
            theoretical_daily_capacity = unconstrained_daily_capacity
            capacity_basis = legacy_basis

            # 主指标：按当前需求结构的可交付量（注水 / 最大最小公平）
            eff_catalog = catalog if catalog else [("__default__", {"__default__"}, demand)]
            deliverable = _compute_demand_deliverable(
                ordered_nodes=ordered_nodes,
                graph=graph,
                catalog=eff_catalog,
                accepted_by_node=accepted_by_node,
                explicit_by_node=explicit_by_node,
                process_metrics=process_metrics,
                bom_mults=bom_mults,
                avail_sec=avail_sec,
                products=products,
            )
            if deliverable is not None:
                theoretical_daily_capacity = deliverable["total"]
                capacity_basis = "demand_constrained"
                product_capacity = [
                    ProductCapacityOut(
                        product_name=p["product_name"],
                        daily_demand=round(p["daily_demand"], 2),
                        attainable=round(p["attainable"], 2),
                        gap=round(p["gap"], 2),
                        restricted=p["restricted"],
                        fill_rate_pct=round(p["fill_rate_pct"], 2),
                        binding_labels=p["binding_labels"],
                        note=p["note"],
                    )
                    for p in deliverable["products"]
                ]
                bottleneck_constraints = [
                    CapacityConstraintOut(
                        node_id=c["node_id"],
                        label=c["label"],
                        node_type=c["node_type"],
                        capacity_per_day=round(c["capacity_per_day"], 2),
                        required_per_day=round(c["required_per_day"], 2),
                        utilization_pct=round(min(999.9, c["utilization_pct"]), 1),
                        products=c["products"],
                        fill_rate_pct=round(c["fill_rate_pct"], 2),
                    )
                    for c in deliverable["constraints"]
                ]
            takt_attainment_pct = min(100.0, (theoretical_daily_capacity / demand) * 100.0)

    static_flow_grade = (total_lead_time_sec / total_va_sec) if total_va_sec > 0 else 0.0

    # 汇总共享工人池负荷与总人工（避免在共享池内重复累加）
    worker_pool_metrics: list[WorkerPoolMetricOut] = []
    for pool_id, pool_node in pool_nodes.items():
        pd = pool_node.data or {}
        p_label = str(pd.get("label") or pool_id)
        headcount = max(1, _to_int(pd.get("totalWorkers"), 1))
        total_operators += headcount
        allocs = pool_allocations.get(pool_id, [])
        allocated_pct = round(sum(pct for _proc_lbl, pct in allocs), 1)
        req_hc = round(allocated_pct / 100.0, 2)
        overloaded = allocated_pct > headcount * 100.0 + 1e-6
        worker_pool_metrics.append(
            WorkerPoolMetricOut(
                pool_id=pool_id,
                label=p_label,
                headcount=headcount,
                allocated_pct=allocated_pct,
                required_headcount=req_hc,
                overloaded=overloaded,
                assigned_processes=[proc_lbl for proc_lbl, _pct in allocs],
            )
        )

    # 计算多产品独立时间梯（仅当项目产品或节点明细存在 >= 2 种产品时生成）
    product_timelines = _build_product_timelines(
        ordered_nodes=ordered_nodes,
        stream_paths=stream_paths,
        start_id=start_id,
        end_id=end_id,
        bom_mults=bom_mults,
        transport_edges_by_pair=transport_edges_by_pair,
        demand=demand,
        avail_sec=avail_sec,
        products=products,
        accepted_by_node=accepted_by_node if catalog else None,
        node_prod_demands=node_prod_demands if catalog else None,
    )

    connected_ids = {n.id for n in ordered_nodes}
    warnings = validate_vsm_graph(
        graph,
        process_metrics,
        connected_ids,
        worker_pool_metrics,
        takt_time_sec=takt_time_sec,
        customer_demand_per_day=demand,
        shift_calendars=shift_calendars,
        products=products,
        takt_basis=takt_basis,
        takt_available_sec_per_day=takt_avail_sec,
        available_time_sec_per_day=avail_sec,
        takt_basis_note=takt_basis_note,
    )

    if capacity_basis == "demand_constrained":
        if unconstrained_daily_capacity > theoretical_daily_capacity + 1e-6:
            warnings.append(
                ValidationWarningOut(
                    severity="warning",
                    code="demand_constrained_capacity",
                    message=(
                        f"可交付量按当前需求结构计算：{theoretical_daily_capacity:.0f} 件/天"
                        f"（{len(product_capacity)} 个品种）；不限品种的设备理论总产能为 "
                        f"{unconstrained_daily_capacity:.0f} 件/天，仅供诊断，不用于交付决策。"
                    ),
                )
            )
        shortfalls = [p for p in product_capacity if p.gap > 1e-6]
        if shortfalls:
            detail = "；".join(
                f"{p.product_name} 需求 {p.daily_demand:.0f}、可交付 {p.attainable:.0f}"
                f"（满足率 {p.fill_rate_pct:.0f}%）、缺口 {p.gap:.0f} 件/天"
                + (f"，卡在 {'、'.join(p.binding_labels)}" if p.binding_labels else "")
                for p in shortfalls
            )
            warnings.append(
                ValidationWarningOut(
                    severity="warning",
                    code="mix_capacity_shortfall",
                    message=f"品种交付缺口：{detail}。",
                )
            )

    total_ds_nodes = sum(ds_counts.values())
    estimate_ratio = (
        round(((ds_counts["estimate"] + ds_counts["unset"]) / total_ds_nodes) * 100.0, 1)
        if total_ds_nodes > 0
        else 0.0
    )
    data_source_summary = DataSourceSummaryOut(
        system_export_count=ds_counts["system_export"],
        stopwatch_count=ds_counts["stopwatch"],
        estimate_count=ds_counts["estimate"],
        unset_count=ds_counts["unset"],
        total_nodes=total_ds_nodes,
        estimate_ratio_pct=estimate_ratio,
    )

    formula_deviations = _detect_static_formula_deviations(
        ordered_nodes=ordered_nodes,
        process_metrics=process_metrics,
        worker_pool_metrics=worker_pool_metrics,
        product_count=len(product_timelines) if product_timelines else (len(products) if products else 1),
        proc_shift_secs=proc_shift_secs,
        matrix_ratios=matrix_ratios,
        bounded_buffers=bounded_buffers,
        data_source_summary=data_source_summary,
        graph=graph,
    )

    return VsmKpiOut(
        takt_time_sec=round(takt_time_sec, 2),
        customer_demand_per_day=round(demand, 2),
        available_time_sec_per_day=round(avail_sec, 2),
        takt_available_sec_per_day=round(takt_avail_sec, 2),
        takt_basis=takt_basis,
        total_va_sec=round(total_va_sec, 2),
        total_nva_sec=round(total_nva_sec, 2),
        total_lead_time_sec=round(total_lead_time_sec, 2),
        total_lead_time_days=round(total_lead_time_days, 3),
        va_ratio_pct=round(va_ratio_pct, 3),
        total_wip_units=round(total_wip_units, 1),
        total_operators=total_operators,
        process_count=len(process_metrics),
        inventory_count=inventory_count,
        bottleneck_node_id=bottleneck_node_id,
        bottleneck_label=bottleneck_label,
        bottleneck_effective_ct_sec=round(bottleneck_effective_ct_sec, 2),
        line_balance_efficiency_pct=round(line_balance_efficiency_pct, 2),
        theoretical_daily_capacity=round(theoretical_daily_capacity, 1),
        unconstrained_daily_capacity=round(unconstrained_daily_capacity, 1),
        capacity_basis=capacity_basis,
        product_capacity=product_capacity,
        bottleneck_constraints=bottleneck_constraints,
        takt_attainment_pct=round(takt_attainment_pct, 2),
        static_flow_grade=round(static_flow_grade, 2),
        measurement_range_label=measurement_range_label,
        process_metrics=process_metrics,
        timeline_segments=timeline_segments,
        stream_timelines=stream_timelines,
        warnings=warnings,
        product_timelines=product_timelines,
        worker_pool_metrics=worker_pool_metrics,
        data_source_summary=data_source_summary,
        formula_deviations=formula_deviations,
    )


# ---------- V1.2 T2.2：多服务台 Sakasegawa / Kingman 排队估算 ----------

# 利用率达到该值时稳态排队公式发散，不给出估算
QUEUE_UNSTABLE_UTILIZATION = 0.99
# 静态告警里「定量排队倍数参考」使用的名义波动（节点没有波动数据时的中位假设）
NOMINAL_CV_A = 0.5
NOMINAL_CV_E = 0.5


def vut_queue_sec(
    cv_a: float, cv_e: float, utilization: float, machines: int, te_sec: float
) -> float | None:
    """多服务台 Sakasegawa / Kingman 排队时长（秒），稳态公式不适用时返回 ``None``。

    CT_q ≈ ((CV_a² + CV_e²) / 2) · (u^(√(2(m+1)) − 1) / (m · (1 − u))) · t_e

    - ``m = 1`` 时退化为经典 VUT 公式 ((CV_a² + CV_e²) / 2) · (u / (1 − u)) · t_e；
    - ``t_e`` 必须是**单台机**的有效加工时间（不除机台数）；
    - ``u`` ∉ (0, 0.99) 或 ``t_e <= 0`` 时不给出估算（排队发散或无负荷）。
    """
    if te_sec <= 0 or machines < 1:
        return None
    if utilization <= 0 or utilization >= QUEUE_UNSTABLE_UTILIZATION:
        return None
    expo = math.sqrt(2.0 * (machines + 1)) - 1.0
    return (
        ((cv_a**2 + cv_e**2) / 2.0)
        * (utilization**expo / (machines * (1.0 - utilization)))
        * te_sec
    )


def _detect_static_formula_deviations(
    ordered_nodes: list[VsmNode],
    process_metrics: list[ProcessMetricOut],
    worker_pool_metrics: list[WorkerPoolMetricOut],
    product_count: int,
    proc_shift_secs: list[float],
    matrix_ratios: list[tuple[str, float]],
    bounded_buffers: list[tuple[str, float]],
    data_source_summary: DataSourceSummaryOut,
    graph: VsmGraph | None = None,
) -> list[FormulaDeviationNoticeOut]:
    """主动识别多品种高频换型、强非稳态拥堵、紧耦合阻塞与估算数据占比偏高引起的静态公式偏差风险。"""
    notices: list[FormulaDeviationNoticeOut] = []

    # 1. 多品种高频换型偏差
    high_co_procs = [
        pm
        for pm in process_metrics
        if pm.effective_cycle_sec > 0
        and (pm.changeover_per_unit_sec / pm.effective_cycle_sec) >= 0.15
    ]
    low_epei_procs = (
        [pm for pm in process_metrics if pm.changeover_time_sec > 0 and 0 < pm.epei_days <= 0.5]
        if product_count >= 2
        else []
    )
    wide_matrices = [(lbl, r) for lbl, r in matrix_ratios if r >= 2.0]
    if high_co_procs or low_epei_procs or wide_matrices:
        reasons: list[str] = []
        max_co_share = 0.0
        for pm in high_co_procs:
            share = (pm.changeover_per_unit_sec / pm.effective_cycle_sec) * 100.0
            max_co_share = max(max_co_share, share)
            reasons.append(f"工序「{pm.label}」单件换型分摊占有效周期 {share:.1f}%")
        if low_epei_procs:
            reasons.append(
                f"多品种({product_count}类)混线下「{low_epei_procs[0].label}」等 EPEI ≤ 0.5 天"
            )
        if wide_matrices:
            lbl, r = max(wide_matrices, key=lambda x: x[1])
            reasons.append(f"「{lbl}」换型矩阵高低切换比达 {r:.1f} 倍")
        is_high = max_co_share >= 25.0 or any(r >= 3.0 for _, r in wide_matrices)
        notices.append(
            FormulaDeviationNoticeOut(
                code="high_changeover_mix",
                severity="high" if is_high else "warning",
                title="多品种高频换型：批次均摊公式存在偏差",
                estimated_bias_range="静态均摊公式对有效周期与前置期偏差约 ±15%–35%（序列聚集换型时可能低估前置期 20%–45%）",
                trigger_reason="；".join(reasons),
                recommendation="建议开启「离散仿真」按混线序列与换型矩阵复核真实换型占比，并评估 OXOX 均衡或 SMED 降换型。",
            )
        )

    # 2. 强非稳态与逼近满载排队拥堵偏差
    over_100 = [pm for pm in process_metrics if pm.load_ratio_pct > 100.0]
    high_load = [
        pm
        for pm in process_metrics
        if pm.load_ratio_pct >= 85.0 or (pm.uptime_pct < 90.0 and pm.load_ratio_pct >= 75.0)
    ]
    tight_pools = [
        wp
        for wp in worker_pool_metrics
        if wp.overloaded or wp.allocated_pct >= wp.headcount * 90.0
    ]
    shift_ratio = (
        max(proc_shift_secs) / min(proc_shift_secs)
        if len(proc_shift_secs) >= 2 and min(proc_shift_secs) > 0
        else 1.0
    )
    if high_load or tight_pools or shift_ratio >= 1.3:
        reasons = []
        if over_100:
            worst = max(over_100, key=lambda x: x.load_ratio_pct)
            reasons.append(f"瓶颈「{worst.label}」静负荷率 {worst.load_ratio_pct:.1f}% (>100%)")
        elif high_load:
            worst = max(high_load, key=lambda x: x.load_ratio_pct)
            reasons.append(f"工序「{worst.label}」处于高负荷波动区（负荷 {worst.load_ratio_pct:.1f}%，可用率 {worst.uptime_pct:.0f}%）")
        if tight_pools:
            wp = tight_pools[0]
            reasons.append(f"共享工人池「{wp.label}」分配负荷 {wp.allocated_pct:.0f}% / {wp.headcount} 人")
        if shift_ratio >= 1.3:
            reasons.append(f"跨工序班次有效工时极差比达 {shift_ratio:.2f}x（间歇停开易致 WIP 周期积压）")
        # V1.2 T2.2：给高负荷工序追加定量排队倍数参考（保留原 code，兼容既有测试）
        for pm in sorted(high_load, key=lambda x: x.load_ratio_pct, reverse=True)[:2]:
            machines = max(1, int(pm.machines))
            # effective_cycle_sec 已除机台数，VUT 需要单台机的有效加工时间
            te_per_machine = pm.effective_cycle_sec * machines
            queue_sec = vut_queue_sec(
                NOMINAL_CV_A, NOMINAL_CV_E, pm.load_ratio_pct / 100.0, machines, te_per_machine
            )
            if queue_sec is None or te_per_machine <= 0:
                continue
            reasons.append(
                f"按名义波动（CV_a=CV_e=0.5）估算，工序「{pm.label}」排队约为其有效加工时间的 "
                f"{queue_sec / te_per_machine:.1f} 倍"
            )
        if over_100 or any(wp.overloaded for wp in tight_pools):
            bias = "产线在制品持续发散，稳态利特尔法则失效，实际前置期可能高于静态测算 50% 以上"
            sev: Literal["info", "warning", "high"] = "high"
        else:
            bias = "排队等待呈非线性陡增，静态均值公式可能低估实际前置期与 P95 交付周期 20%–60%"
            sev = "warning"
        notices.append(
            FormulaDeviationNoticeOut(
                code="non_steady_state",
                severity=sev,
                title="强非稳态排队：稳态均值公式易低估交付期",
                estimated_bias_range=bias,
                trigger_reason="；".join(reasons),
                recommendation="建议使用「离散仿真」观察 WIP 爬坡曲线与 P95 前置期，勿直接用静态平均交期承诺客户。",
            )
        )

    # 3. 紧耦合 / 潜在严重阻塞偏差（仅按真实物料连线检查无缓冲直连工序对）
    pm_map = {pm.node_id: pm for pm in process_metrics}
    tight_pairs: list[str] = []
    if graph is not None:
        seen_pairs: set[tuple[str, str]] = set()
        for edge in graph.edges:
            if str((edge.data or {}).get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
                continue
            if edge.source in pm_map and edge.target in pm_map and edge.source != edge.target:
                pair = (edge.source, edge.target)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                pu, pv = pm_map[edge.source], pm_map[edge.target]
                if pu.effective_cycle_sec > 0 and (
                    pv.effective_cycle_sec / pu.effective_cycle_sec >= 1.25
                    or pv.load_ratio_pct - pu.load_ratio_pct >= 15.0
                ):
                    tight_pairs.append(f"「{pu.label} → {pv.label}」无缓冲直连且下游更慢")
    if bounded_buffers or tight_pairs:
        reasons = [f"缓冲「{lbl}」容量仅 {days:.2f} 天需求" for lbl, days in bounded_buffers[:2]]
        reasons.extend(tight_pairs[:2])
        notices.append(
            FormulaDeviationNoticeOut(
                code="severe_blocking",
                severity="warning",
                title="紧耦合或窄缓冲：存在上游阻塞传播风险",
                estimated_bias_range="静态单工位产能未计入下游满仓阻塞传播，实际日产出可能低于静态理论产能 10%–25%",
                trigger_reason="；".join(reasons),
                recommendation="建议运行离散仿真核对上游「阻塞占比 (blocked%)」，并为高耦合工位校核合理 FIFO/超市容量。",
            )
        )

    # 4. 估算数据占比偏高置信度提示
    if data_source_summary.total_nodes >= 2 and data_source_summary.estimate_ratio_pct >= 50.0:
        est_n = data_source_summary.estimate_count + data_source_summary.unset_count
        notices.append(
            FormulaDeviationNoticeOut(
                code="estimate_heavy",
                severity="info",
                title="输入参数以估算/未标注为主，结论不确定度偏高",
                estimated_bias_range=f"经验估算与未标注节点占 {data_source_summary.estimate_ratio_pct:.0f}%（{est_n}/{data_source_summary.total_nodes}），输入口径误差可传导 ±15%–30% KPI 波动",
                trigger_reason="半数以上物流或工序节点尚未绑定 MES/ERP 系统导出或现场秒表实测来源",
                recommendation="优先在瓶颈工序与关键缓冲仓开展现场秒表测定或导入 ERP/MES 历史统计。",
            )
        )

    return notices


def _build_product_timelines(
    ordered_nodes: list[VsmNode],
    stream_paths: list[list[VsmNode]],
    start_id: str | None,
    end_id: str | None,
    bom_mults: dict[str, float],
    transport_edges_by_pair: dict[tuple[str, str], list[tuple[str, str, float]]],
    demand: float,
    avail_sec: float,
    products: list[ProductOut] | None,
    accepted_by_node: dict[str, set[str]] | None = None,
    node_prod_demands: dict[str, dict[str, float]] | None = None,
) -> list[ProductTimelineOut]:
    """为多产品场景生成各 SKU 独立的价值流时间梯（仅筛选该产品被允许通过的路径）。"""
    prod_specs: list[tuple[str, set[str], float, float]] = []
    if products and len(products) >= 2:
        total_mix = sum(max(0.01, float(p.mix_ratio)) for p in products)
        for p in products:
            share = max(0.01, float(p.mix_ratio)) / total_mix
            p_dem = float(p.daily_demand) if p.daily_demand > 0 else demand * share
            aliases = {k for k in (p.name, p.sku_code, p.id) if k}
            prod_specs.append((p.name, aliases, max(p_dem, 1e-6), share))
    else:
        seen_names: list[str] = []
        for node in ordered_nodes:
            entries = (node.data or {}).get("productEntries")
            if isinstance(entries, list):
                for row in entries:
                    if isinstance(row, dict):
                        pn = str(row.get("productName") or "").strip()
                        if pn and pn not in seen_names:
                            seen_names.append(pn)
        if len(seen_names) >= 2:
            share = 1.0 / len(seen_names)
            for pn in seen_names:
                prod_specs.append((pn, {pn}, max(demand * share, 1e-6), share))

    if len(prod_specs) < 2:
        return []

    timelines: list[ProductTimelineOut] = []
    for p_name, aliases, p_dem, p_share in prod_specs:
        best_choice: tuple[float, float, list[TimelineSegmentOut]] | None = None

        for full_path in stream_paths:
            if accepted_by_node and not all(
                p_name in accepted_by_node.get(n.id, {p_name}) for n in full_path
            ):
                continue
            measured_path = _slice_path_for_measurement(full_path, start_id, end_id)
            if not measured_path:
                continue
            p_va = 0.0
            p_nva = 0.0
            segs: list[TimelineSegmentOut] = []

            for idx, node in enumerate(measured_path):
                data = node.data or {}
                label = str(data.get("label") or node.id)
                node_mult = bom_mults.get(node.id, 1.0)
                routed_p = (
                    node_prod_demands.get(node.id, {}).get(p_name)
                    if node_prod_demands is not None
                    else None
                )
                effective_p_dem = routed_p if (routed_p is not None and routed_p > 0) else p_dem
                node_p_dem = max(effective_p_dem * node_mult, 1e-6)
                entries = data.get("productEntries")
                matched_row: dict | None = None
                if isinstance(entries, list):
                    for row in entries:
                        if isinstance(row, dict) and str(row.get("productName") or "").strip() in aliases:
                            matched_row = row
                            break

                if node.type in {"process", "assembly_process"}:
                    base_ct = max(0.0, _to_float(data.get("cycleTimeSec"), 0.0))
                    ct = (
                        max(0.0, _to_float(matched_row.get("cycleTimeSec"), base_ct))
                        if matched_row is not None
                        else base_ct
                    )
                    va_sec = ct
                    is_va = bool(data.get("isValueAdding", True))
                    if is_va:
                        p_va += va_sec
                    else:
                        p_nva += va_sec
                    segs.append(
                        TimelineSegmentOut(
                            id=node.id,
                            label=label,
                            kind="va" if is_va else "nva",
                            node_type=node.type,
                            duration_sec=round(va_sec, 2),
                            duration_days=round(va_sec / avail_sec, 5),
                            quantity=None,
                        )
                    )

                elif node.type == "lead_process":
                    lt_min = _to_float(data.get("leadTimeMin"), -1.0)
                    lead_sec = max(0.0, lt_min * 60.0) if lt_min >= 0 else max(0.0, _to_float(data.get("leadTimeSec"), 0.0))
                    is_va = bool(data.get("isValueAdding", True))
                    if lead_sec > 0:
                        if is_va:
                            p_va += lead_sec
                        else:
                            p_nva += lead_sec
                        segs.append(
                            TimelineSegmentOut(
                                id=node.id,
                                label=label,
                                kind="va" if is_va else "nva",
                                node_type="lead_process",
                                duration_sec=round(lead_sec, 2),
                                duration_days=round(lead_sec / avail_sec, 5),
                                quantity=None,
                            )
                        )

                elif node.type in {"inventory", "supermarket", "fifo_lane"}:
                    if matched_row is not None and "quantity" in matched_row:
                        p_qty = max(0.0, _to_float(matched_row.get("quantity"), 0.0))
                    elif isinstance(entries, list) and entries:
                        qty_sum = sum(max(0.0, _to_float(r.get("quantity"), 0.0)) for r in entries if isinstance(r, dict))
                        p_qty = (qty_sum if qty_sum > 0 else max(0.0, _to_float(data.get("quantity"), 0.0))) * p_share
                    else:
                        p_qty = max(0.0, _to_float(data.get("quantity"), 0.0)) * p_share
                    delay_sec = max(0.0, _to_float(data.get("delayTimeSec"), 0.0))
                    wait_days = p_qty / node_p_dem
                    wait_sec = wait_days * avail_sec + delay_sec
                    p_nva += wait_sec
                    segs.append(
                        TimelineSegmentOut(
                            id=node.id,
                            label=label,
                            kind="nva",
                            node_type=node.type,
                            duration_sec=round(wait_sec, 2),
                            duration_days=round(wait_sec / avail_sec, 3),
                            quantity=round(p_qty, 1),
                        )
                    )

                elif node.type in {"transport_node", "internal_transport"}:
                    t_min = _to_float(data.get("transportationTimeMin"), -1.0)
                    if t_min > 0:
                        transit_sec = t_min * 60.0
                        transit_days = transit_sec / avail_sec
                    else:
                        transit_days = max(0.0, _to_float(data.get("transitDays"), 0.5))
                        transit_sec = transit_days * avail_sec
                    if transit_sec > 0:
                        p_nva += transit_sec
                        segs.append(
                            TimelineSegmentOut(
                                id=node.id,
                                label=label,
                                kind="nva",
                                node_type=node.type,
                                duration_sec=round(transit_sec, 2),
                                duration_days=round(transit_days, 3),
                                quantity=None,
                            )
                        )

                if idx + 1 < len(measured_path):
                    nxt_node = measured_path[idx + 1]
                    for edge_id, edge_label, transit_days in transport_edges_by_pair.get((node.id, nxt_node.id), []):
                        transit_sec = transit_days * avail_sec
                        p_nva += transit_sec
                        segs.append(
                            TimelineSegmentOut(
                                id=edge_id,
                                label=edge_label,
                                kind="nva",
                                node_type="transport",
                                duration_sec=round(transit_sec, 2),
                                duration_days=round(transit_days, 3),
                                quantity=None,
                            )
                        )

            if not segs:
                continue
            if best_choice is None or (p_va + p_nva, p_va) > (best_choice[0] + best_choice[1], best_choice[0]):
                best_choice = (p_va, p_nva, segs)

        if best_choice is None:
            continue
        p_va, p_nva, segs = best_choice
        p_plt = p_va + p_nva
        p_va_ratio = (p_va / p_plt) * 100.0 if p_plt > 0 else 0.0
        p_flow_grade = (p_plt / p_va) if p_va > 0 else 0.0
        timelines.append(
            ProductTimelineOut(
                product_name=p_name,
                daily_demand=round(p_dem, 1),
                total_va_sec=round(p_va, 2),
                total_nva_sec=round(p_nva, 2),
                total_lead_time_days=round(p_plt / avail_sec, 3),
                va_ratio_pct=round(p_va_ratio, 2),
                static_flow_grade=round(p_flow_grade, 2),
                segments=segs,
            )
        )

    return timelines


def validate_vsm_graph(
    graph: VsmGraph,
    process_metrics: list[ProcessMetricOut],
    connected_ids: set[str],
    worker_pool_metrics: list[WorkerPoolMetricOut] | None = None,
    *,
    takt_time_sec: float | None = None,
    customer_demand_per_day: float | None = None,
    shift_calendars: dict[str, float] | None = None,
    products: list[ProductOut] | None = None,
    takt_basis: str | None = None,
    takt_available_sec_per_day: float | None = None,
    available_time_sec_per_day: float | None = None,
    takt_basis_note: str | None = None,
) -> list[ValidationWarningOut]:
    """对标 SimVSM ModelValidator：检查价值流建模完整性与参数合理性。"""
    warnings: list[ValidationWarningOut] = []
    node_types = {n.type for n in graph.nodes}

    if "customer" not in node_types:
        warnings.append(
            ValidationWarningOut(
                severity="warning",
                code="missing_customer",
                message="画布缺少「客户」节点，无法明确外部交付节拍来源",
            )
        )
    if "supplier" not in node_types:
        warnings.append(
            ValidationWarningOut(
                severity="warning",
                code="missing_supplier",
                message="画布缺少「供应商」节点，建议补充供货周期与批量",
            )
        )

    material_types = {
        "supplier",
        "customer",
        "process",
        "assembly_process",
        "lead_process",
        "inventory",
        "supermarket",
        "fifo_lane",
        "transport_node",
        "internal_transport",
    }
    for node in graph.nodes:
        label = str(node.data.get("label") or node.id)
        if shift_calendars is not None:
            cal_id = str((node.data or {}).get("shiftCalendarId") or "").strip()
            if cal_id and cal_id not in shift_calendars:
                warnings.append(
                    ValidationWarningOut(
                        severity="warning",
                        node_id=node.id,
                        code="missing_shift_calendar",
                        message=f"节点「{label}」引用的班次日历已不存在，当前回退使用方案默认工时",
                    )
                )
        if node.type in material_types and node.id not in connected_ids:
            warnings.append(
                ValidationWarningOut(
                    severity="warning",
                    node_id=node.id,
                    code="orphan_node",
                    message=f"「{label}」未连入物料流，不计入时序图与仿真",
                )
            )
        if node.type in {"process", "assembly_process"}:
            ct = _to_float(node.data.get("cycleTimeSec"), 0.0)
            entries = node.data.get("productEntries")
            has_entry_ct = isinstance(entries, list) and len(entries) > 0
            if ct <= 0 and not has_entry_ct:
                warnings.append(
                    ValidationWarningOut(
                        severity="error",
                        node_id=node.id,
                        code="zero_cycle_time",
                        message=f"工序「{label}」周期时间 CT ≤ 0，请核对节拍参数",
                    )
                )
            # 整改 A5（P1-06）：良率 ≤ 0 或报废率 ≥ 100% 时静态产能按 0 计，显式告警而不是静默兜底
            _yld_pct = _resolve_process_product_entries(node.data, None)[1]
            if _node_good_yield_degenerate(node.data, _yld_pct):
                warnings.append(
                    ValidationWarningOut(
                        severity="error",
                        node_id=node.id,
                        code="zero_good_yield",
                        message=f"工序「{label}」良率 ≤ 0 或报废率 ≥ 100%，不产出任何合格品，静态产能按 0 计",
                    )
                )
        elif node.type == "supermarket":
            max_cap = _to_float(node.data.get("maxCapacity"), 0.0)
            reorder = _to_float(node.data.get("reorderPoint"), 0.0)
            safety = _to_float(node.data.get("safetyStock"), 0.0)
            if max_cap > 0 and (reorder > max_cap or safety > max_cap):
                warnings.append(
                    ValidationWarningOut(
                        severity="error",
                        node_id=node.id,
                        code="supermarket_limit_conflict",
                        message=f"超市「{label}」补货点或安全库存大于最大容量上限",
                    )
                )

    for pm in process_metrics:
        if pm.exceeds_takt:
            if (
                takt_time_sec is not None
                and pm.node_takt_time_sec > 0
                and abs(pm.node_takt_time_sec - takt_time_sec) > 0.05
            ):
                msg = (
                    f"工序「{pm.label}」有效周期 {pm.effective_cycle_sec:.2f}s 超出本工序节拍 "
                    f"{pm.node_takt_time_sec:.2f}s（客户节拍 {takt_time_sec:.2f}s，BOM/良率倍率 {pm.bom_multiplier:g}），"
                    f"负荷 {pm.load_ratio_pct:.0f}%"
                )
            else:
                msg = f"工序「{pm.label}」有效周期 {pm.effective_cycle_sec}s 超出客户节拍（负荷 {pm.load_ratio_pct:.0f}%）"
            warnings.append(
                ValidationWarningOut(
                    severity="warning",
                    node_id=pm.node_id,
                    code="exceeds_takt",
                    message=msg,
                )
            )

    if customer_demand_per_day is not None:
        cust_demands = [
            _to_float((n.data or {}).get("dailyDemand"), 0.0)
            for n in graph.nodes
            if n.type == "customer" and n.id in connected_ids
        ]
        valid_cust_demands = [d for d in cust_demands if d > 0]
        if valid_cust_demands and abs(sum(valid_cust_demands) - customer_demand_per_day) > 0.5:
            warnings.append(
                ValidationWarningOut(
                    severity="warning",
                    code="demand_mismatch",
                    message=(
                        f"客户节点日需求之和（{sum(valid_cust_demands):g} 件/天）与方案参数"
                        f"（{customer_demand_per_day:g} 件/天）不一致，节拍计算当前按方案参数执行"
                    ),
                )
            )
        if products and len(products) >= 2:
            prod_sum = sum(float(p.daily_demand) for p in products if p.daily_demand > 0)
            if prod_sum > 0 and abs(prod_sum - customer_demand_per_day) > max(
                0.5, customer_demand_per_day * 0.01
            ):
                warnings.append(
                    ValidationWarningOut(
                        severity="warning",
                        code="product_demand_mismatch",
                        message=(
                            f"多产品需求合计（{prod_sum:g} 件/天）与方案总需求"
                            f"（{customer_demand_per_day:g} 件/天）不一致"
                        ),
                    )
                )

    m_starts = [
        n for n in graph.nodes
        if str((n.data or {}).get("measurementPoint") or "none") in {"start", "both"}
    ]
    m_ends = [
        n for n in graph.nodes
        if str((n.data or {}).get("measurementPoint") or "none") in {"end", "both"}
    ]
    if (m_starts or m_ends) and not (len(m_starts) == 1 and len(m_ends) == 1):
        warnings.append(
            ValidationWarningOut(
                severity="warning",
                code="measurement_point_incomplete",
                message=f"度量起终点需成对设置（当前起点 {len(m_starts)} 个、终点 {len(m_ends)} 个），未成对前将统计全线指标",
            )
        )

    if worker_pool_metrics:
        for wp in worker_pool_metrics:
            if wp.overloaded:
                warnings.append(
                    ValidationWarningOut(
                        severity="warning",
                        node_id=wp.pool_id,
                        code="worker_overload",
                        message=(
                            f"共享工人池「{wp.label}」分配负荷达 {wp.allocated_pct:.0f}%，"
                            f"超出配置人数 {wp.headcount} 人（需 {wp.required_headcount:.2f} 人）"
                        ),
                    )
                )

    # #32：顶层客户节拍的工时来源提示（仅在客户节点绑定班次日历时给出）
    if takt_basis and takt_basis != "alternative_default":
        if takt_basis_note:
            warnings.append(
                ValidationWarningOut(
                    severity="warning",
                    code="takt_basis_customer_calendar_mixed",
                    message=takt_basis_note,
                )
            )
        if (
            takt_available_sec_per_day is not None
            and available_time_sec_per_day is not None
            and abs(takt_available_sec_per_day - available_time_sec_per_day) > 1e-6
        ):
            warnings.append(
                ValidationWarningOut(
                    severity="warning",
                    code="takt_basis_customer_calendar",
                    message=(
                        f"顶层客户节拍按客户节点绑定的班次日历计算（日有效工时 "
                        f"{takt_available_sec_per_day:.0f} 秒/天），与方案默认工时 "
                        f"{available_time_sec_per_day:.0f} 秒/天不一致；方案默认工时仍用于"
                        "未绑定日历的节点与离散仿真。"
                    ),
                )
            )

    return warnings
