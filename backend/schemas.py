"""Pydantic v2 数据结构与 API 请求/响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

NodeType = Literal[
    "supplier",
    "customer",
    "process",
    "assembly_process",
    "lead_process",
    "inventory",
    "supermarket",
    "fifo_lane",
    "control",
    "transport_node",
    "internal_transport",
    "heijunka",
    "kaizen",
    "comment",
    "worker_pool",
]
FlowKind = Literal["push", "pull", "fifo", "transport", "info_electronic", "info_manual"]


def _reject_bool_for_int(value: object, field_name: str) -> object:
    """整数字段的前置校验（整改 B4 / P1-09）：布尔值不得当作整数。

    ``True`` / ``False`` 不能当复制次数、随机种子或任何上限；其余输入交给 Pydantic 常规校验。
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_name} 必须是整数，不能传入布尔值")
    return value


def _strict_int(value: object, field_name: str) -> object:
    """扫描上限类整数字段的前置校验（整改 B4 / P1-09）：只接受 JSON 整数。

    显式拒绝布尔值、字符串与小数（含 ``3.0``），不做任何隐式转换——与
    ``normalize_wip_sweep_points`` 的「不截断、不强制转换」口径一致。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} 必须是整数（不接受布尔值、字符串或小数）")
    return value


class Position(BaseModel):
    x: float = 0.0
    y: float = 0.0


class VsmNode(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    type: NodeType
    position: Position = Field(default_factory=Position)
    data: dict[str, Any] = Field(default_factory=dict)


class VsmEdge(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    source: str
    target: str
    sourceHandle: str | None = None
    targetHandle: str | None = None
    type: str = "vsmEdge"
    data: dict[str, Any] = Field(default_factory=dict)


class VsmGraph(BaseModel):
    model_config = ConfigDict(extra="allow")

    nodes: list[VsmNode] = Field(default_factory=list)
    edges: list[VsmEdge] = Field(default_factory=list)


# ---------- Project & Product ----------


class ProductCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    sku_code: str = ""
    daily_demand: float = Field(default=100.0, gt=0)
    mix_ratio: float = Field(default=1.0, gt=0, le=1.0)


class ProductUpdate(BaseModel):
    """产品族编辑（#35）：未提供的字段保持不变。"""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    sku_code: str | None = None
    daily_demand: float | None = Field(default=None, gt=0)
    mix_ratio: float | None = Field(default=None, gt=0, le=1.0)


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    sku_code: str
    daily_demand: float
    mix_ratio: float


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    customer_demand_per_day: float = Field(default=400.0, gt=0)
    available_time_sec_per_day: float = Field(default=28800.0, gt=0)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    customer_demand_per_day: float | None = Field(default=None, gt=0)
    available_time_sec_per_day: float | None = Field(default=None, gt=0)
    # #34：为 True 时把新的项目默认日有效工时同步到该项目下所有已有方案
    sync_alternatives: bool = False


class ProjectDuplicateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)


class AlternativeSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    description: str
    is_main: bool
    sort_index: int
    customer_demand_per_day: float
    available_time_sec_per_day: float
    updated_at: datetime


class ShiftWindow(BaseModel):
    start_hour: float = Field(ge=0.0, lt=24.0)
    end_hour: float = Field(ge=0.0, le=24.0)
    pause_minutes: float = Field(default=0.0, ge=0.0, lt=720.0)


class ShiftCalendarCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    workdays_per_week: int = Field(default=5, ge=1, le=7)
    active_days: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5])
    shifts: list[ShiftWindow] = Field(default_factory=lambda: [ShiftWindow(start_hour=8.0, end_hour=16.0)])


class ShiftCalendarUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    workdays_per_week: int | None = Field(default=None, ge=1, le=7)
    active_days: list[int] | None = None
    shifts: list[ShiftWindow] | None = None


class ShiftCalendarOut(BaseModel):
    id: str
    project_id: str
    name: str
    workdays_per_week: int
    active_days: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5])
    shifts: list[ShiftWindow]
    daily_working_sec: float


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    customer_demand_per_day: float
    available_time_sec_per_day: float
    created_at: datetime
    updated_at: datetime
    alternatives: list[AlternativeSummaryOut] = Field(default_factory=list)
    products: list[ProductOut] = Field(default_factory=list)
    shift_calendars: list[ShiftCalendarOut] = Field(default_factory=list)


# ---------- Alternative ----------


class AlternativeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    is_main: bool = False
    customer_demand_per_day: float | None = Field(default=None, gt=0)
    available_time_sec_per_day: float | None = Field(default=None, gt=0)
    graph: VsmGraph = Field(default_factory=VsmGraph)


class AlternativeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    is_main: bool | None = None
    customer_demand_per_day: float | None = Field(default=None, gt=0)
    available_time_sec_per_day: float | None = Field(default=None, gt=0)
    graph: VsmGraph | None = None


class AlternativeCloneRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""


class AlternativeOut(BaseModel):
    id: str
    project_id: str
    name: str
    description: str
    is_main: bool
    sort_index: int
    customer_demand_per_day: float
    available_time_sec_per_day: float
    graph: VsmGraph
    updated_at: datetime


# ---------- KPI & Comparison ----------

DataSourceKind = Literal["system_export", "stopwatch", "estimate"]


class DataSourceSummaryOut(BaseModel):
    system_export_count: int = 0
    stopwatch_count: int = 0
    estimate_count: int = 0
    unset_count: int = 0
    total_nodes: int = 0
    estimate_ratio_pct: float = 0.0


class FormulaDeviationNoticeOut(BaseModel):
    code: str
    severity: Literal["info", "warning", "high"]
    title: str
    estimated_bias_range: str
    trigger_reason: str
    recommendation: str


class ProcessMetricOut(BaseModel):
    node_id: str
    label: str
    cycle_time_sec: float
    changeover_time_sec: float
    batch_size: float
    machines: int
    operators: int
    uptime_pct: float
    yield_pct: float
    net_process_sec: float
    changeover_per_unit_sec: float
    loss_sec: float
    effective_cycle_sec: float
    load_ratio_pct: float
    exceeds_takt: bool
    oee_pct: float
    daily_capacity: float
    epei_days: float = 0.0
    is_value_adding: bool = True
    node_takt_time_sec: float = 0.0
    bom_multiplier: float = 1.0
    process_kind: str = "process"
    product_ct_breakdown: dict[str, float] = Field(default_factory=dict)
    data_source: str = "unset"
    data_source_note: str = ""
    accepted_products: list[str] = Field(default_factory=list)
    routed_daily_demand: float = 0.0
    foreign_load_pct: float = 0.0
    foreign_equiv_sec_per_unit: float = 0.0
    foreign_occupied_min_per_day: float = 0.0
    va_time_sec: float = 0.0


class ValidationWarningOut(BaseModel):
    severity: Literal["warning", "error"]
    node_id: str | None = None
    code: str
    message: str


class ProductCapacityOut(BaseModel):
    """按当前需求结构下各品种的可交付量、满足率与缺口（件/天）。"""

    product_name: str
    daily_demand: float
    attainable: float
    gap: float
    restricted: bool = False
    # 需求满足率（%）：可交付量 / 日需求
    fill_rate_pct: float = 100.0
    # 卡住该品种的瓶颈节点标签（按瓶颈分组同比例削减时给出）
    binding_labels: list[str] = Field(default_factory=list)
    # 补充说明（如"无可行路径"）
    note: str = ""


class CapacityConstraintOut(BaseModel):
    """可交付量计算中的瓶颈约束：某节点产能把一组品种压到了同一满足率。"""

    node_id: str
    label: str
    node_type: str
    # 节点自身单位的日产能与满载需求下需要承担的日流量
    capacity_per_day: float
    required_per_day: float
    utilization_pct: float
    # 被该约束同时卡住的品种，以及它们被压到的满足率（%）
    products: list[str] = Field(default_factory=list)
    fill_rate_pct: float = 100.0


