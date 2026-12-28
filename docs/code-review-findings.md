# VSMTool 全面检查问题清单

> 检查时间：2026-12-15
> 检查方式：逐个阅读后端与前端源码、运行测试与构建；每发现一条问题立即追加，按发现顺序编号。
> 严重度：**高**＝可能导致计算结果错误、数据丢失或功能不可用；**中**＝功能缺陷、体验明显受损或维护风险；**低**＝代码质量、一致性与小瑕疵。
> 验证范围标注：「已实测」＝运行命令或测试复现；「源码推断」＝仅按阅读源码判断，未运行复现。

## 问题列表

### 1.【高｜安全】前端静态托管存在路径穿越，可读取本机任意文件（已实测）

- **位置**：[app.py](file:///c:/AI/VSMTool/backend/app.py#L49-L54) `serve_spa`
- **现象**：`candidate = FRONTEND_DIST_DIR / full_path` 未校验结果是否仍在 `frontend/dist` 内。实测 `GET /..%2f..%2fpyproject.toml`、`/%2e%2e/%2e%2e/pyproject.toml`、`/..%5c..%5cpyproject.toml` 均返回 200 并输出项目根目录的 `pyproject.toml` 内容；同理可读 `output/vsmtool.db` 或用户目录下其他文件。
- **影响**：服务虽默认只监听 `127.0.0.1`，但结合第 2 条（CORS 全开放），用户浏览的任意网页都能通过脚本读取本机文件。
- **整改**：解析后校验路径归属，不在目录内则返回 `index.html` 或 404：
  ```python
  root = FRONTEND_DIST_DIR.resolve()
  candidate = (root / full_path).resolve()
  if full_path and candidate.is_file() and candidate.is_relative_to(root):
      return FileResponse(candidate)
  return FileResponse(root / "index.html")
  ```
  并补一条回归测试覆盖上述三种编码写法。

### 2.【高｜安全】CORS 允许任意来源且携带凭据，任意网页可调用本地接口增删项目（已实测）

- **位置**：[app.py](file:///c:/AI/VSMTool/backend/app.py#L34-L40)
- **现象**：`allow_origins=["*"]` + `allow_credentials=True`，实测以 `Origin: http://evil.example` 请求 `/api/projects`，响应头回显 `access-control-allow-origin: http://evil.example` 与 `allow-credentials: true`。
- **影响**：用户开着 VSMTool 时访问任意外部网页，该网页脚本即可读取全部项目数据，或调用 `DELETE` 接口删除项目。前端与后端同源托管（`/assets` + SPA），生产使用并不需要跨域。
- **整改**：默认关闭 CORS；仅在开发模式（Vite 5173 端口）通过环境变量开启，并限定 `allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"]`、`allow_credentials=False`。

### 3.【中｜依赖】离散仿真引擎依赖 numpy，但未在 pyproject.toml 中声明（已实测）

- **位置**：[sim_engine.py](file:///c:/AI/VSMTool/backend/sim_engine.py) `import numpy as np`；[pyproject.toml](file:///c:/AI/VSMTool/pyproject.toml) `dependencies` 只列 fastapi / uvicorn / sqlalchemy / pydantic / openpyxl / python-multipart。
- **现象**：本机恰好装有 numpy 2.4.3，所以测试能过；在新环境按 `pyproject.toml` 安装后，导入 `backend.app` 会因 `routes → sim_engine` 链路直接 `ModuleNotFoundError`，整个服务无法启动。
- **整改**：在 `dependencies` 中补 `numpy>=1.26`；或评估 numpy 的实际用途，若仅用于随机数/统计，可改用标准库 `random` / `statistics`，保持「零新增依赖」口径。同时 `GEMINI.md` 中「零新增 Python 依赖」的描述需与实际一致。

### 4.【高｜计算口径】多台并行设备时，增值时间按「CT ÷ 机台数」计入，低估了单件真实加工时间（已实测）

- **位置**：[kpi_engine.py](file:///c:/AI/VSMTool/backend/kpi_engine.py) `calculate_vsm_kpis` 中 `net_process_sec = ct / machines`，随后作为时间梯工序段 `duration_sec` 与 VA 累加值。
- **现象**：构造「工序 1：CT 60 s、2 台并行 → 工序 2：CT 60 s」，接口返回 `total_va_sec = 90`（30 + 60）。但一个零件在工序 1 上仍要被加工 60 秒，并行设备只提升产能、不缩短单件接触时间。
- **业务影响**：并行设备越多，增值时间、增值比被低估得越多，方案对比中「加一台设备」会被误判为「缩短了增值时间」。
- **整改**：拆分两个口径——
  - 时间梯与 VA 用单件加工时间 `ct`（不除机台数）；
  - 产能、负荷、有效周期继续用 `ct / machines`。
  `ProcessMetricOut.net_process_sec` 可保留产能口径，另增 `va_time_sec` 字段供时间梯使用，并补测试。

### 5.【高｜计算口径】良率损失不向上游传导，上游工序负荷被低估（已实测）

- **位置**：[kpi_engine.py](file:///c:/AI/VSMTool/backend/kpi_engine.py) `_compute_bom_multipliers` 只按 BOM 倍率放大上游需求；良率只用于本工序 `effective_cycle_sec = ct / (machines × uptime × yield)`。
- **现象**：构造「工序 1（良率 100%）→ 工序 2（良率 50%）」，日需求 400：工序 2 有效周期 120 s、负荷 166.7%（正确，按良品折算）；但工序 1 负荷仅 41.67%、按 400 件/天计算。实际为了让工序 2 产出 400 件良品，工序 1 需要供应 800 件，负荷应约为 83.3%。
- **业务影响**：良率偏低的工序会把压力转嫁给上游与原料库存，但静态指标看不出来，库存天数、上游负荷与原料需求都偏乐观。
- **整改**：在逆向传播 BOM 倍率时一并除以下游工序良率：`mult[上游] = mult[下游] × BOM ÷ 下游良率`；本工序有效周期中的 `÷ yield` 继续保留（表示每个良品的耗时）。库存等待天数随之按放大后的节点需求折算。需同步更新数据字典口径说明与 SKU-A100/VALVE-X200 校准案例（两者良率均为 100%，结果不受影响）。

### 6.【中｜提示文案】超节拍警告统一写「超出客户节拍」，但实际比较的是 BOM 放大后的节点节拍（已实测）

- **位置**：[kpi_engine.py](file:///c:/AI/VSMTool/backend/kpi_engine.py) `validate_vsm_graph` 中 `exceeds_takt` 警告文案。
- **现象**：VALVE-X200 案例中，壳体铣削 P1 的有效周期 77.98 s，小于客户节拍 108 s；但其节点节拍因壳体 2:1 消耗为 54 s，警告仍写「有效周期 77.98s 超出客户节拍（负荷 154%）」，读者会以为数字算错。
- **整改**：当 `node_takt_time_sec ≠ takt_time_sec` 时改写为「有效周期 77.98 s 超出本工序节拍 54 s（客户节拍 108 s × BOM 倍率 2.0 / 班次差异），负荷 154%」。

### 7.【中｜诊断误报】「紧耦合阻塞」检测按拓扑排序相邻判断，会把平行支路误判为直连（源码推断）

- **位置**：[kpi_engine.py](file:///c:/AI/VSMTool/backend/kpi_engine.py) `_detect_static_formula_deviations` 第 3 段：`for i in range(len(ordered_nodes) - 1)` 比较 `ordered_nodes[i]` 与 `ordered_nodes[i+1]`。
- **问题**：拓扑序相邻不等于存在连线。多供应商/多支路场景（如 VALVE-X200 的壳体线 P1 与阀芯线 P2 在拓扑序中相邻）会被描述成「P1 → P2 无缓冲直连且下游更慢」。本案例因两者周期比未超阈值没有触发，但支路周期差距大时会出现误报。反过来，真正「工序 → 工序」直连但中间夹着排序相邻的其他节点时又会漏报。
- **整改**：改为遍历物料流边，只检查 `source` 与 `target` 都是工序且之间无库存/FIFO/超市节点的边。

### 8.【中｜功能缺口】班次日历不支持跨零点夜班，也不校验班次重叠（源码推断）

- **位置**：[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L553-L605) 创建/更新班次日历时 `end_hour <= start_hour` 直接返回 400；`_parse_shift_calendar` 按 `(end - start) × 3600 - 休息` 逐段累加。
- **问题**：
  1. 制造业常见的 22:00–06:00 夜班无法录入，只能拆成 22–24 与 0–6 两段，且休息时间要手工拆分；
  2. 两个班次时段重叠（如 8–17 与 16–24）时会重复累计 1 小时可用工时，没有提示；
  3. 若某段休息分钟数大于该段时长，该段被静默按 0 计；全部为 0 时又静默回退为 28,800 s，用户看不到原因。
- **整改**：允许 `end_hour < start_hour` 表示跨零点（时长 = `24 - start + end`）；保存前检测时段重叠并返回 400；休息超长时报错而不是静默截断。

### 9.【中｜数据一致性】删除班次日历或产品后，方案图中的引用不会清理，计算静默回退（源码推断）

- **位置**：[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L531-L538) `delete_product`、[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L608-L615) `delete_shift_calendar`。
- **问题**：节点 `data.shiftCalendarId`、`productName`、`productEntries[].productName` 以字符串保存在 `alternatives.graph_json` 中，删除日历/产品只删数据库行。之后 KPI 引擎找不到日历就回退到方案级可用工时，找不到产品就把节点当作「承接全部产品」——结果悄悄变化，界面没有任何提示。
- **整改**：删除前扫描本项目所有方案的 `graph_json`，若有引用则返回 409 并列出引用节点，由用户确认后再级联清除引用；同时在 `validate_vsm_graph` 中增加「引用了不存在的班次日历/产品」警告。

### 10.【中｜口径不统一】日需求存在三个来源，计算只认方案级参数（源码推断）

- **位置**：方案 `alternatives.customer_demand_per_day`、客户节点 `data.dailyDemand`、产品表 `products.daily_demand`。
- **问题**：KPI 引擎节拍只用方案级 `customer_demand_per_day`；客户节点的 `dailyDemand` 只在前端编辑时同步回方案参数（见 InspectorPanel 客户节点编辑逻辑），通过 JSON 导入、Excel 导入或直接改图时三者可能不一致；产品表日需求又只用于多产品路由。用户在客户节点上看到的需求与节拍计算所用的需求可能不同。
- **整改**：明确单一来源——建议以客户节点 `dailyDemand` 之和为准，方案级字段改为由后端计算时自动汇总（无客户节点时才回退方案级）；多产品时校验 `Σ 产品日需求 = 客户总需求`，不一致则给出校验警告。

### 11.【高｜可用性】导入一个班次数据损坏的项目文件后，项目列表接口永久 500，整个应用打不开（已实测）

- **位置**：[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L423-L435) `import_project` 直接把 `shifts_json` 字符串原样入库；[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L89-L114) `_parse_shift_calendar` 用 `json.loads` 解析，无异常保护。
- **现象**：导入 `shift_calendars: [{"shifts_json": "not-json"}]` 时接口返回 500，但项目、方案、日历行已在 `db.flush()` 后部分写入；随后 `GET /api/projects` 也返回 500。前端启动依赖该接口，应用首页无法加载，只能手工删数据库记录。
- **整改**：
  1. 导入时先用 `ShiftCalendarCreate` 校验每个日历的 `shifts_json`，失败返回 400，且整个导入在一个事务内完成，失败回滚；
  2. `_parse_shift_calendar` 加异常保护，解析失败时返回带「数据损坏」标记的默认日历，不让单条坏数据拖垮列表接口。

### 12.【中｜输入校验】项目导入绕过参数校验：非法数值返回 500，负需求、多个主基线被直接接受（已实测）

- **位置**：[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L405-L515) `import_project(payload: dict[str, Any])`。
- **现象**（实测）：
  - `customer_demand_per_day: "abc"` → `float()` 抛异常 → **500**；
  - 节点类型写错（`type: "bogus"`）→ `VsmGraph.model_validate` 在路由内抛 `ValidationError` → **500**（应为 400 并指出哪个节点）；
  - `customer_demand_per_day: -50` → **201 成功入库**，绕过了 `ProjectCreate` 的 `gt=0` 约束，之后节拍计算被 `max(demand, 1e-6)` 兜底成极大值；
  - 两个方案都标 `is_main: true` → **201**，返回 `[True, True]`，「主基线」语义失效，方案差异高亮的基准不确定。
- **整改**：为 `.vsmproj.json` 定义 Pydantic 模型（`ProjectBundleIn`），复用 `ProjectCreate` / `AlternativeCreate` / `ShiftCalendarCreate` 的字段约束；捕获 `ValidationError` 转 400 并返回字段路径；导入后强制只保留第一个 `is_main` 为真。

### 13.【高｜数据丢失】从 Excel 导入参数会直接覆盖画布上未保存的修改，且没有提示（源码推断）

- **位置**：前端 [useVsmStore.ts](file:///c:/AI/VSMTool/frontend/src/store/useVsmStore.ts) `importExcelFile`；后端 [routes.py](file:///c:/AI/VSMTool/backend/routes.py#L881-L898) `import_alternative_excel`。
- **问题**：后端以**数据库中已保存的图**为底稿合并 Excel 后立即写库；前端拿到结果直接替换 `nodes/edges` 并置 `dirty: false`。若用户在画布上有未保存的拖动、连线或参数修改，这些修改会被静默丢弃。对比之下 `runSimulation` 会先检查 `dirty`。
- **整改**：`importExcelFile` 开头若 `dirty` 为真，弹确认框「先保存当前修改再导入 / 放弃修改并导入 / 取消」；或改为前端把当前未保存的图一起提交给后端作为合并底稿。

### 14.【中｜数据错误】Excel 回导时把「0」当成空值，人数 0、可用率 0 等会被改成默认值（源码推断）

- **位置**：[excel_io.py](file:///c:/AI/VSMTool/backend/excel_io.py#L152-L161) `float(row[7] or 100)`、`int(float(row[6] or 1))` 等写法。
- **问题**：Python 中 `0 or 1` 结果为 `1`。自动化工位填「操作人数 0」回导后变成 1 人，总人数虚增；可用率、良率填 0 会被改成 100%。同时可用率、良率没有做 0–100 范围限制（引擎计算时才钳位，但入库数据仍是原值）。
- **整改**：用显式空值判断 `_num(v, default) = default if v is None or v == "" else float(v)`；入库前对百分比做 0–100 范围校验，越界行在返回结果中逐行报告（行号 + 原因），而不是静默修正。

### 15.【中｜功能缺口】Excel 只导出「生产工序」，组装工序、通过时间工序、FIFO 通道等无法通过 Excel 维护（源码推断）

- **位置**：[excel_io.py](file:///c:/AI/VSMTool/backend/excel_io.py#L75-L77) `if node.type != "process": continue`；库存表只含 `inventory / supermarket`。
- **问题**：VALVE-X200 案例中的合流工序 P3（`assembly_process`）不在「工序参数」表里；`lead_process` 的通过时间、`fifo_lane` 的容量、供应商与客户参数、外部占用 `foreignOrders`、BOM 倍率、班次日历、数据来源也都不能经 Excel 批量编辑。另外 `maxCapacity` 为 -1（不限）时导出 -1，回导被 `max(0, …)` 改为 0，含义从「不限」变为「0」，对超市节点会落到默认容量 400。
- **整改**：工序表纳入 `process / assembly_process / lead_process`，增加「节点类型、BOM 倍率、外部占用%、班次日历名称、数据来源」列；库存表纳入 `fifo_lane`；「不限容量」统一用空单元格表示。

### 16.【高｜仿真错误】设置「外部订单占用（按日占用%）」后，离散仿真产出暴跌约 12 倍，前置期超过仿真时长（已实测）

- **位置**：[sim_engine.py](file:///c:/AI/VSMTool/backend/sim_engine.py#L583-L593)（`time_share` 外部占用转换为外部工件流）与 [sim_engine.py](file:///c:/AI/VSMTool/backend/sim_engine.py#L1162-L1169)、[sim_engine.py](file:///c:/AI/VSMTool/backend/sim_engine.py#L1232-L1238)、[sim_engine.py](file:///c:/AI/VSMTool/backend/sim_engine.py#L1257)（取件与换型判定）。
- **现象**（VALVE-X200 校准案例，静态理论日产能 311.6 件）：
  - 原始案例仿真 20 天 × 5 次：日均产出 **49.3 件**，平均/P50/P95 前置期**均为 474.6 天**（仿真总共才 20 天，且三个分位数完全相同，说明统计样本极少）；
  - 仅删除三道工序的 `foreignOrders`，其余不变：日均产出 **601 件**、前置期 7.0 天；
  - 把 P3 改为普通工序、或去掉连线 BOM 倍率，结果不变——可确定原因是外部占用。
- **原因**：
  1. 有外部工件排队时，机台按「本产品 → 外部工件 → 本产品」交替取件（`take_foreign = not m.last_was_foreign`）；
  2. 加工外部工件后 `last_product_idx = -1`，下一个本产品工件因 `item.product_idx != -1` 被判为「切换品种」，触发一次**完整换型**（P1 为 24 分钟）；
  3. 于是几乎每做一个本产品就换型一次，机台 100% 忙碌但大部分时间在换型。静态计算按「扣除 10% 日工时」理解外部占用，两套口径相差一个数量级。
- **整改**：
  1. `time_share` 模式不应生成逐件外部工件，改为每班开始时插入一段连续的「外部占用」停机块（时长 = 日工时 × 占用%），与静态口径一致；
  2. `demand_ct` 模式保留外部工件，但外部工件与本产品之间的切换只按外部订单自己的 `changeoverTimeSec` 计，返回本产品时不再触发本产品批量换型；同时外部工件不计入 `units_since_co`；
  3. 增加回归测试：同一模型「占用 10%」时仿真日产能应约等于静态 `daily_capacity`（允许 ±10%）。

### 17.【中｜仿真口径】仿真日均产出可高于静态瓶颈产能与客户需求，疑似把期初库存出货计入产出（已实测，原因待确认）

- **现象**：SKU-A100 校准案例静态理论日产能 617 件、客户需求 600 件/天；仿真 20 天（预热 3 天）日均产出 **659.5 件**（关闭故障时 669.4 件），高于瓶颈产能与需求。激光打标 P3 利用率 100%、饥饿 0%。
- **推断**：案例期初带有 4,950 件在制与成品库存，「日均产出」可能统计的是客户端出货（含期初成品库存消耗），而非瓶颈稳态产出；预热期 3 天不足以消化 1,200 件成品库存（2 天需求）与上游 WIP。
- **整改**：在结果中分开展示「瓶颈工序日均完工」与「客户端日均出货」；服务水平与产能对比使用前者；在界面上提示「期初库存高于 N 天需求时，建议延长预热期至 ≥ 期初库存天数」。

### 18.【中｜性能体验】仿真在请求线程内同步执行，最大配置约 40 秒，无进度、无法取消（已实测）

- **位置**：[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L904-L942) `simulate_alternative`、[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L772-L836) `compare_project_simulations`。
- **现象**：VALVE-X200 案例 `sim_days=90, replications=30`（接口允许的上限）单次耗时 **38.5 秒**；多方案仿真对比按方案串行执行，3 个方案约 2 分钟。期间前端只能等待，没有进度条，也无法中止；`compare-simulations` 每次调用都会为每个方案新增一条仿真记录，记录只增不删。
- **整改**：仿真改为后台任务（`BackgroundTasks` 或线程池）+ 运行 ID 轮询进度（已完成重复次数 / 总次数）；支持取消；多次重复可用 `concurrent.futures.ProcessPoolExecutor` 并行；每个方案仿真记录保留最近 N 条并提供清理。

### 19.【高｜数据丢失】切换方案、关闭或刷新页面时，未保存修改直接丢失；不同入口对未保存修改的处理不一致（源码推断）

- **位置**：[useVsmStore.ts](file:///c:/AI/VSMTool/frontend/src/store/useVsmStore.ts#L459-L506) `selectAlternative`；顶栏方案切换菜单 [TopHeader.tsx](file:///c:/AI/VSMTool/frontend/src/components/shell/TopHeader.tsx)；全局无 `beforeunload` 监听（检索 `beforeunload` 无结果）。
- **问题**：当前对「有未保存修改」的处理有四种做法，彼此不一致：

  | 入口 | 现行处理 |
  | :--- | :--- |
  | 顶栏切换方案 | **直接丢弃**，无提示 |
  | 关闭/刷新浏览器标签 | **直接丢弃**，无提示 |
  | Excel 导入（第 13 条） | **直接覆盖**，无提示 |
  | 项目管理器切换项目、导入示例 | 弹确认框 |
  | 派生方案、多方案对比、仿真、韧性分析 | **静默自动保存**后继续 |

  「静默自动保存」也有风险：用户只是想试算一下，却把试验性修改写进了主基线。
- **整改**：统一为一个「离开当前方案前」守卫函数：有未保存修改时弹出三选一（保存并继续 / 放弃修改 / 取消），所有切换入口都调用它；增加 `window.onbeforeunload` 提示；需要最新数据的分析功能（对比、仿真）改为提示「将基于已保存版本计算，是否先保存？」而非静默保存。

### 20.【中｜交互缺陷】参数修改与节点拖动不进入撤销历史，撤销结构操作时会连带回退之后的参数修改（源码推断）

- **位置**：[useVsmStore.ts](file:///c:/AI/VSMTool/frontend/src/store/useVsmStore.ts#L1031-L1051) `updateNodeData` / `updateEdgeData` 不调用 `pushHistory`；[VsmCanvas.tsx](file:///c:/AI/VSMTool/frontend/src/components/VsmCanvas.tsx) 无 `onNodeDragStart` 记录历史。
- **问题**：历史快照只在连线、删除、插入、自动布局等结构操作前记录。举例：先连一条线（记录快照 S0）→ 把某工序 CT 从 60 改成 80 → 按 Ctrl+Z：画布恢复到 S0，连线被撤销的同时 **CT 也悄悄变回 60**。用户以为只撤销了连线。拖动节点也无法撤销。
- **整改**：
  1. 参数编辑在输入框失焦或防抖 500 ms 后记录一次快照（同一字段连续输入合并为一步）；
  2. `onNodeDragStart` 记录一次快照；
  3. 撤销/重做 Toast 写明撤销的是什么操作（快照附带操作描述）。

### 21.【高｜参数透明度】属性栏中大量可编辑字段没有参与任何计算，用户改了也不影响结果（已实测：源码全文检索）

- **检索方法**：在 `backend/*.py`（排除示例数据 `seed.py`）中检索各字段名，零命中即说明静态 KPI、离散仿真、韧性分析都不读取该字段。
- **零命中字段**：

  | 节点 | 字段（界面名称） | 用户预期作用 |
  | :--- | :--- | :--- |
  | 工序 | `availabilityBasis`（可用率基准） | 可用率按加工时间还是按日历时间折算 |
  | 工序 | `transferQuantity`（转移批量） | 影响下游等待与在制品、仿真中按批转移 |
  | 供应商 | `restockingTimeSec`（补货时间）、`reliabilityPct`（准交率）、`packagingSize`（包装批量） | 补货前置期、供应波动 |
  | 客户 | `packSize`（包装批量）、`shiftCount`（班次数） | 出货批量、客户节拍 |
  | 外部/内部运输 | `wayBackTimeMin`（回程时间）、`numberOfTransporters`（车辆数）、`vehicleCapacity`（载具容量）、`useLoadingTimeout`（装载超时）、`minCarriersForDeparture`（发车最少载具数） | 运输能力与等待 |

  另外供应商「准交率」在韧性分析中也未使用。
- **业务影响**：这些字段与 SimVSM 对标而加入，界面上与有效字段并列显示，用户会以为改了「准交率」「转移批量」就改变了分析结果，实际没有任何作用，属于误导。
- **整改**（二选一，逐字段决定）：
  1. **接入计算**：转移批量接入仿真按批转移与静态在制品估算；供应商补货时间 + 送货周期接入原料库存等待与仿真补货；准交率接入仿真与韧性分析的到货延迟；运输车辆数/容量/回程接入仿真运输节点；
  2. **暂未接入的字段**在界面上置灰并标注「仅记录，暂不参与计算」，避免误导。
  并在数据字典中为每个字段注明「参与静态 / 仿真 / 韧性计算」三列。

### 22.【中｜界面与计算不一致】组装工序缺省 BOM 倍率：后端按 2.0 计算，属性栏显示 1（源码推断）

- **位置**：[kpi_engine.py](file:///c:/AI/VSMTool/backend/kpi_engine.py) `_compute_bom_multipliers` 对 `assembly_process` 缺省取 `bomMultiplier = 2.0`；[InspectorPanel.tsx](file:///c:/AI/VSMTool/frontend/src/components/InspectorPanel.tsx#L529-L535) 显示 `d.bomMultiplier ?? 1`。
- **问题**：通过画布新建的组装工序带默认值 2，不受影响；但从 JSON/Excel 导入、或旧数据中没有该字段的组装工序，界面显示 1，计算却按 2 放大上游需求，用户无法从界面看出原因。另外现在同一概念有两处入口：节点级「BOM 上游消耗倍率」（对所有上游统一生效）与连线级「支线 BOM 倍率」（为 VALVE-X200 合流案例新增，优先级更高），两者同时填写时以连线为准，界面没有说明。
- **整改**：前后端缺省值统一（建议都为 1.0，组装工序在新建时显式写入 2）；节点级字段旁提示「如各支线消耗不同，请在入线连线上分别设置；连线设置优先」；连线上已设置倍率时，节点级字段显示为「已被连线覆盖」。

### 23.【低｜维护】UI 改版第 ① 期后遗留旧样式，界面处于新旧并存的过渡状态（已实测：检索）

- **现象**：
  - `styles.css` 中旧外壳样式 `.topbar`（5 处）、`.top-btn`、`.kpi-strip`、`.kpi-pill`（11 处）、`.toast-banner`、`.warnings-popover`、`.brand-tag`、`.kpi-cards` 已无任何组件引用；`.tab-btn` 仍被 [ComparePanel.tsx](file:///c:/AI/VSMTool/frontend/src/components/ComparePanel.tsx#L158-L165) 使用，需保留或迁移。
  - 画布左侧仍是旧的停靠式元素库 `.palette-rail`，与新的 56 px 导航栏并列形成两列；节点卡片、属性栏、时间梯仍为旧样式（属第 ②、③ 期范围）。
  - `styles.css` 约 4,400 行，大量写死色值（如 `#1d4ed8`、`#334155`），尚未改用设计令牌。
- **整改**：第 ② 期开始时删除上述无引用样式；第 ③ 期结束时按组件拆分 `styles.css` 并替换写死色值，用检索确认旧色值清零。

### 24.【中｜性能】前端打包为单个 3.27 MB 脚本（gzip 后约 1.0 MB），首屏需一次性加载全部模块（已实测）

- **现象**：`npm run build` 输出 `index-*.js 3,267.95 kB │ gzip: 1,024.36 kB`，Vite 提示单块超过 500 kB。ECharts、elkjs、仿真/韧性/信息流等非首屏模块都打在一起。
- **影响**：本地离线运行时影响有限（约 1 秒级解析），但在配置较低的车间电脑上首屏白屏时间明显；每次小改动都会让整个包缓存失效。
- **整改**：对 `YamazumiChart`、`SimulationPanel`、`ResiliencePanel`、`InfoFlowPanel`、`ComparePanel` 用 `React.lazy` 按模块懒加载；`elkjs` 在点击「自动布局」时动态 `import()`；`vite.config` 中把 `echarts`、`@xyflow/react` 拆为独立 vendor 块。

### 25.【中｜数据丢失】「派生方案」不复制 VSM 4.0 信息流图，派生后手工维护的信息流内容需要重做（源码推断）

- **位置**：[routes.py](file:///c:/AI/VSMTool/backend/routes.py#L681-L702) `clone_alternative` 只复制 `graph_json`；对比 [routes.py](file:///c:/AI/VSMTool/backend/routes.py#L331-L341) `duplicate_project` 会复制 `InformationFlowModel`。
- **问题**：信息流图中的存储介质泳道、信息用途、属性连线、记录频次等是用户手工维护的。派生方案后打开信息流页，`get_vsm4_diagram` 发现没有记录，会按画布重新生成一份默认信息流图，原方案的手工内容全部丢失。做「现状 → 改善」对比时，这正是最需要保留的内容。
- **整改**：`clone_alternative` 中同步复制源方案的 `InformationFlowModel`（`model_json`、`digital_score`），与复制项目的行为保持一致；补一条测试。

### 26.【低｜维护】存在未使用的数据表与「读接口写数据库」的副作用（源码推断）

- **未使用表**：[models.py](file:///c:/AI/VSMTool/backend/models.py#L132) `InformationFlow` 表（及 `Alternative.information_flows` 关系）在全部后端代码中无读写，已被 `InformationFlowModel` 取代。
- **读接口写库**：`GET /api/projects`、`GET /api/projects/{id}/shift-calendars` 在项目没有班次日历时会写入默认日历；`GET /api/alternatives/{id}/vsm4` 首次访问会写入信息流记录。GET 请求产生写操作，会在只读查看、并发刷新时引入意外写入。
- **数据库演进**：`init_db` 只调用 `create_all`，后续若给已有表加字段，旧的 `output/vsmtool.db` 不会自动加列，启动后读取新字段直接报错。
- **整改**：删除 `InformationFlow` 表定义；默认日历改为在创建/导入项目时写入，GET 只读；引入轻量迁移（在 `init_db` 中按 `PRAGMA table_info` 检查并 `ALTER TABLE ADD COLUMN`，或采用 Alembic）。

### 27.【中｜口径透明度】韧性评分与缺货损失使用未说明的经验系数，结论难以解释和复算（源码推断）

- **位置**：[resilience_engine.py](file:///c:/AI/VSMTool/backend/resilience_engine.py#L67-L110) `_evaluate_disruption_against_baseline`。
- **问题**：
  1. 损失件数：产出低于基线时按差额计；产出未下降但有缺货时只计 `缺货 × 0.25`（系数 0.25 无依据说明），同一天的缺货与减产被区别对待；
  2. 综合韧性分 = `0.50 × (100 − 服务水平降幅 × 2.2) + 0.35 × 产出保持率 + 0.15 × (100 − 恢复天数 × 6)`，权重与 2.2、6.0 系数均为硬编码，界面与文档未披露；风险等级阈值 80 / 55 同样如此；
  3. 「受影响」判定阈值为产出低于基线 94% 或缺货大于日需求 2%，也未披露；
  4. 韧性分析复用离散仿真内核，第 16 条外部占用缺陷会同样影响韧性结论。
- **业务影响**：评审时无法回答「为什么这个方案 72 分、那个 68 分」；不同客户的服务水平与恢复速度重要性不同，固定权重未必适用。
- **整改**：把系数与阈值集中为配置项（带默认值和中文说明），在结果页以「评分构成」表格展示三项得分与权重；损失件数统一口径为「Σ max(基线出货 − 受扰出货, 0) + 新增缺货」，去掉 0.25 系数或给出依据；在数据字典中补充 TTS / TTR 的定义与计算方法。

### 28.【高｜工程管理】项目目录不是 Git 仓库，没有版本控制（已实测）

- **现象**：在 `c:\AI\VSMTool` 执行 `git status` 返回 `fatal: not a git repository`；目录中虽有 `.gitignore`，但从未初始化仓库。
- **影响**：近期 UI 改版、计算口径修改（连线 BOM 倍率、产线平衡率改为负荷口径）等改动无法回看差异、无法回退；一旦改坏只能手工恢复。`GEMINI.md` 中「项目技能可提交 Git 与团队共享」的约定也无法落实。
- **整改**：立即 `git init` 并做一次基线提交（确认 `.gitignore` 已排除 `output/`、`frontend/node_modules/`、`frontend/dist/`、`.pytest_cache/`、`.ruff_cache/`）；此后每完成一期改造提交一次。

### 29.【中｜测试缺口】现有 32 项测试未覆盖本次发现的大部分缺陷，前端无任何自动化测试与代码检查（已实测）

- **现象**：
  - 后端 32 项测试全部通过，但第 1、2、4、5、11、12、14、16 条缺陷均能在测试全绿的情况下复现，说明对应场景没有测试；
  - 外部占用相关测试（`test_multiproduct_branch_simulation_overflow_foreign_and_api`）只检查仿真能运行、字段存在，没有把仿真产能与静态产能做量级比对，因此第 16 条没有被发现；
  - 前端 `package.json` 只有 `dev / build / preview` 脚本，没有 ESLint、没有单元测试（如 Vitest），`tsc` 类型检查是唯一保障。
- **整改**：
  1. 为每条已修复缺陷补回归测试（路径穿越、CORS、坏数据导入、Excel 0 值、并行设备 VA、良率传导、外部占用仿真产能）；
  2. 增加「静态 vs 仿真」一致性测试：无故障、CT 无波动时，仿真瓶颈日产能应接近静态 `daily_capacity`（±10%）；
  3. 前端引入 ESLint（`react-hooks` 规则）与 Vitest，至少覆盖 store 中的未保存修改守卫、撤销历史与 `toGraphDto / fromGraphDto` 往返。

### 30.【低｜文档】数据字典与项目规则未同步最新口径（已实测：检索）

- **现象**：
  - [data-dictionary.md](file:///c:/AI/VSMTool/docs/data-dictionary.md#L62) 未记载连线级 `bomMultiplier`、未说明节点级与连线级倍率的优先关系，未说明产线平衡率已改为按负荷率计算；
  - 数据字典把 `transferQuantity`、`availabilityBasis` 等字段与有效字段并列列出，未标注「暂不参与计算」（见第 21 条）；
  - `GEMINI.md` 写「零新增 Python 依赖」，实际依赖 numpy（第 3 条）；前端已新增 7 个 Radix UI 包，项目规则中的技术栈描述未更新；
  - 健康检查接口仍返回 `"phase": "3"`，版本号停留在 0.1.0。
- **整改**：按第 21 条结论为字段补「静态 / 仿真 / 韧性」参与标记；更新 `GEMINI.md` 技术栈与依赖说明；每期改造完成后同步数据字典的计算口径章节。

### 31.【中｜错误提示】接口报错时把原始 JSON 直接显示给用户，校验错误难以看懂（源码推断）

- **位置**：[client.ts](file:///c:/AI/VSMTool/frontend/src/api/client.ts#L24-L40) `request` 中 `throw new Error(text || ...)`；`importExcel` 同理。
- **问题**：
  1. 后端业务错误返回 `{"detail":"项目至少需要保留一个方案"}`，前端 Toast 显示整段 JSON 原文；参数校验失败（422）时 `detail` 是包含 `loc / msg / type` 的英文数组，用户看到一长串英文；
  2. 画布编辑时每次 KPI 重算失败都会推送一条错误 Toast，连续输入时可能刷屏；
  3. `request` 中 `headers` 合并后又被 `...init` 覆盖：调用方一旦传入自定义 `headers`，`Content-Type: application/json` 会丢失。
- **整改**：统一错误解析函数——解析 JSON，取 `detail` 字符串；若为数组，按字段路径映射成中文（如「第 3 个节点 · 类型无效」）；KPI 重算错误改为在 KPI 卡上显示「计算失败」状态，同类错误 10 秒内只提示一次；`fetch` 参数改为 `{ ...init, headers: { 'Content-Type': ..., ...init?.headers } }`。

---

## 整改优先级汇总

**结论导读**：31 条问题中，最需要先处理的是三类——会让本机文件与项目数据暴露给外部网页的安全问题（1、2）、会让分析结论出错的计算与仿真问题（4、5、16、21），以及会静默丢失用户修改的问题（13、19）。前者影响信任边界，后两类直接影响业务判断。

### 第一批：立即修复（安全、结论正确性、数据丢失）— 已于 2026-12-15 完成整改

| 序号 | 问题 | 严重度 | 整改状态 | 验证 |
| :--- | :--- | :--- | :--- | :--- |
| 28 | 初始化 Git 仓库并做基线提交（先做，便于后续回退） | 高 | **已完成**（基线 commit） | 已实测 |
| 1 | 静态托管路径穿越 | 高 | **已修复**（`backend/app.py`） | 已实测 |
| 2 | CORS 全开放 | 高 | **已修复**（默认关闭，支持环境变量白名单） | 已实测 |
| 11 | 坏数据导入导致项目列表永久 500 | 高 | **已修复**（`routes.py` 事务回滚与容错解析） | 已实测 |
| 16 | 外部占用使仿真产出暴跌 12 倍 | 高 | **已修复**（`sim_engine.py` 外单不再重置换型） | 已实测 |
| 4 | 并行设备低估增值时间 | 高 | **已修复**（`kpi_engine.py` VA 按单件 CT） | 已实测 |
| 5 | 良率损失不向上游传导 | 高 | **已修复**（`kpi_engine.py` 上游倍率除以下游良率） | 已实测 |
| 19 | 切换方案/关闭页面丢失未保存修改 | 高 | **已修复**（统一三选一守卫弹窗 + `beforeunload`） | 编译通过（未在真实浏览器实测） |
| 13 | Excel 导入覆盖未保存修改 | 高 | **已修复**（`importExcelFile` 接入未保存守卫） | 编译通过（未在真实浏览器实测） |
| 21 | 大量字段不参与计算却可编辑 | 高 | **已标注**（属性栏 14 项字段置灰并加「仅记录」徽章） | 编译通过（未在真实浏览器实测） |

### 第二批：近期修复（功能缺陷与一致性）— 已于 2026-12-15 完成整改

| 序号 | 问题 | 严重度 | 整改状态 | 验证 |
| :--- | :--- | :--- | :--- | :--- |
| 3 | numpy 未声明依赖 | 中 | **已修复**（`sim_engine.py` 改为纯 Python 实现并移除 numpy 依赖） | 已实测 |
| 12 | 项目导入绕过参数校验 | 中 | **已修复**（第一批一并修复） | 已实测 |
| 14 | Excel 回导把 0 当空值 | 中 | **已修复**（`excel_io.py` 显式空值判断并校验百分比越界） | 已实测 |
| 15 | Excel 只覆盖普通工序 | 中 | **已修复**（扩展导出组装/通过时间/FIFO 与空容量 `-1` 语义） | 已实测 |
| 9 | 删除日历/产品后引用悬空 | 中 | **已修复**（删除前 409 检查与 `?cascade=true` 级联清理 + 校验警告） | 已实测 |
| 10 | 日需求三处来源不统一 | 中 | **已修复**（一致性校验警告 + 单方案导入自动汇总客户节点需求） | 已实测 |
| 6 | 超节拍警告文案误导 | 中 | **已修复**（区分客户节拍与经 BOM/良率放大的节点节拍） | 已实测 |
| 7 | 紧耦合检测按拓扑相邻误判 | 中 | **已修复**（改按真实物料流直连工序边判断） | 已实测 |
| 22 | 组装工序 BOM 缺省值前后端不一致 | 中 | **已修复**（前端默认值统一为 2，且提示上游入线倍率覆盖） | 编译通过（未在真实浏览器实测） |
| 25 | 派生方案不复制信息流图 | 中 | **已修复**（`clone_alternative` 复制源方案 `InformationFlowModel`） | 已实测 |
| 20 | 参数修改不进撤销历史 | 中 | **已修复**（属性修改 600ms 合并入栈 + 拖动入栈 + 操作名提示） | 编译通过（未在真实浏览器实测） |
| 17 | 仿真产出高于瓶颈产能 | 中 | **已修复**（区分瓶颈产出与客户交付，新增期初库存高于预热期提示） | 已实测 |
| 31 | 错误提示显示原始 JSON | 中 | **已修复**（`ApiError` + 中文校验解析 + KPI 错报 10s 节流） | 编译通过（未在真实浏览器实测） |

### 第三批：结合 UI 改版与工程化处理 — 已于 2026-12-15 完成整改

| 序号 | 问题 | 严重度 | 整改状态 | 验证 |
| :--- | :--- | :--- | :--- | :--- |
| 8 | 班次日历不支持跨零点与重叠校验 | 中 | **已修复**（`routes.py` / `schemas.py` / `ResourceSettingsModal.tsx` 支持跨零点夜班、重叠与休息时长校验） | 已实测 |
| 18 | 仿真同步阻塞、无进度 | 中 | **已修复**（`routes.py` / `sim_engine.py` / 前端轮询接入 `/simulate/async` 进度条、取消任务及 20 条上限裁剪） | 已实测 |
| 24 | 前端单包 3.27 MB | 中 | **已修复**（`App.tsx` 面板懒加载、`layout.ts` `elkjs` 按需加载、`vite.config.ts` vendor 拆包） | 构建已实测 |
| 27 | 韧性评分系数不透明 | 中 | **已修复**（`resilience_engine.py` 常量与 `score_breakdown` 明细，统一失产口径去掉 0.25 系数并在面板表格展示） | 已实测 |
| 29 | 测试缺口与前端无检查 | 中 | **已修复**（补充 `test_batch3_fixes.py` 回归与静态-仿真一致性测试，前端增加 `npm run typecheck`） | 已实测 |
| 23 | 旧样式残留 | 低 | **已修复**（清理 `styles.css` 废弃旧壳选择器，保留仍使用的 `.tab-btn`） | 构建已实测 |
| 26 | 未用数据表、GET 写库、无迁移 | 低 | **已修复**（移除 `InformationFlow`，所有 `GET` 只读，`db.py` 增加幂等增量迁移钩子） | 已实测 |
| 30 | 文档未同步 | 低 | **已修复**（同步 `GEMINI.md`、`docs/data-dictionary.md`、版本 `0.3.0` 与 `/api/health`） | 已实测 |

### 检查范围说明

- **已覆盖**：后端全部接口路由、KPI 引擎主流程与诊断规则、Excel 导入导出、项目导入导出、班次日历、韧性评分；仿真引擎的外部占用与换型判定路径；前端状态管理（保存、切换、撤销、KPI 重算）、属性栏数值输入、接口客户端、第 ① 期新外壳；工程配置、依赖、测试清单、数据字典。
- **未深入**：仿真引擎其余约 1,500 行逻辑（故障、返工、看板拉动、共享工人池）仅抽查；信息流图（VSM 4.0）前端交互与评分算法、山积图与对比页面的展示正确性未逐项核对；未在真实浏览器中做界面走查。
- **复现命令**：文中「已实测」条目均以临时 SQLite 数据库运行，未改动 `output/vsmtool.db`。

---

## 新增待修复缺陷记录（2026-12-28）

### 32. 客户节点绑定班次日历后，顶层客户节拍 TT 仍使用方案默认工时

- **严重度**：中（影响用户对节拍与负荷的直观判断）
- **状态**：已修复（Batch D3，2026-12-28，待复审）
- **修复说明**：
  - `backend/kpi_engine.py` 新增 `_resolve_customer_takt_avail_sec`：客户节点绑定有效 `shiftCalendarId` 时，顶层 `takt_time_sec` 改用该班次日历的日有效工时（本例 `55,200 ÷ 920 = 60.0` 秒/件）；多个客户节点绑定不同日历时按各节点 `dailyDemand` 加权平均（权重全为 0 时取最小值，即最严口径）并追加 `takt_basis_customer_calendar_mixed` 警告；未绑定或日历 ID 不存在时完全回退方案默认工时（口径 `alternative_default`，既有 golden 断言零影响）。
  - `VsmKpiOut` 新增 `takt_available_sec_per_day`（顶层节拍实际采用的日有效工时）与 `takt_basis`（来源标识）；客户日历口径与方案默认工时不一致时追加 `takt_basis_customer_calendar` 警告。
  - 只改顶层 `takt_time_sec`：未绑定日历的节点节拍回退、需求传递、产能计算与 `available_time_sec_per_day` 输出仍用方案级工时；离散仿真的客户到达节拍（`backend/sim_engine.py`）仍按方案级工时，属已知边界，本轮未改。
  - 前端 `KpiFloatingBar` 的 TT 卡片改为显示实际采用的日有效工时并标注来源（客户节点日历 / 方案默认），悬停提示完整口径。
  - 回归测试 3 条（绑定 → `60.0`；未绑定 / 日历不存在 → 回退 `31.30`；多客户不同日历 → 加权 + 警告）。
- **发现场景**：「阿克米公司价值流」项目 → 现状图方案中，客户节点「国家大道装配厂」与全部 5 道工序均已绑定「双班制（16h · 5天/周）」（净可用 `55,200` 秒/天），日需求 `920` 件/天；但方案本身 `available_time_sec_per_day` 仍为默认值 `28,800` 秒/天。
- **实际行为**：后端 `calculate_vsm_kpis`（`backend/kpi_engine.py`）计算顶层客户节拍 `takt_time_sec` 时直接使用了方案默认值 `28,800 ÷ 920 = 31.30` 秒/件，未读取客户节点绑定的 `shiftCalendarId`（而各工序 `node_takt_time_sec` 已正确读取各自日历得出 `60.0` 秒/件），导致顶层 TT 与工序节点节拍不一致。
- **期望行为**：当客户节点绑定了有效 `shiftCalendarId` 时，全局客户节拍 `takt_time_sec` 优先使用该班次日历的日有效工时（本例应为 `55,200 ÷ 920 = 60.0` 秒/件）；未绑定时回退至方案默认 `available_time_sec_per_day`。
- **临时绕过**：手动将方案默认日有效工时改为 `55,200` 秒。

### 33. 工序检查器良率/报废率输入限制与后端校验口径未同步

- **严重度**：低（仅影响极端退化测试录入）
- **状态**：已修复（Batch D1，2026-12-28，待复审）
- **修复说明**：`ProcessInspector.tsx` 三处钳位统一放开到 `0`–`100`（良率 `min={1}` → `min={0}`、报废率 / 返工率上限由 `95` 改为 `100`），与后端静态（`kpi_engine.py`）与仿真（`sim_engine.py`）口径一致；`uptimePct` 的 `min={1}` 与后端一致，保持不变。
- **位置**：`frontend/src/components/inspector/ProcessInspector.tsx`（约 L251–L320）
- **说明**：Batch A 后端已放开良率 `0%` 与报废率 `100%`，但前端输入框仍限制 `yieldPct` `min={1}`、`scrapRatePct` / `reworkRatePct` 上限 `95%`，建议后续统一放开至 `0`–`100`。

### 34. 修改项目默认工时不会同步至已有方案，且无提示

- **严重度**：中（导致改完参数后画布 TT 看似“没反应”）
- **状态**：已修复（Batch D3，2026-12-28，待复审）
- **修复说明**：
  - `ProjectUpdate` 新增 `sync_alternatives: bool = False`；`PUT /projects/{project_id}` 在为 `true` 且本次提供了 `available_time_sec_per_day` 时，把该项目下所有方案的日有效工时一并更新（只同步工时，不动各方案的 `customer_demand_per_day`，避免破坏客户节点需求汇总口径）。
  - 前端项目编辑弹窗新增勾选项「同时更新该项目下已有 N 个方案的日有效工时」（默认不勾选）与优先级提示；保存后 Toast 说明同步范围；勾选后若当前打开方案的工时发生变化，自动刷新该方案并重算 KPI。
  - 属性栏方案级「日有效工时」下方在方案级与项目默认不一致时提示「当前生效的是方案级工时；项目默认工时仅用于新建方案」，并与 #32 一并讲清优先级：客户节点班次日历 > 方案级 > 项目默认。
  - 回归测试 2 条（默认不同步；`sync_alternatives=true` 同步工时且需求不变、重新读取已落库）。
- **发现场景**：「阿克米公司价值流」项目中修改项目级 `available_time_sec_per_day`（`28,800` → `56,520` 秒），但已有方案 `现状图（As-Is）` 的 `available_time_sec_per_day` 仍保持 `28,800` 秒，导致顶层 TT 依然按 `28,800 ÷ 920 = 31.30` 秒计算。
- **建议修复**：修改项目默认工时时提供「同时更新该项目下已有方案」勾选项，或在界面上明确提示当前生效的是方案级工时。

### 35. 产品族管理缺少编辑功能

- **严重度**：中（功能缺口）
- **状态**：已修复（Batch D5，2026-12-28，待复审）
- **修复说明**：
  - 后端新增 `PUT /products/{product_id}`（`ProductUpdate`，未提供的字段保持不变）：日需求量与混线占比不涉及引用，直接更新；名称 / SKU 变更会影响节点引用，默认与删除一致返回 **409** 并列出引用节点，显式 `cascade=true` 才同步迁移三处引用——节点 `productName` 文本中的产品名 token、`productEntries[].productName`、`setupMatrix` 的行键与列键（按旧名称与旧 SKU 两种别名匹配）。
  - 迁移前先做冲突检查：迁移后同一节点内若出现重复产品键（token、明细或矩阵行列键冲突），即便 `cascade=true` 也返回 409 并提示先清理或换名，避免静默丢数据；纯空白名称返回 400。
  - **删除语义不变**：`delete_product` 仍不清理 `setupMatrix`。
  - 前端：`ResourceSettingsModal` 产品族卡片补「编辑」按钮与内联编辑卡（与班次日历编辑体验对齐，含保存 / 取消）；store 新增 `updateProduct`，遇 409 弹确认框，确认后带 `cascade=true` 重试并刷新当前方案（画布有未保存改动时不重载，只触发重算）。
  - 测试：`tests/test_remediation_audit1227.py` 追加 Batch D5 段 6 条（非名称字段更新、引用改名 409、cascade 迁移三处引用并落库、键冲突 409、未引用改名、404 / 422 / 400 校验）；E2E 新增 `frontend/e2e/product-edit.spec.ts` 1 条（新建 → 编辑改名与日需求 → 保存 → 清理）。
  - **复审拍板追加（2026-12-28）**：
    - 同一项目内**产品名唯一**：创建重名返回 409（`POST /projects/{project_id}/products`），改名撞名返回 409 且 `cascade=true` 也不能绕过；创建时纯空白名称返回 400（与 PUT 口径一致）。该校验排在「键冲突 409」之后执行，既有断言与报错文案不变。
    - 前端只对「仍被节点引用」的 409 弹同步迁移确认框，重名 / 键冲突 409 直接报错，避免误导性 cascade 重试。
    - 测试追加：pytest 2 条（重名创建与改名撞名、空白名称 400）；E2E 新增 `frontend/e2e/product-rename-cascade.spec.ts` 1 条（被节点引用 → 改名 → 409 确认框 → cascade 迁移 → 节点「加工产品」已更新 → 清理）。
- **位置**：`frontend/src/components/ResourceSettingsModal.tsx`（「产品族与混线占比」分页）、`frontend/src/store/useVsmStore.ts`、`frontend/src/api/client.ts`、`backend/routes.py`（`update_product` / `_plan_product_ref_migration` / `_apply_product_ref_patches`）、`backend/schemas.py`（`ProductUpdate`）
- **说明**：当前现有产品族卡片右侧只有删除图标，无法直接修改名称、SKU、日需求量与混线权重（只能删了重建，易导致节点引用悬空）。需补齐编辑按钮、编辑表单与后端更新接口（并与班次日历编辑体验对齐）。

### 36. 时间单位缺少「天 / 小时 / 分钟 / 秒」可选与自动换算

- **严重度**：中（易用性与体验需求）
- **状态**：部分修复（阶段 1–2：全部秒族录入字段，2026-12-28，待复审）
- **修复说明（阶段 1）**：
  - 新增 `frontend/src/utils/timeUnits.ts`：秒 / 分钟 / 小时 / 天 互转（1 分钟 = 60 秒、1 小时 = 3600 秒、1 天 = 24 小时 = 86400 秒，按自然日折算，与每日有效工时无关）；单位偏好按字段存本地 `localStorage`（键 `vsmtool:time-unit:<字段>`），不落库、不随项目导出。
  - `InspectorFields.tsx` 新增 `TimeNumField`（数值输入 + 单位下拉）：**存储口径不变**，写回图谱与后端的始终是秒；仅切换单位不写值，失焦时按存储值重算展示，不把四舍五入后的显示值写回；默认单位为秒时标签与原 `NumField` 完全一致（如「周期 CT (秒)」），既有选择器与断言不受影响。
  - `ProcessInspector` 的 5 个工序侧秒族字段接入：周期 CT（`cycleTimeSec`）、换型时间 CO（`changeoverTimeSec`）、MTTR（`mttrSec`）、最小 / 最大返工时间（`minReworkSec` / `maxReworkSec`）；`styles.css` 补 `.time-field` 布局。**后端零改动**、无新增依赖。
  - E2E 新增 `frontend/e2e/time-unit.spec.ts` 1 条：独立空白项目内建工序 → 切分钟录入 1.5 → 保存 → 切回秒显示 90（证明存储仍为秒）→ 刷新后单位偏好仍在且按分钟展示 → 清理项目。
- **修复说明（阶段 2，2026-12-28）**：把单位选择器覆盖到其余**秒族**录入入口，口径与阶段 1 完全一致（存储始终为秒、偏好只存本地）。
  - 其他节点类型：库存 / 缓冲与拉动超市的 `delayTimeSec`（存储前延期时间）、拉动超市 `stockCheckIntervalSec`（检查间隔）、供应商 `restockingTimeSec`（补货时间，保留「仅记录」标记）、均衡箱 `pitchSec`（节拍间隔 Pitch）。`TimeNumField` 补 `recordOnly` 支持。
  - 换型矩阵（`SetupMatrixModal`）：工具栏新增**矩阵级**单位下拉（偏好键 `setupMatrix`），单元格与「批量填充非对角值」按所选单位录入与展示，对角线零值同步显示单位；保存写回仍为秒。
  - 工序「多产品明细」CT（`ProductEntriesEditor` 工序模式）：表头新增单位下拉（偏好键 `productEntries.cycleTimeSec`），行内 CT 与单位标签随之换算。
  - 外协订单 CT（`ForeignOrdersEditor` 的「按日需 + CT」模式）：表头新增单位下拉（偏好键 `foreignOrders.cycleTimeSec`，仅在该模式下出现），标签与录入随单位换算。
  - E2E `frontend/e2e/time-unit.spec.ts` 追加 1 条：库存延期时间（2 分钟 → 120 秒）、均衡箱 Pitch（1 分钟 → 60 秒）、换型矩阵（1.5 分钟 → 90 秒，重开矩阵切回秒核对）、多产品明细 CT 与外协订单 CT（1.5 分钟 → 90 秒）。
- **不纳入 / 另立项（复审拍板，2026-12-28）**：
  - 现场秒表样本（`fieldCtSamplesSec`）**不纳入**：语义即「秒表实测秒值」，是净加工波动 CV₀ 的原始样本，单位切换无业务价值，且易被误读为样本会被换算。
  - **非秒族**时间字段**另立项**：`leadTimeMin`、运输 / 回程 / 装载超时分钟、`leadTimeThresholdHours`、`dispositionIntervalHours`、`transitDays` 的存储口径本就不是秒，加选择器等于改口径（涉及后端、既有数据、仿真口径与 golden 断言），需先出「存储口径迁移」方案。
  - 节点卡片与计算结果区的**只读展示口径暂不做**：若跟随字段级偏好，KPI 卡、诊断与时间梯会出现混合单位、易误读；确有需要时按「全局单一显示单位」单独立项。
- **说明**：当前应用各处时间输入/展示单位不统一（如换型 CO 用秒、工时用小时/秒、前置期用天）。建议提供时间单位选择器，允许用户在 **天 / 小时 / 分钟 / 秒** 之间自由选择录入与展示，系统底层统一自动换算为基准单位（秒/天）参与计算。

### 37. 多方案对比页点击「切换编辑」后未自动跳回画布且无提示

- **严重度**：低（交互体验缺陷）
- **状态**：已修复（Batch D1，2026-12-28，待复审）
- **修复说明**：`ComparePanel` 新增 `handleSwitchEdit`（`await selectAlternative` 成功后 `pushToast`「已切换到方案「X」，已返回价值流画布」并调用 `onSwitchedToCanvas`；切换失败保留错误提示、不跳转），`App.tsx` 传入 `() => setActiveTab('canvas')`；静态表与仿真表两处按钮均已切换；新增 E2E `frontend/e2e/compare.spec.ts` 1 条。
- **位置**：`frontend/src/components/ComparePanel.tsx`（L390、L518）
- **说明**：按钮仅调用 `selectAlternative(item.alternative_id)` 切换后台激活方案，未跳转回「价值流画布」标签页也无 Toast 提示，用户点击后直观上像没反应。建议切换成功后自动跳转至画布并弹出简短提示。

### 38. SPA 兜底路由的路径穿越拦截在 POSIX 与 Windows 口径不一致（云端迁移发现）

- **严重度**：低（无文件泄露，但安全断言口径跨平台不一致）
- **状态**：已修复（平台差异整改，2026-12-28，待复审）
- **发现场景**：任务迁移到云主机（Ubuntu 22.04）后全量回归，`tests/test_batch1_fixes.py::test_spa_path_traversal_blocked_and_no_open_cors` 失败：`/..%5c..%5cpyproject.toml` 在 Linux 返回 `200`（本地 Windows 返回 `404`）。
- **根因**：`backend/app.py` 的 SPA 兜底只靠 `resolve()` + `is_relative_to(root)` 拦截越界。Windows 把反斜杠当路径分隔符 → 越界 → 404；POSIX 不当分隔符 → 视为不存在的相对路径 → 落到兜底返回 `index.html`（200，响应体为 `index.html`，**不含** `pyproject.toml` 内容，无泄露）。
- **修复说明**：兜底在 `resolve()` 之前按最严口径统一拦截——路径含反斜杠或含 `..` 段一律 `404`，不再落 SPA 兜底；正常 SPA 路由（`/`、`/flow-diagnostics` 等）行为不变。新增独立回归 `tests/test_spa_traversal_cross_platform.py`（6 条穿越路径断言 404 + 3 条正常路由断言 200），**未修改** `tests/test_batch1_fixes.py` 的既有断言；整改后该用例在双平台均通过，云端验收不再需要 `--deselect`。
- **位置**：`backend/app.py`（`serve_spa`）、`tests/test_spa_traversal_cross_platform.py`
