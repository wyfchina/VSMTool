# CHAGE and ASKA 项目规则

> 本文件在 AI 助手于本项目下工作时自动加载（单文件上限 24KB），请保持精炼。

## 1. 项目简介
- 项目名称：CHAGE and ASKA（简称 C&A；仓库名与安装目录沿用 VSMTool）
- 项目背景：价值流图（VSM）分析、多方案对比与离散仿真本地 Web 平台（净室对标 SimVSM 核心能力，全开源离线运行）。
- 主要技术栈：
  - 后端：Python 3.12（`C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`）+ FastAPI + SQLAlchemy + SQLite + openpyxl（纯 Python 标准库与零新增依赖，不依赖 numpy）
  - 前端：React + TypeScript + Vite（含按路由与大库拆包）+ `@xyflow/react`（React Flow）+ `elkjs`（按需懒加载）+ ECharts + Radix UI + Zustand
- 版本管理：使用 Git 维护工作区，完成阶段性整改与功能验证后提交清晰 commit。

## 2. 目录结构约定
```text
VSMTool/
├── GEMINI.md              # 本文件：AI 必读的项目规则
├── CLAUDE.md              # 通过 @GEMINI.md 同步引用规则
├── pyproject.toml         # Python 项目、pytest 与 ruff 配置
├── run_server.py          # 一键启动本地 Web 服务
├── backend/               # FastAPI 后端、SQLite ORM、静态 KPI 引擎与导入导出
├── frontend/              # React + React Flow + ECharts 前端源码
├── tests/                 # pytest 单元测试与接口回归测试
├── .agents/
│   └── skills/            # 项目专用技能（可提交 Git 与团队共享）
│       └── example-skill/
├── docs/                  # 公共文档（架构、业务说明、数据字典、规划）
├── data/                  # 公共数据/输入资料
├── assets/                # 公共静态资源、模板
├── output/                # 生成结果与本地 SQLite 数据库（不入库）
└── software/              # 安装包与本地软件工具
```

## 3. 公共资料存放位置
| 类型 | 路径 |
| :--- | :--- |
| 业务/架构/规划文档 | `docs/solution-design.md` |
| 数据字典与计算口径 | `docs/data-dictionary.md` |
| 公共数据、输入文件 | `data/` |
| 模板、图片等静态资源 | `assets/` |
| 生成报告、导出结果与数据库 | `output/` |
| AI 按需查阅的大型参考资料 | `.agents/skills/<技能名>/references/` |

## 4. 工作规范
- 所有说明、注释、文档默认使用**中文**编写。
- 修改文件前先阅读相关内容，保持现有风格一致。
- 不得删除或覆盖 `data/` 中的原始数据；生成结果统一写入 `output/`。
- 重要变更完成后，简要说明修改了哪些文件及原因。

## 5. 技能使用
- 项目技能位于 `.agents/skills/`，任务匹配技能描述时请先阅读对应 `SKILL.md` 再执行。
