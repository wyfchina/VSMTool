# CHAGE and ASKA（VSMTool）独立验证缺陷整改任务单

> 本文档基于 2026-12-27 第三方独立验证报告（`output/independent-verification-report.md`，3 项 P0、9 项 P1、4 项 P2）及源码复核结果编写，面向开发 Agent 直接执行。

---

## 0. 执行约束与仓库卫生红线

1. **参照材料**：动手前先阅读 `output/independent-verification-report.md` 及对应取证日志（`output/verify_tmp/audit1227/score.log`、`math.log`、`sweep.log`、`api.log`、`extra.log`、`check2.log`、`legacy.log`、`norm.log`、`ui.log`）。
2. **禁止破坏既有基线与历史兼容**：
   - `SimulationResultOut.avg_wip_units` 继续保持既有纯缓冲排队口径不变。
   - 所有新增 Schema 字段必须提供兼容默认值（`None` 或兼容值），确保旧版 SQLite / 45d2eaa 导出 JSON 经 `_load_stored_sim_result` 加载零报错。
   - 不得新增任何第三方 Python 运行依赖（`pyproject.toml` 依赖清单零变更）；不得修改 `data/` 目录；不得删除 `output/verify_tmp/audit1227/`（留供第三方复验对比）。
3. **隔离既有未提交更名改动**：
   - 当前工作区已有 24 个未提交的品牌更名文件（`VSMTool` → `CHAGE and ASKA`）与未跟踪文件 `docs/factory_phy.md`。
   - **严禁回滚或覆盖这 24 个更名文件**；若需提交，请将更名改动与本次缺陷整改拆分为独立 commit，不要混提。
4. **验证环境与命令**（Windows PowerShell 5.1，使用 `;` 衔接并检查 `$LASTEXITCODE`）：
   ```powershell
   $py = "C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe"
   & $py -m pytest -q
   & $py -m ruff check backend tests
   Push-Location frontend; npm.cmd run build; npm.cmd run typecheck:e2e; npm.cmd run e2e:fast; Pop-Location
   Push-Location mobile-field; npm.cmd run build; Pop-Location
   ```

---

## 一、第一批整改（Batch A：发布阻断清零）

**目标**：彻底解决 3 项 P0（P0-01 / P0-02 / P0-03）及与仿真/扫描强耦合的 5 项 P1（P1-01 / P1-02 / P1-03 / P1-05 / P1-06）与 1 项 P2（P2-02）。本批完成后再进入 Batch B。

### Task A1：WIP 扫描全口径统一至制造边界 + 单次复制置信区间修正（关闭 P0-01、P2-02）

- **涉及文件**：`backend/schemas.py`, `backend/sim_engine.py`, `backend/factory_physics.py`, `backend/mcp_server.py`, `frontend/src/types/vsm.ts`, `frontend/src/components/WipSweepPanel.tsx`
- **具体修改**：
  1. 在 `ReplicationSummaryOut` 新增制造边界逐复制未舍入字段（全部可选、默认 `None` 保历史兼容）：
     - `mfg_throughput_per_day: float | None = None`
     - `mfg_avg_ct_days: float | None = None`（合格离界件观测均值，无合格观测样本时回退全部观测样本均值，仍无观测样本时为 `None`）
     - `mfg_p95_ct_days: float | None = None`（仅存在观测样本时有效，否则 `None`）
     - `mfg_ct_sample_count: int = 0`
     - `mfg_lead_time_basis: Literal["observed", "inferred_littles_law", "no_output"] | None = None`
  2. `sim_engine.py` 在单次复制汇总时，基于制造边界（`mfg`）的精确统计窗口 `measure_days`、合格离界件数与观测 CT 样本填充上述字段，**不做提前 1 位小数舍入**；无观测样本或停滞时 `mfg_p95_ct_days = None`。
  3. `WipSweepPointOut` 调整字段类型以区分“未知/无样本”与“0”：
     - `th_ci95: float | None = None`
     - `ct_mean_days: float | None = None`
     - `ct_ci95_days: float | None = None`
     - `ct_p95_days: float | None = None`
     - `ct_lead_time_basis: Literal["observed", "inferred_littles_law", "no_output"] = "observed"`
  4. `factory_physics.py`（`run_wip_sweep_experiment`，约 L2373–L2394）：
     - `th_vals` 仅取各复制 `mfg_throughput_per_day`；点估计 `th_mean = float(mfg.throughput_per_day)`（不再取旧 `r.daily_throughput`）。
     - `ct_vals` 仅取各复制中 `mfg_lead_time_basis == "observed"` 且 `mfg_avg_ct_days is not None` 的值；点估计 `ct_mean_days` 优先取 `mfg.avg_ct_good_days`，无合格样本时取 `mfg.avg_ct_days`（停滞时为 `None`）；`ct_p95_days` 取合并观测样本 P95（优先 `mfg.p95_ct_good_days`，次选 `mfg.p95_ct_days`；无观测样本或停滞时严格为 `None`）。
     - `_ci95_halfwidth(vals)` 当 `len(vals) < 2` 时返回 `None`（绝不返回 `0.0`）。
  5. `WipSweepPanel.tsx`：
     - 当 `th_ci95` 或 `ct_ci95_days` 为 `null` 时，不显示 `± 0` 或 95% 置信带，明确展示单点估计并提示“仅 1 次复制（或有效样本不足 2 次），无法估计 95% 置信区间”。
     - 当 `ct_mean_days` / `ct_p95_days` 为 `null` 时显示 `—`（并在表头悬浮说明中注明 P95 为多次复制合并样本口径）。