class TimelineSegmentOut(BaseModel):
    id: str
    label: str
    kind: Literal["va", "nva"]
    node_type: str
    duration_sec: float
    duration_days: float
    quantity: float | None = None


class StreamTimelineOut(BaseModel):
    stream_id: str
    label: str
    source_node_id: str
    source_label: str
    target_node_id: str
    target_label: str
    is_critical: bool = False
    total_va_sec: float
    total_nva_sec: float
    total_lead_time_sec: float
    total_lead_time_days: float
    va_ratio_pct: float
    static_flow_grade: float
    segments: list[TimelineSegmentOut] = Field(default_factory=list)


class ProductTimelineOut(BaseModel):
    product_name: str
    daily_demand: float
    total_va_sec: float
    total_nva_sec: float
    total_lead_time_days: float
    va_ratio_pct: float
    static_flow_grade: float
    segments: list[TimelineSegmentOut] = Field(default_factory=list)


class WorkerPoolMetricOut(BaseModel):
    pool_id: str
    label: str
    headcount: int
    allocated_pct: float
    required_headcount: float
    overloaded: bool
    assigned_processes: list[str] = Field(default_factory=list)


class VsmKpiOut(BaseModel):
    takt_time_sec: float
    customer_demand_per_day: float
    available_time_sec_per_day: float
    # #32：顶层客户节拍实际采用的日有效工时与来源。客户节点绑定班次日历时优先该日历；
    # 口径标识：alternative_default（方案默认）/ customer_calendar（单一客户日历）/
    # customer_calendar_weighted（多客户按日需求加权）/ customer_calendar_min（多客户取最小）
    takt_available_sec_per_day: float | None = None
    takt_basis: str | None = None
    total_va_sec: float
    total_nva_sec: float
    total_lead_time_sec: float
    total_lead_time_days: float
    va_ratio_pct: float
    total_wip_units: float
    total_operators: int
    process_count: int
    inventory_count: int
    bottleneck_node_id: str | None
    bottleneck_label: str | None
    bottleneck_effective_ct_sec: float
    line_balance_efficiency_pct: float
    theoretical_daily_capacity: float
    takt_attainment_pct: float
    # 主指标口径：demand_constrained（按当前需求结构的可交付量，P0-5 起为默认口径）/
    # network_max_flow、mix_constrained、min_fallback（旧结果遗留口径）/ unavailable
    capacity_basis: str = "network_max_flow"
    # 不限品种的设备理论总产能（件/天），仅供诊断参考，不用于交付决策
    unconstrained_daily_capacity: float = 0.0
    product_capacity: list[ProductCapacityOut] = Field(default_factory=list)
    # 可交付量计算中的瓶颈约束（节点 × 被卡住的品种）
    bottleneck_constraints: list[CapacityConstraintOut] = Field(default_factory=list)
    static_flow_grade: float = 0.0
    measurement_range_label: str | None = None
    process_metrics: list[ProcessMetricOut]
    timeline_segments: list[TimelineSegmentOut]
    stream_timelines: list[StreamTimelineOut] = Field(default_factory=list)
    warnings: list[ValidationWarningOut] = Field(default_factory=list)
    product_timelines: list[ProductTimelineOut] = Field(default_factory=list)
    worker_pool_metrics: list[WorkerPoolMetricOut] = Field(default_factory=list)
    data_source_summary: DataSourceSummaryOut | None = None
    formula_deviations: list[FormulaDeviationNoticeOut] = Field(default_factory=list)


class KpiCalculateRequest(BaseModel):
    customer_demand_per_day: float = Field(gt=0)
    available_time_sec_per_day: float = Field(gt=0)
    graph: VsmGraph
    shift_calendars: dict[str, float] | None = None
    products: list[ProductOut] | None = None


class AlternativeCompareItem(BaseModel):
    alternative_id: str
    name: str
    is_main: bool
    kpis: VsmKpiOut
    delta_lead_time_days: float
    lead_time_reduction_pct: float
    delta_va_ratio_pct: float
    delta_wip_units: float
    wip_reduction_pct: float
    delta_bottleneck_ct_sec: float
    delta_capacity_per_day: float
    delta_operators: int


class CompareRequest(BaseModel):
    alternative_ids: list[str] | None = None
    baseline_id: str | None = None


class CompareResponse(BaseModel):
    project_id: str
    baseline_id: str
    baseline_name: str
    items: list[AlternativeCompareItem]


# ---------- Phase 2: Discrete Event Simulation ----------


class SimulationConfigIn(BaseModel):
    sim_days: float = Field(default=20.0, ge=1.0, le=90.0)
    warmup_days: float = Field(default=3.0, ge=0.0, le=30.0)
    replications: int = Field(default=5, ge=1, le=30)
    base_seed: int = Field(default=42, ge=0, le=1_000_000)
    ct_cv: float = Field(default=0.1, ge=0.0, le=0.5)
    mttr_min: float = Field(default=20.0, ge=1.0, le=480.0)
    enable_breakdowns: bool = True
    enable_rework: bool = False
    # P2 欠交生命周期：缺货需求入队、成品到货优先补交；关闭即回到「缺货即丢单」模型
    enable_backorder: bool = True
    shift_calendar_id: str | None = None
    # V1.3 T3.1：CONWIP 受控投料。默认 "none"（与 V1.2 逐位一致）；
    # "conwip" 时对「制造边界」入口放行做通行卡门控，wip_cap_units 为边界内在制品上限（边界计量单位）。
    wip_cap_mode: Literal["none", "conwip"] = "none"
    wip_cap_units: float | None = Field(default=None, gt=0.0, le=1_000_000.0)

    @field_validator("replications", "base_seed", mode="before")
    @classmethod
    def _reject_bool_ints(cls, value: object, info: ValidationInfo) -> object:
        """整改 B4（P1-09）：布尔值不得混入整数字段（REST / MCP / 扫描共用同一入口模型）。"""
        return _reject_bool_for_int(value, info.field_name)

    @model_validator(mode="after")
    def _require_cap_units_for_conwip(self) -> "SimulationConfigIn":
        """V1.3 T3.1 复审整改：启用 CONWIP 必须给出正数上限，禁止静默退化为关闭。

        关闭态（"none"）不要求上限；携带上限也不报错，由引擎按关闭处理。
        """
        if self.wip_cap_mode == "conwip" and self.wip_cap_units is None:
            raise ValueError(
                "启用 CONWIP 受控投料（wip_cap_mode='conwip'）时必须提供 wip_cap_units"
                "（制造边界内在制品上限，正数）"
            )
        return self

    @model_validator(mode="after")
    def _require_warmup_before_sim_end(self) -> "SimulationConfigIn":
        """整改 A3（P1-03）：预热期必须严格短于总仿真期。

        引擎不再把 ``warmup_days`` 静默截断到 ``sim_days * 0.8``（那会把统计窗口悄悄拉长到
        预热期内，窗口天数与合格产出数对不上）。此处是唯一入口校验；绕过 Pydantic 的调用方
        由 ``backend/sim_engine.py`` 显式抛 ``ValueError``。
        """
        if self.warmup_days >= self.sim_days:
            raise ValueError("预热天数必须小于总仿真天数")
        return self


# ---------- 工厂物理学（Factory Physics）V1.1：统一计量边界 ----------

FlowBoundaryKind = Literal["manufacturing", "delivery", "custom_range"]


