# CHAGE and ASKA 现场采集端（第二主线）

独立于桌面端 `frontend/` 的轻量级离线 PWA 移动端应用，用于咨询师在车间现场（Gemba Walk）单手记录价值流骨架、测时、清点库存与采集照片/短语音，并导出标准 `.vsmfield.zip` 交由 CHAGE and ASKA 桌面端深度加工。

## 1. 本地安装与运行

```powershell
cd mobile-field
npm install
npm run dev
```

- 默认开发端口为 `5174`（`--host` 监听局域网），可在同一 Wi-Fi / 手机热点下用手机访问开发机局域网地址预览；正式离线 PWA 安装与麦克风录音建议部署在 HTTPS 或 `localhost` 环境。

## 2. 类型检查与生产构建

```powershell
cd mobile-field
npm run typecheck
npm run build
```

构建产物输出到 `mobile-field/dist/`，包含 `index.html`、`manifest.webmanifest`、`sw.js`、`icon-vsm.svg` 与 `assets/*`，可直接托管于任意静态站点。

## 3. 与桌面端衔接

1. 在手机端完成现场走线采集后，点击右上角「导出」，通过系统分享（AirDrop / 微信 / 附近分享）或本地保存得到 `<调研名称>.vsmfield.zip`。
2. 在 CHAGE and ASKA 桌面端点击「导入 / 导出 → 导入现场采集包 (.vsmfield.zip)」，即可生成现状草图骨架、节点级证据附件与待核实清单（协议定义见 `../docs/field-capture-protocol.md`）。