- **核心验收**：
  - 5 道 360s 串联线（需求 80、上限 5、5 天预热 1 天、无波动无故障）：无论不设度量点、设 p2→p4、或设 p2 为 both，扫描返回均恒为 `avg_wip_observed = 5.0`、`th_mean = 80.0`、`ct_mean_days = 0.0625`、`ct_p95_days = 0.0625`；
  - 停滞点 `ct_p95_days is None`；单次复制 `th_ci95 is None` 且 `ct_ci95_days is None`。

### Task A2：欠交完成率原值判定 + 空宽限队列证据不足拦截（关闭 P1-01、P1-02）

- **涉及文件**：`backend/schemas.py`, `backend/sim_engine.py`, `backend/factory_physics.py`, `frontend/src/types/vsm.ts`, `frontend/src/components/WipSweepPanel.tsx`
- **具体修改**：
  1. `SimulationResultOut` 新增未舍入原始整数字段（默认值 `None`）：
     - `backorder_created_total: int | None = None`（跨复制累计欠交发生件数）
     - `backorder_fulfilled_total: int | None = None`（跨复制累计补交完成件数）
     - `backorder_cohort_demand_total: int | None = None`（跨复制宽限期队列需求事件总数）
     - `backorder_cohort_delivered_total: int | None = None`（跨复制宽限期队列已交付总数）
  2. `sim_engine.py`（L3555–L3558、L3751–L3755）：
     - 当 `agg_cohort_demand == 0` 时，`final_delivery_rate_cohort_pct = None`（**严禁赋 `100.0`**）。
     - 保留展示用的 1 位小数均值字段 `backorder_created_units` / `backorder_fulfilled_units` 兼容旧消费者，同时输出精确整数合计 `backorder_*_total`。
  3. `WipSweepPointOut` 新增：
     - `backorder_cohort_demand_units: float | None = None`（队列需求平均事件数，便于界面披露入样量）
     - `backorder_cohort_insufficient: bool = False`（当启用补交目标且 `agg_cohort_demand == 0` 时为 `True`）
  4. `factory_physics.py`（L2380–L2425）：
     - 欠交完成率改用未舍入整数合计计算：`raw_clear_rate = (bo_fulfilled_total / bo_created_total * 100.0) if bo_created_total > 0 else 100.0`（旧记录缺 total 字段时才回退均值字段）；`backorder_incomplete` 在**舍入前**按 `raw_clear_rate < min_backorder_clear_rate_pct - 1e-9` 判定，展示字段最后再 `round(raw_clear_rate, 2)`。
     - 同步核对即时满足率、按期率、补交队列达成率的阈值比较，确保精确边界（如 `28/35 = 80.0%` 对标 `80.0%`）不被提前舍入翻转。
     - `_meets(point)` 增加门禁：若 `point.backorder_cohort_insufficient` 为 `True` 或启用补交目标时 `final_delivery_rate_cohort_pct is None`，必须返回 `False`；全部点因此排除时，推荐不可达并说明“当前统计窗口与宽限期组合下无符合条件的需求样本（入样 0 笔），证据不足”。
  5. `WipSweepPanel.tsx`：表内明确区分“无欠交（无需补交）”与“队列样本为 0（证据不足）”，展示入样需求数与期末未清量。
- **核心验收**：
  - 3 次复制累计欠交 35、补交 28（80.00%），门槛 80% 时必须放行；
  - 需求 1、预热 1.1 天、总长 5 天、宽限 3.8 天（队列 0 笔）时，`final_delivery_rate_cohort_pct is None`、`backorder_cohort_insufficient is True`、`target_achievable is False`。

### Task A3：消除预热期静默截断，统一窗口校验（关闭 P1-03）

- **涉及文件**：`backend/schemas.py`, `backend/sim_engine.py`
- **具体修改**：
  1. 在 `SimulationConfigIn` 增加 `@model_validator(mode="after")`：强制 `warmup_days < sim_days`（否则抛 `ValueError("预热天数必须小于总仿真天数")`）。
  2. 移除 `sim_engine.py` 中所有静默把 `warmup_days` 截断为 `sim_days * 0.8` 的代码（包括 `_run_single_replication` L1406 与 `run_discrete_simulation` L3563 / L3606 等全部位置），统一严格使用 `warmup_sec = config.warmup_days * avail_sec` 与 `measure_days = config.sim_days - config.warmup_days`；若底层的直接调用绕过 Pydantic 传入 `warmup_days >= sim_days`，显式抛出 `ValueError`。
  3. 同步检查全量 236 项既有测试，确认无测试依赖 `0.8` 静默截断。
