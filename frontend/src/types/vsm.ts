export type NodeType =
  | 'supplier'
  | 'customer'
  | 'process'
  | 'assembly_process'
  | 'lead_process'
  | 'inventory'
  | 'supermarket'
  | 'fifo_lane'
  | 'control'
  | 'transport_node'
  | 'internal_transport'
  | 'heijunka'
  | 'kaizen'
  | 'comment'
  | 'worker_pool';

export type FlowKind =
  | 'push'
  | 'pull'
  | 'fifo'
  | 'transport'
  | 'info_electronic'
  | 'info_manual';

export interface SetupMatrix {
  [fromProduct: string]: {
    [toProduct: string]: number;
  };
}

export type MeasurementPointKind = 'none' | 'start' | 'end' | 'both';
export type AvailabilityBasis = 'processing_time' | 'operating_time';
export type ExitStrategy = 'first_free' | 'cyclic' | 'lowest_usage' | 'start_with_1';
export type DataSourceKind = 'system_export' | 'stopwatch' | 'estimate';
export type EdgeRoutingMode = 'straight' | 'orthogonal' | 'smoothstep' | 'bezier';
export type EdgeRoutingOverride = 'inherit' | EdgeRoutingMode;
export type InfoEdgeRoutingPolicy = 'straight' | 'follow';
export type LayoutPreset = 'classic' | 'logistics_flow' | 'order_driven' | 'product_swimlane';

export interface VsmGraphMeta {
  edgeRouting?: EdgeRoutingMode;
  infoEdgeRouting?: InfoEdgeRoutingPolicy;
  layoutPreset?: LayoutPreset;
}

export interface ProductEntry {
  productName: string;
  cycleTimeSec?: number;
  batchSize?: number;
  yieldPct?: number;
  bomMultiplier?: number;
  quantity?: number;
  safetyStock?: number;
  reorderPoint?: number;
  packagingSize?: number;
  restockingTimeSec?: number;
  dailyDemand?: number;
}

export interface ForeignOrderEntry {
  name: string;
  mode: 'demand_ct' | 'time_share';
  dailyDemand?: number;
  cycleTimeSec?: number;
  changeoverTimeSec?: number;
  dailyOccupiedMin?: number;
  occupiedPct?: number;
}

export interface VsmNodeData extends Record<string, unknown> {
  label: string;
  shiftCalendarId?: string;
  measurementPoint?: MeasurementPointKind;
  productName?: string;
  productEntries?: ProductEntry[];
  foreignOrders?: ForeignOrderEntry[];
  // process
  isValueAdding?: boolean;
  cycleTimeSec?: number;
  changeoverTimeSec?: number;
  setupMode?: 'simple' | 'matrix';
  setupMatrix?: SetupMatrix;
  batchSize?: number;
  transferQuantity?: number;
  bomMultiplier?: number;
  machines?: number;
  operators?: number;
  uptimePct?: number;
  availabilityBasis?: AvailabilityBasis;
  mttrSec?: number;
  yieldPct?: number;
  scrapRatePct?: number;
  reworkRatePct?: number;
  reworkAtStation?: boolean;
  minReworkSec?: number;
  maxReworkSec?: number;
  /** V1.2 T2.2：现场秒表周期样本（秒），≥3 个正样本时自动算净加工波动 CV₀ */
  fieldCtSamplesSec?: number[];
  /** V1.2 T2.2：手工指定净加工波动 CV₀（可选；未填时按秒表样本 → 仿真配置 → 默认 0.10） */
  processCtCv?: number;
  exitStrategy?: ExitStrategy;
  allBaseProdInStorageNecessary?: boolean;
  // inventory & supermarket
  quantity?: number;
  delayTimeSec?: number;
  maxCapacity?: number;
  isFifo?: boolean;
  safetyStock?: number;
  reorderPoint?: number;
  maxStock?: number;
  kanbanCards?: number;
  stockCheckIntervalSec?: number;
  // supplier
  packagingSize?: number;
  restockingTimeSec?: number;
  restockingTimePerOrder?: boolean;
  deliveryFrequencyDays?: number;
  reliabilityPct?: number;
  // customer
  dailyDemand?: number;
  shiftCount?: number;
  packSize?: number;
  leadTimeThresholdHours?: number;
  // control
  systemType?: string;
  planningHorizon?: string;
  dispositionIntervalHours?: number;
  extraLotSize?: number;
  // lead_process
  leadTimeMin?: number;
  leadTimeSec?: number;
  maxConcurrency?: number;
  // transport_node
  transitDays?: number;
  transportationTimeMin?: number;
  wayBackTimeMin?: number;
  numberOfTransporters?: number;
  tripsPerDay?: number;
  vehicleCapacity?: number;
  useLoadingTimeout?: boolean;
  loadingTimeoutMin?: number;
  minCarriersForDeparture?: number;
  // heijunka
  intervalText?: string;
  pitchSec?: number;
  // kaizen
  priority?: string;
  owner?: string;
  // comment
  text?: string;
  // worker_pool & shared worker constraint
  totalWorkers?: number;
  sharedWorkerGroup?: string;
  workingTimePortionPct?: number;
  // data provenance
  dataSource?: DataSourceKind;
  dataSourceNote?: string;
}

export interface VsmEdgeData extends Record<string, unknown> {
  flowKind: FlowKind;
  label?: string;
  transitDays?: number;
  bomMultiplier?: number;
  medium?: string;
  routing?: EdgeRoutingOverride;
}

