# CHAGE and ASKA 数据字典（v1.0）

本文档定义 SQLite 数据库实体表与 VSM 图谱 JSON 结构，覆盖 Phase 1 已实现字段以及 Phase 2–4 预留扩展表。

---

## 1. SQLite 核心表结构（默认路径：`output/vsmtool.db`）

### 1.1 `projects`（项目主表 · Phase 1）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT (PK)` | UUID 主键 |
| `name` | `TEXT` | 项目名称 |
| `description` | `TEXT` | 项目背景与范围说明 |
| `customer_demand_per_day` | `REAL` | 默认日客户需求量（件/天） |
| `available_time_sec_per_day` | `REAL` | 默认日有效工作时间（秒/天，如 28800 = 8 小时） |
| `created_at` | `DATETIME` | 创建时间（UTC） |
| `updated_at` | `DATETIME` | 更新时间（UTC） |

### 1.2 `alternatives`（多方案/场景表 · Phase 1）
用于在同一项目下保存多个价值流方案（例如「现状图 As-Is」「未来图 To-Be」「精益改善方案 B」）。
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT (PK)` | UUID 主键 |
| `project_id` | `TEXT (FK)` | 所属项目 ID（级联删除） |
| `name` | `TEXT` | 方案名称 |
| `description` | `TEXT` | 方案变更说明 |
| `is_main` | `BOOLEAN` | 是否为主基线方案（如现状图） |
| `sort_index` | `INTEGER` | 展示排序序号 |
| `customer_demand_per_day` | `REAL` | 方案级日客户需求（可覆盖项目默认值） |
| `available_time_sec_per_day` | `REAL` | 方案级日有效工时（秒/天） |
| `graph_json` | `TEXT` | 序列化的 VSM 画布图谱 JSON（`nodes` + `edges` + `viewport`） |
| `updated_at` | `DATETIME` | 更新时间 |

### 1.3 `products`（产品族表 · Phase 1 预置 / Phase 2 混线仿真使用）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `TEXT (PK)` | UUID 主键 |
| `project_id` | `TEXT (FK)` | 所属项目 ID |
| `name` | `TEXT` | 产品/产品族名称 |
| `sku_code` | `TEXT` | 产品编码 |
| `daily_demand` | `REAL` | 日需求量（件/天） |
| `mix_ratio` | `REAL` | 需求占比（0–1） |

### 1.4 扩展与机制表（已在 ORM 中建表）
- `shift_calendars`（Phase 2）：`id`, `project_id`, `name`, `shifts_json`（支持跨零点夜班 `end_hour < start_hour`，提交时强制校验重叠与休息时长合法性）。
- `simulation_runs`（Phase 2）：`id`, `alternative_id`, `status`, `config_json`, `result_json`, `created_at`（单方案自动裁剪保留最近 20 条记录）。
- `information_flow_models`（Phase 3 · VSM 4.0 泳道矩阵持久化）：`id`, `alternative_id`（唯一外键）, `model_json`（序列化的 `Vsm4DiagramModel`）, `digital_score`, `updated_at`（注：早期预留表 `information_flows` 已清理，`GET` 接口严格只读，持久化仅在 `PUT`、`seed`、`clone`、`import` 时发生）。
- `resilience_scenarios`（Phase 3 · 韧性扰动）：`id`, `alternative_id`, `name`, `disruption_type`, `target_node_id`, `duration_hours`, `severity`, `result_json`。
- 轻量增量列迁移：在 `backend/db.py` 初始化阶段通过 `_ensure_schema_migrations` 核查 `PRAGMA table_info`，幂等补齐新增列。

---

## 2. VSM 图谱 JSON Schema（`alternatives.graph_json`）

### 2.1 节点类型（`nodes[]`）
每个节点遵循 React Flow 兼容结构 `{ id, type, position: { x, y }, data: { ... } }`：

| `type` | 中文业务名称 | 核心 `data` 参数 |
| :--- | :--- | :--- |
| `supplier` | 供应商 | `label`, `productName`, `packagingSize`, `restockingTimeSec`, `restockingTimePerOrder`, `deliveryFrequencyDays`, `batchSize`, `reliabilityPct`, `shiftCalendarId` |
| `process` / `assembly_process` | 生产 / 组装工序 | `label`, `productName`, `productEntries[]`（多产品 CT/良率）, `foreignOrders[]`（共享机台外部订单占用）, `isValueAdding`, `cycleTimeSec`, `changeoverTimeSec`, `setupMode` (`simple`/`matrix`), `setupMatrix`, `batchSize`, `transferQuantity`, `bomMultiplier`, `machines`, `operators`, `uptimePct`, `availabilityBasis`, `mttrSec`, `yieldPct`, `scrapRatePct`, `reworkRatePct`, `reworkAtStation`, `minReworkSec`/`maxReworkSec`, `exitStrategy`, `allBaseProdInStorageNecessary`, `shiftCalendarId`, `measurementPoint`, `fieldCtSamplesSec[]`（现场秒表样本，秒；有效样本 = 正数且有限值，**先过滤再计数**，过滤后 ≥3 条时净加工波动 CV₀ = 样本标准差 ÷ 均值）, `processCtCv`（手工指定净加工波动 CV₀，**仅在有效秒表样本不足 3 条时生效**） |
| `lead_process` | 通过时间工序 | `label`, `leadTimeMin`（固定通过时间/分）, `maxConcurrency`（最大并行批次）, `isValueAdding`, `measurementPoint` |
| `inventory` / `fifo_lane` | 库存 / FIFO 通道 | `label`, `productName`, `productEntries[]`, `quantity`, `delayTimeSec`（入库延期秒数）, `maxCapacity`（`-1` 表无限）, `isFifo`, `measurementPoint` |
| `supermarket` | 超市（拉动缓冲） | `label`, `productName`, `productEntries[]`, `quantity`, `safetyStock`, `reorderPoint`, `maxStock`/`maxCapacity`, `kanbanCards`, `delayTimeSec`, `stockCheckIntervalSec`, `measurementPoint` |
| `customer` | 客户 | `label`, `dailyDemand`（日需求量）, `shiftCount`（班次数）, `packSize`（包装批量）, `leadTimeThresholdHours`（交付阈值小时）, `shiftCalendarId` |
| `control` | 生产控制中心 | `label`, `systemType`, `planningHorizon`, `dispositionIntervalHours`（PPS排程间隔小时）, `extraLotSize`（额外计划批量） |
| `transport_node` / `internal_transport` | 外部 / 内部物流 | `label`, `transportationTimeMin`, `wayBackTimeMin`, `numberOfTransporters`, `vehicleCapacity`, `useLoadingTimeout`, `loadingTimeoutMin`, `minCarriersForDeparture`, `exitStrategy`, `shiftCalendarId`, `transitDays`, `tripsPerDay`, `measurementPoint` |
| `heijunka` | 均衡箱（OXOX） | `label`, `intervalText`（均衡排程模式）, `pitchSec`（节拍间隔秒数） |
| `kaizen` | Kaizen 改善爆破贴 | `label`, `priority`（优先级：`高`/`中`/`低`）, `owner`（责任人）, `text`（改善动作说明） |
| `comment` | 现场注释便签 | `label`, `text`（批注内容） |

### 2.2 连线类型（`edges[]`）
每条连线包含 `{ id, source, target, type, data: { flowKind, label, transitDays, medium, bomMultiplier } }`：
- **`bomMultiplier` 优先级规则**：若某物料流连线（`push`/`pull`/`fifo`/`transport`）明确填写了 `> 0` 的连线级 `bomMultiplier`，逆向需求传播时**优先使用连线级倍率**覆盖下游节点自身的 `data.bomMultiplier`；未填写时取下游节点默认值（普通工序 `1`，组装工序默认 `2`）。

### 2.3 节点与连线参数计算参与范围（「仅记录」字段清单）
属性检查器内下列 **14 项字段**已在 UI 明确标注「仅记录」，目前只持久化与导出、**不参与静态 KPI / DES / 韧性自动计算**：
- **供应商（3 项）**：`packagingSize`（包装规格）、`restockingTimeSec`（补货准备时间）、`restockingTimePerOrder`（按订单计算补货时间）；
- **生产 / 组装工序（7 项）**：`transferQuantity`（转移批量）、`availabilityBasis`（可用率基准）、`minReworkSec` / `maxReworkSec`（返工最小/最大耗时）、`allBaseProdInStorageNecessary`（全前序材料备齐约束）、`setupMode`（换型模式 UI 标识；实际 `setupMatrix` 由 DES 读取）、`productName`（仅多产品匹配时路由使用，不独立影响单产品周期）；
- **库存 / 超市（2 项）**：`delayTimeSec`（入库延时）、`stockCheckIntervalSec`（盘点/补货检查周期）；
- **外部 / 内部物流（2 项）**：`useLoadingTimeout`（启用装载超时）、`loadingTimeoutMin`（装载超时等待分钟数）。

| `flowKind` | 所属大类 | 中文业务名称 | 说明 |
| :--- | :--- | :--- | :--- |
| `push` | 物料流 | 推式物料流 | 黑白虚实条纹箭头，按上游计划推入下游 |
| `pull` | 物料流 | 拉式物料流 | 实线箭头，由下游看板/超市触发拉动 |
| `fifo` | 物料流 | FIFO 先进先出通道 | 限定容量与顺序的流转通道 |
| `transport` | 物料流 | 外部运输 | 供应商发运或客户交付（可填 `transitDays` 在途天数） |
| `info_electronic` | 信息流 | 电子信息流 | 折线/闪电风格，ERP/EDI/MES 电子传递 |
| `info_manual` | 信息流 | 人工 / 看板信息流 | 虚线箭头，纸质工单、看板卡或人工调度 |

---

## 3. 静态 KPI 响应结构（`GET /api/alternatives/{id}/kpis`）

| 字段 | 说明 |
| :--- | :--- |
| `takt_time_sec` | 客户节拍时间（秒/件）：分子取顶层节拍实际采用的日有效工时 `takt_available_sec_per_day`（客户节点绑定班次日历时优先该日历，否则为方案级 `available_time_sec_per_day`） |
| `takt_available_sec_per_day` | 顶层客户节拍实际采用的日有效工时（秒/天）；未绑定客户日历时等于 `available_time_sec_per_day` |
| `takt_basis` | 顶层节拍工时来源：`alternative_default`（方案默认）/ `customer_calendar`（单一客户节点日历）/ `customer_calendar_weighted`（多客户按日需求加权）/ `customer_calendar_min`（多客户均无需求时取最小值） |
| `total_va_sec` | 总增值时间（秒）：并行机台时单件 VA 取单件周期 `ct`（不除以 `machines`），反映单个工件实际经历的净加工接触时间 |
| `total_nva_sec` | 总非增值等待时间（秒） |
| `total_lead_time_sec` | 总生产前置期 PLT（秒） |
| `total_lead_time_days` | 总前置期（折算工作天数） |
| `va_ratio_pct` | 增值比 `VA / PLT * 100`（%） |
| `total_wip_units` | 系统总在制品库存（件） |
| `total_operators` | 总操作人数 |
| `bottleneck_node_id` / `bottleneck_label` | 瓶颈工序 ID 与名称 |
| `bottleneck_effective_ct_sec` | 瓶颈有效周期时间（秒/件） |
| `line_balance_efficiency_pct` | 产线平衡率（%）：按**各工序节点负荷率 `load_ratio_pct`** 与最大负荷率的比值均值计算（`Σ load_i / (N × max load_i) × 100`），避免因 `BOM` 或班次工时不同产生虚假失衡 |
| `theoretical_daily_capacity` | 瓶颈决定的理论最大日产能（件/天） |
| `static_flow_grade` | 静态流动等级（`PLT / VA` 比值，保留 2 位小数，越低流动越顺畅） |
| `measurement_range_label` | 若设置成对度量起终点，返回 `"起点 → 终点"` 区间标签；否则为 `null` |
| `process_metrics[]` | 每道工序的详细拆分（净加工产能口径 `net_process_sec = ct / machines`、单件增值时长 `va_time_sec = ct`、换型分摊、损失时间、有效周期、节拍负荷率、上游逆向传递倍率 `mult[上游] = mult[下游] × BOM ÷ 下游良率`、是否超节点节拍、`epei_days`、`is_value_adding`、`node_takt_time_sec`、`bom_multiplier`、`process_kind`、`product_ct_breakdown`、`accepted_products`、`routed_daily_demand`、`foreign_load_pct`、`foreign_equiv_sec_per_unit`、`foreign_occupied_min_per_day`） |
| `timeline_segments[]` | 底部 VSM 关键路径时间阶梯线序列（单路径为全线，多供应商并行或汇合时取最长关键路径的 `va` 与 `nva` 阶段） |
| `stream_timelines[]` | 按物料流向拆分的多组独立时序列表（含 `stream_id`、`label`、`is_critical`、独立 PLT/VA/流动等级与 `segments[]`；多分支时前端默认展开多组对比，总览指标按关键路径取值而不叠加并行分支） |
| `warnings[]` | 静态模型校验告警列表（每项包含 `severity`: `warning`/`error`, `node_id`, `code`, `message`） |

---

## 4. 离散事件仿真响应结构（Phase 2 · `POST /api/alternatives/{id}/simulate`）

| 字段 | 说明 |
| :--- | :--- |
| `avg_daily_throughput` / `target_daily_demand` | 仿真实际日均产出与客户目标日需求（件/天） |
| `service_level_pct` / `on_time_delivery_pct` | 客户需求满足率与交付阈值内准交率（OTD%） |
| `pps_disposition_hours` | 控制中心生效的 PPS 排程间隔（小时，0 表示连续实时触发） |
| `avg_lead_time_days` / `p50_lead_time_days` / `p95_lead_time_days` | 仿真前置期均值、中位数与 95 分位值（天） |
| `avg_wip_units` / `max_wip_units` | 仿真平均与峰值在制品库存（件） |
| `sim_bottleneck_node_id` / `sim_bottleneck_util_pct` | 仿真综合负荷最高瓶颈工序及利用率（加工%+换型%） |
| `process_metrics[]` | 工序五态占比（`working_pct` / `changeover_pct` / `breakdown_pct` / `blocked_pct` / `starved_pct`、`foreign_working_pct` / `foreign_completed_units`）及完工/报废/返工数 |
| `buffer_metrics[]` | 缓冲与超市节点的 `avg_wip`、`max_wip`、`end_wip`、`avg_wait_days` 与 `kanban_triggers` |
| `wip_series[]` | 随仿真天数变化的 `total_wip`、`cumulative_output` 与分缓冲曲线采样点 |
| `replication_summaries[]` | 各独立随机种子的蒙特卡洛单次结果明细 |
| `product_metrics[]` | 多产品仿真分 SKU KPI 明细（`product_name`、`target_daily_demand`、`avg_daily_throughput`、`total_completed_units`、`avg_lead_time_days`、`p95_lead_time_days`、`service_level_pct`、`on_time_delivery_pct`） |
| `flow_metrics_basis` / `lead_time_basis` | 流动统计口径号与流动时间来源。当前口径 `v1.1.2_local_units_conservation`；缺该字段的历史 JSON / SQLite 记录按 **legacy 纯缓冲口径**隔离解释（`legacy_buffer_only`），不参与当前口径的流量守恒与利特尔检验。`lead_time_basis`：`observed` / `inferred_littles_law` / `legacy` |
| `avg_wip_units` / `system_avg_wip_units` / `in_process_avg_wip_units` | `avg_wip_units` 是**纯缓冲口径**的时间平均在制品（不含工序内加工中件，历史结果同口径，**口径不得变更**）；`system_avg_wip_units` 为全图口径（缓冲 + 在机，原始单位不做 BOM 折算）；`in_process_avg_wip_units` 为在机部分。历史结果缺失后两者时为 `null` |
| `flow_boundaries{}` | 各测量边界（制造 / 交付 / 自定义区间）的同口径统计（吞吐、平均 CT、P95 CT、CT 样本数、流动时间口径）；`replication_summaries[].mfg_*` 是单次复制的制造边界未舍入值，扫描与诊断共用同一份数据 |
| `demand_events_total` / `fulfilled_demand_total` / `on_time_events_total` | 需求事件数 / 即时满足事件数 / 按期交付事件数（跨复制**整数原值**）。扫描层据此对「即时满足率 / 按期率」按**未舍入原值**判定达标，避免展示字段 2 位小数舍入翻转阈值结论；历史结果缺字段时为 `null`，扫描层回退到展示字段 |
| `backorder_created_total` / `backorder_fulfilled_total` | 欠交发生 / 补交完成的整数合计（跨复制），欠交完成率按原值判定；历史结果缺字段时为 `null` |
| `backorder_cohort_demand_total` / `backorder_cohort_delivered_total` | 宽限期队列口径的入样需求数与已交付数（整数合计）。**入样为 0 时队列口径达成率必须为 `null`（证据不足），不得记 100%**；历史结果缺字段时为 `null` |
| `fg_wip_window_start` / `fg_wip_window_end` / `fg_net_drawdown_units` | 统计窗口期初 / 期末成品库存与净消耗件数（`max(0, 期初 − 期末)`），用于识别「靠吃掉期初成品库存暂时达标」的扫描点 |
| `sustained_capacity_warning` | 稳态可持续产能不足警示：窗口内因消耗期初库存看似达标、长期产能不足时为 `true` |
| `wip_cap_mode` / `wip_cap_units` / `conwip_active_max_units` / `conwip_blocked_starts` / `conwip_trimmed_units` | CONWIP 受控投料回执：模式（`none` / `conwip`）、制造边界内在制品上限、通行卡占用历史峰值（应始终 ≤ 上限）、入口放行被拦截次数、t=0 超限被裁剪件数；未开启时除模式外均为 `null` |

### 4.1 WIP 控投扫描与流动诊断的 Batch C 新增字段

| 字段 | 说明 |
| :--- | :--- |
| `WipSweepPointOut.meets_targets` | 后端**统一达标结论**（`bool \| null`），与推荐区间筛选严格共用同一份判定（按未舍入原值比较）；历史结果缺字段时为 `null`，前端回退本地重算 |
| `WipSweepPointOut.reject_reason` | 未通过时的简洁中文原因（通过为 `null`）。展示百分数因四舍五入看似达标而未舍入原值不足时（如 23749/25000 = 94.996% < 95%），原因中显式带出 **3 位小数原始率与分子 / 分母**；交付类未达标与逐点可持续供给不足同时存在时全部列出 |
| `WipSweepPointOut.ct_sample_scope` | 流动时间观测样本来源：`good_only`（合格离界样本）/ `all_exits_fallback`（**无合格样本时回退全部离界样本，含报废件**，不得当作客户产品流动时间，如全报废场景）/ `none`（无观测样本或停滞点） |
| `WipSweepPointOut.th_ci95` / `ct_ci95_days` | **基于复制均值的 95% 置信区间半宽**；`ct_mean_days` / `ct_p95_days` 是多次复制**合并观测样本**的均值与 P95，两者口径不同，不得互相替代；有效复制 < 2 次时置信区间为 `null`（不得显示 `± 0`） |
| `CurveApplicabilityOut.forced_extrapolation` / `forced_warning` | 受限拓扑（`level == "restricted"`）下 `force_curves=true` **实际输出外推曲线**时为 `true`，并给出专门中文警告：本次曲线为显式强制外推输出，仅供专家复核，不得直接用于现场投料或产能决策；未强制外推时为 `false` / `null` |
| 逐点实际可持续供给护栏（扫描层行为） | 目标所需供给 = 需求 × 目标%；实测吞吐低于该值**且**伴随成品库存净消耗的点不计入推荐区间（短期交付达标时打 `sustained_capacity_warning`）；零产能（静态产能与实产均为 0）时禁止任何正目标推荐；吞吐已达目标所需供给的点不受拦截 |

---

## 5. VSM 4.0 信息流模型与评分（Phase 3 · `GET / PUT /api/alternatives/{id}/vsm4`）

### 5.1 矩阵图谱结构（`Vsm4DiagramModel`）
| 字段 | 说明 |
| :--- | :--- |
| `lane_groups[]` | 泳道分组列表：`id`, `name`, `color`, `line_style`（`solid` 实线 / `dashed` 虚线）, `connector_shape`（`dot` / `square` / `diamond`）；支持新增、移动、重命名与删组 |
| `lanes[]` | 泳道列表：`id`, `group`（对应 `lane_groups[].id`）, `name`, `color`, `description`, `is_analog_waste`（是否纸面/员工人工浪费） |
| `columns[]` | 按主画布 `(X, Y)` 坐标同步全部工序与缓冲节点列（含未连线节点）：`node_id`, `label`, `node_type`, `operators`, `shifts`, `comment`, `attributes[]` |
| `columns[].attributes[]` | 列下挂 KPI 属性：`key`, `label`, `label_en`（英文/多语言名称）, `frequency`（`n` 未定义/`b` 按订单/`-` 每次执行/`a` 每单一次/`h` 每小时/`d` 每日/`w` 每周）, `recording_type`（`n` 未定义/`m` 人工/`a` 模拟/`s` 自动/`d` 数字）, `actual_value`（与主图逻辑隔离，手工维护值不被主图同步覆盖）, `hidden`（是否在矩阵视图隐藏且不计入成熟度统计） |
| `links[]` | 矩阵连线：`id`, `node_id`, `attr_key`, `lane_id`, `direction`（`input` 读取 / `output` 输出；同属性×泳道允许同时存在双向连线）, `style`（存储介质 `storage` 为 `solid` 实线，信息用途 `usage` 为 `dashed` 虚线）, `description`（单条连线说明） |

### 5.2 数字化成熟度汇总（`Vsm4Summary`）
| 字段 | 说明 |
| :--- | :--- |
| `digital_maturity_pct` | 数字化成熟度评分（%）：综合记录方式（`d` 1.0 / `s` 0.9 / `a` 0.45 / `m` 0.25）与非浪费数字介质连接情况计算 |
| `analog_waste_count` / `analog_waste_pct` | 涉及纸面/员工等人工浪费介质的 KPI 连接项数及其占比（%） |
| `total_kpis` / `recorded_kpis` | 信息流矩阵总 KPI 项数与已建立采集记录（`recording_type != 'n'`）的项数 |
| `digital_kpis` / `manual_kpis` | 自动/数字（`s`/`d`）与人工/模拟（`m`/`a`）KPI 数量 |
| `risk_findings[]` | 自动生成的中文信息断层与浪费风险诊断清单 |

---

## 6. 供应链韧性扰动分析（Phase 3 · `POST / GET /api/alternatives/{id}/resilience`）

### 6.1 扰动配置请求（`ResilienceRequest` & `DisruptionSpec`）
| 字段 | 说明 |
| :--- | :--- |
| `name` | 扰动情景名称 |
| `disruption.disruption_type` | 扰动类型：`supplier_outage`（供应商断供）、`machine_breakdown`（设备停机）、`demand_surge`（需求激增）、`transport_delay`（运输延误） |
| `disruption.target_node_id` | 冲击目标节点 ID |
| `disruption.start_day` / `duration_days` | 扰动触发起始天数（含）与持续天数 |
| `disruption.severity` | 冲击强度系数（停机/断供比例 `0–1`，或需求/延误倍率 `>1`） |
| `sim_days` / `warmup_days` / `replications` / `base_seed` | 基线与扰动对比共享的 DES 参数（同随机种子） |

### 6.2 韧性评估结果（`ResilienceResult` & `ResilienceScenarioOut`）
| 字段 | 说明 |
| :--- | :--- |
| `baseline_daily_throughput` / `disrupted_daily_throughput` | 基线与扰动场景下的平均日产出（件/天） |
| `baseline_service_level_pct` / `disrupted_service_level_pct` / `service_level_drop_pct` | 基线服务水平、扰动后服务水平及降幅（%） |
| `total_lost_units` | 扰动导致的总累计损失件数（件）：自扰动起始日起，每日按统一无重复口径 `max(0, baseline_output - disrupted_output, disrupted_stockouts - baseline_stockouts)` 累加 |
| `time_to_survive_days` | 生存时间（TTS，天）：扰动发生后系统尚未出现明显交付受阻（产出维持 `>= 94%` 基线且缺货不超过 `max(5, 2% × 日需求)`）的持续天数；若全程未被击穿则等于扰动持续期 |
| `time_to_recover_days` | 恢复时间（TTR，天）：从扰动开始到最后一天交付受阻为止所需恢复天数（至少 `0.5` 天，未受击穿则为 `0` 天） |
| `resilience_score` / `risk_level` | 综合韧性评分（`0–100`）与风险分级（`>= 80` 且服务降幅 `<= 5%` 为 `低风险`，`>= 55` 为 `中风险`，其余 `高风险`）；计算公式：`0.50 × max(0, 100 - 服务降幅 × 2.2) + 0.35 × min(100, 受扰产出/基线产出 × 100) + 0.15 × max(0, 100 - TTR × 6.0)` |
| `score_breakdown[]` | 韧性评分透明化三因子构成明细（含因子名称、权重、原始观测指标、子项得分、加权贡献与计算公式） |
| `target_node_label` | 冲击目标节点显示名称 |
| `recovery_series[]` | 按天记录 `day`, `baseline_output`, `disrupted_output`, `baseline_wip`, `disrupted_wip`, `disrupted_stockouts` 的恢复曲线 |

---

## 7. 多方案 DES 仿真并排对比（`POST /api/projects/{id}/compare-simulations`）
| 字段 | 说明 |
| :--- | :--- |
| `items[].from_cache` | 是否直接复用已保存的最新 `SimulationRun` 缓存（`use_latest_saved=false` 时全部同参重算） |
| `items[].result` | 对应方案完整 `SimulationResultOut` |
| `items[].delta_throughput` / `delta_service_level_pct` | 相对基线方案的日均产出与服务水平差值 |
| `items[].delta_lead_time_days` / `lead_time_reduction_pct` | 相对基线的仿真前置期变化及压缩百分比（%） |
| `items[].delta_wip_units` / `wip_reduction_pct` | 相对基线的仿真平均 WIP 变化及压缩百分比（%） |

---

## 8. 分析可视化与共享工人池扩展（中优先补强）

### 8.1 多产品独立时间梯（`VsmKpiOut.product_timelines[]`）
| 字段 | 说明 |
| :--- | :--- |
| `product_name` / `daily_demand` | 产品 SKU 名称与按配比或明细折算的日需求（件/天） |
| `total_va_sec` / `total_nva_sec` / `total_lead_time_days` | 该产品独立的增值总时间、非增值等待总时间与总前置期（天） |
| `va_ratio_pct` / `static_flow_grade` | 该产品独立的增值比（%）与静态流动等级 |
| `segments[]` | 该产品在度量区间内各节点的独立时间梯分段 |

### 8.2 跨工序共享工人池（`worker_pool` & `VsmKpiOut.worker_pool_metrics[]`）
| 字段 | 说明 |
| :--- | :--- |
| `data.totalWorkers` | 工人池配置总定员人数（DES 中映射为可同时上岗的操作员槽位数） |
| `data.sharedWorkerGroup` / `workingTimePortionPct` | 工序归属的共享工人池 ID 与占该池工时百分比（%）；归属共享池的工序不再在 `total_operators` 中重复计人 |
| `allocated_pct` / `required_headcount` / `overloaded` | 已分配占比之和、折合需求人数及是否超载（`allocated_pct > headcount * 100` 时触发 `worker_overload` 告警） |

### 8.3 韧性应对策略对比（`POST /api/alternatives/{id}/resilience/compare-strategies`）
| 字段 | 说明 |
| :--- | :--- |
| `items[].strategy_kind` | 对比策略类型：`none`（无对策基准）、`extra_safety_stock`（安全库存与缓冲放大 `param` 倍）、`dual_sourcing`（双源备援分担 `param` 比例冲击）、`overtime_recovery`（受扰阶段工作时长放大 `param` 倍） |
| `items[].saved_units_vs_none` / `score_gain_vs_none` | 相对 `none` 无对策情境挽回的产出件数与提升的韧性评分 |

---

## 9. 参数来源标注与稳态公式偏差主动提示

### 9.1 节点数据来源（`data.dataSource` & `VsmKpiOut.data_source_summary`）
| 字段 | 说明 |
| :--- | :--- |
| `data.dataSource` / `data.dataSourceNote` | 参数来源分类：`system_export`（ERP/MES/WMS 系统导出）、`stopwatch`（现场秒表/录像实测）、`estimate`（经验估算）；附加来源说明备注 |
| `data_source_summary` | 已连入物料流参数节点的来源数量汇总及 `estimate_ratio_pct`（估算与未标注占比 %） |

### 9.2 稳态排队与批次公式偏差提示（`formula_deviations[]`）
| 编码 (`code`) | 触发条件与提示内容 |
| :--- | :--- |
| `high_changeover_mix` | 单件换型分摊 $\ge 15\%$ 有效周期、多产品高频率换型（`EPEI <= 0.5 天`）或换型矩阵极差比 $\ge 2.0$，提示批次均摊公式对有效周期与前置期的偏差范围（`±15%–35%`） |
| `non_steady_state` | 负荷率 $\ge 85\%$、超节拍发散、共享工人池紧缺/超载或跨工序班次工时差距过大，提示稳态利特尔法则在非稳态拥堵下的低估范围（`20%–60%` 或 `>50%`） |
| `severe_blocking` | 极窄有限缓冲容量（`< 0.15 天`需求）或紧耦合相邻工序下游显著偏慢，提示未计入上游阻塞传导时的理论产能高估风险（`10%–25%`） |
| `estimate_heavy` | 估算/未标注节点占比 $\ge 50\%$ 时给出输入不确定度提示 |
| `des_severe_blocking` / `des_non_steady_state` / `des_high_changeover` | 仿真引擎依据实测阻塞率（`>= 12%`）、P95 长尾拖尾或换型工时占比（`>= 15%`）主动核验的静态偏差范围 |