- **核心验收**：
  - 10 天仿真、预热 9 天、需求 80、单工序 360s：统计窗口严格为 `1.0` 天、合格产出严格为 `80` 件，与宽限期窗口计算完全一致。

### Task A4：推荐区间稳态可持续护栏 + 连续有效区间裁剪（关闭 P0-02、P0-03）

- **涉及文件**：`backend/schemas.py`, `backend/sim_engine.py`, `backend/factory_physics.py`, `frontend/src/types/vsm.ts`, `frontend/src/components/WipSweepPanel.tsx`
- **具体修改**：
  1. **成品库存净消耗采集（识别“吃老本假达标”）**：
     - 在 `SimulationResultOut` 与 `WipSweepPointOut` 补充成品缓冲窗口期初/期末平均件数：`fg_wip_window_start: float | None = None`、`fg_wip_window_end: float | None = None`、`fg_net_drawdown_units: float | None = None`（`= max(0.0, fg_start - fg_end)`）、`sustained_capacity_warning: bool = False`。
     - 在 `sim_engine.py` 的 `WARMUP_END` 与仿真收尾处记录 `fg_buf_indices` 的期初/期末总件数（跨复制取均值）。
  2. **稳态可持续性前置护栏（关闭 P0-02）**：
     - 在 `run_wip_sweep_experiment` 判定推荐之前，计算稳态最大可覆盖需求比例：`steady_cap_ratio_pct = min(100.0, (rb / demand) * 100.0)`（当 `rb > 0 and demand > 0`）。
     - 计算当前请求隐含的最低稳态交付目标率：`required_supply_pct = max(target_service_level_pct, target_otd_pct or 0.0, target_final_delivery_rate_pct or 0.0)`。
     - 当 `rb > 0 and demand > rb + 1e-9` 且 `required_supply_pct > steady_cap_ratio_pct + 1e-6` 时：
       - **禁止给出长期可持续的 `target_achievable = True` 推荐**；
       - 即使窗口内因消耗期初成品库存而有扫描点看似达标，也须标记 `point.sustained_capacity_warning = True` 并在推荐 `reason` 中明确告知：“短期统计窗口内因消耗期初成品库存（净消耗约 X 件）暂时达标，但当前瓶颈有效产能上限 r_b 仅能长期覆盖约 Y% 需求，无法持续满足 Z% 交付目标，请先扩能或延长仿真周期复核”；
       - 若用户设定的是低于产能比例的低目标（例如产能覆盖 66.7%、目标仅 50%），则不拦截，正常按扫描点评估。
  3. **连续有效区间与合法上界裁剪（关闭 P0-03）**：
     - 保留严格 `_meets(point)` 判据（排除停滞、欠交未清、空队列证据不足、任一交付目标未达、稳态不可持续点）。
     - 找到首个满足 `_meets(p)` 的扫描点 `hit`（下标 `hit_idx`），`low = hit.wip_cap`。
     - 从 `hit_idx` 起向后遍历**连续满足 `_meets(q)` 的已测扫描点**，**一旦遇到首个不满足 `_meets(q)` 的点（包括停滞、欠交未清、目标回落）立即停止**：
       - 记连续有效段的末点为 `last_ok`，设裕度参考上限 `margin_cap = min(WIP_SWEEP_MAX_UNITS, max(low + 1, int(math.ceil(low * 1.2))))`；
       - 在连续有效已测点 `[hit .. last_ok]` 中取 `q.wip_cap <= margin_cap` 的最大点作为 `high`；
       - **禁止越过任何已测失败/停滞点，也禁止用 `margin` 把已测失败/停滞点或超过 `WIP_SWEEP_MAX_UNITS` 的值塞回 `wip_cap_high`**；
       - 若 `hit` 紧邻的下一个已测点已停滞/失败（例如扫描 `[3, 4, 5, 6]` 中 3 达标、4 和 5 停滞），则 `wip_cap_low = 3, wip_cap_high = 3`，并在提示中明确注明“仅上限 3 件经验证有效，更高上限出现停滞或不达标”。
       - 若 `hit` 已是所有扫描点中的最大点（右侧无更高实测点），则 `wip_cap_high = low`（杜绝 100 万 → 120 万越界）。
- **核心验收**：
  - 日需求 120、单工序 360s（产能 80）、期初成品 600、5 天扫描 `[1, 2]`、三项 99% 目标：`target_achievable is False` 且原因指出成品净消耗与稳态产能不足；
  - G5 + 600 成品、需求 60、扫描 `[3, 4, 5, 6]`、目标 95%：返回区间绝不包含停滞点 `4` 或 `5`；
  - 单工序 180s、扫描 `[1000000]`、目标 50%：`wip_cap_high <= 1_000_000`。

