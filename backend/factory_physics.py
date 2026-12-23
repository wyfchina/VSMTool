"""工厂物理学（Factory Physics）流动诊断引擎（V1.1.1 计量正确性修复）。

统一计量边界（与 DES 的 ``flow_boundaries`` 同口径）：
- manufacturing：首道工序入口 → 末端工序出口，不含原料入口缓冲与成品缓冲；
- delivery：供应商入库 / 首工序投料 → 客户发货（含欠交补交），覆盖全图缓冲与全部工序；
- custom_range：度量起点 → 度量终点之间的诱导子图（终点为缓冲时不含该缓冲）。

静态侧按文档 2.2 计算：单件有效加工时间 t_e、原始流程时间 T0（有效 / 净）、
瓶颈速率 r_b（单品种取边界内网络最大流，多品种取固定配比满载上限 λmax × D）、临界在制品 W0。
动态侧只复用与请求边界身份（类型、起止、包含节点）完全一致、且统计口径为
``FLOW_BASIS_CURRENT`` 的仿真结果；历史结果（缺新字段 / 旧口径）按旧口径降级展示，
不参与流量守恒与利特尔检验。V1.1.1 只输出基础诊断规则与当前 WIP 下的三类基准点，
三条基准曲线与波动性拆解留给 V1.2。

V1.1.1 独立审核整改（见 docs/factory-physics-dev-plan.md）：
- T1.9 无输入快照且无法核验输入一致性时，不使用历史仿真运行点，只按当前画布做静态诊断；
- T1.10 r_b / T0 / TH / CT 换算统一使用 ``effective_available_time_sec_per_day``；
- T1.12 无流动时间样本时 P50 / P95 返回空值，不再用反推值填充；
- T1.13 合格 / 报废 / 全部离界件的流动时间与样本量各自独立；
- T1.14 样本覆盖率低于阈值时与结论可信度分离（``insufficient_evidence``）；
- T1.15 内部无单位转换的自定义子段按该子段实际零件单位计量。

V1.1.1 收尾复审整改：
- A 有效工时唯一规则：该次仿真实际采用的有效工时 > 输入快照记录的班次覆盖工时 > 画布可用工时；
- B 旧口径（legacy）结果只读展示：不参与当前基准比较（``benchmark_at_current_wip`` 为空），
  也不参与瓶颈、过量投料、阻塞与饥饿等依赖仿真工序统计的动态诊断。
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Literal

from backend.kpi_engine import (
    MATERIAL_FLOW_KINDS,
    _build_product_catalog,
    _collect_node_capacities,
    _compute_bom_multipliers,
    _network_max_flow,
    _order_material_nodes,
    _propagate_product_demands,
    _resolve_foreign_occupancy_sec,
    _resolve_measurement_endpoints,
    _resolve_node_accepted_products,
    _to_float,
    calculate_vsm_kpis,
)
from backend.schemas import (
    BenchmarkAtWipOut,
    CurveApplicabilityOut,
    FlowBalanceOut,
    FlowBoundaryKind,
    FlowBoundarySimStatsOut,
    FlowCoreMetricsOut,
    FlowDiagnosticFindingOut,
    FlowDiagnosticsOut,
    LittlesLawCheckOut,
    ProcessMetricOut,
    ProductOut,
    SimulationResultOut,
    VsmGraph,
    VsmKpiOut,
    VsmNode,
)

PROCESS_TYPES = frozenset({"process", "assembly_process", "lead_process"})
BUFFER_TYPES = frozenset({"inventory", "supermarket", "fifo_lane"})
FLOW_TYPES = PROCESS_TYPES | BUFFER_TYPES
MAX_PATHS = 200

# 边界统计口径：只有当前口径的仿真结果才允许做守恒与利特尔检验
FLOW_BASIS_CURRENT = "v1.1.2_local_units_conservation"

# 流动时间样本覆盖率阈值：低于该值时样本不足以代表统计期内的离界件，
# 不给出一致 / 稳态 / 不一致结论（V1.1.1 审核 T1.14）
CT_COVERAGE_SUFFICIENT_THRESHOLD = 0.9
# 期初 / 期末在制品漂移阈值：超过该值视为「在制品变化明显」的直接证据
WIP_DRIFT_EVIDENCE_THRESHOLD = 0.15

_BOUNDARY_LABELS = {
    "manufacturing": "制造边界（首道工序入口 → 末端工序出口）",
    "delivery": "交付边界（供应商入库 → 客户发货）",
}


# ---------- 物料流网络（穿透供应商 / 运输 / 客户等非流程节点，与 DES 一致） ----------


@dataclass
class _FlowNet:
    """流程节点（工序 + 缓冲）构成的有向网络。"""

    nodes: list[VsmNode]
    node_map: dict[str, VsmNode]
    succ: dict[str, list[str]]
    pred: dict[str, list[str]]
    # (上游节点, 下游工序) -> 下游每产出一件需要消耗的上游件数
    bom_req: dict[tuple[str, str], float]


def _node_label(node: VsmNode) -> str:
    return str((node.data or {}).get("label") or node.id)


def _build_flow_net(graph: VsmGraph, ordered_nodes: list[VsmNode]) -> _FlowNet:
    flow_nodes = [n for n in ordered_nodes if n.type in FLOW_TYPES]
    flow_ids = {n.id for n in flow_nodes}
    all_map = {n.id: n for n in ordered_nodes}

    raw_adj: dict[str, list[str]] = defaultdict(list)
    explicit_bom: dict[tuple[str, str], float] = {}
    seen: set[tuple[str, str]] = set()
    for edge in graph.edges:
        if str(edge.data.get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source not in all_map or edge.target not in all_map or edge.source == edge.target:
            continue
        pair = (edge.source, edge.target)
        if pair in seen:
            continue
        seen.add(pair)
        raw_adj[edge.source].append(edge.target)
        raw = (edge.data or {}).get("bomMultiplier")
        if raw is not None and raw != "":
            parsed = _to_float(raw, -1.0)
            if parsed > 0:
                explicit_bom[pair] = max(0.1, parsed)
    for u in raw_adj:
        raw_adj[u].sort(key=lambda nid: (all_map[nid].position.y, all_map[nid].position.x, nid))

    def _reach_next_flows(start_id: str) -> list[str]:
        found: list[str] = []
        visited: set[str] = set()
        queue: deque[str] = deque(raw_adj.get(start_id, []))
        while queue:
            curr = queue.popleft()
            if curr in visited:
                continue
            visited.add(curr)
            if curr in flow_ids:
                found.append(curr)
                continue
            for nxt in raw_adj.get(curr, []):
                if nxt not in visited:
                    queue.append(nxt)
        found.sort(key=lambda nid: (all_map[nid].position.y, all_map[nid].position.x, nid))
        return found

    succ = {n.id: _reach_next_flows(n.id) for n in flow_nodes}
    pred: dict[str, list[str]] = {n.id: [] for n in flow_nodes}
    for u, vs in succ.items():
        for v in vs:
            pred[v].append(u)

    bom_req: dict[tuple[str, str], float] = {}
    for u, vs in succ.items():
        for v in vs:
            tgt = all_map[v]
            if (u, v) in explicit_bom:
                bom_req[(u, v)] = explicit_bom[(u, v)]
            elif tgt.type == "assembly_process":
                bom_req[(u, v)] = max(0.1, _to_float((tgt.data or {}).get("bomMultiplier"), 2.0))
            elif tgt.type == "process":
                bom_req[(u, v)] = max(0.1, _to_float((tgt.data or {}).get("bomMultiplier"), 1.0))
            else:
                bom_req[(u, v)] = 1.0
    return _FlowNet(
        nodes=flow_nodes,
        node_map={n.id: n for n in flow_nodes},
        succ=succ,
        pred=pred,
        bom_req=bom_req,
    )


def _buffer_has_downstream_process(net: _FlowNet, bid: str, seen: set[str] | None = None) -> bool:
    seen = seen if seen is not None else set()
    if bid in seen:
        return False
    seen.add(bid)
    for nxt in net.succ.get(bid, []):
        if net.node_map[nxt].type in PROCESS_TYPES:
            return True
        if _buffer_has_downstream_process(net, nxt, seen):
            return True
    return False


def _buffer_has_upstream_process(net: _FlowNet, bid: str, seen: set[str] | None = None) -> bool:
    seen = seen if seen is not None else set()
    if bid in seen:
        return False
    seen.add(bid)
    for prev in net.pred.get(bid, []):
        if net.node_map[prev].type in PROCESS_TYPES:
            return True
        if _buffer_has_upstream_process(net, prev, seen):
            return True
    return False


def _compute_unit_factors(net: _FlowNet) -> dict[str, float]:
    """各节点单件折合成品数（与 DES ``_compute_bom_unit_factors`` 同算法）。

    自末端向上游传播：末端工序产出 1 件成品；缓冲单件 = 下游工序系数 × BOM 消耗配比；
    工序在机件 = 其产出节点的系数（产出直接进入下游工序时同样要乘该边的 BOM 配比）。
    多条下游支路时取第一条，未被覆盖的节点按 1.0。
    """
    proc_ids = [n.id for n in net.nodes if n.type in PROCESS_TYPES]
    buf_ids = [n.id for n in net.nodes if n.type in BUFFER_TYPES]
    buf_factor: dict[str, float | None] = dict.fromkeys(buf_ids)
    proc_factor: dict[str, float | None] = dict.fromkeys(proc_ids)

    for pid in proc_ids:
        outs = net.succ.get(pid, [])
        if not outs or all(not _buffer_has_downstream_process(net, ob) for ob in outs):
            proc_factor[pid] = 1.0

    for _ in range(len(proc_ids) + len(buf_ids) + 2):
        changed = False
        for pid in proc_ids:
            if proc_factor[pid] is None:
                for ob in net.succ.get(pid, []):
                    if ob in buf_factor:
                        if buf_factor[ob] is not None:
                            proc_factor[pid] = buf_factor[ob]
                            changed = True
                            break
                    elif ob in proc_factor and proc_factor[ob] is not None:
                        # 工序直连工序：产出件按该边 BOM 配比被下游消耗
                        proc_factor[pid] = proc_factor[ob] * net.bom_req.get((pid, ob), 1.0)
                        changed = True
                        break
            pf = proc_factor[pid]
            if pf is None:
                continue
            for ib in net.pred.get(pid, []):
                qty = net.bom_req.get((ib, pid), 1.0)
                if ib in buf_factor:
                    if buf_factor[ib] is None:
                        buf_factor[ib] = pf * qty
                        changed = True
                elif ib in proc_factor and proc_factor[ib] is None:
                    proc_factor[ib] = pf * qty
                    changed = True
        for bid in buf_ids:
            if buf_factor[bid] is None and not _buffer_has_downstream_process(net, bid):
                buf_factor[bid] = 1.0
                changed = True
        if not changed:
            break

    factors: dict[str, float] = {}
    for nid, val in {**buf_factor, **proc_factor}.items():
        factors[nid] = val if val is not None else 1.0
    return factors


def _buffer_quantity(node: VsmNode) -> float:
    """缓冲节点当前库存件数（与 kpi_engine 口径一致）。"""
    data = node.data or {}
    entries = data.get("productEntries")
    if isinstance(entries, list) and entries:
        qty_sum = sum(
            max(0.0, _to_float(r.get("quantity"), 0.0)) for r in entries if isinstance(r, dict)
        )
        if qty_sum > 0:
            return qty_sum
    return max(0.0, _to_float(data.get("quantity"), 0.0))


# ---------- 边界提取 ----------


@dataclass
class _Boundary:
    kind: str
    label: str
    fallback_reason: str | None
    process_ids: list[str]
    buffer_ids: list[str]
    # 自定义区间的度量起点 / 终点节点 ID（制造 / 交付边界为空）
    start_id: str | None = None
    end_id: str | None = None

    @property
    def node_ids(self) -> set[str]:
        return set(self.process_ids) | set(self.buffer_ids)


def _manufacturing_boundary(net: _FlowNet) -> _Boundary:
    process_ids = [n.id for n in net.nodes if n.type in PROCESS_TYPES]
    buffer_ids = [
        n.id
        for n in net.nodes
        if n.type in BUFFER_TYPES
        and _buffer_has_upstream_process(net, n.id)
        and _buffer_has_downstream_process(net, n.id)
    ]
    return _Boundary("manufacturing", _BOUNDARY_LABELS["manufacturing"], None, process_ids, buffer_ids)


def _delivery_boundary(net: _FlowNet) -> _Boundary:
    process_ids = [n.id for n in net.nodes if n.type in PROCESS_TYPES]
    buffer_ids = [n.id for n in net.nodes if n.type in BUFFER_TYPES]
    return _Boundary("delivery", _BOUNDARY_LABELS["delivery"], None, process_ids, buffer_ids)


def _induced_subgraph_boundary(net: _FlowNet, start_id: str, end_id: str) -> _Boundary | None:
    """度量起点 → 终点的诱导子图；终点为缓冲时不含该缓冲（与 DES 一致）。"""

    def _walk(seed: str, adjacency: dict[str, list[str]]) -> set[str]:
        seen = {seed}
        stack = [seed]
        while stack:
            cur = stack.pop()
            for nxt in adjacency.get(cur, []):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen

    inside = _walk(start_id, net.succ) & _walk(end_id, net.pred)
    if not inside:
        return None
    end_is_buffer = net.node_map[end_id].type in BUFFER_TYPES
    process_ids = [n.id for n in net.nodes if n.id in inside and n.type in PROCESS_TYPES]
    buffer_ids = [
        n.id
        for n in net.nodes
        if n.id in inside and n.type in BUFFER_TYPES and not (end_is_buffer and n.id == end_id)
    ]
    if not process_ids:
        return None
    label = f"自定义区间（{_node_label(net.node_map[start_id])} → {_node_label(net.node_map[end_id])}）"
    return _Boundary("custom_range", label, None, process_ids, buffer_ids, start_id, end_id)


def _extract_boundary(
    net: _FlowNet,
    kind: str,
    subrange_start_id: str | None,
    subrange_end_id: str | None,
) -> _Boundary:
    if kind == "delivery":
        return _delivery_boundary(net)
    if kind == "manufacturing":
        return _manufacturing_boundary(net)

    # custom_range：显式子区间优先，其次取画布上的度量起终点
    if subrange_start_id or subrange_end_id:
        if not (subrange_start_id and subrange_end_id):
            raise ValueError("指定子区间时必须同时给出起点与终点节点")
        for nid in (subrange_start_id, subrange_end_id):
            if nid not in net.node_map:
                raise ValueError(f"子区间节点「{nid}」不在物料流中")
        sub = _induced_subgraph_boundary(net, subrange_start_id, subrange_end_id)
        if sub is None:
            raise ValueError("指定的子区间起点无法到达终点")
        return sub

    start_id, end_id, _label = _resolve_measurement_endpoints(net.nodes)
    if start_id and end_id:
        sub = _induced_subgraph_boundary(net, start_id, end_id)
        if sub is not None:
            return sub
        reason = "度量起点无法到达度量终点，已回退到制造边界"
    else:
        reason = "未配置唯一的度量起点与终点，已回退到制造边界"
    base = _manufacturing_boundary(net)
    base.fallback_reason = reason
    return base


def _boundary_uses_local_part_units(net: _FlowNet, bnd: _Boundary) -> bool:
    """自定义子段内部无单位转换时，该子段按自身零件单位计量（V1.1.1 审核 T1.15）。

    判定条件：自定义子段内部没有装配合流，且子段内部（两端都在边界内）的 BOM 配比均为 1。
    这种子段内部不存在单位转换，件数不需要折算成成品等价件；只有跨越边界的边可能存在配比
    （例如子段出口零件被下游按 2 件装配），它只影响需求折算，不影响子段内部的件数加减与利特尔检验。
    """
    if bnd.kind != "custom_range":
        return False
    if any(net.node_map[pid].type == "assembly_process" for pid in bnd.process_ids):
        return False
    ids = bnd.node_ids
    for (u, v), qty in net.bom_req.items():
        if u in ids and v in ids and abs(qty - 1.0) > 1e-9:
            return False
    return True


def _boundary_exit_unit_factor(bnd: _Boundary, unit_factors: dict[str, float]) -> float:
    """把「成品需求」折算到本边界计量单位的系数（每件成品对应本边界出口节点多少件）。

    仅在按零件单位计量的自定义子段使用：需求 × 该系数 = 本子段出口节点的件数需求。
    """
    if bnd.kind != "custom_range" or not bnd.end_id:
        return 1.0
    return float(unit_factors.get(bnd.end_id, 1.0))


def _units_compatible(net: _FlowNet, bnd: _Boundary) -> bool:
    """边界内计量单位是否一致（无装配合流、进出边界的 BOM 配比均为 1）。

    单位不一致时，投入零件与产出总成的数量不可直接加减，守恒与利特尔检验都不成立。
    自定义子段内部无单位转换时改按该子段实际零件单位计量（见 ``_boundary_uses_local_part_units``）。
    """
    if _boundary_uses_local_part_units(net, bnd):
        return True
    ids = bnd.node_ids
    if any(net.node_map[pid].type == "assembly_process" for pid in bnd.process_ids):
        return False
    for (u, v), qty in net.bom_req.items():
        if (u in ids or v in ids) and abs(qty - 1.0) > 1e-9:
            return False
    return True


def _match_sim_boundary(
    net: _FlowNet, bnd: _Boundary, simulation: SimulationResultOut
) -> tuple[FlowBoundarySimStatsOut | None, str | None]:
    """按边界身份匹配仿真统计：类型、起止节点与包含节点必须完全一致才复用动态数据。"""
    stats = simulation.flow_boundaries.get(bnd.kind)
    if stats is None:
        return None, "关联的仿真结果不含该边界的统计，已按静态口径估算"
    if not stats.included_node_ids:
        # 缺边界身份的历史记录：制造 / 交付边界按类型接受；自定义区间无法确认，不复用
        if bnd.kind == "custom_range":
            return None, "该仿真记录缺少区间标识，无法确认与当前区间一致，已按静态口径估算"
        return stats, None
    if bnd.kind == "custom_range" and (
        stats.start_node_id != bnd.start_id or stats.end_node_id != bnd.end_id
    ):
        sim_range = _range_text(net, stats.start_node_id, stats.end_node_id)
        cur_range = _range_text(net, bnd.start_id, bnd.end_id)
        return None, (
            f"仿真时的区间为「{sim_range}」，与当前请求的「{cur_range}」不一致，已按静态口径估算；"
            "如需该区间的实测运行点，请把画布上的度量起点 / 终点设为该子段后重新运行仿真"
        )
    # 引擎为直连工序补的隐含缓冲（__in_ / __out_ / __mid_ 前缀）不属于图谱节点，比对时忽略
    sim_nodes = {nid for nid in stats.included_node_ids if not nid.startswith("__")}
    if sim_nodes != bnd.node_ids:
        return None, (
            "仿真时该边界包含的节点与当前不一致，已按静态口径估算；如需实测运行点请重新运行仿真"
        )
    return stats, None


def _range_text(net: _FlowNet, start_id: str | None, end_id: str | None) -> str:
    def _lbl(nid: str | None) -> str:
        if nid is None:
            return "未记录"
        node = net.node_map.get(nid)
        return _node_label(node) if node is not None else nid

    return f"{_lbl(start_id)} → {_lbl(end_id)}"


# ---------- 工序时间与路径 ----------


def _process_times(
    node: VsmNode,
    pm: ProcessMetricOut | None,
    shift_calendars: dict[str, float] | None,
    avail_sec: float,
) -> tuple[float, float, float, float]:
    """返回 (净加工秒 t0, 有效加工秒 t_e, 节点日可用秒, 外协占用秒)。

    t_e = t0 / (可用率 × 良率) + 换型时间 / 批量，不除机台数（并行机台只影响速率）。
    """
    data = node.data or {}
    if node.type == "lead_process":
        lt_min = _to_float(data.get("leadTimeMin"), -1.0)
        lead_sec = (
            max(0.0, lt_min * 60.0) if lt_min >= 0 else max(0.0, _to_float(data.get("leadTimeSec"), 0.0))
        )
        return lead_sec, lead_sec, avail_sec, 0.0
    if pm is None:
        return 0.0, 0.0, avail_sec, 0.0
    ct = pm.cycle_time_sec
    uptime = pm.uptime_pct / 100.0
    yld = pm.yield_pct / 100.0
    co = pm.changeover_time_sec
    batch = max(1.0, pm.batch_size)
    te = ct / (uptime * yld) + (co / batch if co > 0 else 0.0)
    cal_id = str(data.get("shiftCalendarId") or "")
    node_avail = (
        max(60.0, float(shift_calendars[cal_id]))
        if (shift_calendars and cal_id in shift_calendars)
        else avail_sec
    )
    foreign_sec = _resolve_foreign_occupancy_sec(data, node_avail, pm.machines, uptime, yld)
    return ct, te, node_avail, foreign_sec


def _enumerate_paths(net: _FlowNet, node_ids: set[str]) -> list[list[str]]:
    """边界内的全部起点→终点路径（跳过回边防环，条数封顶）。"""
    order = [n.id for n in net.nodes if n.id in node_ids]
    succ = {nid: [v for v in net.succ.get(nid, []) if v in node_ids] for nid in order}
    indeg = dict.fromkeys(order, 0)
    for u in order:
        for v in succ[u]:
            indeg[v] += 1
    sources = [nid for nid in order if indeg[nid] == 0] or order[:1]

    paths: list[list[str]] = []

    def _dfs(curr: str, path: list[str], on_path: set[str]) -> None:
        if len(paths) >= MAX_PATHS:
            return
        nxt = [v for v in succ.get(curr, []) if v not in on_path]
        if not nxt:
            paths.append(list(path))
            return
        for v in nxt:
            if len(paths) >= MAX_PATHS:
                break
            path.append(v)
            on_path.add(v)
            _dfs(v, path, on_path)
            on_path.remove(v)
            path.pop()

    for src in sources:
        if len(paths) >= MAX_PATHS:
            break
        _dfs(src, [src], {src})
    return paths


def _process_graph(net: _FlowNet, bnd: _Boundary) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """边界内的工序级前驱 / 后继（穿透中间缓冲）。"""
    ids = bnd.node_ids
    proc_set = set(bnd.process_ids)
    up: dict[str, list[str]] = {pid: [] for pid in bnd.process_ids}
    down: dict[str, list[str]] = {pid: [] for pid in bnd.process_ids}
    for pid in bnd.process_ids:
        stack = [v for v in net.succ.get(pid, []) if v in ids]
        seen: set[str] = set()
        found: list[str] = []
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            if cur in proc_set:
                found.append(cur)
                continue
            for nxt in net.succ.get(cur, []):
                if nxt in ids:
                    stack.append(nxt)
        down[pid] = sorted(found)
    for pid, outs in down.items():
        for q in outs:
            up[q].append(pid)
    for pid in up:
        up[pid].sort()
    return up, down


def _has_cycle(node_ids: set[str], net: _FlowNet) -> bool:
    color: dict[str, int] = dict.fromkeys(node_ids, 0)

    def _visit(nid: str) -> bool:
        color[nid] = 1
        for nxt in net.succ.get(nid, []):
            if nxt not in node_ids:
                continue
            if color[nxt] == 1:
                return True
            if color[nxt] == 0 and _visit(nxt):
                return True
        color[nid] = 2
        return False

    return any(color[nid] == 0 and _visit(nid) for nid in list(node_ids))


def _pool_bindings(graph: VsmGraph) -> dict[str, str]:
    """工序节点 → 共享工人池 ID（与 kpi_engine 的绑定规则一致）。"""
    pool_nodes = {n.id: n for n in graph.nodes if n.type == "worker_pool"}
    if not pool_nodes:
        return {}
    pool_by_label = {str((n.data or {}).get("label") or n.id): n.id for n in pool_nodes.values()}
    edge_pool_map: dict[str, str] = {}
    for edge in graph.edges:
        if edge.source in pool_nodes and edge.target not in pool_nodes:
            edge_pool_map[edge.target] = edge.source
        elif edge.target in pool_nodes and edge.source not in pool_nodes:
            edge_pool_map[edge.source] = edge.target
    out: dict[str, str] = {}
    for node in graph.nodes:
        if node.type not in PROCESS_TYPES:
            continue
        shared = str((node.data or {}).get("sharedWorkerGroup") or "").strip()
        pid: str | None = None
        if shared in pool_nodes:
            pid = shared
        elif shared and shared in pool_by_label:
            pid = pool_by_label[shared]
        elif node.id in edge_pool_map:
            pid = edge_pool_map[node.id]
        if pid:
            out[node.id] = pid
    return out


def _branch_asymmetry(
    net: _FlowNet, bnd: _Boundary, te_map: dict[str, float]
) -> tuple[bool, str | None]:
    """多条并行分支结构不对称（非纯并行设备）时返回 True。"""
    ids = bnd.node_ids
    for node in net.nodes:
        if node.id not in ids:
            continue
        outs = [v for v in net.succ.get(node.id, []) if v in ids]
        if len(outs) < 2:
            continue
        signatures: list[tuple[tuple[str, float], ...]] = []
        for branch in outs:
            sig: list[tuple[str, float]] = []
            cur = branch
            visited: set[str] = set()
            while cur and cur not in visited:
                visited.add(cur)
                cur_node = net.node_map[cur]
                cur_outs = [v for v in net.succ.get(cur, []) if v in ids]
                cur_ins = [v for v in net.pred.get(cur, []) if v in ids]
                if cur_node.type in PROCESS_TYPES:
                    sig.append((cur_node.type, round(te_map.get(cur, 0.0), 2)))
                if len(cur_ins) >= 2 or len(cur_outs) >= 2 or not cur_outs:
                    break
                cur = cur_outs[0]
            signatures.append(tuple(sig))
        if len(set(signatures)) > 1:
            return True, _node_label(node)
    return False, None


def _longest_serial_segment(
    net: _FlowNet, bnd: _Boundary
) -> list[str] | None:
    """最长无合流 / 无分支串联工艺子段（长度 ≥ 2 时返回首尾节点 ID）。"""
    up, down = _process_graph(net, bnd)
    best: list[str] = []
    for pid in bnd.process_ids:
        is_middle = len(up[pid]) == 1 and len(down[up[pid][0]]) == 1
        if is_middle:
            continue
        chain = [pid]
        cur = pid
        seen = {pid}
        while len(down[cur]) == 1:
            nxt = down[cur][0]
            if len(up[nxt]) != 1 or nxt in seen:
                break
            chain.append(nxt)
            seen.add(nxt)
            cur = nxt
        if len(chain) > len(best):
            best = chain
    if len(best) >= 2:
        return [best[0], best[-1]]
    return None


def _assess_applicability(
    net: _FlowNet,
    bnd: _Boundary,
    kpis: VsmKpiOut,
    graph: VsmGraph,
    te_map: dict[str, float],
    proc_avail_secs: list[float],
    is_multi_product: bool,
    rb_per_day: float,
    demand: float,
) -> CurveApplicabilityOut:
    """适用性门禁：restricted / reference / high。"""
    reasons: list[str] = []
    restricted = False
    ids = bnd.node_ids

    if not _units_compatible(net, bnd):
        restricted = True
        reasons.append("边界内存在装配合流或 BOM 配比不等于 1 的节点，串联流动曲线不适用")
    if _has_cycle(ids, net):
        restricted = True
        reasons.append("边界内物料流存在返工回路（有向环）")
    pool_bindings = _pool_bindings(graph)
    bound_inside = {pid for pid in bnd.process_ids if pid in pool_bindings}
    if bound_inside:
        cross = False
        for pid, pool_id in pool_bindings.items():
            if pid in net.node_map and pid not in ids and pool_id in {
                pool_bindings[q] for q in bound_inside
            }:
                cross = True
                break
        if cross:
            restricted = True
            reasons.append("边界内工序与边界外工序共用同一共享工人池，存在跨边界争用")
    overloaded = [w.label for w in kpis.worker_pool_metrics if w.overloaded]
    if overloaded and bound_inside:
        restricted = True
        reasons.append(f"共享工人池「{'、'.join(overloaded)}」负荷超过 100%")
    asym, asym_label = _branch_asymmetry(net, bnd, te_map)
    if asym:
        restricted = True
        reasons.append(
            f"节点「{asym_label}」下游存在多条并行分支且各分支工序结构不对称，串联流动曲线不适用"
        )

    suggested = _longest_serial_segment(net, bnd) if restricted else None

    if restricted:
        return CurveApplicabilityOut(level="restricted", reasons=reasons, suggested_subrange=suggested)

    if is_multi_product:
        reasons.append("多品种混流，基准曲线仅作参考")
    if len(proc_avail_secs) >= 2 and min(proc_avail_secs) > 0:
        ratio = max(proc_avail_secs) / min(proc_avail_secs)
        if ratio >= 1.3:
            reasons.append(f"各工序班次工时差异较大（极差比 {ratio:.2f}），基准曲线仅作参考")
    if rb_per_day > 0 and demand < 0.85 * rb_per_day:
        reasons.append(
            f"客户需求 {demand:.0f} 件/天低于瓶颈有效产能上限 {rb_per_day:.0f} 件/天的 85%，需叠加需求线避免误读"
        )
    if reasons:
        return CurveApplicabilityOut(level="reference", reasons=reasons, suggested_subrange=None)
    return CurveApplicabilityOut(level="high", reasons=[], suggested_subrange=None)


# ---------- 瓶颈速率 r_b 与原始流程时间 T0 ----------


def _compute_rb(
    net: _FlowNet,
    bnd: _Boundary,
    pm_by_id: dict[str, ProcessMetricOut],
    node_caps: dict[str, float],
    is_multi_product: bool,
    demand: float,
    bom_mults: dict[str, float],
    routed_by_node: dict[str, float],
) -> tuple[float, str]:
    """返回 (瓶颈速率 r_b 件/天, 口径)。"""
    if not bnd.process_ids:
        return 0.0, "unavailable"
    ids = bnd.node_ids

    if is_multi_product:
        # 固定配比满载上限：λmax = min(剩余可用比例 / 本厂负荷)，r_b = λmax × D
        lam: float | None = None
        for pid in bnd.process_ids:
            pm = pm_by_id.get(pid)
            if pm is not None:
                u = max(0.0, (pm.load_ratio_pct - pm.foreign_load_pct) / 100.0)
                rem = max(0.0, 1.0 - pm.foreign_load_pct / 100.0)
            else:
                # lead_process 没有静态负荷：按承接品种的路由需求 ÷ 容量折算
                cap = node_caps.get(pid, 0.0)
                if cap <= 0:
                    continue
                u = routed_by_node.get(pid, 0.0) * bom_mults.get(pid, 1.0) / cap
                rem = 1.0
            if u <= 0:
                continue
            ratio = rem / u
            lam = ratio if lam is None else min(lam, ratio)
        if lam is None:
            return 0.0, "unavailable"
        return lam * demand, "mix_fixed_ratio"

    b_nodes = [net.node_map[nid] for nid in bnd.process_ids + bnd.buffer_ids]
    b_caps = {pid: node_caps[pid] for pid in bnd.process_ids if pid in node_caps}
    if not b_caps:
        return 0.0, "unavailable"
    base = min(b_caps.values())
    has_bom = any(n.type == "assembly_process" for n in b_nodes) or any(
        abs(_to_float((n.data or {}).get("bomMultiplier"), 1.0) - 1.0) > 1e-9 for n in b_nodes
    )
    edges = [(u, v) for u in ids for v in net.succ.get(u, []) if v in ids]
    if not has_bom:
        has_bom = any(abs(net.bom_req.get(e, 1.0) - 1.0) > 1e-9 for e in edges)
    if has_bom:
        return base, "min_fallback"
    res = _network_max_flow(b_nodes, edges, b_caps)
    if res is None:
        return base, "min_fallback"
    return res[0], "network_max_flow"


def _compute_t0(
    net: _FlowNet,
    bnd: _Boundary,
    te_map: dict[str, float],
    tnet_map: dict[str, float],
    catalog: list[tuple[str, set[str], float]],
    up_map: dict[str, list[str]],
) -> tuple[float, float, str, list[str]]:
    """返回 (T0_eff 秒, T0_net 秒, 口径, 路由断裂的品种名)。"""
    paths = _enumerate_paths(net, bnd.node_ids)
    if not paths:
        return 0.0, 0.0, "unavailable", []

    def _sums(path: list[str]) -> tuple[float, float]:
        return (
            sum(te_map.get(nid, 0.0) for nid in path),
            sum(tnet_map.get(nid, 0.0) for nid in path),
        )

    scored = [(p, *_sums(p)) for p in paths]
    broken: list[str] = []

    if len(catalog) >= 2:
        accepted = {
            nid: _resolve_node_accepted_products(net.node_map[nid], catalog)[0]
            for nid in bnd.node_ids
        }
        eff_sum = 0.0
        net_sum = 0.0
        w_sum = 0.0
        for canon, _aliases, p_dem in catalog:
            feasible = [s for s in scored if all(canon in accepted[nid] for nid in s[0])]
            if not feasible:
                broken.append(canon)
                continue
            best = max(feasible, key=lambda s: (s[1], s[2]))
            eff_sum += best[1] * p_dem
            net_sum += best[2] * p_dem
            w_sum += p_dem
        if w_sum > 0:
            return eff_sum / w_sum, net_sum / w_sum, "demand_weighted_mix", broken

    best = max(scored, key=lambda s: (s[1], s[2]))
    has_merge = any(len(up_map[pid]) >= 2 for pid in bnd.process_ids) or any(
        net.node_map[pid].type == "assembly_process" for pid in bnd.process_ids
    )
    if len(paths) == 1:
        basis = "single_path"
    elif has_merge:
        basis = "critical_path"
    else:
        basis = "main_path"
    return best[1], best[2], basis, broken


def evaluate_at_wip(rb_per_day: float, t0_days: float, wip_units: float) -> dict[str, float]:
    """当前在制品水平下三类基准的吞吐（件/天）与流动时间（天）。"""
    w = max(1.0, wip_units)
    ct_best = max(t0_days, w / rb_per_day)
    th_best = min(w / t0_days, rb_per_day)
    ct_pwc = t0_days + (w - 1.0) / rb_per_day
    th_pwc = w / ct_pwc
    ct_worst = w * t0_days
    th_worst = 1.0 / t0_days
    return {
        "th_best": th_best,
        "th_pwc": th_pwc,
        "th_worst": th_worst,
        "ct_best_days": ct_best,
        "ct_pwc_days": ct_pwc,
        "ct_worst_days": ct_worst,
    }


# ---------- 流量守恒与利特尔法则检验 ----------


def _check_flow_balance(
    data_source_mode: str,
    legacy_sim: bool,
    stats: FlowBoundarySimStatsOut | None,
    units_compatible: bool,
) -> FlowBalanceOut:
    """流量守恒：WIP_期末 = WIP_期初 + 流入 − 合格流出 − 报废流出。用于验证计量是否正确。"""
    if legacy_sim:
        return FlowBalanceOut(
            status="skipped_legacy_sim",
            explanation="历史仿真口径没有统计窗口的起止在制品与流入流出数据，无法做流量守恒检查。",
        )
    if data_source_mode != "simulation" or stats is None:
        return FlowBalanceOut(
            status="skipped_static",
            explanation="当前为静态估算口径，没有统计窗口内的流入流出数据，无法做流量守恒检查。",
        )
    base: dict[str, Any] = {
        "window_days": stats.window_days,
        "wip_start_units": stats.wip_window_start,
        "entries_count": stats.entries_count,
        "exits_good_count": stats.exits_count,
        "scrap_out_count": stats.scrap_out_count,
        "wip_end_units": stats.wip_window_end,
        "good_throughput_per_day": stats.throughput_per_day,
        "scrap_out_per_day": stats.scrap_out_per_day,
        "outflow_per_day": stats.outflow_per_day,
        "avg_ct_good_days": stats.avg_ct_good_days,
        "avg_ct_scrap_days": stats.avg_ct_scrap_days,
        "avg_ct_all_days": stats.avg_ct_days,
        # 三类流动时间样本量（合格 / 报废 / 全部离界），允许某一群体为 0
        "ct_sample_good_count": stats.ct_sample_good_count,
        "ct_sample_scrap_count": stats.ct_sample_scrap_count,
        "ct_sample_all_count": stats.ct_sample_count,
    }
    if not units_compatible:
        return FlowBalanceOut(
            status="skipped_incompatible_units",
            **base,
            explanation=(
                "当前价值流包含装配合流或 BOM 配比不等于 1 的节点，投入零件与产出总成的计量单位不同，"
                "无法做整体守恒检查。建议选择单一零件加工区间进行流动一致性分析。"
            ),
        )
    expected_end = (
        stats.wip_window_start + stats.entries_count - stats.exits_count - stats.scrap_out_count
    )
    residual = stats.wip_window_end - expected_end
    tol = max(0.05, 0.001 * stats.entries_count)
    denom = max(stats.wip_window_start + stats.entries_count, 1.0)
    residual_pct = abs(residual) / denom * 100.0
    detail = (
        f"期初在制品 {stats.wip_window_start:.2f} + 本期流入 {stats.entries_count:.1f} "
        f"− 合格产出 {stats.exits_count:.1f} − 报废流出 {stats.scrap_out_count:.1f} "
        f"≈ 期末在制品 {stats.wip_window_end:.2f}"
    )
    if abs(residual) <= tol:
        return FlowBalanceOut(
            status="balanced",
            **base,
            residual_units=residual,
            residual_pct=residual_pct,
            explanation=f"流量守恒：{detail}，残差 {residual:.2f} 件。",
        )
    return FlowBalanceOut(
        status="imbalanced",
        **base,
        residual_units=residual,
        residual_pct=residual_pct,
        explanation=(
            f"流量不守恒：{detail}，残差 {residual:.2f} 件（{residual_pct:.1f}%）。"
            "请核对区间定义（是否存在不经终点离开的支路）、报废与外协口径后重新仿真。"
        ),
    )


def _check_littles_law(
    data_source_mode: str,
    lead_time_basis: str,
    units_compatible: bool,
    balance: FlowBalanceOut,
    outflow_per_day: float,
    ct_all_days: float | None,
    wip_units: float,
    window_start: float | None,
    window_end: float | None,
    entries: float | None,
    exits_good: float | None,
    scrap_out: float | None,
    ct_sample_coverage: float | None = None,
    coverage_threshold: float = CT_COVERAGE_SUFFICIENT_THRESHOLD,
) -> LittlesLawCheckOut:
    """利特尔法则检验：WIP = 全部离界速率 × 全部离界件平均流动时间。

    检验顺序：静态 → 历史口径 → 单位不可比 → 流量守恒 → 流动时间样本 → 误差与漂移。
    流动时间取自离界件的进入 / 离开时间戳（独立观测）；完全没有样本时才反推并不做自检。

    样本覆盖率低于 ``coverage_threshold`` 时，样本不足以代表统计期内的离界件：
    - 期初 / 期末在制品漂移明显（直接证据）→ 仍给出 ``transient_drift``；
    - 否则不给出一致 / 稳态 / 不一致结论，返回 ``insufficient_evidence``（仅保留参考误差）。
    """
    if data_source_mode != "simulation":
        return LittlesLawCheckOut(
            status="skipped_static",
            explanation="当前为静态估算口径，流动时间由在制品与吞吐推算，不做利特尔法则检验。",
        )
    if lead_time_basis == "legacy":
        return LittlesLawCheckOut(
            status="skipped_legacy_sim",
            explanation="该仿真结果生成于统一计量边界之前，在制品仅含缓冲排队，无法与实测流动时间做利特尔检验。",
        )
    if not units_compatible:
        return LittlesLawCheckOut(
            status="skipped_incompatible_units",
            explanation=(
                "当前价值流包含装配合流或 BOM 配比不等于 1 的节点，投入零件与产出总成的计量单位不同，"
                "无法做整体利特尔检验。建议选择单一零件加工区间进行流动一致性分析。"
            ),
        )
    if balance.status == "imbalanced":
        return LittlesLawCheckOut(
            status="inconsistent",
            evidence_quality="sufficient",
            conclusion_reliable=True,
            explanation="流量守恒未通过，计量口径存疑，不再给出利特尔结论。" + balance.explanation,
        )
    if lead_time_basis == "no_output":
        return LittlesLawCheckOut(
            status="skipped_inferred_ct",
            explanation="统计期内没有离开边界的工件，无法观测流动时间，不做独立自检。",
        )
    if lead_time_basis != "observed" or ct_all_days is None:
        return LittlesLawCheckOut(
            status="skipped_inferred_ct",
            explanation=(
                "统计期内的离界件都没有进入时间戳（多为期初预装件），"
                "流动时间只能由在制品反推，不做独立自检。"
            ),
        )

    expected = outflow_per_day * ct_all_days
    err = abs(wip_units - expected) / max(wip_units, 1e-6) * 100.0
    ws = window_start or 0.0
    we = window_end or 0.0
    drift = abs(we - ws) / max(wip_units, 1.0)
    coverage = 1.0 if ct_sample_coverage is None else float(ct_sample_coverage)
    low_coverage = coverage < coverage_threshold
    evidence = "limited" if low_coverage else "sufficient"

    if low_coverage and drift <= WIP_DRIFT_EVIDENCE_THRESHOLD:
        # 样本不足且没有在制品漂移的直接证据：不据此给出一致 / 稳态 / 不一致结论
        return LittlesLawCheckOut(
            status="insufficient_evidence",
            expected_wip=round(expected, 6),
            observed_wip=round(wip_units, 6),
            relative_error_pct=round(err, 2),
            wip_window_start=round(ws, 6),
            wip_window_end=round(we, 6),
            entries_count=None if entries is None else round(entries, 3),
            exits_count=None if exits_good is None else round(exits_good, 3),
            scrap_out_count=None if scrap_out is None else round(scrap_out, 3),
            outflow_per_day=round(outflow_per_day, 6),
            ct_sample_coverage=round(coverage, 6),
            evidence_quality=evidence,
            conclusion_reliable=False,
            explanation=(
                f"流动时间样本覆盖 {coverage * 100:.1f}%，低于 {coverage_threshold * 100:.0f}% 阈值"
                f"（多数离界件没有进入时间戳，多为期初预装件），证据不足："
                f"不据此给出一致 / 稳态 / 不一致结论。实测在制品 {wip_units:.2f} 件与推算值 "
                f"{expected:.2f} 件相差 {err:.1f}%，仅供参考；"
                "建议延长仿真天数或增加预热期后重新仿真，以获得覆盖更完整的流动时间样本。"
            ),
        )

    if err <= 5.0 and drift <= WIP_DRIFT_EVIDENCE_THRESHOLD:
        status = "consistent"
        explanation = (
            f"实测在制品 {wip_units:.2f} 件与「全部离界速率 × 流动时间」推算的 {expected:.2f} 件"
            f"相差 {err:.1f}%，统计期内系统基本处于稳态。"
        )
    elif err > 5.0 and drift > WIP_DRIFT_EVIDENCE_THRESHOLD:
        status = "transient_drift"
        explanation = (
            f"实测在制品 {wip_units:.2f} 件与推算值 {expected:.2f} 件相差 {err:.1f}%，"
            f"期末在制品较期初变化 {abs(we - ws):.1f} 件，统计期内系统尚未达到稳态。"
        )
    else:
        status = "inconsistent"
        explanation = (
            f"实测在制品 {wip_units:.2f} 件与推算值 {expected:.2f} 件相差 {err:.1f}%，"
            "请核对边界配置与在制品口径。"
        )
    if low_coverage:
        explanation += (
            f"注意：流动时间样本覆盖 {coverage * 100:.1f}%（低于 {coverage_threshold * 100:.0f}% 阈值），"
            "该结论依据的是期初 / 期末在制品变化的直接证据，流动时间样本仅供参考。"
        )
    return LittlesLawCheckOut(
        status=status,
        expected_wip=round(expected, 6),
        observed_wip=round(wip_units, 6),
        relative_error_pct=round(err, 2),
        wip_window_start=round(ws, 6),
        wip_window_end=round(we, 6),
        entries_count=None if entries is None else round(entries, 3),
        exits_count=None if exits_good is None else round(exits_good, 3),
        scrap_out_count=None if scrap_out is None else round(scrap_out, 3),
        outflow_per_day=round(outflow_per_day, 6),
        ct_sample_coverage=round(coverage, 6),
        evidence_quality=evidence,
        conclusion_reliable=True,
        explanation=explanation,
    )


# ---------- 自动诊断规则 ----------


def _generate_findings(
    *,
    core: FlowCoreMetricsOut,
    littles: LittlesLawCheckOut,
    balance: FlowBalanceOut,
    bnd: _Boundary,
    net: _FlowNet,
    kpis: VsmKpiOut,
    pm_by_id: dict[str, ProcessMetricOut],
    sim_proc_by_id: dict[str, Any],
    up_map: dict[str, list[str]],
    broken_products: list[str],
    boundary_demand: float | None = None,
    dynamic_allowed: bool = True,
) -> list[FlowDiagnosticFindingOut]:
    findings: list[FlowDiagnosticFindingOut] = []
    th = core.th_per_day
    rb = core.rb_per_day
    # 与吞吐 / 瓶颈速率同单位的边界需求（BOM 独立子段为零件口径）
    demand = boundary_demand if boundary_demand is not None else core.customer_demand_per_day
    # 全图口径的品种缺口判断仍使用成品需求
    raw_demand = core.customer_demand_per_day
    ratio = core.wip_to_w0_ratio
    ref = min(rb, demand)
    has_sim_procs = bool(sim_proc_by_id)

    def _starved(nid: str | None) -> float | None:
        if nid is None or nid not in sim_proc_by_id:
            return None
        return float(sim_proc_by_id[nid].starved_pct)

    bn_id = core.bottleneck_node_id
    bn_label = core.bottleneck_label or "瓶颈工序"
    bn_starved = _starved(bn_id)

    # 0) 流量不守恒：计量口径存疑，优先提示
    if balance.status == "imbalanced":
        findings.append(
            FlowDiagnosticFindingOut(
                code="flow_balance_broken",
                severity="high",
                title="流量不守恒：统计窗口内流入流出与在制品变化对不上",
                trigger_phenomenon=balance.explanation,
                diagnosis_summary=(
                    "计量口径可能存在遗漏（如不经终点离开的支路、报废或外协未计入），"
                    "本区间的运行指标暂不可直接用于决策。"
                ),
                action_checklist=[
                    "确认度量区间内没有绕过终点的支路（如返工回流、旁路）",
                    "确认报废与外协流出已计入边界流出",
                    "重新运行仿真后再查看运行点指标",
                ],
            )
        )

    # 1) 过量投料
    if (
        dynamic_allowed
        and ratio >= 2.5
        and (core.th_to_rb_ratio >= 0.90 or th >= 0.95 * demand)
        and bn_starved is not None
        and bn_starved < 10.0
    ):
        findings.append(
            FlowDiagnosticFindingOut(
                code="over_release_high_wip",
                severity="high" if ratio >= 4.0 else "warning",
                title="过量投料：在制品堆积但瓶颈仍在满负荷运转",
                trigger_phenomenon=(
                    f"平均在制品 {core.wip_units:.1f} 件，为理想临界在制品 {core.w0_units:.1f} 件的 "
                    f"{ratio:.1f} 倍；瓶颈工序「{bn_label}」待料时间占比仅 {bn_starved:.1f}%，"
                    f"实际产出已达瓶颈有效产能上限的 {core.th_to_rb_ratio * 100:.0f}%。"
                ),
                diagnosis_summary=(
                    "投料量超过系统消化能力：瓶颈并不缺料，多余在制品只变成排队，不会带来额外产出。"
                ),
                action_checklist=[
                    "按瓶颈有效产能上限重新设定投料节奏，而不是按订单总量投料",
                    "检查瓶颈前的排队长度，优先处理已投产工单的积压",
                    "评估受控在制品拉动（封顶投料）上限，控制在理想临界在制品的 1.5～2 倍以内",
                ],
                related_node_ids=[bn_id] if bn_id else [],
                evidence={
                    "wip_to_w0_ratio": round(ratio, 3),
                    "th_to_rb_ratio": round(core.th_to_rb_ratio, 3),
                    "bottleneck_starved_pct": round(bn_starved, 2),
                },
            )
        )

    # 2) 在制品分布失衡
    if (
        dynamic_allowed
        and ratio >= 1.5
        and th < 0.85 * ref
        and bn_starved is not None
        and bn_starved >= 10.0
    ):
        findings.append(
            FlowDiagnosticFindingOut(
                code="unbalanced_wip_starvation",
                severity="high",
                title="在制品分布失衡：总量不少但瓶颈仍频繁待料",
                trigger_phenomenon=(
                    f"平均在制品为理想临界值的 {ratio:.1f} 倍，但实际产出只有「瓶颈有效产能上限与需求中较小者」"
                    f"的 {(th / ref * 100) if ref > 0 else 0:.0f}%，瓶颈工序「{bn_label}」待料时间占比 {bn_starved:.1f}%。"
                ),
                diagnosis_summary="在制品集中在非瓶颈环节，瓶颈上游供料不足；总量达标不等于分布合理。",
                action_checklist=[
                    "查看各缓冲的在制品分布，找出积压位置与缺料位置",
                    "检查瓶颈上游工序的换型、故障与批量设置是否造成供料中断",
                    "优先保障瓶颈工序前的缓冲保持在合理水位",
                ],
                related_node_ids=[bn_id] if bn_id else [],
                evidence={
                    "wip_to_w0_ratio": round(ratio, 3),
                    "th_per_day": round(th, 2),
                    "reference_per_day": round(ref, 2),
                    "bottleneck_starved_pct": round(bn_starved, 2),
                },
            )
        )

    # 3) 下游阻塞
    if dynamic_allowed and has_sim_procs and (ratio >= 1.5 or th < 0.90 * ref):
        blocked = sorted(
            (
                (float(p.blocked_pct), p.node_id, p.label)
                for p in sim_proc_by_id.values()
                if p.node_id in bnd.node_ids and float(p.blocked_pct) >= 10.0
            ),
            reverse=True,
        )
        for pct, nid, label in blocked:
            findings.append(
                FlowDiagnosticFindingOut(
                    code="downstream_blocking",
                    severity="high" if pct >= 25.0 else "warning",
                    title="下游阻塞：前工序被后工序堵住",
                    trigger_phenomenon=(
                        f"工序「{label}」被下游阻塞的时间占比 {pct:.1f}%，"
                        f"平均在制品为理想临界值的 {ratio:.1f} 倍。"
                    ),
                    diagnosis_summary="下游环节消化不掉上游产出，在制品被堵在中间环节，整体流动时间被拉长。",
                    action_checklist=[
                        "检查该工序下游的产能、故障与换型时间",
                        "确认中间缓冲容量是否过小导致频繁堵料",
                        "评估下游是否需要增加机台、减少换型或调整班次",
                    ],
                    related_node_ids=[nid],
                    evidence={"blocked_pct": round(pct, 2), "wip_to_w0_ratio": round(ratio, 3)},
                )
            )

    # 4) 在制品不足
    if dynamic_allowed and ratio < 1.1 and th < 0.85 * ref and has_sim_procs:
        entry_ids = [pid for pid in bnd.process_ids if not up_map.get(pid)]
        watch = entry_ids + ([bn_id] if bn_id else [])
        worst = None
        for nid in watch:
            st = _starved(nid)
            if st is not None and (worst is None or st > worst[0]):
                worst = (st, nid)
        if worst is not None and worst[0] >= 12.0:
            findings.append(
                FlowDiagnosticFindingOut(
                    code="under_wip_starvation",
                    severity="warning",
                    title="在制品不足：入口或瓶颈频繁断料",
                    trigger_phenomenon=(
                        f"平均在制品仅为理想临界值的 {ratio:.1f} 倍，实际产出只有"
                        f"「瓶颈有效产能上限与需求中较小者」的 {(th / ref * 100) if ref > 0 else 0:.0f}%，"
                        f"工序「{_node_label(net.node_map[worst[1]])}」待料时间占比 {worst[0]:.1f}%。"
                    ),
                    diagnosis_summary="投料不足以支撑瓶颈连续运转，产出损失来自待料而不是产能。",
                    action_checklist=[
                        "提高投料量或提升上游供料可靠性",
                        "检查供应商到货准时率与原料缓冲水位",
                        "确认在制品目标是否低于瓶颈连续运转所需的水平",
                    ],
                    related_node_ids=[worst[1]],
                    evidence={
                        "wip_to_w0_ratio": round(ratio, 3),
                        "starved_pct": round(worst[0], 2),
                    },
                )
            )

    # 5) 非稳态发散
    overloaded = [
        (pm.load_ratio_pct, pm.node_id, pm.label)
        for pid in bnd.process_ids
        if (pm := pm_by_id.get(pid)) is not None and pm.load_ratio_pct > 100.0
    ]
    drifting = False
    drift_text = ""
    if littles.status == "transient_drift":
        ws = littles.wip_window_start or 0.0
        we = littles.wip_window_end or 0.0
        if ws > 0 and we > ws * 1.2:
            drifting = True
            drift_text = f"统计期内期末在制品较期初增长 {(we / ws - 1) * 100:.0f}%"
    if drifting or overloaded:
        if overloaded:
            top = max(overloaded)
            overload_text = f"工序「{top[2]}」静态负荷 {top[0]:.0f}%，超过 100%"
        else:
            overload_text = ""
        parts = [t for t in (drift_text, overload_text) if t]
        findings.append(
            FlowDiagnosticFindingOut(
                code="non_steady_diverging",
                severity="high",
                title="非稳态发散：在制品持续累积，尚未达到稳态",
                trigger_phenomenon="；".join(parts) + "。",
                diagnosis_summary=(
                    "系统处于发散状态，吞吐与流动时间的平均值都不能代表稳态水平；"
                    "先解决产能缺口或投料过量，再解读平均值。"
                ),
                action_checklist=[
                    "核对负荷超过 100% 的工序，优先补充产能或减少投料",
                    "延长预热期或缩短统计窗口后重新仿真",
                    "确认期初在制品是否会在统计期内被消化",
                ],
                related_node_ids=[nid for _pct, nid, _lbl in overloaded],
                evidence={
                    "littles_law_status": littles.status,
                    "wip_window_start": littles.wip_window_start,
                    "wip_window_end": littles.wip_window_end,
                    "overloaded_process_count": len(overloaded),
                },
            )
        )

    # 6) 需求受限下的多余在制品（依赖实测吞吐与在制品，旧口径历史结果不参与）
    if dynamic_allowed and demand < 0.80 * rb and th >= 0.95 * demand and ratio >= 2.0:
        findings.append(
            FlowDiagnosticFindingOut(
                code="demand_constrained_excess_wip",
                severity="info",
                title="需求受限下的多余在制品",
                trigger_phenomenon=(
                    f"客户需求 {demand:.0f} 件/天低于瓶颈有效产能上限 {rb:.0f} 件/天的 80%，"
                    f"产出已基本满足需求，在制品仍为理想临界值的 {ratio:.1f} 倍。"
                ),
                diagnosis_summary="系统产能有余，在制品再多也不会提高交付量，只会增加库存与流动时间。",
                action_checklist=[
                    "按需求水平设定投料量与在制品上限",
                    "评估减少批量与在制品对交付率的影响",
                    "确认多余在制品是否对应已取消或推迟的订单",
                ],
                related_node_ids=[],
                evidence={
                    "customer_demand_per_day": round(demand, 2),
                    "rb_per_day": round(rb, 2),
                    "wip_to_w0_ratio": round(ratio, 3),
                },
            )
        )

    # 7) 品种卡点
    gaps = [p for p in kpis.product_capacity if p.gap > 1e-6]
    if kpis.unconstrained_daily_capacity >= raw_demand and gaps:
        detail = "；".join(
            f"{p.product_name} 需求 {p.daily_demand:.0f}、可交付 {p.attainable:.0f}、缺口 {p.gap:.0f} 件/天"
            for p in gaps
        )
        related: list[str] = []
        for c in kpis.bottleneck_constraints:
            if any(p.product_name in c.products for p in gaps) and c.node_id not in related:
                related.append(c.node_id)
        findings.append(
            FlowDiagnosticFindingOut(
                code="product_mix_bottleneck",
                severity="high",
                title="品种卡点：设备总产能足够，但部分品种交付不足",
                trigger_phenomenon=(
                    f"不限品种的设备理论总产能 {kpis.unconstrained_daily_capacity:.0f} 件/天不低于需求 "
                    f"{raw_demand:.0f} 件/天，但存在品种缺口：{detail}。"
                ),
                diagnosis_summary=(
                    "产能被品种结构卡住：专用支路或合流配比限制了部分品种的产出，"
                    "增加总产能不如调整品种路由或配比。"
                ),
                action_checklist=[
                    "核对缺口品种的专用支路产能与合流 BOM 配比",
                    "评估在共用工序上调整品种排程或增加换型频次",
                    "确认是否存在路由断裂（某品种没有可行路径）",
                ],
                related_node_ids=related,
                evidence={
                    "unconstrained_capacity_per_day": round(kpis.unconstrained_daily_capacity, 2),
                    "customer_demand_per_day": round(raw_demand, 2),
                    "gap_products": [p.product_name for p in gaps],
                },
            )
        )

    # 8) 品种路由断裂（r_b 多品种口径的补充提示）
    if broken_products:
        findings.append(
            FlowDiagnosticFindingOut(
                code="product_routing_broken",
                severity="warning",
                title="品种路由断裂：部分品种在当前边界内没有可行路径",
                trigger_phenomenon=f"品种「{'、'.join(broken_products)}」在当前边界内找不到任何完整路径。",
                diagnosis_summary="这些品种无法流经边界内的完整路径，诊断结果不包含它们的产出。",
                action_checklist=[
                    "检查品种在节点上的承接声明（产品明细 / 产品名）是否遗漏",
                    "确认支路连线是否完整（缓冲 → 工序 → 缓冲）",
                ],
                related_node_ids=[],
                evidence={"broken_products": broken_products},
            )
        )

    order = {"high": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: order.get(f.severity, 3))
    return findings


# ---------- 主入口 ----------


def compute_flow_diagnostics(
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    shift_calendars: dict[str, float] | None = None,
    products: list[ProductOut] | None = None,
    boundary: FlowBoundaryKind = "manufacturing",
    simulation: SimulationResultOut | None = None,
    simulation_run_id: str | None = None,
    simulation_graph_changed: bool = False,
    subrange_start_id: str | None = None,
    subrange_end_id: str | None = None,
    force_curves: bool = False,
    static_basis: Literal["current", "snapshot", "fingerprint_matched", "current_unverified"] = (
        "current"
    ),
    input_changed_reasons: list[str] | None = None,
    data_source_note: str | None = None,
    effective_available_time_sec_per_day: float | None = None,
) -> FlowDiagnosticsOut:
    """计算流动诊断（V1.1.1：半开统计窗口、边界身份对齐、流量守恒与利特尔检验）。

    ``effective_available_time_sec_per_day`` 为本次诊断实际使用的每日有效工作时间（秒），
    由调用方按唯一规则给定：该次仿真实际采用的有效工时（结果字段 ``daily_working_sec``）
    > 输入快照记录的班次覆盖工时 > 画布可用工时；r_b、T0 与 TH / CT 换算统一使用该值。
    """
    demand = max(float(customer_demand_per_day), 1e-6)
    # T1.10：统一有效工作时间（调用方给定值优先于画布可用工时）
    avail_sec = max(
        float(effective_available_time_sec_per_day or available_time_sec_per_day), 1.0
    )

    # T1.9：无输入快照且无法核验输入一致性时，禁止把历史仿真与当前画布混算
    if static_basis == "current_unverified" and simulation is not None:
        simulation = None
        simulation_graph_changed = False

    kpis = calculate_vsm_kpis(graph, demand, avail_sec, shift_calendars, products)
    ordered = _order_material_nodes(graph)
    net = _build_flow_net(graph, ordered)
    if not net.nodes:
        raise ValueError("图谱中没有可用于流动诊断的物料流节点")

    bnd = _extract_boundary(net, boundary, subrange_start_id, subrange_end_id)
    pm_by_id = {p.node_id: p for p in kpis.process_metrics}
    node_caps = _collect_node_capacities(ordered, kpis.process_metrics, avail_sec)
    catalog = _build_product_catalog(ordered, demand, products, graph)
    is_multi = len(catalog) >= 2
    bom_mults = _compute_bom_multipliers(graph, ordered, products=products)
    node_prod_demands, _accepted_by_node, _explicit_by_node = _propagate_product_demands(
        graph=graph,
        ordered_nodes=ordered,
        catalog=catalog,
        bom_mults=bom_mults,
        shift_calendars=shift_calendars,
        avail_sec=avail_sec,
        products=products,
    )
    routed_by_node = {
        nid: sum(d.values()) for nid, d in node_prod_demands.items()
    }

    # 工序时间
    te_map: dict[str, float] = {}
    tnet_map: dict[str, float] = {}
    proc_avail_secs: list[float] = []
    for pid in bnd.process_ids:
        node = net.node_map[pid]
        t0, te, node_avail, _foreign = _process_times(node, pm_by_id.get(pid), shift_calendars, avail_sec)
        tnet_map[pid] = t0
        te_map[pid] = te
        if node.type != "lead_process":
            proc_avail_secs.append(node_avail)

    up_map, _down_map = _process_graph(net, bnd)
    t0_eff_sec, t0_net_sec, t0_basis, broken = _compute_t0(
        net, bnd, te_map, tnet_map, catalog, up_map
    )

    # T1.15：自定义子段内部无单位转换时按该子段实际零件单位计量
    local_units = _boundary_uses_local_part_units(net, bnd)
    unit_factors = _compute_unit_factors(net)
    if local_units:
        exit_factor = _boundary_exit_unit_factor(bnd, unit_factors)
        boundary_demand = demand * exit_factor
        # kpi_engine 的节点产能已按 BOM 折算为成品等价件，乘回该节点的单位系数得到零件口径
        node_caps = {
            nid: cap * unit_factors.get(nid, 1.0) for nid, cap in node_caps.items()
        }
        static_wip = sum(_buffer_quantity(net.node_map[bid]) for bid in bnd.buffer_ids)
    else:
        boundary_demand = demand
        static_wip = sum(
            _buffer_quantity(net.node_map[bid]) / unit_factors.get(bid, 1.0)
            for bid in bnd.buffer_ids
        )

    rb, rb_basis = _compute_rb(
        net, bnd, pm_by_id, node_caps, is_multi, boundary_demand, bom_mults, routed_by_node
    )
    t0_eff_days = t0_eff_sec / avail_sec
    t0_net_days = t0_net_sec / avail_sec
    w0 = rb * t0_eff_days

    # 动态口径：仿真边界的身份（类型、起止、包含节点）必须与请求边界完全一致才复用
    fallback_reason = bnd.fallback_reason
    sim_stats: FlowBoundarySimStatsOut | None = None
    legacy_sim = False
    if simulation is not None:
        legacy_sim = simulation.flow_metrics_basis != FLOW_BASIS_CURRENT
        if not legacy_sim:
            sim_stats, mismatch_reason = _match_sim_boundary(net, bnd, simulation)
            if sim_stats is None:
                fallback_reason = mismatch_reason
    units_ok = _units_compatible(net, bnd)

    in_process_basis = "simulation"
    static_note: str | None = None
    if sim_stats is not None:
        data_source_mode = "simulation"
        th = sim_stats.throughput_per_day
        wip_buffer = sim_stats.wip_buffer_avg
        wip_in_process: float | None = sim_stats.wip_in_process_avg
        wip = sim_stats.wip_total_avg
        ct_days: float | None = sim_stats.avg_ct_good_days
        ct_p95: float | None = sim_stats.p95_ct_good_days
        if sim_stats.lead_time_basis == "no_output":
            ct_days = None
            ct_p95 = None
        lead_time_basis = sim_stats.lead_time_basis
        window_start: float | None = sim_stats.wip_window_start
        window_end: float | None = sim_stats.wip_window_end
        entries: float | None = sim_stats.entries_count
        exits: float | None = sim_stats.exits_count
        scrap_out: float | None = sim_stats.scrap_out_count
        outflow = sim_stats.outflow_per_day
        ct_all = sim_stats.avg_ct_days
    elif simulation is not None and legacy_sim:
        data_source_mode = "simulation"
        th = simulation.avg_daily_throughput
        wip_buffer = simulation.avg_wip_units
        wip_in_process = None
        in_process_basis = "legacy"
        wip = wip_buffer
        ct_days = simulation.avg_lead_time_days
        ct_p95 = simulation.p95_lead_time_days
        lead_time_basis = "legacy"
        window_start = window_end = entries = exits = scrap_out = None
        outflow = th
        ct_all = simulation.avg_lead_time_days
    else:
        data_source_mode = "static_estimate"
        th = min(boundary_demand, rb)
        wip_buffer = static_wip
        if t0_basis in {"single_path", "main_path"} and not is_multi and t0_eff_days > 0:
            est = th * t0_eff_days
            wip_in_process = est
            in_process_basis = "static_estimate"
            wip = wip_buffer + est
            ct_days = t0_eff_days + (wip_buffer / th if th > 0 else 0.0)
            ct_p95 = None
            static_note = (
                "静态估算：在机件按「吞吐 × 原始流程时间」推算，流动时间 = 原始流程时间 + 缓冲排队时间；"
                "P95 流动时间需要仿真样本，这里不给出。"
            )
        else:
            wip_in_process = None
            in_process_basis = "unavailable"
            wip = wip_buffer
            ct_days = None
            ct_p95 = None
            static_note = (
                "当前边界包含多品种混流、合流或分支，无法可靠估算在机件与流动时间，仅给出缓冲在制品；"
                "请运行仿真获取实测值。"
            )
        lead_time_basis = "inferred_littles_law"
        window_start = window_end = entries = exits = scrap_out = None
        outflow = th
        ct_all = 0.0

    # 瓶颈：仿真瓶颈在边界内时优先，否则取边界内静态负荷最高工序
    bottleneck_id: str | None = None
    bottleneck_label: str | None = None
    if simulation is not None and simulation.sim_bottleneck_node_id in bnd.node_ids:
        bottleneck_id = simulation.sim_bottleneck_node_id
        bottleneck_label = simulation.sim_bottleneck_label
    else:
        cands = [pm_by_id[pid] for pid in bnd.process_ids if pid in pm_by_id]
        if cands:
            top = max(cands, key=lambda p: p.load_ratio_pct)
            bottleneck_id = top.node_id
            bottleneck_label = top.label

    core = FlowCoreMetricsOut(
        th_per_day=round(th, 6),
        wip_units=round(wip, 6),
        wip_buffer_units=round(wip_buffer, 6),
        wip_in_process_units=None if wip_in_process is None else round(wip_in_process, 6),
        in_process_basis=in_process_basis,
        ct_days=None if ct_days is None else round(ct_days, 9),
        ct_p95_days=None if ct_p95 is None else round(ct_p95, 9),
        rb_per_day=round(rb, 6),
        t0_eff_days=round(t0_eff_days, 9),
        t0_net_days=round(t0_net_days, 9),
        w0_units=round(w0, 6),
        wip_to_w0_ratio=round(wip / w0, 6) if w0 > 0 else 0.0,
        ct_to_t0_ratio=(
            round(ct_days / t0_eff_days, 6) if (ct_days is not None and t0_eff_days > 0) else None
        ),
        th_to_rb_ratio=round(th / rb, 6) if rb > 0 else 0.0,
        customer_demand_per_day=round(demand, 6),
        boundary_demand_per_day=round(boundary_demand, 6),
        unconstrained_capacity_per_day=round(kpis.unconstrained_daily_capacity, 6),
        demand_constrained_deliverable_per_day=round(kpis.theoretical_daily_capacity, 6),
        bottleneck_node_id=bottleneck_id,
        bottleneck_label=bottleneck_label,
        t0_basis=t0_basis,
        rb_basis=rb_basis,
        static_estimate_note=static_note,
    )

    balance = _check_flow_balance(data_source_mode, legacy_sim, sim_stats, units_ok)
    littles = _check_littles_law(
        data_source_mode,
        lead_time_basis,
        units_ok,
        balance,
        outflow,
        ct_all,
        wip,
        window_start,
        window_end,
        entries,
        exits,
        scrap_out,
        None if sim_stats is None else sim_stats.ct_sample_coverage,
    )

    applicability = _assess_applicability(
        net, bnd, kpis, graph, te_map, proc_avail_secs, is_multi, rb, boundary_demand
    )

    benchmark: BenchmarkAtWipOut | None = None
    # 旧口径历史结果只读展示，不参与当前基准比较（复审意见 B）
    if (
        rb > 0
        and t0_eff_days > 0
        and not legacy_sim
        and (applicability.level != "restricted" or force_curves)
    ):
        vals = evaluate_at_wip(rb, t0_eff_days, wip)
        if data_source_mode != "simulation":
            # 静态推算值不用于评价实际运行优劣
            level, label = "near", "静态估算或历史不完整数据，不作运行优劣判断"
        elif th > vals["th_pwc"] * 1.05:
            level, label = "better", "当前表现优于一般随机参考"
        elif th < vals["th_pwc"] * 0.95:
            level, label = "worse", "当前表现低于一般随机参考"
        else:
            level, label = "near", "当前表现接近一般随机参考"
        benchmark = BenchmarkAtWipOut(
            wip_units=round(max(1.0, wip), 6),
            th_best_per_day=round(vals["th_best"], 6),
            th_pwc_per_day=round(vals["th_pwc"], 6),
            th_worst_per_day=round(vals["th_worst"], 6),
            ct_best_days=round(vals["ct_best_days"], 9),
            ct_pwc_days=round(vals["ct_pwc_days"], 9),
            ct_worst_days=round(vals["ct_worst_days"], 9),
            position_label=label,
            position_level=level,
        )

    # 旧口径历史结果的工序统计不进入动态诊断（复审意见 B）：瓶颈、过量投料、阻塞与饥饿类诊断
    # 依赖仿真工序的阻塞 / 待料占比，必须为空；只保留基于当前画布静态 KPI 的诊断项。
    sim_proc_by_id = (
        {}
        if (simulation is None or legacy_sim)
        else {p.node_id: p for p in simulation.process_metrics}
    )
    findings = _generate_findings(
        core=core,
        littles=littles,
        balance=balance,
        bnd=bnd,
        net=net,
        kpis=kpis,
        pm_by_id=pm_by_id,
        sim_proc_by_id=sim_proc_by_id,
        up_map=up_map,
        broken_products=broken,
        boundary_demand=boundary_demand,
        dynamic_allowed=not legacy_sim,
    )

    if legacy_sim and data_source_mode == "simulation":
        unit_note = "历史仿真口径：仅缓冲排队在制品（不含在机件）"
    elif local_units:
        unit_note = "该子段实际零件单位（子段内部无单位转换，未折算成品）"
    elif is_multi:
        unit_note = "多品种混合件（按品种需求加权）"
    elif not units_ok:
        unit_note = "按 BOM 折算成品等价件"
    else:
        unit_note = "单一成品件"

    return FlowDiagnosticsOut(
        boundary=bnd.kind,
        boundary_label=bnd.label,
        boundary_fallback_reason=fallback_reason,
        data_source_mode=data_source_mode,
        simulation_run_id=simulation_run_id,
        simulation_graph_changed=simulation_graph_changed,
        static_basis=static_basis,
        input_changed_reasons=list(input_changed_reasons or []),
        data_source_note=data_source_note,
        unit_basis_note=unit_note,
        effective_available_time_sec_per_day=round(avail_sec, 6),
        core=core,
        flow_balance=balance,
        littles_law=littles,
        applicability=applicability,
        benchmark_at_current_wip=benchmark,
        findings=findings,
    )
