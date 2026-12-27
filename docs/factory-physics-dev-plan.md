# CHAGE and ASKA 工厂物理学（Factory Physics）集成方案与开发执行计划

> 本文档面向开发 Agent 直接执行编写，覆盖核心计算契约、数据 Schema、向后兼容规则、后端/前端/MCP 落点、分阶段任务单（V1.1 → V1.2 → V1.3）以及数学黄金案例验收标准。

---

## 0. 执行基线与工程红线（开发前必读）

### 0.1 运行环境与验收命令

- **仓库根目录**：`c:\AI\VSMTool`
- **Python 解释器**：`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`（严禁新增第三方 Python 依赖，仅使用 Python 3.12 标准库 + 现有已安装依赖 FastAPI / Pydantic v2 / SQLAlchemy / openpyxl）
- **前端工具链**：`frontend/` 目录下 React + TypeScript + Vite + ECharts + Radix UI + Zustand
- **基线验证命令**（Windows PowerShell 5.1，禁用 `&&` / `||`，改用 `;` 并检查 `$LASTEXITCODE`）：
  ```powershell
  # 后端全量测试（V1.1 完成时 152 项全过；V1.1.1 完成后 172 项全过）
  & "C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe" -m pytest -q

  # 前端类型检查与生产构建
  Push-Location frontend; npm run build; Pop-Location
  ```

### 0.2 强制工程红线（禁止违反）

1. **禁止破坏既有测试与历史仿真数值**（V1.1 完成时 152 项，V1.1.1 完成后 172 项）：
   - `SimulationResultOut.avg_wip_units` **保持既有“缓冲排队平均 WIP”口径不变**；新增独立字段 `system_avg_wip_units`（排队 + 在机 + 边界内过站）与 `flow_boundaries` 供工厂物理学及新 UI 使用，避免既有回归断言与历史方案对比发生跳变。
   - `SimulationResultOut` 与 `ProcessSimMetricOut` 的所有新增字段均必须提供默认值（`None` 或兼容默认值），且在 `backend/routes.py` 的 `_load_stored_sim_result` 中为缺失新字段的历史记录显式标记 `flow_metrics_basis="legacy_buffer_only"`。
   - **V1.1.1 追加**：仿真语义变更必须递增 `SIM_ENGINE_VERSION`（本轮为 `v1.1.1-flow-conservation`），并同步更新版本号断言（用户已批准）；新口径字符串为 `flow_metrics_basis="v1.1.1_half_open_conservation"`，**旧口径（`v1.1_boundary_aligned` / `legacy_buffer_only`）的历史结果一律按 legacy 处理，不得作为新口径结果复用**（`in_process_basis="legacy"`，不参与守恒与利特尔检验）。
   - **V1.1.1 追加**：报废纳入守恒与利特尔检验，但必须分别保留合格品吞吐、报废流出量、全部离界速率及其对应 CT；主界面「实际吞吐量」仍采用合格品口径。
2. **禁止污染 VSM 主画布与节点主数据**：
   - 画布上的默认工序/库存节点卡片**不新增任何工厂物理学参数展示或公式符号**。
   - 节点 `data` 中最多仅允许在工序“高级参数”折叠区内新增一个可选字段 `processCtCv`（留空则自动推导），不得强迫用户手工录入变异系数。
3. **禁止对不适用拓扑强行套用经典单品种串联公式**：
   - 存在 BOM 装配合流、多路分支返工环、跨线共享工人池强争用时，经典三曲线必须触发 `applicability_level="restricted"` 门禁，前端默认收起三曲线并引导用户选纯串联子区间或运行 DES/WIP 扫描。
4. **前台文案去程序化**：
   - 面向业务用户的主界面严禁直出英文变量名、内部枚举值、API 路由或布尔判定式；统一使用现场中文业务名词（必要时仅在括号内轻注标准缩写如 `W₀`、`T₀`、`PWC`），原始参数、计算公式与模型假设统一收进「查看技术细节」折叠块。
   - 所有诊断建议必须按三段式呈现：**触发现象 → 诊断判断 → 现场排查建议**，禁止输出无依据的“综合健康分数”或直接指令“砍掉 X% 库存”。
5. **所有注释、文档、提示文案默认使用中文**；不得删除或覆盖 `data/` 目录原始文件。

---

## 1. 现状代码落点索引（已逐行核验）

以下为当前 `master` 分支已核实的精确改造位点，开发前请先读取对应段落：

| 模块 | 文件路径 | 关键行段 / 符号 | 现状说明 |
|---|---|---|---|
| 静态 KPI 引擎 | `backend/kpi_engine.py` | L1285–L1395 (`calculate_vsm_kpis`) | `net_process_sec = ct / machines`，`effective_cycle_sec` 已除以 `machines`；`va_sec = ct` 未含故障/换型折算 |
| 静态产能口径 | `backend/kpi_engine.py` | L1580–L1646 | 已有 `unconstrained_daily_capacity`（自由组合上限）与 `theoretical_daily_capacity`（`demand_constrained` 需求截断可交付量），缺少多品种固定配比满载上限 $r_b(\text{mix})$ |
| 静态偏差告警 | `backend/kpi_engine.py` | L1791–L1938 (`_detect_static_formula_deviations`) | 当前写死 `"20%–60%"` 等固定百分比偏差文本，可接入 VUT 排队估算增强 |
| 离散仿真数据结构 | `backend/sim_engine.py` | L66–L74 (`_Item`), L268–L468 (`_BufferSim`, `_MachineSim`, `_ProcessSim`) | `_MachineSim` 已有 `current_item` 与五态切换 `transition`，但未对在机件数做时间积分 |
| 离散仿真事件循环 | `backend/sim_engine.py` | L1200–L2372 (`_run_single_replication`) | L2273 `SAMPLE_WIP` 与 L2354 `avg_wip_all` 均只累加 `buffers` 队列；L2353 吞吐按末端工序完工，L2238 前置期默认按客户发货；L2360–L2362 缺样本时用 `avg_wip_all / daily_tp` 反推且无标记 |
| 仿真缓存版本 | `backend/sim_cache.py` | L21 (`SIM_ENGINE_VERSION`) | 当前值为 `"p2-backorder-asm-by-product"`；新增统计字段后须递增版本 |
| 现场采集秒表样本 | `backend/field_capture.py` | L291–L331 | 已将秒表原始样本数组保存到节点 `data["fieldCtSamplesSec"]`，可直接自动计算 $CV_0$ |
| 路由与历史兼容 | `backend/routes.py` | L247–L266 (`_load_stored_sim_result`), L1796–L1940 (`_SIM_EXECUTOR` / `_SIM_JOBS`) | 已有历史结果 `legacy` 标记范式与线程池异步作业范式（供 V1.3 WIP 扫描直接复用） |
| 数据 Schema | `backend/schemas.py` | L420–L548 (`SimulationConfigIn`, `SimulationResultOut`) | Pydantic v2 模型集中定义处 |
| MCP Server | `backend/mcp_server.py` | 全文（当前 14 工具） | 遵循零依赖 stdio JSON-RPC 2.0 + 渐进窄范围查询原则 |
| 前端导航与壳层 | `frontend/src/components/shell/NavRail.tsx`, `frontend/src/App.tsx`, `frontend/src/components/shell/DiagnosticsDrawer.tsx` | `ActiveTab`, `MODULES`, `React.lazy` | 现有 6 模块懒加载架构，新增第 7 模块 `flow_diagnostics` |
| 前端 API 与类型 | `frontend/src/api/client.ts`, `frontend/src/types/vsm.ts` | `api` 对象与 DTO 定义 | 集中封装 `/api/*` 请求 |

---

## 2. 核心计算契约（数学定义与边界规则）

核心纯计算引擎新建在 **`backend/factory_physics.py`**，与 `kpi_engine.py`、`sim_engine.py` 解耦协作。

### 2.1 统一测量边界（`FlowBoundaryKind`）

支持三种边界，**默认 `manufacturing`**：

1. **`manufacturing`（制造流动边界，默认）**：
   - **范围**：首个加工类节点（`process` / `assembly_process` / `lead_process`）入口 → 末端加工类节点出口。**不含**原料仓（无上游工序的入口缓冲）与成品仓（无下游工序的末端缓冲 `fg_buf_indices`）。
   - **流入事件**：工件从入口原料缓冲被首道工序取走进入加工/换型的时刻（含 `infinite_entry_set` 生成时刻）。
   - **流出事件**：末端加工节点（`p.is_terminal == True`）完工输出一件成品的时刻（不含报废件）。
   - **边界内 WIP**：所有**中间缓冲**（既非纯原料入口缓冲、也非成品交付缓冲）排队件 + 所有边界内工序**在机件**（`m.current_item is not None` 且 `not m.is_foreign_work`）+ 边界内过站/厂内搬运在途件。
2. **`delivery`（订单交付边界）**：
   - **范围**：入口原料仓入口 → 客户需求取走成品（或欠交补交发运）。
   - **流入事件**：供应商补货/入库进入入口缓冲（或无供应商时首工序生成）的时刻。
   - **流出事件**：客户需求实际发货（`fulfilled_demand` + `backorder_fulfilled`）的时刻。
   - **边界内 WIP**：全部缓冲（原料仓 + 中间缓冲 + 成品仓）排队件 + 全部在机件 + 全部边界内搬运/过站件。
3. **`custom_range`（自定义度量区间）**：
   - **范围**：复用节点已有 `data.isMeasureStart` 与 `data.isMeasureEnd` 标记；若图谱未配置起止点，自动回退为 `manufacturing` 并在返回中设置 `boundary_fallback_reason`。
   - **流入/流出/WIP**：限定在从起点沿物料有向边可达终点（且能反向回溯到起点）的诱导子图节点集合内统计。

> **单位一致性**：若图谱存在装配合流（如 2 件壳体 + 1 件阀芯 = 1 件总成），单件 WIP 按该缓冲/工序对应的 `bom_multiplier` 折算为**成品等价件**（`raw_units / max(bom_multiplier, 1e-6)`），同时在技术细节里保留原始物理件数与折算说明。

### 2.2 四项基础流动参数

统一时间基准：**天（以有效工作日 `available_time_sec_per_day` 折算）**，前端同时提供“件/天 ↔ 件/小时”与“天 ↔ 小时”显示换算。

#### （1）单工序单件有效处理时间 $t_{e,i}$ 与单工序有效速率 $r_{e,i}$

对于工序节点 $i$（参数与 `kpi_engine.py` 保持一致：$t_{0,i}=\text{cycle\_time\_sec}$，$A_i=\text{uptime\_pct}/100$，$Y_i=\text{yield\_pct}/100$，$CO_i=\text{changeover\_time\_sec}$，$B_i=\max(1, \text{batch\_size})$，$m_i=\max(1, \text{machines})$）：

- **单件有效处理时间（秒，不除以并发机台数 $m_i$）**：
  $$t_{e,i} = \frac{t_{0,i}}{A_i \cdot Y_i} + \frac{CO_i}{B_i}$$
- **单件净加工时间（秒）**：$t_{\text{net},i} = t_{0,i}$
- **固定过站工序 `lead_process`**：$t_{e,i} = t_{\text{net},i} = \text{lead\_sec}$（不限并发速率或按无限容量处理）
- **单工序有效产出速率（成品等价件/天）**：
  $$r_{e,i} = \frac{m_i \cdot \max(0, \text{avail}_i - \text{foreign\_sec}_i)}{t_{e,i} \cdot \text{bom\_mult}_i}$$
  （说明：与 `kpi_engine.py` 中 `ProcessMetricOut.daily_capacity` 保持数值等价，因为 `effective_cycle_sec = t_{e,i} / m_i`。）

#### （2）原始流程时间 $T_0$（天）

沿当前边界内的物料有向无环子图（若存在返工环则先剔除回边仅保留主工艺前向路径，并在提示中注明）求各条从边界起点到边界终点的路径耗时：
- 单条路径净加工耗时：$T_{0,\text{net}}(P) = \sum_{i \in P} t_{\text{net},i} / \text{avail\_sec}$
- 单条路径有效处理耗时：$T_{0,\text{eff}}(P) = \sum_{i \in P} t_{e,i} / \text{avail\_sec}$
- **单链 / 并行同构路径**：取主路径值；
- **装配合流（多前道支线汇入装配点）**：取耗时最长的关键路径 $\max_P T_{0,\text{eff}}(P)$，并标记 `t0_basis="critical_path"`；
- **多品种混流**：按各品种需求权重加权平均各品种路径的 $T_0$，并标记 `t0_basis="demand_weighted_mix"`；
- **工厂物理学公式中的标准 $T_0$ 默认取 $T_{0,\text{eff}}$**（含设备故障与换型分摊，符合 Hopp & Spearman 有效流程时间定义），同时输出 `t0_net_days` 供用户对比 VSM 的 `total_va_sec`。

#### （3）瓶颈有效速率 $r_b$（件/天）

严禁使用被客户需求截断的 `demand_constrained` 值作为 $r_b$。按场景分两种计算：

- **单品种（`len(product_capacity) <= 1`）**：
  取当前边界内各工艺节点构成的网络有效最大流（若边界覆盖全部工序，直接复用 `kpi_engine.py` 的 `unconstrained_daily_capacity`；若为自定义子区间，在子图上调用同一最大流/最小瓶颈容量算法）。
- **多品种固定配比（`len(product_capacity) >= 2`）**：
  设总日需求 $D = \sum_k D_k$，各品种占比 $p_k = D_k / D$。对边界内每个工序节点 $i$，按当前路由权重计算它在“总需求为 $D$”时承担的负荷率 $L_i(D)$（扣除固定外部工单占用后的净需求负荷率：
  $$u_i^{\text{vsm}}(D) = \frac{\text{vsm\_load\_pct}_i}{100}, \quad \text{rem\_ratio}_i = \max\left(0,\ 1 - \frac{\text{foreign\_load\_pct}_i}{100}\right)$$
  ）。则允许将当前产品组合整体按比例缩放的最大倍数为：
  $$\lambda_{\max} = \min_{i:\ u_i^{\text{vsm}}(D) > 0} \frac{\text{rem\_ratio}_i}{u_i^{\text{vsm}}(D)}$$
  由此得到**固定配比瓶颈有效速率**：
  $$r_b(\text{mix}) = \lambda_{\max} \cdot D$$
  （若存在某品种无可行路径导致其 `routed_daily_demand == 0`，需在诊断中提示该品种路由断裂，并对可达品种集合计算 $r_b(\text{mix})$。）
  - 结果中同时返回四个明确分开的速率字段，避免歧义：
    1. `bottleneck_rate_rb`（$r_b$，工厂物理学核心上限）
    2. `unconstrained_capacity`（自由组合设备理论上限，仅参考）
    3. `demand_constrained_deliverable`（按需求截断可交付量）
    4. `customer_demand`（客户日需求 $D$）

#### （4）临界在制品 $W_0$（件）

$$W_0 = r_b \times T_0$$

并计算衍生诊断倍比：
- `wip_to_w0_ratio = current_wip / W_0`（$W_0 > 0$ 时）
- `ct_to_t0_ratio = current_ct / T_0`（$T_0 > 0$ 时）
- `th_to_rb_ratio = current_th / r_b`（$r_b > 0$ 时）
- `demand_to_rb_ratio = customer_demand / r_b`（$r_b > 0$ 时）

### 2.3 流量守恒与利特尔法则一致性检验（V1.1.1 修正）

#### （0）流量守恒（先于利特尔检验）

$$\text{WIP}_{\text{期末}} = \text{WIP}_{\text{期初}} + \text{流入} - \text{合格流出} - \text{报废流出}$$

- 残差容差：$\max(0.05,\ 0.001 \times \text{流入件数})$；成立记 `balanced`，否则 `imbalanced`。
- 状态：`balanced` / `imbalanced` / `skipped_static` / `skipped_legacy_sim` / `skipped_incompatible_units` / `skipped_no_data`。
- **守恒不成立时不再给出利特尔结论**（`inconsistent` + 守恒残差说明），避免在错误口径上继续推理。

#### （1）利特尔法则检验（`LittlesLawCheckOut`）

仅在 `data_source_mode == "simulation"` 且 `lead_time_basis == "observed"`（离界件有进入时间戳，属独立观测）时执行，检验使用**全部离界件（合格 + 报废）**：

$$\text{expected\_wip} = \text{outflow\_per\_day} \times CT_{\text{all}}$$
$$\text{relative\_error\_pct} = \frac{|\text{WIP}_{\text{boundary}} - \text{expected\_wip}|}{\max(\text{WIP}_{\text{boundary}}, 10^{-6})} \times 100$$

判定状态 `status`（检验顺序：静态 → 历史口径 → 单位不可比 → 守恒 → 流动时间样本 → 证据质量 → 误差与漂移）：
- `skipped_static`：当前无仿真数据，基于静态估算（静态库存等待本就用 `WIP / demand` 算出，检验无意义）。
- `skipped_legacy_sim`：绑定的历史仿真记录不是当前口径（`flow_metrics_basis != FLOW_BASIS_CURRENT`），不参与守恒与利特尔检验。
- `skipped_incompatible_units`：边界内含装配合流或 BOM 配比 ≠ 1，投入与产出单位不同。
- `skipped_inferred_ct`：统计期内没有离界件（`no_output`），或离界件完全没有进入时间戳（多为期初预装件），流动时间只能由在制品反推——反推值代入利特尔法则会自证成立，故不做独立自检。
- `insufficient_evidence`（V1.1.1 审核 T1.14 新增）：流动时间样本覆盖率低于阈值、且**没有**在制品明显漂移的直接证据 → 只展示实测参考误差，不给出一致 / 稳态 / 不一致结论。
- `consistent`：`relative_error_pct <= 5.0` 且窗口首尾 WIP 变化率 `abs(wip_end - wip_start) / max(wip_avg, 1.0) <= 0.15`，且证据质量为 `sufficient`。
- `transient_drift`：`relative_error_pct > 5.0` 且窗口首尾 WIP 变化率 `> 0.15` → 明确归因为**非稳态（期初库存消耗中 / 在制品持续积累）**，提示延长预热期或检查投料超负荷；该判定依据的是库存变化的直接证据，不受 CT 覆盖率不足影响。
- `inconsistent`：其余 `relative_error_pct > 5.0` 情况 → 提示检查计量单位、报废/返工损失或边界截断效应。