### Task A5：CONWIP 峰值全路径刷新 + 无效工艺参数护栏（关闭 P1-05、P1-06）

- **涉及文件**：`backend/sim_engine.py`, `backend/kpi_engine.py`, `backend/routes.py`
- **具体修改**：
  1. **P1-05（CONWIP 瞬时峰值准确记录）**：
     - 在 `sim_engine.py` 中，梳理所有使制造边界内在制品增加的状态变更点（入口工序取料上机、装配合流逐支路取料与上机、外部缓冲转入边界内缓冲、机台完工写入制造边界内输出缓冲），在每处操作完成后统一调用 `_conwip_active(record=True)`（在 `_conwip_trim_initial()` 完成之后才开始记录峰值），捕获类似 G5 装配 40 秒瞬时占用 8.5 件的峰值。
  2. **P1-06（无效工艺参数防虚假产出）**：
     - 在 `_compile_topology` 中对普通加工/装配工序（非 `lead_process`）：若 `cycleTimeSec <= 0` 且 `productEntries` 中无有效正加工时间，不再静默回退 `30.0` 秒，直接抛 `ValueError(f"工序「{label}」缺少有效的正加工周期时间（CT），无法运行仿真")`（路由层 `/simulate`、`/sim-jobs`、`/wip-sweep/jobs`、`/resilience` 捕获 `ValueError` 返回 HTTP 400）。
     - 取消 `scrap_rate = min(0.95, ...)` 与 `yld = max(0.05, ...)` 的静默钳位：合法范围改为 `0.0 <= scrap_rate <= 1.0`、`0.0 <= yld <= 1.0`；当 `scrap_rate >= 1.0` 或 `yld <= 0.0` 时真实产生 0 件合格产出（且在 `PROC_DONE` 报废分支妥善释放 CONWIP 通行卡）；同步检查 `kpi_engine.py` 对 `yieldPct = 0` 或 `scrapRatePct = 100` 的除零保护，保证静态日产能同样为 `0`。
- **核心验收**：
  - G5 需求 60、CONWIP 上限 9 与 10：`conwip_active_max_units == 8.5`；
  - 单工序 `cycleTimeSec=0` 请求仿真返回 HTTP 400；`scrapRatePct=100` 或 `yieldPct=0` 时静态与仿真合格产出均为 `0`。

### Task A6：缓存版本号升级

- **涉及文件**：`backend/sim_cache.py`
- **具体修改**：将 `SIM_ENGINE_VERSION` 递增为 `"v1.3.1-sweep-boundary-audit-fix"`，隔离旧口径缓存；确认历史兼容测试（45d2eaa 旧 JSON）继续通过。

---

## 二、第二批整改（Batch B：诊断一致性、文案合规与工程加固）

**目标**：关闭剩余 4 项 P1（P1-04 / P1-07 / P1-08 / P1-09）及 3 项 P2（P2-01 / P2-03 / P2-04）。

### Task B1：受限拓扑建议子段闭环门禁验证（关闭 P1-04）

- **涉及文件**：`backend/factory_physics.py`, `frontend/src/components/FlowDiagnosticsPanel.tsx`
- **具体修改**：
  1. 改写 `_longest_serial_segment`（约 L657–L683）：
     - 先排除不适合串联基准的节点：`assembly_process`、`bom_multiplier != 1.0` 的节点、位于强连通环路上的节点、绑定到超载或跨边界共享工人池的节点。
     - 对所有长度 ≥ 2 的候选串联子段（按长度降序），用真实 `build_boundary(..., subrange_start_id=s, subrange_end_id=e)` + `_assess_applicability(...)` 做闭环复核，**只返回首个复核结果不为 `restricted` 的子段**；若无任何有效子段，返回 `None`。
  2. `FlowDiagnosticsPanel.tsx`（L425–L435）：仅当 `suggested_subrange` 非空时显示“切换到建议串联子段”按钮；为空时展示明确中文说明（引导使用离散仿真或 WIP 控投实验）。
- **核心验收**：G5、共享超载工人池图、返工环图均不再出现“点完建议子段仍为 `restricted` 且再次出现同一按钮”的死循环。

### Task B2：利特尔法则四象限完整判定（关闭 P1-07）

- **涉及文件**：`backend/factory_physics.py`
- **具体修改**：
  - 修正 L1407–L1424 的判定分支，补全 `err <= 5.0` 且 `drift > WIP_DRIFT_EVIDENCE_THRESHOLD` 象限：
    1. `err <= 5.0 and drift <= WIP_DRIFT_EVIDENCE_THRESHOLD` → `consistent`；
    2. `err <= 5.0 and drift > WIP_DRIFT_EVIDENCE_THRESHOLD`：
       - 若绝对变化量极小（`abs(we - ws) <= 1.5` 件），归为 `consistent`，解释中注明小在制品量下的整数离散波动属正常现象；
       - 若绝对变化量显著（`abs(we - ws) > 1.5` 件），归为 `transient_drift`，解释中注明公式残差低于 5% 但窗口起止库存变化显著；
       - **任何 `err <= 5.0` 的情况都不得误判为 `inconsistent`**。
    3. `err > 5.0 and drift > WIP_DRIFT_EVIDENCE_THRESHOLD` → `transient_drift`；
    4. `err > 5.0 and drift <= WIP_DRIFT_EVIDENCE_THRESHOLD` → `inconsistent`。
