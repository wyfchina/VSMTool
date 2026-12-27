"""纯 Python 离散事件仿真引擎（Phase 2 · 零新增依赖）。

将画布 VSM 拓扑自动编译为事件队列（heapq）驱动的离散事件仿真模型：
- 仅编译已连入物料流（push/pull/fifo/transport）的节点，保持与静态 KPI 引擎一致；
- 支持并行机台、多产品混线与换型、CT 随机波动、MTBF/MTTR 设备故障、良率报废与返工；
- 支持有限容量阻塞传播、超市看板补货拉动、供应商周期补货、客户节拍拉动、班次日历、预热期与多随机种子蒙特卡洛聚合。
"""

from __future__ import annotations

import heapq
import math
import random
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from backend.kpi_engine import (
    MATERIAL_FLOW_KINDS,
    _order_material_nodes,
    _split_product_tokens,
    _to_float,
    _to_int,
    calculate_vsm_kpis,
)
from backend.schemas import (
    FLOW_BASIS_CURRENT,
    BufferSimMetricOut,
    DailySimPointOut,
    DisruptionSpec,
    FlowBoundarySimStatsOut,
    FormulaDeviationNoticeOut,
    ProcessSimMetricOut,
    ProductOut,
    ProductSimMetricOut,
    ReplicationSummaryOut,
    SimulationConfigIn,
    SimulationResultOut,
    VsmGraph,
    VsmNode,
    WipTimePointOut,
)