**证据质量与结论可信度分离**（T1.14）：输出 `ct_sample_coverage = 有进入时间戳的离界件 / 全部离界件`、`evidence_quality ∈ {sufficient, limited, none}` 与 `conclusion_reliable: bool`。
- 阈值常量：`CT_COVERAGE_SUFFICIENT_THRESHOLD = 0.9`（产品可信度控制阈值，可配置，并非利特尔法则的数学常数）、`WIP_DRIFT_EVIDENCE_THRESHOLD = 0.15`。
- 覆盖率 `< 0.9` 且无 WIP 漂移直接证据 → `insufficient_evidence` + `conclusion_reliable = false`；覆盖率 `>= 0.9` → 按现有误差与漂移规则判定。
- 旧版「覆盖率 < 0.9 即整体反推并跳过检验」的做法已废止（它会让期初库存消耗这类典型非稳态失去漂移信号）；本轮改为**允许计算、限制结论可信度**。

### 2.4 三类性能基准曲线与适用性门禁（V1.2）

#### 适用性门禁判定算法（`evaluate_curve_applicability`）

输入边界内子图，输出 `applicability_level`（`"high"` / `"reference"` / `"restricted"`）与 `reasons: list[str]`、`suggested_subrange: tuple[str, str] | None`：

1. 检查以下任一**受限条件**，命中即标 `"restricted"`：
   - 边界内存在 `assembly_process` 或 `bom_multiplier != 1.0` 的合流节点；
   - 边界内物料图存在有向环（返工回路）；
   - 边界内存在节点绑定到跨边界共享工人池，或同一共享工人池负荷 $> 100\%$；
   - 边界内存在多条并行分支且各分支工序结构不对称（非纯并行设备）；
   - 自动扫描最长无合流/无分支串联工艺子段，若长度 $\ge 2$，将其首尾节点 ID 写入 `suggested_subrange` 供前端一键切换。
2. 未命中受限条件，但命中以下任一条件，标 `"reference"`：
   - 多品种混流（`product_count >= 2`）；
   - 存在明显跨工序班次工时差异（极差比 $\ge 1.3$）；
   - 客户需求明显低于瓶颈能力（`customer_demand < 0.85 * r_b`），需在图上叠加水平需求线避免误读。
3. 否则标 `"high"`。

#### 曲线生成公式与横轴范围

- 横轴采样范围 $w \in [1, w_{\max}]$，其中 $w_{\max} = \max\left(4 \cdot W_0,\ 1.4 \cdot \text{current\_wip},\ 10\right)$，生成 40–60 个平滑采样点（在 $W_0$ 附近和 `current_wip` 处强制插点以保证折点精确）。
- 对每个 $w \ge 1$：
  - **Best Case**：$CT_{\text{best}}(w) = \max(T_0,\ w / r_b)$，$TH_{\text{best}}(w) = \min(w / T_0,\ r_b)$
  - **PWC**：$CT_{\text{pwc}}(w) = T_0 + (w - 1) / r_b$，$TH_{\text{pwc}}(w) = \dfrac{w}{T_0 + (w - 1) / r_b}$
  - **Worst Case**：$CT_{\text{worst}}(w) = w \cdot T_0$，$TH_{\text{worst}}(w) = 1 / T_0$
- 当 `applicability_level == "restricted"` 时，后端仍可在请求参数 `force_curves=True` 时计算，默认 `force_curves=False` 返回空数组 `curves=[]` 并附带 `reasons` 与 `suggested_subrange`。

### 2.5 波动性（Variability）与多机台 VUT 排队估算（V1.2）

#### （1）单工序纯加工变异系数 $CV_0$ 推导优先级

对边界内每个加工工序 $i$：
1. 若 `data.get("fieldCtSamplesSec")` 为长度 $\ge 3$ 的正数列表：
   $$\mu = \frac{1}{n}\sum x_k,\quad s = \sqrt{\frac{1}{n - 1}\sum (x_k - \mu)^2},\quad CV_{0,i} = \frac{s}{\mu}$$
   标记 `cv0_source = "stopwatch_samples"`，`cv0_sample_count = n`。
2. 否则若 `data.get("processCtCv")` 显式设置且 $\ge 0$：取该值，标记 `cv0_source = "node_config"`。
3. 否则取仿真配置 `ct_cv`（无仿真时默认 `0.10`），标记 `cv0_source = "global_default"`。

#### （2）有效加工时间变异系数 $CV_e$ 合成与拆解

- **故障贡献项**（当 $A_i < 1.0$ 且启用故障时；默认修复时间变异系数 $c_r = 1.0$，MTTR 取工序 `mttrMin` 或仿真配置 `mttr_min`）：
  $$\Delta CV_{\text{bd},i}^2 = (1 + c_r^2) \cdot A_i(1 - A_i) \cdot \frac{\text{MTTR}_i}{t_{0,i}}$$
- **换型贡献项**（当 $CO_i > 0$ 且批量 $B_i \ge 1$，按离散换型冲击近似，设换型自身变异 $c_{co} = 0.25$）：
  设每件均摊换型占比 $p_{co} = \frac{1}{B_i}$，基于期望 $t_{e,\text{base}} = t_{0,i} / A_i + CO_i / B_i$：
  $$\Delta CV_{\text{co},i}^2 = \frac{p_{co}(1 - p_{co}) CO_i^2 + p_{co} (c_{co} \cdot CO_i)^2}{t_{e,\text{base}}^2}$$
- **解析合成有效变异系数**：
  $$CV_{e,i} = \sqrt{CV_{0,i}^2 + \Delta CV_{\text{bd},i}^2 + \Delta CV_{\text{co},i}^2}$$
- 若存在带 V1.2 统计的仿真结果，同时输出实测值 `sim_cv_e`（工序实际在机总耗时标准差/均值）与 `sim_cv_a`（工件到达工序间隔标准差/均值）。

#### （3）到达变异系数 $CV_a$ 估计（静态回退与仿真传播）

- **有 DES 实测值时**：直接采用仿真事件流在线 Welford 算法记录的工序实测 `sim_cv_a`。
- **纯静态模式时**：采用串联传播近似（Linking Equation）：
  - 首工序默认 $CV_{a,1} = 0.5$（若供应商准交率 $< 95\%$ 按 $0.5 + (1 - \text{reliability}) \times 2.0$ 上调，上限 $1.5$），显式标注为假设值；
  - 下游工序由上游离去变异传递：$CV_{d,i-1}^2 \approx (1 - u_{i-1}^2) CV_{a,i-1}^2 + u_{i-1}^2 \left(CV_{e,i-1}^2 / \sqrt{m_{i-1}} + 1 - 1 / \sqrt{m_{i-1}}\right)$，并取 $CV_{a,i} = CV_{d,i-1}$。

#### （4）多服务台 Sakasegawa / Kingman 排队时长估算

当工序利用率 $u_i \in (0, 0.99)$、机台数 $m_i \ge 1$：
$$CT_{q,i} \approx \left(\frac{CV_{a,i}^2 + CV_{e,i}^2}{2}\right) \cdot \left(\frac{u_i^{\sqrt{2(m_i + 1)} - 1}}{m_i (1 - u_i)}\right) \cdot t_{e,i}$$
- $m_i = 1$ 时精确退化为经典 VUT 公式 $\frac{CV_a^2 + CV_e^2}{2} \cdot \frac{u}{1 - u} \cdot t_e$。
- 若 $u_i \ge 0.99$，标 `queue_unstable = True`、`estimated_queue_sec = None`（提示排队发散，不可用稳态公式）。
- 为瓶颈或排队最重工序生成 **利用率-排队敏感度曲线**（$u \in [0.50, 0.60, 0.70, 0.75, 0.80, 0.85, 0.90, 0.93, 0.95, 0.97]$）。

### 2.6 自动诊断规则表（9 条确定性规则）

在 `backend/factory_physics.py` 中实现 `generate_flow_diagnostics(...) -> list[FlowDiagnosticFindingOut]`，每条规则返回：`code`、`severity`（`"high" | "warning" | "info"`）、`title`、`trigger_phenomenon`（触发现象）、`diagnosis_summary`（诊断判断）、`action_checklist`（现场排查建议列表）、`related_node_ids`、`evidence`（键值对供展开查看）。

| `code` | 严重度 | 精确触发条件 |
|---|---|---|
| `over_release_high_wip` | `high` / `warning` | `wip_to_w0_ratio >= 2.5` 且 `th_to_rb_ratio >= 0.90`（或 `th >= 0.95 * demand`），且瓶颈 `starved_pct < 10%` |
| `unbalanced_wip_starvation` | `high` | `wip_to_w0_ratio >= 1.5` 且 `th < 0.85 * min(rb, demand)`，且瓶颈 `starved_pct >= 10%` |
| `downstream_blocking` | `warning` / `high` | 存在工序 `blocked_pct >= 10%` 且（`wip_to_w0_ratio >= 1.5` 或 `th < 0.90 * min(rb, demand)`） |
| `under_wip_starvation` | `warning` | `wip_to_w0_ratio < 1.1` 且 `th < 0.85 * min(rb, demand)`，且入口/瓶颈 `starved_pct >= 12%` |
| `variability_queue_amplification` | `high` / `warning` | 存在工序 `utilization_pct >= 85%` 且（`cv_e >= 0.5` 或 `estimated_queue_sec >= 2.0 * t_e`） |
| `non_steady_diverging` | `high` | 利特尔检验为 `transient_drift` 且期末 WIP 较期初增长 $> 20\%$，或存在静态工序负荷 $> 100\%$ |
| `lead_time_tail_risk` | `warning` | 存在仿真观测前置期且 `avg_ct > 0`、`p95_ct / avg_ct >= 1.8` |
| `demand_constrained_excess_wip` | `info` | `demand < 0.80 * rb` 且 `th >= 0.95 * demand` 且 `wip_to_w0_ratio >= 2.0` |
| `product_mix_bottleneck` | `high` | `unconstrained_capacity >= demand` 但存在分品种缺口（`any(p.gap > 0 for p in product_capacity)`） |

### 2.7 CONWIP 受控投料与 WIP 扫描实验（V1.3）

#### （1）DES 引擎真 CONWIP 门控（`backend/sim_engine.py`）

在 `SimulationConfigIn` 新增两个可选字段（默认值保证既有行为零改变）：
- `wip_cap_mode: Literal["none", "conwip"] = "none"`
- `wip_cap_units: int | None = Field(default=None, ge=1, le=100000)`

当 `wip_cap_mode == "conwip"` 且 `wip_cap_units` 有效时：
- **受控边界**：默认与 `manufacturing` 边界一致（若图谱配置了 `isMeasureStart` / `isMeasureEnd` 则作用于自定义区间）。
- **在制品计数器 `conwip_active`**：
  - 初始值 = 边界内所有受控中间缓冲初始队列件数总和（若初始值已超过 `wip_cap_units`，在 t=0 按比例裁剪边界内初始在制品至 `wip_cap_units` 并记录 `conwip_trimmed_initial_units`，避免出现“明明设了上限 10 却自带 100 件初始库存”的假实验）。
  - **入口放行判定**：边界入口工序在 `try_start_machine` 取料前检查 `conwip_active < wip_cap_units`；若满额则进入等待队列（机台计入 `starved` 或 `waiting_kanban`），不得取料开工。放行取料成功时 `conwip_active += 1`。
  - **出口释放与唤醒**：边界出口工序每完工产出 1 件（或报废离场 1 件）时，`conwip_active = max(0, conwip_active - 1)`，并立即调用入口工序的 `try_start_machine` 唤醒等待通行卡的机台。
  - **严格不变量**：整个仿真运行期间，`0 <= conwip_active <= wip_cap_units` 恒成立（在单测中强制断言）。

#### （2）WIP 扫描实验算法

- **输入（`WipSweepRequest`）**：
  - `target_service_level_pct: float = 95.0`（目标交付达成率）
  - `target_otd_pct: float | None = None`（可选按期交付率目标）
  - `wip_points: list[int] | None = None`（留空则基于 $W_0$ 自动生成 7–9 个去重递增整数点：`[0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0] * W_0`，保底最小为 `1`）
  - `sim_config: SimulationConfigIn`（默认 `replications=5`, `sim_days=20`, `warmup_days=3`）
- **统计输出（每个 `wip_cap` 点）**：
  - 多次复制的均值与 95% 置信区间半宽（使用 $t_{0.975, n-1}$ 或大样本 $1.96 \cdot s / \sqrt{n}$，Python 标准库实现内置小样本 $t$ 临界表 `df=1..30`）：`th_mean`, `th_ci95`, `ct_mean_days`, `ct_ci95_days`, `ct_p95_days`, `avg_wip_observed`, `service_level_pct`, `on_time_delivery_pct`, `final_delivery_rate_pct`, `bottleneck_label`, `bottleneck_util_pct`。
- **推荐区间算法**：
  - 找出满足 `service_level_pct >= target_service_level_pct`（若设了 OTD 目标则同时满足）的最小 `wip_cap_low`；
  - 取下一个缓冲裕度点（约 `ceil(wip_cap_low * 1.2)` 或扫描表中下一档）作为 `wip_cap_high`；
  - 若最高扫描点仍无法达标，明确返回 `target_achievable=False` 与原因（如需求超过瓶颈能力 $D > r_b$，限 WIP 无法解决产能不足），严禁胡乱推荐数字。
- **异步作业复用**：复用 `backend/routes.py` 中 `_SIM_EXECUTOR` + `_SIM_JOBS_LOCK` 模式新增 `_WIP_SWEEP_JOBS`，支持 `POST` 启动、`GET` 轮询进度（按“已完成扫描点数 × 复制数 / 总次数”更新 `progress_pct`）、`POST .../cancel` 取消。

---

## 3. 精确 Schema 与接口契约

### 3.1 `backend/schemas.py` 新增模型清单

```python
FlowBoundaryKind = Literal["manufacturing", "delivery", "custom_range"]
CurveApplicabilityLevel = Literal["high", "reference", "restricted"]

class FlowBoundarySimStatsOut(BaseModel):
    """单个测量边界内的同口径 DES 统计（V1.1 新增，V1.1.1 两轮审核修正）。"""
    boundary: FlowBoundaryKind
    wip_buffer_avg: float = 0.0        # 边界内缓冲排队时间平均件数
    wip_in_process_avg: float = 0.0    # 边界内在机时间平均件数（不含外部工单）
    wip_total_avg: float = 0.0         # wip_buffer_avg + wip_in_process_avg（成品等价件）
    wip_window_start: float = 0.0      # 预热结束瞬间边界总 WIP
    wip_window_end: float = 0.0        # 仿真结束瞬间边界总 WIP
    window_days: float = 0.0           # 半开窗口 [warmup, total) 长度
    entries_count: float = 0.0         # 统计期内进入边界件数
    exits_count: float = 0.0           # 统计期内合格离开边界件数
    scrap_out_count: float = 0.0       # 统计期内报废流出件数
    throughput_per_day: float = 0.0    # 合格吞吐 = exits_count / window_days
    scrap_out_per_day: float = 0.0     # 报废流出速率
    outflow_per_day: float = 0.0       # 全部离界速率 = 合格 + 报废
    # 三类流动时间（合格 / 报废 / 全部离界），无样本时为 None，分位数一律为 None
    avg_ct_days: float | None = None
    p50_ct_days: float | None = None
    p95_ct_days: float | None = None
    avg_ct_good_days: float | None = None
    p95_ct_good_days: float | None = None
    avg_ct_scrap_days: float | None = None
    p95_ct_scrap_days: float | None = None
    ct_sample_count: int = 0           # 全部离界件样本量
    ct_sample_good_count: int = 0      # 合格件样本量
    ct_sample_scrap_count: int = 0     # 报废件样本量
    ct_sample_coverage: float = 0.0
    lead_time_basis: Literal["observed", "inferred_littles_law", "no_output"] = "observed"
```

在现有模型上的**向后兼容增量字段**：
- `ProcessSimMetricOut` 新增（均有默认值 `None`）：
  - `avg_in_process_wip: float | None = None`（该工序平均在机件数，不含外部工单）
  - `sim_cv_a: float | None = None`（V1.2：工件到达间隔实测 CV）
  - `sim_cv_e: float | None = None`（V1.2：单件在机有效耗时实测 CV）
  - `sim_cv_d: float | None = None`（V1.2：完工离去间隔实测 CV）
- `SimulationResultOut` 新增（均有默认值）：
  - `flow_metrics_basis: str = "legacy_buffer_only"`（V1.1 新仿真写入 `"v1.1_boundary_aligned"`，V1.2 写入 `"v1.2_with_cv"`）
  - `lead_time_basis: str = "observed"`（无样本反推时写 `"inferred_littles_law"`，历史记录缺失时默认 `"legacy"`）
  - `system_avg_wip_units: float | None = None`（全图缓冲 + 全图在机）
  - `in_process_avg_wip_units: float | None = None`（全图在机平均件数）
  - `flow_boundaries: dict[str, FlowBoundarySimStatsOut] = Field(default_factory=dict)`（键为 `"manufacturing"`、`"delivery"`、可选 `"custom_range"`）
- `SimulationConfigIn` 新增（V1.3，默认值保持向后兼容）：
  - `wip_cap_mode: Literal["none", "conwip"] = "none"`
  - `wip_cap_units: int | None = Field(default=None, ge=1, le=100000)`