- **核心验收**：首站报废 55%、上限 2、守恒残差 0、利特尔差 0.57% 的场景，不再报 `inconsistent`。

### Task B3：前后端秒表与手工 CV₀ 优先级及无效样本过滤统一（关闭 P1-08）

- **涉及文件**：`backend/factory_physics.py`, `frontend/src/components/inspector/ProcessInspector.tsx`, `docs/user-manual.md`
- **具体修改**：
  1. 统一唯一口径：**有效秒表样本优先** → 节点手工 `processCtCv` → 全局配置/默认 `0.10`。
  2. 统一有效样本过滤规则：前后端均先过滤 `x > 0` 且有限的数值，过滤后长度 ≥ 3 即按样本标准差除以均值计算 $CV_0$（混合 `[-1, 0, 10, 20, 30]` 时前后端一致取 `[10, 20, 30]` 算出 `0.50`）。
  3. 修正 `ProcessInspector.tsx`（L393–L424）：删除“勾选后优先于秒表样本”的矛盾描述；顶部徽章始终显示实际生效来源与数值，手工输入框注明仅在有效秒表样本不足 3 条时生效。
- **核心验收**：样本 `[10, 20, 30]` 与手工 `0.31` 同时存在，以及混入 `[-1, 0]` 时，前后端展示与计算完全一致。

### Task B4：跨入口严格整数校验（关闭 P1-09）

- **涉及文件**：`backend/schemas.py`, `backend/mcp_server.py`
- **具体修改**：
  1. `WipSweepRequest._validate_wip_points` 改为 `@field_validator("wip_points", mode="before")`，在 Pydantic 隐式类型转换之前调用 `normalize_wip_sweep_points`（显式拒绝 `bool`、字符串 `"3"`、浮点 `3.0` / `3.5`）。
  2. 检查 `WipSweepApplyRequest.recommended_wip_cap` 与 `RunWipSweepExperimentIn` 的所有整数字段，同样阻断 `bool` 混入整数。
- **核心验收**：REST `/wip-sweep/jobs`、MCP `run_wip_sweep_experiment` 与引擎直接调用对 `[true]`、`["3"]`、`[3.0]`、`[3.5]` 全部统一拒绝（REST 返回 422，MCP 返回结构化错误）。

### Task B5：前台去程序化文案、等待队列上限与 MCP/文档同步（关闭 P2-01、P2-03、P2-04）

- **涉及文件**：`backend/factory_physics.py`, `frontend/src/components/WipSweepPanel.tsx`, `frontend/src/components/FlowDiagnosticsPanel.tsx`, `backend/routes.py`, `backend/mcp_server.py`, `.agents/skills/vsmtool-modeling/SKILL.md`, `docs/user-manual.md`, `docs/data-dictionary.md`, `frontend/e2e/README.md`
- **具体修改**：
  1. **P2-01（文案去变量名与公式收纳）**：
     - 清理 `factory_physics.py`（L2503–L2513）`notes` 中所有裸露英文变量名（`avg_wip_observed`、`service_level_pct`、`final_delivery_rate_pct`、`proc_unit_factor`），改写为纯中文业务表述；
     - `WipSweepPanel.tsx` 在「件/小时」视图下同步换算说明中的吞吐/产能单位，不再残留“件/天”；
     - `FlowDiagnosticsPanel.tsx`（L786–L792、L877–L886）将完整 $CT_q$ 数学表达式与英文符号移入「查看技术细节」折叠区。
  2. **P2-03（异步扫描队列上限）**：
     - 在 `backend/routes.py` 中新增常量 `WIP_SWEEP_MAX_PENDING = 10`（统计当前 `status in {"pending", "running"}` 的扫描作业数），超限时返回 HTTP `429` 与清晰中文提示。
  3. **P2-04（MCP 曲线门禁拆分与文档对齐）**：
     - 在 `DiagnoseFlowPhysicsIn` 新增 `force_curves: bool = False`（默认 `False`）；`include_curves=True` 仅控制是否序列化曲线数组，**不再隐式绕过受限拓扑门禁**（只有显式 `force_curves=True` 时才在受限图上强制输出外推曲线并附警告）；
     - 同步更新 `.agents/skills/vsmtool-modeling/SKILL.md`、`docs/user-manual.md`、`docs/data-dictionary.md`（补齐历史纯缓冲口径说明、三边界字段、CONWIP 通行卡与补交队列字段）以及 `frontend/e2e/README.md`（移除写死的“219 项”计数）。

