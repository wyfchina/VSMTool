# CHAGE and ASKA 解决方案与架构设计（v1.0）

## 1. 项目定位与目标

**CHAGE and ASKA** 是基于净室设计原则构建的本地 Web 价值流图（Value Stream Mapping, VSM）分析与仿真工具，对标 SimVSM 3.22 的核心业务能力，采用全开源技术栈与本地离线计算架构，服务于制造业/供应链价值流梳理、瓶颈识别、多方案（现状图 vs 未来图）定量对比与后续动态仿真。

### 1.1 运行环境与零新增 Python 依赖原则
经本机 3 个 Python 环境（3.10.11 / 3.12.0 / 3.13.12）实测，选用 **`Python 3.12.0`**（`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`）：
- 已预装：`fastapi 0.135.2`、`uvicorn 0.42.0`、`SQLAlchemy 2.0.48`、`alembic 1.18.4`、`pydantic 2.12.5`、`openpyxl 3.1.5`、`python-multipart 0.0.22`、`pandas 2.3.3`、`numpy 2.4.3`、`httpx 0.28.1`、`pytest 9.0.2`、`ruff 0.17.6`。
- **Phase 1 后端零新包安装**，直接复用本机 Python 3.12 环境。
- 前端使用本机 `Node v26.14.0` / `npm 11.21.3`，基于 Vite + React + TypeScript 构建，生产构建产物由 FastAPI 静态托管（单端口启动即用）。

---

## 2. 架构设计与模块划分

```text
VSMTool/
├── backend/                     # FastAPI + SQLAlchemy + VSM 计算引擎
│   ├── app.py                   # FastAPI 入口、路由挂载与静态前端托管
│   ├── config.py                # 路径与数据库配置（默认 output/vsmtool.db）
│   ├── db.py                    # SQLAlchemy 引擎与 Session 管理
│   ├── models.py                # SQLite ORM 实体（面向 Phase 1-4 预留扩展表）
│   ├── schemas.py               # Pydantic 请求/响应与 VSM 图谱 Schema
│   ├── kpi_engine.py            # 静态 VSM 计算引擎（Takt/CT/EPE/PLT/VA%/Yamazumi）
│   ├── sim_engine.py            # Phase 2 纯 Python 事件队列 DES 离散仿真内核（零新增依赖）
│   ├── comparison.py            # 多方案（Alternative）并排 KPI 差异对比
│   ├── excel_io.py              # Excel (.xlsx) 与 JSON 双向导入导出
│   ├── seed.py                  # 内置示例项目（现状图 vs 未来图）
│   └── routes.py                # REST API 路由
├── frontend/                    # Vite + React + TypeScript + React Flow + ECharts
│   ├── src/
│   │   ├── types/vsm.ts         # VSM 图谱、节点参数、KPI 与对比类型定义
│   │   ├── api/client.ts        # FastAPI 客户端封装
│   │   ├── store/useVsmStore.ts # Zustand 状态管理（项目、方案、选中节点、KPI）
│   │   ├── utils/layout.ts      # elkjs 自动排版（水平分层价值流布局）
│   │   ├── components/
│   │   │   ├── nodes/           # 自定义 VSM 节点（供应商/客户/工序/库存/超市/生产控制）
│   │   │   ├── edges/           # 自定义物料流与信息流连线（推式/拉式/FIFO/运输/电子/人工/看板）
│   │   │   ├── VsmCanvas.tsx    # React Flow 画布、节点拖拽工具箱、缩放与缩略图
│   │   │   ├── InspectorPanel.tsx # 右侧属性面板（参数实时编辑与即时重算）
│   │   │   ├── TimelineBar.tsx  # VSM 底部前置期与增值时间阶梯线
│   │   │   ├── YamazumiChart.tsx # ECharts 节拍山积图（加工/换型/损失对比客户节拍线）
│   │   │   ├── SimulationPanel.tsx # Phase 2 离散仿真控制台、五态图、WIP 曲线与班次/产品管理
│   │   │   └── ComparePanel.tsx # 多方案（现状图 vs 未来图）KPI 与瓶颈对比视图
│   │   └── App.tsx              # 主框架（项目/方案切换、工具栏、导入导出）
├── docs/                        # 架构设计、数据字典与阶段规划
├── tests/                       # pytest 后端引擎与 API 回归测试
└── run_server.py                # 一键启动脚本（uvicorn）
```