新增工厂物理学诊断响应模型（`FlowDiagnosticsOut`）：
- `boundary: FlowBoundaryKind`
- `boundary_label: str`
- `boundary_fallback_reason: str | None = None`
- `data_source_mode: Literal["simulation", "static_estimate"]`
- `simulation_run_id: str | None = None`
- `simulation_graph_changed: bool = False`（若关联仿真基于旧图谱，前端醒目提示）
- `static_basis: Literal["current", "snapshot", "fingerprint_matched", "current_unverified"]`（静态基准的输入来源；`current_unverified` 时**不使用**历史仿真运行点）
- `input_changed_reasons: list[str]`、`data_source_note: str | None`
- `unit_basis_note: str`（如 `"单一成品件"` / `"按 BOM 折算成品等价件"` / `"多品种混合件"` / `"该子段实际零件单位（子段内部无单位转换，未折算成品）"`）
- `effective_available_time_sec_per_day: float = 28800.0`（本次诊断实际使用的每日有效工作时间：仿真覆盖工时 > 快照覆盖工时 > 画布可用工时；r_b / T0 / 吞吐与流动时间换算统一使用该值）
- `core: FlowCoreMetricsOut`（含 `th_per_day`, `wip_units`, `wip_buffer_units`, `wip_in_process_units`, `ct_days`, `ct_p95_days`, `rb_per_day`, `t0_eff_days`, `t0_net_days`, `w0_units`, `wip_to_w0_ratio`, `ct_to_t0_ratio`, `th_to_rb_ratio`, `customer_demand_per_day`, `boundary_demand_per_day`, `unconstrained_capacity_per_day`, `demand_constrained_deliverable_per_day`, `bottleneck_node_id`, `bottleneck_label`, `t0_basis`, `rb_basis`）
- `flow_balance: FlowBalanceOut`（含 `status`, `window_days`, `wip_start_units`, `entries_count`, `exits_good_count`, `scrap_out_count`, `wip_end_units`, `residual_units`, `residual_pct`, `good_throughput_per_day`, `scrap_out_per_day`, `outflow_per_day`, `avg_ct_good_days`, `avg_ct_scrap_days`, `avg_ct_all_days`, `ct_sample_good_count`, `ct_sample_scrap_count`, `ct_sample_all_count`, `explanation`）
- `littles_law: LittlesLawCheckOut`（含 `status`, `expected_wip`, `observed_wip`, `relative_error_pct`, `wip_window_start`, `wip_window_end`, `entries_count`, `exits_count`, `scrap_out_count`, `outflow_per_day`, `ct_sample_coverage`, `evidence_quality`, `conclusion_reliable`, `explanation`）
- `applicability: CurveApplicabilityOut`（含 `level`, `reasons`, `suggested_subrange`）
- `benchmark_at_current_wip: BenchmarkAtWipOut | None`（当前 WIP 下 Best / PWC / Worst 对应的 TH 与 CT，以及当前点相对 PWC 的位置标签）
- `curves: list[BenchmarkCurvePointOut]`（V1.2：`wip`, `th_best`, `th_pwc`, `th_worst`, `ct_best_days`, `ct_pwc_days`, `ct_worst_days`）
- `process_variability: list[ProcessVariabilityOut]`（V1.2：每道工序的 `t0_sec`, `te_sec`, `machines`, `utilization_pct`, `cv0`, `cv0_source`, `cv0_sample_count`, `cv_e_breakdown`, `cv_e`, `cv_a`, `cv_a_source`, `estimated_queue_sec`, `queue_unstable`, `queue_share_pct`）
- `utilization_sensitivity: list[UtilSensitivityPointOut]`（V1.2：主排队放大工序在 50%–97% 利用率下的预期排队时长曲线）
- `findings: list[FlowDiagnosticFindingOut]`（自动诊断列表，按 `high > warning > info` 排序）

### 3.2 REST API 清单

| 阶段 | 方法与路径 | 请求体 / 查询参数 | 响应模型 |
|---|---|---|---|
| V1.1 | `POST /api/alternatives/{alt_id}/flow-diagnostics` | `{ boundary?: "manufacturing"\|"delivery"\|"custom_range", simulation_run_id?: str\|null, subrange_start_id?: str\|null, subrange_end_id?: str\|null, force_curves?: bool }` | `FlowDiagnosticsOut` |
| V1.3 | `POST /api/alternatives/{alt_id}/wip-sweep/jobs` | `WipSweepRequest` | `WipSweepJobOut` (202) |
| V1.3 | `GET /api/wip-sweep-jobs/{job_id}` | — | `WipSweepJobOut` |
| V1.3 | `POST /api/wip-sweep-jobs/{job_id}/cancel` | — | `WipSweepJobOut` |
| V1.3 | `POST /api/alternatives/{alt_id}/wip-sweep/apply-candidate` | `{ name: str, recommended_wip_cap: int, description?: str }` | `AlternativeOut` (201，克隆方案并写入推荐 CONWIP 配置/备注) |

### 3.3 MCP Server 工具清单（`backend/mcp_server.py`）

- **V1.1/V1.2 新增 `diagnose_flow_physics`**：
  - 参数：`alternative_id`（必填）、`boundary`（默认 `"manufacturing"`）、`simulation_run_id`（可选，默认自动取最新未过期仿真）、`include_curves`（默认 `False`，避免冗余点列撑爆上下文）、`include_all_processes`（默认 `False`，仅返回排队贡献 Top 5 工序）。
- **V1.3 新增 `run_wip_sweep_experiment`**：
  - 参数：`alternative_id`、`target_service_level_pct`（默认 `95.0`）、`wip_points`（可选）、`sim_days`（默认 `20.0`）、`warmup_days`（默认 `3.0`）、`replications`（默认 `5`）。
  - 返回紧凑汇总表 + 达标推荐区间 + 瓶颈迁移摘要。

---

## 4. 前端 UI 架构与业务文案规范

### 4.1 模块集成位置

1. **`NavRail.tsx` & `App.tsx`**：
   - `ActiveTab` 扩展为 `'canvas' | 'yamazumi' | 'infoflow' | 'compare' | 'simulation' | 'flow_diagnostics' | 'resilience'`。
   - 新增图标与菜单项：`{ id: 'flow_diagnostics', label: '流动诊断', icon: Gauge }`（来自 `lucide-react`）。
   - `App.tsx` 中用 `React.lazy` 懒加载 `FlowDiagnosticsPanel`。
2. **`DiagnosticsDrawer.tsx`**：
   - 在顶部增加精简中文入口卡（若已加载诊断摘要，显示一行通俗结论如“当前在制品为理想最小值的 X 倍”，并提供「打开流动诊断」按钮切换 `activeTab`）。
3. **`ProcessInspector.tsx`（仅 V1.2）**：
   - 在现有「高级参数」折叠区中增加可选输入「加工时间波动系数（CV，留空自动估算）」；若节点已有现场秒表样本 `fieldCtSamplesSec`（$\ge 3$ 条），在其下方展示只读徽章「已由现场 N 次秒表样本自动计算：CV = 0.xx」。

### 4.2 界面业务术语对照（前台文案必须遵守）

| 技术概念 | 前台主展示中文（强制） | 允许在括号/悬浮提示中的轻注 |
|---|---|---|
| Throughput (`TH`) | 实际吞吐量 / 有效产出 | `TH` |
| Work In Process (`WIP`) | 平均在制品（含排队与在机） | `WIP` |
| Cycle Time (`CT`) | 平均流动时间 | `CT` |
| Bottleneck Rate (`r_b`) | 瓶颈有效产能上限 | `r_b` |
| Raw Process Time (`T_0`) | 原始流程时间（无等待纯过站） | `T_0` |
| Critical WIP (`W_0`) | 理想临界在制品 | `W_0` |
| Best Case / PWC / Worst Case | 理想基准 / 一般随机参考 / 最差基准 | `Best Case` / `PWC` / `Worst Case` |
| Variability (`CV_e`, `CV_a`) | 工序加工波动 / 来料到达波动 | `CV` |
| CONWIP | 受控在制品拉动（封顶投料） | `CONWIP` |

---

## 5. 分阶段可执行开发计划（Task 清单）

请按 **V1.1 → V1.2 → V1.3** 严格顺序执行。每个阶段完成后必须跑完该阶段的 DoD 检查项并通过全部测试，再进入下一阶段或提交 Git commit。

### 阶段 V1.1：统一计量边界 + 基础流动诊断（P0）

#### `T1.1` 离散仿真引擎补齐在机 WIP 与同边界统计
- **改动文件**：`backend/sim_engine.py`, `backend/schemas.py`, `backend/sim_cache.py`, `backend/routes.py`
- **实现要点**：
  1. 在 `_MachineSim` 增加 `in_process_area_wip: float = 0.0`，每次 `transition()` 时若 `self.current_item is not None and not self.is_foreign_work`，累加 `dt` 到 `in_process_area_wip`（仅计 `max(self.state_since, warmup_sec)` 之后时段）。
  2. 在 `_Item` 新增 `mfg_entered_at: float | None = None`、`custom_entered_at: float | None = None`；在首道工序开工取料、末道工序完工、客户发货三个节点精确记录各自边界的进入/离开时间戳与计数。
  3. 在事件循环注册 `WARMUP_END` 事件（时刻 `warmup_sec`），精确快照各边界的 `wip_window_start`；在仿真收尾（`total_sec`）精确记录各边界的 `wip_window_end`。
  4. 为 `SimulationResultOut` 填充 `flow_metrics_basis="v1.1_boundary_aligned"`、`lead_time_basis`（`observed` vs `inferred_littles_law`）、`in_process_avg_wip_units`、`system_avg_wip_units`（全图缓冲 + 全图在机）及 `flow_boundaries` 字典（`manufacturing`、`delivery`，若配置了度量区间则加 `custom_range`）。
  5. **保持 `avg_wip_units` 仍为缓冲排队平均 WIP**，确保原有 134 项测试零破坏。
  6. 将 `backend/sim_cache.py` 中 `SIM_ENGINE_VERSION` 递增为 `"v1.1-flow-boundary-wip"`；在 `backend/routes.py` 的 `_load_stored_sim_result` 中对缺失 `flow_metrics_basis` 的历史数据标记 `"legacy_buffer_only"`，对缺失 `lead_time_basis` 标记 `"legacy"`。
- **自检命令**：
  ```powershell
  & "C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe" -m pytest -q
  ```

#### `T1.2` 新建工厂物理学核心引擎（基础版）与 REST 接口
- **改动文件**：新建 `backend/factory_physics.py`，修改 `backend/schemas.py`, `backend/routes.py`
- **实现要点**：
  1. 实现子图边界提取器（`manufacturing` / `delivery` / `custom_range` / 可选 `subrange_start_id`..`subrange_end_id`）。
  2. 实现单工序 $t_{e,i}$、路径 $T_{0,\text{eff}}$ & $T_{0,\text{net}}$、瓶颈速率 $r_b$（区分单品种最大流与多品种固定配比 $\lambda_{\max} \cdot D$）、临界在制品 $W_0 = r_b \times T_0$。
  3. 实现利特尔法则一致性检验（含 `skipped_static` / `skipped_inferred_ct` / `skipped_legacy_sim` / `consistent` / `transient_drift` / `inconsistent` 完整分支）。
  4. 实现适用性门禁判定（`high` / `reference` / `restricted` + `suggested_subrange`）以及基础 6 条流动诊断规则（过量投料、失衡饥饿、下游阻塞、低 WIP 断料、非稳态发散、需求受限/品种卡点）。
  5. 在 `backend/routes.py` 注册 `POST /api/alternatives/{alt_id}/flow-diagnostics`（自动关联最新已完成且可选校验 `graph_changed` 的仿真记录，也可显式传 `simulation_run_id`）。

#### `T1.3` 数学黄金案例测试（V1.1 集合）
- **改动文件**：新建 `tests/test_factory_physics_golden.py`
- **必须覆盖的黄金案例**：
  1. **案例 G1（无排队 5 机串联线）**：5 道工序，每道 `ct=360s`（6 分钟），`machines=1`，`uptime=100%`，`yield=100%`，`co=0`，`ct_cv=0`，`avail_sec=28800`（8h），中间缓冲初始库存全为 0，日需求 80 件/天。断言：
     - $T_0 = 30\text{ min} = 0.0625\text{ 天}$，$r_b = 80\text{ 件/天}$，$W_0 = 5.0\text{ 件}$；
     - DES `manufacturing` 边界：`wip_buffer_avg ≈ 0`，`wip_in_process_avg ≈ 5.0`（允许误差 $\pm 0.2$），`wip_total_avg ≈ 5.0`，`littles_law.status == "consistent"`，`relative_error_pct < 3.0`。
  2. **案例 G2（并行机台 $m=2$）**：某瓶颈工序 `ct=600s`, `machines=2`。断言：单件 $t_e = 600\text{s}$（不除以 2），工序速率翻倍，$T_0$ 包含完整的 `600s`。
  3. **案例 G3（多品种需求受限 vs 瓶颈速率 $r_b$）**：复用既有 3 品种（900/50/50，A 专用产能 480）案例。断言：`customer_demand=1000`，`demand_constrained_deliverable=580`，`unconstrained_capacity=1080`，`rb_per_day` 等于固定配比满载上限（约为 `480 / 0.9 = 533.3` 件/天，绝不等于 580 或 1080）。
  4. **案例 G4（期初库存消耗 / 非稳态发散）**：高期初库存 + 断供或超负荷投料。断言：`littles_law.status == "transient_drift"` 且触发 `non_steady_diverging` 诊断。
  5. **案例 G5（BOM 装配合流降级）**：2:1 装配合流图。断言：`applicability.level == "restricted"`，给出 `suggested_subrange` 且不强行输出串联曲线。
  6. **案例 G6（历史仿真记录向后兼容）**：构造缺新字段的旧 JSON 经过 `_load_stored_sim_result`，断言反序列化成功且 `flow_metrics_basis == "legacy_buffer_only"`，`littles_law.status == "skipped_legacy_sim"`。

#### `T1.4` 前端基础「流动诊断」页与 MCP 工具
- **改动文件**：
  - `frontend/src/types/vsm.ts`, `frontend/src/api/client.ts`
  - 新建 `frontend/src/components/FlowDiagnosticsPanel.tsx`
  - 修改 `frontend/src/components/shell/NavRail.tsx`, `frontend/src/App.tsx`, `frontend/src/components/shell/DiagnosticsDrawer.tsx`
  - 修改 `backend/mcp_server.py`, `.agents/skills/vsmtool-modeling/SKILL.md`, 新增 MCP 测试于 `tests/test_mcp_server.py`
- **实现要点**：
  - 页面包含：顶部边界切换栏 + 口径徽章、核心 6 指标卡片（含单位切换“件/天 ↔ 件/小时”）、利特尔法则一致性自检条、当前 WIP 对标三基准摘要表、自动诊断卡片（支持点击高亮定位画布节点 & 折叠「查看技术细节」）。
  - MCP 注册 `diagnose_flow_physics` 工具，并在 `tests/test_mcp_server.py` 增加调用回归测试。
- **V1.1 DoD**：`pytest -q` 全绿（新增 $\ge 12$ 项测试）、`npm run build` 零报错、通过真实启动或测试客户端验证 `/api/alternatives/{alt_id}/flow-diagnostics` 响应。

---

### 阶段 V1.1.1：流动计量正确性修复（T1.5–T1.8，独立审核后插入）

> **背景**：V1.1 完成后经独立审核，复现出 5 项计量正确性问题（子区间复用全线统计、提前舍入、装配合流单位不一致、静态估算物理矛盾、统计窗口两端重复计数）与 5 项工程问题（历史仿真与当前模型隔离不足、前端时间单位只做速率、请求失败残留旧数据、REST/MCP 重复逻辑、模块拆包）。审核结论：**暂缓 V1.2，先修计量正确性**。模块拆包推迟到 V1.2。

#### `T1.5` 测量边界身份与输入版本隔离
- **改动文件**：`backend/sim_engine.py`, `backend/sim_cache.py`, `backend/schemas.py`, `backend/factory_physics.py`, 新建 `backend/flow_diagnostics_service.py`, `backend/routes.py`, `backend/mcp_server.py`
- **实现要点**：
  1. 每个边界统计记录 `start_node_id` / `end_node_id` / `included_node_ids`；`_match_sim_boundary` 先比对起止节点、再比对包含节点集合（忽略引擎隐含缓冲 `__in_` / `__out_` / `__mid_` 前缀），不一致时回退静态并写明「仿真时的区间为 A → B，与当前请求的区间不一致」。
  2. 输入版本隔离：输出 `static_basis ∈ {current, snapshot, fingerprint_matched, current_unverified}`、`input_changed_reasons`（图谱结构 / 客户需求 / 每日可用工时 / 产品与品种需求 / 班次日历）与 `data_source_note`。
  3. 旧口径历史结果按 legacy 处理（`in_process_basis="legacy"`，守恒与利特尔均 `skipped_legacy_sim`），**不得作为新口径结果复用**。
  4. `SIM_ENGINE_VERSION` 递增为 `v1.1.1-flow-conservation`（指纹含引擎版本，旧缓存自动失效）；`flow_metrics_basis` 改为 `v1.1.1_half_open_conservation`。
  5. REST 与 MCP 共用 `flow_diagnostics_service.build_flow_diagnostics_for_alternative`；显式 `simulation_run_id` 不存在或不属于该方案 → REST 404 / MCP `ValueError`。

#### `T1.6` 数值精度与半开统计窗口
- 聚合段去掉全部提前舍入（1 秒节拍的流动时间不再被舍成 0），核心指标保留 6–9 位小数，格式化交给展示层。
- 统计窗口改为半开区间 `[warmup, total)`：同一时间戳下快照事件（优先级 0）先于普通事件，结束时刻的事件不计入统计，窗口两端不再重复计数。

#### `T1.7` 计量单位、流量守恒与利特尔检验
- `_units_compatible`：边界含 `assembly_process` 或 BOM 配比 ≠ 1 → 守恒与利特尔均 `skipped_incompatible_units`（保留窗口与速率字段，不再误判非稳态）。
- 报废纳入守恒与利特尔检验；分别保留合格品吞吐、报废流出量、全部离界速率及其对应 CT，主界面「实际吞吐量」仍采用合格品口径。
- **守恒优先**：守恒不成立时利特尔直接 `inconsistent` 并说明残差，同时新增 `flow_balance_broken` 诊断项。
- 流动时间样本：只要有样本即按实测检验并披露 `ct_sample_coverage`；完全没有样本（`no_output` 或离界件全为预装件）才反推并 `skipped_inferred_ct`。

#### `T1.8` 静态估算、前端展示、文档与 E2E
- 静态估算给出物理一致的在机件与流动时间（`wip_in_process = TH × T0`、`ct = T0 + 缓冲 WIP / TH`、`ct_p95 = None` + `static_estimate_note`），复杂网络给 `unavailable` + 说明；基准位置改为中性文案「静态估算或历史不完整数据，不作运行优劣判断」。
- 前端：流动时间按量级自动显示秒 / 分钟 / 小时 / 天；P95 空值显示「暂无数据」；新增流量守恒卡片、输入已变更 / 未核验 / 静态估算说明与旧口径提示；「查看技术细节」内新增守恒明细与样本覆盖率；请求绑定「方案 + 边界 + 子段」键，切换或失败时不残留旧结果。
- 文档：`docs/user-manual.md` 新增第 10 章「流动诊断（工厂物理学）」、本节、以及 `.agents/skills/vsmtool-modeling/SKILL.md` 同步新状态与「守恒优先」读法。
- E2E：新增 `frontend/e2e/flow-diagnostics.spec.ts`（静态口径冒烟 + 仿真后仿真实测口径 + 切换边界不残留旧结果）。

