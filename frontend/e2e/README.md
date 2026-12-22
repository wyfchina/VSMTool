# 前端 E2E 回归测试（Playwright）

后端已有 pytest 回归（`tests/`，138 项）。前端此前没有自动化回归，画布交互、排版联动、导入导出每次改动都靠人工点检。本目录用 Playwright Test 补上这一层。

## 运行

在 `frontend/` 目录下：

| 命令 | 作用 |
| :--- | :--- |
| `npm run e2e` | 构建前端 → 清空临时库 → 跑全部用例 |
| `npm run e2e:fast` | 复用已有 `dist`，只清库并跑用例 |
| `npm run typecheck:e2e` | 对测试代码做 TypeScript 类型检查 |
| `npx playwright test e2e/canvas.spec.ts` | 只跑一个文件 |

整套用例约 2 分钟（18 条，串行）。跑完以退出码为准：0 表示全部通过。

## 运行环境

- **浏览器**：系统已装的 Microsoft Edge（`channel: 'msedge'`），不额外下载浏览器。
- **后端**：`playwright.config.ts` 的 `webServer` 自动拉起 `run_server.py`，后端直接托管 `frontend/dist`，所以测的是生产构建。
- **数据库**：临时库 `e2e/.tmp/vsmtool-e2e.db`，由 `VSMTOOL_DB_PATH` 指定；`clean-db.mjs` 在每次运行前清空，空库时后端自动写入示例项目。
- **端口**：默认 `18092`，可用 `VSMTOOL_E2E_PORT` 覆盖。
- **Python 解释器**：`VSMTOOL_PYTHON` → Windows 下 `vsmtool.bat` 里写死的解释器 → 仓库 `.venv` → PATH 中的 `python`。
- **并发**：1 个 worker 串行执行，用例之间共用一套后端与库；名称用 `uniqueName()` 隔离。

## 覆盖范围（18 条）

| 文件 | 用例 | 要点 |
| :--- | :--- | :--- |
| `smoke.spec.ts` | 3 | 顶栏 / 导航 / 工具条 / 元素库可见；示例项目 12 节点 16 连线且为「已保存」；新建空白项目后六个模块页签逐个切换 |
| `canvas.spec.ts` | 7 | 点击放置并改名、撤销 / 重做逐步回退；元素库拖拽落点；拖拽连接点连线并按 Delete 删除；拖动节点、删除、撤销恢复；改工序 CT 后保存，刷新仍在；空画布启动后放置首个节点保持 100% 且落在落点；非空项目启动时自动适配、节点全部在可视区内 |
| `layout.spec.ts` | 4 | 四种连线样式的路径形态与工具条标题同步、撤销恢复；自动排版（物流走向）重排节点并联动走线、节点互不重叠、撤销恢复；Shift 多选水平对齐；视图开关（参数明细表 / 缩略图） |
| `import-export.spec.ts` | 4 | 项目导出 JSON 后改名单独导入；方案 JSON 导出 → 改图 → 经未保存守卫导回；Excel 参数表导出与回灌；非法 JSON 的两条错误提示 |

公共选择器与操作在 `helpers.ts`。

## 写用例时要注意的坑

1. **空画布启动不再自动缩放**：早期版本里 React Flow 的初始 `fitView` 在没有节点时一直挂起，首次放置节点时画布被放大到 200% 并把节点居中。现已改为「整图加载完成、图非空且节点已测量时适配一次」，空图与手动加节点不缩放。`canvas.spec.ts` 有两条用例分别锁定「空画布启动后首个节点保持 100%」与「非空项目启动时自动适配」；`openApp()` 仍先打开示例项目，只为让各用例起点一致。
2. **工序检查器默认停在「产能与换型」页签**：改名要先切到「基本」，见 `renameSelectedNode()`。
3. **视图开关菜单勾选一项后会关闭**：每次切换都要重新打开菜单。
4. **拖拽落点是节点左上角**，不是节点中心。
5. **Windows 精简 PATH 环境**：`playwright.config.ts` 顶部会把 System32 补进 PATH，否则 Playwright 收尾时找不到 `taskkill`，CLI 会一直等后端进程退出。
6. **不要把 Playwright 输出接到 `Select-Object` 之类的管道**：一旦卡住就看不到中间输出。直接调用 `playwright.cmd`，或把输出重定向到日志文件再看。

## 排查

- 看后端日志：设 `PW_WEBSERVER_LOGS=1` 再跑（默认静默，避免 uvicorn 访问日志淹没结果）。
- 失败截图、DOM 快照与 trace 在 `e2e/.results/<用例名>/`，用 `npx playwright show-trace <trace.zip>` 回放。
- 端口冲突：换 `VSMTOOL_E2E_PORT`。

## 尚未覆盖

- 导出高清 PNG / 矢量 SVG、导入现场采集包（`.vsmfield.zip`）、导出待核实补录表。
- 离散仿真、韧性扰动、多方案对比三个面板的交互与数值。
- 手机端导入。
- GitHub Actions CI 接入（当前仅本地运行）。