### 2.1 对标 SimVSM 的开源替代选型
| 能力域 | SimVSM 3.22 原方案 | CHAGE and ASKA 净室替代 |
| :--- | :--- | :--- |
| 运行壳层 | Electron | 本地 Web（FastAPI + React，单进程托管） |
| 流程图画布 | GoJS（商业授权） | `@xyflow/react`（MIT）+ `elkjs` 自动布局 |
| 图表与分析 | DevExtreme + Chart.js + ECharts | ECharts（Apache-2.0） |
| 数据持久化 | TypeORM + better-sqlite3 / sql.js | SQLAlchemy 2.0 + SQLite |
| 导入导出 | exceljs / SheetJS / html2canvas | `openpyxl`（Excel）+ JSON + 画布 SVG/PNG |
| 离散事件仿真 | 云端 Plant Simulation（`sc.simvsm.de`） | Phase 2 本地 Python `SimPy` 引擎 |

---

## 3. 静态 VSM 指标计算口径（Phase 1）

所有时间参数统一以**秒（s）**为底层计算基准，展示层自动按 `秒 / 分钟 / 小时 / 天` 格式化：

1. **客户节拍（Takt Time）**：
   $$\text{Takt Time} = \frac{\text{日有效工作时间（秒）}}{\text{日客户需求量（件）}}$$
2. **工序有效周期（Effective Cycle Time）**：
   - 考虑并行设备/工位数 $m$、设备可用率 $A \in (0, 1]$、良率 $Y \in (0, 1]$ 与单件分摊换型时间 $\frac{\text{CO}}{\text{Batch}}$：
   $$\text{CT}_{\text{eff}} = \frac{\text{CT}}{m \cdot A \cdot Y} + \frac{\text{CO}}{\text{Batch} \cdot m}$$
   - **山积图拆分（Yamazumi）**：将每个工序拆分为三段堆叠柱——`净增值加工时间 (CT/m)`、`换型分摊时间 (CO/(Batch·m))`、`停机与废品损失时间`，并叠加水平红色 **Takt Time 客户节拍线**，一眼识别超节拍瓶颈工序。
3. **库存等待天数（Inventory / Supermarket Wait Time）**：
   $$\text{Wait}_{\text{days}} = \frac{\text{在制品数量 (WIP)}}{\text{日客户需求量}}$$
   转换为秒后计入非增值时间（NVA）。
4. **总前置期（Production Lead Time, PLT）与增值比（VA%）**：
   - $\text{VA} = \sum \text{工序增值周期时间}$（按主物料流拓扑路径或全工序汇总，支持多产品族加权）
   - $\text{NVA} = \sum \text{库存/超市等待时间} + \sum \text{运输等待时间}$
   - $\text{PLT} = \text{VA} + \text{NVA}$，$\text{VA\%} = \frac{\text{VA}}{\text{PLT}} \times 100\%$
   - **瓶颈识别**：取 $\max(\text{CT}_{\text{eff}})$ 对应工序为系统瓶颈，计算理论最大日产能与节拍达成率。

---

## 4. 四阶段演进路线图