---

## 三、新增回归测试与验收清单（DoD）

1. 新建 **`tests/test_remediation_audit1227.py`**，逐条固化全部 16 项缺陷的最小反例：
   - `test_p0_01_sweep_uses_manufacturing_boundary_independent_of_measure_markers`
   - `test_p0_02_initial_fg_stock_cannot_mask_steady_capacity_shortfall`
   - `test_p0_03_recommendation_excludes_stalled_points_and_clamps_upper_bound`
   - `test_p1_01_backorder_clear_rate_uses_unrounded_totals`（精确覆盖 `28/35 = 80%`）
   - `test_p1_02_empty_grace_cohort_is_insufficient_not_100pct`
   - `test_p1_03_warmup_not_silently_truncated_at_80pct`
   - `test_p1_04_suggested_subrange_is_verified_non_restricted`
   - `test_p1_05_conwip_peak_captures_assembly_transient_high`（验证 G5 峰值 8.5）
   - `test_p1_06_zero_ct_rejected_and_extreme_scrap_yields_zero_good_output`
   - `test_p1_07_littles_law_low_error_never_inconsistent`
   - `test_p1_08_stopwatch_cv0_priority_and_invalid_sample_filtering`
   - `test_p1_09_strict_int_validation_consistent_across_rest_mcp_engine`
   - `test_p2_01_sweep_notes_contain_no_raw_field_names`
   - `test_p2_02_single_replication_ci_is_none`
   - `test_p2_03_wip_sweep_pending_queue_cap_returns_429`
   - `test_p2_04_mcp_include_curves_respects_restricted_gate_unless_forced`
2. 同步补齐或更新 `frontend/e2e/flow-diagnostics.spec.ts` 与 `frontend/e2e/wip-sweep.spec.ts`，验证无英文变量名泄漏、单次复制置信区间提示与受限子段隐藏行为。
3. **最终交付前必须全绿的 6 条命令**：
   - `pytest -q`（全部通过，0 failed，0 skipped）
   - `ruff check backend tests`（0 errors）
   - `frontend`: `npm.cmd run build`（0 errors）
   - `frontend`: `npm.cmd run typecheck:e2e`（0 errors）
   - `frontend`: `npm.cmd run e2e:fast`（全部通过）
   - `mobile-field`: `npm.cmd run build`（0 errors）
4. 全部完成后，汇报改动文件清单、新增测试结果与逐项缺陷关闭对照表，等待安排第三方验证 Agent 二次独立复审。

---

## 四、第三批整改（Batch C：二审定向清零，R2-01 ~ R2-06）

> 基于 2026-12-27 二次独立复审报告（`output/independent-verification-report-r2.md`）追加。本批聚焦解决 1 项 P0（`R2-01`）、3 项 P1（`R2-02` / `R2-03` / `R2-04`）与 2 项 P2（`R2-05` / `R2-06`），不引入新业务功能；继续保持不 commit、不 push、不回滚既有品牌更名、不删除 `output/verify_tmp/audit1227/` 与 `output/verify_tmp/round2run/`。

### Task C1：逐点实际可持续供给护栏 + 零产能兜底（关闭 R2-01 / P0-02）

- **涉及文件**：`backend/factory_physics.py`, `backend/schemas.py`, `frontend/src/types/vsm.ts`, `frontend/src/components/WipSweepPanel.tsx`
- **具体修改**：
  1. **修复零产能绕过全线稳态护栏**：
     - 当 `demand_day > 0` 且 `required_supply_pct > 0` 时：
       - 若静态瓶颈有效产能 `rb <= 1e-9`（如良率 0 / 报废 100%）：`steady_cap_ratio_pct = 0.0`、`globally_unsustainable = True`（禁止任何正目标推荐）；
       - 若 `rb > 0` 且 `demand_day > rb + 1e-9` 且 `required_supply_pct > steady_cap_ratio_pct + 1e-6`：`globally_unsustainable = True`。
  2. **增加逐点实际可持续供给护栏**（解决 `rb >= demand` 但低 `wip_cap` 限产导致靠期初成品净消耗假达标的问题）：
     - 计算目标所需的最低可持续合格产出速率：`required_good_th = demand_day * (required_supply_pct / 100.0)`。
     - 对每个非停滞扫描点 `p`（当 `demand_day > 0` 且 `required_supply_pct > 0`）：
       - 情况 1：`globally_unsustainable == True` → 该点不可持续（若短期交付达标则标 `sustained_capacity_warning = True`）。
       - 情况 2：实测合格吞吐 `p.th_mean <= 1e-9`（例如 100% 报废导致有进料未触发停滞但零合格产出）→ 该点不可持续（`sustained_capacity_warning = True`）。
       - 情况 3：存在成品库存净消耗（`fg_drawdown = float(p.fg_net_drawdown_units or 0.0) > 1e-6`）且实测合格吞吐低于目标所需供给（`p.th_mean < required_good_th - 1e-6`）：
         - 若有置信区间（`p.th_ci95 is not None`）且 95% 上界仍低于目标（`p.th_mean + p.th_ci95 < required_good_th - 1e-6`）：判定为确定性可持续供给不足（`sustained_capacity_warning = True`），禁止纳入推荐上下界或一键建方案；
         - 若有置信区间但 95% 区间跨越 `required_good_th`（`p.th_mean < required_good_th - 1e-6 <= p.th_mean + p.th_ci95`）：标记 `sustained_capacity_warning = True` 且在 `reject_reason` 中注明“实测吞吐均值低于目标所需供给且存在成品库存净消耗，受随机波动影响证据不足以确认长期可持续，建议增加复制次数或延长仿真周期复核”，避免误判为永久缺口也避免盲目推荐；
         - 若无置信区间（单次复制，`p.th_ci95 is None`）：只要 `p.th_mean < required_good_th - 1e-6` 且伴随成品净消耗（`fg_drawdown > 1e-6`），均标记 `sustained_capacity_warning = True` 并排除出推荐（`reject_reason` 中清晰列出实际吞吐、目标所需供给与成品净消耗量）。
     - **不得简单排除所有库存微降点**：只要 `p.th_mean >= required_good_th - 1e-6`（且非 `globally_unsustainable`），即使窗口内有小幅随机库存波动也不拦截。
