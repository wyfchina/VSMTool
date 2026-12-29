# 交接包：VSM-CDM-01 `VSMTool` 边界适配层（`BL-006` Phase 2）

- 仓库：`wyfchina/VSMTool`
- 分支：`agent/cdm-uns-adapter-v03`（基于 `master@b8f1506`）
- 依赖契约：`sc-cdm-core == 0.3.0`（wheel）+ Python 标准库
- 声明交互模式（R2）：模式 A/C 数据出口（导出 `AnchorBundle`）、模式 B（只读消费 FDL 实绩校准包）、模式 D（规划情景与假设标 `candidate_not_approved` 外挂）
- 使用 `viewDomain`（R4）：`vsm_canvas`、`planning_scenario`、`vsm4_info`、`field_evidence`
- 新增文件（全部位于独立边界目录、新测试与交接包内，既有源码与数据库零改动）：
  - `integrations/cdm_uns/__init__.py`
  - `integrations/cdm_uns/bundle_exporter.py`
  - `integrations/cdm_uns/fdl_calibrator.py`
  - `integrations/cdm_uns/README.md`
  - `tests/test_bl006_cdm_uns_integration.py`
  - `docs/reviews/handoffs/VSM-CDM-01-handoff.md`

## R1–R6 准入验收门禁

- **G1 目录与依赖隔离**：PASS — 适配代码全部收拢在 `integrations/cdm_uns/`，AST 确认零导入 `CDM_UNS` 内部模块与 `httpx`/`requests`/`fastapi`；SQLite 采用 `mode=ro` 只读 URI，导出前后数据库 SHA-256 严格不变。
- **G2 篡改指纹拦截**：PASS — `run_app_integration_gates()` 验证篡改 `anchorSha256` 必被拒。
- **G3 映射冲突与动态别名拦截**：PASS — `ExternalIdLookup` 拦截 `latest` 别名与同键异目标冲突。
- **G4 主锚点防渗漏拦截**：PASS — `plannedVolumePerPeriod`/`periodUnit` 严格剥离至 `planning_scenario`，注入 `MaterialDefinition` 必被拦截。
- **G5 分视图哈希独立性**：PASS — 分别修改 `vsm_canvas` 与 `planning_scenario`，`anchorSha256` 与其余视图/假设哈希严格不变。
- **G6 来源与确权隔离**：PASS — `estimate` 节点映射为 `simulation` 且在 `allow_non_production=False` 时拒绝导出；规划假设强制 `candidate_not_approved`。

## 自检结果

| 命令 | 环境 | 状态 | 结果摘要 |
| --- | --- | --- | --- |
| `py -3.12 -m pytest tests/test_bl006_cdm_uns_integration.py -v` | Windows Python 3.12（`sc-cdm-core 0.3.0`） | PASS | `5 passed in 0.88s`（含真实 `VALVE-X200` 只读导出与回环免代理 FDL 校准预览） |
| `py -3.12 -m pytest tests -q` | Windows Python 3.12 | PASS | `277 passed, 2 skipped`（跳过项为 `frontend/dist` 不存在的 SPA 兜底路由测试），零失败 |