### Phase 1：VSM 画布 + 静态指标 + 山积图 + 多方案对比（本期落地）
- **交互画布**：6 类标准 VSM 节点（供应商、客户、生产工序、库存/缓冲、超市、生产控制）+ 6 类连线（推式物料流、拉式物料流、FIFO 通道、外部运输、电子信息流、人工/看板信息流），支持拖拽添加、连线编辑、节点属性实时修改、`elkjs` 一键自动排版。
- **静态分析看板**：顶部 KPI 总览卡片、底部 VSM 时间阶梯线、ECharts 节拍山积图（含瓶颈高亮与利用率）。
- **多方案管理与对比**：同一项目下支持新建/复制多个 `Alternative`（如「现状图 As-Is」与「未来图 To-Be」），提供并排 KPI 差值与改善百分比对比表及对比柱状图。
- **数据持久与互通**：SQLite 持久化存储；支持 JSON 全量导入导出、Excel（`.xlsx`）工序与库存参数表导出/导入、画布 SVG/PNG 导出。
- **预置数据模型扩展位**：在数据库中预留 `Product`、`ShiftCalendar`、`InformationFlow`、`ResilienceScenario`、`SimulationRun` 表结构，确保后续阶段无破坏性迁移。

### Phase 2：本地离散事件仿真引擎（DES）与班次日历（已落地）
- 采用纯 Python 标准库 `heapq` + `random.Random` + `numpy` 构建事件驱动 DES 仿真内核（`backend/sim_engine.py`，零新增 Python 依赖），将画布物料流拓扑自动编译为离散仿真模型：
  - 支持多产品混线（按 `mix_ratio` 分配 SKU）、产品切换/批量换型、CT 随机波动（CV）、MTBF/MTTR 设备随机故障、良率报废或原地返工、有限容量阻塞传播、超市看板补货触发、供应商周期补货与客户节拍拉动。
  - 支持班次日历（`ShiftCalendar`，内置单班/双班/三班制并可自定义）、统计预热期与多随机种子蒙特卡洛聚合。
  - 仿真结果（日均产出、服务水平、P50/P95 前置期、工序五态占比、WIP 演化曲线与看板触发次数）持久化至 `simulation_runs` 表，并在画布节点底部叠加 DES 徽章。

### Phase 3：VSM 4.0 信息流分析、精益画布扩展 & 供应链韧性扰动分析（已落地）
- **VSM 4.0 信息流图**（`backend/vsm4_engine.py`、`information_flow_models` 表、`frontend/src/components/InfoFlowPanel.tsx`）：
  - **主画布自动同步**：从当前 `Alternative` 的工序（`process`）、库存（`inventory`）、超市（`supermarket`）节点自动生成顶部竖向 KPI 列，并支持列头折叠与底部节点备注。
  - **双分组泳道矩阵**：默认内置 8 条泳道——「存储介质」组（纸张、员工两类标红的人工浪费泳道，以及看板卡 / FIFO、ERP 系统、Excel）与「信息用途」组（车间管理、流程控制、质量管理 / 资格认证），支持新增与删除自定义泳道。
  - **元数据与连线交互**：每个 KPI 属性支持点击循环切换采集频率（`n/b/-/a/h/d/w`）、记录方式（`n/m/s/a/d`）及行内编辑实测值；矩阵交点支持一键切换「空 → 实线读取 (`input`, ▲) → 虚线输出 (`output`, ▼) → 清除」，自动计算数字成熟度（%）与人工浪费占比（%）并输出风险诊断清单。