class FlowBoundarySimStatsOut(BaseModel):
    """单个测量边界内的同口径 DES 统计（V1.1 新增，V1.1.1 口径修正）。

    WIP 口径：边界内缓冲队列 + 在机件时间平均；统计窗口为半开区间 [warmup, sim_days)，
    结束时刻的事件不计入。制造 / 交付边界的件数折算为成品等价件（BOM 配比）；
    自定义子段内部无合流且内部 BOM 配比均为 1 时，统一使用该子段的实际零件单位。
    计算层保留原始精度，展示层负责格式化。
    """

    boundary: FlowBoundaryKind
    # 缓冲队列时间平均（成品等价件）
    wip_buffer_avg: float = 0.0
    # 在机件时间平均（成品等价件）
    wip_in_process_avg: float = 0.0
    wip_total_avg: float = 0.0
    # 统计窗口起止时刻的 WIP 快照，用于非稳态判断与流量守恒
    wip_window_start: float = 0.0
    wip_window_end: float = 0.0
    # 统计窗口长度（天）
    window_days: float = 0.0
    entries_count: float = 0.0
    # 合格离界件数
    exits_count: float = 0.0
    # 报废流出件数（物理件）
    scrap_out_count: float = 0.0
    # 合格品吞吐（件/天）
    throughput_per_day: float = 0.0
    # 报废流出速率（件/天）
    scrap_out_per_day: float = 0.0
    # 全部离界速率 = 合格 + 报废（件/天）
    outflow_per_day: float = 0.0
    # 全部离界件（合格 + 报废）的流动时间分布（天）；仅对有明确进入时间戳的离界件统计。
    # 无样本时平均 CT 可由利特尔反推（lead_time_basis = inferred_littles_law），分位数一律为 None。
    avg_ct_days: float | None = None
    p50_ct_days: float | None = None
    p95_ct_days: float | None = None
    # 合格离界件的流动时间（天），主界面「实际流动时间」采用；无样本时为 None（不得用全部离界件兜底）
    avg_ct_good_days: float | None = None
    p95_ct_good_days: float | None = None
    # 报废离界件的流动时间（天）；无样本时为 None
    avg_ct_scrap_days: float | None = None
    p95_ct_scrap_days: float | None = None
    ct_sample_count: int = 0
    ct_sample_good_count: int = 0
    ct_sample_scrap_count: int = 0
    # 流动时间样本覆盖率 = 有进入时间戳的离界件 / 全部离界件（0~1）
    ct_sample_coverage: float = 0.0
    lead_time_basis: Literal["observed", "inferred_littles_law", "no_output"] = "observed"
    # 边界身份：度量起点 / 终点节点 ID 与边界内包含的节点 ID（制造 / 交付边界起止为空）
    start_node_id: str | None = None
    end_node_id: str | None = None
    included_node_ids: list[str] = Field(default_factory=list)


class ProcessSimMetricOut(BaseModel):
    node_id: str
    label: str
    completed_units: float
    scrap_units: float
    rework_units: float
    working_pct: float
    changeover_pct: float
    breakdown_pct: float
    blocked_pct: float
    starved_pct: float
    utilization_pct: float
    avg_cycle_sec: float
    foreign_working_pct: float = 0.0
    foreign_completed_units: float = 0.0
    # V1.1：该工序在机件时间平均（件，不含外协件；统计窗口 = [warmup, sim_days]）
    avg_in_process_wip: float | None = None
    # V1.2 T2.2：DES 在线 Welford 实测变异系数（样本标准差 / 均值），仅统计 warmup 之后的样本，
    # 样本数 < 5 时为 None；多次仿真取各次有效值的均值
    # sim_cv_a：工件到达本工序入缓冲（或按需直接开工）的时间间隔
    # sim_cv_e：单件在机有效耗时（上料开工到完工，含故障中断与换型）
    # sim_cv_d：完工离去时间间隔
    sim_cv_a: float | None = None
    # V1.2 复审 P2-3：按批次到达波动（同一时刻到达的件归为一批，批内不产生零间隔）与平均批大小，
    # 供按批到货时对照按件 sim_cv_a（后者会被批内零间隔放大）；排队估算仍使用按件 CV_a
    sim_cv_a_batch: float | None = None
    sim_batch_size_mean: float | None = None
    sim_cv_e: float | None = None
    sim_cv_d: float | None = None


class BufferSimMetricOut(BaseModel):
    node_id: str
    label: str
    node_type: str
    avg_wip: float
    max_wip: float
    end_wip: float
    avg_wait_days: float
    kanban_triggers: float


class WipTimePointOut(BaseModel):
    day: float
    total_wip: float
    cumulative_output: float
    buffers: dict[str, float] = Field(default_factory=dict)


class ReplicationSummaryOut(BaseModel):
    seed: int
    daily_throughput: float
    avg_lead_time_days: float
    p95_lead_time_days: float
    avg_wip: float
    service_level_pct: float
    # 整改 A1（P0-01）：单次复制的制造边界口径（未舍入），扫描与诊断共用同一份数据。
    # 全部为可选字段，历史 JSON 缺失时保持 None / 0，不影响既有消费者。
    mfg_throughput_per_day: float | None = None
    # 合格离界件观测均值；无合格观测样本时回退全部观测样本均值；仍无样本为 None
    mfg_avg_ct_days: float | None = None
    # 观测样本 P95（优先合格样本）；无观测样本（含停滞）时为 None
    mfg_p95_ct_days: float | None = None
    mfg_ct_sample_count: int = 0
    mfg_lead_time_basis: Literal["observed", "inferred_littles_law", "no_output"] | None = None


class DailySimPointOut(BaseModel):
    day: int
    output_units: float
    stockout_units: float
    avg_wip: float
    # P2：当日末欠交件数；历史结果（无欠交模型）缺失该字段时为 None
    backorder_units: float | None = None


class ProductSimMetricOut(BaseModel):
    product_name: str
    target_daily_demand: float
    avg_daily_throughput: float
    total_completed_units: float
    avg_lead_time_days: float
    p95_lead_time_days: float
    service_level_pct: float
    on_time_delivery_pct: float
    # P2：最终交付率（按期 + 补交）/ 期末欠交；历史结果缺失时为 None
    final_delivery_rate_pct: float | None = None
    backorder_end_units: float | None = None


# 流动统计口径标识：引擎输出（backend/sim_engine.py）与诊断层（backend/factory_physics.py）共用
# 这一处定义，避免两处字面量漂移。只有「计量口径」本身变化时才递增 —— 统计窗口、离界计量点、
# 无样本分位数置空、报废件独立 CT、BOM 独立子段零件单位（V1.1.1 审核整改即属此类）；
# 诊断层据此判定历史结果是否当前口径，不相等即按 legacy 隔离（不参与守恒与利特尔检验）。
# 与 backend/sim_cache.py 的 SIM_ENGINE_VERSION 是两个独立概念，编号不要求同步：
# 引擎调度 / 在线统计等实现语义变化只递增 SIM_ENGINE_VERSION（让旧缓存失效），本标识保持不变。
FLOW_BASIS_CURRENT = "v1.1.2_local_units_conservation"


