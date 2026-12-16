---
name: vsmtool-modeling
description: 通过 VSMTool 本地 MCP Server 创建、修改、静态校核、离散仿真、多方案对比与韧性评估价值流图（VSM）模型时使用。
---

# VSMTool MCP 建模与分析规范

本技能指导 AI 通过 `vsmtool` MCP Server 直接读写本地 SQLite 数据库（`output/vsmtool.db`），并与本地 Web 画布实时共享数据。

## 标准建模与验证闭环

1. **检索既有项目与基线**：先调用 `list_projects` 与 `get_alternative` 确认是否已有目标产线项目或参考模板，避免重复建表。
2. **创建或派生改善方案**：
   - 新产线建模：调用 `create_vsm_project` 创建项目与初始主基线（`is_main=True`）。未填写节点坐标时，`auto_layout=True` 会按拓扑分层自动排版。
   - 既有产线改善：严禁直接覆盖主基线；必须先调用 `clone_alternative` 派生新候选方案（`is_main=False`），再调用 `patch_alternative_graph` 做节点/连线增删改或整图替换。仅当用户明确要求修改现状主图时才传 `allow_edit_main=True`。
3. **强制静态 KPI 与结构告警校核**：每次建模或改动后，核对返回的 `kpis`（`takt_time_sec`、`total_lead_time_days`、`va_ratio_pct`、`bottleneck_label`、`theoretical_daily_capacity`）以及全部 `warnings` 与 `formula_deviations`。
4. **离散仿真与多方案对比验证**：涉及在制品排队阻塞、随机停机（MTTR/可用率）、良率返修或交付服务水平结论时，必须调用 `run_discrete_simulation` 与 `compare_alternatives`（`include_simulation=True`）实测，禁止把静态计算值当作动态仿真结果。
5. **断链韧性与导出交付**：需要抗风险评估时调用 `run_resilience_analysis`（可开启 `compare_strategies=True` 横向比较安全库存、双源备援与临时加班）；需向用户交付文件时调用 `export_alternative_artifact` 导出至 `output/` 目录。

## 图谱节点与连线关键字段

- **常见节点 `type`**：
  - 物料流主体：`supplier`、`inventory`、`supermarket`、`fifo_lane`、`process`、`assembly_process`、`lead_process`、`transport_node`、`internal_transport`、`customer`
  - 控制与辅助：`control`、`heijunka`、`worker_pool`、`kaizen`、`comment`
- **常用节点 `data` 字段**：
  - 工序（`process` / `assembly_process`）：`label`、`cycleTimeSec`（秒）、`changeoverTimeSec`（秒）、`batchSize`、`machines`、`operators`、`uptimePct`（0–100）、`yieldPct`（0–100）、`bomMultiplier`、`foreignOccupiedPct`、`dataSource`（`system_export` / `stopwatch` / `estimate`）、`dataSourceNote`
  - 仓储/缓冲（`inventory` / `supermarket` / `fifo_lane`）：`label`、`quantity`、`maxCapacity`、`safetyStock`、`dataSource`
  - 供应商（`supplier`）：`label`、`deliveryFrequencyDays`、`batchSize`、`reliabilityPct`
  - 外部/内部物流（`transport_node` / `internal_transport`）：`label`、`transportTimeMin`、`roundTripMin`、`vehicles`、`carrierCapacity`
- **连线 `data.flowKind`**：`push`、`pull`、`fifo`、`transport`、`info_electronic`、`info_manual`

## 工程约束与汇报门控

- **参数来源透明**：AI 未获用户提供明确数据时，节点会被自动标注 `dataSource: "estimate"`。向用户汇报时必须明确列出哪些节点/参数属于默认估算，提示现场秒表或系统导出校准。
- **告警如实透传**：必须向用户完整传达 `warnings`、`formula_deviations` 与 `warmup_warning`，不得隐去结构断链或稳态公式偏差提示。
- **人机权责边界**：AI 负责生成模型、运行定量仿真与对比改善效果；是否将候选方案设为主线执行、调整现行班制与库存策略，由人最终拍板。