- **核心验收**：
  - 5 工序 360s 串联线 + 600 期初成品 + 需求 60 + 目标 95%（`required_good_th = 57`）+ 扫描 `[1, 2, 3, 4, 5]`：上限 1（16）、2（32）、3（48）均排除并标 `sustained_capacity_warning = True`，上限 4（64）与 5（80）通过，推荐下限为 `4`；
  - 单工序/首站/末站良率 0 或报废 100%（带 600 成品）：不可达，绝不推荐；
  - 单工序报废 90%（3 次复制、5 天、目标 99%）：不可达，绝不推荐；
  - 需求 120、产能 80、成品 600、低目标 50%（`required_good_th = 60`）：单工序上限 1/2（TH=80 ≥ 60）仍正常通过。

### Task C2：后端统一输出逐点达标结论与原因，前端直接消费（关闭 R2-02）

- **涉及文件**：`backend/schemas.py`, `backend/factory_physics.py`, `frontend/src/types/vsm.ts`, `frontend/src/components/WipSweepPanel.tsx`
- **具体修改**：
  1. 在 `WipSweepPointOut` 新增兼容可选字段（默认 `None` 保历史兼容）：
     - `meets_targets: bool | None = None`（与推荐筛选 `_meets(idx)` 严格共用唯一判定结果）
     - `reject_reason: str | None = None`（未通过时的简洁中文原因；当展示百分数因四舍五入看似达标但未舍入原值不足时，如 `94.996% < 95%`，原因中显式带出 3 位小数原始率或分子分母；通过时为 `None`）
  2. `WipSweepPanel.tsx`：
     - `statusOf(p)` 优先直接消费 `p.meets_targets` 与 `p.reject_reason`（不再拿舍入后的展示百分数重算；仅历史缺该字段时回退）；
     - 对 `p.sustained_capacity_warning` 且未通过的点展示「短期耗库」/「不可持续」徽标与悬浮 `reject_reason`，避免与普通达标混淆；
     - 同步修正 L1142 推荐上界说明文案为：「在向上取整的 20% 裕度内，取连续达标的最大实测上限」。
- **核心验收**：`23749 / 25000 = 94.996%`、目标 `95%` 时，后端 `meets_targets = False`，前端表格行同步显示「未达标」与原始率原因（绝不显示「达标」）。

### Task C3：利特尔法则精确 5% 浮点边界容差（关闭 R2-03 / P1-07）

- **涉及文件**：`backend/factory_physics.py`
- **具体修改**：
  - 在 L1504–L1543 处统一采用 `LITTLES_LAW_ERR_THRESHOLD = 5.0` 与极小浮点容差 `1e-9`（即 `err <= 5.0 + 1e-9`），消除十进制精确 5% 因二进制浮点算成 `5.000000000000004%` 导致的误判，同时确保真超阈（如 `5.00000333%`）依然判 `inconsistent`。

### Task C4：韧性请求与仿真内核布尔值校验全入口统一（关闭 R2-04 / P1-09）

- **涉及文件**：`backend/schemas.py`, `backend/mcp_server.py`, `backend/sim_engine.py`, `backend/resilience_engine.py`
- **具体修改**：
  1. 在 `ResilienceRequest`、`ResilienceCompareRequest`、`RunResilienceAnalysisIn` 均添加 `@field_validator("replications", "base_seed", mode="before")` 复用 `_reject_bool_for_int`。
  2. 在 `sim_engine.py` 的 `validate_sim_inputs`（与 `run_discrete_simulation` 入口）以及 `resilience_engine.py` 入口显式检查 `isinstance(replications, bool) or isinstance(base_seed, bool)`，绕过 Pydantic 的直接调用也抛出 `ValueError`。