class SimulationResultOut(BaseModel):
    avg_daily_throughput: float
    target_daily_demand: float
    service_level_pct: float
    total_completed_units: float
    total_scrap_units: float
    avg_lead_time_days: float
    p50_lead_time_days: float
    p95_lead_time_days: float
    avg_wip_units: float
    max_wip_units: float
    sim_bottleneck_node_id: str | None
    sim_bottleneck_label: str | None
    sim_bottleneck_util_pct: float
    static_lead_time_days: float
    static_daily_capacity: float
    static_capacity_basis: str = "network_max_flow"
    static_unconstrained_daily_capacity: float = 0.0
    warmup_days: float
    sim_days: float
    replications: int
    daily_working_sec: float
    process_metrics: list[ProcessSimMetricOut]
    buffer_metrics: list[BufferSimMetricOut]
    wip_series: list[WipTimePointOut]
    replication_summaries: list[ReplicationSummaryOut]
    daily_series: list[DailySimPointOut] = Field(default_factory=list)
    on_time_delivery_pct: float = 100.0
    # 交付达成率口径：lead_time_threshold（按客户前置期阈值）/ fill_rate（即时满足即按期）/ no_demand（统计期无需求）
    on_time_delivery_basis: str = "fill_rate"
    pps_disposition_hours: float = 0.0
    formula_deviations: list[FormulaDeviationNoticeOut] = Field(default_factory=list)
    product_metrics: list[ProductSimMetricOut] = Field(default_factory=list)
    bottleneck_daily_output: float = 0.0
    customer_daily_shipments: float = 0.0
    warmup_warning: str | None = None
    # P2 欠交生命周期：backorder（欠交入队 + 到货优先补交）/ lost_sales（缺货即丢单）/ legacy（历史结果）
    backorder_mode: str = "legacy"
    # 最终交付率 =（按期满足 + 补交）/ 全部需求事件；与「期末欠交率」互补
    final_delivery_rate_pct: float | None = None
    # 补交口径达成率（宽限期队列）：只统计发生时刻 ≤ 统计期末 − backorder_grace_days 的需求事件，
    # 队列内期末未清欠交计入未达成；宽限期为 0 时与 final_delivery_rate_pct 同值
    final_delivery_rate_cohort_pct: float | None = None
    backorder_grace_days: float | None = None
    # 期内欠交发生数（各复制均值）；欠交完成率 = backorder_fulfilled_units ÷ backorder_created_units
    backorder_created_units: float | None = None
    backorder_end_units: float | None = None
    backorder_peak_units: float | None = None
    backorder_avg_units: float | None = None
    backorder_fulfilled_units: float | None = None
    backorder_avg_delay_days: float | None = None
    backorder_p95_delay_days: float | None = None
    # 整改 A2（P1-01）：欠交发生 / 补交完成的未舍入整数合计（跨复制），完成率据此原值判定；
    # 历史结果缺失时为 None（此时扫描层才回退到均值展示字段）
    backorder_created_total: int | None = None
    backorder_fulfilled_total: int | None = None
    # 整改 A2（P1-02）：宽限期队列口径的入样需求数与已交付数（跨复制整数合计）。
    # 入样需求为 0 时 final_delivery_rate_cohort_pct 必须为 None（证据不足），不得记 100%。
    backorder_cohort_demand_total: int | None = None
    backorder_cohort_delivered_total: int | None = None
    # Batch B 复审补丁：交付类目标的未舍入整数合计（跨复制）。扫描层据此按原值比较
    # 即时满足率 / 按期率，避免展示字段的 2 位小数舍入翻转阈值结论；
    # 历史结果缺失时为 None（此时扫描层回退到展示字段）。
    demand_events_total: int | None = None
    fulfilled_demand_total: int | None = None
    on_time_events_total: int | None = None
    # 整改 A4（P0-02）：统计窗口期初 / 期末成品库存与净消耗（跨复制均值，件）。
    # 净消耗 = max(0, 期初 − 期末)；用于识别「靠吃掉期初成品库存暂时达标」的扫描点。
    fg_wip_window_start: float | None = None
    fg_wip_window_end: float | None = None
    fg_net_drawdown_units: float | None = None
    # 整改 A4（P0-02）：窗口内因消耗期初成品库存看似达标，稳态产能不足以长期支撑
    sustained_capacity_warning: bool = False
    # V1.1 工厂物理学：flow_metrics_basis 标记边界统计口径
    # （"v1.1.1_half_open_conservation" / 旧 V1.1 "v1.1_boundary_aligned" / "legacy_buffer_only"）
    flow_metrics_basis: str = "legacy_buffer_only"
    # lead_time_basis 标记 lead time 的来源：observed（有样本实测）/
    # inferred_littles_law（无样本，按利特尔法则由 WIP / 吞吐反推）/ legacy（历史记录）
    lead_time_basis: str = "observed"
    # 全图口径 WIP：缓冲 + 在机（件，原始单位，不做 BOM 折算）；历史结果缺失时为 None
    system_avg_wip_units: float | None = None
    in_process_avg_wip_units: float | None = None
    # V1.1：各测量边界同口径统计
    flow_boundaries: dict[str, FlowBoundarySimStatsOut] = Field(default_factory=dict)
    # V1.3 T3.1：CONWIP 受控投料回执（未开启时 mode 为 "none"，其余为 None）
    wip_cap_mode: str = "none"
    wip_cap_units: float | None = None
    # 边界内在制品（通行卡占用）历史峰值；应始终 ≤ wip_cap_units
    conwip_active_max_units: float | None = None
    # 入口放行被通行卡拦截的次数（各复制均值）
    conwip_blocked_starts: float | None = None
    # t=0 初始边界在制品超限被裁剪的件数（各复制均值）
    conwip_trimmed_units: float | None = None


class SimCompareRequest(BaseModel):
    alternative_ids: list[str] | None = None
    baseline_id: str | None = None
    config: SimulationConfigIn = Field(default_factory=SimulationConfigIn)
    use_latest_saved: bool = True


class SimCompareItem(BaseModel):
    alternative_id: str
    name: str
    is_main: bool
    from_cache: bool
    result: SimulationResultOut
    delta_throughput: float
    delta_service_level_pct: float
    delta_lead_time_days: float
    lead_time_reduction_pct: float
    delta_wip_units: float
    wip_reduction_pct: float


class SimCompareResponse(BaseModel):
    project_id: str
    baseline_id: str
    baseline_name: str
    items: list[SimCompareItem]


class InputSnapshotBrief(BaseModel):
    """输入快照摘要：用于在历史记录上展示"本结果基于何版本输入"。"""

    id: str
    input_hash: str
    graph_hash: str
    node_count: int
    edge_count: int
    product_count: int
    created_at: datetime
    # 当前画布图谱是否已与快照不同（改图后旧结果应被识别为"基于旧输入"）
    graph_changed: bool = False


class InputSnapshotOut(BaseModel):
    """输入快照详情：可复算的全部输入（图谱 / 产品 / 班次 / 需求 / 工时 / 配置）。"""

    id: str
    alternative_id: str
    input_hash: str
    graph_hash: str
    node_count: int
    edge_count: int
    product_count: int
    customer_demand_per_day: float
    available_time_sec_per_day: float
    daily_working_sec_override: float | None = None
    # 运行时使用的配置对象原样转储：仿真为 SimulationConfigIn，韧性为 ResilienceRequest
    config: dict[str, Any] = Field(default_factory=dict)
    products: list[ProductOut] = Field(default_factory=list)
    shift_calendars: dict[str, float] = Field(default_factory=dict)
    graph: VsmGraph
    created_at: datetime
    graph_changed: bool = False


class SimulationRunOut(BaseModel):
    id: str
    alternative_id: str
    status: str
    config: SimulationConfigIn
    result: SimulationResultOut
    created_at: datetime
    snapshot: InputSnapshotBrief | None = None


class SimJobOut(BaseModel):
    job_id: str
    alternative_id: str
    status: Literal["pending", "running", "completed", "cancelled", "failed"]
    completed_reps: int = 0
    total_reps: int = 1
    progress_pct: float = 0.0
    run: SimulationRunOut | None = None
    error: str | None = None


# ---------- V1.3 T3.2：WIP 控投（CONWIP）扫描实验 ----------

# 扫描点硬边界：REST / MCP / 引擎共用的唯一口径（T3.4 复审 N1：提取共享纯校验函数）
WIP_SWEEP_MAX_POINTS = 30
WIP_SWEEP_MAX_UNITS = 1_000_000


def normalize_wip_sweep_points(points: list[int] | None) -> list[int] | None:
    """WIP 扫描点的唯一校验口径（REST / MCP / 引擎共用）：不截断、不强制转换。

    - ``None`` 表示不传扫描点，由引擎按 W_0 倍数自动生成；
    - 空数组 / 超过 ``WIP_SWEEP_MAX_POINTS`` 个 / 非整数 / 越界一律抛 ``ValueError``；
    - 通过校验后去重并升序返回。
    """
    if points is None:
        return None
    if not points:
        raise ValueError("wip_points 不能为空数组；需要自动生成扫描点时请不要传该字段")
    if len(points) > WIP_SWEEP_MAX_POINTS:
        raise ValueError(f"wip_points 最多支持 {WIP_SWEEP_MAX_POINTS} 个扫描点")
    for point in points:
        if type(point) is not int or point < 1 or point > WIP_SWEEP_MAX_UNITS:
            raise ValueError(f"wip_points 的每个扫描点必须是 1 ~ {WIP_SWEEP_MAX_UNITS} 之间的整数")
    return sorted(set(points))


