"""工厂物理学（Factory Physics）流动诊断引擎（V1.1.1 计量正确性修复）。

统一计量边界（与 DES 的 ``flow_boundaries`` 同口径）：
- manufacturing：首道工序入口 → 末端工序出口，不含原料入口缓冲与成品缓冲；
- delivery：供应商入库 / 首工序投料 → 客户发货（含欠交补交），覆盖全图缓冲与全部工序；
- custom_range：度量起点 → 度量终点之间的诱导子图（终点为缓冲时不含该缓冲）。

静态侧按文档 2.2 计算：单件有效加工时间 t_e、原始流程时间 T0（有效 / 净）、
瓶颈速率 r_b（单品种取边界内网络最大流，多品种取固定配比满载上限 λmax × D）、临界在制品 W0。
动态侧只复用与请求边界身份（类型、起止、包含节点）完全一致、且统计口径为
``FLOW_BASIS_CURRENT`` 的仿真结果；历史结果（缺新字段 / 旧口径）按旧口径降级展示，
不参与流量守恒与利特尔检验。V1.1.1 输出基础诊断规则与当前 WIP 下的三类基准点；
V1.2 T2.1 起输出三条基准曲线采样点（``curves``，受限口径默认留空），波动性拆解见 T2.2。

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

import math
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from backend.kpi_engine import (
    MATERIAL_FLOW_KINDS,
    QUEUE_UNSTABLE_UTILIZATION,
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
    vut_queue_sec,
)
from backend.schemas import (
    # FLOW_BASIS_CURRENT 定义在 backend.schemas（与 sim_engine 共用同一处，避免字面量漂移）
    FLOW_BASIS_CURRENT,
    WIP_SWEEP_MAX_UNITS,
    BenchmarkAtWipOut,
    BenchmarkCurvePointOut,
    CurveApplicabilityOut,
    FlowBalanceOut,
    FlowBoundaryKind,
    FlowBoundarySimStatsOut,
    FlowCoreMetricsOut,
    FlowDiagnosticFindingOut,
    FlowDiagnosticsOut,
    LittlesLawCheckOut,
    ProcessMetricOut,
    ProcessVariabilityOut,
    ProductOut,
    SimulationConfigIn,
    SimulationResultOut,
    UtilSensitivityPointOut,
    VsmGraph,
    VsmKpiOut,
    VsmNode,
    WipSweepPointOut,
    WipSweepRecommendationOut,
    WipSweepResultOut,
    normalize_wip_sweep_points,
    validate_wip_sweep_backorder_target,
    validate_wip_sweep_sim_config,
)
from backend.sim_engine import SimulationCancelledError, run_discrete_simulation

PROCESS_TYPES = frozenset({"process", "assembly_process", "lead_process"})
BUFFER_TYPES = frozenset({"inventory", "supermarket", "fifo_lane"})
FLOW_TYPES = PROCESS_TYPES | BUFFER_TYPES
MAX_PATHS = 200

# 流动时间样本覆盖率阈值：低于该值时样本不足以代表统计期内的离界件，
# 不给出一致 / 稳态 / 不一致结论（V1.1.1 审核 T1.14）
CT_COVERAGE_SUFFICIENT_THRESHOLD = 0.9
# 期初 / 期末在制品漂移阈值：超过该值视为「在制品变化明显」的直接证据
WIP_DRIFT_EVIDENCE_THRESHOLD = 0.15
# 整改 C3（R2-03）：利特尔法则公式残差阈值（%）与极小浮点容差。
# 十进制精确 5% 在二进制浮点下可能算成 5.000000000000004%，直接与 5.0 比较会把
# 「恰好 5%」误判为超阈；统一用 err <= 阈值 + 1e-9 比较，同时保证真超阈
# （如 5.00000333%）依然判不一致。
LITTLES_LAW_ERR_THRESHOLD = 5.0
LITTLES_LAW_ERR_TOLERANCE = 1e-9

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
    denom = uptime * yld
    if denom <= 0:
        # 整改 A5（P1-06）：良率 0（或可用率 0）的工序不产出合格品，有效加工时间按 0 处理
        # （与零 CT 同一退化路径），同时避免除零
        te = 0.0
    else:
        te = ct / denom + (co / batch if co > 0 else 0.0)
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


def _node_on_cycle(net: _FlowNet, nid: str) -> bool:
    """该节点是否位于有向环路上（从自身出发能沿物料流回到自身）。"""
    seen: set[str] = set()
    stack = list(net.succ.get(nid, []))
    while stack:
        cur = stack.pop()
        if cur == nid:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(net.succ.get(cur, []))
    return False


def _serial_benchmark_excluded_nodes(
    net: _FlowNet, bnd: _Boundary, kpis: VsmKpiOut, graph: VsmGraph
) -> set[str]:
    """不适合串联基准的工序节点（整改 B1 / P1-04 前置排除）。

    - 装配合流节点（``assembly_process``）：投入零件与产出总成单位不可比；
    - 位于有向环（返工回路）上的节点；
    - 绑定到负荷超过 100% 的共享工人池的节点。

    跨边界共享工人池、BOM 配比不等于 1 与分支不对称不在此处判定，
    由闭环复核按真实子边界给出结论。
    """
    excluded: set[str] = set()
    for pid in bnd.process_ids:
        if net.node_map[pid].type == "assembly_process" or _node_on_cycle(net, pid):
            excluded.add(pid)
    overloaded_pools = {w.pool_id for w in kpis.worker_pool_metrics if w.overloaded}
    if overloaded_pools:
        ids = bnd.node_ids
        for pid, pool_id in _pool_bindings(graph).items():
            if pool_id in overloaded_pools and pid in ids:
                excluded.add(pid)
    return excluded


def _serial_chain_candidates(net: _FlowNet, bnd: _Boundary) -> list[list[str]]:
    """边界内所有长度 ≥ 2 的纯串联工艺链（按长度降序，起点 / 终点次序稳定）。"""
    up, down = _process_graph(net, bnd)
    order = {pid: idx for idx, pid in enumerate(bnd.process_ids)}
    chains: dict[tuple[str, str], list[str]] = {}
    for pid in bnd.process_ids:
        chain = [pid]
        seen = {pid}
        cur = pid
        while len(down.get(cur, [])) == 1:
            nxt = down[cur][0]
            if len(up.get(nxt, [])) != 1 or nxt in seen:
                break
            chain.append(nxt)
            seen.add(nxt)
            cur = nxt
        for i in range(len(chain)):
            for j in range(i + 1, len(chain)):
                sub = chain[i : j + 1]
                chains.setdefault((sub[0], sub[-1]), sub)
    return sorted(
        chains.values(),
        key=lambda c: (-len(c), order.get(c[0], 0), order.get(c[-1], 0)),
    )


def _is_pure_serial_sub_boundary(net: _FlowNet, bnd: _Boundary) -> bool:
    """子边界内工序是否构成单一串联链（无合流、无分支）。"""
    if len(bnd.process_ids) < 2:
        return False
    up, down = _process_graph(net, bnd)
    return all(
        len(up.get(pid, [])) <= 1 and len(down.get(pid, [])) <= 1 for pid in bnd.process_ids
    )


def _longest_serial_segment(
    net: _FlowNet,
    bnd: _Boundary,
    *,
    kpis: VsmKpiOut,
    graph: VsmGraph,
    te_map: dict[str, float],
    proc_avail_secs: list[float],
    is_multi_product: bool,
    rb_per_day: float,
    demand: float,
) -> list[str] | None:
    """受限拓扑下的建议串联子段（整改 B1 / P1-04）：只返回经闭环复核后非 restricted 的子段。

    1. 先排除不适合串联基准的节点（装配合流、环上节点、超载共享工人池）；
    2. 对所有长度 ≥ 2 的候选串联子段（按长度降序）用真实
       ``_extract_boundary(net, "custom_range", 起点, 终点)`` + ``_assess_applicability(...)``
       做闭环复核，**只返回首个复核结果不为 ``restricted`` 的子段**；
    3. 无任何有效子段时返回 ``None``：前端不再显示「切换到建议串联子段」按钮，
       避免「点完仍受限、同一按钮再次出现」的死循环。
    """
    excluded = _serial_benchmark_excluded_nodes(net, bnd, kpis, graph)
    for chain in _serial_chain_candidates(net, bnd):
        if any(pid in excluded for pid in chain):
            continue
        start_id, end_id = chain[0], chain[-1]
        try:
            sub = _extract_boundary(net, "custom_range", start_id, end_id)
        except ValueError:
            continue
        if not _is_pure_serial_sub_boundary(net, sub):
            continue
        check = _assess_applicability(
            net,
            sub,
            kpis,
            graph,
            te_map,
            proc_avail_secs,
            is_multi_product,
            rb_per_day,
            demand,
            allow_suggestion=False,
        )
        if check.level != "restricted":
            return [start_id, end_id]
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
    allow_suggestion: bool = True,
) -> CurveApplicabilityOut:
    """适用性门禁：restricted / reference / high。

    ``allow_suggestion=False`` 用于建议子段的闭环复核：复核本身不得再递归给出建议。
    """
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

    suggested = (
        _longest_serial_segment(
            net,
            bnd,
            kpis=kpis,
            graph=graph,
            te_map=te_map,
            proc_avail_secs=proc_avail_secs,
            is_multi_product=is_multi_product,
            rb_per_day=rb_per_day,
            demand=demand,
        )
        if (restricted and allow_suggestion)
        else None
    )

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


# 基准曲线采样点数（40–60 之间，另在 W0 与当前在制品处强制插点）
CURVE_BASE_SAMPLES = 48


def build_benchmark_curves(
    rb_per_day: float, t0_days: float, current_wip: float
) -> list[BenchmarkCurvePointOut]:
    """三类基准曲线（Best / PWC / Worst）在 w ∈ [1, w_max] 上的采样点（V1.2 T2.1）。

    横轴上限 w_max = max(4·W0, 1.4·当前在制品, 10)；**按对数等比采样**后在 W0 与当前在制品处强制插点，
    保证 Best / PWC 曲线在 W0 处的折点精确（Best 的 CT 与 TH 都在 W0 处转折）。
    对数采样让拐点附近更密、高 WIP 段更疏：当前在制品远高于 W0 时，前端对数横轴下拐点不会因
    线性等距采样只剩一两个点（V1.2 复审 P2-4）。
    """
    if rb_per_day <= 0 or t0_days <= 0:
        return []
    w0 = rb_per_day * t0_days
    wip_now = max(1.0, current_wip)
    w_max = max(4.0 * w0, 1.4 * wip_now, 10.0)
    xs = [w_max ** (i / (CURVE_BASE_SAMPLES - 1)) for i in range(CURVE_BASE_SAMPLES)]
    xs.extend([w0, wip_now])
    samples: list[float] = []
    for x in sorted(v for v in xs if 1.0 <= v <= w_max):
        if samples and x - samples[-1] <= 1e-6:
            continue
        samples.append(x)

    points: list[BenchmarkCurvePointOut] = []
    for w in samples:
        vals = evaluate_at_wip(rb_per_day, t0_days, w)
        points.append(
            BenchmarkCurvePointOut(
                wip=round(w, 6),
                th_best=round(vals["th_best"], 6),
                th_pwc=round(vals["th_pwc"], 6),
                th_worst=round(vals["th_worst"], 6),
                ct_best_days=round(vals["ct_best_days"], 9),
                ct_pwc_days=round(vals["ct_pwc_days"], 9),
                ct_worst_days=round(vals["ct_worst_days"], 9),
            )
        )
    return points


# ---------- V1.2 T2.2：波动性（CV_0 / CV_e / CV_a）与多机台 VUT 排队 ----------

# 无仿真配置时 CV_0 的全局默认（与 SimulationConfigIn.ct_cv 默认一致）
CV0_DEFAULT = 0.10
# 无仿真配置时的 MTTR 默认（分钟，与 SimulationConfigIn.mttr_min 默认一致）
MTTR_DEFAULT_MIN = 20.0
# 修复时间变异系数 c_r 与换型自身变异 c_co（规格 2.5(2)）
CV_REPAIR_C = 1.0
CV_CHANGEOVER_C = 0.25
# 静态首工序到达变异：默认 0.5；供应商准交率 < 95% 时上调，上限 1.5（规格 2.5(3)）
CV_A_FIRST_DEFAULT = 0.5
CV_A_FIRST_MAX = 1.5
# 利用率-排队敏感度曲线采样点（规格 2.5(4)）
UTIL_SENSITIVITY_GRID = (0.50, 0.60, 0.70, 0.75, 0.80, 0.85, 0.90, 0.93, 0.95, 0.97)
# variability_queue_amplification 触发阈值（规格 2.6）
QUEUE_AMPLIFICATION_UTIL_PCT = 85.0
QUEUE_AMPLIFICATION_CV_E = 0.5
QUEUE_AMPLIFICATION_QUEUE_MULTIPLE = 2.0
# lead_time_tail_risk 触发阈值（规格 2.6）
TAIL_RISK_RATIO = 1.8


def _resolve_cv0(data: dict[str, Any], cfg_ct_cv: float | None) -> tuple[float, str, int | None]:
    """单工序纯加工变异系数 CV_0（整改 B3 / P1-08 统一口径）。

    唯一优先级：**有效秒表样本优先** → 节点手工 ``processCtCv`` → 仿真配置 / 默认 0.10。
    有效样本口径（前后端一致）：先过滤掉非正数与非有限值（``x > 0`` 且有限），过滤后长度 ≥ 3
    即按样本标准差 ÷ 均值计算；混合 ``[-1, 0, 10, 20, 30]`` 时取 ``[10, 20, 30]`` 算出 0.50。
    """
    samples = data.get("fieldCtSamplesSec")
    if isinstance(samples, list):
        vals = [v for v in (_to_float(x, 0.0) for x in samples) if v > 0 and math.isfinite(v)]
        if len(vals) >= 3:
            n = len(vals)
            mean = sum(vals) / n
            if mean > 0:
                var = sum((v - mean) ** 2 for v in vals) / (n - 1)
                return math.sqrt(var) / mean, "stopwatch_samples", n
    node_cv = _to_float(data.get("processCtCv"), -1.0)
    if node_cv >= 0:
        return node_cv, "node_config", None
    if cfg_ct_cv is not None:
        return max(0.0, float(cfg_ct_cv)), "global_default", None
    return CV0_DEFAULT, "global_default", None


def _resolve_mttr_sec(data: dict[str, Any], cfg_mttr_min: float | None) -> float:
    """故障平均修复时间（秒）：节点 ``mttrSec``（引擎实际读取）> 节点 ``mttrMin`` > 仿真配置 > 默认。"""
    node_sec = _to_float(data.get("mttrSec"), 0.0)
    if node_sec > 0:
        return node_sec
    node_min = _to_float(data.get("mttrMin"), 0.0)
    if node_min > 0:
        return node_min * 60.0
    return (cfg_mttr_min if cfg_mttr_min is not None else MTTR_DEFAULT_MIN) * 60.0


def _cv_e_terms(
    cv0: float,
    t0_sec: float,
    availability: float,
    co_sec: float,
    batch: float,
    mttr_sec: float,
    breakdowns_on: bool,
) -> tuple[float, dict[str, float]]:
    """有效加工变异系数 CV_e 及三项方差贡献（规格 2.5(2)）。

    故障项 (1 + c_r²)·A(1 − A)·MTTR / t0；换型项 [p_co(1 − p_co)CO² + p_co(c_co·CO)²] / t_e,base²，
    其中 p_co = 1 / B、t_e,base = t0 / A + CO / B。
    """
    a = min(1.0, max(0.05, availability))
    bd_sq = 0.0
    if breakdowns_on and a < 0.9999 and t0_sec > 0 and mttr_sec > 0:
        bd_sq = (1.0 + CV_REPAIR_C**2) * a * (1.0 - a) * mttr_sec / t0_sec
    co_sq = 0.0
    if co_sec > 0 and batch >= 1:
        p_co = 1.0 / batch
        te_base = t0_sec / a + co_sec / batch
        if te_base > 0:
            co_sq = (
                p_co * (1.0 - p_co) * co_sec**2 + p_co * (CV_CHANGEOVER_C * co_sec) ** 2
            ) / (te_base**2)
    cv_e = math.sqrt(cv0**2 + bd_sq + co_sq)
    return cv_e, {
        "cv0_sq": round(cv0**2, 6),
        "breakdown_sq": round(bd_sq, 6),
        "changeover_sq": round(co_sq, 6),
    }


def _static_cv_d(cv_a: float, cv_e: float, utilization: float, machines: int) -> float:
    """上游离去变异（Linking Equation，规格 2.5(3)）：CV_d² ≈ (1−u²)CV_a² + u²(CV_e²/√m + 1 − 1/√m)。"""
    m = max(1, machines)
    u = min(1.0, max(0.0, utilization))
    root_m = math.sqrt(m)
    return math.sqrt(
        max(0.0, (1.0 - u**2) * cv_a**2 + u**2 * (cv_e**2 / root_m + 1.0 - 1.0 / root_m))
    )


def _upstream_supplier_reliability(graph: VsmGraph, pid: str) -> float | None:
    """工序上游供应商的最低准交率（0–1）；上游没有供应商时返回 None。

    只穿透非工序节点（缓冲 / 运输）回溯，遇到工序即停止，避免把上游工序的供应商算进来。
    """
    rev: dict[str, list[str]] = defaultdict(list)
    for edge in graph.edges:
        if str((edge.data or {}).get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
            continue
        rev[edge.target].append(edge.source)
    node_map = {n.id: n for n in graph.nodes}
    seen = {pid}
    queue = deque([pid])
    rels: list[float] = []
    while queue:
        cur = queue.popleft()
        for src in rev.get(cur, []):
            if src in seen:
                continue
            seen.add(src)
            node = node_map.get(src)
            if node is None:
                continue
            if node.type == "supplier":
                rel = _to_float((node.data or {}).get("reliabilityPct"), 100.0) / 100.0
                rels.append(min(1.0, max(0.0, rel)))
            elif node.type not in PROCESS_TYPES:
                queue.append(src)
    return min(rels) if rels else None


def _first_process_cv_a(graph: VsmGraph, pid: str) -> float:
    """首工序静态到达变异：默认 0.5；供应商准交率 < 95% 时按 0.5 + (1 − 准交率) × 2.0 上调（上限 1.5）。"""
    rel = _upstream_supplier_reliability(graph, pid)
    if rel is not None and rel < 0.95:
        return min(CV_A_FIRST_MAX, CV_A_FIRST_DEFAULT + (1.0 - rel) * 2.0)
    return CV_A_FIRST_DEFAULT


def _topological_processes(process_ids: list[str], up_map: dict[str, list[str]]) -> list[str]:
    """按上游 → 下游排序（``up_map`` 为边界内工序级前驱）；遇到环路时跳过该回边。"""
    order: list[str] = []
    state: dict[str, int] = {}
    id_set = set(process_ids)

    def visit(pid: str) -> None:
        st = state.get(pid, 0)
        if st != 0:
            return
        state[pid] = 1
        for up in up_map.get(pid, []):
            if up in id_set and state.get(up, 0) == 0:
                visit(up)
        state[pid] = 2
        order.append(pid)

    for pid in process_ids:
        visit(pid)
    return order


def _build_process_variability(
    *,
    graph: VsmGraph,
    net: _FlowNet,
    bnd: _Boundary,
    pm_by_id: dict[str, ProcessMetricOut],
    te_map: dict[str, float],
    tnet_map: dict[str, float],
    up_map: dict[str, list[str]],
    sim_proc_by_id: dict[str, Any],
    cfg: SimulationConfigIn | None,
) -> list[ProcessVariabilityOut]:
    """边界内各工序的波动拆解与多机台 VUT 排队估算（V1.2 T2.2）。

    - CV_a 优先取 DES 实测 ``sim_cv_a``；没有实测值时按 Linking Equation 由上游离去变异传递，
      首工序取 0.5（供应商准交率不足时上调）。
    - 利用率优先取仿真工序实测值，否则取静态负荷率。
    - 外协（``lead_process``）没有机台与加工波动，不参与波动拆解。
    - 按批到货时按件 CV_a 会被批内零间隔放大：另给出按批次到达波动 ``sim_cv_a_batch`` 与
      平均批大小 ``sim_batch_size_mean`` 供对照；排队估算仍使用按件 CV_a。
    """
    rows: list[ProcessVariabilityOut] = []
    computed: dict[str, dict[str, float]] = {}
    for pid in _topological_processes(bnd.process_ids, up_map):
        node = net.node_map[pid]
        pm = pm_by_id.get(pid)
        if pm is None or node.type == "lead_process":
            continue
        data = node.data or {}
        t0 = float(tnet_map.get(pid, pm.cycle_time_sec))
        te = float(te_map.get(pid, 0.0))
        machines = max(1, int(pm.machines))
        availability = pm.uptime_pct / 100.0
        co = float(pm.changeover_time_sec)
        batch = max(1.0, float(pm.batch_size))
        cv0, cv0_source, cv0_n = _resolve_cv0(data, None if cfg is None else cfg.ct_cv)
        breakdowns_on = True if cfg is None else bool(cfg.enable_breakdowns)
        mttr_sec = _resolve_mttr_sec(data, None if cfg is None else cfg.mttr_min)
        cv_e, breakdown = _cv_e_terms(cv0, t0, availability, co, batch, mttr_sec, breakdowns_on)

        sim_row = sim_proc_by_id.get(pid)
        sim_cv_a = getattr(sim_row, "sim_cv_a", None) if sim_row is not None else None
        sim_cv_a_batch = getattr(sim_row, "sim_cv_a_batch", None) if sim_row is not None else None
        sim_batch_size_mean = (
            getattr(sim_row, "sim_batch_size_mean", None) if sim_row is not None else None
        )
        sim_cv_e = getattr(sim_row, "sim_cv_e", None) if sim_row is not None else None
        sim_cv_d = getattr(sim_row, "sim_cv_d", None) if sim_row is not None else None
        utilization_pct = (
            float(sim_row.utilization_pct) if sim_row is not None else float(pm.load_ratio_pct)
        )
        u = utilization_pct / 100.0

        if sim_cv_a is not None:
            cv_a, cv_a_source = float(sim_cv_a), "simulation"
        else:
            ups = [up for up in up_map.get(pid, []) if up in computed]
            if ups:
                cv_a = max(computed[up]["cv_d"] for up in ups)
                cv_a_source = "static_linking"
            else:
                cv_a = _first_process_cv_a(graph, pid)
                cv_a_source = "static_first_process"

        queue_unstable = u >= QUEUE_UNSTABLE_UTILIZATION
        queue_sec = None if queue_unstable else vut_queue_sec(cv_a, cv_e, u, machines, te)
        queue_share = (
            queue_sec / (queue_sec + te) * 100.0
            if (queue_sec is not None and (queue_sec + te) > 0)
            else 0.0
        )
        computed[pid] = {
            "cv_a": cv_a,
            "cv_e": cv_e,
            "cv_d": _static_cv_d(cv_a, cv_e, u, machines),
        }
        rows.append(
            ProcessVariabilityOut(
                node_id=pid,
                label=_node_label(node),
                t0_sec=round(t0, 3),
                te_sec=round(te, 3),
                machines=machines,
                utilization_pct=round(utilization_pct, 2),
                cv0=round(cv0, 6),
                cv0_source=cv0_source,
                cv0_sample_count=cv0_n,
                cv_e_breakdown=breakdown,
                cv_e=round(cv_e, 6),
                cv_a=round(cv_a, 6),
                cv_a_source=cv_a_source,
                estimated_queue_sec=None if queue_sec is None else round(queue_sec, 3),
                queue_unstable=queue_unstable,
                queue_share_pct=round(queue_share, 2),
                sim_cv_a=None if sim_cv_a is None else round(float(sim_cv_a), 6),
                sim_cv_a_batch=None if sim_cv_a_batch is None else round(float(sim_cv_a_batch), 6),
                sim_batch_size_mean=(
                    None if sim_batch_size_mean is None else round(float(sim_batch_size_mean), 3)
                ),
                sim_cv_e=None if sim_cv_e is None else round(float(sim_cv_e), 6),
                sim_cv_d=None if sim_cv_d is None else round(float(sim_cv_d), 6),
            )
        )
    return rows


def _build_util_sensitivity(
    rows: list[ProcessVariabilityOut], bottleneck_id: str | None
) -> list[UtilSensitivityPointOut]:
    """为主放大工序生成「利用率-排队时长」敏感度曲线（规格 2.5(4)）。

    目标工序：排队估算最重者；没有可用估算时取瓶颈工序；再没有则取利用率最高者。
    """
    if not rows:
        return []
    target = max(
        (r for r in rows if r.estimated_queue_sec is not None),
        key=lambda r: r.estimated_queue_sec or 0.0,
        default=None,
    )
    if target is None:
        target = next((r for r in rows if r.node_id == bottleneck_id), None)
    if target is None:
        target = max(rows, key=lambda r: r.utilization_pct)
    points: list[UtilSensitivityPointOut] = []
    for u in UTIL_SENSITIVITY_GRID:
        q = vut_queue_sec(target.cv_a, target.cv_e, u, target.machines, target.te_sec)
        if q is None:
            continue
        points.append(
            UtilSensitivityPointOut(
                node_id=target.node_id,
                label=target.label,
                utilization_pct=round(u * 100.0, 2),
                estimated_queue_sec=round(q, 3),
            )
        )
    return points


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

    误差与漂移四象限（整改 B2 / P1-07）：
    1. ``err <= 5%`` 且漂移 ≤ 阈值 → ``consistent``；
    2. ``err <= 5%`` 且漂移 > 阈值 → 绝对变化 ≤ 1.5 件归 ``consistent``（小在制品量下的整数离散波动），
       否则归 ``transient_drift``；**任何 ``err <= 5%`` 的情况都不得判为 ``inconsistent``**；
    3. ``err > 5%`` 且漂移 > 阈值 → ``transient_drift``；
    4. ``err > 5%`` 且漂移 ≤ 阈值 → ``inconsistent``。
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

    if err <= LITTLES_LAW_ERR_THRESHOLD + LITTLES_LAW_ERR_TOLERANCE and drift <= WIP_DRIFT_EVIDENCE_THRESHOLD:
        status = "consistent"
        explanation = (
            f"实测在制品 {wip_units:.2f} 件与「全部离界速率 × 流动时间」推算的 {expected:.2f} 件"
            f"相差 {err:.1f}%，统计期内系统基本处于稳态。"
        )
    elif err <= LITTLES_LAW_ERR_THRESHOLD + LITTLES_LAW_ERR_TOLERANCE:
        # 整改 B2（P1-07）：公式残差已低于 5% 时不得判定为口径错误（inconsistent）。
        # 相对漂移偏大只说明窗口起止在制品在变；小在制品量下的整数离散波动属正常现象。
        delta = abs(we - ws)
        if delta <= 1.5:
            status = "consistent"
            explanation = (
                f"实测在制品 {wip_units:.2f} 件与推算值 {expected:.2f} 件相差 {err:.1f}%，"
                f"期末在制品较期初变化 {delta:.1f} 件：在制品量很小的情况下，"
                "这种整数离散波动属正常现象，统计期内系统基本处于稳态。"
            )
        else:
            status = "transient_drift"
            explanation = (
                f"实测在制品 {wip_units:.2f} 件与推算值 {expected:.2f} 件相差 {err:.1f}%，"
                f"期末在制品较期初变化 {delta:.1f} 件：公式残差低于 5%，"
                "但窗口起止库存变化显著，统计期内系统尚未达到稳态。"
            )
    elif drift > WIP_DRIFT_EVIDENCE_THRESHOLD:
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
    process_variability: list[ProcessVariabilityOut] | None = None,
    lead_time_basis: str = "",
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

    # 9) 波动放大排队（V1.2 T2.2）：高负荷 + 波动大或排队已达有效加工时间的 2 倍
    for row in process_variability or []:
        if row.utilization_pct < QUEUE_AMPLIFICATION_UTIL_PCT:
            continue
        multiple = (
            row.estimated_queue_sec / row.te_sec
            if (row.estimated_queue_sec is not None and row.te_sec > 0)
            else None
        )
        if not (
            row.cv_e >= QUEUE_AMPLIFICATION_CV_E
            or (multiple is not None and multiple >= QUEUE_AMPLIFICATION_QUEUE_MULTIPLE)
        ):
            continue
        is_high = row.utilization_pct >= 95.0 or (multiple is not None and multiple >= 4.0)
        if multiple is not None:
            queue_text = (
                f"估算排队 {row.estimated_queue_sec:.0f} 秒，约为有效加工时间的 {multiple:.1f} 倍"
            )
        elif row.queue_unstable:
            queue_text = "利用率已达 99% 以上，稳态排队公式不再适用（排队发散）"
        else:
            queue_text = "当前无法给出稳态排队估算"
        findings.append(
            FlowDiagnosticFindingOut(
                code="variability_queue_amplification",
                severity="high" if is_high else "warning",
                title="波动放大排队：高负荷工序的等待被波动成倍放大",
                trigger_phenomenon=(
                    f"工序「{row.label}」利用率 {row.utilization_pct:.1f}%，"
                    f"有效加工波动 CV_e = {row.cv_e:.2f}，{queue_text}。"
                ),
                diagnosis_summary=(
                    "高负荷下排队时长与波动的平方成正比：即使产能不变，故障、换型与来料不均也会把等待时间成倍放大。"
                ),
                action_checklist=[
                    "优先降低该工序的波动来源：提升可用率或缩短修复时间、减少换型次数与时间、均衡上游来料",
                    "评估增加机台或分流负荷，把利用率降到 85% 以下",
                    "用离散仿真复核排队与 P95 前置期，不要用静态均值承诺交期",
                ],
                related_node_ids=[row.node_id],
                evidence={
                    "utilization_pct": row.utilization_pct,
                    "cv_e": row.cv_e,
                    "cv_a": row.cv_a,
                    "cv_a_source": row.cv_a_source,
                    "cv0_source": row.cv0_source,
                    "machines": row.machines,
                    "estimated_queue_sec": row.estimated_queue_sec,
                    "queue_multiple_of_te": None if multiple is None else round(multiple, 3),
                    "queue_unstable": row.queue_unstable,
                },
            )
        )

    # 10) 前置期长尾风险（V1.2 T2.2）：仿真观测前置期 P95 / 平均 ≥ 1.8
    if (
        dynamic_allowed
        and lead_time_basis == "observed"
        and core.ct_days is not None
        and core.ct_days > 0
        and core.ct_p95_days is not None
    ):
        tail_ratio = core.ct_p95_days / core.ct_days
        if tail_ratio >= TAIL_RISK_RATIO:
            findings.append(
                FlowDiagnosticFindingOut(
                    code="lead_time_tail_risk",
                    severity="warning",
                    title="前置期长尾风险：P95 明显高于平均值",
                    trigger_phenomenon=(
                        f"仿真观测的平均流动时间 {core.ct_days:.2f} 天，P95 达 {core.ct_p95_days:.2f} 天，"
                        f"为平均值的 {tail_ratio:.1f} 倍。"
                    ),
                    diagnosis_summary="流动时间分布右偏严重：按平均值承诺交期会让大量订单落在尾部而逾期。",
                    action_checklist=[
                        "排查造成长尾的波动源（故障、换型、缺料、批量与投料不均）",
                        "对重点客户按 P95 而不是平均值承诺交期",
                        "用仿真对比降低波动或增加产能后的 P95 变化",
                    ],
                    evidence={
                        "avg_ct_days": core.ct_days,
                        "p95_ct_days": core.ct_p95_days,
                        "p95_to_avg_ratio": round(tail_ratio, 3),
                    },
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
    simulation_config: SimulationConfigIn | None = None,
) -> FlowDiagnosticsOut:
    """计算流动诊断（V1.1.1：半开统计窗口、边界身份对齐、流量守恒与利特尔检验）。

    ``effective_available_time_sec_per_day`` 为本次诊断实际使用的每日有效工作时间（秒），
    由调用方按唯一规则给定：该次仿真实际采用的有效工时（结果字段 ``daily_working_sec``）
    > 输入快照记录的班次覆盖工时 > 画布可用工时；r_b、T0 与 TH / CT 换算统一使用该值。

    ``simulation_config`` 为该次仿真的配置（仅在仿真运行点被采用时传入），用于波动性推导
    （CV_0 回退到 ``ct_cv``、故障项的 MTTR 与「是否启用故障」）；缺省时按静态默认值计算。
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
    curves: list[BenchmarkCurvePointOut] = []
    # 旧口径历史结果只读展示，不参与当前基准比较（复审意见 B）；
    # 受限口径默认不给曲线，需 force_curves=True 或改用 suggested_subrange 子区间
    curves_allowed = (
        rb > 0
        and t0_eff_days > 0
        and not legacy_sim
        and (applicability.level != "restricted" or force_curves)
    )
    if curves_allowed:
        curves = build_benchmark_curves(rb, t0_eff_days, wip)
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

    # 整改 C6（R2-06）：受限拓扑下 force_curves=True 实际输出外推曲线时给出专门警告。
    # 通用「受限 / 不适用」原因不足以说明本次曲线是显式强制外推，调用方（尤其 MCP）必须能一眼识别。
    if applicability.level == "restricted" and force_curves and curves:
        applicability = applicability.model_copy(
            update={
                "forced_extrapolation": True,
                "forced_warning": (
                    "本次三基准曲线为受限拓扑下的显式强制外推输出（force_curves=true）："
                    "该拓扑不满足单品种串联基准的适用条件，曲线仅供专家复核，"
                    "不得直接用于现场投料或产能决策。"
                ),
            }
        )

    # 旧口径历史结果的工序统计不进入动态诊断（复审意见 B）：瓶颈、过量投料、阻塞与饥饿类诊断
    # 依赖仿真工序的阻塞 / 待料占比，必须为空；只保留基于当前画布静态 KPI 的诊断项。
    sim_proc_by_id = (
        {}
        if (simulation is None or legacy_sim)
        else {p.node_id: p for p in simulation.process_metrics}
    )
    # V1.2 T2.2：波动性拆解与多机台 VUT 排队（CV_a 优先取 DES 实测值，旧口径结果不提供实测值）
    process_variability = _build_process_variability(
        graph=graph,
        net=net,
        bnd=bnd,
        pm_by_id=pm_by_id,
        te_map=te_map,
        tnet_map=tnet_map,
        up_map=up_map,
        sim_proc_by_id=sim_proc_by_id,
        cfg=simulation_config if simulation is not None else None,
    )
    utilization_sensitivity = _build_util_sensitivity(process_variability, bottleneck_id)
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
        process_variability=process_variability,
        lead_time_basis=lead_time_basis,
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
        curves=curves,
        process_variability=process_variability,
        utilization_sensitivity=utilization_sensitivity,
        findings=findings,
    )