- **主画布精益扩展与易用性增强**：
  - 新增 4 类精益建模节点：`transport_node`（外部运输节点，计入 NVA）、`heijunka`（OXOX 均衡箱）、`kaizen`（黄色爆破贴持续改善标签）、`comment`（现场注释便签）。
  - 在静态引擎（`backend/kpi_engine.py`）中补齐工序换型间隔 `EPEI`（`batch_size / demand`）、静态流动等级 `static_flow_grade`（`PLT / VA`）及静态模型校验引擎 `validate_vsm_graph`（节点角标与顶部告警抽屉）。
  - 画布新增 40 步历史撤销/重做（`Ctrl+Z` / `Ctrl+Y`）及矢量 SVG / 2x 高清 PNG 离线导出（`frontend/src/utils/exportCanvas.ts`）。
  - **SimVSM 对标第一批增强（已落地）**：支持拖放或右键将节点直接嵌入现有物料流连线并自动重连、删除中间节点时自动桥接上下游；支持节点级班次日历绑定、产品二维换型矩阵（`setupMatrix`）、BOM 上游消耗倍率（`bomMultiplier`）、非增值工序标注（`isValueAdding`）、外部物流装载超时与退出策略、库存入库延期、成对度量起终点区间统计（`measurementPoint` / `▶` `◀`）、画布参数明细表展开切换，以及一键导入 SimVSM 示例价值流图 3 方案对比模板（`POST /api/projects/template/simvsm-example`）。
  - **SimVSM 对标第二批高优先补强（已落地）**：
    - 新增 4 类专业物料流图元：`assembly_process`（组装工序/BOM 合流）、`lead_process`（固定通过时间工序，如烘烤/外协段，不触发单件节拍超载）、`internal_transport`（厂内物流搬运）与 `fifo_lane`（限容先进先出通道）。
    - 支持节点级**多产品明细表**（`productEntries`：按产品混线权重加权静态周期与 DES 按 SKU 查表执行不同 CT）、`control` 节点 **PPS 排程间隔**（`dispositionIntervalHours` 与 `extraLotSize` 参与仿真补货节奏），以及 `customer` 节点**交付超时阈值**（`leadTimeThresholdHours` 计算仿真准交率 `on_time_delivery_pct`）。
    - 新增**多方案 DES 仿真并排对比**（`POST /api/projects/{id}/compare-simulations`，`ComparePanel` 支持静态 KPI / 离散仿真模式切换）与画布**方案参数差异高亮**（对比主基线自动标注新增与 `Δ` 参数修改）。
- **供应链韧性扰动分析**（`backend/resilience_engine.py`、`resilience_scenarios` 表、`frontend/src/components/ResiliencePanel.tsx`）：
  - 基于同随机种子基线 vs 扰动 DES 对比仿真，支持 `supplier_outage`（供应商断供）、`machine_breakdown`（关键设备停机）、`demand_surge`（客户需求激增）、`transport_delay`（物流运输延误）四类扰动情景与 3 组快速压力测试预设。
  - 量化计算生存时间（TTS）、恢复时间（TTR）、累计损失产量、服务水平降幅、韧性评分（0–100）、风险等级（低/中/高风险）及按天产出与 WIP 恢复轨迹。

### Phase 4（可选）：AI 自然语言生成与优化建议
- **自然语言建图与修改**：通过结构化 Tool/JSON Schema，将业务描述（例如“3 道工序冲压-焊接-喷涂，客户日需求 240 件，焊接换型 30 分钟”）直接生成或增量修改标准 VSM 图谱 JSON。
- **约束感知诊断与改善建议**：基于静态山积图、瓶颈负载与 Phase 2/3 仿真证据，输出可量化复算的精益改善方案（如 SMED 缩短换型、合并工位平衡节拍、推改拉设置超市缓冲），并遵循「分析与建议归 AI、方案采纳与业务担责归人」的门控确认机制，一键派生为新的 `Alternative` 候选方案供人审核验证。
- **零依赖本地 MCP Server（`backend/mcp_server.py`）**：基于 Python 标准库实现 MCP `stdio` JSON-RPC 2.0 协议，直接复用 `kpi_engine`、`sim_engine`、`comparison`、`resilience_engine` 与 `excel_io`，通过 `SQLite WAL + busy_timeout=5000` 与本地 Web 服务共享 `output/vsmtool.db`。内置拓扑自动排版、缺失参数来源自动补标 `estimate`、主基线（`is_main=True`）默认防覆盖门控以及全量告警/公式偏差透传规则，详见工作区技能 [SKILL.md](file:///c:/AI/VSMTool/.agents/skills/vsmtool-modeling/SKILL.md)。
- **分析可视化与共享资源约束（已实现）**：支持画布展开参数抽屉同步导出 SVG/PNG、单条汇总/多产品独立时间梯切换、时间构成/需求加权山积图切换、跨工序共享工人池（`worker_pool` 静态负荷超载校验 + DES 操作员槽位争用），以及韧性面板一键对比无对策、安全库存增厚、双源备援与加班恢复 4 种应对策略。