def validate_wip_sweep_sim_config(config: SimulationConfigIn) -> None:
    """扫描实验对仿真配置的唯一前置校验（REST / MCP / 引擎共用）。"""
    if config.wip_cap_mode == "conwip":
        raise ValueError("WIP 扫描会按每个扫描点设置上限，sim_config 请保持 wip_cap_mode='none'")
    if config.warmup_days >= config.sim_days:
        raise ValueError("预热天数必须小于总仿真天数")


def validate_wip_sweep_backorder_target(
    config: SimulationConfigIn,
    target_final_delivery_rate_pct: float | None,
    backorder_grace_days: float,
) -> None:
    """补交口径目标的跨字段前置校验（REST / MCP / 引擎共用）；未启用该目标时一律放行。"""
    if target_final_delivery_rate_pct is None:
        return
    if not config.enable_backorder:
        raise ValueError("启用补交口径目标时 sim_config.enable_backorder 必须为 true（否则不存在补交）")
    window_days = float(config.sim_days) - float(config.warmup_days)
    if backorder_grace_days < 0 or backorder_grace_days >= window_days:
        raise ValueError(f"补交宽限期必须 ≥ 0 且小于统计窗口 {window_days:g} 天（sim_days − warmup_days）")


class WipSweepRequest(BaseModel):
    """WIP 扫描实验请求：按一组 WIP 上限逐点运行多复制 DES 并给出达标推荐区间。"""

    # 目标交付达成率（service_level_pct）
    target_service_level_pct: float = Field(
        default=95.0,
        ge=0.0,
        le=100.0,
        description="目标交付达成率（%），按 service_level_pct（即时满足率，欠交补交不计入）判定是否达标",
    )
    # 可选按期交付率目标（on_time_delivery_pct）；给出时与交付达成率同时满足才算达标
    target_otd_pct: float | None = Field(
        default=None,
        ge=0.0,
        le=100.0,
        description="可选：目标按期交付率（%）；给出时须与交付达成率同时满足才算达标",
    )
    # 可选补交口径目标（宽限期队列口径的最终交付率）；给出时与交付达成率、OTD 目标同时满足才算达标
    target_final_delivery_rate_pct: float | None = Field(
        default=None,
        ge=0.0,
        le=100.0,
        description=(
            "可选：目标补交口径达成率（%），按宽限期队列口径判定（只统计发生时刻 ≤ 统计期末 − "
            "补交宽限期的需求事件，队列内期末未清欠交计入未达成）；给出时须与交付达成率、OTD 目标"
            "同时满足，且 sim_config.enable_backorder 必须为 true"
        ),
    )
    backorder_grace_days: float = Field(
        default=3.0,
        ge=0.0,
        le=90.0,
        description=(
            "补交宽限期（天）：只统计发生时刻 ≤ 统计期末 − 宽限期的需求事件；"
            "仅在给出 target_final_delivery_rate_pct 时生效，须小于统计窗口（sim_days − warmup_days）"
        ),
    )
    min_backorder_clear_rate_pct: float = Field(
        default=80.0,
        ge=0.0,
        le=100.0,
        description=(
            "最低欠交完成率（%）：期内补交完成 ÷ 期内欠交发生；仅在给出 "
            "target_final_delivery_rate_pct 时生效，不达标的扫描点不计入推荐区间"
        ),
    )
    # 留空则按 [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0] × W_0 自动生成去重递增整数点
    wip_points: list[int] | None = Field(
        default=None,
        description=(
            "可选：WIP 上限扫描点（1 ~ 1000000 的整数，最多 30 个，重复点自动去重）；"
            "不传则按 [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0] × W_0 自动生成"
        ),
    )
    # 扫描点的仿真配置（默认 replications=5 / sim_days=20 / warmup_days=3）；
    # wip_cap_mode 必须保持 "none"，每个扫描点由引擎统一设置 conwip 与上限
    sim_config: SimulationConfigIn = Field(
        default_factory=SimulationConfigIn,
        description="各扫描点共用的仿真参数；wip_cap_mode 必须保持 none（每个扫描点由引擎统一设置 conwip 与上限）",
    )

    @field_validator("wip_points", mode="before")
    @classmethod
    def _validate_wip_points(cls, value: object) -> list[int] | None:
        """整改 B4（P1-09）：在 Pydantic 隐式类型转换之前按共享口径校验扫描点。

        ``mode="before"`` 保证 ``[true]`` / ``["3"]`` / ``[3.0]`` / ``[3.5]`` 原样进入
        ``normalize_wip_sweep_points`` 并被显式拒绝，而不是先被转换成 1 / 3 / 3 再通过校验；
        REST（422）、MCP（结构化错误）与引擎直接调用因此得到同一套拒绝口径。
        """
        if value is not None and not isinstance(value, list):
            raise ValueError("wip_points 必须是整数数组（不接受布尔值、字符串或小数）")
        return normalize_wip_sweep_points(value)  # type: ignore[arg-type]


class WipSweepPointOut(BaseModel):
    """单个扫描点（WIP 上限）的统计结果。"""

    wip_cap: int
    # 停滞点：统计期内制造边界既无进入也无合格离界（装配网络支路独占通行卡的固有现象）；
    # 停滞点不计入推荐区间，也不得当作有效产能
    stalled: bool = False
    # 多次复制的均值与 95% 置信区间半宽（t_{0.975, n-1}，n 为复制数）
    # 整改 A1（P0-01 / P2-02）：全部取自制造边界口径；有效样本不足 2 次复制时置信区间为 None
    # （严禁记 0.0），无观测样本（如停滞点）时 CT 均值 / P95 为 None。
    th_mean: float
    th_ci95: float | None = None
    ct_mean_days: float | None = None
    ct_ci95_days: float | None = None
    ct_p95_days: float | None = None
    # CT 均值的来源：observed（有观测样本）/ inferred_littles_law（无样本）/ no_output（无产出）
    ct_lead_time_basis: Literal["observed", "inferred_littles_law", "no_output"] = "observed"
    # 制造边界时间平均在制品（与 W_0 同口径）
    avg_wip_observed: float
    service_level_pct: float
    on_time_delivery_pct: float
    final_delivery_rate_pct: float | None = None
    # 补交口径（宽限期队列）：达成率、欠交发生 / 补交完成 / 期末未清（各复制均值）与欠交完成率
    final_delivery_rate_cohort_pct: float | None = None
    backorder_created_units: float | None = None
    backorder_fulfilled_units: float | None = None
    backorder_end_units: float | None = None
    backorder_clear_rate_pct: float | None = None
    # 欠交未清：启用补交口径目标且欠交完成率低于门槛；不计入推荐区间
    backorder_incomplete: bool = False
    # 整改 A2（P1-02）：宽限期队列入样需求数（各复制均值）；为 0 表示证据不足
    backorder_cohort_demand_units: float | None = None
    # 启用补交目标且入样需求为 0：该点不得进入推荐区间（证据不足）
    backorder_cohort_insufficient: bool = False
    # 整改 A4（P0-02）：成品库存期初 / 期末与净消耗（件），以及稳态产能不足警示
    fg_wip_window_start: float | None = None
    fg_wip_window_end: float | None = None
    fg_net_drawdown_units: float | None = None
    sustained_capacity_warning: bool = False
    bottleneck_label: str | None = None
    bottleneck_util_pct: float = 0.0
    # CONWIP 回执：通行卡占用峰值 / 入口被拦截次数（用于判断上限是否吃紧）
    conwip_active_max_units: float | None = None
    conwip_blocked_starts: float | None = None
    # 整改 C2（R2-02）：后端统一达标结论与未通过原因。meets_targets 与推荐筛选 _meets(idx)
    # 严格共用同一份判定结果（前端直接消费，不再拿舍入后的展示百分数重算）；
    # 历史结果缺字段时为 None，前端回退到本地重算。
    meets_targets: bool | None = None
    # 未通过时的简洁中文原因；展示百分数因四舍五入看似达标而未舍入原值不足时（如 94.996% < 95%），
    # 原因中显式带出 3 位小数原始率与分子 / 分母。通过时为 None。
    reject_reason: str | None = None
    # 整改 C6（R2-06）：CT 观测样本来源——good_only（合格离界样本）/ all_exits_fallback
    # （无合格样本时回退全部离界样本，含报废件，不得当作客户产品流动时间）/ none（无样本）
    ct_sample_scope: Literal["good_only", "all_exits_fallback", "none"] = "none"