export interface VsmNodeDTO {
  id: string;
  type: NodeType;
  position: { x: number; y: number };
  data: VsmNodeData;
}

export interface VsmEdgeDTO {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  type?: string;
  data: VsmEdgeData;
}

export interface VsmGraphDTO {
  nodes: VsmNodeDTO[];
  edges: VsmEdgeDTO[];
  meta?: VsmGraphMeta;
}

export interface AlternativeSummary {
  id: string;
  project_id: string;
  name: string;
  description: string;
  is_main: boolean;
  sort_index: number;
  customer_demand_per_day: number;
  available_time_sec_per_day: number;
  updated_at: string;
}

export interface ProductDTO {
  id: string;
  project_id: string;
  name: string;
  sku_code: string;
  daily_demand: number;
  mix_ratio: number;
}

export interface ShiftWindow {
  start_hour: number;
  end_hour: number;
  pause_minutes?: number;
}

export interface ShiftCalendarDTO {
  id: string;
  project_id: string;
  name: string;
  workdays_per_week: number;
  active_days?: number[];
  shifts: ShiftWindow[];
  daily_working_sec: number;
}

export interface ProjectDTO {
  id: string;
  name: string;
  description: string;
  customer_demand_per_day: number;
  available_time_sec_per_day: number;
  created_at: string;
  updated_at: string;
  alternatives: AlternativeSummary[];
  products: ProductDTO[];
  shift_calendars: ShiftCalendarDTO[];
}

export interface AlternativeDetail extends AlternativeSummary {
  graph: VsmGraphDTO;
}

export interface ProcessMetric {
  node_id: string;
  label: string;
  cycle_time_sec: number;
  changeover_time_sec: number;
  batch_size: number;
  machines: number;
  operators: number;
  uptime_pct: number;
  yield_pct: number;
  net_process_sec: number;
  changeover_per_unit_sec: number;
  loss_sec: number;
  effective_cycle_sec: number;
  load_ratio_pct: number;
  exceeds_takt: boolean;
  oee_pct: number;
  daily_capacity: number;
  epei_days?: number;
  is_value_adding?: boolean;
  node_takt_time_sec?: number;
  bom_multiplier?: number;
  process_kind?: string;
  product_ct_breakdown?: Record<string, number>;
  data_source?: string;
  data_source_note?: string;
  accepted_products?: string[];
  routed_daily_demand?: number;
  foreign_load_pct?: number;
  foreign_equiv_sec_per_unit?: number;
  foreign_occupied_min_per_day?: number;
}

export interface DataSourceSummary {
  system_export_count: number;
  stopwatch_count: number;
  estimate_count: number;
  unset_count: number;
  total_nodes: number;
  estimate_ratio_pct: number;
}

export interface FormulaDeviationNotice {
  code: string;
  severity: 'info' | 'warning' | 'high';
  title: string;
  estimated_bias_range: string;
  trigger_reason: string;
  recommendation: string;
}

export interface ValidationWarning {
  severity: 'warning' | 'error';
  node_id?: string | null;
  code: string;
  message: string;
}

export interface TimelineSegment {
  id: string;
  label: string;
  kind: 'va' | 'nva';
  node_type: string;
  duration_sec: number;
  duration_days: number;
  quantity?: number | null;
}

export interface StreamTimeline {
  stream_id: string;
  label: string;
  source_node_id: string;
  source_label: string;
  target_node_id: string;
  target_label: string;
  is_critical: boolean;
  total_va_sec: number;
  total_nva_sec: number;
  total_lead_time_sec: number;
  total_lead_time_days: number;
  va_ratio_pct: number;
  static_flow_grade: number;
  segments: TimelineSegment[];
}

export interface ProductTimeline {
  product_name: string;
  daily_demand: number;
  total_va_sec: number;
  total_nva_sec: number;
  total_lead_time_days: number;
  va_ratio_pct: number;
  static_flow_grade: number;
  segments: TimelineSegment[];
}

export interface WorkerPoolMetric {
  pool_id: string;
  label: string;
  headcount: number;
  allocated_pct: number;
  required_headcount: number;
  overloaded: boolean;
  assigned_processes: string[];
}

export type CapacityBasis =
  | 'demand_constrained'
  | 'network_max_flow'
  | 'mix_constrained'
  | 'min_fallback'
  | 'unavailable'
  | 'legacy';

export interface ProductCapacity {
  product_name: string;
  daily_demand: number;
  attainable: number;
  gap: number;
  restricted: boolean;
  fill_rate_pct?: number;
  binding_labels?: string[];
  note?: string;
}

export interface CapacityConstraint {
  node_id: string;
  label: string;
  node_type: string;
  capacity_per_day: number;
  required_per_day: number;
  utilization_pct: number;
  products: string[];
  fill_rate_pct: number;
}

