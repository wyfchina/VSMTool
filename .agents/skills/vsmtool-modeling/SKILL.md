---
name: vsmtool-modeling
description: 通过 CHAGE and ASKA 本地 MCP Server 创建、修改、静态校核、离散仿真、流动诊断、多方案对比与韧性评估价值流图（VSM）模型时使用。
---

# CHAGE and ASKA MCP 建模与分析规范

本技能指导 AI 通过 `vsmtool` MCP Server 直接读写本地 SQLite 数据库（`output/vsmtool.db`），并与本地 Web 画布实时共享数据。

## 标准建模与验证闭环

1. **检索既有项目与基线**：先调用 `list_projects` 定位目标项目与方案 ID；大型或复杂产线优先使用 `list_alternative_nodes` + `get_node_detail` 渐进式查看局部结构，仅在需要完整画布 JSON 时调用 `get_alternative`。
2. **创建或派生改善方案**：
   - 新产线建模：调用 `create_vsm_project` 创建项目与初始主基线（`is_main=True`）。未填写节点坐标时，`auto_layout=True` 会按拓扑分层自动排版。
   - 既有产线改善：严禁直接覆盖主基线；必须先调用 `clone_alternative` 派生新候选方案（`is_main=False`），再调用 `patch_alternative_graph` 做节点/连线增删改或整图替换。仅当用户明确要求修改现状主图时才传 `allow_edit_main=True`。
3. **强制静态 KPI 与结构告警校核**：每次建模或改动后，核对返回的 `kpis`（`takt_time_sec`、`total_lead_time_days`、`va_ratio_pct`、`bottleneck_label`、`theoretical_daily_capacity`）以及全部 `warnings` 与 `formula_deviations`。
   - **顶层节拍的工时来源**：`takt_time_sec` 的分子取 `takt_available_sec_per_day`（来源见 `takt_basis`）：客户节点绑定班次日历时为该日历的日有效工时（多个客户节点绑定不同日历时按各节点日需求加权，均无需求时取最小值），未绑定时为方案级 `available_time_sec_per_day`；离散仿真的客户到达节拍仍按方案级工时，两者不要混用。
4. **离散仿真与渐进式诊断**：
   - 涉及排队阻塞、随机停机（MTTR/可用率）、良率返修或服务水平结论时，调用 `run_discrete_simulation`（默认 `include_timeseries=False` 以精简主上下文，完整时序会自动写入数据库）与 `compare_alternatives`（`include_simulation=True`），禁止把静态计算值当作动态仿真结果。
   - 需要追查具体瓶颈原因、阻塞/饥饿/返工排行、缓冲断货/低于 `safetyStock` 区间或哪几天产出异常时，优先调用 `query_simulation_summary` 与 `diagnose_simulation_timeseries` 获取确定性 Python 聚合结果，避免在主上下文中重复跑仿真或手算长数组。