#### V1.1.1 黄金案例验收（G7–G16）

| 案例 | 场景 | 关键断言 |
|---|---|---|
| G7 | 五工序全线仿真后改查 P2–P3 子段 | 回退静态并写明仿真时的区间；重设度量点重跑后动态 WIP ≈ 2 件、CT ≈ 12 min |
| G8 | 单工序 1 / 5 / 10 / 30 / 60 秒节拍 | 流动时间不被舍入为 0（相对误差 < 1%），利特尔一致、守恒成立 |
| G9 | 2+1 BOM 稳定装配 | 守恒与利特尔均 `skipped_incompatible_units`、不误判非稳态，`r_b = 240`、`t0_basis = critical_path` |
| G10 | 无排队静态串联线 | 在机 5 件、CT = 30 min、P95 为空、`in_process_basis = static_estimate`、基准位置中性 |
| G11 | 统计窗口 1 / 2 / 4 天 | 进入 = 离开 = 80 / 160 / 320 件，期初 = 期末 = 5 件，两端无重复计数 |
| G12 | 输入版本隔离 | 有快照 → `snapshot` + 变更项列表；无快照且指纹一致 → `fingerprint_matched`；改图谱后 → `current_unverified` |
| G13 | 高报废但稳定运行 | 守恒成立（残差 0）；合格吞吐 / 报废流出 / 全部离界速率及各自 CT 分别保留；主界面吞吐为合格品口径；利特尔按全部离界件一致 |
| G14 | 交付边界欠交 + 补交 | 离界件数与客户实发量一致（每次发货只统计一次），守恒成立 |
| G15 | 无出界件 / 只有预装件出界 | `no_output` 与 `inferred_littles_law` 均 `skipped_inferred_ct`，不给出误差 |
| G16 | 非零库存的不同测量区间 | 边界身份正确（终点缓冲队列不入界），进入终点缓冲即出界，守恒成立 |

补充回归：样本部分覆盖（如期初预装件占多数）时仍按实测样本检验并披露覆盖率；旧口径记录被改写后不得作为新口径结果复用；REST 与 MCP 结果逐字段一致。

- **V1.1.1 DoD**：`pytest -q` 全绿（172 项）、`ruff check backend tests` 全绿、`npm run build` 零错误、`npm run e2e:fast` 全过；**完成后停在 V1.1.1 等待独立审核，不进入 V1.2，不自行提交 Git**。

---

### 阶段 V1.1.1 收尾整改（T1.9–T1.16，第二轮独立审核后插入）

> **背景**：第一轮 V1.1.1 自动化验证全绿，但独立审核用额外业务反例复现出 3 个 P0（无快照仍跨版本混算、班次覆盖导致 TH 与 r_b 用不同工时、连续缓冲区漏记流出）、4 个 P1（无样本仍出虚假 P95、报废三口径 CT 未分离、低覆盖率处理有条件批准、BOM 子段单位混用）与 2 项 P2（统计窗口差异说明、前端两处文案）。审核结论：**暂不通过最终验收、暂缓提交，再做一轮范围明确的收尾整改**。范围锁定 V1.1.1，不进入 V1.2，不自行提交 Git。
>
> **执行约束**：先写反例测试确认能复现问题，再修实现；保留既有测试，不修改既有业务断言迁就新实现（审核批准版本号 / 口径字符串断言可更新）；不引入新的 Python 依赖；不扩展完整装配网络守恒；同步更新本计划、用户手册与技能说明。

#### `T1.9` 无快照且未核验时禁止跨版本混算（G12b）
- `flow_diagnostics_service`：`static_basis == "current_unverified"`（无输入快照且指纹失配 / 无法核验）时**不再把历史仿真传入** `compute_flow_diagnostics`，`simulation_graph_changed` 置 `False`，提示改为「无法确认它与当前画布的输入一致：本次不使用该次仿真的运行点」。
- `compute_flow_diagnostics` 入口加同样护栏（`static_basis == "current_unverified"` 且带 simulation → 丢弃 simulation，保留 `simulation_run_id` 供单独展示）。
- 效果：禁止跨版本 TH/r_b、WIP/W₀、基准优劣评级与依赖两套输入的诊断；可单独展示历史仿真原始指标与当前画布静态基准。
- MCP `run_discrete_simulation` 入库时补齐输入快照与指纹（与 REST 同口径），避免 MCP 侧仿真记录一律落入「未核验」。

#### `T1.10` 统一仿真覆盖工时、快照工时与前端换算（G20、G21）
- 新增入参 / 响应字段 `effective_available_time_sec_per_day`；**唯一取值规则**（收尾复审意见 A 已统一）= 该次仿真实际采用的 `daily_working_sec` → 输入快照记录的班次覆盖工时 → 画布可用工时；r_b、T₀、吞吐与流动时间换算统一使用该值。
- 前端 `FlowDiagnosticsPanel` 的「件/天 ↔ 件/小时」与流动时间换算改用该字段，不再自行取画布可用工时；顶部显示本次有效工时，与画布设置不一致时标注。

#### `T1.11` 修复连续缓冲区跨界流出漏记（G16b）
- 出界计量集中到「工件实际到达某个缓冲」事件（`_on_arrive_at_buffer`），`_Item` 增加三类「已记录出界」标记，`_record_mfg_exit` / `_record_delivery_exit` / `_record_custom_exit` 改为幂等，保证每个离界件只记录一次。
- 覆盖：工序直入终点缓冲、缓冲直转下一缓冲、终点缓冲容量受限（已满不转移、已转移必计数且不重复）。
- **已知缺口（不在本轮范围，登记为后续 P1）**：缓冲 → 缓冲转移落地后**不触发下游工序投料**（`try_feed_downstream` 只在供应商到货、`PROC_DONE` 与阻塞机台释放时调用），连续缓冲区场景下下游工序可能不会自动取料，影响仿真的实际生产流动。本轮 G16b 第三个用例改为验证「终点缓冲容量受限」，只能证明到达件数被完整记录、不重复计数、守恒成立，**不代表跨缓冲自动投料语义已完整支持**；修复前不得把连续缓冲区 / 跨缓冲自动投料模型作为完整生产能力案例对外展示。详见下文「收尾复审整改」D 项与阶段 V1.2 前置修复项。
  > **后续**：该缺口已在 V1.2 `T2.0` 修复（2026-12-23，见阶段 V1.2 章节），本条保留为 V1.1.1 当时状态。

#### `T1.12` 无 CT 样本时 P50 / P95 返回 null（G15b）
- 有实测样本：平均 / P50 / P95 均取实测；无样本有流出：平均 CT 可由利特尔反推并标 `inferred_littles_law`，P50 / P95 为 `null`；无样本无流出：全部为 `null`（`no_output`）。
- 禁止把全部离界件 CT 填入缺少样本的合格品 CT。

#### `T1.13` 补齐合格 / 报废 / 全部离界件的独立 CT 与样本量（G13b）
- 引擎新增报废件 CT 样本列表与 `avg_ct_scrap_days` / `p95_ct_scrap_days` / `ct_sample_scrap_count`；三类各自独立，允许某一群体没有有效样本；样本完整时 `CT_all` 为按样本量加权，`TH_all = TH_good + TH_scrap`。
- `FlowBalanceOut` 补 `avg_ct_scrap_days` 与三类样本量，前端技术细节同步展示。

#### `T1.14` 低覆盖率与检验结论可信度分离（G22）
- 新增 `evidence_quality ∈ {sufficient, limited, none}`、`conclusion_reliable: bool` 与阈值常量 `CT_COVERAGE_SUFFICIENT_THRESHOLD = 0.9`、`WIP_DRIFT_EVIDENCE_THRESHOLD = 0.15`；覆盖率不足且无 WIP 漂移直接证据时返回新状态 `insufficient_evidence`（只给参考误差，不给稳态结论）。详见 §2.3（1）。

#### `T1.15` BOM 独立子段单位统一（G23）
- 采用审核推荐方案一：自定义子段内部无装配、且内部 BOM 配比均为 1 时，统一使用**该子段实际零件单位**（需求 × 出口节点单位系数、节点产能乘回单位系数、静态 WIP 用零件口径），`unit_basis_note` 写明「该子段实际零件单位（子段内部无单位转换，未折算成品）」，并新增 `core.boundary_demand_per_day`。
- 修复 `_compute_unit_factors` 对「工序 → 工序」直连边的传播缺陷（工序前驱系数 = 下游工序系数 × 该边 BOM），与引擎 `_compute_bom_unit_factors` 对齐。

#### `T1.16` 统计窗口差异说明与前端文案调整
- 已有仿真但测量区间不匹配时，徽标文案由「尚无仿真记录」改为「当前区间暂无匹配的仿真结果」；未核验时改为「历史仿真输入未核验，未参与本次计算」。
- 静态估算说明中的具体计算公式移入「查看技术细节」折叠区，主界面只留业务说明。
- 新增统计窗口口径说明：本页按半开窗口［预热结束，仿真结束）计数，仿真结果页历史字段仍按旧窗口统计，同一次仿真出现小幅差异属正常；新结果逐步统一，历史结果保留原始口径。

#### 第二轮整改的版本与口径常量
- `SIM_ENGINE_VERSION = "v1.1.1-flow-conservation-2"`（指纹含引擎版本，旧缓存自动失效）。
- `FLOW_BASIS_CURRENT = "v1.1.2_local_units_conservation"`（引擎输出与诊断层共用同一常量；旧口径结果继续按 legacy 降级，不参与守恒与利特尔检验）。
- 收尾复审已批准这两个版本号；~~**遗留建议（不阻塞）**：后续把引擎版本号与流动统计口径号的命名统一（例如同用 `v1.1.2` 语义前缀），避免两套编号出现不同步。~~ **已决定不统一编号（2026-12-24，V1.2 复审 P2-2）**：两者概念不同、独立演进，改为单一定义 + 明确职责注释，见文末「V1.3 收尾整改」。

#### 第二轮黄金案例验收（G12b / G13b / G15b / G16b / G20 / G21 / G22 / G23）

| 案例 | 场景 | 关键断言 |
|---|---|---|
| G12b | 无快照且指纹失配后查询诊断 | 不出现跨版本 TH/r_b、WIP/W₀、基准优劣评级与依赖两套输入的诊断；按当前画布静态估算 |
| G13b | 高报废稳定线 / 合格群体无样本 | 三类 CT 与样本量各自独立；`CT_all` 按样本量加权；合格无样本时其 CT 保持为空 |
| G15b | 只有预装件出界 / 无出界件 | `inferred_littles_law` 时 P50 / P95 为空；`no_output` 时全部为空 |
| G16b | 工序直入终点缓冲 / 缓冲直转 / 终点缓冲容量受限 | 流出被完整记录、每个离界件只记一次、守恒成立 |
| G20 | 默认 8h、仿真覆盖 4h | 诊断统一使用 4h 工时换算，r_b / T₀ / TH 同口径 |
| G21 | 仿真后改画布工时再看历史 | 仍按该次仿真的有效工时，不与当前画布混用 |
| G22 | 覆盖率极低且无漂移 / 覆盖率极低但 WIP 明显漂移 | 前者 `insufficient_evidence` + `conclusion_reliable=false`；后者仍可报 `transient_drift` |
| G23 | 壳体上游独立子段（每成品耗 2 个壳体） | 子段按零件单位计量，WIP / TH / CT 可比，`r_b` 与出口系数正确 |

- **本轮 DoD**：`pytest -q` 全绿（187 项 = 既有 172 + 新增 15 项反例）、`ruff check backend tests` 全绿、`npm run build` 零错误、`npm run e2e:fast` 全过；**完成后停下等待独立复审，不进入 V1.2，不自行提交 Git**。

#### 收尾复审整改（A / B / C / D，提交前处理）

> **背景**：第二轮整改经独立复审，结论为「**建议通过 V1.1.1 收尾验收、可以提交**」；四项决定均已批准（golden 状态集合补 `insufficient_evidence`、引擎版本号更新、MCP 入库补快照与指纹、缓冲→缓冲不触发下游投料不阻塞本轮但登记后续 P1）。复审另提出三项不阻塞、但应在提交前处理或记录的小问题，与第 4 项一起构成 A / B / C / D。
>
> **范围约束**：仍锁定 V1.1.1，不进入 V1.2 实现；不新增 Python 依赖；改动保持最小范围。

- **A 有效工时优先级实现与注释不一致** → 统一为唯一规则：**该次仿真实际采用的有效工时优先**（`sim_result.daily_working_sec` → 输入快照记录的班次覆盖工时 → 画布可用工时），并同步 `flow_diagnostics_service` 模块 docstring、T1.10 条目与本条说明。快照与结果字段不一致时（例如事后修改了班次日历）以结果字段为准，保证「诊断所用工时 = 该次仿真实际工时」。
- **B legacy 仿真仍可能参与部分动态诊断** → 旧口径结果限定为**只读历史展示**：
  - 不参与当前基准比较：`benchmark_at_current_wip` 返回 `null`（前端基准卡改为「只作历史展示，不参与当前基准比较」提示）；
  - 不参与瓶颈、过量投料、阻塞与饥饿等动态诊断：`sim_proc_by_id` 置空并新增 `dynamic_allowed` 门禁，停用 `over_release_high_wip` / `unbalanced_wip_starvation` / `downstream_blocking` / `under_wip_starvation` / `demand_constrained_excess_wip`；仅保留基于当前画布静态指标的项目（`non_steady_diverging` 的静态负荷分支、`product_mix_bottleneck`、`product_routing_broken`）；
  - 前端诊断卡同步提示「旧口径历史结果不参与动态诊断」。
- **C 显式指定的仿真运行 ID 应检查状态** → `_resolve_run` 显式分支要求 `status == completed` 且结果非空；`running` / `failed` / 结果为空时抛 `LookupError` 并给出明确原因（REST 404 detail、MCP `ValueError`），不再继续解析结果 JSON。默认口径同步改为「最新一条已完成**且有结果**的记录」，避免解析空结果。
- **D 登记「缓冲 → 缓冲转移后不触发下游工序自动投料」为后续 P1** → 见 T1.11「已知缺口」与阶段 V1.2 前置修复项；**修复前不得宣称连续缓冲区 / 跨缓冲自动投料场景已完整支持**，也不得把该类模型作为完整生产能力案例对外展示。

##### 收尾复审回归用例（`tests/test_factory_physics_v111_audit.py` 新增 5 项）

| 用例 | 场景 | 关键断言 |
|---|---|---|
| `test_review_a_simulation_hours_win_over_snapshot_hours` | 仿真后把同一班次日历由 4h 改成 6h | `effective_available_time_sec_per_day` 仍为该次仿真实际采用的 14400s |
| `test_review_b_legacy_sim_is_read_only` | 同一份仿真结果分别按新口径 / 旧口径计算 | 新口径有动态诊断与基准；旧口径 `benchmark_at_current_wip is None` 且无动态诊断码，主指标仍可只读展示 |
| `test_review_b_legacy_record_via_rest` | REST 路径把记录口径改为旧口径 | 基准为 `null`、无动态诊断码 |
| `test_review_c_explicit_run_id_requires_completed` | 显式传 `running` / `failed` / 结果为空的记录 | 404 且 detail 说明原因；默认口径在唯一记录结果为空时按静态估算 |
| `test_review_c_mcp_reports_reason_for_unfinished_run` | MCP 显式传未完成记录 | 抛 `ValueError` 且原因包含当前状态 |

- **本轮 DoD（复审整改后）**：`pytest -q` 全绿（192 项 = 既有 172 + 第二轮 15 项反例 + 复审整改 5 项）、`ruff check backend tests` 全绿、`npm run build` 零错误、`npm run typecheck:e2e` 通过、`npm run e2e:fast` 全过；**完成后停下等待用户确认是否提交，不自行提交 Git，不进入 V1.2 实现**。

---

### 阶段 V1.2：三类基准曲线 + 波动性拆解 + 多机台 VUT 排队分析（P1）

#### `T2.0` 前置修复项（P1）：缓冲 → 缓冲转移后触发下游工序自动投料 ✅ 已完成（2026-12-23）
- **来源**：V1.1.1 收尾复审第 4 项决定 —— 不阻塞 V1.1.1 验收，但**必须记录为后续 P1，并在进入 V1.2 前修复**。
- **原现状缺口**：`try_feed_downstream` 只在供应商到货、`PROC_DONE`（`chosen_ob`）与 `try_release_blocked` 释放阻塞机台时调用；`_push_buf_and_forward` 与 `_try_forward_to_buf` 落地后不调用。连续缓冲区（缓冲 → 缓冲）转移后，下游工序可能不会自动取料，影响仿真的实际生产流动。
- **修复实现（最小改动，只补真正缺投料的两条转发路径）**：
  - `_push_buf_and_forward` 增加关键字参数 `from_forward`：**仅**在缓冲 → 缓冲**直接转移**的递归调用中，于落地后调用 `try_feed_downstream`。外部调用方（工序完工 / 供应商与运输到达 / 阻塞释放）本来就在调用后自行投料，此处不重复调用，避免改变既有事件顺序（尤其早于 `release_worker_and_wake` 派料、可能推迟工人池模型的下游开工）。
  - `_try_forward_to_buf`（目标缓冲腾出空间后的**排队转发**）在 `tb.push` 落地后调用 `try_feed_downstream(target_buf_idx, now)`；该路径此前无人投料。
  - 「每个离界件只记一次」与流量守恒口径不变（`_on_arrive_at_buffer` 仍是唯一出界计量点），`FLOW_BASIS_CURRENT` 不变。
  - `SIM_ENGINE_VERSION` 最终为 `"v1.2-flow-variability-cv"`（T2.0 单独验证期间先用 `"v1.2-buffer-auto-feed-1"`，T2.2 完成时统一升到含在线 CV 统计的版本；缓存指纹含引擎版本，旧缓存自动失效）。