export interface VsmKpiResult {
  takt_time_sec: number;
  customer_demand_per_day: number;
  available_time_sec_per_day: number;
  /** #32：顶层客户节拍实际采用的日有效工时（客户节点绑定班次日历时为该日历值） */
  takt_available_sec_per_day?: number;
  /** #32：顶层节拍工时来源：alternative_default / customer_calendar / *_weighted / *_min */
  takt_basis?: string;
  total_va_sec: number;
  total_nva_sec: number;
  total_lead_time_sec: number;
  total_lead_time_days: number;
  va_ratio_pct: number;
  total_wip_units: number;
  total_operators: number;
  process_count: number;
  inventory_count: number;
  bottleneck_node_id: string | null;
  bottleneck_label: string | null;
  bottleneck_effective_ct_sec: number;
  line_balance_efficiency_pct: number;
  theoretical_daily_capacity: number;
  takt_attainment_pct: number;
  capacity_basis?: CapacityBasis;
  unconstrained_daily_capacity?: number;
  product_capacity?: ProductCapacity[];
  bottleneck_constraints?: CapacityConstraint[];
  static_flow_grade?: number;
  measurement_range_label?: string | null;
  process_metrics: ProcessMetric[];
  timeline_segments: TimelineSegment[];
  stream_timelines?: StreamTimeline[];
  warnings?: ValidationWarning[];
  product_timelines?: ProductTimeline[];
  worker_pool_metrics?: WorkerPoolMetric[];
  data_source_summary?: DataSourceSummary | null;
  formula_deviations?: FormulaDeviationNotice[];
}

export interface AlternativeCompareItem {
  alternative_id: string;
  name: string;
  is_main: boolean;
  kpis: VsmKpiResult;
  delta_lead_time_days: number;
  lead_time_reduction_pct: number;
  delta_va_ratio_pct: number;
  delta_wip_units: number;
  wip_reduction_pct: number;
  delta_bottleneck_ct_sec: number;
  delta_capacity_per_day: number;
  delta_operators: number;
}

export interface CompareResponse {
  project_id: string;
  baseline_id: string;
  baseline_name: string;
  items: AlternativeCompareItem[];
}

export interface SimulationConfig {
  sim_days: number;
  warmup_days: number;
  replications: number;
  base_seed: number;
  ct_cv: number;
  mttr_min: number;
  enable_breakdowns: boolean;
  enable_rework: boolean;
  /** 欠交补交开关：缺货需求进入欠交队列，成品到货优先补交；关闭即回到「缺货即丢单」 */
  enable_backorder?: boolean;
  shift_calendar_id?: string | null;
}

export interface ProcessSimMetric {
  node_id: string;
  label: string;
  completed_units: number;
  scrap_units: number;
  rework_units: number;
  working_pct: number;
  changeover_pct: number;
  breakdown_pct: number;
  blocked_pct: number;
  starved_pct: number;
  utilization_pct: number;
  avg_cycle_sec: number;
  foreign_working_pct?: number;
  foreign_completed_units?: number;
  /** 在机件时间平均（成品等价件）；V1.1 之前的结果无此字段 */
  avg_in_process_wip?: number | null;
}

export interface ProductSimMetric {
  product_name: string;
  target_daily_demand: number;
  avg_daily_throughput: number;
  total_completed_units: number;
  avg_lead_time_days: number;
  p95_lead_time_days: number;
  service_level_pct: number;
  on_time_delivery_pct: number;
  /** 最终交付率＝（按期＋补交）/ 全部需求；旧结果无此字段 */
  final_delivery_rate_pct?: number | null;
  /** 期末仍未交付的欠交件数；旧结果无此字段 */
  backorder_end_units?: number | null;
}

export interface BufferSimMetric {
  node_id: string;
  label: string;
  node_type: string;
  avg_wip: number;
  max_wip: number;
  end_wip: number;
  avg_wait_days: number;
  kanban_triggers: number;
}

export interface WipTimePoint {
  day: number;
  total_wip: number;
  cumulative_output: number;
  buffers: Record<string, number>;
}

export interface ReplicationSummary {
  seed: number;
  daily_throughput: number;
  avg_lead_time_days: number;
  p95_lead_time_days: number;
  avg_wip: number;
  service_level_pct: number;
}

/** 交付达成率（OTD）口径：阈值口径 / 满足率口径 / 无需求事件；legacy 表示口径修复之前生成的历史结果 */
export type OnTimeDeliveryBasis =
  | 'lead_time_threshold'
  | 'fill_rate'
  | 'no_demand'
  | 'legacy';

/**
 * 欠交模型口径：backorder＝欠交入队、到货优先补交；lost_sales＝缺货即丢单；
 * legacy 表示欠交模型上线之前生成的历史结果（无欠交与最终交付率指标）
 */
export type BackorderMode = 'backorder' | 'lost_sales' | 'legacy';

/** 仿真每日序列点（均值聚合自各次复制） */
export interface DailySimPoint {
  day: number;
  output_units: number;
  stockout_units: number;
  avg_wip: number;
  /** 每日末欠交件数；欠交模型上线之前的结果无此字段 */
  backorder_units?: number | null;
}