class WipSweepRecommendationOut(BaseModel):
    target_achievable: bool
    wip_cap_low: int | None = None
    wip_cap_high: int | None = None
    # 不可达标时必须给出原因（严禁胡乱推荐数字）
    reason: str | None = None
    target_service_level_pct: float
    target_otd_pct: float | None = None
    # 补交口径目标及其口径参数（未启用时均为 None）
    target_final_delivery_rate_pct: float | None = None
    backorder_grace_days: float | None = None
    min_backorder_clear_rate_pct: float | None = None


class WipSweepResultOut(BaseModel):
    boundary: FlowBoundaryKind = "manufacturing"
    w0_units: float
    rb_per_day: float
    points: list[WipSweepPointOut] = Field(default_factory=list)
    recommendation: WipSweepRecommendationOut
    # 瓶颈迁移摘要（上限变化导致瓶颈节点改变时逐条列出）
    bottleneck_shifts: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class WipSweepJobOut(BaseModel):
    job_id: str
    alternative_id: str
    status: Literal["pending", "running", "completed", "cancelled", "failed"]
    completed_runs: int = 0
    total_runs: int = 0
    progress_pct: float = 0.0
    result: WipSweepResultOut | None = None
    error: str | None = None


class WipSweepApplyRequest(BaseModel):
    """基于扫描推荐上限一键克隆未来状态方案。"""

    name: str = Field(min_length=1, max_length=200)
    recommended_wip_cap: int = Field(ge=1, le=1_000_000)
    description: str = ""

    @field_validator("recommended_wip_cap", mode="before")
    @classmethod
    def _strict_recommended_wip_cap(cls, value: object) -> object:
        """整改 B4（P1-09）：一键建方案的推荐上限同样只接受整数（拒绝布尔 / 字符串 / 小数）。"""
        return _strict_int(value, "recommended_wip_cap")


# ---------- Phase 3: VSM 4.0 Information Flow Diagram ----------


Vsm4Frequency = Literal["n", "b", "-", "a", "h", "d", "w"]
Vsm4RecordingType = Literal["n", "m", "s", "a", "d"]


class Vsm4LaneGroup(BaseModel):
    id: str
    name: str
    color: str = "#cbd5e1"
    line_style: Literal["solid", "dashed"] = "solid"
    connector_shape: Literal["dot", "square", "diamond"] = "dot"


class Vsm4Lane(BaseModel):
    id: str
    group: str
    name: str
    color: str = "#ffffff"
    description: str = ""
    is_analog_waste: bool = False


class Vsm4Attribute(BaseModel):
    key: str
    label: str
    label_en: str = ""
    frequency: Vsm4Frequency = "n"
    recording_type: Vsm4RecordingType = "n"
    actual_value: str = "-"
    hidden: bool = False


class Vsm4Column(BaseModel):
    node_id: str
    label: str
    node_type: str
    operators: int = 0
    shifts: int = 1
    comment: str = ""
    attributes: list[Vsm4Attribute] = Field(default_factory=list)


class Vsm4Link(BaseModel):
    id: str
    node_id: str
    attr_key: str
    lane_id: str
    direction: Literal["input", "output"] = "output"
    style: Literal["solid", "dashed"] = "dashed"
    description: str = ""


class Vsm4DiagramModel(BaseModel):
    lane_groups: list[Vsm4LaneGroup] = Field(default_factory=list)
    lanes: list[Vsm4Lane] = Field(default_factory=list)
    columns: list[Vsm4Column] = Field(default_factory=list)
    links: list[Vsm4Link] = Field(default_factory=list)


class Vsm4SummaryOut(BaseModel):
    digital_maturity_pct: float
    analog_waste_count: int
    analog_waste_pct: float
    total_kpis: int
    recorded_kpis: int
    digital_kpis: int
    manual_kpis: int
    risk_findings: list[str] = Field(default_factory=list)


class Vsm4DiagramOut(BaseModel):
    alternative_id: str
    model: Vsm4DiagramModel
    summary: Vsm4SummaryOut


# ---------- Phase 3: Supply Chain Resilience Analysis ----------


DisruptionType = Literal[
    "supplier_outage",
    "machine_breakdown",
    "demand_surge",
    "transport_delay",
]


class DisruptionSpec(BaseModel):
    disruption_type: DisruptionType = "supplier_outage"
    target_node_id: str = ""
    start_day: float = Field(default=4.0, ge=1.0, le=60.0)
    duration_days: float = Field(default=3.0, ge=0.25, le=30.0)
    severity: float = Field(default=1.0, ge=0.1, le=3.0)


class ResilienceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    disruption: DisruptionSpec
    sim_days: float = Field(default=20.0, ge=5.0, le=90.0)
    warmup_days: float = Field(default=2.0, ge=0.0, le=20.0)
    replications: int = Field(default=3, ge=1, le=20)
    base_seed: int = Field(default=42, ge=0, le=1_000_000)
    shift_calendar_id: str | None = None
    # 仿真内核参数：默认值保持韧性评估既有口径（ct_cv=0.08 / mttr_min=20 / 允许故障 / 不返修）
    ct_cv: float = Field(default=0.08, ge=0.0, le=0.5)
    mttr_min: float = Field(default=20.0, ge=1.0, le=480.0)
    enable_breakdowns: bool = True
    enable_rework: bool = False
    # P2 欠交生命周期：默认开启；关闭即回到「缺货即丢单」，既有韧性数值不变
    enable_backorder: bool = True

    @field_validator("replications", "base_seed", mode="before")
    @classmethod
    def _reject_bool_ints(cls, value: object, info: ValidationInfo) -> object:
        """整改 C4（R2-04）：布尔值不得当作复制次数 / 随机种子（与仿真配置同一口径）。"""
        return _reject_bool_for_int(value, info.field_name)


class ResilienceDayPointOut(BaseModel):
    day: int
    baseline_output: float
    disrupted_output: float
    baseline_wip: float
    disrupted_wip: float
    disrupted_stockouts: float
    # P2：当日末欠交件数；历史结果（无欠交模型）缺失时为 None
    baseline_backorder_units: float | None = None
    disrupted_backorder_units: float | None = None


class ResilienceScoreFactorOut(BaseModel):
    name: str
    weight_pct: float
    raw_metric: str
    sub_score: float
    weighted_score: float
    formula_note: str