5. **流动诊断（工厂物理学 V1.2）**：需要回答「当前在制品处在什么水平、离理想临界在制品多远、瓶颈有效产能上限是多少、波动把排队放大了多少」时，调用 `diagnose_flow_physics`（`alternative_id` 必填，`boundary` 默认 `manufacturing`，默认取最新一条仿真记录；`include_curves` 默认 False，为 True 时**只控制是否在返回体中携带** `curves` 三基准曲线采样点，不再隐式绕过受限拓扑门禁；`force_curves` 默认 False，仅在受限拓扑下显式强制输出曲线供专家复核；`include_all_processes` 默认 False，`process_variability` 只给前 5 道工序）。读结果时必须遵守：
   - `core` 中的 `wip_units`、`ct_days`、`th_per_day` 与 `t0_eff_days`、`rb_per_day`、`w0_units` 同属一个计量边界（缓冲排队 + 在机件，折算成品等价件），可以互相比较；不要把仿真结果里的 `avg_wip_units`（仅缓冲排队）与之混用。`core.th_per_day` 是**合格品**吞吐。
   - 计量单位：自定义子段内部无装配且内部 BOM 配比均为 1 时，按**该子段实际零件单位**计量（`unit_basis_note` 会写明），此时 `core.boundary_demand_per_day` 与成品客户需求不同，汇报时必须说明用的是哪一个。
   - **换算工时统一**：`effective_available_time_sec_per_day` 是本次诊断实际使用的每日有效工作时间，唯一规则为**该次仿真实际采用的有效工时优先**（结果字段 `daily_working_sec` → 输入快照记录的班次覆盖工时 → 画布可用工时），r_b、T₀ 与吞吐 / 流动时间换算都以它为准；不得自行用画布可用工时换算。
   - **先守恒、后利特尔**：先看 `flow_balance.status`。`imbalanced` 表示期末在制品 ≠ 期初 + 流入 − 合格流出 − 报废流出，此时计量口径存疑，`littles_law` 只会给 `inconsistent`，不得据此评价在制品高低；`skipped_incompatible_units` 表示边界内含装配合流或 BOM 配比 ≠ 1，投入与产出单位不同，守恒与利特尔都不检验。
   - `littles_law.status` 不是 `consistent` 时，只能说明非稳态（`transient_drift`）、证据不足（`insufficient_evidence`）、口径无法检验（`skipped_static` / `skipped_inferred_ct` / `skipped_legacy_sim` / `skipped_incompatible_units`）或不一致（`inconsistent`），不得据此下「在制品过高 / 过低」的结论。
   - **证据质量与结论可信度分离**：`ct_sample_coverage` 低于 0.9（阈值常量 `CT_COVERAGE_SUFFICIENT_THRESHOLD`）且没有在制品明显漂移的直接证据时，状态为 `insufficient_evidence`、`conclusion_reliable=false`，只能引用参考误差，**不得**表述为「系统处于稳态」；`evidence_quality` 为 `sufficient` / `limited` / `none`。
   - **无样本不给分位数**：有实测样本时平均 / P50 / P95 取实测；无样本有流出时平均 CT 由利特尔反推（`lead_time_basis = inferred_littles_law`），P50 / P95 为 `null`；无样本无流出时全部为 `null`。缺少样本的合格品流动时间不会用全部离界件兜底，汇报时不得编造 P95。
   - 三类口径分别保留：`flow_balance.good_throughput_per_day`（合格品）、`scrap_out_per_day`（报废流出）、`outflow_per_day`（全部离界）以及 `avg_ct_good_days` / `avg_ct_scrap_days` / `avg_ct_all_days` 与样本量 `ct_sample_good_count` / `ct_sample_scrap_count` / `ct_sample_all_count`，不得互相替代；允许某一类没有有效样本。
   - `core.in_process_basis` 区分在机件来源：`simulation`（实测）/ `static_estimate`（按吞吐 × T₀ 推算）/ `unavailable`（复杂网络不估算）/ `legacy`（旧口径历史结果，未统计在机件）。`ct_days`、`ct_p95_days` 可能为 `null`（无样本或静态口径），此时不得编造数值。
   - `boundary_fallback_reason` 非空表示当前请求的区间与该次仿真的度量区间不一致（已回退静态估算），不得把全线统计当作子段结果；需要子段实测值时，把画布上的度量起点 / 终点设为该子段后重新运行仿真。
   - 输入版本隔离：`static_basis` 为 `snapshot` / `fingerprint_matched` / `current_unverified` 时，按 `input_changed_reasons` 与 `data_source_note` 如实说明静态基准的输入来源；`simulation_graph_changed` 为真时说明仿真基于旧图谱，须先重跑。旧统计口径的历史结果不会被当作新口径结果复用，需重新仿真后再比较。
   - **旧口径（legacy）结果只作历史展示**：`core.in_process_basis == "legacy"` 时，`benchmark_at_current_wip` 为 `null`（不参与当前基准比较），且 `findings` 中不会出现 `over_release_high_wip` / `unbalanced_wip_starvation` / `downstream_blocking` / `under_wip_starvation` / `demand_constrained_excess_wip` 等依赖仿真工序统计的动态诊断（只保留基于当前画布静态指标的项目）；汇报时只能引用其历史原始指标，不得用于基准对照、瓶颈或饥饿判断。
   - **显式指定仿真记录**：`simulation_run_id` 指向的记录必须 `status == completed` 且结果非空，`running` / `failed` / 结果为空会直接报错并说明原因；不传时取最新一条已完成且有结果的记录。
   - **无快照且未核验时禁止跨版本混算**：`static_basis == "current_unverified"`（无输入快照且指纹失配 / 无法核验）时，响应**不使用**该次仿真的运行点，全部指标按当前画布静态估算；此时不得引用跨版本的 TH/r_b、WIP/W₀、基准优劣评级或依赖两套输入的诊断。`run_discrete_simulation`（`save_run=True`）现已同时保存输入快照与指纹，历史记录可被核验。
   - 统计窗口：诊断指标按半开窗口［预热结束，仿真结束）计数，仿真结果里的历史字段仍按旧窗口统计；同一次仿真出现小幅差异属正常，汇报时按 `metric_definitions` 与窗口口径说明，不得把两个口径混为一谈。
   - `applicability.level` 为 `restricted` 时不得引用基准对照（此时 `benchmark_at_current_wip` 为空），应按 `suggested_subrange` 改用串联子段，或如实说明该拓扑不适合单品种串联基准；为 `reference` 时必须注明「仅作参考」。
   - **三基准曲线（V1.2）**：`include_curves=True` 时 `curves` 为 40–60 个采样点（含 `W0` 与当前在制品插点；按对数等比采样，拐点附近更密），字段为 `wip` / `th_best` / `th_pwc` / `th_worst` 与对应 `ct_*_days`；`applicability.level == "restricted"` 且未指定子区间时 `curves` 为空数组（除非显式 `force_curves=True`），不得据此判断曲线缺失是缺陷。受限拓扑下的 `suggested_subrange` 已按**真实子边界复核**，只给出复核后确实可用的子段；为 `null` 时表示不存在可直接套用单品种串联基准的子段，应改用离散仿真或 WIP 控投实验评估该拓扑。
   - **波动性与排队估算（V1.2）**：`process_variability` 每道工序给出 `cv0`（`cv0_source`：`stopwatch_samples` / `node_config` / `global_default`）、`cv_e` 与 `cv_e_breakdown`（`cv0_sq` / `breakdown_sq` / `changeover_sq`）、`cv_a`（`cv_a_source`：`simulation` / `static_linking` / `static_first_process`）、`utilization_pct`、`estimated_queue_sec`、`queue_share_pct`、`queue_unstable` 与实测 `sim_cv_a` / `sim_cv_e` / `sim_cv_d`。读法：
     - `queue_unstable == true`（利用率 ≥99%）时 `estimated_queue_sec` 为 `null`，只能表述为「排队发散」，不得给出排队时长数值。
     - 排队估算用多机台 Sakasegawa / Kingman VUT 稳态近似，属稳态近似而非仿真实测；汇报时必须说明口径，不得当作仿真结果。
     - `cv_a_source == "simulation"` 才是仿真实测；`static_linking` / `static_first_process` 为静态推算，供应商按批到货时首工序实测 `CV_a` 会因大量零间隔偏大；此时 `sim_cv_a_batch`（按批次到达波动，同一时刻到达的件归为一批）与 `sim_batch_size_mean`（平均批大小）可作对照，但排队估算仍按按件口径、未做批量折算，汇报时需提示。
     - 实测 CV 样本不足（<5）或均值为 0 时为 `null`，不得编造；首工序若统计窗口内没有预热后的到货事件，实测 `CV_a` 为空并回退「首工序默认」。
     - `utilization_sensitivity` 是主放大工序（排队估算最重 → 瓶颈 → 利用率最高）的利用率–排队时长曲线，用于说明排队随利用率非线性陡增，不得当作多工序对比。
   - **V1.2 新增诊断码**：`variability_queue_amplification`（利用率 ≥85% 且（`cv_e >= 0.5` 或 排队 ≥2 倍有效加工）；利用率 ≥95% 或 排队 ≥4 倍为 high）与 `lead_time_tail_risk`（实测口径下 `p95 / avg >= 1.8`）。两者都依赖波动性口径，汇报时与 `process_variability` 一起说明。
   - **波动性输入取自该次仿真的输入快照**：节点上的秒表样本 `fieldCtSamplesSec` 或手工 `processCtCv` 改动后，需重新运行仿真，诊断才会按新快照采用；否则仍按旧快照口径计算，不得据此断言「秒表样本未生效」。