export interface SimulationResult {
  avg_daily_throughput: number;
  target_daily_demand: number;
  service_level_pct: number;
  total_completed_units: number;
  total_scrap_units: number;
  avg_lead_time_days: number;
  p50_lead_time_days: number;
  p95_lead_time_days: number;
  avg_wip_units: number;
  max_wip_units: number;
  sim_bottleneck_node_id: string | null;
  sim_bottleneck_label: string | null;
  sim_bottleneck_util_pct: number;
  static_lead_time_days: number;
  static_daily_capacity: number;
  static_capacity_basis?: CapacityBasis;
  static_unconstrained_daily_capacity?: number;
  warmup_days: number;
  sim_days: number;
  replications: number;
  daily_working_sec: number;
  process_metrics: ProcessSimMetric[];
  buffer_metrics: BufferSimMetric[];
  wip_series: WipTimePoint[];
  replication_summaries: ReplicationSummary[];
  on_time_delivery_pct?: number;
  on_time_delivery_basis?: OnTimeDeliveryBasis;
  pps_disposition_hours?: number;
  formula_deviations?: FormulaDeviationNotice[];
  product_metrics?: ProductSimMetric[];
  bottleneck_daily_output?: number;
  customer_daily_shipments?: number;
  warmup_warning?: string | null;
  /** 每日序列（均值聚合）；旧结果可能缺失 */
  daily_series?: DailySimPoint[];
  /** 欠交模型口径；缺省视为 legacy（欠交模型上线之前的结果） */
  backorder_mode?: BackorderMode;
  /** 最终交付率＝（按期＋补交）/ 全部需求 */
  final_delivery_rate_pct?: number | null;
  backorder_end_units?: number | null;
  /** 各次复制期末欠交的均值 */
  backorder_peak_units?: number | null;
  backorder_avg_units?: number | null;
  backorder_fulfilled_units?: number | null;
  backorder_avg_delay_days?: number | null;
  backorder_p95_delay_days?: number | null;
  /** V1.1 工厂物理学：在制品是否含在机件（legacy_buffer_only 表示统一计量边界之前的历史结果） */
  flow_metrics_basis?: 'v1.1_boundary_aligned' | 'legacy_buffer_only' | string;
  /** V1.1 工厂物理学：前置期来源（observed 实测 / inferred_littles_law 反推 / legacy 历史） */
  lead_time_basis?: 'observed' | 'inferred_littles_law' | 'legacy' | string;
  /** 全图在制品 = 缓冲排队 + 在机件 */
  system_avg_wip_units?: number;
  in_process_avg_wip_units?: number;
  /** 统一计量边界下的同口径统计；历史结果无此字段 */
  flow_boundaries?: Partial<Record<FlowBoundaryKind, FlowBoundarySimStats>>;
}

export interface SimCompareRequest {
  alternative_ids?: string[] | null;
  baseline_id?: string | null;
  config?: SimulationConfig;
  use_latest_saved?: boolean;
}

export interface SimCompareItem {
  alternative_id: string;
  name: string;
  is_main: boolean;
  from_cache: boolean;
  result: SimulationResult;
  delta_throughput: number;
  delta_service_level_pct: number;
  delta_lead_time_days: number;
  lead_time_reduction_pct: number;
  delta_wip_units: number;
  wip_reduction_pct: number;
}

export interface SimCompareResponse {
  project_id: string;
  baseline_id: string;
  baseline_name: string;
  items: SimCompareItem[];
}

/** 输入快照摘要：用于在历史记录上展示"本结果基于哪一版输入"。 */
export interface InputSnapshotBrief {
  id: string;
  input_hash: string;
  graph_hash: string;
  node_count: number;
  edge_count: number;
  product_count: number;
  created_at: string;
  /** 当前画布图谱是否已与快照不同（改图后旧结果应被识别为"基于旧输入"）。 */
  graph_changed: boolean;
}

/** 输入快照详情：结果生成当时的全部可复算输入（只读预览与重跑前核对用）。 */
export interface InputSnapshotDetail extends InputSnapshotBrief {
  alternative_id: string;
  customer_demand_per_day: number;
  available_time_sec_per_day: number;
  daily_working_sec_override?: number | null;
  /** 仿真为 SimulationConfig，韧性为 ResilienceRequest */
  config: Record<string, unknown>;
  products: ProductDTO[];
  shift_calendars: Record<string, number>;
  graph: VsmGraphDTO;
}

export interface SimulationRun {
  id: string;
  alternative_id: string;
  status: string;
  config: SimulationConfig;
  result: SimulationResult;
  created_at: string;
  snapshot?: InputSnapshotBrief | null;
}

export interface SimJob {
  job_id: string;
  alternative_id: string;
  status: 'pending' | 'running' | 'completed' | 'cancelled' | 'failed';
  completed_reps: number;
  total_reps: number;
  progress_pct: number;
  run?: SimulationRun | null;
  error?: string | null;
}

// Phase 3: VSM 4.0 信息流图
export type Vsm4Frequency = 'n' | 'b' | '-' | 'a' | 'h' | 'd' | 'w';
export type Vsm4RecordingType = 'n' | 'm' | 's' | 'a' | 'd';

export interface Vsm4LaneGroup {
  id: string;
  name: string;
  color: string;
  line_style: 'solid' | 'dashed';
  connector_shape?: 'dot' | 'square' | 'diamond';
}

export interface Vsm4Lane {
  id: string;
  group: string;
  name: string;
  color: string;
  description?: string;
  is_analog_waste: boolean;
}

export interface Vsm4Attribute {
  key: string;
  label: string;
  label_en?: string;
  frequency: Vsm4Frequency;
  recording_type: Vsm4RecordingType;
  actual_value: string;
  hidden?: boolean;
}

export interface Vsm4Column {
  node_id: string;
  label: string;
  node_type: string;
  operators: number;
  shifts: number;
  comment: string;
  attributes: Vsm4Attribute[];
}

export interface Vsm4Link {
  id: string;
  node_id: string;
  attr_key: string;
  lane_id: string;
  direction: 'input' | 'output';
  style: 'solid' | 'dashed';
  description?: string;
}

export interface Vsm4DiagramModel {
  lane_groups?: Vsm4LaneGroup[];
  lanes: Vsm4Lane[];
  columns: Vsm4Column[];
  links: Vsm4Link[];
}