class ResilienceResultOut(BaseModel):
    baseline_daily_throughput: float
    disrupted_daily_throughput: float
    baseline_service_level_pct: float
    disrupted_service_level_pct: float
    service_level_drop_pct: float
    baseline_on_time_delivery_pct: float = 100.0
    disrupted_on_time_delivery_pct: float = 100.0
    on_time_delivery_drop_pct: float = 0.0
    on_time_delivery_basis: str = "fill_rate"
    total_lost_units: float
    time_to_survive_days: float
    time_to_recover_days: float
    resilience_score: float
    risk_level: Literal["低风险", "中风险", "高风险"]
    target_node_label: str
    recovery_series: list[ResilienceDayPointOut]
    score_breakdown: list[ResilienceScoreFactorOut] = Field(default_factory=list)
    # 扰动窗口超出仿真期末时被截断的天数（0 表示未截断）
    disruption_clipped_days: float = 0.0
    # P2 欠交生命周期：backorder / lost_sales / legacy（历史结果）
    backorder_mode: str = "legacy"
    baseline_final_delivery_rate_pct: float | None = None
    disrupted_final_delivery_rate_pct: float | None = None
    disrupted_backorder_peak_units: float | None = None
    disrupted_backorder_end_units: float | None = None
    # 扰动开始后欠交首次清零所经过的天数；0 = 全程无欠交；None = 仿真期内未清零
    backorder_clear_day: float | None = None


class ResilienceScenarioOut(BaseModel):
    id: str
    alternative_id: str
    name: str
    disruption: DisruptionSpec
    result: ResilienceResultOut
    snapshot: InputSnapshotBrief | None = None


ResilienceStrategyKind = Literal[
    "none",
    "extra_safety_stock",
    "dual_sourcing",
    "overtime_recovery",
]


class ResilienceStrategySpec(BaseModel):
    kind: ResilienceStrategyKind
    label: str
    param: float = Field(default=1.0, gt=0.0, le=5.0)


def _default_resilience_strategies() -> list[ResilienceStrategySpec]:
    return [
        ResilienceStrategySpec(kind="none", label="无对策（基准受扰）", param=1.0),
        ResilienceStrategySpec(kind="extra_safety_stock", label="安全库存 +50%", param=1.5),
        ResilienceStrategySpec(kind="dual_sourcing", label="双源备援（分担 50%）", param=0.5),
        ResilienceStrategySpec(kind="overtime_recovery", label="临时加班 +25%", param=1.25),
    ]


class ResilienceCompareRequest(BaseModel):
    disruption: DisruptionSpec
    sim_days: float = Field(default=15.0, ge=5.0, le=90.0)
    warmup_days: float = Field(default=2.0, ge=0.0, le=20.0)
    replications: int = Field(default=3, ge=1, le=20)
    base_seed: int = Field(default=42, ge=0, le=1_000_000)
    shift_calendar_id: str | None = None
    ct_cv: float = Field(default=0.08, ge=0.0, le=0.5)
    mttr_min: float = Field(default=20.0, ge=1.0, le=480.0)
    enable_breakdowns: bool = True
    enable_rework: bool = False
    enable_backorder: bool = True
    strategies: list[ResilienceStrategySpec] = Field(default_factory=_default_resilience_strategies)

    @field_validator("replications", "base_seed", mode="before")
    @classmethod
    def _reject_bool_ints(cls, value: object, info: ValidationInfo) -> object:
        """整改 C4（R2-04）：布尔值不得当作复制次数 / 随机种子（与仿真配置同一口径）。"""
        return _reject_bool_for_int(value, info.field_name)


class ResilienceStrategyItemOut(BaseModel):
    strategy_kind: ResilienceStrategyKind
    strategy_label: str
    param: float
    result: ResilienceResultOut
    saved_units_vs_none: float
    score_gain_vs_none: float


class ResilienceCompareResponse(BaseModel):
    alternative_id: str
    disruption: DisruptionSpec
    items: list[ResilienceStrategyItemOut]


# ---------- Field Capture PWA & Verification Checklist ----------