6. **断链韧性与导出交付**：需要抗风险评估时调用 `run_resilience_analysis`（可开启 `compare_strategies=True` 横向比较安全库存、双源备援与临时加班）；需向用户交付文件时调用 `export_alternative_artifact` 导出至 `output/` 目录。

## 图谱节点与连线关键字段

- **常见节点 `type`**：
  - 物料流主体：`supplier`、`inventory`、`supermarket`、`fifo_lane`、`process`、`assembly_process`、`lead_process`、`transport_node`、`internal_transport`、`customer`
  - 控制与辅助：`control`、`heijunka`、`worker_pool`、`kaizen`、`comment`
- **常用节点 `data` 字段**：
  - 工序（`process` / `assembly_process`）：`label`、`cycleTimeSec`（秒）、`changeoverTimeSec`（秒）、`batchSize`、`machines`、`operators`、`uptimePct`（0–100）、`yieldPct`（0–100）、`mttrSec`（秒，V1.2 波动性优先读取；`mttrMin` 兼容）、`bomMultiplier`、`foreignOccupiedPct`、`dataSource`（`system_export` / `stopwatch` / `estimate`）、`dataSourceNote`；V1.2 波动性可选字段：`fieldCtSamplesSec`（现场秒表净加工样本，秒，≥3 个正样本时自动算 `CV_0`）、`processCtCv`（手工指定净加工波动 `CV_0`）
  - 仓储/缓冲（`inventory` / `supermarket` / `fifo_lane`）：`label`、`quantity`、`maxCapacity`、`safetyStock`、`dataSource`
  - 供应商（`supplier`）：`label`、`deliveryFrequencyDays`、`batchSize`、`reliabilityPct`
  - 外部/内部物流（`transport_node` / `internal_transport`）：`label`、`transportTimeMin`、`roundTripMin`、`vehicles`、`carrierCapacity`
