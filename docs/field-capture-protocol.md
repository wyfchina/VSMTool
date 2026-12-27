# CHAGE and ASKA 第二主线（独立移动端）与桌面端文件交换协议

本文档定义独立开发的手机端现场采集应用（第二主线）与 **CHAGE and ASKA 桌面端**之间的数据交换格式与导入加工规范。手机端只需按本协议产出单个压缩包或 JSON 文件，即可由桌面端直接导入生成现状草图骨架、挂载照片/语音证据并导出工厂补录表。

---

## 1. 交付文件格式

支持以下两种导入格式（单包体积上限 `50 MB`，ZIP 内部条目上限 `200` 项，解压后总上限 `80 MB`）：

1. **推荐：`.vsmfield.zip`（标准 ZIP 压缩包）**
   ```text
   <调研名称>.vsmfield.zip
   ├── capture.json               # 必需，UTF-8 JSON，符合下方 Schema
   └── media/                     # 可选，存放拍照图片与短语音原件
       ├── att_01.jpg
       └── aud_02.webm
   ```
   - 压缩包内禁止包含绝对路径、`\` 或 `..` 上级路径片段。
2. **纯文本备选：`.vsmfield.json`**
   - 直接提交符合下方 Schema 的 UTF-8 JSON；若附带媒体文件，可将二进制内容填入附件对象的 `dataBase64` 字段（支持带 `data:...;base64,` 前缀或纯 Base64）。

---

## 2. `capture.json` 核心结构

对应桌面端后端校验模型 `FieldCapturePayload`（[schemas.py](file:///c:/AI/VSMTool/backend/schemas.py)）：

```json
{
  "version": "1.0",
  "id": "fs_20261217_01",
  "title": "二号总装车间现场调研",
  "factoryName": "华东二厂",
  "productFamily": "减速箱壳体",
  "confidentialMode": false,
  "branches": ["主线", "外购支线"],
  "globalNotes": "白班走线采集",
  "cards": [
    {
      "id": "c_proc_1",
      "kind": "process",
      "name": "机加工",
      "branch": "主线",
      "flowToNext": "push",
      "ctSamplesSec": [28.4, 30.0, 31.6],
      "operators": 2,
      "machines": 2,
      "notes": "换刀偶发卡顿",
      "attachments": [
        {
          "id": "att_01",
          "kind": "photo",
          "name": "cnc_station.jpg",
          "mimeType": "image/jpeg",
          "sizeBytes": 124580,
          "zipPath": "media/att_01.jpg"
        },
        {
          "id": "aud_02",
          "kind": "audio",
          "name": "cnc_memo.webm",
          "mimeType": "audio/webm",
          "sizeBytes": 48120,
          "durationSec": 6.5,
          "zipPath": "media/aud_02.webm"
        }
      ]
    },
    {
      "id": "c_sub_1",
      "kind": "process",
      "name": "子件预装",
      "branch": "外购支线",
      "mergeIntoCardId": "c_proc_2",
      "flowToNext": "push",
      "ctSamplesSec": [15.0, 17.0]
    }
  ]
}
```

### 2.1 卡片类型（`cards[].kind`）与桌面端映射规则

| 手机端 `kind` | 桌面端节点类型 | 手机端推荐采集字段 | 桌面端自动加工行为 |
| :--- | :--- | :--- | :--- |
| `process` | `process`（若被支线 `mergeIntoCardId` 指向则自动升级为 `assembly_process`） | `name`, `branch`, `flowToNext`, `ctSamplesSec`, `operators`, `machines`, `notes`, `attachments` | 有秒表样本时取均值并标来源 `stopwatch`；无样本时 `cycleTimeSec=0` 并标 `estimate` 列入高优缺失 |
| `inventory` | `inventory` | `name`, `wipQuantity`, `wipFormulaNote`, `flowToNext`, `notes`, `attachments` | 标来源 `estimate` 并在待核实清单中提醒与 WMS/月均对账 |
| `supermarket` | `supermarket` | 同 `inventory` | 除数量外，自动将安全库存、看板张数列入待核实清单 |
| `transport` | `internal_transport` | `name`, `transportNote`, `flowToNext`, `notes`, `attachments` | 生成厂内物流搬运占位节点并保留现场备注 |
| `observation` | `kaizen` | `name`, `severity`（`高`/`中`/`低`）, `notes`, `attachments` | 挂载在前序物料流节点上方作为 Kaizen 改善爆破贴，并保留照片/语音 |

### 2.2 流向标签（`flowToNext`）
- `push`：推式物料流
- `pull`：拉式物料流
- `fifo`：FIFO 先进先出通道
- `unknown`：桌面端暂按 `push` 建连线并自动标注「待核实流向」，同步列入待核实清单

---

## 3. 桌面端导入与二次加工入口

1. **文件导入入口**：桌面端顶部「导入 / 导出 → 导入现场采集包 (.vsmfield.zip)」（或空工作区欢迎页按钮），调用 `POST /api/field-capture/import`（可选查询参数 `?project_id=<id>` 导入已有项目而不覆盖原主基线）。
2. **证据查看与管理**：在画布点击任意节点后，右侧属性面板底部「现场采证原件」自动展示该节点挂载的秒表原始样本、现场备注、照片缩略图（可点击放大）与语音播放器（`GET /api/alternatives/{alt_id}/evidence`、`GET /api/evidence/{evidence_id}/file`）。
3. **待核实清单与工厂补录闭环**：
   - 点击顶栏「待核实」打开核实抽屉，定位缺失/待对账节点，支持一键下载《工厂待核实补录表.xlsx》（`GET /api/alternatives/{alt_id}/verification-checklist/xlsx`）。
   - 工厂计划/设备/品质部门填回后，通过「导入 / 导出 → 从 Excel 更新参数」直接回填到对应节点并自动消项，随后即可在桌面端开展山积图分析、VSM 4.0 信息流绘制、离散仿真与多方案对比。