export interface Vsm4Summary {
  digital_maturity_pct: number;
  analog_waste_count: number;
  analog_waste_pct: number;
  total_kpis: number;
  recorded_kpis: number;
  digital_kpis: number;
  manual_kpis: number;
  risk_findings: string[];
}

export interface Vsm4DiagramOut {
  alternative_id: string;
  model: Vsm4DiagramModel;
  summary: Vsm4Summary;
}

// Phase 3: 供应链韧性扰动分析
export type DisruptionType =
  | 'supplier_outage'
  | 'machine_breakdown'
  | 'demand_surge'
  | 'transport_delay';

export interface DisruptionSpec {
  disruption_type: DisruptionType;
  target_node_id: string;
  start_day: number;
  duration_days: number;
  severity: number;
}

export interface ResilienceRequest {
  name: string;
  disruption: DisruptionSpec;
  sim_days: number;
  warmup_days: number;
  replications: number;
  base_seed: number;
  shift_calendar_id?: string | null;
  ct_cv?: number;
  mttr_min?: number;
  enable_breakdowns?: boolean;
  enable_rework?: boolean;
  /** 欠交补交开关（默认开启）；关闭即回到「缺货即丢单」 */
  enable_backorder?: boolean;
}

export interface ResilienceDayPoint {
  day: number;
  baseline_output: number;
  disrupted_output: number;
  baseline_wip: number;
  disrupted_wip: number;
  disrupted_stockouts: number;
  /** 每日末欠交件数；欠交模型上线之前的结果无此字段 */
  baseline_backorder_units?: number | null;
  disrupted_backorder_units?: number | null;
}

export interface ResilienceScoreFactor {
  name: string;
  weight_pct: number;
  raw_metric: string;
  sub_score: number;
  weighted_score: number;
  formula_note: string;
}

export interface ResilienceResult {
  baseline_daily_throughput: number;
  disrupted_daily_throughput: number;
  baseline_service_level_pct: number;
  disrupted_service_level_pct: number;
  service_level_drop_pct: number;
  baseline_on_time_delivery_pct?: number;
  disrupted_on_time_delivery_pct?: number;
  on_time_delivery_drop_pct?: number;
  on_time_delivery_basis?: OnTimeDeliveryBasis;
  total_lost_units: number;
  time_to_survive_days: number;
  time_to_recover_days: number;
  resilience_score: number;
  risk_level: '低风险' | '中风险' | '高风险';
  target_node_label: string;
  recovery_series: ResilienceDayPoint[];
  score_breakdown?: ResilienceScoreFactor[];
  /** 扰动窗口超出仿真期末时被截断的天数（0 表示未截断） */
  disruption_clipped_days?: number;
  /** 欠交模型口径；缺省视为 legacy */
  backorder_mode?: BackorderMode;
  baseline_final_delivery_rate_pct?: number | null;
  disrupted_final_delivery_rate_pct?: number | null;
  /** 受扰情景各次复制欠交峰值的均值 */
  disrupted_backorder_peak_units?: number | null;
  disrupted_backorder_end_units?: number | null;
  /** 扰动开始后受扰欠交首次回到 0 所经过的天数；未清零为 null */
  backorder_clear_day?: number | null;
}

export interface ResilienceScenarioOut {
  id: string;
  alternative_id: string;
  name: string;
  disruption: DisruptionSpec;
  result: ResilienceResult;
  snapshot?: InputSnapshotBrief | null;
}

export type ResilienceStrategyKind =
  | 'none'
  | 'extra_safety_stock'
  | 'dual_sourcing'
  | 'overtime_recovery';

export interface ResilienceStrategySpec {
  kind: ResilienceStrategyKind;
  label: string;
  param: number;
}

export interface ResilienceCompareRequest {
  disruption: DisruptionSpec;
  sim_days: number;
  warmup_days: number;
  replications: number;
  base_seed: number;
  shift_calendar_id?: string | null;
  strategies?: ResilienceStrategySpec[];
  ct_cv?: number;
  mttr_min?: number;
  enable_breakdowns?: boolean;
  enable_rework?: boolean;
  /** 欠交补交开关（默认开启）；关闭即回到「缺货即丢单」 */
  enable_backorder?: boolean;
}

export interface ResilienceStrategyItem {
  strategy_kind: ResilienceStrategyKind;
  strategy_label: string;
  param: number;
  result: ResilienceResult;
  saved_units_vs_none: number;
  score_gain_vs_none: number;
}

export interface ResilienceCompareResponse {
  alternative_id: string;
  disruption: DisruptionSpec;
  items: ResilienceStrategyItem[];
}

export interface FieldEvidenceDTO {
  id: string;
  alternative_id: string;
  node_id: string;
  kind: 'photo' | 'audio';
  filename: string;
  mime_type: string;
  size_bytes: number;
  duration_sec?: number | null;
  note: string;
  url: string;
  created_at: string;
}

export interface VerificationItemDTO {
  id: string;
  node_id?: string | null;
  node_label: string;
  node_type: string;
  field_key: string;
  field_label: string;
  severity: 'high' | 'medium' | 'low';
  status: 'missing' | 'unverified';
  current_value: string;
  suggested_owner: string;
  reason: string;
}

export interface VerificationChecklistDTO {
  alternative_id: string;
  is_field_draft: boolean;
  total_items: number;
  high_priority_count: number;
  missing_count: number;
  unverified_count: number;
  photo_count: number;
  audio_count: number;
  items: VerificationItemDTO[];
}