- **连线 `data.flowKind`**：`push`、`pull`、`fifo`、`transport`、`info_electronic`、`info_manual`

## 工程约束与汇报门控

- **参数来源透明**：AI 未获用户提供明确数据时，节点会被自动标注 `dataSource: "estimate"`。向用户汇报时必须明确列出哪些节点/参数属于默认估算，提示现场秒表或系统导出校准。
- **易混淆指标严格区分**：严禁混用 `scrap_units`（报废不可恢复件数）与 `rework_units`（返工回流件数）；严禁混用 `working_pct`（含外部订单的总加工占比）与 `internal_working_pct` / `foreign_working_pct`；严禁把 `static_daily_capacity`（静态理论日产能）当作 `avg_daily_throughput`（仿真实际日均产出）或 `customer_daily_shipments`（客户实际日发运量）。
- **告警如实透传**：必须向用户完整传达 `warnings`、`formula_deviations` 与 `warmup_warning`，不得隐去结构断链或稳态公式偏差提示。
- **流动诊断的汇报口径**：向用户汇报流动诊断时，用业务语言说明「实际吞吐 / 平均在制品 / 平均流动时间」与「原始流程时间（T₀）/ 瓶颈有效产能上限 / 理想临界在制品（W₀）」的差距，并先说明流量守恒是否成立、流动时间样本覆盖率与证据质量是否足够（`insufficient_evidence` 时不得表述为稳态）；无样本时不得给出 P50 / P95；不得给出「综合健康分数」或「应砍掉 X% 库存」这类结论；多品种、专用支路或含装配合流的图，必须同时说明 `rb_basis`（`mix_fixed_ratio` / `min_fallback`）与 `t0_basis` 的口径限制，不得把单一「全厂日产能」当作承诺值。
- **连续缓冲区（缓冲 → 缓冲）自动投料（V1.2 T2.0 起已支持）**：缓冲直接连到下一个缓冲时，转移落地后会立即触发下游工序取料，不再需要保留「工序 → 缓冲 → 工序」的常规连接；到达缓冲的件仍只记录一次、流量守恒照常检验。历史仿真结果按当时引擎版本保存，跨版本比较前需重新运行仿真。
- **CONWIP 受控投料（V1.3 T3.1）**：仿真配置 `wip_cap_mode="conwip"` 时必须同时给出正数 `wip_cap_units`（制造边界内在制品上限，边界计量单位），缺上限会直接报错，**不会**静默退化为关闭；默认 `"none"` 与历史结果逐位一致。读结果时：
  - 通行卡覆盖**制造边界内**在制品（与流动诊断、`W_0` 同口径，排除外协件），只在工件**跨越制造边界进入**时门控；完工出界、报废出界、装配合流消耗件、工件落在边界外时释放。
  - `conwip_active_max_units` 应始终 ≤ `wip_cap_units`；`conwip_blocked_starts` 为入口被拦截次数；`conwip_trimmed_units` 为 t=0 初始在制品超限被裁剪的件数（裁剪期不计入峰值）。
  - 已知限制（必须随结论一起说明）：① 装配合流按 `1 / proc_unit_factor` 计入通行卡占用，口径偏保守，可能略微低估装配网络利用率；② 装配合流叠加过小上限可能**停滞**（某支路占满全部通行卡 → 另一支路无法进料 → 装配无法开工 → 无释放），属共享通行卡池的固有性质，此时统计期内进入量与产出为 0，**不得**当作有效产能；③ 多输入工序按实际取料来源判断是否需要通行卡（普通工序取第一个可开工的缓冲，只有它跨边界进入才需卡；装配合流仍按「任一支路在边界外即需卡」保守处理）。需要精确评估时优先使用无合流串联子段。