- **回归案例**（`tests/test_factory_physics_v111_audit.py`）：
  - 新增 `test_t20_buffer_to_buffer_feeds_downstream_process`：连续缓冲区场景下 P2 `completed_units > 0`、客户日产出 > 0、守恒成立、利特尔检验非 `inconsistent`（真实下游工序继续加工，而不只是「到达被记录」）。
  - 新增 `test_t20_capacity_limited_buffer_keeps_flowing`：容量受限终点缓冲在统计期内到达件数 > 容量（下游持续取料）、下游真实加工、不重复计数。
  - 原 `test_g16b_capacity_limited_end_buffer_counts_each_exit_once` 的断言由「恰好 5 件」改为新语义（不漏记 / 不重复 / 守恒成立），docstring 同步。
- **影响面核验**：无「缓冲 → 缓冲」边的模型行为与修复前**逐位一致**（以 `simvsm-example` 三方案对比核验：吞吐 360.0 / 360.0 / 360.0、服务水平 3.92 / 5.37 / 0.35、平均在制品 513.60 / 512.90 / 152.20 完全相同）；全量 `pytest` 194 项全绿、`ruff check backend tests` 全绿。
- **对 V1.2 的约束（已解除）**：连续缓冲区 / 跨缓冲自动投料语义已明确并修复，该类模型可作为完整生产能力案例。
- **文档同步**：用户手册 10.5「已知限制」与 `.agents/skills/vsmtool-modeling/SKILL.md` 的对应条目已改为「已支持」口径。

#### `T2.1` 基准曲线引擎与子区间分析 ✅ 已完成（2026-12-23）
- **改动文件**：`backend/factory_physics.py`, `backend/schemas.py`（`curves` 字段已存在，仅填充）
- **实现要点**：
  - 实现 `build_benchmark_curves(rb, t0, current_wip)` 与 `evaluate_at_wip(rb, t0, w)`（后者 V1.1 已有）。
  - 当 `applicability.level == "restricted"` 时，默认 `curves=[]`；前端点击 `suggested_subrange` 后传入 `subrange_start_id` / `subrange_end_id` 重新请求，对该纯串联子区间生成三曲线。
- **实际实现**：
  - 横轴 `w_max = max(4·W0, 1.4·当前在制品, 10)`，48 个等距采样点 + 在 `W0` 与当前在制品处强制插点（去重后 48–50 点，严格递增）；逐点复用 `evaluate_at_wip`。
  - 门禁与既有基准点一致：仅在 `r_b > 0`、`T0 > 0`、非 legacy、且（`level != "restricted"` 或 `force_curves=True`）时输出；否则 `curves=[]`。
  - 子区间链路已核验：前端点击「改用建议的串联子段」会同时切到 `custom_range` 并带上首尾节点 ID，后端按诱导子图重算适用性与曲线。
  - 数值自检（G17 口径 `r_b=10 件/h`、`T0=0.5h`、`W0=5`、`WIP=20`）：`WIP=20` 处 Best `TH=10.00 / CT=2.00`、PWC `TH=8.333333 / CT=2.40`、Worst `TH=2.00 / CT=10.00`；`rb<=0` 或 `t0<=0` 返回空数组。
  - 测试同步：`tests/test_factory_physics_golden.py` 中 V1.1 时期「静态接口 `curves == []`」的断言改为 T2.1 语义（40–60 点、严格递增、含 W0 与当前在制品插点）；G5 受限口径仍为 `[]`，`force_curves=True` 时同时给出基准点与曲线。

#### `T2.2` 变异系数计算、DES 在线 CV 统计与多机台 VUT 排队引擎 ✅ 已完成（2026-12-23）
- **改动文件**：`backend/sim_engine.py`, `backend/sim_cache.py`, `backend/factory_physics.py`, `backend/kpi_engine.py`, `backend/schemas.py`
- **实现要点**：
  1. 在 `_ProcessSim` 新增在线 Welford 统计器（`WelfordStats`：`_n`, `_mean`, `_m2`），统计：
     - 工件到达本工序入缓冲（或直接开工）的时间间隔 → `sim_cv_a`；
     - 本工序单件在机有效耗时（开工到完工，含故障中断与换型分摊）→ `sim_cv_e`；
     - 本工序完工离去时间间隔 → `sim_cv_d`；
     - 仅在 `now >= warmup_sec` 后采样，且 `n >= 5` 才输出有效 CV（否则 `None`）。
  2. `SIM_ENGINE_VERSION` 递增为 `"v1.2-flow-variability-cv"`。
  3. 在 `backend/factory_physics.py` 实现：
     - 自动读取 `node.data.get("fieldCtSamplesSec")` 计算 $CV_0$；支持读取可选 `node.data.get("processCtCv")`；
     - 解析合成 $CV_e$ 及三项分解（纯加工 / 故障 / 换型）；
     - 多服务台 Sakasegawa / Kingman 排队时长 $CT_q$ 与利用率敏感度曲线；
     - 补全剩余诊断规则（`variability_queue_amplification`、`lead_time_tail_risk`）。
  4. 在 `backend/kpi_engine.py` 的 `_detect_static_formula_deviations` 中，对高负荷工序追加定量排队倍数参考（保留原告警 code 兼容既有测试）。
- **实际实现**：
  - `backend/sim_engine.py`：模块级 `_Welford`（`n`/`mean`/`m2`，`n < 5` 或 `mean <= 0` 返回 `None`，CV = 样本标准差 / 均值）与辅助 `_cv_or_none`、`_avg_optional`；`_ProcessSim` 增 `cv_a_stats`/`cv_e_stats`/`cv_d_stats`、`last_arrival_at`/`last_departure_at`，`_MachineSim` 增 `item_loaded_at`。采样钩子：`_on_arrive_at_buffer` 对该缓冲的每个下游工序记到达（外来件跳过）、`try_start_machine` 对「按需直接开工」记到达、`PROC_DONE` 处按「上料开工到完工」记 `CV_e`（含换型全额、故障中断与返工，报废件不采样）、三处 `completed_units += 1` 记 `CV_d`；`now < warmup_sec` 不采样且不更新上次时间戳；单次复制填三个 CV，跨复制聚合取非 `None` 均值。
  - `backend/sim_cache.py`：`SIM_ENGINE_VERSION = "v1.2-flow-variability-cv"`（`tests/test_p2_backorder.py` 版本断言同步）。
  - `backend/schemas.py`：`ProcessSimMetricOut` 与 `ProcessVariabilityOut` 增可选 `sim_cv_a`/`sim_cv_e`/`sim_cv_d`；`UtilSensitivityPointOut` 增可选 `node_id`/`label`。
  - `backend/kpi_engine.py`：公共 `vut_queue_sec(cv_a, cv_e, utilization, machines, te_sec)`（$CT_q \approx \frac{CV_a^2+CV_e^2}{2}\cdot\frac{u^{\sqrt{2(m+1)}-1}}{m(1-u)}\cdot t_e$，$m=1$ 退化为经典 VUT；$u \notin (0,0.99)$ 或 $t_e \le 0$ 返回 `None`）、`QUEUE_UNSTABLE_UTILIZATION = 0.99`、名义 $CV_a = CV_e = 0.5$；静态偏差第 2 项（`non_steady_state`，保留原 code）对负荷最高的至多 2 个高负荷工序追加「按名义波动估算，工序「X」排队约为其有效加工时间的 N 倍」。
  - `backend/factory_physics.py`：常量 `CV0_DEFAULT=0.10`、`MTTR_DEFAULT_MIN=20.0`、`CV_REPAIR_C=1.0`、`CV_CHANGEOVER_C=0.25`、`CV_A_FIRST_DEFAULT=0.5`、`CV_A_FIRST_MAX=1.5`、`UTIL_SENSITIVITY_GRID=(0.50…0.97 共 10 点)`、`QUEUE_AMPLIFICATION_UTIL_PCT=85.0`、`QUEUE_AMPLIFICATION_CV_E=0.5`、`QUEUE_AMPLIFICATION_QUEUE_MULTIPLE=2.0`、`TAIL_RISK_RATIO=1.8`；函数 `_resolve_cv0`（现场秒表样本 ≥3 个正样本 → `stopwatch_samples`；节点 `processCtCv >= 0` → `node_config`；仿真配置 `ct_cv` 或默认 0.10 → `global_default`）、`_resolve_mttr_sec`（节点 `mttrSec` > `mttrMin×60` > 配置 `mttr_min×60` > 默认 20 分钟）、`_cv_e_terms`（故障项 $(1+c_r^2)A(1-A)\cdot MTTR/t_0$，$A$ 钳制到 $[0.05,1]$；换型项 $[p_{co}(1-p_{co})CO^2 + p_{co}(c_{co}CO)^2]/t_{e,base}^2$；返回 `cv_e` 与 `{"cv0_sq","breakdown_sq","changeover_sq"}`）、`_static_cv_d`、`_upstream_supplier_reliability`、`_first_process_cv_a`（默认 0.5；准交率 <95% 时 $0.5+(1-\text{rel})\cdot 2.0$，上限 1.5）、`_topological_processes`、`_build_process_variability`（`CV_a` 优先仿真实测 → `simulation`，否则上游 `CV_d` 最大值 → `static_linking`，首工序 → `static_first_process`；利用率优先仿真工序 `utilization_pct`，否则静态 `load_ratio_pct`；$u \ge 0.99$ 记 `queue_unstable=True` 且不估算排队；`queue_share_pct = CT_q/(CT_q+t_e)×100`）、`_build_util_sensitivity`（目标工序 = 排队估算最重者 → 瓶颈 → 利用率最高者）。`_generate_findings` 新增规则 9 `variability_queue_amplification`（利用率 ≥85% 且（`cv_e >= 0.5` 或 排队 ≥2×$t_e$）；利用率 ≥95% 或 排队 ≥4×$t_e$ 为 high，否则 warning）与规则 10 `lead_time_tail_risk`（动态口径、`lead_time_basis == "observed"`、`avg_ct > 0` 且 `p95/avg >= 1.8`，warning）；`compute_flow_diagnostics` 增可选 `simulation_config`（由 `flow_diagnostics_service` 解析 `run.config_json` 传入）。
  - 数值自检：G18 单机 $t_e=600s$、$CV_a=CV_e=0.5$ 时 $u=0.6/0.8/0.9/0.95 \Rightarrow 225.00/600.00/1350.00/2850.00s$，$m=2$ 同 $u$ 下更小且单调，$u=0.99 \Rightarrow$ `None`；G19 `fieldCtSamplesSec=[10,12,8,14,6]` → `cv0=0.3162`、`cv0_source=stopwatch_samples`、`n=5`。
  - 本轮自定（规格未规定）项：`cv_e_breakdown` 键名、`queue_share_pct` 定义、敏感度曲线目标工序选择、`variability_queue_amplification` 的 high/warning 分界；节点 MTTR 以引擎实际读取的 `mttrSec` 优先、`mttrMin` 兼容。

#### `T2.3` V1.2 数学黄金案例测试 ✅ 已完成（2026-12-23）
- **改动文件**：`tests/test_factory_physics_golden.py`
- **编号说明**：V1.1.1 已占用 G7–G16，本节案例编号顺延为 **G17–G19**，避免与 `tests/test_factory_physics_v111_golden.py` 冲突。
- **必须覆盖的黄金案例**：
  1. **案例 G17（经典三曲线数值精确核验）**：$r_b=10\text{ 件/h}$，$T_0=0.5\text{ h}$，$W_0=5$，$\text{WIP}=20$。断言：
     - Best Case：$TH=10.00$，$CT=2.00$；
     - PWC：$TH=8.33 \pm 0.01$，$CT=2.40 \pm 0.01$；
     - Worst Case：$TH=2.00$，$CT=10.00$。
  2. **案例 G18（单机与多机 VUT 精确核验）**：
     - $m=1, t_e=10\text{ min}, CV_a=CV_e=0.5$：$u=0.6 \Rightarrow 3.75$、$u=0.8 \Rightarrow 10.0$、$u=0.9 \Rightarrow 22.5$、$u=0.95 \Rightarrow 47.5$（误差 $< 0.01$）。
     - 同条件下 $m=2$：排队时间显著小于单机且单调随 $u$ 增长。
  3. **案例 G19（现场秒表样本自动算 $CV_0$）**：通过 `field_capture.py` 导入含 `ctSamplesSec=[10, 12, 8, 14, 6]` 的工序节点，断言 `cv0_source == "stopwatch_samples"` 且 $CV_0$ 等于样本标准差除以均值（$\approx 0.316$）。
- **实际实现**（`tests/test_factory_physics_golden.py` 新增 7 项，全量 `pytest` 由 194 增至 **201 项全绿**）：
  - `test_g17_three_curves_exact_values`（含 `build_benchmark_curves` 在当前在制品处的强制插点与数值一致）、`test_g18_vut_single_and_multi_machine`、`test_g19_stopwatch_samples_cv0`。
  - 行为测试 4 项：`test_t22_des_online_cv_and_static_fallback`（实测 `CV_a` → `simulation`；无故障无换型时 `cv_e_breakdown` 后两项为 0；静态口径回退）、`test_t22_cv_sample_floor_and_unstable_queue`（样本不足三个 CV 全 `None`；静态过载 $u \ge 99\%$ → `queue_unstable=True`、不估算排队）、`test_t22_variability_and_tail_risk_findings`（唯一命中 `variability_queue_amplification` / `lead_time_tail_risk` 且敏感度曲线目标工序正确、单调）、`test_t22_legacy_sim_has_no_measured_variability`（旧口径无实测 CV、无长尾诊断）。

#### `T2.4` 前端三曲线与波动可视化 + 工序高级参数 ✅ 已完成（2026-12-23）
- **改动文件**：
  - 新建 `frontend/src/components/FlowBenchmarkChart.tsx`（ECharts：支持切换 TH–WIP / CT–WIP，叠画 Best / PWC / Worst、当前实际点、客户需求水平线、$W_0$ 竖向标记线；当前实际点按数据口径择一绘制，见下方「已批准的产品决定」）
  - 新建 `frontend/src/components/VariabilityQueueChart.tsx`（ECharts：工序排队耗时与波动构成拆解图 + 主放大工序「利用率–排队时长」非线性曲线）
  - 更新 `frontend/src/components/FlowDiagnosticsPanel.tsx` 与 `frontend/src/components/inspector/ProcessInspector.tsx`（高级折叠区增加可选 `processCtCv` 与秒表自动 CV 徽章）
  - 更新 `backend/mcp_server.py`（`diagnose_flow_physics` 增加 `include_curves` 与 `process_variability` 输出）
- **V1.2 DoD**：`pytest -q` 全绿、`npm run build` 零报错、使用内置示例项目核验三曲线、子区间降级提示与波动图表正常渲染、曲线卡按当前数据口径**仅绘制一个**当前实际点（见下方「已批准的产品决定」）。
- **实际实现**：
  - `frontend/src/types/vsm.ts`：新增 `BenchmarkCurvePoint`、`ProcessVariability`、`UtilSensitivityPoint` 三个接口，`FlowDiagnosticsDTO` 的 `curves`/`process_variability`/`utilization_sensitivity` 由 `unknown[]` 改为具体类型；`VsmNodeData` 增可选 `fieldCtSamplesSec`、`processCtCv`。
  - `FlowBenchmarkChart.tsx`（新建）：吞吐–在制品 / 流动时间–在制品双模式；Best / PWC / Worst 三条线；当前实际点（按口径择一）、客户需求水平线（吞吐模式）、$W_0$ 竖向标记线；流动时间轴按量级自动选秒/分钟/小时/天；`curves` 为空时只渲染说明文字。
  - `VariabilityQueueChart.tsx`（新建）：图 1「有效加工 $t_e$ + 估算排队 $CT_q$」堆叠柱（左轴耗时）+ `CV_a`/`CV_e`（及仿真实测 `CV_e` 虚线）右轴折线，tooltip 给出 $CV_0$ 来源、$CV_e$ 方差三项、$CV_a$ 来源与实测值，`queue_unstable` 工序柱顶标「排队发散」；图 2 主放大工序「利用率–排队时长」曲线 + 当前利用率竖线。导出 `CV0_SOURCE_LABEL`、`CV_A_SOURCE_LABEL`、`fmtSec` 供面板复用。
  - `FlowDiagnosticsPanel.tsx`：在「当前在制品对标三基准」之后、「自动诊断」之前新增「三基准曲线」与「波动性与排队估算」两张卡（后者含图表 + 8 列明细表：工序 / 利用率 / $CV_0$（来源）/ $CV_e$ / $CV_a$（来源）/ 估算排队 / 排队占比 / 实测 `CV_a·e·d`，含定位按钮与 VUT 公式说明）。
  - `inspector/ProcessInspector.tsx`：「产能与换型」分页末尾新增「高级（波动性）」折叠区 —— 徽章显示「秒表自动 CV₀ = X（N 个样本）」（≥3 个正样本，前端按样本标准差 / 均值计算，与后端 `_resolve_cv0` 同口径）/「手工指定 CV₀ = X」/「无秒表样本」；勾选框切换 `processCtCv`（取消时写 `undefined`），勾选后显示 0–3、步长 0.05 的数值框。
  - `backend/mcp_server.py`：`include_curves` / `include_all_processes` 入参描述更新为 V1.2 实际语义（原「当前版本恒为空数组」已过时）；工具 docstring 升为 V1.2；`metric_definitions` 增 `curves` / `process_variability` / `utilization_sensitivity` 三条。
  - **已批准的产品决定（2026-12-23，V1.2 独立复审确认）**：曲线卡只绘制**一个**当前实际点，按当前数据口径择一 —— 静态估算口径画静态点、仿真实测口径画仿真点，**不同时叠画两点**；原规格中「同时叠画当前静态点与当前仿真点」自本决定起作废。
    - 理由：后端 `FlowDiagnosticsOut` 只有一套 `core`（同一计量边界、同一有效工时口径下的单一实际值）；静态点按当前画布 / 输入快照推算、仿真点按该次运行实测，两者不同源，同时叠画容易被误读为可直接比较的同口径两点。「静态能力与实际运行的差距」由「当前在制品对标三基准」表与自动诊断卡片承担。
    - 实现口径：`FlowBenchmarkChart` 保留 `staticPoint` / `simPoint` 两个可选入参，同一时刻只传一个；`FlowDiagnosticsPanel` 按 `data_source_mode` 择一。
    - 验收标准：任一数据口径下曲线卡只出现一个当前实际点；切换口径后点随之替换，不残留上一点。
    - 后续若要恢复两点叠加：需后端同时返回两套实际值（如 `static_point` / `simulation_point`，可分别为空）并明确两者口径差异的展示方式，另行评审。
