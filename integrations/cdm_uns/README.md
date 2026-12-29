# VSMTool ↔ CDM_UNS 边界适配层（`VSM-CDM-01`）

本目录落实 `BL-006` 通用应用接入规范（R1–R6），在不改动 VSMTool 内部数据库结构与计算引擎的前提下，提供：

- `bundle_exporter.py`：从内存快照或只读 SQLite（`mode=ro`）导出通过 `sc-cdm-core >= 0.3.0` 离线验签的 `AnchorBundle`；计划产量与周期单位严格剥离至 `planning_scenario` 外挂视图，画布坐标写入 `vsm_canvas`，VSM4 信息流写入 `vsm4_info`，过程参数写入 `field_evidence`，规划假设标为 `candidate_not_approved`。
- `fdl_calibrator.py`：通过 `CdmUnsReadonlyClient` 只读拉取 CDM_UNS 的 FDL 实绩校准包，反查 VSMTool 节点 ID，保留设备级 `operationDefId=None` 换型桶，并输出只读差异建议清单（零写库）。

## 依赖约束

- 仅依赖 `sc-cdm-core >= 0.3.0` 与 Python 标准库；
- 严禁导入 `CDM_UNS` 仓库内部的 `core/`、`ledger/`、`control_plane/`、`adapters/`。