export interface FieldImportResponseDTO {
  project_id: string;
  alternative: AlternativeDetail;
  imported_cards: number;
  imported_photos: number;
  imported_audios: number;
  checklist: VerificationChecklistDTO;
}

// ---------- 工厂物理学（Factory Physics）V1.1.1：流动诊断 ----------

export type FlowBoundaryKind = 'manufacturing' | 'delivery' | 'custom_range';

/** 单个计量边界内的同口径仿真统计（缓冲排队 + 在机件，均折算成品等价件；半开窗口 [预热结束, 仿真结束)） */
export interface FlowBoundarySimStats {
  boundary: FlowBoundaryKind;
  wip_buffer_avg: number;
  wip_in_process_avg: number;
  wip_total_avg: number;
  wip_window_start: number;
  wip_window_end: number;
  /** 以下为 V1.1.1 新增字段：旧口径的历史结果可能缺失 */
  window_days?: number;
  entries_count: number;
  /** 合格离界件数 */
  exits_count: number;
  /** 报废流出件数 */
  scrap_out_count?: number;
  /** 合格品吞吐（件/天） */
  throughput_per_day: number;
  /** 报废流出速率（件/天） */
  scrap_out_per_day?: number;
  /** 全部离界速率 = 合格 + 报废（件/天） */
  outflow_per_day?: number;
  /** 全部离界件（合格 + 报废）的流动时间（天）；无样本时为 null，分位数一律为 null */
  avg_ct_days: number | null;
  p50_ct_days: number | null;
  p95_ct_days: number | null;
  /** 合格离界件的平均 / P95 流动时间（天）；无样本时为 null（不得用全部离界件兜底） */
  avg_ct_good_days?: number | null;
  p95_ct_good_days?: number | null;
  /** 报废离界件的平均 / P95 流动时间（天）；无样本时为 null */
  avg_ct_scrap_days?: number | null;
  p95_ct_scrap_days?: number | null;
  ct_sample_count: number;
  ct_sample_good_count?: number;
  ct_sample_scrap_count?: number;
  /** 流动时间样本覆盖率 = 有进入时间戳的离界件 / 全部离界件（0~1） */
  ct_sample_coverage?: number;
  lead_time_basis: 'observed' | 'inferred_littles_law' | 'no_output';
  /** 边界身份：度量起点 / 终点与边界内包含的节点（制造 / 交付边界起止为空） */
  start_node_id?: string | null;
  end_node_id?: string | null;
  included_node_ids?: string[];
}

export type InProcessBasis = 'simulation' | 'static_estimate' | 'unavailable' | 'legacy';

export interface FlowCoreMetrics {
  /** 合格品吞吐量（件/天） */
  th_per_day: number;
  wip_units: number;
  wip_buffer_units: number;
  wip_in_process_units: number | null;
  in_process_basis: InProcessBasis;
  /** 合格品平均流动时间（天）；无法观测时为 null */
  ct_days: number | null;
  /** 合格品 P95 流动时间（天）；无样本时为 null */
  ct_p95_days: number | null;
  rb_per_day: number;
  t0_eff_days: number;
  t0_net_days: number;
  w0_units: number;
  wip_to_w0_ratio: number;
  ct_to_t0_ratio: number | null;
  th_to_rb_ratio: number;
  customer_demand_per_day: number;
  /** 折算到本边界计量单位后的需求（BOM 独立子段按零件单位计量时与客户需求不同） */
  boundary_demand_per_day?: number | null;
  unconstrained_capacity_per_day: number;
  demand_constrained_deliverable_per_day: number;
  bottleneck_node_id: string | null;
  bottleneck_label: string | null;
  t0_basis: string;
  rb_basis: string;
  static_estimate_note: string | null;
}

export type FlowBalanceStatus =
  | 'balanced'
  | 'imbalanced'
  | 'skipped_static'
  | 'skipped_legacy_sim'
  | 'skipped_incompatible_units'
  | 'skipped_no_data';

/** 流量守恒：期末在制品 = 期初在制品 + 流入 − 合格流出 − 报废流出 */
export interface FlowBalance {
  status: FlowBalanceStatus;
  window_days: number | null;
  wip_start_units: number | null;
  entries_count: number | null;
  exits_good_count: number | null;
  scrap_out_count: number | null;
  wip_end_units: number | null;
  residual_units: number | null;
  residual_pct: number | null;
  good_throughput_per_day: number | null;
  scrap_out_per_day: number | null;
  outflow_per_day: number | null;
  avg_ct_good_days: number | null;
  avg_ct_scrap_days: number | null;
  avg_ct_all_days: number | null;
  /** 三类流动时间样本量（合格 / 报废 / 全部离界），允许某一群体没有有效样本 */
  ct_sample_good_count: number | null;
  ct_sample_scrap_count: number | null;
  ct_sample_all_count: number | null;
  explanation: string;
}

export type LittlesLawStatus =
  | 'skipped_static'
  | 'skipped_inferred_ct'
  | 'skipped_legacy_sim'
  | 'skipped_incompatible_units'
  | 'consistent'
  | 'transient_drift'
  | 'inconsistent'
  /** 流动时间样本覆盖率过低且无在制品漂移直接证据：只给参考误差，不给稳态结论 */
  | 'insufficient_evidence';