# ---------- V1.3 T3.2：WIP 控投（CONWIP）扫描实验 ----------

# 双侧 95% 置信区间的 t 临界值（df = 1..30）；df > 30 时按大样本取 1.96
_T_CRIT_975: dict[int, float] = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    11: 2.201,
    12: 2.179,
    13: 2.160,
    14: 2.145,
    15: 2.131,
    16: 2.120,
    17: 2.110,
    18: 2.101,
    19: 2.093,
    20: 2.086,
    21: 2.080,
    22: 2.074,
    23: 2.069,
    24: 2.064,
    25: 2.060,
    26: 2.056,
    27: 2.052,
    28: 2.048,
    29: 2.045,
    30: 2.042,
}

# 默认扫描点：理想临界在制品 W_0 的倍数（去重递增，保底最小 1）
WIP_SWEEP_DEFAULT_RATIOS: tuple[float, ...] = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0)


def default_wip_sweep_points(w0_units: float) -> list[int]:
    """按 W_0 的倍数生成去重递增的整数扫描点（四舍五入，保底最小 1）。"""
    base = max(float(w0_units), 0.0)
    return sorted({max(1, int(math.floor(ratio * base + 0.5))) for ratio in WIP_SWEEP_DEFAULT_RATIOS})


def _sweep_mean(values: list[float], fallback: float) -> float:
    return sum(values) / len(values) if values else fallback