- **本轮 DoD 核验**：`ruff check backend tests` 全绿；全量 `pytest` **201 项全绿**；`npm run build`（`tsc -b && vite build`）零错误；`npm run typecheck:e2e` 通过；`npm run e2e:fast` **20 项全过**；内置示例项目可视核验（静态口径 / 仿真口径 / 受限拓扑降级 / 改用建议串联子段 / 秒表样本写入后重跑仿真）全部正常渲染且浏览器控制台无错误；曲线卡在静态与仿真两种口径下均只绘制一个当前实际点（与已批准的产品决定一致）。**完成后停下等待用户确认或独立复审，不自行提交 Git。**

---

### 阶段 V1.3：CONWIP 受控投料与 WIP 扫描实验（P2）

#### `T3.1` DES 引擎真 CONWIP 门控
- **改动文件**：`backend/sim_engine.py`, `backend/schemas.py`, `backend/sim_cache.py`
- **实现要点**：
  - 实现 `wip_cap_mode == "conwip"` 下的通行卡计数、入口放行拦截、出口完工/报废释放并唤醒入口、以及 $t=0$ 初始边界在制品超限裁剪逻辑。
  - `SIM_ENGINE_VERSION` 递增为 `"v1.3-conwip-control"`（仅在开启 CONWIP 时改变调度，默认 `"none"` 下与 V1.2 逐位一致）。
  - 单测严格断言：任意采样点 `conwip_active <= wip_cap_units`；`wip_cap_units = 10000` 时收敛至无上限仿真结果；`wip_cap_units = W_0` 与 `2 * W_0` 呈单调递增 TH、单调递增 CT 规律。
  - **实际实现（2026-12-23）**：
    - 通行卡口径：覆盖**制造边界内在制品**（与流动诊断 / $W_0$ 同口径，按边界计量单位折算，排除外协件）；只在**跨越边界进入**时门控（工序从原料入口缓冲取料开工、缓冲→缓冲由边界外进入边界内缓冲），边界内转移不门控。
    - 释放语义：完工出界、报废出界、装配合流消耗件、以及工件落在边界外时安排一次 `CONWIP_WAKE` 事件；**仅当确有被拦下的入口**（`conwip_blocked_procs` / `conwip_blocked_bufs` 非空）才调度，因此上限足够大时不插入任何额外事件。
    - $t=0$ 超限裁剪：按缓冲索引逆序直接出队并调用 `_on_popped(0.0, warmup_sec)`，不计入任何统计；裁剪过程中的测量不计入 `conwip_active_max_units` 峰值（否则会违反「任意采样点 active ≤ 上限」不变量）。
    - 新增输出字段：`SimulationResultOut.wip_cap_mode` / `wip_cap_units` / `conwip_active_max_units` / `conwip_blocked_starts` / `conwip_trimmed_units`（未开启 CONWIP 时均为 `None`）。
    - 关闭态零开销：门控与释放点全部以 `conwip_enabled` 短路，默认 `none` 下不产生额外函数调用；与 V1.2 交错 A/B 实测无差异（同一负载 min 2.084s vs 2.083s，结果逐位一致 TH=369.5、CT=8.626）。
    - 测试：`tests/test_factory_physics_golden.py` 新增 `test_t31_*` 三项（默认关闭 + 巨幅上限逐位一致、不变量与 $W_0 / 2W_0 / 3W_0$ 单调性、$t=0$ 裁剪）；`tests/test_p2_backorder.py` 引擎版本断言同步为 `v1.3-conwip-control`。
    - 已知限制（已写入用户手册 7.5.1）：装配合流门控偏保守（按 `1 / proc_unit_factor` 计增量），可能略微降低利用率；上限过小叠加装配合流时可能出现支路独占通行卡导致的装配饥饿 / 停滞（见下方复审整改）。
  - **独立复审整改（2026-12-23；复审结论「有条件通过：先补配置校验后提交，可继续 T3.2」）**：
    - **配置校验（唯一阻塞项）**：`SimulationConfigIn` 新增 `@model_validator(mode="after")`，`wip_cap_mode == "conwip"` 且 `wip_cap_units` 缺失 / 非正数时直接校验失败（接口返回 422，响应含 `wip_cap_units`）；引擎层再加一次兜底 `ValueError`（覆盖 `model_construct` 等绕过路径），**不再静默退化为关闭**。关闭态不要求上限，携带上限也不报错。
    - **释放路径回归测试**（`tests/test_factory_physics_golden.py` 新增 6 项，`test_t31_*` 共 9 项全绿）：
      - `test_t31_conwip_requires_cap_units` / `test_t31_engine_rejects_conwip_without_cap` / `test_t31_conwip_without_cap_is_rejected_by_api`：模型层、引擎层、接口层三重校验。
      - `test_t31_scrap_release_wakes_blocked_entries`：报废释放后被拦入口继续投料。
      - `test_t31_combined_release_paths_keep_blocked_entries_flowing`：报废 + 装配消耗 + 边界外转移三条释放路径同时存在；用「无旁路对照」证明边界外转移确实发生（有旁路时末工序完工量更低、紧上限下入口投料更高），并断言统计期内多数天数仍有产出（未停摆）。
      - `test_t31_multi_input_gate_uses_actual_source`：多输入工序按实际取料来源判断（接上空的原料入口缓冲不得改变拦截次数与 TH / CT / WIP）。
    - **多输入门控改为方案二**：新增 `_conwip_needs_card(p, preferred_buf_idx, asm_prod)` —— 普通工序按与 `try_start_machine` 相同的 `search_order` 取第一个可开工缓冲，只有它在 `raw_entry_buf_set` 内才需通行卡；装配合流仍按「任一支路在边界外即需卡」的保守口径。门控条件由 `any(ib in raw_entry_buf_set ...)` 改为该函数。
    - **新发现并已写入文档的限制**：上限过小叠加装配合流时，若某支路在制品占满全部通行卡，另一支路无法进料 → 装配无法开工 → 无释放 → 统计期内进入量与产出掉到 0（实测：支路产出与消耗不平衡的装配模型上限取 6 / 20 时出现；把支路调平衡后上限 12 可正常流动）。**T3.2 扫描需把此类点标记为「停滞点」**，不得计入推荐区间或当作有效产能。
    - **文档同步**：用户手册新增 7.5「WIP 控投（CONWIP）门控（V1.3）」与 7.5.1「WIP 控投实验已知限制」（装配合流保守口径、低上限停滞、边界外转移释放依赖转发时机、多输入替代路径口径）。

#### `T3.2` 异步 WIP 扫描实验引擎与 API
- **改动文件**：`backend/factory_physics.py`, `backend/schemas.py`, `backend/routes.py`
- **实现要点**：
  - 实现 `run_wip_sweep_experiment(...)`：对每个 `wip_cap` 点运行多复制 DES，计算均值与 95% 置信区间（内置 $t$ 分布临界值表，零新增依赖），追踪每档的瓶颈节点变化（识别瓶颈转移），给出满足目标交付率的推荐 `[wip_cap_low, wip_cap_high]` 区间。
  - **停滞点标记（T3.1 复审整改新增要求）**：装配网络在极小上限下可能因支路独占通行卡而停滞（统计期内进入量与产出为 0），扫描需显式标记此类点（`stalled`），不计入推荐区间、不当作有效产能；配置层已保证 `conwip` 必须给出正数上限，扫描不会出现「静默使用无上限仿真」。
  - 在 `backend/routes.py` 新增 `_WIP_SWEEP_JOBS` 异步接口（启动、轮询、取消）以及 `POST /api/alternatives/{alt_id}/wip-sweep/apply-candidate`（一键克隆未来状态方案，将推荐 WIP 上限与改善说明写入方案描述与对应看板/缓冲建议属性）。
- **实际实现（2026-12-23）**：
  - **引擎**：`backend/factory_physics.py` 新增 `run_wip_sweep_experiment(...)`、`default_wip_sweep_points(w0)`、`manufacturing_boundary_buffer_ids(graph)`；零新增依赖，95% 置信区间用内置 $t$ 临界表（`df=1..30`，超出按 1.96）。
  - **类型衔接**：请求侧 `wip_points: list[int]`（1~1_000_000，去重递增，最多 30 点），引擎按 `float(cap)` 写入 `SimulationConfigIn.wip_cap_units`（T3.1 实际为 float）；默认点按 `[0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0] × W_0` **四舍五入**（非银行家舍入）去重，保底 1。
  - **停滞点判据**：`flow_boundaries["manufacturing"].entries_count == 0` 且 `exits_count == 0`（统计期内制造边界既无进入也无合格离界）→ `stalled=True`；停滞点不计入推荐区间、不当作有效产能，并在 `notes` 提示。实测：停滞点可能因边界外成品缓冲而显示较高 `service_level_pct`，因此推荐前先判 `stalled`。
  - **推荐区间**：取满足目标（`service_level_pct`，设了 OTD 目标则同时满足）的最小 `wip_cap_low`；上界取「扫描表下一档」与 `ceil(low × 1.2)` 中**较紧**的一个（对计划「或」的收敛，避免扫描点稀疏时给出过宽区间）。
  - **不可达标原因**三分支：全部停滞 / 需求超过瓶颈有效产能上限（$D > r_b$）/ 最高扫描点仍未达标；此时 `wip_cap_low` 与 `wip_cap_high` 均为 `null`，不给出任何推荐数字。
  - **口径提示**（`notes`）：`avg_wip_observed` 为制造边界时间平均在制品（与 $W_0$ 同口径）；`service_level_pct` 为**即时满足率**（欠交补交不计入），需要含补交口径时看 `final_delivery_rate_pct`；含装配合流时提示保守口径。
  - **异步作业**：`backend/routes.py` 新增独立线程池 `_WIP_SWEEP_EXECUTOR(max_workers=1)` 与 `_WIP_SWEEP_JOBS` / `_WIP_SWEEP_JOBS_LOCK`（与仿真作业隔离，避免长扫描饿死普通仿真）；进度按「已完成扫描点数 × 复制数 / 总次数」更新；扫描作业**不落库**（不写 `SimulationRun` 与输入快照），不污染仿真历史。
  - **校验**：`sim_config.wip_cap_mode="conwip"` → 400（扫描点由引擎统一设置上限）；`conwip` 缺上限 → 422（T3.1 成对校验）；空 `wip_points` / 越界扫描点 → 422；未知作业 ID → 404；引擎层同样拒绝自带 conwip 的基础配置与非法扫描点。
  - **一键建方案**：`apply-candidate` 克隆方案（非主方案），把推荐上限写入方案描述与**制造边界内**看板/缓冲节点的 `data.wipCapSuggestion = {wipCapUnits, note}`，源方案不被改动；用户给出 `description` 时以用户文案为准。
  - **Schema**：`WipSweepRequest` / `WipSweepPointOut` / `WipSweepRecommendationOut` / `WipSweepResultOut` / `WipSweepJobOut` / `WipSweepApplyRequest`。
  - **验证**：`ruff check backend tests` 全绿；新增 8 项 `test_t32_*`（默认点、推荐区间与进度、停滞点标记、产能不足拦截、非法配置、取消、异步作业全链路、一键建方案）；全量 `pytest` **218 项全绿**（T3.1 后 210 + 本轮 8）。本轮无前端改动（未重跑 build / e2e）；用户手册「WIP 控投实验」章节与 MCP 工具按计划留到 T3.3 / T3.4。
  - **独立复审整改（2026-12-23；复审结论「有条件通过：修复引擎非法点校验后提交，可进入 T3.3」）**：
    - **S1 引擎层严格扫描点校验（P1，已修复）**：校验前移到引擎入口（先于诊断与任何仿真计算），与 API 层同一套边界 —— 空数组 / 超过 30 个 / 非整数 / `< 1` / `> 1_000_000` 一律抛 `ValueError`；**不再** `int()` 强制转换、不再 `min(p, 1_000_000)` 截断、不再把空数组静默回退为默认点；通过校验后才 `sorted(set(...))` 去重排序（合法重复点仍去重）。边界常量：`WIP_SWEEP_MAX_POINTS = 30`、`WIP_SWEEP_MAX_UNITS = 1_000_000`。
    - 新增测试 `test_t32_engine_strictly_rejects_illegal_points`（越界、31 个点、非整数、空数组报错；合法重复点去重仍可用）。
    - **阶段边界（S2）**：T3.2 只提供 REST API，**不**具备完整用户界面；前端「WIP 控投实验」面板在 T3.3，MCP 工具、用户手册章节与端到端测试在 T3.4。
    - **作业状态边界（N2）**：`_WIP_SWEEP_JOBS` 为进程内存字典 —— 服务重启后作业消失、多进程部署无法共享、扫描结果不恢复；当前定位为本地分析工具，不是持久化后台任务系统（用户手册章节随 T3.4 补充）。
    - **校验规则一致性（N1，不阻塞）**：API 与引擎两处保持同一套边界数值（1~1_000_000、最多 30 点、整数）；提取共享纯校验函数留待后续，避免跨模块耦合。
    - **前端需明示（T3.3）**：推荐上界是裕度值（`ceil(low × 1.2)` 与扫描表下一档取较紧者），**不一定是已实际仿真的扫描点**。**（2026-12-27 audit1227 整改 A4 起已废止：上界只沿连续达标的已测点向上取，遇到首个停滞 / 不达标点立即停止，且不超过 20% 缓冲裕度与扫描上限，上界一定是已测且达标的点。）**
    - **验证**：`ruff check backend tests` 全绿；`test_t32_*` **9 项全绿**（8 + 本轮 1）；全量 `pytest` **219 项全绿**（218 + 本轮 1）。本轮仍无前端改动。

#### `T3.3` 前端「WIP 控投实验」同图对比与一键建方案
- **改动文件**：
  - 新建 `frontend/src/components/WipSweepPanel.tsx`（含目标交付率输入、WIP 扫描点数配置、异步进度条与取消按钮、结果明细表、ECharts「理论三曲线 + 仿真扫描实测曲线（含 95% 置信带）+ 现状点 + 推荐达标阴影区」同图可视化、以及「基于建议上限创建未来状态方案」按钮）
  - 更新 `frontend/src/components/FlowDiagnosticsPanel.tsx`, `frontend/src/api/client.ts`, `frontend/src/types/vsm.ts`
  - `frontend/src/components/FlowBenchmarkChart.tsx`（仅把 `pickTimeUnit` 改为导出，供扫描面板复用同一时间单位口径）
- **实际实现（2026-12-23）**：
  - **接入**：`FlowDiagnosticsPanel` 在三基准曲线卡之后新增独立 `card-block`「WIP 控投实验（CONWIP 扫描）」（徽标「制造边界」），传入 `curves` / `actualPoint` / `actualLabel`（按 `data_source_mode` 区分「仿真实测 / 静态估算」）/ `demandPerDay` / `w0` / `availSec` / `unit` / `boundaryIsManufacturing`；面板内本地复制 `fmt` / `pct` / `fmtDuration`，避免与 `FlowDiagnosticsPanel` 循环 import。
  - **类型与接口**：`types/vsm.ts` 追加 8 个 `WipSweep*` 类型；`api/client.ts` 新增 `startWipSweepJob` / `getWipSweepJob` / `cancelWipSweepJob` / `applyWipSweepCandidate`。
  - **表单**：目标交付达成率（默认 95）、目标按期交付率（可空）、WIP 上限扫描点（文本，逗号/空格/中文标点分隔整数，留空按 $W_0$ 倍数自动生成）、仿真天数 20 / 预热 3 / 蒙特卡洛 5、三个开关（随机故障 / 返工 / 欠交补交）、折叠「高级配置」（`ct_cv` 0.1、`mttr_min` 20、`base_seed` 42）。
  - **前端校验与后端边界一致**：0~100；扫描点须为 1~1_000_000 整数且 ≤ 30 个；`sim_days` 1~90；`warmup` 0~30 且 < `sim_days`；`replications` 1~30 整数；`ct_cv` 0~0.5；`mttr` 1~480；`base_seed` 0~1e6 整数；问题以 `deviation-banner is-warning` 列表展示并禁用开始按钮。
  - **异步**：启动返回 202 → 每 400ms 轮询至 `completed / cancelled / failed`（`jobIdRef` + `mountedRef` 防泄漏，切换方案清空结果）；取消调 `cancelWipSweepJob`；进度条复用 `.sim-progress-wrap/-meta/-track/-fill`。
  - **口径诚实性**：扫描固定按制造边界 → 当前诊断边界非制造边界时警告且**不叠加理论曲线**；画布 `dirty` 时警告并禁用开始；横轴为在制品，扫描点取 `avg_wip_observed`；推荐阴影区按 `wip_cap_low..high` **上限刻度**绘制并明示「实测在制品 ≤ 上限」；停滞点单独 scatter、标灰、不计入推荐；推荐上界注明是裕度值、**不一定是已仿真点**（**2026-12-27 audit1227 整改 A4 起已废止，上界改为连续达标的已测点**）；不可达标时只给 `reason`、不给数字。
  - **图表**：理论三曲线沿用 `FlowBenchmarkChart` 配色（`#16a34a` / `#2563eb` / `#dc2626`）；扫描实测线 `#0f766e`、现状点 `#7c3aed`；`markLine` 画 $W_0$ 与客户需求、`markArea` 画推荐区间；模式切换（吞吐–在制品 / 流动时间–在制品）；CI 与均值按 `unit`（件/天 ↔ 件/小时）与 `pickTimeUnit` 换算；横轴「扫描范围 / 全量程」切换（默认 `xMax = max(1, scanMaxX × 1.25)`，`scanMaxX = max(各点 avg_wip_observed, wip_cap_low, wip_cap_high)`，理论曲线保留一个越界点让线段画到右缘被裁）。
  - **95% 置信带用 `custom` 多边形**（`encode {x: 0, y: [1, 2]}`，`renderItem` 仅在 `dataIndex === 0` 返回上下界围成的 polygon，`silent` + `clip`），**不用 `stack` + `areaStyle`**：值轴上堆叠面积实测会把带状多边形延伸到坐标区右缘、堆叠不生效导致纵轴按未堆叠值取上限，全量程模式下扫描线横坐标还被放大约 283 倍；已在独立实验页用「仅两条 CI 系列」最小复现并与 `custom` 方案对照确认。
  - **两处坐标区收敛**：现状点超出当前横轴范围时不入图（否则会把纵轴撑大），改由图下文字提示；全量程模式下隐藏推荐区间标签（区间仅剩几像素、标签会被裁出坐标区），改由上方推荐横幅说明。
  - **提示框**：命中扫描点时给出「（上限 N 件）」与「95% 置信区间：下界 ~ 上界」；值轴上各系列按各自最近点取值，命中判定逐项匹配而非只看第一项。
  - **一键建方案**：名称默认 `未来状态 WIP{low}`、可选改善说明 → `applyWipSweepCandidate` → 刷新 `projects` 并提示，**不自动切换方案**。
  - **验证**：`npm run build`（`tsc -b && vite build`）零错误；临时 Playwright 用例 3 项全绿（扫描 → 结果表 → 同图 → 一键建方案；非法扫描点拦截 + 运行中取消；悬停扫描点提示含上限与置信区间）。**端到端测试按计划属 T3.4，本轮临时用例不提交。**
  - **独立复审（2026-12-23；结论「有条件通过：可提交 T3.3，可进入 T3.4；T3.4 完成前不视为完整 V1.3 发布版」）**：
    - **规范轴 0 阻塞**：中文业务语言为主，技术字段集中在高级配置 / 提示区；类型、API 客户端、组件接入关系清晰；无新增 Python 依赖、无明显资源释放问题；`mountedRef` / `jobIdRef` 已防卸载后继续更新；无阻塞构建的 TypeScript 问题。
    - **规格轴 0 阻塞**：表单边界与后端一致、扫描点分隔符、画布 `dirty` 禁用开始、非制造边界提示并隐藏理论曲线、400ms 轮询 / 取消 / 失败提示 / 切换方案清空结果、停滞点标灰不计入推荐、推荐区间按上限刻度并注明上界可能非已仿真点（**该表述已由 2026-12-27 audit1227 整改 A4 覆盖：上界改为连续达标的已测点**）、不可达标只给原因、一键建方案只用下限且不改源方案、置信带 `custom` 多边形、现状点超范围不入图、全量程隐藏区间标签、提示框含上限与置信区间 —— 均已核对落实。
    - **留到 T3.4 的两项（不阻塞 T3.3）**：① 非制造边界时现状点仍可能与制造边界扫描点同图（图例未标明其属交付 / 自定义边界，存在跨边界误读风险）→ 建议非制造边界时隐藏现状点，或把图例改为「当前交付边界实际」等明确名称；② 切换方案只清空前端结果、未主动取消旧作业，扫描线程池仅 1 个工作线程，长任务可能继续占用 → 建议切换方案时对旧作业做一次尽力取消。
    - **验证证据边界**：复审为静态复核（开发计划、组件、类型、API、现有 `frontend/e2e` 目录），未独立重跑 `npm run build` 与 Playwright；`frontend/e2e` 中暂无正式 T3.3 测试文件（临时用例已删除），与「正式 E2E 属 T3.4」的安排一致。
    - **提交注意**：`docs/factory_phy.md` 为已有未跟踪文件，**不得**纳入 T3.3 提交。