export interface LittlesLawCheck {
  status: LittlesLawStatus;
  expected_wip: number | null;
  observed_wip: number | null;
  relative_error_pct: number | null;
  wip_window_start: number | null;
  wip_window_end: number | null;
  entries_count: number | null;
  exits_count: number | null;
  scrap_out_count: number | null;
  outflow_per_day: number | null;
  /** 流动时间样本覆盖率（有进入时间戳的离界件占比） */
  ct_sample_coverage: number | null;
  /** 证据质量：sufficient 可下结论 / limited 仅参考 / none 无样本 */
  evidence_quality: 'sufficient' | 'limited' | 'none';
  /** 结论是否可信：覆盖率不足时为 false，界面需降级展示 */
  conclusion_reliable: boolean;
  explanation: string;
}

export interface CurveApplicability {
  level: 'high' | 'reference' | 'restricted';
  reasons: string[];
  suggested_subrange: string[] | null;
}

export interface BenchmarkAtWip {
  wip_units: number;
  th_best_per_day: number;
  th_pwc_per_day: number;
  th_worst_per_day: number;
  ct_best_days: number;
  ct_pwc_days: number;
  ct_worst_days: number;
  position_label: string;
  position_level: 'better' | 'near' | 'worse';
}

/** V1.2 T2.1：基准曲线采样点（横轴在制品，纵轴吞吐 / 流动时间） */
export interface BenchmarkCurvePoint {
  wip: number;
  th_best: number;
  th_pwc: number;
  th_worst: number;
  ct_best_days: number;
  ct_pwc_days: number;
  ct_worst_days: number;
}

/** V1.2 T2.2：工序波动与排队估算 */
export interface ProcessVariability {
  node_id: string;
  label: string;
  t0_sec: number;
  te_sec: number;
  machines: number;
  utilization_pct: number;
  cv0: number;
  cv0_source: string;
  cv0_sample_count: number | null;
  cv_e_breakdown: Record<string, number>;
  cv_e: number;
  cv_a: number;
  cv_a_source: string;
  estimated_queue_sec: number | null;
  queue_unstable: boolean;
  queue_share_pct: number;
  /** DES 实测值（存在带 V1.2 统计的仿真结果时才有；样本不足为 null） */
  sim_cv_a: number | null;
  sim_cv_e: number | null;
  sim_cv_d: number | null;
  /** 按批次到达波动与平均批大小（V1.2 复审 P2-3；按批到货时按件 CV_a 会被批内零间隔放大）。历史结果可能缺失 */
  sim_cv_a_batch?: number | null;
  sim_batch_size_mean?: number | null;
}

/** V1.2 T2.2：利用率-排队时长敏感度点（整条曲线属同一工序） */
export interface UtilSensitivityPoint {
  node_id: string | null;
  label: string | null;
  utilization_pct: number;
  estimated_queue_sec: number;
}

export interface FlowDiagnosticFinding {
  code: string;
  severity: 'high' | 'warning' | 'info';
  title: string;
  trigger_phenomenon: string;
  diagnosis_summary: string;
  action_checklist: string[];
  related_node_ids: string[];
  evidence: Record<string, unknown>;
}

export type StaticBasis = 'current' | 'snapshot' | 'fingerprint_matched' | 'current_unverified';

export interface FlowDiagnosticsDTO {
  boundary: FlowBoundaryKind;
  boundary_label: string;
  boundary_fallback_reason: string | null;
  data_source_mode: 'simulation' | 'static_estimate';
  simulation_run_id: string | null;
  simulation_graph_changed: boolean;
  /** 静态基准的输入来源：当前画布 / 该次仿真的输入快照 / 指纹匹配 / 当前画布（未核验） */
  static_basis: StaticBasis;
  input_changed_reasons: string[];
  data_source_note: string | null;
  unit_basis_note: string;
  /**
   * 本次诊断实际使用的每日有效工作时间（秒）：仿真覆盖工时 > 快照覆盖工时 > 画布可用工时。
   * 前端所有「件/天 ↔ 件/小时」换算必须使用该值，不得自行取画布可用工时。
   */
  effective_available_time_sec_per_day: number;
  core: FlowCoreMetrics;
  flow_balance: FlowBalance;
  littles_law: LittlesLawCheck;
  applicability: CurveApplicability;
  benchmark_at_current_wip: BenchmarkAtWip | null;
  curves: BenchmarkCurvePoint[];
  process_variability: ProcessVariability[];
  utilization_sensitivity: UtilSensitivityPoint[];
  findings: FlowDiagnosticFinding[];
}

export interface FlowDiagnosticsRequest {
  boundary?: FlowBoundaryKind;
  simulation_run_id?: string | null;
  subrange_start_id?: string | null;
  subrange_end_id?: string | null;
  force_curves?: boolean;
}

/** V1.3 T3.2/T3.3：WIP 控投（CONWIP）扫描实验 —— 扫描点仿真配置（留空字段走后端默认值） */
export interface WipSweepSimConfig {
  sim_days?: number;
  warmup_days?: number;
  replications?: number;
  base_seed?: number;
  ct_cv?: number;
  mttr_min?: number;
  enable_breakdowns?: boolean;
  enable_rework?: boolean;
  enable_backorder?: boolean;
  shift_calendar_id?: string | null;
}