def _ci95_halfwidth(values: list[float]) -> float | None:
    """样本均值的 95% 置信区间半宽（t_{0.975, n-1} · s / √n）。

    整改 A1（P2-02）：有效样本不足 2 个（典型情形：仅 1 次复制）时无法估计置信区间，返回 None，
    绝不返回 0.0——0.0 会被读成「区间宽度为零的精确估计」。
    """
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    variance = sum((v - mean) ** 2 for v in values) / (n - 1)
    t_crit = _T_CRIT_975.get(n - 1, 1.96)
    return t_crit * math.sqrt(variance) / math.sqrt(n)


def manufacturing_boundary_buffer_ids(graph: VsmGraph) -> list[str]:
    """制造边界内的缓冲 / 看板节点 ID（CONWIP 通行卡上限所覆盖的范围）。"""
    ordered = _order_material_nodes(graph)
    net = _build_flow_net(graph, ordered)
    if not net.nodes:
        return []
    return list(_manufacturing_boundary(net).buffer_ids)


def run_wip_sweep_experiment(
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    config: SimulationConfigIn | None = None,
    products: list[ProductOut] | None = None,
    shift_calendars: dict[str, float] | None = None,
    daily_working_sec_override: float | None = None,
    target_service_level_pct: float = 95.0,
    target_otd_pct: float | None = None,
    target_final_delivery_rate_pct: float | None = None,
    backorder_grace_days: float = 3.0,
    min_backorder_clear_rate_pct: float = 80.0,
    wip_points: list[int] | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> WipSweepResultOut:
    """对一组 WIP 上限逐点运行多复制 DES，给出达标推荐区间与瓶颈迁移摘要。

    - 每个扫描点都以 ``wip_cap_mode="conwip"`` + 该点上限重新仿真，配置层保证不会出现「静默使用无上限仿真」。
    - 停滞点（统计期内制造边界既无进入也无合格离界）显式标记，不计入推荐区间、不当作有效产能。
    - 最高扫描点仍不达标时返回 ``target_achievable=False`` 与原因，不给出任何推荐数字。
    - 扫描点在入口严格校验（与 REST / MCP 共用 ``backend.schemas.normalize_wip_sweep_points``）：空数组 / 超过 30 个 / 非整数 / 越界一律抛 ``ValueError``，不截断、不强制转换。
    - 给出 ``target_final_delivery_rate_pct`` 时启用补交口径目标（与交付达成率、OTD 目标同时满足才算达标）：
      达成率按宽限期队列统计（只计发生时刻 ≤ 统计期末 − ``backorder_grace_days`` 的需求事件，队列内期末未清
      欠交计入未达成）；欠交完成率低于 ``min_backorder_clear_rate_pct`` 的扫描点标记 ``backorder_incomplete``，
      不计入推荐区间。跨字段前置校验与 REST / MCP 共用 ``backend.schemas.validate_wip_sweep_backorder_target``。
    """
    base_cfg = config or SimulationConfigIn()
    validate_wip_sweep_sim_config(base_cfg)
    validate_wip_sweep_backorder_target(base_cfg, target_final_delivery_rate_pct, backorder_grace_days)
    # 未启用补交口径目标时不传宽限期，引擎行为与现有口径完全一致
    grace_days = float(backorder_grace_days) if target_final_delivery_rate_pct is not None else 0.0

    # 扫描点严格校验（先于诊断与任何仿真计算）：与 REST / MCP 共用同一套纯校验函数，
    # 不截断、不强制转换，避免绕过接口的内部调用得到与请求不同的扫描实验
    points = normalize_wip_sweep_points(wip_points)

    avail_sec = float(daily_working_sec_override or available_time_sec_per_day)
    diag = compute_flow_diagnostics(
        graph=graph,
        customer_demand_per_day=customer_demand_per_day,
        available_time_sec_per_day=available_time_sec_per_day,
        shift_calendars=shift_calendars,
        products=products,
        boundary="manufacturing",
        static_basis="current",
        effective_available_time_sec_per_day=avail_sec,
        simulation_config=base_cfg,
    )
    w0 = float(diag.core.w0_units or 0.0)
    rb = float(diag.core.rb_per_day or 0.0)

    if points is None:
        points = default_wip_sweep_points(w0)

    reps = int(base_cfg.replications)
    total_runs = len(points) * reps
    out_points: list[WipSweepPointOut] = []
    # 整改 A2（P1-02）：各扫描点补交口径达成率的未舍入原值（与 out_points 下标对齐），供阈值判定使用
    cohort_raw_rates: list[float | None] = []
    # Batch B 复审补丁：即时满足率 / 按期率的未舍入原值（合计事件数 ÷ 合计需求事件数），
    # 与 out_points 下标对齐；历史结果缺合计字段时为 None，判定时回退到展示字段
    service_raw_rates: list[float | None] = []
    otd_raw_rates: list[float | None] = []
    # 整改 C2（R2-02）：各扫描点未通过原因需要带出分子 / 分母，故保留原始事件计数（与下标对齐）
    service_raw_counts: list[tuple[int, int] | None] = []
    otd_raw_counts: list[tuple[int, int] | None] = []
    cohort_raw_counts: list[tuple[float, float] | None] = []
    clear_rate_counts: list[tuple[float, float]] = []

    for idx, cap in enumerate(points):
        if cancel_check is not None and cancel_check():
            raise SimulationCancelledError("WIP 扫描已取消")
        cfg = SimulationConfigIn.model_validate(
            {**base_cfg.model_dump(), "wip_cap_mode": "conwip", "wip_cap_units": float(cap)}
        )

        def _on_progress(done: int, _total: int, _idx: int = idx) -> None:
            if progress_cb is not None:
                progress_cb(min(total_runs, _idx * reps + int(done)), total_runs)

        res = run_discrete_simulation(
            graph=graph,
            customer_demand_per_day=customer_demand_per_day,
            available_time_sec_per_day=available_time_sec_per_day,
            config=cfg,
            products=products,
            daily_working_sec_override=daily_working_sec_override,
            shift_calendars=shift_calendars,
            progress_cb=_on_progress,
            cancel_check=cancel_check,
            backorder_grace_days=grace_days,
        )
        if progress_cb is not None:
            progress_cb(min(total_runs, (idx + 1) * reps), total_runs)

        rep_rows = list(res.replication_summaries or [])
        mfg = (res.flow_boundaries or {}).get("manufacturing")
        # 停滞点：统计期内制造边界既无进入也无合格离界（装配网络某支路独占通行卡的固有现象）
        stalled = bool(mfg is not None and mfg.entries_count <= 1e-9 and mfg.exits_count <= 1e-9)

        # ---------- 整改 A1（P0-01）：扫描口径统一到制造边界，且不做提前舍入 ----------
        # 吞吐 / CT 全部取制造边界口径；旧的全图 daily_throughput / avg_lead_time_days（带 1 位 / 3 位
        # 提前舍入，且随度量点设置变化）不再参与扫描结果。
        th_vals = [
            float(r.mfg_throughput_per_day)
            for r in rep_rows
            if r.mfg_throughput_per_day is not None
        ]
        ct_vals = [
            float(r.mfg_avg_ct_days)
            for r in rep_rows
            if r.mfg_lead_time_basis == "observed" and r.mfg_avg_ct_days is not None
        ]
        th_point = (
            float(mfg.throughput_per_day) if mfg is not None else float(res.avg_daily_throughput)
        )
        ct_basis = mfg.lead_time_basis if mfg is not None else "no_output"
        ct_point: float | None = None
        p95_point: float | None = None
        # 整改 C6（R2-06）：CT 观测样本来源——合格离界样本 / 无合格样本回退全部离界（含报废）/ 无样本
        ct_sample_scope = "none"
        if mfg is not None and ct_basis == "observed":
            # 优先合格离界件观测样本，无合格样本时回退全部观测样本；无观测样本 / 停滞严格为 None
            if mfg.avg_ct_good_days is not None:
                ct_point = mfg.avg_ct_good_days
                p95_point = mfg.p95_ct_good_days
                ct_sample_scope = "good_only"
            else:
                ct_point = mfg.avg_ct_days
                p95_point = mfg.p95_ct_days
                ct_sample_scope = "all_exits_fallback"
        if stalled:
            ct_point = None
            p95_point = None
            ct_sample_scope = "none"

        # ---------- 整改 A2（P1-01）：欠交完成率按未舍入整数合计原值判定 ----------
        if res.backorder_created_total is not None and res.backorder_fulfilled_total is not None:
            bo_created_raw = float(res.backorder_created_total)
            bo_fulfilled_raw = float(res.backorder_fulfilled_total)
        else:
            # 历史结果缺未舍入合计字段时才回退到 1 位小数均值展示字段
            bo_created_raw = float(res.backorder_created_units or 0.0)
            bo_fulfilled_raw = float(res.backorder_fulfilled_units or 0.0)
        raw_clear_rate = (
            (bo_fulfilled_raw / bo_created_raw * 100.0) if bo_created_raw > 0 else 100.0
        )
        # 门槛比较在舍入前进行，展示字段最后再 round 到 2 位
        backorder_incomplete = bool(
            target_final_delivery_rate_pct is not None
            and raw_clear_rate < min_backorder_clear_rate_pct - 1e-9
        )

        # ---------- 整改 A2（P1-02）：宽限期队列入样为 0 → 达成率为空（证据不足），严禁记 100% ----------
        cohort_demand_display: float | None
        if (
            res.backorder_cohort_demand_total is not None
            and res.backorder_cohort_delivered_total is not None
        ):
            cohort_demand_raw = float(res.backorder_cohort_demand_total)
            cohort_delivered_raw = float(res.backorder_cohort_delivered_total)
            cohort_rate_raw: float | None = (
                cohort_delivered_raw / cohort_demand_raw * 100.0 if cohort_demand_raw > 0 else None
            )
            cohort_demand_display = cohort_demand_raw / max(1, reps)
        else:
            cohort_demand_raw = None
            cohort_rate_raw = res.final_delivery_rate_cohort_pct
            cohort_demand_display = None
        cohort_insufficient = bool(
            target_final_delivery_rate_pct is not None
            and cohort_demand_raw is not None
            and cohort_demand_raw <= 0
        )

        # ---------- Batch B 复审补丁：交付类目标按未舍入原值比较 ----------
        demand_total = res.demand_events_total
        if demand_total is not None and demand_total > 0:
            service_raw: float | None = (
                float(res.fulfilled_demand_total) / float(demand_total) * 100.0
                if res.fulfilled_demand_total is not None
                else None
            )
            otd_raw: float | None = (
                float(res.on_time_events_total) / float(demand_total) * 100.0
                if res.on_time_events_total is not None
                else None
            )
        else:
            service_raw = None
            otd_raw = None
        service_raw_rates.append(service_raw)
        otd_raw_rates.append(otd_raw)
        service_raw_counts.append(
            (int(res.fulfilled_demand_total), int(demand_total))
            if service_raw is not None and res.fulfilled_demand_total is not None
            else None
        )
        otd_raw_counts.append(
            (int(res.on_time_events_total), int(demand_total))
            if otd_raw is not None and res.on_time_events_total is not None
            else None
        )
        cohort_raw_counts.append(
            (cohort_demand_raw, cohort_delivered_raw)
            if cohort_demand_raw is not None and cohort_delivered_raw is not None
            else None
        )
        clear_rate_counts.append((bo_fulfilled_raw, bo_created_raw))

        out_points.append(
            WipSweepPointOut(
                wip_cap=cap,
                stalled=stalled,
                th_mean=th_point,
                th_ci95=_ci95_halfwidth(th_vals),
                ct_mean_days=ct_point,
                ct_ci95_days=_ci95_halfwidth(ct_vals),
                ct_p95_days=p95_point,
                ct_lead_time_basis=ct_basis,
                ct_sample_scope=ct_sample_scope,
                avg_wip_observed=(
                    float(mfg.wip_total_avg) if mfg is not None else float(res.avg_wip_units)
                ),
                service_level_pct=float(res.service_level_pct),
                on_time_delivery_pct=float(res.on_time_delivery_pct),
                final_delivery_rate_pct=res.final_delivery_rate_pct,
                final_delivery_rate_cohort_pct=res.final_delivery_rate_cohort_pct,
                backorder_created_units=res.backorder_created_units,
                backorder_fulfilled_units=res.backorder_fulfilled_units,
                backorder_end_units=res.backorder_end_units,
                backorder_clear_rate_pct=round(raw_clear_rate, 2),
                backorder_incomplete=backorder_incomplete,
                backorder_cohort_demand_units=cohort_demand_display,
                backorder_cohort_insufficient=cohort_insufficient,
                fg_wip_window_start=res.fg_wip_window_start,
                fg_wip_window_end=res.fg_wip_window_end,
                fg_net_drawdown_units=res.fg_net_drawdown_units,
                # 稳态可持续警示在全部扫描点跑完后按护栏统一标记
                sustained_capacity_warning=False,
                bottleneck_label=res.sim_bottleneck_label,
                bottleneck_util_pct=float(res.sim_bottleneck_util_pct),
                conwip_active_max_units=res.conwip_active_max_units,
                conwip_blocked_starts=res.conwip_blocked_starts,
            )
        )
        cohort_raw_rates.append(cohort_rate_raw)

    # ---------- 整改 A4（P0-02）+ 整改 C1（R2-01）：稳态可持续护栏 ----------
    demand_day = max(float(customer_demand_per_day), 0.0)
    steady_cap_ratio_pct = (
        min(100.0, (rb / demand_day) * 100.0) if (rb > 0 and demand_day > 0) else 0.0
    )
    required_supply_pct = max(
        float(target_service_level_pct),
        float(target_otd_pct or 0.0),
        float(target_final_delivery_rate_pct or 0.0),
    )
    # 全线静态产能不足：需求长期超过瓶颈有效产能上限且交付目标高于稳态可覆盖比例；
    # 零产能兜底（r_b ≤ 0 且存在正交付目标）同样禁止任何正目标推荐
    globally_unsustainable = bool(
        demand_day > 0
        and required_supply_pct > 0
        and (
            rb <= 1e-9
            or (demand_day > rb + 1e-9 and required_supply_pct > steady_cap_ratio_pct + 1e-6)
        )
    )
    # 目标所需供给（件/天）：逐点实测吞吐必须达到该水平才算「可持续」
    required_good_th = demand_day * (required_supply_pct / 100.0)

    def _delivery_targets_met(idx: int) -> bool:
        """交付类目标是否满足（不含稳态可持续性），用于识别「靠短期窗口看似达标」的点。"""
        point = out_points[idx]
        if point.stalled or point.backorder_incomplete or point.backorder_cohort_insufficient:
            return False
        # Batch B 复审补丁：即时满足率 / 按期率改用未舍入原值（合计事件数 ÷ 合计需求事件数）比较，
        # 避免展示舍入翻转阈值结论；历史结果缺合计字段时回退到展示字段
        sl_value = service_raw_rates[idx]
        if sl_value is None:
            sl_value = point.service_level_pct
        if sl_value < target_service_level_pct - 1e-9:
            return False
        if target_otd_pct is not None:
            otd_value = otd_raw_rates[idx]
            if otd_value is None:
                otd_value = point.on_time_delivery_pct
            if otd_value < target_otd_pct - 1e-9:
                return False
        if target_final_delivery_rate_pct is not None:
            # 补交口径达成率按未舍入原值比较，避免展示舍入翻转阈值结论
            raw_rate = cohort_raw_rates[idx]
            if raw_rate is None or raw_rate < target_final_delivery_rate_pct - 1e-9:
                return False
        return True

    # 整改 C1（R2-01）：逐点实际可持续供给护栏。
    # 只有「实测吞吐低于目标所需供给 且 伴随成品库存净消耗」的点才拦截——
    # 吞吐已达目标所需供给的点（或无净消耗的点）一律不拦截，避免误杀正常扫描点。
    per_point_reject: dict[int, str] = {}
    for _idx, _point in enumerate(out_points):
        if _point.stalled:
            continue
        _note: str | None = None
        if globally_unsustainable:
            _note = (
                f"瓶颈有效产能上限 r_b = {rb:.2f} 件/天 仅能长期覆盖约 {steady_cap_ratio_pct:.1f}% 需求"
                f"（需求 {demand_day:g} 件/天），无法持续满足 {required_supply_pct:g}% 交付目标"
            )
        elif _point.th_mean <= 1e-9:
            _note = (
                f"该上限下实测合格品吞吐为 0，无法提供目标所需的 {required_good_th:.2f} 件/天，"
                "不得当作有效产能"
            )
        else:
            _drawdown = float(_point.fg_net_drawdown_units or 0.0)
            if _drawdown > 1e-6 and _point.th_mean < required_good_th - 1e-6:
                if _point.th_ci95 is not None and _point.th_mean + _point.th_ci95 >= required_good_th - 1e-6:
                    _note = (
                        "实测吞吐均值低于目标所需供给且存在成品库存净消耗，受随机波动影响证据不足以确认"
                        f"长期可持续（实测吞吐 {_point.th_mean:.2f} 件/天，目标所需供给 "
                        f"{required_good_th:.2f} 件/天，成品净消耗约 {_drawdown:.0f} 件），"
                        "建议增加复制次数或延长仿真周期复核"
                    )
                elif _point.th_ci95 is not None:
                    _note = (
                        f"实测吞吐 {_point.th_mean:.2f} 件/天（95% 置信区间上界 "
                        f"{_point.th_mean + _point.th_ci95:.2f} 件/天）低于目标所需供给 "
                        f"{required_good_th:.2f} 件/天，且存在成品库存净消耗约 {_drawdown:.0f} 件："
                        "确定性不足，不得计入推荐区间"
                    )
                else:
                    _note = (
                        f"实测吞吐 {_point.th_mean:.2f} 件/天低于目标所需供给 {required_good_th:.2f} 件/天，"
                        f"且存在成品库存净消耗约 {_drawdown:.0f} 件（单次复制无法估计置信区间）："
                        "不得计入推荐区间"
                    )
        if _note is not None:
            per_point_reject[_idx] = _note
            # 短期交付达标却不可持续的点额外打「吃老本」标记，供推荐原因与前端徽标使用
            if _delivery_targets_met(_idx):
                _point.sustained_capacity_warning = True

    def _meets(idx: int) -> bool:
        """严格达标判定：排除停滞、欠交未清、空队列证据不足、任一交付目标未达、稳态不可持续点。"""
        return (
            _delivery_targets_met(idx)
            and idx not in per_point_reject
            and not out_points[idx].sustained_capacity_warning
        )

    # ---------- 整改 C2（R2-02）：后端统一输出 meets_targets / reject_reason ----------
    def _rate_text(raw: float, counts: tuple[int, int] | None) -> str:
        """未舍入原始率（3 位小数）+ 分子 / 分母。"""
        text = f"{raw:.3f}%"
        if counts is not None and counts[1] > 0:
            text += f"（{counts[0]}/{counts[1]}）"
        return text

    def _display_note(display: float | None, target: float) -> str:
        """展示百分数因四舍五入看似达标时，显式说明判定按未舍入原值。"""
        if display is not None and display >= target - 1e-9:
            return f"（展示值 {display:.2f}% 为四舍五入结果，判定按未舍入原值）"
        return ""

    def _reject_reason(idx: int) -> str:
        """未通过原因：先列交付类未达标项（按未舍入原值），再列逐点可持续供给不足。

        两类原因同时存在时全部列出——交付率原值不足与「吃老本」不可持续互不掩盖，
        前端一行即可看到完整判据。
        """
        point = out_points[idx]
        if point.stalled:
            return "停滞点：统计期内制造边界既无进入也无合格离界，不得当作有效产能"
        parts: list[str] = []
        if point.backorder_incomplete:
            fulfilled, created = clear_rate_counts[idx]
            raw_rate = (fulfilled / created * 100.0) if created > 0 else 100.0
            counts = (int(fulfilled), int(created)) if created > 0 else None
            parts.append(
                f"欠交完成率 {_rate_text(raw_rate, counts)}"
                f"低于门槛 {min_backorder_clear_rate_pct:g}%"
                f"{_display_note(point.backorder_clear_rate_pct, min_backorder_clear_rate_pct)}"
                "：欠交未能基本清完"
            )
        if point.backorder_cohort_insufficient:
            parts.append("宽限期队列入样需求为 0：补交口径达成率证据不足，不得判达标")
        sl_raw = service_raw_rates[idx]
        sl_value = sl_raw if sl_raw is not None else point.service_level_pct
        if sl_value < target_service_level_pct - 1e-9:
            parts.append(
                f"即时满足率 {_rate_text(sl_value, service_raw_counts[idx])}"
                f"低于目标 {target_service_level_pct:g}%"
                f"{_display_note(point.service_level_pct, target_service_level_pct)}"
            )
        if target_otd_pct is not None:
            otd_raw = otd_raw_rates[idx]
            otd_value = otd_raw if otd_raw is not None else point.on_time_delivery_pct
            if otd_value < target_otd_pct - 1e-9:
                parts.append(
                    f"按期率 {_rate_text(otd_value, otd_raw_counts[idx])}"
                    f"低于目标 {target_otd_pct:g}%"
                    f"{_display_note(point.on_time_delivery_pct, target_otd_pct)}"
                )
        if target_final_delivery_rate_pct is not None:
            cohort_raw = cohort_raw_rates[idx]
            if cohort_raw is None or cohort_raw < target_final_delivery_rate_pct - 1e-9:
                cohort_counts = cohort_raw_counts[idx]
                counts = (
                    (int(cohort_counts[1]), int(cohort_counts[0])) if cohort_counts is not None else None
                )
                parts.append(
                    f"补交口径达成率 {_rate_text(cohort_raw or 0.0, counts)}"
                    f"低于目标 {target_final_delivery_rate_pct:g}%"
                    f"{_display_note(point.final_delivery_rate_cohort_pct, target_final_delivery_rate_pct)}"
                )
        if idx in per_point_reject:
            parts.append(per_point_reject[idx])
        return "；".join(parts) if parts else "未达到交付目标"

    for _idx, _point in enumerate(out_points):
        _point.meets_targets = _meets(_idx)
        _point.reject_reason = None if _point.meets_targets else _reject_reason(_idx)


    # 停滞点与欠交未清点都不计入推荐区间，也不作为推荐上界的「下一档」
    not_stalled = [p for p in out_points if not p.stalled]
    eligible = [p for p in not_stalled if not p.backorder_incomplete]
    hit_idx = next((i for i in range(len(out_points)) if _meets(i)), None)
    narrow_note: str | None = None
    if hit_idx is not None:
        low = out_points[hit_idx].wip_cap
        # 整改 A4（P0-03）：上界只沿「连续达标」的已测点向上取，遇到首个停滞 / 不达标点立即停止；
        # 上界必须是已测且达标的点，且不超过 20% 缓冲裕度与扫描上限——禁止越过任何已测失败 /
        # 停滞点，禁止把失败 / 停滞点或超过 WIP_SWEEP_MAX_UNITS 的值塞回 wip_cap_high
        last_ok = hit_idx
        for j in range(hit_idx + 1, len(out_points)):
            if not _meets(j):
                break
            last_ok = j
        margin_cap = min(WIP_SWEEP_MAX_UNITS, max(low + 1, int(math.ceil(low * 1.2))))
        high = low
        for j in range(hit_idx, last_ok + 1):
            cap_j = out_points[j].wip_cap
            if cap_j <= margin_cap:
                high = max(high, cap_j)
        if high == low:
            if last_ok == hit_idx and hit_idx + 1 < len(out_points):
                narrow_note = f"仅上限 {low} 件经验证有效，更高上限出现停滞或不达标"
            elif last_ok > hit_idx:
                narrow_note = (
                    f"更高上限虽连续达标但超出 20% 缓冲裕度（≤ {margin_cap} 件），"
                    f"推荐上界仍取已验证的 {low} 件"
                )
        recommendation = WipSweepRecommendationOut(
            target_achievable=True,
            wip_cap_low=low,
            wip_cap_high=high,
            reason=None,
            target_service_level_pct=target_service_level_pct,
            target_otd_pct=target_otd_pct,
            target_final_delivery_rate_pct=target_final_delivery_rate_pct,
            backorder_grace_days=grace_days if target_final_delivery_rate_pct is not None else None,
            min_backorder_clear_rate_pct=(
                min_backorder_clear_rate_pct if target_final_delivery_rate_pct is not None else None
            ),
        )
    else:
        excluded = sum(1 for p in out_points if p.backorder_incomplete)
        max_drawdown = max(
            (float(p.fg_net_drawdown_units or 0.0) for p in out_points), default=0.0
        )
        any_short_term_met = any(p.sustained_capacity_warning for p in out_points)
        # 整改 C5（R2-05）：存在「短期交付达标但逐点实际可持续供给不足」的点
        per_point_short_term = any(
            (idx in per_point_reject) and _delivery_targets_met(idx)
            for idx in range(len(out_points))
        )
        if not not_stalled:
            # ① 全部停滞优先报告（即使同时存在稳态产能不足）
            reason = (
                "所有扫描点均停滞（统计期内制造边界无进入与产出），"
                "请提高扫描上限或检查装配合流支路平衡"
            )
        elif globally_unsustainable:
            # ② 全线静态产能不足（含零产能兜底）：短期窗口内确实存在「看似达标」的点时，
            # 说明只能来自期初成品库存 / 在制品的消耗；否则直接报告产能不足
            base = (
                f"瓶颈有效产能上限 r_b = {rb:.2f} 件/天 仅能长期覆盖约 "
                f"{steady_cap_ratio_pct:.1f}% 需求（需求 {demand_day:g} 件/天），"
                f"无法持续满足 {required_supply_pct:g}% 交付目标"
            )
            if any_short_term_met and max_drawdown > 0:
                reason = (
                    f"短期统计窗口内因消耗期初成品库存（净消耗约 {max_drawdown:.0f} 件）暂时达标，"
                    f"但{base}，请先扩能或延长仿真周期复核"
                )
            elif any_short_term_met:
                reason = f"短期统计窗口内暂时达标，但{base}，请先扩能或延长仿真周期复核"
            else:
                reason = f"{base}；统计窗口内没有任何扫描点达到交付目标，请先扩能或延长仿真周期复核"
        elif per_point_short_term:
            # ③ 逐点实际可持续供给不足：受控投料吞吐低于目标所需供给，靠期初成品净消耗维持
            reason = (
                f"存在扫描点短期交付达标，但其受控投料吞吐低于目标所需供给 {required_good_th:.2f} 件/天，"
                f"靠期初成品库存净消耗约 {max_drawdown:.0f} 件维持："
                "限 WIP 无法解决产能不足，请先扩能或提高扫描上限后复核"
            )
        elif not_stalled and all(p.backorder_cohort_insufficient for p in not_stalled):
            # ④ 全部非停滞点因宽限期队列入样 0 被排除（证据不足）
            reason = "当前统计窗口与宽限期组合下无符合条件的需求样本（入样 0 笔），证据不足"
        elif not eligible:
            # ⑤ 全部非停滞点因欠交完成率低于门槛被排除：优先报欠交完成率不足，产能只作背景附注
            reason = (
                f"所有扫描点的欠交完成率都低于 {min_backorder_clear_rate_pct:g}%：统计期内欠交未能基本清完，"
                "请延长仿真天数或先解决产能与波动问题"
            )
            if rb > 0 and demand_day > rb + 1e-9:
                reason += (
                    f"（背景：需求 {demand_day:g} 件/天 超过瓶颈有效产能上限 r_b = {rb:.2f} 件/天，"
                    "但本次未达标的主因是欠交完成率不足）"
                )
        elif rb > 0 and demand_day > rb + 1e-9:
            reason = (
                f"需求 {demand_day:g} 件/天 超过瓶颈有效产能上限 r_b = {rb:.2f} 件/天，"
                "限 WIP 无法解决产能不足"
            )
        else:
            reason = "最高扫描点仍未达到目标交付率，请提高扫描上限或先解决产能与波动问题"
            if excluded:
                reason += f"（另有 {excluded} 个扫描点因欠交完成率不足被排除）"
        recommendation = WipSweepRecommendationOut(
            target_achievable=False,
            wip_cap_low=None,
            wip_cap_high=None,
            reason=reason,
            target_service_level_pct=target_service_level_pct,
            target_otd_pct=target_otd_pct,
            target_final_delivery_rate_pct=target_final_delivery_rate_pct,
            backorder_grace_days=grace_days if target_final_delivery_rate_pct is not None else None,
            min_backorder_clear_rate_pct=(
                min_backorder_clear_rate_pct if target_final_delivery_rate_pct is not None else None
            ),
        )

    shifts: list[str] = []
    prev_label: str | None = None
    for point in out_points:
        if point.stalled or not point.bottleneck_label:
            continue
        if prev_label is not None and point.bottleneck_label != prev_label:
            shifts.append(
                f"上限 {point.wip_cap} 件：瓶颈由「{prev_label}」迁移到「{point.bottleneck_label}」"
                f"（利用率 {point.bottleneck_util_pct:.1f}%）"
            )
        prev_label = point.bottleneck_label

    # 整改 B5（P2-01）：口径说明统一为业务中文表述，不再暴露 avg_wip_observed /
    # service_level_pct / final_delivery_rate_pct / proc_unit_factor 等程序字段名与 W_0 / r_b 符号
    notes: list[str] = [
        f"静态理想临界在制品 {w0:.2f} 件，瓶颈有效产能上限 {rb:.2f} 件/天",
        "扫描点的平均在制品按制造边界的时间平均口径统计，与理想临界在制品同口径",
        "即时满足率不含欠交补交；需要含补交口径时看最终交付率（含补交）",
    ]
    if any(node.type == "assembly_process" for node in graph.nodes):
        notes.append(
            "装配合流按折算系数计入通行卡占用，口径偏保守；极小上限下可能出现停滞点"
        )
    if any(point.stalled for point in out_points):
        notes.append("存在停滞点（统计期内无进入与产出）：不计入推荐区间，也不得当作有效产能")
    if target_final_delivery_rate_pct is not None:
        notes.append(
            f"补交口径达成率按宽限期队列统计：只计发生时刻 ≤ 统计期末 − 宽限期 {grace_days:g} 天的需求事件，"
            "队列内期末未清欠交计入未达成"
        )
        notes.append(
            f"欠交完成率 = 期内补交完成 ÷ 期内欠交发生，需 ≥ {min_backorder_clear_rate_pct:g}%；"
            "不达标的扫描点标记「欠交未清」，不计入推荐区间"
        )
    if narrow_note:
        notes.append(narrow_note)
    if any(p.th_ci95 is None or p.ct_ci95_days is None for p in out_points):
        notes.append(
            "仅 1 次复制（或有效样本不足 2 次）时无法估计 95% 置信区间："
            "对应扫描点不显示 ± 区间与置信带，只给单点估计"
        )
    if any(p.backorder_cohort_insufficient for p in out_points):
        notes.append(
            "存在宽限期队列入样需求为 0 的扫描点：补交口径达成率为空（证据不足），不计入推荐区间；"
            "这与「无欠交（无需补交）」不同"
        )
    if any(p.sustained_capacity_warning for p in out_points):
        notes.append(
            "存在稳态产能不足警示点：统计窗口内看似达标，但瓶颈有效产能上限无法长期覆盖需求，"
            "不计入推荐区间"
        )
    if per_point_reject:
        notes.append(
            "存在实测吞吐低于目标所需供给且伴随成品库存净消耗的扫描点："
            "短期交付达标靠期初成品库存维持，不得计入推荐区间"
        )
    if any(p.ct_sample_scope == "all_exits_fallback" for p in out_points):
        notes.append(
            "存在无合格离界样本的扫描点：流动时间回退为全部离界样本（含报废件）均值，"
            "不得当作客户产品流动时间使用"
        )

    return WipSweepResultOut(
        boundary="manufacturing",
        w0_units=round(w0, 6),
        rb_per_day=round(rb, 6),
        points=out_points,
        recommendation=recommendation,
        bottleneck_shifts=shifts,
        notes=notes,
    )
