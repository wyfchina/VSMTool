"""Pydantic v2 数据结构与 API 请求/响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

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
    backorder_end_units: float | None = None
    backorder_peak_units: float | None = None
    backorder_avg_units: float | None = None
    backorder_fulfilled_units: float | None = None
    backorder_avg_delay_days: float | None = None
    backorder_p95_delay_days: float | None = None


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