export interface WipSweepRequest {
  /** 目标交付达成率（service_level_pct） */
  target_service_level_pct: number;
  /** 可选按期交付率目标；给出时与交付达成率同时满足才算达标 */
  target_otd_pct?: number | null;
  /** 可选补交口径目标（宽限期队列口径的最终交付率）；给出时与交付达成率、OTD 目标同时满足才算达标 */
  target_final_delivery_rate_pct?: number | null;
  /** 补交宽限期（天）：只统计发生时刻 ≤ 统计期末 − 宽限期的需求事件；仅在给出补交口径目标时生效 */
  backorder_grace_days?: number;
  /** 最低欠交完成率（%）：期内补交完成 ÷ 期内欠交发生；仅在给出补交口径目标时生效 */
  min_backorder_clear_rate_pct?: number;
  /** 扫描点（1 ~ 1_000_000 的整数，最多 30 个）；留空则按 W₀ 倍数自动生成 */
  wip_points?: number[] | null;
  sim_config?: WipSweepSimConfig;
}

export interface WipSweepPointDTO {
  wip_cap: number;
  /** 停滞点：统计期内制造边界既无进入也无合格离界；不计入推荐区间，也不得当作有效产能 */
  stalled: boolean;
  th_mean: number;
  /** 吞吐 95% 置信区间半宽；复制数 < 2（或有效样本不足 2 次）时为 null，界面不得显示 ± 0 */
  th_ci95: number | null;
  /** 制造边界观测流动时间均值（天）；无观测样本或停滞时为 null */
  ct_mean_days: number | null;
  /** 流动时间 95% 置信区间半宽（天）；有效观测样本 < 2 次时为 null */
  ct_ci95_days: number | null;
  /** 多次复制合并观测样本 P95（天）；无观测样本或停滞时为 null */
  ct_p95_days: number | null;
  /** 流动时间口径：observed / inferred_littles_law / no_output */
  ct_lead_time_basis?: 'observed' | 'inferred_littles_law' | 'no_output';
  /** 制造边界时间平均在制品（与 W₀ 同口径） */
  avg_wip_observed: number;
  service_level_pct: number;
  on_time_delivery_pct: number;
  final_delivery_rate_pct: number | null;
  /** 补交口径达成率（宽限期队列）：只统计发生时刻 ≤ 统计期末 − 宽限期的需求，队列内期末未清欠交计入未达成 */
  final_delivery_rate_cohort_pct?: number | null;
  /** 宽限期队列入样需求事件数（各复制均值）；用于披露入样量 */
  backorder_cohort_demand_units?: number | null;
  /** 启用补交目标但队列入样为 0（证据不足）：不得判达标，也不得显示为 100% */
  backorder_cohort_insufficient?: boolean;
  /** 期内欠交发生 / 补交完成 / 期末未清（各复制均值） */
  backorder_created_units?: number | null;
  backorder_fulfilled_units?: number | null;
  backorder_end_units?: number | null;
  /** 欠交完成率 = 补交完成 ÷ 欠交发生（无欠交记 100%） */
  backorder_clear_rate_pct?: number | null;
  /** 欠交未清：启用补交口径目标且欠交完成率低于门槛；不进推荐区间 */
  backorder_incomplete?: boolean;
  /** 成品缓冲窗口期初 / 期末平均件数与净消耗（识别「吃老本假达标」） */
  fg_wip_window_start?: number | null;
  fg_wip_window_end?: number | null;
  fg_net_drawdown_units?: number | null;
  /** 稳态产能不足警示：窗口内看似达标，但长期无法持续满足交付目标 */
  sustained_capacity_warning?: boolean;
  /** 后端统一达标结论（与推荐区间筛选同源，按未舍入原值比较）；历史结果缺该字段时为 undefined，界面回退本地重算 */
  meets_targets?: boolean | null;
  /** 未通过时的简洁中文原因；展示百分数因四舍五入看似达标时带出 3 位小数原始率与分子 / 分母 */
  reject_reason?: string | null;
  /** 流动时间观测样本来源：合格离界 / 无合格样本回退全部离界（含报废）/ 无样本 */
  ct_sample_scope?: 'good_only' | 'all_exits_fallback' | 'none';
  bottleneck_label: string | null;
  bottleneck_util_pct: number;
  conwip_active_max_units: number | null;
  conwip_blocked_starts: number | null;
}

export interface WipSweepRecommendationDTO {
  target_achievable: boolean;
  wip_cap_low: number | null;
  wip_cap_high: number | null;
  /** 不可达标时的原因；此时不给出任何推荐数字 */
  reason: string | null;
  target_service_level_pct: number;
  target_otd_pct: number | null;
  /** 补交口径目标及其口径参数（未启用时为 null） */
  target_final_delivery_rate_pct?: number | null;
  backorder_grace_days?: number | null;
  min_backorder_clear_rate_pct?: number | null;
}

export interface WipSweepResultDTO {
  boundary: FlowBoundaryKind;
  w0_units: number;
  rb_per_day: number;
  points: WipSweepPointDTO[];
  recommendation: WipSweepRecommendationDTO;
  bottleneck_shifts: string[];
  notes: string[];
}

export type WipSweepJobStatus = 'pending' | 'running' | 'completed' | 'cancelled' | 'failed';

export interface WipSweepJobDTO {
  job_id: string;
  alternative_id: string;
  status: WipSweepJobStatus;
  completed_runs: number;
  total_runs: number;
  progress_pct: number;
  result: WipSweepResultDTO | null;
  error: string | null;
}

export interface WipSweepApplyRequest {
  name: string;
  recommended_wip_cap: number;
  description?: string;
}