class FieldAttachmentIn(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    kind: Literal["photo", "audio"]
    name: str = Field(default="attachment", max_length=255)
    mimeType: str = Field(default="application/octet-stream", max_length=100)
    sizeBytes: int = Field(default=0, ge=0)
    durationSec: float | None = Field(default=None, ge=0.0)
    createdAt: str | None = None
    zipPath: str | None = None
    dataBase64: str | None = None


class FieldCardIn(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    kind: Literal["process", "inventory", "supermarket", "transport", "observation"]
    name: str = Field(default="", max_length=200)
    branch: str = Field(default="主线", max_length=100)
    mergeIntoCardId: str | None = None
    flowToNext: Literal["push", "pull", "fifo", "unknown"] = "unknown"
    ctSamplesSec: list[float] = Field(default_factory=list)
    operators: int | None = Field(default=None, ge=0)
    machines: int | None = Field(default=None, ge=1)
    wipQuantity: float | None = Field(default=None, ge=0.0)
    wipFormulaNote: str = ""
    transportNote: str = ""
    severity: Literal["高", "中", "低"] = "中"
    notes: str = ""
    attachments: list[FieldAttachmentIn] = Field(default_factory=list)


class FieldCapturePayload(BaseModel):
    version: str = "1.0"
    id: str | None = None
    title: str = Field(default="现场采集调研", max_length=200)
    factoryName: str = ""
    productFamily: str = ""
    confidentialMode: bool = False
    branches: list[str] = Field(default_factory=lambda: ["主线"])
    globalNotes: str = ""
    cards: list[FieldCardIn] = Field(default_factory=list)
    createdAt: str | None = None
    updatedAt: str | None = None


class FieldEvidenceOut(BaseModel):
    id: str
    alternative_id: str
    node_id: str
    kind: Literal["photo", "audio"]
    filename: str
    mime_type: str
    size_bytes: int
    duration_sec: float | None = None
    note: str = ""
    url: str
    created_at: datetime


class VerificationItemOut(BaseModel):
    id: str
    node_id: str | None = None
    node_label: str
    node_type: str
    field_key: str
    field_label: str
    severity: Literal["high", "medium", "low"]
    status: Literal["missing", "unverified"]
    current_value: str
    suggested_owner: str
    reason: str


class VerificationChecklistOut(BaseModel):
    alternative_id: str
    is_field_draft: bool
    total_items: int
    high_priority_count: int
    missing_count: int
    unverified_count: int
    photo_count: int
    audio_count: int
    items: list[VerificationItemOut] = Field(default_factory=list)


class FieldImportResponse(BaseModel):
    project_id: str
    alternative: AlternativeOut
    imported_cards: int
    imported_photos: int
    imported_audios: int
    checklist: VerificationChecklistOut


# ---------- 工厂物理学（Factory Physics）V1.1：流动诊断 ----------


CurveApplicabilityLevel = Literal["high", "reference", "restricted"]


class FlowCoreMetricsOut(BaseModel):
    """流动诊断核心指标：吞吐 / 在制品 / 流动时间 与静态理论基准。"""

    th_per_day: float
    wip_units: float
    wip_buffer_units: float
    # 在机件：仿真口径为实测；静态口径为 TH × T0 估算；无法可靠估算时为 None（暂无数据）
    wip_in_process_units: float | None = None
    in_process_basis: Literal["simulation", "static_estimate", "unavailable", "legacy"] = "simulation"
    # 平均流动时间（合格离界件口径）；无独立样本或无法可靠估算时为 None（暂无数据）
    ct_days: float | None = None
    ct_p95_days: float | None = None
    rb_per_day: float
    t0_eff_days: float
    t0_net_days: float
    w0_units: float
    wip_to_w0_ratio: float
    ct_to_t0_ratio: float | None = None
    th_to_rb_ratio: float
    customer_demand_per_day: float
    # 折算到本边界计量单位后的需求（BOM 独立子段按零件单位计量时与 customer_demand_per_day 不同）
    boundary_demand_per_day: float | None = None
    unconstrained_capacity_per_day: float
    demand_constrained_deliverable_per_day: float
    bottleneck_node_id: str | None = None
    bottleneck_label: str | None = None
    # single_path / main_path / critical_path / demand_weighted_mix / unavailable
    t0_basis: str = "single_path"
    # network_max_flow / mix_fixed_ratio / min_fallback / unavailable
    rb_basis: str = "network_max_flow"
    # 静态估算的限制说明（仅静态口径可能给出）
    static_estimate_note: str | None = None


class FlowBalanceOut(BaseModel):
    """流量守恒检查（V1.1.1）：WIP_期末 = WIP_期初 + 流入 − 合格流出 − 报废流出。

    守恒用于验证计量是否正确，先于利特尔法则；不成立时不再给出利特尔结论。
    """

    status: Literal[
        "balanced",
        "imbalanced",
        "skipped_static",
        "skipped_legacy_sim",
        "skipped_incompatible_units",
        "skipped_no_data",
    ]
    window_days: float | None = None
    wip_start_units: float | None = None
    entries_count: float | None = None
    exits_good_count: float | None = None
    scrap_out_count: float | None = None
    wip_end_units: float | None = None
    residual_units: float | None = None
    residual_pct: float | None = None
    # 分别保留的口径：合格品吞吐 / 报废流出 / 全部离界速率及其对应流动时间
    good_throughput_per_day: float | None = None
    scrap_out_per_day: float | None = None
    outflow_per_day: float | None = None
    avg_ct_good_days: float | None = None
    avg_ct_scrap_days: float | None = None
    avg_ct_all_days: float | None = None
    # 三类流动时间样本量（合格 / 报废 / 全部离界），允许某一群体没有有效样本
    ct_sample_good_count: int | None = None
    ct_sample_scrap_count: int | None = None
    ct_sample_all_count: int | None = None
    explanation: str = ""


class LittlesLawCheckOut(BaseModel):
    """利特尔法则一致性检验（WIP = 流出速率 × 流动时间）。

    检验使用全部离界件（合格 + 报废）的流出速率与流动时间，与包含全部在制品的 WIP 口径一致。
    """

    status: Literal[
        "skipped_static",
        "skipped_inferred_ct",
        "skipped_legacy_sim",
        "skipped_incompatible_units",
        "consistent",
        "transient_drift",
        "inconsistent",
        "insufficient_evidence",
    ]
    expected_wip: float | None = None
    observed_wip: float | None = None
    relative_error_pct: float | None = None
    wip_window_start: float | None = None
    wip_window_end: float | None = None
    entries_count: float | None = None
    exits_count: float | None = None
    scrap_out_count: float | None = None
    outflow_per_day: float | None = None
    # 流动时间样本覆盖率（有进入时间戳的离界件占比），用于判断结论的样本代表性
    ct_sample_coverage: float | None = None
    # 证据质量与结论可信度（V1.1.1 审核 T1.14）：覆盖率低于阈值时只展示参考误差，不给出一致 / 稳态 / 不一致结论
    evidence_quality: Literal["sufficient", "limited", "none"] = "none"
    conclusion_reliable: bool = False
    explanation: str = ""


class CurveApplicabilityOut(BaseModel):
    """三类基准曲线的适用性门禁。"""

    level: CurveApplicabilityLevel
    reasons: list[str] = Field(default_factory=list)
    # 最长无合流 / 无分支串联子段的首尾节点 ID，前端可一键切换到该子区间
    suggested_subrange: list[str] | None = None
    # 整改 C6（R2-06）：受限拓扑下 force_curves=True 实际输出外推曲线时的专门警告。
    # 通用「受限 / 不适用」原因不足以说明本次曲线是显式强制外推，故单独标记。
    forced_extrapolation: bool = False
    forced_warning: str | None = None


class BenchmarkAtWipOut(BaseModel):
    """当前在制品水平下，理想 / 一般随机 / 最差三类基准的吞吐与流动时间。"""

    wip_units: float
    th_best_per_day: float
    th_pwc_per_day: float
    th_worst_per_day: float
    ct_best_days: float
    ct_pwc_days: float
    ct_worst_days: float
    position_label: str = ""
    # better / near / worse：当前表现相对「一般随机参考」的位置
    position_level: Literal["better", "near", "worse"] = "near"


class BenchmarkCurvePointOut(BaseModel):
    """基准曲线采样点（V1.2 填充）。"""

    wip: float
    th_best: float
    th_pwc: float
    th_worst: float
    ct_best_days: float
    ct_pwc_days: float
    ct_worst_days: float


class ProcessVariabilityOut(BaseModel):
    """工序波动与排队估算（V1.2 填充）。"""

    node_id: str
    label: str
    t0_sec: float
    te_sec: float
    machines: int
    utilization_pct: float
    cv0: float
    cv0_source: str
    cv0_sample_count: int | None = None
    cv_e_breakdown: dict[str, float] = Field(default_factory=dict)
    cv_e: float
    cv_a: float
    cv_a_source: str
    estimated_queue_sec: float | None = None
    queue_unstable: bool = False
    queue_share_pct: float = 0.0
    # DES 实测值（存在带 V1.2 统计的仿真结果时才有；样本不足为 None）
    sim_cv_a: float | None = None
    # 按批次到达波动与平均批大小（V1.2 复审 P2-3；按批到货时按件 CV_a 会被批内零间隔放大）
    sim_cv_a_batch: float | None = None
    sim_batch_size_mean: float | None = None
    sim_cv_e: float | None = None
    sim_cv_d: float | None = None


class UtilSensitivityPointOut(BaseModel):
    """利用率-排队时长敏感度点（V1.2 填充）。"""

    # 该曲线所属工序（整条曲线为同一工序的利用率-排队敏感度）
    node_id: str | None = None
    label: str | None = None
    utilization_pct: float
    estimated_queue_sec: float


class FlowDiagnosticFindingOut(BaseModel):
    """一条自动诊断：触发现象 → 诊断判断 → 现场排查建议。"""

    code: str
    severity: Literal["high", "warning", "info"]
    title: str
    trigger_phenomenon: str
    diagnosis_summary: str
    action_checklist: list[str] = Field(default_factory=list)
    related_node_ids: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)


class FlowDiagnosticsRequest(BaseModel):
    """流动诊断请求体。"""

    boundary: FlowBoundaryKind = "manufacturing"
    simulation_run_id: str | None = None
    subrange_start_id: str | None = None
    subrange_end_id: str | None = None
    force_curves: bool = False


class FlowDiagnosticsOut(BaseModel):
    """流动诊断响应。"""

    boundary: FlowBoundaryKind
    boundary_label: str
    boundary_fallback_reason: str | None = None
    data_source_mode: Literal["simulation", "static_estimate"]
    simulation_run_id: str | None = None
    simulation_graph_changed: bool = False
    # 静态基准的输入来源：current（当前画布）/ snapshot（仿真当时的输入快照）/
    # fingerprint_matched（指纹核对一致）/ current_unverified（无法确认一致，未使用仿真运行点）
    static_basis: Literal["current", "snapshot", "fingerprint_matched", "current_unverified"] = "current"
    input_changed_reasons: list[str] = Field(default_factory=list)
    data_source_note: str | None = None
    unit_basis_note: str = ""
    # 本次诊断实际使用的每日有效工作时间（秒）：该次仿真实际采用的有效工时（结果字段 daily_working_sec）
    # > 输入快照记录的班次覆盖工时 > 画布可用工时；
    # r_b、T0 与 TH / CT 换算统一使用该值，前端换算口径与后端保持一致
    effective_available_time_sec_per_day: float = 28800.0
    core: FlowCoreMetricsOut
    flow_balance: FlowBalanceOut
    littles_law: LittlesLawCheckOut
    applicability: CurveApplicabilityOut
    benchmark_at_current_wip: BenchmarkAtWipOut | None = None
    curves: list[BenchmarkCurvePointOut] = Field(default_factory=list)
    process_variability: list[ProcessVariabilityOut] = Field(default_factory=list)
    utilization_sensitivity: list[UtilSensitivityPointOut] = Field(default_factory=list)
    findings: list[FlowDiagnosticFindingOut] = Field(default_factory=list)