#### `T3.4` MCP 扩展、端到端测试与用户手册更新
- **改动文件**：
  - `backend/mcp_server.py`（新增 `run_wip_sweep_experiment` 工具，工具总数升至 16）
  - `.agents/skills/vsmtool-modeling/SKILL.md`
  - `docs/user-manual.md`（补充「流动诊断（工厂物理学）」「WIP 控投实验」与新增 MCP 工具章节）
  - `tests/test_factory_physics_golden.py`（补齐 CONWIP 不变量、WIP 扫描推荐区间、无解产能不足拦截、应用候选方案克隆全链路测试）
  - `tests/test_mcp_server.py`
- **T3.3 复审遗留（不阻塞 T3.3，随本阶段处理）**：
  - 非制造边界时不再把当前诊断边界的现状点与制造边界扫描点同图（隐藏现状点，或把图例改为「当前交付边界实际」等明确名称）。
  - 切换方案时对旧扫描作业做一次尽力取消（`cancelWipSweepJob`），避免长任务继续占用单线程扫描池；正式 E2E 补一条「切换方案后旧作业状态变为 cancelled」的断言。
- **V1.3 DoD**：
  - 后端 `pytest -q` 全部通过（无跳过/无失败）；
  - 前端 `npm run build` 零错误零警告阻断；
  - 确认 `data/` 未被改动、历史项目导入导出正常、文档与技能说明同步完成。
- **实际实现（2026-12-24）**：
  - **本轮实际改动文件**：`backend/mcp_server.py`、`backend/schemas.py`、`tests/test_mcp_server.py`、`frontend/src/components/WipSweepPanel.tsx`、新增 `frontend/e2e/wip-sweep.spec.ts`、`frontend/e2e/README.md`、`docs/user-manual.md`、`.agents/skills/vsmtool-modeling/SKILL.md`、本计划。`tests/test_factory_physics_golden.py` 未改（见下）。
  - **MCP 工具**：`backend/mcp_server.py` 新增 `run_wip_sweep_experiment`（工具总数 15 → 16）。入参模型 `RunWipSweepExperimentIn(WipSweepRequest)` 只追加 `alternative_id`，**复用 REST 的同一套扫描点 / 目标校验**（含 `wip_points` 的 `field_validator`），不重复定义规则；工具函数沿用 `tool_diagnose_flow_physics` 的取数范式（方案 / 项目 / 图谱 / 班次覆盖工时 / 产品族），前置校验与 REST 一致（`warmup_days >= sim_days`、`sim_config.wip_cap_mode == "conwip"` 直接报错）；**同步执行、不落库**，返回 `alternative_id` + `WipSweepResultOut` + `saved=false` + `hint` + `metric_definitions`（覆盖 `wip_cap` / `avg_wip_observed` / `th_mean·th_ci95` / `ct_*` / `service_level_pct` 与 `final_delivery_rate_pct` 的区别 / `stalled` / `recommendation` / `bottleneck_shifts`）。
  - **`backend/schemas.py`**：给 `WipSweepRequest` 四个字段补 `description=`，让 MCP `inputSchema` 与 OpenAPI 自解释；仅文档性改动，校验规则不变。
  - **测试**：`tests/test_mcp_server.py` 的 `EXPECTED_TOOLS` 加入新工具；端到端用例在流动诊断之后调用该工具（`sim_days=6 / warmup_days=1 / replications=2 / wip_points=[2, 8]`），断言 `boundary == "manufacturing"`、扫描点上限、逐点关键字段、`saved is False`、`notes` 非空、`metric_definitions` 含 `avg_wip_observed`；再用 `wip_points=[1.9]` 断言「参数校验失败」。
  - **计划中的 4 类 golden 测试无需重复新增**：CONWIP 不变量、WIP 扫描推荐区间、无解产能不足拦截、应用候选方案克隆全链路已由 `test_t31_*`（9 项）与 `test_t32_*`（9 项）覆盖。
  - **T3.3 复审遗留 ①（非制造边界不叠加现状点）**：`WipSweepChart` 新增 `showActual`（= `boundaryIsManufacturing`），非制造边界时不画现状点 series、不参与流动时间单位选取、也不显示「现状点超出横轴」提示；警告文案补「也不叠加当前边界的现状点（避免跨边界误读）」。
  - **T3.3 复审遗留 ②（切换方案尽力取消旧作业）**：抽出 `cancelStaleJob()`，在**卸载 cleanup** 与 `[altId]` effect 中共用；作业进入终态后清空 `jobIdRef`，避免对已完成作业发无谓取消。**实测发现**：切换方案会让流动诊断面板整体重挂载（`data` 随 `altId` 变化立即置空，`{data && core && …}` 随之卸载 `WipSweepPanel`），只在 `[altId]` effect 里取消**不生效**；首次 E2E 证实旧作业未被取消并占住单线程扫描池，导致后续用例超时。改为卸载时也取消后复跑通过。副作用（已写入手册 10.9）：切换诊断边界或离开流动诊断页同样会取消仍在运行的扫描。
  - **正式 E2E**：新增 `frontend/e2e/wip-sweep.spec.ts`（6 条，可提交）：扫描 → 结果表与同图 → 一键建方案（校验 `is_main=false`、用户说明优先、`wipCapSuggestion.wipCapUnits == wip_cap_low`、源方案 `description` 与 `graph` 完全不变，`finally` 删除新方案）；非法扫描点拦截 + 运行中取消（作业状态 `cancelled`）；切换方案清空结果且旧作业 `cancelled`；**启动响应返回前卸载、响应到达后补发取消**（见下方独立复审整改）；悬停提示含上限与 95% 置信区间；非制造边界提示不叠加现状点。
  - **文档**：`docs/user-manual.md` 12.3 改为「16 个 MCP 工具」并新增该工具行；新增 10.9「WIP 控投实验（CONWIP 扫描，V1.3）」（表单 / 校验 / 非制造边界口径 / 结果区读法 / 一键建方案 / 不落库 / 离开面板会取消扫描 / MCP 入口）；7.5 增加指向 10.9 的交叉引用；`.agents/skills/vsmtool-modeling/SKILL.md` 新增「WIP 控投扫描实验（V1.3 T3.2–T3.4）」条目（工具用法 + 六条读法口径）；`frontend/e2e/README.md` 覆盖范围补 `flow-diagnostics` / `wip-sweep` 两行、计数更新为 26 条，并新增一条「WIP 扫描作业跑在单线程池里」的坑位说明。
- **V1.3 DoD 核验（2026-12-24）**：
  - `ruff check backend tests` 全绿；
  - 全量 `pytest` **219 项全绿**（无失败、无跳过；本轮未新增测试函数，新工具断言并入既有 MCP 端到端用例）；
  - `npm run build`（`tsc -b && vite build`）exit 0；`npm run typecheck:e2e` exit 0；
  - `npm run e2e:fast` **26 条全绿**（3.1 分钟，含导入导出 4 条、流动诊断 2 条与新增的启动响应卸载时序 1 条）；
  - `data/` 未改动（`git status -- data` 为空）；历史项目导入导出由 `import-export.spec.ts` 与 pytest 往返用例覆盖，均通过；
  - 文档与技能说明同步完成（手册 10.9 / 12.3、SKILL.md、e2e README、本计划）；
  - `pyproject.toml` 零改动（无新增第三方 Python 依赖）；
  - **提交注意**：`docs/factory_phy.md` 仍为用户自有未跟踪文件，不得纳入提交；本轮改动尚未提交。
- **独立复审（2026-12-24；结论「有条件通过」：MCP 工具、非制造边界图表行为、文档同步与正式 E2E 覆盖均符合计划，提交前补一处取消竞态）**：
  - **P2（唯一发现）：启动响应返回前卸载，扫描作业可能漏取消**。`handleStart` 在 `await api.startWipSweepJob(...)` 返回后先检查 `mountedRef`、之后才写 `jobIdRef`；若服务端已接受作业而响应仍在返回途中时用户切换方案 / 诊断边界或离开本页，卸载清理拿不到作业 ID，响应到达后又直接退出，后台扫描继续占用单线程扫描池。
  - **复现（先测后修）**：新增 E2E 用例「启动响应返回前卸载：响应到达后补发取消」——用 `page.route` 扣住 `POST /alternatives/{id}/wip-sweep/jobs` 的响应 → 切换方案让面板卸载 → 放行响应 → 轮询后端作业状态。**修复前该用例失败**（作业 60 秒内未进入终态，`waitJobDone` 抛错），证实缺口真实存在。
  - **修复**：`handleStart` 在启动响应返回后若 `mountedRef.current === false`，按 `started.job_id` 补发一次尽力取消（`void api.cancelWipSweepJob(started.job_id).catch(() => {})`）后直接返回，不写 `jobIdRef`、不 `setState`。后端 `POST /wip-sweep-jobs/{job_id}/cancel` 对终态作业只置 `cancel_event`、不改状态，因此对已完成作业补发取消无副作用。
  - **验证**：修复后 `wip-sweep.spec.ts` **6/6 通过**（新用例 3.1s）；`npm run build`、`npm run typecheck:e2e` exit 0；全量 `npm run e2e:fast` 26 条全绿；后端本轮零改动，并在最终树上复核通过（`ruff check backend tests` 全绿、全量 `pytest` 219 项全绿）。
  - **其余核对通过项**：MCP 工具继承 `WipSweepRequest` 并返回 `saved=false` 与口径词典；非制造边界隐藏现状点且有 E2E 与手册说明；手册 / SKILL.md / e2e README / 本计划的工具数量与读法口径一致；无其他规范违规或规格缺项。

#### `V1.3 收尾整改` 共享校验提取（N1）与 V1.2 复审遗留 P2（2026-12-24；代码完成，未提交）
- **用户选择（2026-12-24）**：本轮只做 N1「提取共享校验函数」+ V1.2 独立复审遗留 P2；未选「补交口径推荐目标」（保持未做）。
- **N1：REST / MCP / 引擎共用同一套扫描入参纯校验**
  - 重复点：`schemas.WipSweepRequest._validate_wip_points`、`factory_physics.run_wip_sweep_experiment` 前置校验、`routes.start_wip_sweep_job` 的 400 分支、`mcp_server.tool_run_wip_sweep_experiment` 的两条前置校验（四处规则、文案各异）。
  - 实现：`backend/schemas.py` 新增常量 `WIP_SWEEP_MAX_POINTS = 30` / `WIP_SWEEP_MAX_UNITS = 1_000_000` 与两个纯函数 `normalize_wip_sweep_points`（`None` 放行；空数组 / 超 30 个 / 非整数 / 越界抛 `ValueError`；通过后去重升序）与 `validate_wip_sweep_sim_config`（`wip_cap_mode == "conwip"`、`warmup_days >= sim_days`）；Schema 校验器、引擎、REST、MCP 四处全部改为调用这两个函数，`factory_physics` 内原局部常量删除（仅 `backend.schemas` 一处定义）。`schemas` 只 import 标准库与 pydantic，不新增依赖边。
  - 行为变化（收敛而非放宽）：Schema 层现在同样去重升序（与引擎一致）；MCP 两条报错文案改为与 REST / 引擎相同的共享文案（经 `tools/call` 包装为「工具执行失败：…」）。
  - 测试：`test_t34_shared_wip_sweep_validation`（共享函数边界、Schema 委托、引擎与共享函数报错消息一致、REST 400 `detail` 含共享文案）。
- **V1.2 独立复审遗留 P2 的处置**（复审原文此前只存在于对话记录，本节登记）
  - **P2-1（有效工时注释与实现顺序不一致）— 已关闭，无需改动**：核对 `backend/flow_diagnostics_service.py` 注释与实现均为「仿真实际采用工时 → 快照覆盖工时 → 画布工时」，与手册 10.1 / SKILL.md 的唯一规则一致。此前口头把 V1.2 遗留概括为「三项」时漏列了本条。
  - **P2-2（引擎版本号与流动统计口径号命名职责）— 已处理：单一定义 + 明确职责，不统一编号**：`FLOW_BASIS_CURRENT` 移到 `backend/schemas.py`，引擎 `sim_engine.py` 与诊断层 `factory_physics.py` 共用同一处定义（消除原先两处字面量的漂移风险；`backend.factory_physics` 仍可导入该名字，测试不变）；`sim_cache.SIM_ENGINE_VERSION` 与 `FLOW_BASIS_CURRENT` 各自补职责注释 —— 前者随引擎实现语义变化递增（使旧缓存失效），后者只在计量口径变化时递增（判定历史结果是否当前口径）。**不采用第 4 节「统一编号前缀」的遗留建议**。**常量值均未改动**（否则全部历史结果会变 legacy、全部缓存失效）。
  - **P2-3（按批到货时首工序 CV_a 偏大）— 已处理：新增按批次到达波动，估算口径不变**：引擎 `record_arrival` 把同一时刻到达的件归为一批，批内不产生零间隔；新增 `ProcessSimMetricOut.sim_cv_a_batch`（批间间隔 CV，样本 ≥5）与 `sim_batch_size_mean`（平均批大小 = 到达件数 ÷ 批次数），多次仿真按既有 `_avg_optional` 聚合；`ProcessVariabilityOut` 透传；前端明细表 / 图 1 悬停提示在平均批大小 > 1 时显示；MCP `metric_definitions` 补口径；手册 10.6 / 10.7 / 13.1 与 SKILL.md 同步。**排队估算仍使用按件 CV_a**（是否改用按批次口径或引入含批大小的折算公式需另行评审）。测试：`test_p23_batch_arrival_variability_reported_separately`（每 0.5 天到货 8 件、间隔恒定：按批次 CV_a = 0、按件 CV_a > 1、均批 = 8，诊断层透传且 `cv_a_source == "simulation"`）。
  - **P2-4（极高 WIP 下三基准曲线横轴可读性）— 已处理：采样改对数等比 + 前端线性 / 对数横轴切换**：`build_benchmark_curves` 由线性等距改为对数等比采样（`w_max ** (i/47)`；点数仍 40–60，W0 与当前在制品仍强制插点），拐点附近更密；`FlowBenchmarkChart` 新增「线性横轴 / 对数横轴」切换（默认线性；量程 ≥ 8 倍 W0 时给出提示；对数横轴从 1 件起，低于 1 件的点不显示）。测试：`test_p24_curves_log_spaced_keep_knee_readable`（W0 = 5、当前 WIP 500：≤ 2·W0 区间采样点 ≥ 8，相邻比值等于公比，W0 处 Best 折点精确）。