def _mean(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


class SimulationCancelledError(Exception):
    """后台仿真任务被用户取消时抛出。"""


def _percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    if len(s) == 1:
        return float(s[0])
    rank = (pct / 100.0) * (len(s) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return float(s[lo])
    frac = rank - lo
    return float(s[lo] + (s[hi] - s[lo]) * frac)


@dataclass
class _Item:
    product_idx: int
    entered_at: float | None  # None 表示 t=0 预装在制品；>=0 表示 t>=0 新投料工件
    measure_started_at: float | None = None
    is_foreign: bool = False
    foreign_ct_sec: float = 0.0
    foreign_co_sec: float = 0.0
    # V1.1 工厂物理学：各测量边界的进入时刻（None 表示该边界内无有效进入时刻，不参与 CT 统计）
    mfg_entered_at: float | None = None  # 首道工序取料时刻（制造边界）
    custom_entered_at: float | None = None  # 通过度量起点的时刻（自定义子区间）
    delivery_entered_at: float | None = None  # 新投料/供应商到货时刻（交付边界）；预装件为 None
    # V1.1.1 审核 T1.11：每个边界对同一工件只登记一次离界（工序完工与缓冲到达共用同一标记）
    mfg_exit_recorded: bool = False
    delivery_exit_recorded: bool = False
    custom_exit_recorded: bool = False


@dataclass
class _BackorderBook:
    """欠交订单簿（P2）：按品种 FIFO 记录「需求发生但无现货」的时刻。

    到货优先补交：成品到货时先冲抵该品种最早的一笔欠交，再进入成品缓冲。
    仅在 ``SimulationConfigIn.enable_backorder`` 开启时创建；关闭时不创建对象，
    行为与历史「缺货即丢单」模型逐位一致。
    """

    avail_sec: float
    queues: dict[int, deque[float]] = field(default_factory=dict)
    total: int = 0
    peak: int = 0
    area_sec: float = 0.0
    last_t: float = 0.0
    created: int = 0
    fulfilled: int = 0
    delays_days: list[float] = field(default_factory=list)
    prod_created: dict[int, int] = field(default_factory=dict)
    prod_fulfilled: dict[int, int] = field(default_factory=dict)

    def _touch(self, now: float) -> None:
        if now > self.last_t:
            self.area_sec += self.total * (now - self.last_t)
            self.last_t = now

    def enqueue(self, prod_idx: int, now: float) -> None:
        self._touch(now)
        self.queues.setdefault(prod_idx, deque()).append(now)
        self.total += 1
        self.created += 1
        self.prod_created[prod_idx] = self.prod_created.get(prod_idx, 0) + 1
        if self.total > self.peak:
            self.peak = self.total

    def has(self, prod_idx: int) -> bool:
        q = self.queues.get(prod_idx)
        return bool(q)

    def fulfill(self, prod_idx: int, now: float) -> float | None:
        """冲抵该品种最早一笔欠交，返回客户等待天数（原需求时刻 → 补交时刻）；无欠交返回 None。"""
        q = self.queues.get(prod_idx)
        if not q:
            return None
        self._touch(now)
        demand_t = q.popleft()
        self.total -= 1
        self.fulfilled += 1
        self.prod_fulfilled[prod_idx] = self.prod_fulfilled.get(prod_idx, 0) + 1
        wait_days = (now - demand_t) / self.avail_sec
        self.delays_days.append(wait_days)
        return wait_days

    def close(self, now: float) -> None:
        self._touch(now)

    def end_units_by_product(self) -> dict[int, int]:
        return {pi: len(q) for pi, q in self.queues.items() if q}


@dataclass
class _BackorderRepStats:
    """单次复制的欠交统计（关闭欠交模型时各项恒为 0）。"""

    created: int
    fulfilled: int
    end_units: int
    peak_units: int
    avg_units: float
    delays_days: list[float]
    prod_created: dict[int, int]
    prod_fulfilled: dict[int, int]
    prod_end_units: dict[int, int]
    daily_end_units: list[float]
    # 宽限期队列口径：发生时刻 ≤ 统计期末 − backorder_grace_days 的需求事件数 / 其中已交付数
    cohort_demand_events: int = 0
    cohort_delivered_events: int = 0


class _ItemQueue:
    """缓冲内的工件队列：按入队顺序存放，并维护按品种的索引。

    对外用法与 ``deque`` 一致（``append`` / ``popleft`` / ``len`` / 布尔判断 / 按序迭代），
    另提供按品种计数与「取该品种最早一件」。原先每次开工判断都要扫描整个队列
    （``has_item_for`` / ``has_enough_for`` / ``pop_for_products`` / 下游分派），
    在十万级批量 + 多品种图上近似二次复杂度；改为索引后这些操作均为 O(品种数)。
    """

    __slots__ = ("_items", "_order", "_by_product", "_counts", "_seq")

    def __init__(self) -> None:
        self._items: dict[int, _Item] = {}
        # 入队序号（升序）；已取出的序号成为墓碑，访问队首时惰性跳过，墓碑过多时整体压实
        self._order: deque[int] = deque()
        self._by_product: dict[int, deque[int]] = {}
        self._counts: dict[int, int] = {}
        self._seq = 0

    def __len__(self) -> int:
        return len(self._items)

    def __bool__(self) -> bool:
        return bool(self._items)

    def __iter__(self) -> Iterator[_Item]:
        items = self._items
        for key in self._order:
            it = items.get(key)
            if it is not None:
                yield it

    def _head_key(self) -> int:
        items = self._items
        order = self._order
        while order:
            if order[0] in items:
                return order[0]
            order.popleft()
        raise IndexError("pop from an empty _ItemQueue")

    def head(self) -> _Item:
        return self._items[self._head_key()]

    def append(self, item: _Item) -> None:
        self._seq += 1
        key = self._seq
        self._items[key] = item
        self._order.append(key)
        q = self._by_product.get(item.product_idx)
        if q is None:
            q = self._by_product[item.product_idx] = deque()
        q.append(key)
        self._counts[item.product_idx] = self._counts.get(item.product_idx, 0) + 1

    def _take(self, key: int) -> _Item:
        """取出序号为 key 的工件；key 必须是队首或该品种最早的存活件。"""
        item = self._items.pop(key)
        pi = item.product_idx
        self._counts[pi] -= 1
        if self._counts[pi] <= 0:
            del self._counts[pi]
        q = self._by_product[pi]
        if q[0] == key:
            q.popleft()
        else:  # 理论上不会发生：key 总是该品种最早的存活件
            q.remove(key)
        if not q:
            del self._by_product[pi]
        if len(self._order) > 2 * len(self._items) + 64:
            live = self._items
            self._order = deque(k for k in self._order if k in live)
        return item

    def popleft(self) -> _Item:
        return self._take(self._head_key())

    def has_for(self, accepted: set[int]) -> bool:
        counts = self._counts
        return any(counts.get(pi, 0) > 0 for pi in accepted)

    def count_for(self, accepted: set[int]) -> int:
        counts = self._counts
        return sum(counts.get(pi, 0) for pi in accepted)

    def strict_count_for(self, accepted: set[int], limit: int) -> int:
        """严格 FIFO：从队首起连续属于 accepted 的件数，最多统计 limit 件。"""
        cnt = 0
        for it in self:
            if it.product_idx not in accepted:
                break
            cnt += 1
            if cnt >= limit:
                break
        return cnt

    def first_key_for(self, accepted: set[int]) -> int | None:
        """这些品种中最早入队的一件的序号（无则 None）。"""
        best: int | None = None
        for pi in accepted:
            q = self._by_product.get(pi)
            if q is not None and (best is None or q[0] < best):
                best = q[0]
        return best

    def pop_first_for(self, accepted: set[int]) -> _Item | None:
        key = self.first_key_for(accepted)
        if key is None:
            return None
        return self._take(key)

    def distinct_products_in_order(self) -> list[int]:
        """队列中出现的品种，按各自最早一件的入队先后排序（每个品种只出现一次）。"""
        return sorted(self._by_product, key=lambda pi: self._by_product[pi][0])


@dataclass
class _BufferSim:
    node_id: str
    label: str
    node_type: str  # inventory | supermarket | fifo_lane | implicit
    explicit: bool
    max_cap: float
    reorder_point: float
    is_supermarket: bool
    queue: _ItemQueue = field(default_factory=_ItemQueue)
    kanban_open: bool = True
    kanban_triggers: int = 0
    delay_sec: float = 0.0
    stock_check_interval_sec: float = 0.0
    is_measure_start: bool = False
    is_measure_end: bool = False
    accepted_products: set[int] | None = None
    exit_strategy: str = "first_free"
    rr_cursor: int = 0
    is_fifo_strict: bool = False
    # 统计累加器（仅在 warmup_sec 之后记录）
    area_wip: float = 0.0
    last_change_t: float = 0.0
    max_wip: int = 0
    total_wait_sec: float = 0.0
    exited_count: int = 0
    upstream_proc_indices: list[int] = field(default_factory=list)
    downstream_proc_indices: list[int] = field(default_factory=list)
    upstream_buf_indices: list[int] = field(default_factory=list)
    downstream_buf_indices: list[int] = field(default_factory=list)
    downstream_buf_indices: list[int] = field(default_factory=list)
    src_node_id: str | None = None

    def record_wip(self, now: float, warmup_sec: float) -> None:
        if now > self.last_change_t:
            start = max(self.last_change_t, warmup_sec)
            if now > start:
                self.area_wip += len(self.queue) * (now - start)
            self.last_change_t = now
        if now >= warmup_sec and len(self.queue) > self.max_wip:
            self.max_wip = len(self.queue)

    def push(self, item: _Item, now: float, warmup_sec: float) -> None:
        self.record_wip(now, warmup_sec)
        self.queue.append(item)
        if now >= warmup_sec and len(self.queue) > self.max_wip:
            self.max_wip = len(self.queue)
        if self.is_supermarket and math.isfinite(self.max_cap) and len(self.queue) >= self.max_cap:
            self.kanban_open = False

    def _on_popped(self, now: float, warmup_sec: float) -> None:
        if self.is_supermarket and not self.kanban_open and len(self.queue) <= self.reorder_point:
            self.kanban_open = True
            if now >= warmup_sec:
                self.kanban_triggers += 1

    def pop(self, now: float, warmup_sec: float) -> _Item | None:
        if not self.queue:
            return None
        self.record_wip(now, warmup_sec)
        item = self.queue.popleft()
        self._on_popped(now, warmup_sec)
        return item

    def has_item_for(self, accepted: set[int] | None, strict_fifo: bool = False) -> bool:
        q = self.queue
        if not q:
            return False
        if accepted is None:
            return True
        if strict_fifo:
            return q.head().product_idx in accepted
        return q.has_for(accepted)

    def has_enough_for(self, accepted: set[int] | None, qty: int, strict_fifo: bool = False) -> bool:
        """是否至少有 qty 件可被本工序取用的在制品（装配合流按 BOM 数量取料用）。"""
        if qty <= 0:
            return True
        q = self.queue
        if not q:
            return False
        if accepted is None:
            return len(q) >= qty
        if strict_fifo:
            return q.strict_count_for(accepted, qty) >= qty
        return q.count_for(accepted) >= qty

    def pop_for_products(
        self,
        accepted: set[int] | None,
        now: float,
        warmup_sec: float,
        strict_fifo: bool = False,
    ) -> _Item | None:
        q = self.queue
        if not q:
            return None
        if accepted is None:
            return self.pop(now, warmup_sec)
        if strict_fifo:
            if q.head().product_idx not in accepted:
                return None
            return self.pop(now, warmup_sec)
        if q.first_key_for(accepted) is None:
            return None
        self.record_wip(now, warmup_sec)
        item = q.pop_first_for(accepted)
        if item is None:
            return None
        self._on_popped(now, warmup_sec)
        return item


@dataclass
class _Welford:
    """在线均值 / 方差统计器（V1.2 T2.2：工序到达、在机有效耗时与离去间隔的变异系数）。"""

    n: int = 0
    mean: float = 0.0
    m2: float = 0.0

    def add(self, x: float) -> None:
        self.n += 1
        delta = x - self.mean
        self.mean += delta / self.n
        self.m2 += delta * (x - self.mean)

    def cv(self, min_n: int = 5) -> float | None:
        """样本标准差 / 均值；样本不足或均值为 0 时返回 None。"""
        if self.n < min_n or self.mean <= 0:
            return None
        var = self.m2 / (self.n - 1)
        return math.sqrt(max(0.0, var)) / self.mean


def _cv_or_none(stats: _Welford) -> float | None:
    v = stats.cv()
    return None if v is None else round(v, 4)


def _avg_optional(values: list[float | None], ndigits: int = 4) -> float | None:
    """多次仿真聚合：对非 None 的取值取均值（全部为 None 时返回 None）。"""
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return round(sum(vals) / len(vals), ndigits)


@dataclass
class _MachineSim:
    state: str = "starved"  # working | changeover | breakdown | blocked | starved
    state_since: float = 0.0
    durations: dict[str, float] = field(
        default_factory=lambda: {
            "working": 0.0,
            "changeover": 0.0,
            "breakdown": 0.0,
            "blocked": 0.0,
            "starved": 0.0,
        }
    )
    foreign_working_sec: float = 0.0
    is_foreign_work: bool = False
    last_was_foreign: bool = False
    current_item: _Item | None = None
    last_product_idx: int | None = None
    units_since_co: int = 0
    remaining_proc_sec: float = 0.0
    proc_started_at: float = 0.0
    next_breakdown_at: float = float("inf")
    working_accum_since_bd: float = 0.0
    epoch: int = 0
    holding_worker_pool: str | None = None
    # V1.1：在机件时间积分（秒·件），仅统计 warmup 之后、且非外协件的时段
    in_process_area_wip: float = 0.0
    # 进入当前状态时是否持有在机件。必须在状态切换点重新判定：current_item 在
    # transition() 调用前就会被改写（开工取料 / 完工清空），直接读它会把上一段
    # 空转时间算成在机、把加工时间漏算。
    holding_item_for_wip: bool = False
    # V1.2 T2.2：当前工件上料（开工取料）时刻，用于统计单件在机有效耗时（含换型与故障中断）
    item_loaded_at: float | None = None

    def transition(self, new_state: str, now: float, warmup_sec: float) -> None:
        if now > self.state_since:
            start = max(self.state_since, warmup_sec)
            if now > start:
                dt = now - start
                self.durations[self.state] += dt
                if self.state == "working" and self.is_foreign_work:
                    self.foreign_working_sec += dt
                if self.holding_item_for_wip:
                    self.in_process_area_wip += dt
        self.state = new_state
        self.state_since = now
        self.holding_item_for_wip = self.current_item is not None and not self.is_foreign_work


@dataclass
class _ProcessSim:
    idx: int
    node_id: str
    label: str
    ct_sec: float
    co_sec: float
    batch_size: int
    uptime: float
    yld: float
    in_buf_indices: list[int] = field(default_factory=list)
    out_buf_indices: list[int] = field(default_factory=list)
    machines: list[_MachineSim] = field(default_factory=list)
    completed_units: int = 0
    scrap_units: int = 0
    rework_units: int = 0
    total_cycle_sec: float = 0.0
    mtbf_sec: float = float("inf")
    mttr_sec: float = 1200.0
    forced_down: bool = False
    shift_off: bool = False
    node_avail_sec: float | None = None
    setup_mode: str = "simple"
    setup_matrix: dict[str, dict[str, float]] = field(default_factory=dict)
    scrap_rate: float = 0.0
    rework_rate: float = 0.0
    rework_at_station: bool = False
    min_rework_sec: float = 0.0
    max_rework_sec: float = 0.0
    is_measure_start: bool = False
    is_measure_end: bool = False
    product_ct_map: dict[str, float] = field(default_factory=dict)
    worker_pool_id: str | None = None
    accepted_products: set[int] | None = None
    exit_strategy: str = "first_free"
    rr_cursor: int = 0
    is_terminal: bool = False
    foreign_orders: list[tuple[str, float, float, float]] = field(default_factory=list)
    foreign_queue: deque[_Item] = field(default_factory=deque)
    foreign_completed_units: int = 0
    input_bom_default: float = 1.0
    is_assembly_type: bool = False
    bom_requirements: dict[int, float] = field(default_factory=dict)
    requires_all_inputs: bool = False
    # 装配合流按品种确定齐料范围：品种下标 -> 该品种需齐料的输入缓冲下标
    assembly_inputs: dict[int, list[int]] = field(default_factory=dict)
    # 装配争用时按品种需求比例轮转：品种下标 -> 需求权重 / 已开工套数（不设品种优先级）
    assembly_weights: dict[int, float] = field(default_factory=dict)
    assembly_started: dict[int, float] = field(default_factory=dict)
    # V1.2 T2.2：到达 / 在机有效耗时 / 离去间隔的在线 Welford 统计（仅 warmup 之后采样）
    cv_a_stats: _Welford = field(default_factory=_Welford)
    cv_e_stats: _Welford = field(default_factory=_Welford)
    cv_d_stats: _Welford = field(default_factory=_Welford)
    last_arrival_at: float | None = None
    last_departure_at: float | None = None
    # V1.2 复审 P2-3：按批次到达统计（同一时刻到达的件归为一批，批内不产生零间隔）
    cv_a_batch_stats: _Welford = field(default_factory=_Welford)
    batch_last_at: float | None = None
    arrival_units: int = 0
    arrival_batches: int = 0


def _resolve_sim_node_accepted(
    node: VsmNode,
    product_keys: list[list[str]],
) -> set[int] | None:
    """解析仿真节点允许承接的产品下标集合；多产品模式下未匹配任何产品名时返回 None（通配全部）。"""
    if len(product_keys) < 2:
        return None
    alias_to_idx: dict[str, int] = {}
    for p_idx, keys in enumerate(product_keys):
        for k in keys:
            if k:
                alias_to_idx[k] = p_idx
    if not alias_to_idx:
        return None

    data = node.data or {}
    entries = data.get("productEntries")
    if isinstance(entries, list) and entries:
        matched: set[int] = set()
        for row in entries:
            if isinstance(row, dict):
                pn = str(row.get("productName") or "").strip()
                if pn in alias_to_idx:
                    matched.add(alias_to_idx[pn])
        if matched:
            return matched

    raw_pname = str(data.get("productName") or "").strip()
    if raw_pname:
        matched = set()
        for tok in _split_product_tokens(raw_pname):
            if tok in alias_to_idx:
                matched.add(alias_to_idx[tok])
        if matched:
            return matched

    return None


def _compile_topology(
    graph: VsmGraph,
    demand: float,
    avail_sec: float,
    config: SimulationConfigIn,
    rng: random.Random,
    shift_calendars: dict[str, float] | None = None,
    product_keys: list[list[str]] | None = None,
    cum_weights: list[float] | None = None,
    product_demands: list[float] | None = None,
) -> tuple[
    list[_ProcessSim],
    list[_BufferSim],
    list[tuple[int, float, int, str]],
    list[int],
    list[int],
    bool,
    dict[str, int],
    dict[str, set[str]],
]:
    """将 VSM 图谱物料流子图编译为支持多支路分流、溢出路由与外部占用的有向离散仿真网络。"""
    p_keys = product_keys or []
    c_weights = cum_weights or [1.0]

    pool_nodes = {n.id: n for n in graph.nodes if n.type == "worker_pool"}
    pool_capacity: dict[str, int] = {
        pid: max(1, _to_int((pn.data or {}).get("totalWorkers"), 1))
        for pid, pn in pool_nodes.items()
    }
    pool_by_label = {
        str((pn.data or {}).get("label") or pid): pid
        for pid, pn in pool_nodes.items()
    }
    edge_pool_map: dict[str, str] = {}
    for edge in graph.edges:
        if edge.source in pool_nodes and edge.target not in pool_nodes:
            edge_pool_map[edge.target] = edge.source
        elif edge.target in pool_nodes and edge.source not in pool_nodes:
            edge_pool_map[edge.source] = edge.target

    ordered = _order_material_nodes(graph)
    if not ordered:
        return [], [], [], [], [], False, pool_capacity, {}

    node_map = {n.id: n for n in ordered}
    # 连线级 BOM 倍率（支线覆盖优先，用于装配合流按 BOM 数量取料）
    edge_bom: dict[tuple[str, str], float] = {}
    for edge in graph.edges:
        if str(edge.data.get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source in node_map and edge.target in node_map and edge.source != edge.target:
            rb = (edge.data or {}).get("bomMultiplier")
            if rb is not None and rb != "":
                parsed = _to_float(rb, -1.0)
                if parsed > 0:
                    edge_bom[(edge.source, edge.target)] = max(0.1, parsed)
    flow_types = {"process", "assembly_process", "lead_process", "inventory", "supermarket", "fifo_lane"}
    flow_nodes = [n for n in ordered if n.type in flow_types]
    if not flow_nodes:
        return [], [], [], [], [], False, pool_capacity, {}
    flow_id_set = {n.id for n in flow_nodes}

    # 构建完整物料流有向邻接表，并穿透非流程节点（供应商/运输/客户）直连相邻流程节点
    raw_adj: dict[str, list[str]] = {}
    for nid in node_map:
        raw_adj[nid] = []
    seen_pairs: set[tuple[str, str]] = set()
    for edge in graph.edges:
        if str(edge.data.get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source in node_map and edge.target in node_map and edge.source != edge.target:
            pair = (edge.source, edge.target)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                raw_adj[edge.source].append(edge.target)
    for u in raw_adj:
        raw_adj[u].sort(key=lambda nid: (node_map[nid].position.y, node_map[nid].position.x, nid))

    def _reach_next_flows(start_id: str, include_self: bool = False) -> list[str]:
        found: list[str] = []
        seen: set[str] = set()
        q: deque[str] = deque([start_id] if include_self else raw_adj.get(start_id, []))
        while q:
            curr = q.popleft()
            if curr in seen:
                continue
            seen.add(curr)
            if curr in flow_id_set and (include_self or curr != start_id):
                found.append(curr)
                continue
            for nxt in raw_adj.get(curr, []):
                if nxt not in seen:
                    q.append(nxt)
        found.sort(key=lambda nid: (node_map[nid].position.y, node_map[nid].position.x, nid))
        return found

    flow_succs: dict[str, list[str]] = {n.id: _reach_next_flows(n.id) for n in flow_nodes}
    flow_indeg: dict[str, int] = {n.id: 0 for n in flow_nodes}
    for u, succs in flow_succs.items():
        for v in succs:
            flow_indeg[v] += 1

    # 单链且无多产品明细的阶段命名图谱（如 原材料→半成品→成品），关闭按产品名过滤避免误阻断
    disable_product_filter = False
    has_pe = any(
        isinstance((n.data or {}).get("productEntries"), list) and bool((n.data or {}).get("productEntries"))
        for n in flow_nodes
    )
    has_branch = any(len(flow_succs.get(nid, [])) >= 2 or flow_indeg.get(nid, 0) >= 2 for nid in flow_id_set)
    if not has_pe and not has_branch and len(p_keys) >= 2:
        raw_acc = {n.id: _resolve_sim_node_accepted(n, p_keys) for n in flow_nodes}
        for u, succs in flow_succs.items():
            if len(succs) == 1:
                au = raw_acc.get(u)
                av = raw_acc.get(succs[0])
                if au is not None and av is not None and au.isdisjoint(av):
                    disable_product_filter = True
                    break

    def _node_acc(node: VsmNode) -> set[int] | None:
        return None if disable_product_filter else _resolve_sim_node_accepted(node, p_keys)

    # 控制中心 (PPS) 排程间隔
    pps_interval_sec = 0.0
    pps_extra_lot = 0.0
    for n in graph.nodes:
        if n.type == "control":
            nd = n.data or {}
            dh = _to_float(nd.get("dispositionIntervalHours"), 0.0)
            if dh > 0:
                pps_interval_sec = dh * 3600.0
                pps_extra_lot = max(0.0, _to_float(nd.get("extraLotSize"), 0.0))
                break

    m_starts = [
        i
        for i, n in enumerate(flow_nodes)
        if str((n.data or {}).get("measurementPoint") or "none") in {"start", "both"}
    ]
    m_ends = [
        i
        for i, n in enumerate(flow_nodes)
        if str((n.data or {}).get("measurementPoint") or "none") in {"end", "both"}
    ]
    has_measure_range = len(m_starts) == 1 and len(m_ends) == 1 and m_starts[0] <= m_ends[0]
    start_node_id = flow_nodes[m_starts[0]].id if has_measure_range else None
    end_node_id = flow_nodes[m_ends[0]].id if has_measure_range else None

    buffers: list[_BufferSim] = []
    processes: list[_ProcessSim] = []
    buf_idx_by_id: dict[str, int] = {}
    proc_idx_by_id: dict[str, int] = {}

    alias_to_idx: dict[str, int] = {}
    for p_idx, keys in enumerate(p_keys):
        for k in keys:
            if k:
                alias_to_idx[k] = p_idx

    def _make_explicit_buf(node: VsmNode) -> int:
        d = node.data or {}
        acc = _node_acc(node)
        entries = d.get("productEntries")
        init_items: list[_Item] = []
        if isinstance(entries, list) and entries:
            per_prod: list[tuple[int, int]] = []
            untagged_qty = 0
            for r in entries:
                if not isinstance(r, dict):
                    continue
                rq = max(0, _to_int(r.get("quantity"), 0))
                pn = str(r.get("productName") or "").strip()
                if pn in alias_to_idx and rq > 0:
                    per_prod.append((alias_to_idx[pn], rq))
                else:
                    untagged_qty += rq
            if per_prod:
                rem_map = {pi: q for pi, q in per_prod}
                keys_order = [pi for pi, _ in per_prod]
                while any(rem_map[pi] > 0 for pi in keys_order):
                    for pi in keys_order:
                        if rem_map[pi] > 0:
                            init_items.append(_Item(product_idx=pi, entered_at=None))
                            rem_map[pi] -= 1
                qty = len(init_items) + untagged_qty
                for _ in range(untagged_qty):
                    pi = rng.choice(sorted(acc)) if acc else _pick_product(rng, c_weights)
                    init_items.append(_Item(product_idx=pi, entered_at=None))
            else:
                qty = untagged_qty if untagged_qty > 0 else max(0, _to_int(d.get("quantity"), 0))
        else:
            qty = max(0, _to_int(d.get("quantity"), 0))

        if not init_items and qty > 0:
            if acc:
                acc_list = sorted(acc)
                for q_i in range(qty):
                    init_items.append(_Item(product_idx=acc_list[q_i % len(acc_list)], entered_at=None))
            elif len(p_keys) >= 2:
                # 多产品按混合权重轮询分布，避免初期队列单一品种阻塞
                for _ in range(qty):
                    init_items.append(_Item(product_idx=_pick_product(rng, c_weights), entered_at=None))
            else:
                for _ in range(qty):
                    init_items.append(_Item(product_idx=0, entered_at=None))

        raw_cap = _to_float(d.get("maxCapacity"), 0.0)
        is_sm = node.type == "supermarket"
        is_fifo = node.type == "fifo_lane"
        if raw_cap > 0:
            max_cap = raw_cap
        elif is_sm:
            max_cap = max(float(qty) * 1.5, 400.0)
        elif is_fifo:
            max_cap = max(float(qty), 50.0)
        else:
            max_cap = float("inf")
        reorder = _to_float(d.get("reorderPoint"), 0.0)
        if is_sm and reorder <= 0 and math.isfinite(max_cap):
            reorder = max_cap * 0.45
        b = _BufferSim(
            node_id=node.id,
            label=str(d.get("label") or node.id),
            node_type=node.type,
            explicit=True,
            max_cap=max_cap,
            reorder_point=reorder,
            is_supermarket=is_sm,
            kanban_open=(not is_sm) or (qty <= reorder) or (qty < max_cap),
            delay_sec=max(0.0, _to_float(d.get("delayTimeSec"), 0.0)),
            stock_check_interval_sec=max(0.0, _to_float(d.get("stockCheckIntervalSec"), 0.0)),
            is_measure_start=(node.id == start_node_id),
            is_measure_end=(node.id == end_node_id),
            accepted_products=acc,
            exit_strategy=str(d.get("exitStrategy") or "first_free"),
            is_fifo_strict=bool(d.get("isFifo", False)) or is_fifo,
            src_node_id=node.id,
        )
        for it in init_items:
            b.queue.append(it)
        buffers.append(b)
        idx = len(buffers) - 1
        buf_idx_by_id[node.id] = idx
        return idx

    def _make_process(node: VsmNode) -> int:
        d = node.data or {}
        input_bom_default = max(
            0.1, _to_float(d.get("bomMultiplier"), 2.0 if node.type == "assembly_process" else 1.0)
        )
        is_assembly_type = node.type == "assembly_process"
        acc = _node_acc(node)
        product_ct_map: dict[str, float] = {}
        entries = d.get("productEntries")
        entry_cts: list[float] = []
        if isinstance(entries, list):
            for row in entries:
                if isinstance(row, dict) and str(row.get("productName") or "").strip():
                    pname = str(row.get("productName")).strip()
                    rct = _to_float(row.get("cycleTimeSec"), 0.0)
                    if rct > 0:
                        product_ct_map[pname] = rct
                        entry_cts.append(rct)

        if node.type == "lead_process":
            lt_min = _to_float(d.get("leadTimeMin"), -1.0)
            ct = max(1.0, lt_min * 60.0) if lt_min >= 0 else max(1.0, _to_float(d.get("leadTimeSec"), 60.0))
            co = 0.0
            batch = 1
            machines_n = max(1, min(60, _to_int(d.get("maxConcurrency"), 20)))
            uptime = 1.0
            yld = 1.0
            mttr_sec = 0.0
            mtbf_sec = float("inf")
            setup_mode = "simple"
            setup_matrix: dict[str, dict[str, float]] = {}
            node_avail_sec = None
            scrap_rate = 0.0
            rework_rate = 0.0
            rework_at_station = False
            min_rew = 0.0
            max_rew = 0.0
            foreign_specs: list[tuple[str, float, float, float]] = []
        else:
            # 整改 A5（P1-06）：不再静默回退 30 秒。CT 缺失或 ≤ 0 且产品明细中无有效正 CT 时直接拒绝，
            # 避免「零 CT 被当成 30 秒」跑出看似合理的吞吐。
            raw_ct = _to_float(d.get("cycleTimeSec"), 0.0)
            if raw_ct > 0:
                ct = max(0.5, raw_ct)
            elif entry_cts:
                ct = max(0.5, sum(entry_cts) / len(entry_cts))
            else:
                raise ValueError(
                    f"工序「{str(d.get('label') or node.id)}」缺少有效的正加工周期时间（CT），无法运行仿真"
                )
            co = max(0.0, _to_float(d.get("changeoverTimeSec"), 0.0))
            batch = max(1, _to_int(d.get("batchSize"), 1))
            machines_n = max(1, _to_int(d.get("machines"), 1))
            uptime = min(1.0, max(0.05, _to_float(d.get("uptimePct"), 100.0) / 100.0))
            # 整改 A5（P1-06）：良率合法范围 [0, 1]，不再静默抬到 5%——良率 0 必须真实产出 0 件合格品
            yld = min(1.0, max(0.0, _to_float(d.get("yieldPct"), 100.0) / 100.0))
            node_mttr_sec = _to_float(d.get("mttrSec"), 0.0)
            mttr_sec = node_mttr_sec if node_mttr_sec > 0 else config.mttr_min * 60.0
            mtbf_sec = (
                mttr_sec * uptime / (1.0 - uptime)
                if config.enable_breakdowns and uptime < 0.9999
                else float("inf")
            )
            setup_mode = str(d.get("setupMode") or "simple")
            raw_mat = d.get("setupMatrix")
            setup_matrix = {}
            if isinstance(raw_mat, dict):
                for sk, row in raw_mat.items():
                    if isinstance(row, dict):
                        setup_matrix[str(sk)] = {
                            str(dk): max(0.0, _to_float(dv, 0.0)) for dk, dv in row.items()
                        }
            cal_id = str(d.get("shiftCalendarId") or "")
            node_avail_sec = (
                float(shift_calendars[cal_id])
                if (shift_calendars and cal_id in shift_calendars)
                else None
            )
            eff_avail = node_avail_sec if node_avail_sec is not None else avail_sec
            # 整改 A5（P1-06）：报废率 / 返修率合法范围 [0, 1]，不再静默压到 95%——
            # 报废率 100% 必须真实产出 0 件合格品
            scrap_rate = min(1.0, max(0.0, _to_float(d.get("scrapRatePct"), 0.0) / 100.0))
            rework_rate = min(1.0, max(0.0, _to_float(d.get("reworkRatePct"), 0.0) / 100.0))
            rework_at_station = bool(d.get("reworkAtStation", False))
            min_rew = max(0.0, _to_float(d.get("minReworkSec"), 0.0))
            max_rew = max(min_rew, _to_float(d.get("maxReworkSec"), 0.0))

            foreign_specs = []
            raw_foreign = d.get("foreignOrders")
            if isinstance(raw_foreign, list):
                for row in raw_foreign:
                    if not isinstance(row, dict):
                        continue
                    fname = str(row.get("name") or "外部订单").strip()
                    fmode = str(row.get("mode") or "demand_ct")
                    if fmode == "time_share":
                        occ_min = _to_float(row.get("dailyOccupiedMin"), 0.0)
                        if occ_min > 0:
                            occ_sec = occ_min * 60.0
                        else:
                            occ_pct = min(99.0, max(0.0, _to_float(row.get("occupiedPct"), 0.0)))
                            occ_sec = eff_avail * (occ_pct / 100.0)
                        if occ_sec > 0:
                            rep_ct = max(20.0, ct)
                            f_dem = (occ_sec * machines_n) / rep_ct
                            foreign_specs.append((fname, eff_avail / max(1e-6, f_dem), rep_ct, 0.0))
                    else:
                        f_dem = max(0.0, _to_float(row.get("dailyDemand"), 0.0))
                        f_ct = max(0.0, _to_float(row.get("cycleTimeSec"), 0.0))
                        f_co = max(0.0, _to_float(row.get("changeoverTimeSec"), 0.0))
                        if f_dem > 0 and f_ct > 0:
                            foreign_specs.append((fname, eff_avail / f_dem, f_ct, f_co))

        proc_idx = len(processes)
        machs: list[_MachineSim] = []
        for _ in range(machines_n):
            m = _MachineSim()
            if math.isfinite(mtbf_sec):
                m.next_breakdown_at = rng.expovariate(1.0 / mtbf_sec)
            machs.append(m)

        shared_grp = str(d.get("sharedWorkerGroup") or "").strip()
        assigned_pool_id: str | None = None
        if node.type in {"process", "assembly_process"}:
            if shared_grp in pool_nodes:
                assigned_pool_id = shared_grp
            elif shared_grp in pool_by_label:
                assigned_pool_id = pool_by_label[shared_grp]
            elif node.id in edge_pool_map:
                assigned_pool_id = edge_pool_map[node.id]

        processes.append(
            _ProcessSim(
                idx=proc_idx,
                node_id=node.id,
                label=str(d.get("label") or node.id),
                ct_sec=ct,
                co_sec=co,
                batch_size=batch,
                uptime=uptime,
                yld=yld,
                machines=machs,
                mtbf_sec=mtbf_sec,
                mttr_sec=mttr_sec,
                node_avail_sec=node_avail_sec,
                setup_mode=setup_mode,
                setup_matrix=setup_matrix,
                scrap_rate=scrap_rate,
                rework_rate=rework_rate,
                rework_at_station=rework_at_station,
                min_rework_sec=min_rew,
                max_rework_sec=max_rew,
                is_measure_start=(node.id == start_node_id),
                is_measure_end=(node.id == end_node_id),
                product_ct_map=product_ct_map,
                worker_pool_id=assigned_pool_id,
                accepted_products=acc,
                exit_strategy=str(d.get("exitStrategy") or "first_free"),
                foreign_orders=foreign_specs,
                input_bom_default=input_bom_default,
                is_assembly_type=is_assembly_type,
            )
        )
        proc_idx_by_id[node.id] = proc_idx
        return proc_idx

    for node in flow_nodes:
        if node.type in {"inventory", "supermarket", "fifo_lane"}:
            _make_explicit_buf(node)
        else:
            _make_process(node)

    # 根据 flow_succs 建立真实有向连接
    for u_id, succ_ids in flow_succs.items():
        if u_id in buf_idx_by_id:
            bu = buf_idx_by_id[u_id]
            for v_id in succ_ids:
                if v_id in proc_idx_by_id:
                    pv = proc_idx_by_id[v_id]
                    if pv not in buffers[bu].downstream_proc_indices:
                        buffers[bu].downstream_proc_indices.append(pv)
                    if bu not in processes[pv].in_buf_indices:
                        processes[pv].in_buf_indices.append(bu)
                elif v_id in buf_idx_by_id:
                    bv = buf_idx_by_id[v_id]
                    if bv not in buffers[bu].downstream_buf_indices:
                        buffers[bu].downstream_buf_indices.append(bv)
                    if bu not in buffers[bv].upstream_buf_indices:
                        buffers[bv].upstream_buf_indices.append(bu)
        elif u_id in proc_idx_by_id:
            pu = proc_idx_by_id[u_id]
            for v_id in succ_ids:
                if v_id in buf_idx_by_id:
                    bv = buf_idx_by_id[v_id]
                    if bv not in processes[pu].out_buf_indices:
                        processes[pu].out_buf_indices.append(bv)
                    if pu not in buffers[bv].upstream_proc_indices:
                        buffers[bv].upstream_proc_indices.append(pu)
                elif v_id in proc_idx_by_id:
                    pv = proc_idx_by_id[v_id]
                    mid_b = _BufferSim(
                        node_id=f"__mid_{u_id}_{v_id}",
                        label=f"{processes[pu].label}->{processes[pv].label}队列",
                        node_type="implicit",
                        explicit=False,
                        max_cap=4.0,
                        reorder_point=0.0,
                        is_supermarket=False,
                        accepted_products=processes[pv].accepted_products,
                        upstream_proc_indices=[pu],
                        downstream_proc_indices=[pv],
                        src_node_id=u_id,
                    )
                    buffers.append(mid_b)
                    mb_idx = len(buffers) - 1
                    processes[pu].out_buf_indices.append(mb_idx)
                    processes[pv].in_buf_indices.append(mb_idx)

    # 识别供应商供料入口缓冲（每个显式供应商映射到它指向的入口流程节点/缓冲）
    supplier_nodes = [n for n in ordered if n.type == "supplier"]
    supplier_schedules: list[tuple[int, float, int, str]] = []
    entry_buf_indices: list[int] = []

    def _ensure_entry_buf_for_flow(fid: str) -> int | None:
        if fid in buf_idx_by_id:
            return buf_idx_by_id[fid]
        if fid in proc_idx_by_id:
            p_idx = proc_idx_by_id[fid]
            p = processes[p_idx]
            for ib in p.in_buf_indices:
                if not buffers[ib].upstream_proc_indices:
                    return ib
            in_b = _BufferSim(
                node_id=f"__in_{p.node_id}",
                label=f"{p.label}入口队列",
                node_type="implicit",
                explicit=False,
                max_cap=float("inf"),
                reorder_point=0.0,
                is_supermarket=False,
                accepted_products=p.accepted_products,
                downstream_proc_indices=[p_idx],
            )
            buffers.append(in_b)
            ib_idx = len(buffers) - 1
            p.in_buf_indices.append(ib_idx)
            return ib_idx
        return None

    for sup in supplier_nodes:
        sd = sup.data or {}
        freq_days = max(0.25, _to_float(sd.get("deliveryFrequencyDays"), 5.0))
        batch_sz = max(1.0, _to_float(sd.get("batchSize"), demand * freq_days))
        if pps_interval_sec > 0:
            interval_sec = pps_interval_sec
            qty = max(1, int(round(demand * (pps_interval_sec / avail_sec) + pps_extra_lot)))
        else:
            interval_sec = freq_days * avail_sec
            qty = max(1, int(round(batch_sz)))
        targets = _reach_next_flows(sup.id)
        for tgt in targets:
            eb = _ensure_entry_buf_for_flow(tgt)
            if eb is not None:
                supplier_schedules.append((eb, interval_sec, qty, sup.id))
                if eb not in entry_buf_indices:
                    entry_buf_indices.append(eb)

    # 每个供应商沿物料流可达的全部节点（含自身），用于把扰动目标绑定到具体供应商/物流路径
    supplier_reach: dict[str, set[str]] = {}
    for sup in supplier_nodes:
        seen: set[str] = {sup.id}
        queue: deque[str] = deque([sup.id])
        while queue:
            curr = queue.popleft()
            for nxt in raw_adj.get(curr, []):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        supplier_reach[sup.id] = seen

    # 无上游工序也未绑定供应商的入口流程（包括直接以库存作为入口的拓扑），启用无限供料并补齐隐式入口队列
    if not supplier_schedules:
        for b_idx, b in enumerate(buffers):
            if not b.upstream_proc_indices and not b.upstream_buf_indices and b_idx not in entry_buf_indices:
                entry_buf_indices.append(b_idx)
        for p in processes:
            if not p.in_buf_indices:
                eb = _ensure_entry_buf_for_flow(p.node_id)
                if eb is not None and eb not in entry_buf_indices:
                    entry_buf_indices.append(eb)
                    acc_list = sorted(p.accepted_products) if p.accepted_products else None
                    for _ in range(50):
                        pi = rng.choice(acc_list) if acc_list else _pick_product(rng, c_weights)
                        buffers[eb].queue.append(_Item(product_idx=pi, entered_at=0.0))

    # 为末端工序（无任何下游缓冲）创建隐式成品输出队列
    for p in processes:
        if not p.out_buf_indices:
            out_b = _BufferSim(
                node_id=f"__out_{p.node_id}",
                label=f"{p.label}成品输出队列",
                node_type="implicit",
                explicit=False,
                max_cap=float("inf"),
                reorder_point=0.0,
                is_supermarket=False,
                accepted_products=p.accepted_products,
                upstream_proc_indices=[p.idx],
            )
            buffers.append(out_b)
            ob_idx = len(buffers) - 1
            p.out_buf_indices.append(ob_idx)

    # 仅保留无任何下游工序的末端缓冲作为成品交付缓冲 fg_buf_indices
    def _buf_has_downstream_proc(b_idx: int, seen: set[int] | None = None) -> bool:
        s = seen or set()
        if b_idx in s:
            return False
        s.add(b_idx)
        b = buffers[b_idx]
        if b.downstream_proc_indices:
            return True
        return any(_buf_has_downstream_proc(db, s) for db in b.downstream_buf_indices)

    fg_buf_indices = [idx for idx in range(len(buffers)) if not _buf_has_downstream_proc(idx)]
    for p in processes:
        p.is_terminal = all(not _buf_has_downstream_proc(ob) for ob in p.out_buf_indices)

    # fifo_lane 多下游同集合时严格 FIFO；分流仓（如 Storage_AllParts）按产品拣选
    for b in buffers:
        if b.is_fifo_strict and len(b.downstream_proc_indices) >= 2:
            sets = [processes[pi].accepted_products for pi in b.downstream_proc_indices]
            first_set = sets[0]
            b.is_fifo_strict = all(s == first_set for s in sets)

    # 装配合流：解析每个工序各输入支路的 BOM 数量，并判定是否需集齐全部输入才能开工
    for p in processes:
        for ib in p.in_buf_indices:
            src = buffers[ib].src_node_id
            bom = edge_bom.get((src, p.node_id)) if src else None
            if bom is None:
                bom = p.input_bom_default
            p.bom_requirements[ib] = bom
        p.requires_all_inputs = p.is_assembly_type or any(
            abs(q - 1.0) > 1e-9 for q in p.bom_requirements.values()
        )

    # 品种可达性：某品种的工件能否出现在某缓冲 / 工序（沿物料流正向传播到不动点）。
    # 缓冲自身声明的承接集合只说明「允许」，实际还要看上游是否可能送来该品种（专用支路只会送出它承接的品种）。
    n_prod = max(1, len(p_keys))
    all_prods = set(range(n_prod))
    buf_can = [set(all_prods) if b.accepted_products is None else set(b.accepted_products) for b in buffers]
    proc_can = [set(all_prods) if p.accepted_products is None else set(p.accepted_products) for p in processes]
    for _ in range(len(buffers) + len(processes) + 2):
        changed = False
        for bi, b in enumerate(buffers):
            if not b.upstream_proc_indices and not b.upstream_buf_indices:
                continue
            reach: set[int] = set()
            for u in b.upstream_proc_indices:
                reach |= proc_can[u]
            for ub in b.upstream_buf_indices:
                reach |= buf_can[ub]
            new = buf_can[bi] & reach
            if new != buf_can[bi]:
                buf_can[bi] = new
                changed = True
        for pi, p in enumerate(processes):
            if not p.in_buf_indices:
                continue
            reach = set()
            for ib in p.in_buf_indices:
                reach |= buf_can[ib]
            new = proc_can[pi] & reach
            if new != proc_can[pi]:
                proc_can[pi] = new
                changed = True
        if not changed:
            break

    # 装配合流按品种确定齐料范围：每件产出只从「该品种可能出现的输入支路」按 BOM 取料，
    # 与静态可交付量口径（各品种只能在承接它的支路上流转，合流按 BOM 配比取料）一致。
    p_demands = product_demands or []
    for p in processes:
        if not p.requires_all_inputs:
            continue
        for q in sorted(proc_can[p.idx]):
            p.assembly_inputs[q] = [ib for ib in p.in_buf_indices if q in buf_can[ib]]
            w = p_demands[q] if 0 <= q < len(p_demands) and p_demands[q] > 0 else 1.0
            p.assembly_weights[q] = w

    return (
        processes,
        buffers,
        supplier_schedules,
        entry_buf_indices,
        fg_buf_indices,
        has_measure_range,
        pool_capacity,
        supplier_reach,
    )


def _pick_product(rng: random.Random, cum_weights: list[float]) -> int:
    if len(cum_weights) <= 1:
        return 0
    r = rng.random() * cum_weights[-1]
    for idx, cw in enumerate(cum_weights):
        if r <= cw:
            return idx
    return len(cum_weights) - 1


def _sample_ct(rng: random.Random, mean_ct: float, cv: float) -> float:
    if cv <= 0.0:
        return mean_ct
    val = rng.gauss(mean_ct, mean_ct * cv)
    return max(mean_ct * 0.25, val)


def _lookup_changeover_sec(
    p: _ProcessSim,
    from_idx: int | None,
    to_idx: int,
    product_keys: list[list[str]],
) -> float:
    if p.setup_mode == "matrix" and p.setup_matrix and from_idx is not None and from_idx != to_idx:
        if 0 <= from_idx < len(product_keys) and 0 <= to_idx < len(product_keys):
            for sk in product_keys[from_idx]:
                row = p.setup_matrix.get(sk)
                if not row:
                    continue
                for dk in product_keys[to_idx]:
                    if dk in row:
                        return max(0.0, float(row[dk]))
    return p.co_sec


@dataclass
class _FlowBoundaryRepStats:
    """单次复制在某个测量边界内的同口径统计（V1.1.1 工厂物理学）。"""

    boundary: str
    wip_buffer_avg: float
    wip_in_process_avg: float
    wip_window_start: float
    wip_window_end: float
    entries_count: float
    exits_count: float
    # 全部离界件（合格 + 报废）的流动时间样本（天）
    ct_samples_days: list[float] = field(default_factory=list)
    # 合格离界件的流动时间样本（天）
    ct_samples_good_days: list[float] = field(default_factory=list)
    # 报废离界件的流动时间样本（天）
    ct_samples_scrap_days: list[float] = field(default_factory=list)
    # 统计期内报废流出件数（物理件）
    scrap_out_count: float = 0.0
    # 边界身份：度量起点 / 终点节点 ID 与边界内包含的节点 ID（制造 / 交付边界起止为空）
    start_node_id: str | None = None
    end_node_id: str | None = None
    included_node_ids: list[str] = field(default_factory=list)


@dataclass
class _FlowRepStats:
    """单次复制的新增流动统计（V1.1）：全图在机件平均、各工序在机件平均、各边界统计。"""

    in_process_avg_units: float
    proc_in_process_avg: list[float]
    boundaries: dict[str, _FlowBoundaryRepStats]
    # 整改 A4（P0-02）：统计窗口期初 / 期末成品缓冲总件数（物理件），用于识别靠吃掉期初成品库存达标
    fg_wip_window_start: float = 0.0
    fg_wip_window_end: float = 0.0


@dataclass
class _ConwipRepStats:
    """单次复制的 CONWIP 通行卡统计（V1.3 T3.1）。"""

    # 制造边界内在制品（通行卡占用）历史峰值
    active_max: float = 0.0
    # 入口放行被通行卡拦截的次数
    blocked_starts: int = 0
    # t=0 初始边界在制品超限被裁剪的件数
    trimmed_units: int = 0


def _compute_bom_unit_factors(
    processes: list[_ProcessSim], buffers: list[_BufferSim]
) -> tuple[list[float], list[float]]:
    """返回 (各缓冲单件折合成品数, 各工序在机单件折合成品数)。

    沿物料流自末端向上游传播：末端工序产出 1 件成品；缓冲单件 = 下游工序折算系数 ×
    该缓冲被下游消耗的 BOM 配比；工序在机件 = 其产出缓冲的折算系数。
    存在多条下游支路时取第一条（顺序由拓扑编译决定）；未被覆盖的节点按 1.0 处理。
    """
    buf_factor: list[float | None] = [None] * len(buffers)
    proc_factor: list[float | None] = [None] * len(processes)
    for p in processes:
        if p.is_terminal or not p.out_buf_indices:
            proc_factor[p.idx] = 1.0
    for _ in range(len(processes) + len(buffers) + 2):
        changed = False
        for p in processes:
            if proc_factor[p.idx] is None:
                for ob in p.out_buf_indices:
                    if buf_factor[ob] is not None:
                        proc_factor[p.idx] = buf_factor[ob]
                        changed = True
                        break
            pf = proc_factor[p.idx]
            if pf is None:
                continue
            for ib in p.in_buf_indices:
                if buf_factor[ib] is None:
                    qty = max(1e-6, float(p.bom_requirements.get(ib, 1.0)))
                    buf_factor[ib] = pf * qty
                    changed = True
        for bi, b in enumerate(buffers):
            if buf_factor[bi] is None and not b.downstream_proc_indices:
                buf_factor[bi] = 1.0
                changed = True
        if not changed:
            break
    return (
        [f if f is not None else 1.0 for f in buf_factor],
        [f if f is not None else 1.0 for f in proc_factor],
    )


def _run_single_replication(
    graph: VsmGraph,
    demand: float,
    avail_sec: float,
    config: SimulationConfigIn,
    cum_weights: list[float],
    seed: int,
    disruption: DisruptionSpec | None = None,
    shift_calendars: dict[str, float] | None = None,
    product_keys: list[list[str]] | None = None,
    product_demands: list[float] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    backorder_grace_days: float = 0.0,
) -> tuple[
    ReplicationSummaryOut,
    list[ProcessSimMetricOut],
    list[BufferSimMetricOut],
    list[WipTimePointOut],
    float,
    float,
    list[float],
    list[DailySimPointOut],
    dict[int, list[float]],
    dict[int, int],
    dict[int, int],
    dict[int, int],
    float,
    int,
    int,
    dict[int, int],
    _BackorderRepStats,
    _FlowRepStats,
    _ConwipRepStats,
]:
    rng = random.Random(seed)
    p_keys = product_keys or []
    n_products = max(1, len(cum_weights))
    (
        processes,
        buffers,
        supplier_schedules,
        entry_buf_indices,
        fg_buf_indices,
        has_measure_range,
        pool_capacity,
        supplier_reach,
    ) = _compile_topology(
        graph,
        demand,
        avail_sec,
        config,
        rng,
        shift_calendars=shift_calendars,
        product_keys=p_keys,
        cum_weights=cum_weights,
        product_demands=product_demands,
    )
    pool_available: dict[str, int] = dict(pool_capacity)
    pool_members: dict[str, list[int]] = {}
    for p in processes:
        if p.worker_pool_id:
            pool_members.setdefault(p.worker_pool_id, []).append(p.idx)

    has_infinite_entry = len(supplier_schedules) == 0
    infinite_entry_set = set(entry_buf_indices) if has_infinite_entry else set()

    total_sec = config.sim_days * avail_sec
    # 整改 A3（P1-03）：预热期不再静默截断到 80%；统计窗口严格等于 sim_days − warmup_days。
    # 绕过 Pydantic 校验（model_copy / model_construct）直接传入时在此显式拒绝。
    if config.warmup_days >= config.sim_days:
        raise ValueError("预热天数必须小于总仿真天数")
    warmup_sec = config.warmup_days * avail_sec
    measure_sec = total_sec - warmup_sec
    takt_sec = avail_sec / max(demand, 1e-6)

    disrupt_start_sec = disruption.start_day * avail_sec if disruption else float("inf")
    disrupt_end_sec = (
        (disruption.start_day + disruption.duration_days) * avail_sec
        if disruption
        else float("-inf")
    )

    # 扰动目标绑定：supplier_outage / transport_delay 只作用于目标节点相关的供应商补货路径
    # （target 为空时保持兼容：作用于全部供应商）
    affected_supplier_idx: set[int] | None = None
    if disruption and disruption.disruption_type in {"supplier_outage", "transport_delay"}:
        target_id = (disruption.target_node_id or "").strip()
        if target_id:
            affected_supplier_idx = {
                s_idx
                for s_idx, sched in enumerate(supplier_schedules)
                if sched[3] == target_id or target_id in supplier_reach.get(sched[3], set())
            }
            if not affected_supplier_idx:
                raise ValueError(f"扰动目标节点「{target_id}」未匹配到任何供应商补货路径")
    elif disruption and disruption.disruption_type == "demand_surge":
        target_id = (disruption.target_node_id or "").strip()
        if target_id:
            node = next((n for n in graph.nodes if n.id == target_id), None)
            if node is None or node.type != "customer":
                raise ValueError("需求突增扰动的目标节点必须是客户节点")

    n_days = max(1, math.ceil(config.sim_days))
    daily_output = [0.0] * n_days
    daily_stockouts = [0.0] * n_days
    daily_wip_sum = [0.0] * n_days
    daily_wip_cnt = [0] * n_days
    daily_backlog_end = [0.0] * n_days
    fg_buf_set = set(fg_buf_indices)

    # ---------- V1.1 工厂物理学：统一计量边界 ----------
    def _has_upstream_proc(b_idx: int, _seen: set[int] | None = None) -> bool:
        seen = _seen if _seen is not None else set()
        if b_idx in seen:
            return False
        seen.add(b_idx)
        b = buffers[b_idx]
        if b.upstream_proc_indices:
            return True
        return any(_has_upstream_proc(ub, seen) for ub in b.upstream_buf_indices)

    # 制造边界：首个加工节点入口 → 末端加工节点出口；不含原料入口缓冲与成品缓冲
    raw_entry_buf_set = {bi for bi in range(len(buffers)) if not _has_upstream_proc(bi)}
    mfg_buf_indices = [
        bi for bi in range(len(buffers)) if bi not in raw_entry_buf_set and bi not in fg_buf_set
    ]
    mfg_proc_indices = [p.idx for p in processes]
    mfg_entry_procs = {
        p.idx
        for p in processes
        if not p.in_buf_indices or all(ib in raw_entry_buf_set for ib in p.in_buf_indices)
    }
    # 交付边界：供应商入库/首工序生成 → 客户发货；含原料仓与成品仓
    delivery_buf_indices = list(range(len(buffers)))
    delivery_proc_indices = [p.idx for p in processes]
    buf_unit_factor, proc_unit_factor = _compute_bom_unit_factors(processes, buffers)

    # 自定义子区间：度量起点到度量终点之间的诱导子图（复用 measurementPoint 标记）
    custom_buf_indices: list[int] = []
    custom_proc_indices: list[int] = []
    measure_start_id: str | None = None
    measure_end_id: str | None = None
    if has_measure_range:
        start_buf = next((bi for bi, b in enumerate(buffers) if b.is_measure_start), None)
        start_proc = next((p.idx for p in processes if p.is_measure_start), None)
        end_buf = next((bi for bi, b in enumerate(buffers) if b.is_measure_end), None)
        end_proc = next((p.idx for p in processes if p.is_measure_end), None)
        # 边界身份（V1.1.1）：度量起点 / 终点节点 ID，随统计一起输出，供下游按身份复用
        if start_buf is not None:
            measure_start_id = buffers[start_buf].node_id
        elif start_proc is not None:
            measure_start_id = processes[start_proc].node_id
        if end_buf is not None:
            measure_end_id = buffers[end_buf].node_id
        elif end_proc is not None:
            measure_end_id = processes[end_proc].node_id

        def _walk(start_keys: list[tuple[str, int]], nxt) -> set[tuple[str, int]]:
            seen = set(start_keys)
            stack = list(start_keys)
            while stack:
                cur = stack.pop()
                for nk in nxt(cur):
                    if nk not in seen:
                        seen.add(nk)
                        stack.append(nk)
            return seen

        def _succ(key: tuple[str, int]) -> list[tuple[str, int]]:
            kind, i = key
            if kind == "b":
                b = buffers[i]
                return [("p", dp) for dp in b.downstream_proc_indices] + [
                    ("b", db) for db in b.downstream_buf_indices
                ]
            return [("b", ob) for ob in processes[i].out_buf_indices]

        def _pred(key: tuple[str, int]) -> list[tuple[str, int]]:
            kind, i = key
            if kind == "b":
                b = buffers[i]
                return [("p", up) for up in b.upstream_proc_indices] + [
                    ("b", ub) for ub in b.upstream_buf_indices
                ]
            return [("b", ib) for ib in processes[i].in_buf_indices]

        start_keys = ([("b", start_buf)] if start_buf is not None else []) + (
            [("p", start_proc)] if start_proc is not None else []
        )
        end_keys = ([("b", end_buf)] if end_buf is not None else []) + (
            [("p", end_proc)] if end_proc is not None else []
        )
        inside = _walk(start_keys, _succ) & _walk(end_keys, _pred)
        # 终点为缓冲时，进入该缓冲即视为已出界，其队列不再计入边界内 WIP
        custom_buf_indices = [bi for bi in range(len(buffers)) if ("b", bi) in inside and bi != end_buf]
        custom_proc_indices = [pi for pi in range(len(processes)) if ("p", pi) in inside]

    # V1.1.1 审核 T1.15：自定义子段内部无装配合流、且内部 BOM 配比均为 1 时，
    # 该子段内部不存在单位转换，统一按「该子段实际零件单位」计量（折算系数取 1.0）。
    custom_local_units = False
    if has_measure_range and custom_proc_indices:
        inside_buf_set = set(custom_buf_indices)
        custom_local_units = True
        for pi in custom_proc_indices:
            p = processes[pi]
            if p.is_assembly_type:
                custom_local_units = False
                break
            for ib, qty in p.bom_requirements.items():
                if ib in inside_buf_set and abs(float(qty) - 1.0) > 1e-9:
                    custom_local_units = False
                    break
            if not custom_local_units:
                break
    if custom_local_units:
        custom_buf_unit_factor = [1.0] * len(buffers)
        custom_proc_unit_factor = [1.0] * len(processes)
    else:
        custom_buf_unit_factor = buf_unit_factor
        custom_proc_unit_factor = proc_unit_factor

    mfg_entries = 0
    mfg_exits = 0
    mfg_scrap = 0
    mfg_ct_samples: list[float] = []
    mfg_ct_all_samples: list[float] = []
    mfg_ct_scrap_samples: list[float] = []
    delivery_entries = 0
    delivery_exits = 0
    delivery_scrap = 0
    delivery_ct_samples: list[float] = []
    delivery_ct_all_samples: list[float] = []
    delivery_ct_scrap_samples: list[float] = []
    custom_entries = 0
    custom_exits = 0
    custom_scrap = 0
    custom_ct_samples: list[float] = []
    custom_ct_all_samples: list[float] = []
    custom_ct_scrap_samples: list[float] = []
    custom_proc_set = set(custom_proc_indices)
    boundary_wip_start: dict[str, float] = {}
    boundary_wip_end: dict[str, float] = {}
    # 整改 A4（P0-02）：成品缓冲窗口期初 / 期末总件数（物理件）
    fg_wip_start = 0.0
    fg_wip_end = 0.0

    def _in_window(now: float) -> bool:
        """统计窗口为半开区间 [预热结束, 仿真结束)：结束时刻的事件不计入统计。"""
        return now >= warmup_sec and now < total_sec - 1e-9

    def _mark_mfg_entry(item: _Item, now: float) -> None:
        nonlocal mfg_entries
        if item.is_foreign or item.mfg_entered_at is not None:
            return
        item.mfg_entered_at = now
        if _in_window(now):
            mfg_entries += 1

    def _mark_custom_entry(item: _Item, now: float) -> None:
        nonlocal custom_entries
        if item.is_foreign or item.custom_entered_at is not None:
            return
        item.custom_entered_at = now
        if _in_window(now):
            custom_entries += 1

    def _record_mfg_exit(item: _Item | None, now: float) -> None:
        nonlocal mfg_exits
        if item is None or item.is_foreign or item.mfg_exit_recorded:
            return
        # V1.3 T3.1：完工出界 → 释放通行卡并安排入口重试（与统计窗口无关）
        if conwip_enabled:
            _conwip_release(now)
        if not _in_window(now):
            return
        item.mfg_exit_recorded = True
        mfg_exits += 1
        if item.mfg_entered_at is not None:
            ct_d = (now - item.mfg_entered_at) / avail_sec
            mfg_ct_samples.append(ct_d)
            mfg_ct_all_samples.append(ct_d)

    def _record_delivery_exit(item: _Item | None, now: float) -> None:
        nonlocal delivery_exits
        if item is None or item.is_foreign or item.delivery_exit_recorded or not _in_window(now):
            return
        item.delivery_exit_recorded = True
        delivery_exits += 1
        if item.delivery_entered_at is not None:
            ct_d = (now - item.delivery_entered_at) / avail_sec
            delivery_ct_samples.append(ct_d)
            delivery_ct_all_samples.append(ct_d)

    def _record_custom_exit(item: _Item | None, now: float) -> None:
        nonlocal custom_exits
        if item is None or item.is_foreign or item.custom_exit_recorded or not _in_window(now):
            return
        item.custom_exit_recorded = True
        custom_exits += 1
        if item.custom_entered_at is not None:
            ct_d = (now - item.custom_entered_at) / avail_sec
            custom_ct_samples.append(ct_d)
            custom_ct_all_samples.append(ct_d)

    def _record_scrap_out(item: _Item | None, p_idx: int, now: float) -> None:
        """工序内报废：登记为各包含该工序的边界流出（不计入合格产出），并保留其流动时间样本。"""
        nonlocal mfg_scrap, delivery_scrap, custom_scrap
        if item is None or item.is_foreign:
            return
        # V1.3 T3.1：报废件离开制造边界 → 释放通行卡并安排入口重试（与统计窗口无关）
        if conwip_enabled:
            _conwip_release(now)
        if not _in_window(now):
            return
        mfg_scrap += 1
        if item.mfg_entered_at is not None:
            ct_d = (now - item.mfg_entered_at) / avail_sec
            mfg_ct_all_samples.append(ct_d)
            mfg_ct_scrap_samples.append(ct_d)
        delivery_scrap += 1
        if item.delivery_entered_at is not None:
            ct_d = (now - item.delivery_entered_at) / avail_sec
            delivery_ct_all_samples.append(ct_d)
            delivery_ct_scrap_samples.append(ct_d)
        if has_measure_range and p_idx in custom_proc_set:
            custom_scrap += 1
            if item.custom_entered_at is not None:
                ct_d = (now - item.custom_entered_at) / avail_sec
                custom_ct_all_samples.append(ct_d)
                custom_ct_scrap_samples.append(ct_d)

    def record_arrival(p: _ProcessSim, now: float) -> None:
        """V1.2 T2.2：记录工件到达本工序的间隔样本（仅 warmup 之后；首个样本只建立基线）。"""
        if now < warmup_sec:
            return
        if p.last_arrival_at is not None:
            p.cv_a_stats.add(now - p.last_arrival_at)
        p.last_arrival_at = now
        # V1.2 复审 P2-3：同一时刻到达的件归为一批；批内件之间不产生零间隔，
        # 批与批之间的间隔另计一份波动，用于按批到货时对照会被零间隔放大的按件 CV_a
        p.arrival_units += 1
        if p.batch_last_at is not None and now - p.batch_last_at <= 1e-9:
            return
        if p.batch_last_at is not None:
            p.cv_a_batch_stats.add(now - p.batch_last_at)
        p.batch_last_at = now
        p.arrival_batches += 1

    def record_departure(p: _ProcessSim, now: float) -> None:
        """V1.2 T2.2：记录工件完工离去的间隔样本（仅 warmup 之后；首个样本只建立基线）。"""
        if now < warmup_sec:
            return
        if p.last_departure_at is not None:
            p.cv_d_stats.add(now - p.last_departure_at)
        p.last_departure_at = now

    def record_item_effective(p: _ProcessSim, m: _MachineSim, now: float) -> None:
        """V1.2 T2.2：记录单件在机有效耗时（上料开工到完工，含换型与故障中断）。"""
        if now < warmup_sec or m.item_loaded_at is None:
            return
        p.cv_e_stats.add(now - m.item_loaded_at)

    def _on_arrive_at_buffer(buf_idx: int, item: _Item | None, now: float) -> None:
        """工件实际到达某个缓冲：登记度量起点进入与度量终点出界。

        V1.1.1 审核 T1.11：终点为缓冲时，「工件进入该缓冲」即为出界；连续缓冲区直接转移
        （B1 → B2）与阻塞解除后的转移同样必须登记。每个工件在每个边界只登记一次
        （见 ``_Item.*_exit_recorded``），因此与工序完工处的登记不会重复计数。

        V1.2 T2.2：同时作为下游工序的到达事件，用于统计到达间隔变异系数 ``sim_cv_a``
        （一个缓冲供给多个工序时，各工序都按该缓冲的到达流计）。
        """
        if item is None or item.is_foreign:
            return
        b = buffers[buf_idx]
        if b.is_measure_start:
            _mark_custom_entry(item, now)
        if has_measure_range and b.is_measure_end:
            _record_custom_exit(item, now)
        for dp_idx in b.downstream_proc_indices:
            record_arrival(processes[dp_idx], now)

    def _make_new_item(prod_idx: int, now: float, is_measure_start: bool) -> _Item:
        """t>=0 新投料 / 供应商到货工件：登记交付边界进入事件。"""
        nonlocal delivery_entries
        if _in_window(now):
            delivery_entries += 1
        item = _Item(
            product_idx=prod_idx,
            entered_at=now,
            measure_started_at=now if is_measure_start else None,
            delivery_entered_at=now,
        )
        if is_measure_start:
            _mark_custom_entry(item, now)
        return item

    def _boundary_wip_now(
        buf_idxs: list[int],
        proc_idxs: list[int],
        buf_factors: list[float] | None = None,
        proc_factors: list[float] | None = None,
    ) -> float:
        """边界内当前 WIP 快照（按该边界计量单位）：缓冲队列 + 在机件，不含外协件。"""
        bf = buf_factors if buf_factors is not None else buf_unit_factor
        pf_list = proc_factors if proc_factors is not None else proc_unit_factor
        total = 0.0
        for bi in buf_idxs:
            total += len(buffers[bi].queue) / bf[bi]
        for pi in proc_idxs:
            f = pf_list[pi]
            for m in processes[pi].machines:
                if m.current_item is not None and not m.current_item.is_foreign:
                    total += 1.0 / f
        return total

    def _fg_wip_now() -> float:
        """成品缓冲当前总件数（物理件）。"""
        return float(sum(len(buffers[bi].queue) for bi in fg_buf_indices))

    def _snapshot_wip_window_start() -> None:
        nonlocal fg_wip_start
        boundary_wip_start["manufacturing"] = _boundary_wip_now(mfg_buf_indices, mfg_proc_indices)
        boundary_wip_start["delivery"] = _boundary_wip_now(delivery_buf_indices, delivery_proc_indices)
        if has_measure_range:
            boundary_wip_start["custom_range"] = _boundary_wip_now(
                custom_buf_indices, custom_proc_indices, custom_buf_unit_factor, custom_proc_unit_factor
            )
        fg_wip_start = _fg_wip_now()

    def _snapshot_wip_window_end() -> None:
        """统计窗口终点快照：半开区间下取「结束时刻事件处理之前」的状态。"""
        nonlocal fg_wip_end
        boundary_wip_end["manufacturing"] = _boundary_wip_now(mfg_buf_indices, mfg_proc_indices)
        boundary_wip_end["delivery"] = _boundary_wip_now(delivery_buf_indices, delivery_proc_indices)
        if has_measure_range:
            boundary_wip_end["custom_range"] = _boundary_wip_now(
                custom_buf_indices, custom_proc_indices, custom_buf_unit_factor, custom_proc_unit_factor
            )
        fg_wip_end = _fg_wip_now()

    def day_index(t_sec: float) -> int:
        return min(n_days - 1, max(0, int(t_sec // avail_sec)))

    ev_seq = 0
    # 事件堆按 (时刻, 优先级, 序号) 排序：优先级 0 为统计窗口快照事件，同一时刻先于普通事件处理
    pq: list[tuple[float, int, int, str, int, int]] = []

    def push_ev(at: float, kind: str, a1: int = 0, a2: int = 0, prio: int = 1) -> None:
        nonlocal ev_seq
        if at <= total_sec + 1e-9:
            ev_seq += 1
            heapq.heappush(pq, (at, prio, ev_seq, kind, a1, a2))

    def pack_pm(p_idx: int, m_idx: int) -> int:
        return (p_idx << 12) | m_idx

    # ---------- V1.3 T3.1：CONWIP 受控投料（通行卡门控） ----------
    # 口径：通行卡覆盖「制造边界」内的在制品（边界内缓冲队列 + 在机件，按该边界计量单位折算）；
    # 工件只有在持有通行卡时才能从边界外（原料入口缓冲 / 无限入口）进入边界；
    # 完工出界或报废释放通行卡，并安排一次入口重试。默认 wip_cap_mode == "none" 时完全不介入，
    # 与 V1.2 逐位一致。
    mfg_buf_set = set(mfg_buf_indices)
    if config.wip_cap_mode == "conwip" and not config.wip_cap_units:
        # V1.3 T3.1 复审整改：模型层已强制校验；此处兜底，任何绕过校验的构造路径都不得静默关闭门控
        raise ValueError(
            "启用 CONWIP 受控投料（wip_cap_mode='conwip'）时必须提供 wip_cap_units"
            "（制造边界内在制品上限，正数）"
        )
    conwip_cap = (
        float(config.wip_cap_units)
        if config.wip_cap_mode == "conwip" and config.wip_cap_units
        else 0.0
    )
    conwip_enabled = conwip_cap > 0.0
    conwip_active_max = 0.0
    conwip_blocked_starts = 0
    conwip_trimmed_units = 0
    conwip_wake_pending = False
    # 当前被通行卡拦下的入口工序 / 边界内目标缓冲（只有这些才需要在通行卡释放后重试）
    conwip_blocked_procs: set[int] = set()
    conwip_blocked_bufs: set[int] = set()

    def _conwip_active(record: bool = True) -> float:
        """当前制造边界内在制品（通行卡占用）；record=True 时同时刷新历史峰值。"""
        nonlocal conwip_active_max
        active = _boundary_wip_now(mfg_buf_indices, mfg_proc_indices)
        if conwip_enabled and record and active > conwip_active_max:
            conwip_active_max = active
        return active

    def _conwip_can_admit(units: float) -> bool:
        """再放入 units（边界计量单位）是否仍有可用通行卡。"""
        if not conwip_enabled:
            return True
        return _conwip_active() + units <= conwip_cap + 1e-6

    def _conwip_needs_card(p: _ProcessSim, preferred_buf_idx: int | None, asm_prod: int | None) -> bool:
        """本次开工是否会从制造边界之外取料（需要占用一张新通行卡）。

        取料来源必须与 try_start_machine 的实际取料顺序保持一致：
        - 装配合流：同时消耗该品种的每条输入支路，任一支路位于边界外即需要通行卡（口径偏保守）；
        - 普通工序：按实际搜索顺序取第一个可开工的入缓冲，只有它位于边界外（原料入口 / 无限入口）
          才需要通行卡；因此同时连接入口缓冲与边界内缓冲的多输入工序不会因为「存在入口缓冲」被误拦。
        """
        if p.requires_all_inputs:
            inputs = (
                p.assembly_inputs.get(asm_prod, p.in_buf_indices) if asm_prod is not None else p.in_buf_indices
            )
            return any(ib in raw_entry_buf_set for ib in inputs)
        search_order = (
            [preferred_buf_idx] + [ib for ib in p.in_buf_indices if ib != preferred_buf_idx]
            if preferred_buf_idx is not None and preferred_buf_idx in p.in_buf_indices
            else list(p.in_buf_indices)
        )
        for ib in search_order:
            if _can_start_normal_from(p, ib):
                return ib in raw_entry_buf_set
        return False

    def _conwip_can_enter_buf(target_buf_idx: int, source_buf_idx: int | None) -> bool:
        """缓冲 → 缓冲转移的通行卡判定：只有「边界外 → 边界内缓冲」才占用新卡。"""
        if not conwip_enabled or target_buf_idx not in mfg_buf_set:
            return True
        if source_buf_idx is not None and source_buf_idx in mfg_buf_set:
            return True
        return _conwip_can_admit(1.0 / buf_unit_factor[target_buf_idx])

    def _conwip_release(now: float) -> None:
        """通行卡释放：安排一次入口重试（同一时刻，排在已排队事件之后）。

        只有当前确实存在被拦下的入口时才安排重试，因此上限足够大（等同无上限）时
        不会插入任何额外事件，调度与 V1.2 逐位一致。
        """
        nonlocal conwip_wake_pending
        if not conwip_enabled or conwip_wake_pending:
            return
        if not conwip_blocked_procs and not conwip_blocked_bufs:
            return
        conwip_wake_pending = True
        push_ev(now, "CONWIP_WAKE")

    def _conwip_trim_initial() -> None:
        """t=0 初始边界在制品超限裁剪：按缓冲索引逆序（先裁后段缓冲）直接出队，不计入任何统计。

        裁剪过程中的测量不计入历史峰值（峰值只反映裁剪之后的稳态运行）。
        """
        nonlocal conwip_trimmed_units
        if not conwip_enabled:
            return
        for bi in reversed(mfg_buf_indices):
            b = buffers[bi]
            while b.queue and _conwip_active(record=False) > conwip_cap + 1e-6:
                b.queue.popleft()
                b._on_popped(0.0, warmup_sec)
                conwip_trimmed_units += 1

    if conwip_enabled:
        _conwip_trim_initial()

    # 注册供应商补货调度
    for s_idx, (_eb_idx, interval_sec, _qty, _sup_id) in enumerate(supplier_schedules):
        push_ev(min(interval_sec * 0.5, total_sec * 0.25), "SUPPLIER_DELIVERY", s_idx, 0)

    # 注册共享设备外部订单到达
    foreign_specs: list[tuple[int, float, float, float]] = []
    for p in processes:
        for _fname, interarrival, f_ct, f_co in p.foreign_orders:
            f_spec_idx = len(foreign_specs)
            foreign_specs.append((p.idx, interarrival, f_ct, f_co))
            first_at = min(interarrival * 0.5, total_sec * 0.2)
            push_ev(first_at, "FOREIGN_ARRIVAL", f_spec_idx, 0)

    if fg_buf_indices:
        push_ev(takt_sec, "CUSTOMER_DEMAND", 0, 0)

    # 若为工序强制宕机扰动，注入起止事件
    if disruption and disruption.disruption_type == "machine_breakdown" and processes:
        target_id = (disruption.target_node_id or "").strip()
        target_p = next((p for p in processes if p.node_id == target_id), None) if target_id else None
        if target_p is None and target_id:
            raise ValueError(f"设备故障扰动的目标节点「{target_id}」不是工序节点")
        if target_p is None:
            target_p = max(processes, key=lambda pr: pr.ct_sec / max(1, len(pr.machines)))
        push_ev(disrupt_start_sec, "FORCED_BD_START", target_p.idx, 0)
        push_ev(disrupt_end_sec, "FORCED_BD_END", target_p.idx, 0)

    # 节点级班次日历停班/复工窗口
    for p in processes:
        if p.node_avail_sec is not None and 0 < p.node_avail_sec < avail_sec - 1.0:
            for d_i in range(n_days):
                off_at = d_i * avail_sec + p.node_avail_sec
                on_at = (d_i + 1) * avail_sec
                if off_at < total_sec:
                    push_ev(off_at, "SHIFT_OFF", p.idx, 0)
                if on_at < total_sec:
                    push_ev(on_at, "SHIFT_ON", p.idx, 0)

    sample_step = max(avail_sec / 4.0, total_sec / 120.0)
    t_samp = sample_step
    while t_samp <= total_sec + 1e-6:
        push_ev(t_samp, "SAMPLE_WIP", 0, 0)
        t_samp += sample_step

    # 每日末记录欠交件数（用于欠交曲线与韧性清零天数）；仅在开启欠交模型时有意义
    for d_i in range(n_days):
        push_ev((d_i + 1) * avail_sec, "DAY_END", 0, 0)

    lead_times_days: list[float] = []
    prod_lt_samples: dict[int, list[float]] = {i: [] for i in range(n_products)}
    prod_completed: dict[int, int] = {i: 0 for i in range(n_products)}
    prod_demand_events: dict[int, int] = {i: 0 for i in range(n_products)}
    prod_fulfilled: dict[int, int] = {i: 0 for i in range(n_products)}
    prod_on_time: dict[int, int] = {i: 0 for i in range(n_products)}
    fulfilled_demand = 0
    total_demand_events = 0
    on_time_events = 0
    total_completed_fg = 0
    wip_points: list[WipTimePointOut] = []
    # P2 欠交订单簿：关闭开关时不创建，缺货需求按历史行为直接丢弃
    backorder_book: _BackorderBook | None = (
        _BackorderBook(avail_sec=avail_sec, last_t=warmup_sec) if config.enable_backorder else None
    )

    # 补交口径（宽限期队列）：只统计发生时刻 ≤ 统计期末 − 宽限期 的需求事件，队列内到期末仍未清的
    # 欠交计入未达成。宽限期为 0 时不在循环内取快照（队列 = 全部需求事件），与现有最终交付率口径一致。
    cohort_cutoff_sec = total_sec - max(0.0, float(backorder_grace_days)) * avail_sec
    cohort_snapshot: tuple[int, int, dict[int, int], dict[int, int]] | None = None

    def _cohort_state() -> tuple[int, int, dict[int, int], dict[int, int]]:
        """当前时刻的队列口径快照：需求事件数、即时满足数、各品种未清欠交数与已补交数。"""
        if backorder_book is None:
            return total_demand_events, fulfilled_demand, {}, {}
        return (
            total_demand_events,
            fulfilled_demand,
            {pi: len(queue) for pi, queue in backorder_book.queues.items()},
            dict(backorder_book.prod_fulfilled),
        )

    # 交付达成率口径：客户节点配置 leadTimeThresholdHours 时按「满足且前置期达标」判定，
    # 未配置时按「即时满足即视为按期」（即填充率口径）。缺货需求一律计入分母。
    lt_threshold_hours = 0.0
    for n in graph.nodes:
        if n.type == "customer":
            th = _to_float((n.data or {}).get("leadTimeThresholdHours"), 0.0)
            if th > 0:
                lt_threshold_hours = th
                break
    lt_threshold_days = (lt_threshold_hours * 3600.0) / avail_sec if lt_threshold_hours > 0 else 0.0

    def _pick_prod_for_buf(b: _BufferSim) -> int:
        if n_products <= 1:
            return 0
        if b.accepted_products:
            sub_weights = []
            sub_indices = sorted(b.accepted_products)
            prev_cw = 0.0
            acc = 0.0
            for idx in range(n_products):
                w = cum_weights[idx] - prev_cw
                prev_cw = cum_weights[idx]
                if idx in b.accepted_products:
                    acc += max(1e-6, w)
                    sub_weights.append(acc)
            if sub_indices and sub_weights:
                r = rng.random() * sub_weights[-1]
                for idx_pos, cw in enumerate(sub_weights):
                    if r <= cw:
                        return sub_indices[idx_pos]
                return sub_indices[-1]
        return _pick_product(rng, cum_weights)

    def _out_buf_for_item(p: _ProcessSim, item: _Item) -> int | None:
        if not p.out_buf_indices:
            return None
        eligible = [
            ob
            for ob in p.out_buf_indices
            if buffers[ob].accepted_products is None or item.product_idx in buffers[ob].accepted_products
        ]
        if not eligible:
            eligible = list(p.out_buf_indices)
        ready = [ob for ob in eligible if len(buffers[ob].queue) < buffers[ob].max_cap]
        if not ready:
            return None
        if len(ready) == 1 or p.exit_strategy in {"first_free", "start_with_1"}:
            return ready[0]
        if p.exit_strategy == "cyclic":
            n_e = len(eligible)
            for off in range(n_e):
                cand = eligible[(p.rr_cursor + off) % n_e]
                if cand in ready:
                    p.rr_cursor = (p.rr_cursor + off + 1) % n_e
                    return cand
            return ready[0]
        if p.exit_strategy == "lowest_usage":
            return min(
                ready,
                key=lambda ob: (
                    len(buffers[ob].queue) / buffers[ob].max_cap if math.isfinite(buffers[ob].max_cap) else float(len(buffers[ob].queue))
                ),
            )
        return ready[0]

    def _has_open_out_for_process(p: _ProcessSim) -> bool:
        if not p.out_buf_indices:
            return True
        return any(
            (not buffers[ob].is_supermarket) or buffers[ob].kanban_open
            for ob in p.out_buf_indices
        )

    def _try_ship_backorder(buf_idx: int, item: _Item, now: float) -> bool:
        """到货优先补交：末端成品缓冲到货时先冲抵该品种最早的欠交。

        返回 True 表示该工件已直接发运给欠交客户，不再进入缓冲。
        补交一律不计入「按期满足率」；仅当客户节点配置了交期阈值、且客户等待
        （原需求时刻 → 补交时刻）不超过阈值时，才计入交付达成率分子。
        """
        nonlocal on_time_events
        if backorder_book is None or buf_idx not in fg_buf_set or now < warmup_sec:
            return False
        prod_idx = item.product_idx
        if prod_idx < 0 or not backorder_book.has(prod_idx):
            return False
        wait_days = backorder_book.fulfill(prod_idx, now)
        if wait_days is None:
            return False
        if not has_measure_range and item.entered_at is not None and item.entered_at >= 0:
            lt_d = (now - item.entered_at) / avail_sec
            lead_times_days.append(lt_d)
            prod_lt_samples.setdefault(prod_idx, []).append(lt_d)
        if lt_threshold_days > 0.0 and wait_days <= lt_threshold_days:
            on_time_events += 1
            prod_on_time[prod_idx] = prod_on_time.get(prod_idx, 0) + 1
        _record_delivery_exit(item, now)
        return True

    def _push_buf_and_forward(buf_idx: int, item: _Item, now: float, *, from_forward: bool = False) -> None:
        """把工件送入缓冲；缓冲 → 缓冲直接转移落地时补一次下游工序投料（T2.0）。

        ``from_forward=True`` 只用于缓冲 → 缓冲直接转移的递归调用：外部调用方（工序完工、
        供应商/运输到达、阻塞释放）调用后都会自行 ``try_feed_downstream``，此处不重复调用，
        以免改变既有事件顺序（尤其早于 ``release_worker_and_wake`` 派料）。
        """
        _on_arrive_at_buffer(buf_idx, item, now)
        if _try_ship_backorder(buf_idx, item, now):
            return
        b = buffers[buf_idx]
        if b.downstream_buf_indices and not b.downstream_proc_indices:
            elig_b = [
                db
                for db in b.downstream_buf_indices
                if (buffers[db].accepted_products is None or item.product_idx in buffers[db].accepted_products)
                and len(buffers[db].queue) < buffers[db].max_cap
            ]
            if elig_b:
                # V1.3 T3.1：从边界外直接转移进入边界内缓冲需要通行卡；无卡时工件留在当前（边界外）缓冲，
                # 由后续 CONWIP_WAKE 或容量释放触发的 _try_forward_to_buf 继续转发
                if conwip_enabled and not _conwip_can_enter_buf(elig_b[0], buf_idx):
                    conwip_blocked_bufs.add(elig_b[0])
                    b.push(item, now, warmup_sec)
                    return
                _push_buf_and_forward(elig_b[0], item, now, from_forward=True)
                return
        b.push(item, now, warmup_sec)
        if conwip_enabled and buf_idx not in mfg_buf_set:
            # V1.3 T3.1：工件落在制造边界之外 → 可能释放了通行卡，安排一次入口重试
            _conwip_release(now)
        if from_forward:
            # T2.0：缓冲 → 缓冲转移落地后必须触发下游工序投料，否则连续缓冲区下游不会取料
            try_feed_downstream(buf_idx, now)

    def _try_forward_to_buf(target_buf_idx: int, now: float) -> None:
        tb = buffers[target_buf_idx]
        for ub_idx in tb.upstream_buf_indices:
            ub = buffers[ub_idx]
            while ub.queue and len(tb.queue) < tb.max_cap:
                # V1.3 T3.1：边界外 → 边界内缓冲的排队转发同样需要通行卡，无卡时暂停转发
                if conwip_enabled and not _conwip_can_enter_buf(target_buf_idx, ub_idx):
                    conwip_blocked_bufs.add(target_buf_idx)
                    break
                it = ub.pop_for_products(tb.accepted_products, now, warmup_sec, strict_fifo=ub.is_fifo_strict)
                if it is None:
                    break
                _on_arrive_at_buffer(target_buf_idx, it, now)
                if _try_ship_backorder(target_buf_idx, it, now):
                    try_release_blocked(ub_idx, now)
                    continue
                tb.push(it, now, warmup_sec)
                if conwip_enabled and target_buf_idx not in mfg_buf_set:
                    # V1.3 T3.1：工件落在制造边界之外 → 可能释放了通行卡，安排一次入口重试
                    _conwip_release(now)
                # T2.0：排队转发落地后同样唤醒下游工序（此前该路径无人投料）
                try_feed_downstream(target_buf_idx, now)
                try_release_blocked(ub_idx, now)

    def try_acquire_worker(p: _ProcessSim, m: _MachineSim) -> bool:
        if not p.worker_pool_id or m.holding_worker_pool == p.worker_pool_id:
            return True
        if pool_available.get(p.worker_pool_id, 0) <= 0:
            return False
        pool_available[p.worker_pool_id] -= 1
        m.holding_worker_pool = p.worker_pool_id
        return True

    def try_resume_or_start(p_idx: int, m_idx: int, now: float) -> None:
        p = processes[p_idx]
        m = p.machines[m_idx]
        if p.forced_down or p.shift_off or m.state != "starved":
            return
        if m.current_item is not None and m.remaining_proc_sec > 0:
            if not try_acquire_worker(p, m):
                return
            dur = max(1.0, m.remaining_proc_sec)
            m.proc_started_at = now
            m.is_foreign_work = m.current_item.is_foreign
            m.transition("working", now, warmup_sec)
            time_to_bd = m.next_breakdown_at - m.working_accum_since_bd
            if math.isfinite(p.mtbf_sec) and time_to_bd <= dur:
                bd_at = now + max(0.01, time_to_bd)
                m.remaining_proc_sec = max(0.01, dur - max(0.01, time_to_bd))
                m.working_accum_since_bd = 0.0
                m.next_breakdown_at = rng.expovariate(1.0 / p.mtbf_sec)
                push_ev(bd_at, "BREAKDOWN_HIT", pack_pm(p_idx, m_idx), m.epoch)
            else:
                m.working_accum_since_bd += dur
                push_ev(now + dur, "PROC_DONE", pack_pm(p_idx, m_idx), m.epoch)
            return
        try_start_machine(p_idx, m_idx, now)

    def release_worker_and_wake(m: _MachineSim, now: float) -> None:
        pid = m.holding_worker_pool
        if not pid:
            return
        m.holding_worker_pool = None
        pool_available[pid] = min(pool_capacity[pid], pool_available.get(pid, 0) + 1)
        for peer_p_idx in pool_members.get(pid, []):
            peer_p = processes[peer_p_idx]
            if peer_p.forced_down or peer_p.shift_off:
                continue
            for peer_m_idx in range(len(peer_p.machines)):
                if pool_available.get(pid, 0) <= 0:
                    return
                if peer_p.machines[peer_m_idx].state == "starved":
                    try_resume_or_start(peer_p_idx, peer_m_idx, now)

    def _can_start_normal_from(p: _ProcessSim, b_idx: int) -> bool:
        b = buffers[b_idx]
        if not b.has_item_for(p.accepted_products, strict_fifo=b.is_fifo_strict):
            return b_idx in infinite_entry_set
        if len(b.downstream_proc_indices) >= 2 and b.exit_strategy == "start_with_1":
            # 若上游 FIFO/缓冲设置「优先后继 1」，仅当更靠前的可承接后继无空闲机台时才允许当前后继拉取
            my_pos = b.downstream_proc_indices.index(p.idx)
            for earlier_idx in b.downstream_proc_indices[:my_pos]:
                ep = processes[earlier_idx]
                if ep.forced_down or ep.shift_off or not _has_open_out_for_process(ep):
                    continue
                if not b.has_item_for(ep.accepted_products, strict_fifo=b.is_fifo_strict):
                    continue
                if ep.worker_pool_id and pool_available.get(ep.worker_pool_id, 0) <= 0:
                    continue
                if any(em.state == "starved" and em.current_item is None for em in ep.machines):
                    return False
        return True

    def _assembly_pick_product(p: _ProcessSim) -> int | None:
        """当前可开工的品种：齐料范围按品种确定；多品种同时可开工时取「已开工套数 ÷ 需求权重」最低者，不设品种优先级。"""
        cands = p.assembly_inputs
        if not cands:
            return None
        best_q: int | None = None
        best_ratio = 0.0
        for q in sorted(cands):
            ins = cands[q]
            if not ins:
                continue
            ok = True
            for ib in ins:
                if ib in infinite_entry_set:
                    continue
                b = buffers[ib]
                qty = max(1, int(round(p.bom_requirements.get(ib, 1.0))))
                if not b.has_enough_for({q}, qty, strict_fifo=b.is_fifo_strict):
                    ok = False
                    break
            if not ok:
                continue
            ratio = p.assembly_started.get(q, 0.0) / max(p.assembly_weights.get(q, 1.0), 1e-9)
            if best_q is None or ratio < best_ratio - 1e-9:
                best_q, best_ratio = q, ratio
        return best_q

    def _can_start_assembly(p: _ProcessSim) -> int | None:
        """装配合流：该品种需齐料的每条输入支路均按 BOM 数量齐料时才可开工；返回可开工的品种，否则 None。"""
        if not p.in_buf_indices:
            return None
        q = _assembly_pick_product(p)
        if q is None:
            return None
        for ib in p.assembly_inputs.get(q, []):
            b = buffers[ib]
            if ib in infinite_entry_set:
                continue
            if len(b.downstream_proc_indices) >= 2 and b.exit_strategy == "start_with_1":
                my_pos = b.downstream_proc_indices.index(p.idx)
                for earlier_idx in b.downstream_proc_indices[:my_pos]:
                    ep = processes[earlier_idx]
                    if ep.forced_down or ep.shift_off or not _has_open_out_for_process(ep):
                        continue
                    if not b.has_enough_for(ep.accepted_products, max(1, int(round(ep.bom_requirements.get(ib, 1.0)))), strict_fifo=b.is_fifo_strict):
                        continue
                    if ep.worker_pool_id and pool_available.get(ep.worker_pool_id, 0) <= 0:
                        continue
                    if any(em.state == "starved" and em.current_item is None for em in ep.machines):
                        return None
        return q

    def _pull_assembly(p: _ProcessSim, now: float, prod_idx: int) -> tuple[_Item | None, int | None]:
        """按 BOM 从该品种需齐料的每条输入支路取料，返回代表装配产出的首件工件与首个来源缓冲。"""
        first_item: _Item | None = None
        first_buf: int | None = None
        for ib in p.assembly_inputs.get(prod_idx, []):
            qty = max(1, int(round(p.bom_requirements.get(ib, 1.0))))
            b = buffers[ib]
            for _ in range(qty):
                if not b.queue and ib in infinite_entry_set:
                    b.push(_make_new_item(prod_idx, now, b.is_measure_start), now, warmup_sec)
                it = b.pop_for_products({prod_idx}, now, warmup_sec, strict_fifo=b.is_fifo_strict)
                if it is None:
                    break
                if first_item is None:
                    first_item = it
                    first_buf = ib
        if first_item is not None:
            # V1.3 T3.1：装配合流会消耗多件在制品（被消耗件离开边界）→ 安排一次入口重试
            if conwip_enabled:
                _conwip_release(now)
            p.assembly_started[prod_idx] = p.assembly_started.get(prod_idx, 0.0) + 1.0
        if first_item is not None and first_buf is not None:
            fb = buffers[first_buf]
            if first_item.entered_at is None and not fb.upstream_proc_indices:
                first_item = _Item(
                    product_idx=first_item.product_idx,
                    entered_at=now,
                    measure_started_at=first_item.measure_started_at,
                )
        return first_item, first_buf

    def try_start_machine(p_idx: int, m_idx: int, now: float, preferred_buf_idx: int | None = None) -> None:
        nonlocal conwip_blocked_starts
        p = processes[p_idx]
        m = p.machines[m_idx]
        if p.forced_down or p.shift_off or m.state != "starved":
            return
        if m.current_item is not None and m.remaining_proc_sec > 0:
            try_resume_or_start(p_idx, m_idx, now)
            return

        if p.worker_pool_id and m.holding_worker_pool is None and pool_available.get(p.worker_pool_id, 0) <= 0:
            return

        asm_prod: int | None = None
        if p.requires_all_inputs:
            if _has_open_out_for_process(p):
                asm_prod = _can_start_assembly(p)
            can_normal = asm_prod is not None
        else:
            can_normal = _has_open_out_for_process(p) and any(
                _can_start_normal_from(p, ib) for ib in p.in_buf_indices
            )
        can_foreign = bool(p.foreign_queue)

        # 当外部工单与本线在制品同时存在时交替服务，防止任何一方长期饿死
        take_foreign = False
        if can_foreign and not can_normal:
            take_foreign = True
        elif can_foreign and can_normal and not m.last_was_foreign:
            take_foreign = True

        if not take_foreign and not can_normal:
            return

        # V1.3 T3.1：入口放行拦截 —— 本次实际取料来源位于制造边界之外（原料入口缓冲 / 无限入口）时必须持有通行卡。
        # 外协件（is_foreign）不占本线通行卡；本次只从边界内缓冲取料的工序不新增占用，无需拦截。
        if (
            conwip_enabled
            and not take_foreign
            and _conwip_needs_card(p, preferred_buf_idx, asm_prod)
            and not _conwip_can_admit(1.0 / proc_unit_factor[p.idx])
        ):
            conwip_blocked_starts += 1
            conwip_blocked_procs.add(p.idx)
            return

        if not try_acquire_worker(p, m):
            return

        item: _Item | None = None
        pulled_buf_idx: int | None = None
        if take_foreign:
            item = p.foreign_queue.popleft()
        elif p.requires_all_inputs and asm_prod is not None:
            item, pulled_buf_idx = _pull_assembly(p, now, asm_prod)
        else:
            search_order = (
                [preferred_buf_idx] + [ib for ib in p.in_buf_indices if ib != preferred_buf_idx]
                if preferred_buf_idx is not None and preferred_buf_idx in p.in_buf_indices
                else list(p.in_buf_indices)
            )
            for ib in search_order:
                if not _can_start_normal_from(p, ib):
                    continue
                b = buffers[ib]
                if not b.queue and ib in infinite_entry_set:
                    b.push(_make_new_item(_pick_prod_for_buf(b), now, b.is_measure_start), now, warmup_sec)
                popped = b.pop_for_products(p.accepted_products, now, warmup_sec, strict_fifo=b.is_fifo_strict)
                if popped is not None:
                    item = popped
                    pulled_buf_idx = ib
                    if item.entered_at is None and not b.upstream_proc_indices:
                        item = _Item(
                            product_idx=item.product_idx,
                            entered_at=now,
                            measure_started_at=item.measure_started_at,
                        )
                    if ib in infinite_entry_set:
                        b.push(
                            _make_new_item(_pick_prod_for_buf(b), now, b.is_measure_start),
                            now,
                            warmup_sec,
                        )
                    break

        if item is None:
            release_worker_and_wake(m, now)
            return

        if not item.is_foreign and p.is_measure_start and item.measure_started_at is None:
            item.measure_started_at = now
        if not item.is_foreign:
            if p.idx in mfg_entry_procs:
                _mark_mfg_entry(item, now)
            if p.is_measure_start:
                _mark_custom_entry(item, now)

        m.current_item = item
        m.item_loaded_at = now
        # V1.2 T2.2：按需直接开工（无限入口缓冲取料或无入缓冲）时，到达事件就是开工时刻
        if not item.is_foreign and (
            pulled_buf_idx is None or pulled_buf_idx in infinite_entry_set or not p.in_buf_indices
        ):
            record_arrival(p, now)
        m.is_foreign_work = item.is_foreign
        if item.is_foreign:
            co_dur = item.foreign_co_sec if (not m.last_was_foreign) else 0.0
            need_co = co_dur > 0
        else:
            co_dur = _lookup_changeover_sec(p, m.last_product_idx, item.product_idx, p_keys)
            switched_sku = m.last_product_idx is not None and item.product_idx != m.last_product_idx
            need_co = (co_dur > 0 and switched_sku) or (p.co_sec > 0 and m.units_since_co >= p.batch_size)

        if need_co:
            m.epoch += 1
            m.units_since_co = 0
            m.transition("changeover", now, warmup_sec)
            push_ev(now + max(co_dur, 0.1), "CO_DONE", pack_pm(p_idx, m_idx), m.epoch)
        else:
            start_processing(p_idx, m_idx, now)

        if p.requires_all_inputs:
            for ib in p.in_buf_indices:
                try_release_blocked(ib, now)
        elif pulled_buf_idx is not None:
            try_release_blocked(pulled_buf_idx, now)

    def start_processing(p_idx: int, m_idx: int, now: float) -> None:
        p = processes[p_idx]
        m = p.machines[m_idx]
        m.epoch += 1
        if m.current_item is not None:
            m.is_foreign_work = m.current_item.is_foreign
            if not m.current_item.is_foreign:
                m.last_product_idx = m.current_item.product_idx
                m.units_since_co += 1
        if m.current_item is not None and m.current_item.is_foreign:
            base_ct = max(0.5, m.current_item.foreign_ct_sec)
        else:
            base_ct = p.ct_sec
            if m.current_item is not None and p.product_ct_map and 0 <= m.current_item.product_idx < len(p_keys):
                for k in p_keys[m.current_item.product_idx]:
                    if k in p.product_ct_map:
                        base_ct = p.product_ct_map[k]
                        break
        dur = _sample_ct(rng, base_ct, config.ct_cv)
        m.remaining_proc_sec = dur
        m.proc_started_at = now
        m.transition("working", now, warmup_sec)

        time_to_bd = m.next_breakdown_at - m.working_accum_since_bd
        if math.isfinite(p.mtbf_sec) and time_to_bd <= dur:
            bd_at = now + max(0.01, time_to_bd)
            m.remaining_proc_sec = max(0.01, dur - max(0.01, time_to_bd))
            m.working_accum_since_bd = 0.0
            m.next_breakdown_at = rng.expovariate(1.0 / p.mtbf_sec)
            push_ev(bd_at, "BREAKDOWN_HIT", pack_pm(p_idx, m_idx), m.epoch)
        else:
            m.working_accum_since_bd += dur
            push_ev(now + dur, "PROC_DONE", pack_pm(p_idx, m_idx), m.epoch)

    def try_release_blocked(buf_idx: int, now: float) -> None:
        """下游缓冲腾出空间后，唤醒上游缓冲转发或可能处于 blocked 的上游工序机台。"""
        _try_forward_to_buf(buf_idx, now)
        b = buffers[buf_idx]
        for up_idx in b.upstream_proc_indices:
            up_p = processes[up_idx]
            if up_p.forced_down or up_p.shift_off:
                continue
            for m_idx, m in enumerate(up_p.machines):
                if m.state == "blocked" and len(b.queue) < b.max_cap and m.current_item is not None:
                    item_prod = m.current_item.product_idx
                    if b.accepted_products is not None and item_prod not in b.accepted_products:
                        continue
                    if has_measure_range and (up_p.is_measure_end or b.is_measure_end) and now >= warmup_sec:
                        if m.current_item.measure_started_at is not None:
                            lt_d = (now - m.current_item.measure_started_at) / avail_sec
                            lead_times_days.append(lt_d)
                            prod_lt_samples.setdefault(item_prod, []).append(lt_d)
                    if up_p.is_terminal:
                        _record_mfg_exit(m.current_item, now)
                    if up_p.is_measure_end or b.is_measure_end:
                        _record_custom_exit(m.current_item, now)
                    _push_buf_and_forward(buf_idx, m.current_item, now)
                    m.current_item = None
                    if up_p.is_terminal:
                        daily_output[day_index(now)] += 1.0
                    if now >= warmup_sec:
                        up_p.completed_units += 1
                        record_departure(up_p, now)
                        if up_p.is_terminal:
                            nonlocal total_completed_fg
                            total_completed_fg += 1
                            prod_completed[item_prod] = prod_completed.get(item_prod, 0) + 1
                    m.transition("starved", now, warmup_sec)
                    m.is_foreign_work = False
                    try_feed_downstream(buf_idx, now)
                    try_start_machine(up_p.idx, m_idx, now)
                elif m.state == "starved" and (not b.is_supermarket or b.kanban_open):
                    try_start_machine(up_p.idx, m_idx, now)

    def try_feed_downstream(buf_idx: int, now: float) -> None:
        """按缓冲退出策略（start_with_1/first_free/cyclic/lowest_usage）将待加工工件分派给空闲且承接该产品的下游工序。"""
        b = buffers[buf_idx]
        if not b.downstream_proc_indices or not b.queue:
            return
        if len(b.downstream_proc_indices) == 1:
            dp = processes[b.downstream_proc_indices[0]]
            if dp.forced_down or dp.shift_off:
                return
            for m_idx, m in enumerate(dp.machines):
                if not b.queue:
                    break
                if m.state == "starved" and m.current_item is None:
                    try_start_machine(dp.idx, m_idx, now, preferred_buf_idx=buf_idx)
            return

        max_dispatch = len(b.queue)
        dispatched = 0
        while b.queue and dispatched < max_dispatch:
            # 找出当前可被某个就绪下游承接的品种与可选目标工序（每个品种只评估一次，按最早入队顺序）
            iter_prods = (
                (b.queue.head().product_idx,)
                if b.is_fifo_strict
                else b.queue.distinct_products_in_order()
            )
            chosen_target: tuple[int, int] | None = None
            checked_prods: set[int] = set()
            for pi in iter_prods:
                if pi in checked_prods:
                    continue
                checked_prods.add(pi)
                eligible = [
                    dp_idx
                    for dp_idx in b.downstream_proc_indices
                    if (processes[dp_idx].accepted_products is None or pi in processes[dp_idx].accepted_products)
                    and not processes[dp_idx].forced_down
                    and not processes[dp_idx].shift_off
                    and _has_open_out_for_process(processes[dp_idx])
                ]
                ready_candidates: list[tuple[int, int]] = []
                for dp_idx in eligible:
                    dp = processes[dp_idx]
                    if dp.worker_pool_id and pool_available.get(dp.worker_pool_id, 0) <= 0:
                        continue
                    free_m = next(
                        (mi for mi, m in enumerate(dp.machines) if m.state == "starved" and m.current_item is None),
                        None,
                    )
                    if free_m is not None:
                        ready_candidates.append((dp_idx, free_m))
                if not ready_candidates:
                    if len(checked_prods) >= n_products:
                        break
                    continue

                if b.exit_strategy == "cyclic" and len(eligible) >= 2:
                    n_e = len(eligible)
                    ready_map = dict(ready_candidates)
                    picked = ready_candidates[0]
                    for off in range(n_e):
                        cand_dp = eligible[(b.rr_cursor + off) % n_e]
                        if cand_dp in ready_map:
                            b.rr_cursor = (b.rr_cursor + off + 1) % n_e
                            picked = (cand_dp, ready_map[cand_dp])
                            break
                    chosen_target = picked
                elif b.exit_strategy == "lowest_usage" and len(ready_candidates) >= 2:
                    chosen_target = min(
                        ready_candidates,
                        key=lambda pair: (
                            sum(1 for m in processes[pair[0]].machines if m.state != "starved")
                            / max(1, len(processes[pair[0]].machines))
                        ),
                    )
                else:
                    # first_free / start_with_1 均按画布从上到下的后继顺序选第一个可用机台
                    chosen_target = ready_candidates[0]
                break

            if chosen_target is None:
                break
            dp_idx, free_m = chosen_target
            prev_len = len(b.queue)
            try_start_machine(dp_idx, free_m, now, preferred_buf_idx=buf_idx)
            if len(b.queue) >= prev_len:
                break
            dispatched += 1

    if warmup_sec <= 0:
        # 窗口起点为 t=0：先取快照，再处理 t=0 的开工事件（它们属于窗口内）
        _snapshot_wip_window_start()
    for p in processes:
        for m_idx in range(len(p.machines)):
            try_start_machine(p.idx, m_idx, 0.0)
    if warmup_sec > 0:
        push_ev(warmup_sec, "WARMUP_END", 0, 0, prio=0)
    push_ev(total_sec, "WINDOW_END", 0, 0, prio=0)

    while pq:
        now, _prio, _seq, kind, a1, a2 = heapq.heappop(pq)
        if conwip_enabled:
            # 整改 A5（P1-05）：在每个事件边界刷新制造边界在制品峰值。此刻上一事件已处理完毕、
            # 状态自洽，覆盖入口取料上机、装配合流逐支路取料、外部缓冲转入边界内缓冲、机台完工
            # 写入边界内输出缓冲等全部增加路径；若在处理中途采样，会把「机台仍持有工件、同时已
            # 写入下游缓冲」的中间态重复计数（实测会把 8.5 件的装配瞬时峰值记成 9.5 件）。
            _conwip_active(record=True)
        if now > total_sec + 1e-9:
            break
        if cohort_snapshot is None and now > cohort_cutoff_sec + 1e-9:
            cohort_snapshot = _cohort_state()

        if kind == "SUPPLIER_DELIVERY":
            s_idx = a1
            buf_idx, interval_sec, qty, _sup_id = supplier_schedules[s_idx]
            in_scope = affected_supplier_idx is None or s_idx in affected_supplier_idx
            if (
                disruption
                and disruption.disruption_type == "transport_delay"
                and in_scope
                and disrupt_start_sec <= now < disrupt_end_sec
            ):
                delay_sec = disruption.duration_days * avail_sec * max(0.2, disruption.severity)
                push_ev(now + delay_sec, "SUPPLIER_DELIVERY_DELAYED", s_idx, 0)
                push_ev(now + interval_sec, "SUPPLIER_DELIVERY", s_idx, 0)
                continue

            delivered_qty = qty
            if (
                disruption
                and disruption.disruption_type == "supplier_outage"
                and in_scope
                and disrupt_start_sec <= now < disrupt_end_sec
            ):
                delivered_qty = int(round(qty * max(0.0, 1.0 - disruption.severity)))

            b = buffers[buf_idx]
            for _ in range(delivered_qty):
                if len(b.queue) >= b.max_cap:
                    break
                _push_buf_and_forward(
                    buf_idx,
                    _make_new_item(_pick_prod_for_buf(b), now, b.is_measure_start),
                    now,
                )
            try_feed_downstream(buf_idx, now)
            push_ev(now + interval_sec, "SUPPLIER_DELIVERY", s_idx, 0)

        elif kind == "SUPPLIER_DELIVERY_DELAYED":
            s_idx = a1
            buf_idx, _interval_sec, qty, _sup_id = supplier_schedules[s_idx]
            b = buffers[buf_idx]
            for _ in range(qty):
                if len(b.queue) >= b.max_cap:
                    break
                _push_buf_and_forward(
                    buf_idx,
                    _make_new_item(_pick_prod_for_buf(b), now, b.is_measure_start),
                    now,
                )
            try_feed_downstream(buf_idx, now)

        elif kind == "FOREIGN_ARRIVAL":
            f_spec_idx = a1
            p_idx, interarrival, f_ct, f_co = foreign_specs[f_spec_idx]
            p = processes[p_idx]
            if len(p.foreign_queue) < 200:
                p.foreign_queue.append(
                    _Item(
                        product_idx=-1,
                        entered_at=None,
                        is_foreign=True,
                        foreign_ct_sec=f_ct,
                        foreign_co_sec=f_co,
                    )
                )
            for m_idx, m in enumerate(p.machines):
                if m.state == "starved" and m.current_item is None:
                    try_start_machine(p_idx, m_idx, now)
                    break
            push_ev(now + interarrival, "FOREIGN_ARRIVAL", f_spec_idx, 0)

        elif kind == "FORCED_BD_START":
            p_idx = a1
            p = processes[p_idx]
            p.forced_down = True
            for m in p.machines:
                m.epoch += 1
                if m.state == "working":
                    elapsed = max(0.0, now - m.proc_started_at)
                    m.remaining_proc_sec = max(1.0, m.remaining_proc_sec - elapsed)
                m.transition("breakdown", now, warmup_sec)
                release_worker_and_wake(m, now)

        elif kind == "FORCED_BD_END":
            p_idx = a1
            p = processes[p_idx]
            p.forced_down = False
            if not p.shift_off:
                for m_idx, m in enumerate(p.machines):
                    m.epoch += 1
                    m.transition("starved", now, warmup_sec)
                    if m.current_item is not None and m.remaining_proc_sec <= 0:
                        m.remaining_proc_sec = max(1.0, p.ct_sec)
                    try_resume_or_start(p_idx, m_idx, now)

        elif kind == "SHIFT_OFF":
            p_idx = a1
            p = processes[p_idx]
            p.shift_off = True
            for m in p.machines:
                m.epoch += 1
                if m.state == "working":
                    elapsed = max(0.0, now - m.proc_started_at)
                    m.remaining_proc_sec = max(1.0, m.remaining_proc_sec - elapsed)
                m.transition("starved", now, warmup_sec)
                release_worker_and_wake(m, now)

        elif kind == "SHIFT_ON":
            p_idx = a1
            p = processes[p_idx]
            p.shift_off = False
            if not p.forced_down:
                for m_idx, m in enumerate(p.machines):
                    m.epoch += 1
                    m.transition("starved", now, warmup_sec)
                    if m.current_item is not None and m.remaining_proc_sec <= 0:
                        m.remaining_proc_sec = max(1.0, p.ct_sec)
                    try_resume_or_start(p_idx, m_idx, now)

        elif kind == "CO_DONE":
            p_idx, m_idx = a1 >> 12, a1 & 0xFFF
            m = processes[p_idx].machines[m_idx]
            if a2 != m.epoch or processes[p_idx].forced_down or processes[p_idx].shift_off:
                continue
            start_processing(p_idx, m_idx, now)

        elif kind == "BREAKDOWN_HIT":
            p_idx, m_idx = a1 >> 12, a1 & 0xFFF
            p = processes[p_idx]
            m = p.machines[m_idx]
            if a2 != m.epoch or p.forced_down or p.shift_off:
                continue
            m.transition("breakdown", now, warmup_sec)
            release_worker_and_wake(m, now)
            repair_dur = max(60.0, rng.expovariate(1.0 / p.mttr_sec))
            push_ev(now + repair_dur, "REPAIR_DONE", pack_pm(p_idx, m_idx), m.epoch)

        elif kind == "REPAIR_DONE":
            p_idx, m_idx = a1 >> 12, a1 & 0xFFF
            p = processes[p_idx]
            m = p.machines[m_idx]
            if a2 != m.epoch or p.forced_down or p.shift_off:
                continue
            m.transition("starved", now, warmup_sec)
            try_resume_or_start(p_idx, m_idx, now)

        elif kind == "PROC_DONE":
            p_idx, m_idx = a1 >> 12, a1 & 0xFFF
            p = processes[p_idx]
            m = p.machines[m_idx]
            if a2 != m.epoch or p.forced_down or p.shift_off:
                continue

            is_foreign_item = m.current_item is not None and m.current_item.is_foreign
            if not is_foreign_item and (p.scrap_rate > 0 or p.rework_rate > 0):
                roll = rng.random()
                if roll < p.scrap_rate:
                    if now >= warmup_sec:
                        p.scrap_units += 1
                    _record_scrap_out(m.current_item, p.idx, now)
                    m.current_item = None
                    m.remaining_proc_sec = 0.0
                    m.transition("starved", now, warmup_sec)
                    m.is_foreign_work = False
                    release_worker_and_wake(m, now)
                    try_start_machine(p_idx, m_idx, now)
                    continue
                if roll < p.scrap_rate + p.rework_rate and (p.rework_at_station or config.enable_rework):
                    if now >= warmup_sec:
                        p.rework_units += 1
                    dur = (
                        rng.uniform(p.min_rework_sec, p.max_rework_sec)
                        if p.max_rework_sec > 0
                        else _sample_ct(rng, p.ct_sec, config.ct_cv)
                    )
                    m.remaining_proc_sec = max(1.0, dur)
                    m.proc_started_at = now
                    m.working_accum_since_bd += dur
                    push_ev(now + max(1.0, dur), "PROC_DONE", pack_pm(p_idx, m_idx), m.epoch)
                    continue
            elif not is_foreign_item and p.yld < 0.9999 and rng.random() > p.yld:
                if config.enable_rework or p.rework_at_station:
                    if now >= warmup_sec:
                        p.rework_units += 1
                    dur = (
                        rng.uniform(p.min_rework_sec, p.max_rework_sec)
                        if p.max_rework_sec > 0
                        else _sample_ct(rng, p.ct_sec, config.ct_cv)
                    )
                    m.remaining_proc_sec = max(1.0, dur)
                    m.proc_started_at = now
                    m.working_accum_since_bd += dur
                    push_ev(now + max(1.0, dur), "PROC_DONE", pack_pm(p_idx, m_idx), m.epoch)
                    continue
                else:
                    if now >= warmup_sec:
                        p.scrap_units += 1
                    _record_scrap_out(m.current_item, p.idx, now)
                    m.current_item = None
                    m.remaining_proc_sec = 0.0
                    m.transition("starved", now, warmup_sec)
                    m.is_foreign_work = False
                    release_worker_and_wake(m, now)
                    try_start_machine(p_idx, m_idx, now)
                    continue

            if now >= warmup_sec and not is_foreign_item:
                p.total_cycle_sec += now - m.proc_started_at
                record_item_effective(p, m, now)
            m.remaining_proc_sec = 0.0

            if is_foreign_item:
                # 外部订单完工直接离场，不占本价值流下游库存且不计入本价值流成品产出
                if now >= warmup_sec:
                    p.foreign_completed_units += 1
                m.current_item = None
                m.last_was_foreign = True
                m.transition("starved", now, warmup_sec)
                m.is_foreign_work = False
                release_worker_and_wake(m, now)
                try_start_machine(p_idx, m_idx, now)
                continue

            m.last_was_foreign = False
            if p.out_buf_indices and m.current_item is not None:
                chosen_ob = _out_buf_for_item(p, m.current_item)
                if chosen_ob is None:
                    m.transition("blocked", now, warmup_sec)
                    release_worker_and_wake(m, now)
                    continue
                ob = buffers[chosen_ob]
                item_prod = m.current_item.product_idx
                if (
                    has_measure_range
                    and (p.is_measure_end or ob.is_measure_end)
                    and now >= warmup_sec
                    and m.current_item.measure_started_at is not None
                ):
                    lt_d = (now - m.current_item.measure_started_at) / avail_sec
                    lead_times_days.append(lt_d)
                    prod_lt_samples.setdefault(item_prod, []).append(lt_d)
                if p.is_terminal:
                    _record_mfg_exit(m.current_item, now)
                if p.is_measure_end or ob.is_measure_end:
                    _record_custom_exit(m.current_item, now)
                _push_buf_and_forward(chosen_ob, m.current_item, now)
                m.current_item = None
                if p.is_terminal:
                    daily_output[day_index(now)] += 1.0
                if now >= warmup_sec:
                    p.completed_units += 1
                    record_departure(p, now)
                    if p.is_terminal:
                        total_completed_fg += 1
                        prod_completed[item_prod] = prod_completed.get(item_prod, 0) + 1
                m.transition("starved", now, warmup_sec)
                m.is_foreign_work = False
                release_worker_and_wake(m, now)
                try_feed_downstream(chosen_ob, now)
                for ib in p.in_buf_indices:
                    try_release_blocked(ib, now)
                try_start_machine(p_idx, m_idx, now)
            else:
                if (
                    has_measure_range
                    and p.is_measure_end
                    and now >= warmup_sec
                    and m.current_item is not None
                    and m.current_item.measure_started_at is not None
                ):
                    lt_d = (now - m.current_item.measure_started_at) / avail_sec
                    lead_times_days.append(lt_d)
                    prod_lt_samples.setdefault(m.current_item.product_idx, []).append(lt_d)
                if p.is_terminal:
                    _record_mfg_exit(m.current_item, now)
                if p.is_measure_end:
                    _record_custom_exit(m.current_item, now)
                item_prod = m.current_item.product_idx if m.current_item is not None else 0
                m.current_item = None
                if p.is_terminal:
                    daily_output[day_index(now)] += 1.0
                if now >= warmup_sec:
                    p.completed_units += 1
                    record_departure(p, now)
                    if p.is_terminal:
                        total_completed_fg += 1
                        prod_completed[item_prod] = prod_completed.get(item_prod, 0) + 1
                m.transition("starved", now, warmup_sec)
                m.is_foreign_work = False
                release_worker_and_wake(m, now)
                try_start_machine(p_idx, m_idx, now)

        elif kind == "CUSTOMER_DEMAND":
            req_prod = _pick_product(rng, cum_weights)
            if now >= warmup_sec:
                total_demand_events += 1
                prod_demand_events[req_prod] = prod_demand_events.get(req_prod, 0) + 1

            popped_item: _Item | None = None
            popped_buf_idx: int | None = None
            for fb_idx in fg_buf_indices:
                fb = buffers[fb_idx]
                cand = (
                    fb.pop_for_products({req_prod}, now, warmup_sec, strict_fifo=False)
                    if n_products >= 2
                    else fb.pop(now, warmup_sec)
                )
                if cand is not None:
                    popped_item = cand
                    popped_buf_idx = fb_idx
                    break

            if popped_item is not None and popped_buf_idx is not None:
                if now >= warmup_sec:
                    fulfilled_demand += 1
                    prod_fulfilled[req_prod] = prod_fulfilled.get(req_prod, 0) + 1
                    if not has_measure_range and popped_item.entered_at is not None and popped_item.entered_at >= 0:
                        lt_d = (now - popped_item.entered_at) / avail_sec
                        lead_times_days.append(lt_d)
                        prod_lt_samples.setdefault(popped_item.product_idx, []).append(lt_d)
                    # 交付达成率：阈值口径下需「满足 + 前置期达标」，填充率口径下满足即按期
                    if lt_threshold_days > 0.0:
                        lt_start = popped_item.measure_started_at if has_measure_range else None
                        if lt_start is None or lt_start < 0:
                            lt_start = popped_item.entered_at
                        if lt_start is not None and lt_start >= 0 and (now - lt_start) / avail_sec <= lt_threshold_days:
                            on_time_events += 1
                            prod_on_time[req_prod] = prod_on_time.get(req_prod, 0) + 1
                    else:
                        on_time_events += 1
                        prod_on_time[req_prod] = prod_on_time.get(req_prod, 0) + 1
                    _record_delivery_exit(popped_item, now)
                try_release_blocked(popped_buf_idx, now)
            else:
                daily_stockouts[day_index(now)] += 1.0
                # P2：缺货需求进入欠交队列（仅统计期内入队；预热期缺货按历史行为丢弃）
                if backorder_book is not None and now >= warmup_sec:
                    backorder_book.enqueue(req_prod, now)

            next_takt = takt_sec
            if (
                disruption
                and disruption.disruption_type == "demand_surge"
                and disrupt_start_sec <= now < disrupt_end_sec
            ):
                next_takt = takt_sec / (1.0 + max(0.0, disruption.severity))
            push_ev(now + next_takt, "CUSTOMER_DEMAND", 0, 0)

        elif kind == "SAMPLE_WIP":
            if cancel_check and cancel_check():
                raise SimulationCancelledError("仿真已取消")
            explicit_bufs = {b.node_id: float(len(b.queue)) for b in buffers if b.explicit}
            total_wip = sum(float(len(b.queue)) for b in buffers)
            if conwip_enabled:
                _conwip_active()
            d_idx = day_index(now)
            daily_wip_sum[d_idx] += total_wip
            daily_wip_cnt[d_idx] += 1
            wip_points.append(
                WipTimePointOut(
                    day=round(now / avail_sec, 2),
                    total_wip=round(total_wip, 1),
                    cumulative_output=float(total_completed_fg),
                    buffers=explicit_bufs,
                )
            )

        elif kind == "CONWIP_WAKE":
            # V1.3 T3.1：通行卡释放后，只重试此前被拦下的入口（缓冲转发 + 入口工序开工）
            conwip_wake_pending = False
            if conwip_enabled:
                pending_bufs = sorted(conwip_blocked_bufs)
                conwip_blocked_bufs.clear()
                for tb_idx in pending_bufs:
                    _try_forward_to_buf(tb_idx, now)
                pending_procs = sorted(conwip_blocked_procs)
                conwip_blocked_procs.clear()
                for p_idx in pending_procs:
                    p = processes[p_idx]
                    if p.forced_down or p.shift_off:
                        continue
                    for m_idx, m in enumerate(p.machines):
                        if m.state == "starved":
                            try_start_machine(p_idx, m_idx, now)

        elif kind == "DAY_END":
            if backorder_book is not None:
                end_idx = min(n_days - 1, max(0, int(round(now / avail_sec)) - 1))
                daily_backlog_end[end_idx] = float(backorder_book.total)

        elif kind == "WARMUP_END":
            # V1.1.1：统计窗口起点（预热结束时刻）的各边界 WIP 快照；同一时刻先取快照再处理该时刻事件
            _snapshot_wip_window_start()

        elif kind == "WINDOW_END":
            # V1.1.1：统计窗口终点快照；半开区间下取结束时刻事件处理之前的状态
            _snapshot_wip_window_end()

    # 仿真结束时收尾计时
    for p in processes:
        for m in p.machines:
            m.transition(m.state, total_sec, warmup_sec)
    for b in buffers:
        b.record_wip(total_sec, warmup_sec)
    if backorder_book is not None:
        backorder_book.close(total_sec)
        daily_backlog_end[n_days - 1] = float(backorder_book.total)

    if cohort_snapshot is None:
        cohort_snapshot = _cohort_state()
    cohort_demand_events = cohort_snapshot[0]
    if backorder_book is not None:
        # 品种内 FIFO：快照后被冲抵的必然是队列里最早的欠交，队列内到期末仍未清的部分计入未达成
        cohort_open_units = 0
        for prod_idx in backorder_book.queues:
            cleared_after = backorder_book.prod_fulfilled.get(prod_idx, 0) - cohort_snapshot[3].get(prod_idx, 0)
            cohort_open_units += max(0, cohort_snapshot[2].get(prod_idx, 0) - cleared_after)
        cohort_delivered_events = cohort_demand_events - cohort_open_units
    else:
        cohort_delivered_events = cohort_snapshot[1]

    # ---------- V1.1：同边界 WIP / 吞吐 / 周期时间 ----------
    in_process_avg_all = sum(m.in_process_area_wip for p in processes for m in p.machines) / measure_sec
    proc_in_process_avg = [
        sum(m.in_process_area_wip for m in p.machines) / measure_sec for p in processes
    ]

    def _build_boundary_stats(
        name: str,
        buf_idxs: list[int],
        proc_idxs: list[int],
        entries: int,
        exits: int,
        scrap_out: int,
        ct_samples_good: list[float],
        ct_samples_all: list[float],
        ct_samples_scrap: list[float],
        buf_factors: list[float] | None = None,
        proc_factors: list[float] | None = None,
    ) -> _FlowBoundaryRepStats:
        bf = buf_factors if buf_factors is not None else buf_unit_factor
        pf_list = proc_factors if proc_factors is not None else proc_unit_factor
        wip_buf = sum(buffers[bi].area_wip / bf[bi] for bi in buf_idxs) / measure_sec
        wip_proc = sum(proc_in_process_avg[pi] / pf_list[pi] for pi in proc_idxs)
        included = sorted(
            [processes[pi].node_id for pi in proc_idxs] + [buffers[bi].node_id for bi in buf_idxs]
        )
        return _FlowBoundaryRepStats(
            boundary=name,
            wip_buffer_avg=wip_buf,
            wip_in_process_avg=wip_proc,
            wip_window_start=boundary_wip_start.get(name, 0.0),
            wip_window_end=boundary_wip_end.get(
                name, _boundary_wip_now(buf_idxs, proc_idxs, bf, pf_list)
            ),
            entries_count=float(entries),
            exits_count=float(exits),
            ct_samples_days=list(ct_samples_all),
            ct_samples_good_days=list(ct_samples_good),
            ct_samples_scrap_days=list(ct_samples_scrap),
            scrap_out_count=float(scrap_out),
            start_node_id=measure_start_id if name == "custom_range" else None,
            end_node_id=measure_end_id if name == "custom_range" else None,
            included_node_ids=included,
        )

    boundary_stats = {
        "manufacturing": _build_boundary_stats(
            "manufacturing",
            mfg_buf_indices,
            mfg_proc_indices,
            mfg_entries,
            mfg_exits,
            mfg_scrap,
            mfg_ct_samples,
            mfg_ct_all_samples,
            mfg_ct_scrap_samples,
        ),
        "delivery": _build_boundary_stats(
            "delivery",
            delivery_buf_indices,
            delivery_proc_indices,
            delivery_entries,
            delivery_exits,
            delivery_scrap,
            delivery_ct_samples,
            delivery_ct_all_samples,
            delivery_ct_scrap_samples,
        ),
    }
    if has_measure_range:
        boundary_stats["custom_range"] = _build_boundary_stats(
            "custom_range",
            custom_buf_indices,
            custom_proc_indices,
            custom_entries,
            custom_exits,
            custom_scrap,
            custom_ct_samples,
            custom_ct_all_samples,
            custom_ct_scrap_samples,
            custom_buf_unit_factor,
            custom_proc_unit_factor,
        )
    flow_stats = _FlowRepStats(
        in_process_avg_units=in_process_avg_all,
        proc_in_process_avg=proc_in_process_avg,
        boundaries=boundary_stats,
        fg_wip_window_start=fg_wip_start,
        fg_wip_window_end=fg_wip_end,
    )

    # 汇总工序五态占比（含外部工单加工占比）
    proc_metrics: list[ProcessSimMetricOut] = []
    for p in processes:
        n_m = max(1, len(p.machines))
        denom = measure_sec * n_m
        sums = {k: sum(m.durations[k] for m in p.machines) for k in ("working", "changeover", "breakdown", "blocked", "starved")}
        w_pct = sums["working"] / denom * 100.0
        fw_pct = sum(m.foreign_working_sec for m in p.machines) / denom * 100.0
        co_pct = sums["changeover"] / denom * 100.0
        bd_pct = sums["breakdown"] / denom * 100.0
        bl_pct = sums["blocked"] / denom * 100.0
        st_pct = sums["starved"] / denom * 100.0
        avg_ct = (p.total_cycle_sec / p.completed_units) if p.completed_units > 0 else p.ct_sec
        proc_metrics.append(
            ProcessSimMetricOut(
                node_id=p.node_id,
                label=p.label,
                completed_units=float(p.completed_units),
                scrap_units=float(p.scrap_units),
                rework_units=float(p.rework_units),
                working_pct=round(w_pct, 2),
                changeover_pct=round(co_pct, 2),
                breakdown_pct=round(bd_pct, 2),
                blocked_pct=round(bl_pct, 2),
                starved_pct=round(st_pct, 2),
                utilization_pct=round(w_pct + co_pct, 2),
                avg_cycle_sec=round(avg_ct, 2),
                foreign_working_pct=round(min(w_pct, fw_pct), 2),
                foreign_completed_units=float(p.foreign_completed_units),
                avg_in_process_wip=round(proc_in_process_avg[p.idx], 3),
                sim_cv_a=_cv_or_none(p.cv_a_stats),
                sim_cv_a_batch=_cv_or_none(p.cv_a_batch_stats),
                sim_batch_size_mean=(
                    round(p.arrival_units / p.arrival_batches, 3) if p.arrival_batches else None
                ),
                sim_cv_e=_cv_or_none(p.cv_e_stats),
                sim_cv_d=_cv_or_none(p.cv_d_stats),
            )
        )

    buf_metrics: list[BufferSimMetricOut] = []
    for b in buffers:
        if not b.explicit:
            continue
        avg_w = b.area_wip / measure_sec
        avg_wait = avg_w / max(demand, 1e-6)
        buf_metrics.append(
            BufferSimMetricOut(
                node_id=b.node_id,
                label=b.label,
                node_type=b.node_type,
                avg_wip=round(avg_w, 1),
                max_wip=float(b.max_wip),
                end_wip=float(len(b.queue)),
                avg_wait_days=round(avg_wait, 3),
                kanban_triggers=float(b.kanban_triggers),
            )
        )

    measure_days = measure_sec / avail_sec
    daily_tp = total_completed_fg / max(measure_days, 1e-6)
    avg_wip_all = sum(b.area_wip / measure_sec for b in buffers)
    service_level = (fulfilled_demand / total_demand_events * 100.0) if total_demand_events > 0 else 100.0

    if lead_times_days:
        avg_lt = _mean(lead_times_days)
        p95_lt = _percentile(lead_times_days, 95.0)
    else:
        avg_lt = avg_wip_all / max(daily_tp, 1e-6) if daily_tp > 0 else 0.0
        p95_lt = avg_lt

    # 整改 A1（P0-01）：单次复制的制造边界口径（未舍入），供扫描层与诊断层共用。
    # 吞吐 = 合格离界件 ÷ 精确统计窗口；CT 优先合格离界件观测样本，无合格样本时回退全部观测样本；
    # 无任何观测样本（如停滞）时 CT 均值 / P95 置空，绝不提前舍入。
    mfg_rep = boundary_stats["manufacturing"]
    mfg_measure_days = measure_sec / avail_sec
    mfg_tp_per_day = (
        mfg_rep.exits_count / mfg_measure_days if mfg_measure_days > 0 else 0.0
    )
    mfg_pref_samples = mfg_rep.ct_samples_good_days or mfg_rep.ct_samples_days
    mfg_avg_ct = _mean(mfg_pref_samples) if mfg_pref_samples else None
    mfg_p95_ct = _percentile(mfg_pref_samples, 95.0) if mfg_pref_samples else None
    if mfg_rep.ct_samples_days:
        mfg_basis = "observed"
    elif (mfg_rep.exits_count + mfg_rep.scrap_out_count) > 0:
        mfg_basis = "inferred_littles_law"
    else:
        mfg_basis = "no_output"

    rep_summary = ReplicationSummaryOut(
        seed=seed,
        daily_throughput=round(daily_tp, 1),
        avg_lead_time_days=round(avg_lt, 3),
        p95_lead_time_days=round(p95_lt, 3),
        avg_wip=round(avg_wip_all, 1),
        service_level_pct=round(service_level, 2),
        mfg_throughput_per_day=mfg_tp_per_day,
        mfg_avg_ct_days=mfg_avg_ct,
        mfg_p95_ct_days=mfg_p95_ct,
        mfg_ct_sample_count=len(mfg_pref_samples),
        mfg_lead_time_basis=mfg_basis,
    )

    daily_series = [
        DailySimPointOut(
            day=i + 1,
            output_units=round(daily_output[i], 1),
            stockout_units=round(daily_stockouts[i], 1),
            avg_wip=round(daily_wip_sum[i] / daily_wip_cnt[i], 1) if daily_wip_cnt[i] > 0 else 0.0,
            backorder_units=round(daily_backlog_end[i], 1),
        )
        for i in range(n_days)
    ]

    bo_fulfilled = backorder_book.fulfilled if backorder_book is not None else 0
    customer_ship_daily = float(fulfilled_demand + bo_fulfilled) / max(measure_days, 1e-6)
    total_scrap = float(sum(p.scrap_units for p in processes))

    if backorder_book is not None:
        bo_stats = _BackorderRepStats(
            created=backorder_book.created,
            fulfilled=backorder_book.fulfilled,
            end_units=backorder_book.total,
            peak_units=backorder_book.peak,
            avg_units=backorder_book.area_sec / measure_sec,
            delays_days=list(backorder_book.delays_days),
            prod_created=dict(backorder_book.prod_created),
            prod_fulfilled=dict(backorder_book.prod_fulfilled),
            prod_end_units=backorder_book.end_units_by_product(),
            daily_end_units=[float(x) for x in daily_backlog_end],
            cohort_demand_events=cohort_demand_events,
            cohort_delivered_events=cohort_delivered_events,
        )
    else:
        bo_stats = _BackorderRepStats(
            created=0,
            fulfilled=0,
            end_units=0,
            peak_units=0,
            avg_units=0.0,
            delays_days=[],
            prod_created={},
            prod_fulfilled={},
            prod_end_units={},
            daily_end_units=[0.0] * n_days,
            cohort_demand_events=cohort_demand_events,
            cohort_delivered_events=cohort_delivered_events,
        )
    conwip_stats = _ConwipRepStats(
        active_max=conwip_active_max,
        blocked_starts=conwip_blocked_starts,
        trimmed_units=conwip_trimmed_units,
    )
    return (
        rep_summary,
        proc_metrics,
        buf_metrics,
        wip_points,
        float(total_completed_fg),
        total_scrap,
        lead_times_days,
        daily_series,
        prod_lt_samples,
        prod_completed,
        prod_demand_events,
        prod_fulfilled,
        customer_ship_daily,
        total_demand_events,
        on_time_events,
        prod_on_time,
        bo_stats,
        flow_stats,
        conwip_stats,
    )


def _reject_bool_sim_ints(config: SimulationConfigIn) -> None:
    """整改 C4（R2-04）：绕过 Pydantic 校验（``model_copy`` / ``model_construct``）传入布尔值时显式拒绝。

    ``True`` / ``False`` 不能当复制次数或随机种子；Pydantic 的 before-validator 只覆盖正常
    构造路径，内核入口必须自己再校验一次，保证 REST / MCP / 直接调用三入口口径一致。
    """
    if isinstance(config.replications, bool) or isinstance(config.base_seed, bool):
        raise ValueError("replications 与 base_seed 必须是整数，不能传入布尔值")


def validate_sim_inputs(
    graph: VsmGraph,
    config: SimulationConfigIn,
    customer_demand_per_day: float | None = None,
    available_time_sec_per_day: float | None = None,
    shift_calendars: dict[str, float] | None = None,
) -> None:
    """提交前同步校验仿真入参（整改 A3 P1-03 / A5 P1-06），供异步端点前置返回 400。

    只编译拓扑与校验配置，不运行事件循环：
    - 预热天数 ≥ 总仿真天数 → ValueError（不再静默截断到 80%）；
    - 工序缺少有效正加工周期时间（CT）→ ValueError（不再静默回退 30 秒）；
    - 复制次数 / 随机种子为布尔值 → ValueError（整改 C4 / R2-04）。
    """
    _reject_bool_sim_ints(config)
    if config.warmup_days >= config.sim_days:
        raise ValueError("预热天数必须小于总仿真天数")
    _compile_topology(
        graph,
        max(1.0, float(customer_demand_per_day or 1.0)),
        max(60.0, float(available_time_sec_per_day or 28800.0)),
        config,
        random.Random(config.base_seed),
        shift_calendars=shift_calendars,
    )


def run_discrete_simulation(
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    config: SimulationConfigIn,
    products: list[ProductOut] | None = None,
    daily_working_sec_override: float | None = None,
    disruption: DisruptionSpec | None = None,
    shift_calendars: dict[str, float] | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    backorder_grace_days: float = 0.0,
) -> SimulationResultOut:
    """运行多随机种子蒙特卡洛离散事件仿真并聚合统计。

    ``backorder_grace_days`` 为补交宽限期（天，默认 0）：大于 0 时额外给出宽限期队列口径的
    补交口径达成率 ``final_delivery_rate_cohort_pct``（只统计发生时刻 ≤ 统计期末 − 宽限期的需求事件）。
    """
    avail_sec = daily_working_sec_override or available_time_sec_per_day
    avail_sec = max(60.0, avail_sec)
    demand = max(1.0, customer_demand_per_day)

    # 整改 A3（P1-03）：绕过 Pydantic 校验（model_copy / model_construct）直接传入时显式拒绝，
    # 不再静默截断预热期到 80%。统计窗口严格等于 sim_days − warmup_days。
    if config.warmup_days >= config.sim_days:
        raise ValueError("预热天数必须小于总仿真天数")
    # 整改 C4（R2-04）：布尔值不得当作复制次数 / 随机种子（内核入口自行校验）
    _reject_bool_sim_ints(config)

    static_kpis = calculate_vsm_kpis(
        graph=graph,
        customer_demand_per_day=demand,
        available_time_sec_per_day=avail_sec,
        shift_calendars=shift_calendars,
        products=products,
    )

    # 构建产品混线累计权重与多键索引（项目未配置产品族时尝试从节点明细自动识别）
    cum_weights: list[float] = []
    product_keys: list[list[str]] = []
    product_names: list[str] = []
    product_target_demands: list[float] = []
    if products:
        total_mix = sum(max(0.01, float(p.mix_ratio)) for p in products)
        acc = 0.0
        for prod in products:
            w = max(0.01, float(prod.mix_ratio))
            acc += w
            cum_weights.append(acc)
            keys = [k for k in (prod.name, prod.sku_code, prod.id) if k]
            product_keys.append(keys)
            product_names.append(prod.name)
            p_dem = float(prod.daily_demand) if prod.daily_demand > 0 else demand * (w / total_mix)
            product_target_demands.append(p_dem)
    else:
        seen_names: list[str] = []
        for n in graph.nodes:
            entries = (n.data or {}).get("productEntries")
            if isinstance(entries, list):
                for row in entries:
                    if isinstance(row, dict):
                        pn = str(row.get("productName") or "").strip()
                        if pn and pn not in seen_names:
                            seen_names.append(pn)
        if len(seen_names) >= 2:
            per_dem = demand / len(seen_names)
            for idx, pn in enumerate(seen_names, start=1):
                cum_weights.append(float(idx))
                product_keys.append([pn])
                product_names.append(pn)
                product_target_demands.append(per_dem)

    if not cum_weights:
        cum_weights = [1.0]
        product_keys = [[]]
        product_names = []
        product_target_demands = [demand]

    rep_summaries: list[ReplicationSummaryOut] = []
    all_proc: list[list[ProcessSimMetricOut]] = []
    all_buf: list[list[BufferSimMetricOut]] = []
    all_wip_series: list[list[WipTimePointOut]] = []
    all_completed: list[float] = []
    all_scrap: list[float] = []
    all_lt_samples: list[float] = []
    all_daily: list[list[DailySimPointOut]] = []
    all_ship_daily: list[float] = []
    agg_prod_lt: dict[int, list[float]] = {i: [] for i in range(len(cum_weights))}
    agg_prod_comp: dict[int, float] = {i: 0.0 for i in range(len(cum_weights))}
    agg_prod_dem: dict[int, int] = {i: 0 for i in range(len(cum_weights))}
    agg_prod_ful: dict[int, int] = {i: 0 for i in range(len(cum_weights))}
    agg_prod_on_time: dict[int, int] = {i: 0 for i in range(len(cum_weights))}
    agg_total_demand = 0
    agg_on_time = 0
    # P2 欠交聚合（跨复制取均值；补交延迟样本合并后求均值/P95）
    agg_bo_fulfilled = 0
    agg_bo_created = 0
    agg_bo_end = 0.0
    agg_bo_peak = 0.0
    agg_bo_avg = 0.0
    agg_bo_delays: list[float] = []
    # 宽限期队列口径（补交口径达成率）：队列需求事件数与其中已交付数
    agg_cohort_demand = 0
    agg_cohort_delivered = 0
    agg_prod_bo_fulfilled: dict[int, int] = {i: 0 for i in range(len(cum_weights))}
    agg_prod_bo_end: dict[int, float] = {i: 0.0 for i in range(len(cum_weights))}
    # V1.1 流动统计（各复制取均值；周期时间样本合并后求均值 / 分位数）
    all_flow: list[_FlowRepStats] = []
    # V1.3 T3.1 CONWIP 通行卡统计（峰值取各复制最大值，拦截与裁剪取均值）
    all_conwip: list[_ConwipRepStats] = []

    for r in range(config.replications):
        if cancel_check and cancel_check():
            raise SimulationCancelledError("仿真已取消")
        seed = config.base_seed + r
        (
            rep_sum,
            procs,
            bufs,
            wip_pts,
            comp,
            scrap,
            lt_samples,
            d_series,
            p_lt,
            p_comp,
            p_dem,
            p_ful,
            c_ship_daily,
            rep_demand_events,
            rep_on_time,
            p_on_time,
            bo_stats,
            flow_stats,
            conwip_stats,
        ) = _run_single_replication(
            graph=graph,
            demand=demand,
            avail_sec=avail_sec,
            config=config,
            cum_weights=cum_weights,
            seed=seed,
            disruption=disruption,
            shift_calendars=shift_calendars,
            product_keys=product_keys,
            cancel_check=cancel_check,
            product_demands=product_target_demands,
            backorder_grace_days=backorder_grace_days,
        )
        if progress_cb:
            progress_cb(r + 1, config.replications)
        rep_summaries.append(rep_sum)
        all_proc.append(procs)
        all_buf.append(bufs)
        all_wip_series.append(wip_pts)
        all_completed.append(comp)
        all_scrap.append(scrap)
        all_lt_samples.extend(lt_samples)
        all_daily.append(d_series)
        all_ship_daily.append(c_ship_daily)
        all_flow.append(flow_stats)
        all_conwip.append(conwip_stats)
        agg_total_demand += int(rep_demand_events)
        agg_on_time += int(rep_on_time)
        for pi in range(len(cum_weights)):
            agg_prod_lt[pi].extend(p_lt.get(pi, []))
            agg_prod_comp[pi] += float(p_comp.get(pi, 0))
            agg_prod_dem[pi] += int(p_dem.get(pi, 0))
            agg_prod_ful[pi] += int(p_ful.get(pi, 0))
            agg_prod_on_time[pi] += int(p_on_time.get(pi, 0))
        agg_bo_fulfilled += int(bo_stats.fulfilled)
        agg_bo_created += int(bo_stats.created)
        agg_bo_end += float(bo_stats.end_units)
        agg_cohort_demand += int(bo_stats.cohort_demand_events)
        agg_cohort_delivered += int(bo_stats.cohort_delivered_events)
        agg_bo_peak += float(bo_stats.peak_units)
        agg_bo_avg += float(bo_stats.avg_units)
        agg_bo_delays.extend(bo_stats.delays_days)
        for pi in range(len(cum_weights)):
            agg_prod_bo_fulfilled[pi] += int(bo_stats.prod_fulfilled.get(pi, 0))
            agg_prod_bo_end[pi] += float(bo_stats.prod_end_units.get(pi, 0))

    n_rep = max(1, len(rep_summaries))

    # 聚合工序指标
    agg_procs: list[ProcessSimMetricOut] = []
    if all_proc and all_proc[0]:
        for idx in range(len(all_proc[0])):
            sample = all_proc[0][idx]
            rows = [rep[idx] for rep in all_proc]
            agg_procs.append(
                ProcessSimMetricOut(
                    node_id=sample.node_id,
                    label=sample.label,
                    completed_units=round(sum(x.completed_units for x in rows) / n_rep, 1),
                    scrap_units=round(sum(x.scrap_units for x in rows) / n_rep, 1),
                    rework_units=round(sum(x.rework_units for x in rows) / n_rep, 1),
                    working_pct=round(sum(x.working_pct for x in rows) / n_rep, 2),
                    changeover_pct=round(sum(x.changeover_pct for x in rows) / n_rep, 2),
                    breakdown_pct=round(sum(x.breakdown_pct for x in rows) / n_rep, 2),
                    blocked_pct=round(sum(x.blocked_pct for x in rows) / n_rep, 2),
                    starved_pct=round(sum(x.starved_pct for x in rows) / n_rep, 2),
                    utilization_pct=round(sum(x.utilization_pct for x in rows) / n_rep, 2),
                    avg_cycle_sec=round(sum(x.avg_cycle_sec for x in rows) / n_rep, 2),
                    foreign_working_pct=round(sum(x.foreign_working_pct for x in rows) / n_rep, 2),
                    foreign_completed_units=round(sum(x.foreign_completed_units for x in rows) / n_rep, 1),
                    avg_in_process_wip=round(
                        sum((x.avg_in_process_wip or 0.0) for x in rows) / n_rep, 3
                    ),
                    sim_cv_a=_avg_optional([x.sim_cv_a for x in rows]),
                    sim_cv_a_batch=_avg_optional([x.sim_cv_a_batch for x in rows]),
                    sim_batch_size_mean=_avg_optional([x.sim_batch_size_mean for x in rows], 3),
                    sim_cv_e=_avg_optional([x.sim_cv_e for x in rows]),
                    sim_cv_d=_avg_optional([x.sim_cv_d for x in rows]),
                )
            )

    # 聚合缓冲指标
    agg_bufs: list[BufferSimMetricOut] = []
    if all_buf and all_buf[0]:
        for idx in range(len(all_buf[0])):
            sample = all_buf[0][idx]
            rows = [rep[idx] for rep in all_buf]
            agg_bufs.append(
                BufferSimMetricOut(
                    node_id=sample.node_id,
                    label=sample.label,
                    node_type=sample.node_type,
                    avg_wip=round(sum(x.avg_wip for x in rows) / n_rep, 1),
                    max_wip=round(max(x.max_wip for x in rows), 1),
                    end_wip=round(sum(x.end_wip for x in rows) / n_rep, 1),
                    avg_wait_days=round(sum(x.avg_wait_days for x in rows) / n_rep, 3),
                    kanban_triggers=round(sum(x.kanban_triggers for x in rows) / n_rep, 1),
                )
            )

    # 聚合 WIP 时间序列（按最小对齐点取均值）
    agg_wip_series: list[WipTimePointOut] = []
    if all_wip_series and all_wip_series[0]:
        pt_len = min(len(s) for s in all_wip_series)
        for idx in range(pt_len):
            pts = [s[idx] for s in all_wip_series]
            buf_keys = list(pts[0].buffers.keys())
            avg_buf_dict = {
                k: round(sum(p.buffers.get(k, 0.0) for p in pts) / n_rep, 1) for k in buf_keys
            }
            agg_wip_series.append(
                WipTimePointOut(
                    day=pts[0].day,
                    total_wip=round(sum(p.total_wip for p in pts) / n_rep, 1),
                    cumulative_output=round(sum(p.cumulative_output for p in pts) / n_rep, 1),
                    buffers=avg_buf_dict,
                )
            )

    avg_tp = sum(r.daily_throughput for r in rep_summaries) / n_rep
    avg_service = sum(r.service_level_pct for r in rep_summaries) / n_rep
    avg_wip = sum(r.avg_wip for r in rep_summaries) / n_rep
    max_wip = max((p.total_wip for p in agg_wip_series), default=avg_wip)

    if all_lt_samples:
        avg_lt = _mean(all_lt_samples)
        p50_lt = _percentile(all_lt_samples, 50.0)
        p95_lt = _percentile(all_lt_samples, 95.0)
    else:
        avg_lt = sum(r.avg_lead_time_days for r in rep_summaries) / n_rep
        p50_lt = avg_lt
        p95_lt = sum(r.p95_lead_time_days for r in rep_summaries) / n_rep

    bn = max(agg_procs, key=lambda x: x.utilization_pct, default=None)

    agg_daily: list[DailySimPointOut] = []
    if all_daily and all_daily[0]:
        for idx in range(len(all_daily[0])):
            pts = [d[idx] for d in all_daily]
            agg_daily.append(
                DailySimPointOut(
                    day=pts[0].day,
                    output_units=round(sum(p.output_units for p in pts) / n_rep, 1),
                    stockout_units=round(sum(p.stockout_units for p in pts) / n_rep, 1),
                    avg_wip=round(sum(p.avg_wip for p in pts) / n_rep, 1),
                    backorder_units=round(sum((p.backorder_units or 0.0) for p in pts) / n_rep, 1),
                )
            )

    pps_hours = 0.0
    for n in graph.nodes:
        if n.type == "control":
            dh = _to_float((n.data or {}).get("dispositionIntervalHours"), 0.0)
            if dh > 0:
                pps_hours = dh
                break

    threshold_hours = 0.0
    for n in graph.nodes:
        if n.type == "customer":
            th = _to_float((n.data or {}).get("leadTimeThresholdHours"), 0.0)
            if th > 0:
                threshold_hours = th
                break

    # 交付达成率（OTD）：分母为全部客户需求事件（含缺货），分子为「按期交付」事件数。
    # - 客户节点配置 leadTimeThresholdHours → 阈值口径：满足且前置期 ≤ 阈值才算按期；
    # - 未配置阈值 → 填充率口径：即时满足即视为按期（此时 OTD = 填充率）；
    # - 统计期内无需求事件 → 记 100% 并标注 no_demand，不再静默回退为服务水平均值。
    if agg_total_demand <= 0:
        otd_basis = "no_demand"
        otd_pct = 100.0
    elif threshold_hours > 0:
        otd_basis = "lead_time_threshold"
        otd_pct = agg_on_time / agg_total_demand * 100.0
    else:
        otd_basis = "fill_rate"
        otd_pct = agg_on_time / agg_total_demand * 100.0

    # 最终交付率（P2）：（按期满足 + 补交）/ 全部需求事件；与「期末欠交率」互补
    agg_fulfilled = sum(agg_prod_ful.values())
    final_delivery_rate = (
        (agg_fulfilled + agg_bo_fulfilled) / agg_total_demand * 100.0 if agg_total_demand > 0 else 100.0
    )
    # 补交口径达成率（宽限期队列）：队列内已交付 ÷ 队列需求事件；队列内期末未清欠交计入未达成
    # 整改 A2（P1-02）：入样需求事件为 0 时必须为空（证据不足），严禁回退为 100.0；
    # 旧展示字段（backorder_*_units 均值）保持 1 位小数口径供兼容消费者使用，未舍入整数合计另见 *_total。
    final_delivery_rate_cohort: float | None = (
        agg_cohort_delivered / agg_cohort_demand * 100.0 if agg_cohort_demand > 0 else None
    )

    # 聚合多产品离散仿真 KPI 明细
    agg_product_metrics: list[ProductSimMetricOut] = []
    if len(product_names) >= 2:
        # 整改 A3（P1-03）：统计窗口严格等于 sim_days − warmup_days，不再按 80% 截断预热期
        measure_days_cfg = max(1e-6, config.sim_days - config.warmup_days)
        for pi, pname in enumerate(product_names):
            p_lts = agg_prod_lt.get(pi, [])
            p_tot_comp = agg_prod_comp.get(pi, 0.0) / n_rep
            p_tp = p_tot_comp / measure_days_cfg
            p_dem_ev = agg_prod_dem.get(pi, 0)
            p_ful_ev = agg_prod_ful.get(pi, 0)
            p_srv = (p_ful_ev / p_dem_ev * 100.0) if p_dem_ev > 0 else 100.0
            p_on_time_ev = agg_prod_on_time.get(pi, 0)
            p_otd = (p_on_time_ev / p_dem_ev * 100.0) if p_dem_ev > 0 else 100.0
            p_bo_ful = agg_prod_bo_fulfilled.get(pi, 0)
            p_fdr = ((p_ful_ev + p_bo_ful) / p_dem_ev * 100.0) if p_dem_ev > 0 else 100.0
            p_bo_end = agg_prod_bo_end.get(pi, 0.0) / n_rep
            if p_lts:
                p_avg_lt = _mean(p_lts)
                p_p95_lt = _percentile(p_lts, 95.0)
            else:
                p_avg_lt = 0.0
                p_p95_lt = 0.0
            agg_product_metrics.append(
                ProductSimMetricOut(
                    product_name=pname,
                    target_daily_demand=round(product_target_demands[pi], 1),
                    avg_daily_throughput=round(p_tp, 1),
                    total_completed_units=round(p_tot_comp, 1),
                    avg_lead_time_days=round(p_avg_lt, 3),
                    p95_lead_time_days=round(p_p95_lt, 3),
                    service_level_pct=round(p_srv, 2),
                    on_time_delivery_pct=round(p_otd, 2),
                    final_delivery_rate_pct=round(p_fdr, 2),
                    backorder_end_units=round(p_bo_end, 1),
                )
            )

    des_deviations = _detect_des_formula_deviations(
        agg_procs=agg_procs,
        avg_tp=avg_tp,
        static_daily_cap=static_kpis.unconstrained_daily_capacity,
        avg_lt=avg_lt,
        p95_lt=p95_lt,
        static_lt=static_kpis.total_lead_time_days,
    )

    # 整改 A3（P1-03）：统计窗口严格等于 sim_days − warmup_days，不再按 80% 截断预热期
    measure_days_outer = max(1e-6, config.sim_days - config.warmup_days)
    cust_daily_ship = sum(all_ship_daily) / n_rep if all_ship_daily else avg_tp

    # 整改 A4（P0-02）：成品缓冲窗口期初 / 期末总件数（跨复制取均值）与净消耗，供扫描层识别
    # 「靠吃掉期初成品库存暂时达标」的点；净消耗只取非负值（期末高于期初记 0）。
    fg_wip_start_mean = (
        sum(f.fg_wip_window_start for f in all_flow) / n_rep if all_flow else 0.0
    )
    fg_wip_end_mean = sum(f.fg_wip_window_end for f in all_flow) / n_rep if all_flow else 0.0
    fg_net_drawdown = max(0.0, fg_wip_start_mean - fg_wip_end_mean)

    # ---------- V1.1.1：聚合在机件与各测量边界统计（计算层保留原始精度，展示层再格式化） ----------
    in_process_avg_units = sum(f.in_process_avg_units for f in all_flow) / n_rep if all_flow else 0.0
    agg_boundaries: dict[str, FlowBoundarySimStatsOut] = {}
    if all_flow:
        for name in all_flow[0].boundaries:
            rows_b = [f.boundaries[name] for f in all_flow if name in f.boundaries]
            if not rows_b:
                continue
            samples_all = [s for r in rows_b for s in r.ct_samples_days]
            samples_good = [s for r in rows_b for s in r.ct_samples_good_days]
            samples_scrap = [s for r in rows_b for s in r.ct_samples_scrap_days]
            wip_buf = sum(r.wip_buffer_avg for r in rows_b) / n_rep
            wip_proc = sum(r.wip_in_process_avg for r in rows_b) / n_rep
            wip_total = wip_buf + wip_proc
            entries_mean = sum(r.entries_count for r in rows_b) / n_rep
            exits_mean = sum(r.exits_count for r in rows_b) / n_rep
            scrap_mean = sum(r.scrap_out_count for r in rows_b) / n_rep
            tp_day = exits_mean / measure_days_outer
            scrap_day = scrap_mean / measure_days_outer
            outflow_day = tp_day + scrap_day
            leaving_total = exits_mean + scrap_mean
            # 样本覆盖率：有进入时间戳的离界件占比（样本为各次复制合并，分母取合并后的离界件数）。
            # 只要有样本就按实测流动时间统计（样本是独立观测，不是由在制品反推）；
            # 无样本但有流出时平均 CT 可由利特尔反推并标注口径，分位数一律为空（V1.1.1 审核 T1.12）。
            leaving_pooled = sum(r.exits_count + r.scrap_out_count for r in rows_b)
            coverage = (len(samples_all) / leaving_pooled) if leaving_pooled > 0 else 0.0
            if samples_all:
                b_basis = "observed"
                avg_ct: float | None = _mean(samples_all)
                p50_ct: float | None = _percentile(samples_all, 50.0)
                p95_ct: float | None = _percentile(samples_all, 95.0)
            elif leaving_total > 0:
                b_basis = "inferred_littles_law"
                avg_ct = (wip_total / outflow_day) if outflow_day > 0 else None
                p50_ct = None
                p95_ct = None
            else:
                b_basis = "no_output"
                avg_ct = None
                p50_ct = None
                p95_ct = None
            # 合格 / 报废 / 全部离界件三类流动时间各自独立（V1.1.1 审核 T1.13）：
            # 某一群体没有样本时保持为空，不得用其他群体兜底。
            if samples_good:
                avg_ct_good: float | None = _mean(samples_good)
                p95_ct_good: float | None = _percentile(samples_good, 95.0)
            else:
                avg_ct_good = None
                p95_ct_good = None
            if samples_scrap:
                avg_ct_scrap: float | None = _mean(samples_scrap)
                p95_ct_scrap: float | None = _percentile(samples_scrap, 95.0)
            else:
                avg_ct_scrap = None
                p95_ct_scrap = None
            agg_boundaries[name] = FlowBoundarySimStatsOut(
                boundary=name,
                wip_buffer_avg=wip_buf,
                wip_in_process_avg=wip_proc,
                wip_total_avg=wip_total,
                wip_window_start=sum(r.wip_window_start for r in rows_b) / n_rep,
                wip_window_end=sum(r.wip_window_end for r in rows_b) / n_rep,
                entries_count=entries_mean,
                exits_count=exits_mean,
                scrap_out_count=scrap_mean,
                throughput_per_day=tp_day,
                scrap_out_per_day=scrap_day,
                outflow_per_day=outflow_day,
                avg_ct_days=avg_ct,
                p50_ct_days=p50_ct,
                p95_ct_days=p95_ct,
                avg_ct_good_days=avg_ct_good,
                p95_ct_good_days=p95_ct_good,
                avg_ct_scrap_days=avg_ct_scrap,
                p95_ct_scrap_days=p95_ct_scrap,
                ct_sample_count=len(samples_all),
                ct_sample_good_count=len(samples_good),
                ct_sample_scrap_count=len(samples_scrap),
                ct_sample_coverage=coverage,
                window_days=measure_days_outer,
                lead_time_basis=b_basis,
                start_node_id=rows_b[0].start_node_id,
                end_node_id=rows_b[0].end_node_id,
                included_node_ids=rows_b[0].included_node_ids,
            )
    lead_time_basis = "observed" if all_lt_samples else "inferred_littles_law"
    bn_static_proc = next(
        (p for p in agg_procs if p.node_id == static_kpis.bottleneck_node_id),
        bn,
    )
    bn_daily_out = (bn_static_proc.completed_units / measure_days_outer) if bn_static_proc else avg_tp
    init_wip_days = static_kpis.total_wip_units / max(demand, 1e-6)
    warmup_warn: str | None = None
    if init_wip_days > config.warmup_days + 0.5 and (
        avg_tp > bn_daily_out * 1.03 or avg_tp > demand * 1.03
    ):
        warmup_warn = (
            f"当前期初库存约合 {init_wip_days:.1f} 天需求，高于预热期 {config.warmup_days:.1f} 天；"
            f"末道日均完工（{avg_tp:.1f} 件/天）含期初在制品消化，建议将预热期设为 ≥ {math.ceil(init_wip_days)} 天以观察稳态产出。"
        )

    conwip_on = config.wip_cap_mode == "conwip" and bool(config.wip_cap_units)

    return SimulationResultOut(
        avg_daily_throughput=round(avg_tp, 1),
        target_daily_demand=round(demand, 1),
        service_level_pct=round(avg_service, 2),
        total_completed_units=round(sum(all_completed) / n_rep, 1),
        total_scrap_units=round(sum(all_scrap) / n_rep, 1),
        avg_lead_time_days=round(avg_lt, 3),
        p50_lead_time_days=round(p50_lt, 3),
        p95_lead_time_days=round(p95_lt, 3),
        avg_wip_units=round(avg_wip, 1),
        max_wip_units=round(max_wip, 1),
        sim_bottleneck_node_id=bn.node_id if bn else None,
        sim_bottleneck_label=bn.label if bn else None,
        sim_bottleneck_util_pct=round(bn.utilization_pct, 2) if bn else 0.0,
        static_lead_time_days=static_kpis.total_lead_time_days,
        static_daily_capacity=static_kpis.theoretical_daily_capacity,
        static_capacity_basis=static_kpis.capacity_basis,
        static_unconstrained_daily_capacity=static_kpis.unconstrained_daily_capacity,
        warmup_days=config.warmup_days,
        sim_days=config.sim_days,
        replications=config.replications,
        daily_working_sec=avail_sec,
        process_metrics=agg_procs,
        buffer_metrics=agg_bufs,
        wip_series=agg_wip_series,
        replication_summaries=rep_summaries,
        daily_series=agg_daily,
        on_time_delivery_pct=round(otd_pct, 2),
        on_time_delivery_basis=otd_basis,
        pps_disposition_hours=round(pps_hours, 2),
        formula_deviations=des_deviations,
        product_metrics=agg_product_metrics,
        bottleneck_daily_output=round(bn_daily_out, 1),
        customer_daily_shipments=round(cust_daily_ship, 1),
        warmup_warning=warmup_warn,
        backorder_mode="backorder" if config.enable_backorder else "lost_sales",
        final_delivery_rate_pct=round(final_delivery_rate, 2),
        final_delivery_rate_cohort_pct=(
            None if final_delivery_rate_cohort is None else round(final_delivery_rate_cohort, 2)
        ),
        backorder_grace_days=max(0.0, float(backorder_grace_days)),
        backorder_created_units=round(agg_bo_created / n_rep, 1),
        backorder_end_units=round(agg_bo_end / n_rep, 1),
        backorder_peak_units=round(agg_bo_peak / n_rep, 1),
        backorder_avg_units=round(agg_bo_avg / n_rep, 1),
        backorder_fulfilled_units=round(agg_bo_fulfilled / n_rep, 1),
        # 整改 A2（P1-01）：未舍入整数合计，扫描层按原值判定完成率门槛，避免均值舍入翻转结论
        backorder_created_total=int(agg_bo_created),
        backorder_fulfilled_total=int(agg_bo_fulfilled),
        backorder_cohort_demand_total=int(agg_cohort_demand),
        backorder_cohort_delivered_total=int(agg_cohort_delivered),
        # Batch B 复审补丁：交付类目标的未舍入整数合计（跨复制），扫描层按原值比较
        # 即时满足率（fulfilled ÷ demand）与按期率（on_time ÷ demand），避免展示舍入翻转阈值结论
        demand_events_total=int(agg_total_demand),
        fulfilled_demand_total=int(agg_fulfilled),
        on_time_events_total=int(agg_on_time),
        # 整改 A4（P0-02）：成品缓冲窗口期初 / 期末总件数与净消耗（跨复制均值）
        fg_wip_window_start=fg_wip_start_mean,
        fg_wip_window_end=fg_wip_end_mean,
        fg_net_drawdown_units=fg_net_drawdown,
        backorder_avg_delay_days=round(_mean(agg_bo_delays), 3),
        backorder_p95_delay_days=round(_percentile(agg_bo_delays, 95.0), 3),
        # 口径常量取自 backend.schemas.FLOW_BASIS_CURRENT（与诊断层共用同一处定义）：
        # V1.1.1 审核整改后统计语义变化（缓冲到缓冲出界、无样本分位数置空、报废件独立 CT、
        # BOM 独立子段零件单位），旧口径结果一律按 legacy 隔离。
        flow_metrics_basis=FLOW_BASIS_CURRENT,
        lead_time_basis=lead_time_basis,
        system_avg_wip_units=round(avg_wip + in_process_avg_units, 2),
        in_process_avg_wip_units=round(in_process_avg_units, 2),
        flow_boundaries=agg_boundaries,
        # V1.3 T3.1：CONWIP 受控投料回执（未开启时 mode 为 "none"，其余为 None）
        wip_cap_mode="conwip" if conwip_on else "none",
        wip_cap_units=float(config.wip_cap_units) if conwip_on else None,
        conwip_active_max_units=(
            round(max((c.active_max for c in all_conwip), default=0.0), 3) if conwip_on else None
        ),
        conwip_blocked_starts=(
            round(sum(c.blocked_starts for c in all_conwip) / n_rep, 1) if conwip_on else None
        ),
        conwip_trimmed_units=(
            round(sum(c.trimmed_units for c in all_conwip) / n_rep, 1) if conwip_on else None
        ),
    )


def _detect_des_formula_deviations(
    agg_procs: list[ProcessSimMetricOut],
    avg_tp: float,
    static_daily_cap: float,
    avg_lt: float,
    p95_lt: float,
    static_lt: float,
) -> list[FormulaDeviationNoticeOut]:
    """根据 DES 仿真实际观测到的阻塞、长尾波动与换型耗时占比生成实证偏差提示。"""
    notices: list[FormulaDeviationNoticeOut] = []

    blocked_procs = [p for p in agg_procs if p.blocked_pct >= 12.0]
    if blocked_procs:
        worst_b = max(blocked_procs, key=lambda x: x.blocked_pct)
        cap_gap_pct = (
            max(0.0, (static_daily_cap - avg_tp) / static_daily_cap * 100.0)
            if static_daily_cap > 0
            else 0.0
        )
        notices.append(
            FormulaDeviationNoticeOut(
                code="des_severe_blocking",
                severity="high" if worst_b.blocked_pct >= 25.0 else "warning",
                title="DES 实测存在严重下游阻塞传播",
                estimated_bias_range=f"仿真日均产出 ({avg_tp:.0f} 件) 较设备理论总产能 ({static_daily_cap:.0f} 件) 折损约 {cap_gap_pct:.1f}%",
                trigger_reason=f"工序「{worst_b.label}」实测阻塞占比达 {worst_b.blocked_pct:.1f}%",
                recommendation="优先扩大下游受阻缓冲容量，或提升下游慢速工位能力以打通流阻。",
            )
        )

    lt_diff_pct = (
        abs(avg_lt - static_lt) / static_lt * 100.0
        if static_lt > 0 and avg_lt > 0
        else 0.0
    )
    long_tail = avg_lt > 0 and p95_lt >= max(avg_lt * 1.6, avg_lt + 0.5)
    if long_tail or lt_diff_pct >= 25.0:
        notices.append(
            FormulaDeviationNoticeOut(
                code="des_non_steady_state",
                severity="high" if (long_tail and lt_diff_pct >= 40.0) else "warning",
                title="DES 实测处于强非稳态或长尾排队波动",
                estimated_bias_range=f"静态前置期 {static_lt:.2f} 天 vs 仿真均值 {avg_lt:.2f} 天 / P95 {p95_lt:.2f} 天（偏差 {lt_diff_pct:.0f}%）",
                trigger_reason="P95 前置期显著拉长或静态利特尔法则与动态排队结果偏离 >= 25%",
                recommendation="对外部客户交期承诺应参考仿真 P95 水平，并排查瓶颈饱和与设备故障拖尾。",
            )
        )

    co_procs = [p for p in agg_procs if p.changeover_pct >= 15.0]
    if co_procs:
        worst_co = max(co_procs, key=lambda x: x.changeover_pct)
        notices.append(
            FormulaDeviationNoticeOut(
                code="des_high_changeover",
                severity="warning",
                title="DES 实测高频换型占用大量有效工时",
                estimated_bias_range=f"换型工时实占 {worst_co.changeover_pct:.1f}%，批次固定均摊公式低估切换排队损耗",
                trigger_reason=f"工序「{worst_co.label}」仿真换型时间占比高达 {worst_co.changeover_pct:.1f}%",
                recommendation="建议优化批量与换型顺序或推进 SMED 快速换模。",
            )
        )

    return notices