- **WIP 控投扫描实验（V1.3 T3.2–T3.4）**：需要回答「制造边界内在制品上限取多少，既达标又不断料」时，调用 `run_wip_sweep_experiment`（`alternative_id` 必填；`wip_points` 为 1 ~ 1000000 的**整数**、最多 30 个（REST / MCP / 引擎三入口一致拒绝布尔、字符串与小数），留空按 W₀ 倍数自动生成；`target_service_level_pct` 默认 95；`target_otd_pct` 可空；`target_final_delivery_rate_pct` 可空（补交口径达成率目标，须开启欠交补交，未给出时行为与既有口径完全一致）、`backorder_grace_days` 默认 3（须小于统计窗口 = `sim_days − warmup_days`）、`min_backorder_clear_rate_pct` 默认 80；`sim_config` 各扫描点共用且 `wip_cap_mode` 须保持 `none`）。该工具**同步执行、结果不落库**（`saved=false`），长扫描请改用 Web 端「WIP 控投实验」面板（可看进度、可取消、可一键建方案）。读结果时必须遵守：
  - 扫描固定按**制造边界**计量（`boundary == "manufacturing"`）；`avg_wip_observed` 是制造边界时间平均在制品，与 `w0_units` 同口径，图表横轴取该值而非 `wip_cap`。
  - `service_level_pct` 是**即时满足率**（欠交补交不计入）；需要含补交口径时看 `final_delivery_rate_pct`，两者不得混用。
  - 给出 `target_final_delivery_rate_pct` 时启用**补交口径目标**（宽限期队列口径）：只统计发生时刻 ≤ 统计期末 − `backorder_grace_days` 的需求事件，队列内到期末仍未补交的欠交计入未达成，因此数值不受统计窗口末端截断影响（末端停机造成的欠交不计入，宽限期结束仍未清完的旧欠交照常计入）；`backorder_grace_days == 0` 时 `final_delivery_rate_cohort_pct` 与 `final_delivery_rate_pct` 相同。该目标与 `service_level_pct`、`target_otd_pct` **同时满足**才算达标；`backorder_incomplete == true` 的点欠交完成率（`backorder_fulfilled_units ÷ backorder_created_units`，无欠交记 100%）低于门槛，不计入推荐区间，**不得**当作有效产能。`sim_config.enable_backorder == false` 时给出该目标会直接报错，不会静默换口径。
  - `th_mean` / `th_ci95` 是各复制合格品日均吞吐的均值与**基于复制均值的 95% 置信区间半宽**；`ct_mean_days` / `ct_p95_days` 是多次复制**合并观测样本**的均值与 P95，`ct_ci95_days` 是**基于复制均值的 95% 置信区间半宽**（不是分位数区间，两者不得混用）；**有效复制不足 2 次时置信区间为空（`null`）**，不得显示 `± 0`，也不得据此宣称区间收敛。
  - 流动时间样本来源看 `ct_sample_scope`：`good_only`（合格离界样本）/ `all_exits_fallback`（无合格样本时回退**全部离界样本，含报废件**，不得当作客户产品流动时间，例如全报废场景）/ `none`（无观测样本或停滞点）。
  - `stalled == true` 的点是**停滞点**（统计期内制造边界既无进入也无合格离界），不计入推荐区间，**不得**当作有效产能（见上一条 CONWIP 的限制 ②）。
  - `recommendation`：`wip_cap_low` 是满足目标的最小上限；`wip_cap_high` 只沿**连续达标**的已测扫描点向上取，遇到首个停滞 / 不达标点立即停止，且在向上取整的 20% 缓冲裕度内取**连续达标的最大实测上限**——**上界一定是已实际仿真且达标的点**；`target_achievable == false` 时 `wip_cap_low` / `wip_cap_high` 均为 `null`，只能引用 `reason`，**不得编造推荐上限**。
  - 逐点达标结论以 `meets_targets` 为准（与推荐区间筛选严格同源，按**未舍入原值**比较），未通过原因看 `reject_reason`；展示百分数因四舍五入看似达标而原值不足时（如 94.996% < 95%），原因中带出 3 位小数原始率与分子 / 分母。**不得**用页面展示的舍入百分数自行重算达标结论。
  - 逐点实际可持续供给护栏：实测吞吐低于「目标所需供给 = 需求 × 目标%」且伴随成品库存净消耗的点（吃老本），即使短期交付达标也**不计入推荐区间**、不得作为一键建方案依据；零产能（静态产能与实产均为 0）时禁止给出任何正目标推荐。吞吐已达目标所需供给的点不受此拦截。
  - 瓶颈迁移看 `bottleneck_shifts`，口径提示看 `notes`，字段口径以返回的 `metric_definitions` 为准。
- **人机权责边界**：AI 负责生成模型、运行定量仿真与对比改善效果；是否将候选方案设为主线执行、调整现行班制与库存策略，由人最终拍板。