### Task C5：低目标未通过时的拒绝原因优先级修正（关闭 R2-05）

- **涉及文件**：`backend/factory_physics.py`
- **具体修改**：
  - 调整 `run_wip_sweep_experiment` `else` 分支归因顺序：
    1. 全部停滞 → 报停滞；
    2. 全线静态产能不足（`globally_unsustainable`，含零产能与 `demand > rb` 且目标高于稳态覆盖率）→ 报静态产能不足；
    3. 存在点短期交付达标但逐点实际可持续供给不足 → 报受控投料吞吐低于目标所需供给（靠期初成品净消耗维持）；
    4. 非停滞点全部因宽限期队列入样 0 被排除 → 报证据不足；
    5. **非停滞点全部因欠交完成率低于门槛被排除（`not eligible`）→ 优先报欠交完成率不足**（如同时 `demand > rb` 可仅作为背景附注，不再错把低目标门槛失败解释为产能不足）；
    6. 其余常规未达交付目标 → 报最高扫描点仍未达到目标交付率（附被排除点数说明）。

### Task C6：强制受限曲线显式警告、扫描 CT 样本来源透明化与 E2E 补充（关闭 R2-06 及二审说明项）

- **涉及文件**：`backend/schemas.py`, `backend/factory_physics.py`, `backend/mcp_server.py`, `.agents/skills/vsmtool-modeling/SKILL.md`, `docs/user-manual.md`, `docs/data-dictionary.md`, `frontend/e2e/wip-sweep.spec.ts`
- **具体修改**：
  1. **强制受限曲线专门警告**：
     - 在 `CurveApplicabilityOut`（或 `FlowDiagnosticsOut`）新增可选字段 `forced_extrapolation: bool = False` 与 `forced_warning: str | None = None`。当 `level == "restricted"` 且 `force_curves=True` 实际输出外推曲线时，`forced_extrapolation = True` 并填充明确中文警告（说明本次曲线为显式强制外推输出，仅供专家复核，不得直接用于现场投料决策）；MCP `diagnose_flow_physics` 原样透出。
  2. **扫描 CT 样本来源区分**：
     - 在 `WipSweepPointOut` 新增 `ct_sample_scope: Literal["good_only", "all_exits_fallback", "none"] = "none"`（合格离界样本 / 无合格样本回退全部离界含报废样本 / 无样本）。
     - 同步更新 `backend/mcp_server.py` L1282、`.agents/skills/vsmtool-modeling/SKILL.md` L75 与 `docs/data-dictionary.md`，明确区分“合并观测样本均值与 P95”和“基于各复制均值计算的 95% 置信区间半宽”，并注明全报废等无合格样本回退口径。
  3. **E2E 补充**：
     - 在 `frontend/e2e/wip-sweep.spec.ts` 中补充：① 点击“按推荐上限创建方案”后**不刷新页面**即可在方案菜单看到新方案；② 94.996% 临界不达标场景下前端行状态与后端推荐一致；③ 五站串联高成品库存下不会出现按上限 1 件建方案。

### Batch C 新增回归测试与 DoD

在 `tests/test_remediation_audit1227.py` 追加至少 6 条针对二审反例的专项测试（连同既有测试全部通过）：
- `test_r2_01_per_point_sustainable_supply_blocks_conwip_throttled_fg_drawdown`（覆盖五站 360s 串联推荐 4 而非 1–2、良率 0 / 报废 100% / 报废 90% 均不可推荐、低目标 50% 正向对照）
- `test_r2_02_point_meets_targets_and_reject_reason_single_source_of_truth`（覆盖 23749/25000 = 94.996% 与 23750/25000 = 95.000% 临界对照）
- `test_r2_03_littles_law_exact_5pct_float_boundary`（覆盖 WIP = 1 / 2 / 4 / 8 精确 5% → `consistent` 且 `5.00000333%` → `inconsistent`）
- `test_r2_04_resilience_and_direct_sim_reject_bool_ints`（覆盖 REST 韧性、策略对比、MCP 韧性、直接 `model_copy` 调用均拒绝布尔值）
- `test_r2_05_low_target_backorder_threshold_failure_reports_clear_rate_reason`（覆盖需求 100、产能 80、补交目标 70%、门槛 80% 通过 vs 81% 报欠交完成率不足）
- `test_r2_06_forced_restricted_curves_explicit_warning_and_ct_sample_scope`（覆盖 G5 `force_curves=True` 专门警告与全报废 `ct_sample_scope = "all_exits_fallback"`）

完成后串行执行全部 6 条验收命令（`pytest -q`、`ruff check backend tests`、`frontend` 下 `npm.cmd run build` / `typecheck:e2e` / `e2e:fast`、`mobile-field` 下 `npm.cmd run build`），确认全绿后汇报，准备交回第三方验证 Agent 三审。