- **本轮改动文件**：`backend/schemas.py`、`backend/factory_physics.py`、`backend/routes.py`、`backend/mcp_server.py`、`backend/sim_engine.py`、`backend/sim_cache.py`、`frontend/src/components/FlowBenchmarkChart.tsx`、`frontend/src/components/FlowDiagnosticsPanel.tsx`、`frontend/src/components/VariabilityQueueChart.tsx`、`frontend/src/types/vsm.ts`、`tests/test_factory_physics_golden.py`、`docs/user-manual.md`、`.agents/skills/vsmtool-modeling/SKILL.md`、本计划。
- **本轮 DoD 核验（2026-12-24）**：`ruff check backend tests` 全绿；全量 `pytest` **222 项全绿**（219 + 本轮新增 3 项，无失败无跳过）；`npm run build` exit 0（仅既有 ECharts / ELK 大包体积提示）；`npm run typecheck:e2e` exit 0；`npm run e2e:fast` **26 条全绿**（2.6 分钟）；`git status -- data` 为空；`pyproject.toml` 零改动；`docs/factory_phy.md` 仍为用户自有未跟踪文件，未触碰。**完成后停下等待用户确认或独立复审，不自行提交 Git。**
- **用户决定（2026-12-24；依据本轮整改摘要与对代码 / 计划口径的核对，未独立重跑回归，回归证据以上一条 DoD 核验为准）**：
  - **排队估算口径**：暂不替换，保留按件 $CV_a$；按批次 $CV_a$ 继续作为对照指标。理由：按批 $CV_a$ 只描述批与批之间的间隔，会丢掉批内集中到达造成的突发性（例如固定间隔、每批 8 件时按批 $CV_a$ 可为 0，但仍有整批件同时进入队列），直接替代可能低估排队。后续如需更准确，应评估包含批大小与批内到达特征的批量排队模型，或经过验证的折算公式，另行立项评审。
  - **两个版本标识**：认可不统一编号，只统一定义来源并标明职责。理由：引擎版本控制仿真缓存失效，统计口径控制历史诊断结果能否按当前口径解释；共用编号会让其中一类变化被误读，并可能造成不必要的缓存失效或历史结果降级。
  - **补交口径推荐目标**：本轮继续不做，列为**后续独立需求**。前置条件：先定义明确的推荐口径（需求批次归属、期末欠交处理、最低补交完成条件），再决定是否与即时满足率、OTD 联合判定；否则 `final_delivery_rate_pct` 受仿真时长、期初欠交与期末未清欠交影响，会把「补交清旧欠单」与「当前需求服务水平」混在一起。**后续：用户当日要求立项开发，口径与实现见下节。**
  - **认可范围**：N1 共享校验、P2-1 关闭方式、P2-3 增加按批对照值、P2-4 对数采样与横轴切换均认可；本轮边界（消除重复规则、改善解释性与可读性，不更改排队近似的计算语义）认可。

#### `补交口径推荐目标` 宽限期队列口径 + 欠交完成率门槛 + 联合判定（2026-12-24；已提交并 push）
- **用户决定（2026-12-24）**：上一节列为后续独立需求的「补交口径推荐目标」现在开发；三项口径由用户逐项拍板：
  1. **期末欠交处理 = 宽限期口径**：只统计发生时刻早于「统计期末 − 补交宽限期」的需求，其期末未清计入未达成；数值不受窗口末端截断影响；
  2. **最低补交完成条件 = 欠交完成率 ≥ 阈值**：期内补交完成 ÷ 期内欠交发生 ≥ 阈值（默认 80%，可配）；不达标的扫描点不进推荐区间；
  3. **与即时满足率 / OTD 的关系 = 联合判定 AND**：三者同时满足才算达标；新目标为可选字段，不填时行为与现在完全一致。
  - 我方按默认处理（未再询问）：关闭欠交模型（`enable_backorder=false`）时启用该目标直接报错，不静默换口径；宽限期默认值 3.0 天由程序设定，**用户于复审通过后确认认可该默认值**（2026-12-24）。
- **需求批次归属（开发前核对引擎现状）**：`_BackorderBook` 按品种 FIFO 记需求发生时刻，到货先冲抵最早一笔；预热期缺货不入队，**统计期初欠交恒为 0**，不存在「补交清旧欠」混入当前需求的问题。现有 `final_delivery_rate_pct = (按期 + 补交) ÷ 全部需求` 恒等于「1 − 期末未清欠交 ÷ 全部需求」，完全由窗口末端截断决定，这正是引入宽限期队列口径的原因。
- **引擎（`backend/sim_engine.py`）**：`_run_single_replication` / `run_discrete_simulation` 新增关键字参数 `backorder_grace_days: float = 0.0`；队列截止 `cohort_cutoff_sec = total_sec − max(0, grace) × avail_sec`，主循环在越过截止时刻时取一次队列快照（需求事件数、即时满足数、各品种未清欠交数、各品种已补交数），队列内期末未清 = Σ品种 max(0, 快照未清 − 截止后补交数)（品种内 FIFO 保证截止后被冲抵的必然是队列里最早的欠交）。新增输出 `final_delivery_rate_cohort_pct`、`backorder_grace_days`（回显钳制后的值）、`backorder_created_units`（欠交发生数，各复制均值）；`_BackorderRepStats` 增 `cohort_demand_events` / `cohort_delivered_events`。**宽限期为 0 时不在循环内取快照、循环结束后取最终状态，与现有口径逐位一致**（临时脚本核对：产能充足 / 长期不足 / 丢单模型 / 末端停机四类场景下 grace=0 的两个口径相等；末端停机场景 grace=2 时队列口径 100%、原口径 85%）。
- **缓存与版本**：扫描不走仿真缓存；常规仿真入口不传该参数（默认 0，行为逐位一致），因此 **`SIM_ENGINE_VERSION` 不递增**，历史缓存继续有效；`SimulationResultOut` 新增字段对历史记录默认 `None`（`load_stored_sim_result` 无需改动）。
- **共享校验（`backend/schemas.py`）**：新增纯函数 `validate_wip_sweep_backorder_target(config, target_final_delivery_rate_pct, backorder_grace_days)`——未启用目标一律放行；启用时要求 `enable_backorder` 为真且 `0 ≤ 宽限期 < sim_days − warmup_days`。`WipSweepRequest` 增 `target_final_delivery_rate_pct`（可选 0–100）/ `backorder_grace_days`（默认 3.0，0–90）/ `min_backorder_clear_rate_pct`（默认 80.0，0–100）；`WipSweepPointOut` 增 `final_delivery_rate_cohort_pct`、`backorder_created_units`、`backorder_fulfilled_units`、`backorder_end_units`、`backorder_clear_rate_pct`、`backorder_incomplete`；`WipSweepRecommendationOut` 增目标与两个口径参数回显（未启用时为 `None`）。
- **扫描判定（`backend/factory_physics.py`）**：`run_wip_sweep_experiment` 在 `target_otd_pct` 之后新增三个参数；调用共享校验；`grace_days = 宽限期 if 目标启用 else 0.0` 传给引擎；逐点计算欠交完成率（欠交发生为 0 记 100%）与 `backorder_incomplete`；`_meets` 增队列目标判定并排除 `backorder_incomplete`；停滞点与欠交未清点都不进推荐区间、也不作上界「下一档」；不可达标原因分支顺序为「全部停滞 → 需求超过 r_b → 全部欠交完成率不足 → 最高点仍未达标（附『另有 N 个扫描点因欠交完成率不足被排除』）」；启用目标时追加两条口径 `notes`。
- **REST / MCP**：`routes.py` 的 worker 签名与 `_WIP_SWEEP_EXECUTOR.submit` 位置参数同序透传，`start_wip_sweep_job` 在既有 400 分支前调用共享校验；`mcp_server.py` 工具入参自动继承（`RunWipSweepExperimentIn(WipSweepRequest)`），入口调用共享校验，`metric_definitions` 增补交口径词条。
- **前端**：表单新增「目标补交口径达成率（%，可空）」，填写后条件展开「补交宽限期（天）」「最低欠交完成率（%）」与口径说明（未启用时按默认值提交，隐藏字段不会拦住扫描）；前端镜像校验（须开启欠交补交、宽限期须小于统计窗口）；结果表在启用时多出「补交口径达成率」「欠交完成率」两列，欠交完成率不足的点带「欠交未清」徽标；`statusOf` 客户端达标判定镜像联合判定；顶部目标回执显示目标与两个口径参数。
- **测试**：新增 `tests/test_backorder_sweep_target.py`（14 项：grace=0 逐位一致、欠交件数恒等式、队列内未清计入未达成、末端停机不计入、丢单模型、默认行为不变、门槛单独排除、联合判定性质、全部欠交未清、共享校验文案、Schema 边界、REST 两条 400 与作业回执）；`tests/test_mcp_server.py` 扫描段扩展（回执、词条、关闭欠交模型报错）；`frontend/e2e/wip-sweep.spec.ts` 新增 1 条（表单展开 → 宽限期校验 → 两列与徽标）。
- **文档同步**：手册 7.3（口径表 + 宽限期队列口径说明）、10.9（表单 / 判定 / 结果表）、12.3（MCP 工具入参与返回）、13.1（公式速查）；`.agents/skills/vsmtool-modeling/SKILL.md` 扫描实验读法。
- **本轮改动文件**：`backend/sim_engine.py`、`backend/schemas.py`、`backend/factory_physics.py`、`backend/routes.py`、`backend/mcp_server.py`、`frontend/src/components/WipSweepPanel.tsx`、`frontend/src/types/vsm.ts`、`frontend/e2e/wip-sweep.spec.ts`、`tests/test_backorder_sweep_target.py`、`tests/test_mcp_server.py`、`docs/user-manual.md`、`frontend/e2e/README.md`、`.agents/skills/vsmtool-modeling/SKILL.md`、本计划。
- **本轮 DoD 核验（2026-12-24）**：`ruff check backend tests` 全绿；全量 `pytest` **236 项全绿**（222 + 本轮新增 14 项，无失败无跳过）；`npm run build` exit 0（仅既有 ECharts / ELK 大包体积提示）；`npm run typecheck:e2e` exit 0；`npm run e2e:fast` **27 条全绿**（2.5 分钟，含本轮新增 1 条）；`git status -- data` 为空；`pyproject.toml` 零改动；`docs/factory_phy.md` 仍为用户自有未跟踪文件，未触碰。**完成后停下等待用户确认或独立复审；独立复审通过后，经用户要求提交并 push。**

---

#### `audit1227 整改` 第三方独立验证缺陷整改（Batch A / Batch B；2026-12-27；代码完成，未提交）

- **背景**：2026-12-27 第三方独立验证判定不通过（3×P0、9×P1、4×P2，共 16 项）。任务单与验收标准见 `docs/factory-physics-remediation-plan.md`；取证日志保留在 `output/verify_tmp/audit1227/`（**不得删除**）。本轮**不 commit、不 push**，既有 24 个品牌更名文件不回滚、不混提。
- **Batch A（Task A1 ~ A6）**：
  - A1（P0-01 / P2-02）：扫描全口径统一按**制造边界**计量（与测量标记无关）；单次复制或有效复制 < 2 时置信区间置空（不再显示 `± 0`）。
  - A2（P1-01 / P1-02）：欠交完成率改按未舍入整数合计判定（`28/35 = 80%` 精确覆盖）；宽限期队列入样为 0 时判「证据不足」，不得记 100%。
  - A3（P1-03）：预热期不再被静默截断到 80%。
  - A4（P0-02 / P0-03）：新增期初 / 期末成品库存与净消耗识别「靠吃期初库存暂时达标」的扫描点（`sustained_capacity_warning`）；推荐区间排除停滞点，上界只沿**连续达标的已测点**向上取且不超过 20% 缓冲裕度与扫描上限。
  - A5（P1-05 / P1-06）：CONWIP 通行卡峰值全路径刷新（G5 峰值 8.5）；零 CT / 极端报废等无效工艺参数护栏（静态侧报废仅退化情形置零）。
  - A6：仿真缓存版本号升级（`SIM_ENGINE_VERSION`），旧缓存失效。
- **Batch A 复审补丁（用户确认后落地）**：
  1. 推荐不可达原因分支重排：全部停滞优先 → **仅当 `any(p.sustained_capacity_warning)` 时**才输出「短期统计窗口内…暂时达标」→ 稳态产能不足且无任何点达标时直接报产能不足 → 证据不足 → 需求超产能 → 欠交未清 → 最高点未达标。
  2. `backorder_cohort_insufficient` 仅在 `target_final_delivery_rate_pct is not None` 且入样为 0 时置 `True`（与 `backorder_incomplete` 对齐）。
  3. 三项交付目标统一按**未舍入原值**比较：`SimulationResultOut` 新增可选整数字段 `demand_events_total` / `fulfilled_demand_total` / `on_time_events_total`（默认 `None` 保历史兼容，缺字段时回退展示字段）。
- **Batch B（Task B1 ~ B5）**：
  - B1（P1-04）：`_longest_serial_segment` 由「最长串联子段」改为**闭环复核**——新增 `_node_on_cycle` / `_serial_benchmark_excluded_nodes` / `_serial_chain_candidates` / `_is_pure_serial_sub_boundary`，排除装配合流、环上节点与绑定超载共享工人池的节点，对每个候选用真实子边界 + `_assess_applicability(..., allow_suggestion=False)` 复核，**只返回首个复核非 `restricted` 的子段，否则 `None`**（前端：无建议时不给按钮，改为中文说明）。
  - B2（P1-07）：利特尔法则补全四象限判定，`err <= 5%` 一律不得误判 `inconsistent`。
  - B3（P1-08）：`_resolve_cv0` 统一为「先过滤 `x > 0` 且有限，过滤后 ≥ 3 条即按样本标准差 ÷ 均值」，唯一取值顺序为有效秒表样本 → 手工 `processCtCv` → 仿真配置 / 默认 0.10；前端徽章始终显示实际生效来源与数值。
  - B4（P1-09）：`wip_points` / `recommended_wip_cap` 严格整数校验（拒绝 `bool` / 字符串 / 浮点），REST 422、MCP 结构化错误、引擎 `ValueError` 三入口一致。
  - B5（P2-01 / P2-03 / P2-04）：扫描 `notes` 改为纯中文业务表述（不再暴露 `avg_wip_observed` / `service_level_pct` / `final_delivery_rate_pct` / `proc_unit_factor` 与 `W_0` / `r_b` 符号），件/小时视图下说明与原因单位同步换算，完整 $CT_q$ 表达式与英文符号收进「查看技术细节」折叠区；`backend/routes.py` 新增 `WIP_SWEEP_MAX_PENDING = 10` 与原子计数，超限返回 HTTP 429；MCP `DiagnoseFlowPhysicsIn` 新增 `force_curves`（`include_curves` 只控制序列化，不再隐式绕过受限门禁）。
- **口径与断言登记（供复审核对）**：
  - **推荐原因保留 `r_b` 符号**：既有 golden 用例 `test_t32_sweep_reports_unachievable_when_demand_exceeds_rb` 断言 `reason` 含 `r_b`；按「不修改既有断言迁就新口径」的红线保留该业务符号（面板快照条同样展示 `W₀ / r_b`），去符号化只作用于 `notes`。
  - Batch A 已认可的三处断言 / 口径变更维持：`wip_cap_high` 断言 12 → 10、`tests/test_p2_backorder.py` 引擎版本串同步、`frontend/e2e/wip-sweep.spec.ts` 首条用例目标 95% → 80%。
  - 用户拍板维持现状两项：零 CT（缺失或 ≤ 0 且无明细正 CT 均拒绝）、静态侧报废（仅退化情形置零）。
- **文档同步**：`docs/user-manual.md`（10.5 建议子段读法、10.6 CV₀ 唯一取值顺序、10.9 推荐上界与排队上限、12.3 两个 MCP 工具入参）、`docs/data-dictionary.md`（工序节点 `fieldCtSamplesSec` / `processCtCv`；仿真响应补历史纯缓冲口径、三边界字段、交付类整数合计、成品净消耗、CONWIP 通行卡与补交队列字段）、`.agents/skills/vsmtool-modeling/SKILL.md`（`force_curves`、受限子段复核口径、空置信区间、推荐上界、严格整数）、`frontend/e2e/README.md`（移除写死的后端用例计数、更新为 34 条与新增坑位）、本计划（标注 T3.2 / T3.3 已废止的「上界是裕度值」表述）。
- **测试**：新增 `tests/test_remediation_audit1227.py`（17 条：Batch A 9 条 + Batch B 7 条 + 1 条历史旧 JSON 回归），并向 `frontend/e2e/flow-diagnostics.spec.ts`（+3）与 `frontend/e2e/wip-sweep.spec.ts`（+1）追加 Batch B 断言。
- **本轮 DoD 核验（2026-12-27，串行执行，原始退出码）**：
  - `pytest -q` → **253 passed**，exit 0；
  - `ruff check backend tests` → All checks passed，exit 0；
  - `frontend`: `npm.cmd run build` → exit 0（仅既有 ECharts / ELK 大包体积提示）；
  - `frontend`: `npm.cmd run typecheck:e2e` → exit 0；
  - `frontend`: `npm.cmd run e2e:fast` → **34 passed（3.2 分钟）**，exit 0；
  - `mobile-field`: `npm.cmd run build` → exit 0；
  - `git status -- data` 为空；`output/verify_tmp/audit1227/` 16373 个文件保持不变；`pyproject.toml` 仅品牌描述改动、依赖零新增；`docs/factory_phy.md` 未触碰；**未 commit、未 push**。

---

## 6. 每次提交前的统一自检清单（开发 Agent DoD）

在每个阶段（V1.1 / V1.1.1 / V1.2 / V1.3）结束准备 `git commit` 前，开发 Agent 必须逐项核对：

- [ ] 既有测试全部通过（V1.1 完成时 152 项、V1.1.1 完成后 172 项），除用户明确批准的版本号与口径字符串断言外，无修改旧测试断言以迁就新逻辑的情况；
- [ ] 本阶段对应的数学黄金案例全部通过且误差在约定容差内；
- [ ] `SimulationResultOut` 新增字段均兼容历史 SQLite 记录与旧导出 JSON（`load_stored_sim_result` 已测试）；
- [ ] 旧统计口径的历史结果未被当作新口径结果复用（legacy 分支有测试覆盖）；
- [ ] 报废口径分别保留合格品吞吐、报废流出量、全部离界速率及其对应 CT，主界面吞吐仍为合格品口径；
- [ ] `SIM_ENGINE_VERSION` 已在仿真语义变更时递增；
- [ ] 前端主视图文案全部为中文业务语言，无裸露字段名/代码式/内部状态码，技术公式位于折叠区；
- [ ] `frontend` 目录 `npm run build` 通过；
- [ ] 完整回归已执行：`pytest -q`、`ruff check backend tests`、`npm run build`、`npm run e2e:fast`；
- [ ] 未引入新的第三方 Python 包（`pyproject.toml` 依赖零新增）；
- [ ] MCP 工具与 `SKILL.md` 同步更新并通过单测。
