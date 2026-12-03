# UI 证据

## v0.1.4 设置页（同提交）

本机真实服务 + Playwright 1.65 + Edge 158.0.4370.45 headless。4 张截图，均为 CSS 视口截图；手机不是真机。

| 文件 | 视口 | 页面 |
| --- | --- | --- |
| `assets/shots/frame-pick-v0.1.4-settings-1280-initial.png` | 1280×900 | 设置初始态，页脚 v0.1.4 |
| `assets/shots/frame-pick-v0.1.4-settings-1280-saved.png` | 1280×900 | 保存后，显示“设置已保存” |
| `assets/shots/frame-pick-v0.1.4-settings-1280-refreshed.png` | 1280×900 | 去掉查询串刷新，提示消失、值保留 |
| `assets/shots/frame-pick-v0.1.4-settings-390-saved.png` | 390×844 / DPR 2 | 手机保存后，无横向溢出 |

真实表单 POST 303 到 `/app/settings?saved=1`；桌面保存“小米/张”，手机保存“小米手机/组”，`data/ui-v014/settings.json` 与页面值一致。逐项检查、哈希和视口见 `assets/evidence/frame-pick-v0.1.4-settings-ui.json`；桌面与手机 4 组检查全 true。

## v0.1.3 主流程（历史）

本仓 8 张真实浏览器截图，均由 Playwright 驱动 Chrome、按 CSS 视口尺寸截取。

| 文件 | 视口 | 页面 |
| --- | --- | --- |
| `assets/shots/frame-pick-landing-1280.png` | 1280×900 | 落地页 |
| `assets/shots/frame-pick-workbench-1280.png` | 1280×900 | 工作台 |
| `assets/shots/frame-pick-workbench-768.png` | 768×900 | 工作台 |
| `assets/shots/frame-pick-workbench-390.png` | 390×900 | 工作台 |
| `assets/shots/frame-pick-workbench-360.png` | 360×900 | 工作台 |
| `assets/shots/frame-pick-result-1280.png` | 1280×900 | 结果详情 |
| `assets/shots/frame-pick-result-390.png` | 390×900 | 结果详情 |
| `assets/shots/frame-pick-settings-390.png` | 390×900 | 设置 |

## 已核对的交互

- 工作台点「填入样例」后提交，落结果页；同一份结果供页面与 CSV / Markdown 导出。
- 结果页保留输入回看、异常清单和导出按钮。
- 设置页显示身份、默认单位与模型 Key 掩码；保存路径为 `data/settings.json`。
- 360 / 390 下主按钮 48px 高，表格可横滑，正文不横向溢出。

## 未覆盖

- 真实用户试用、真实模型连接、弱网和手机键盘展开仍需实测。
> **v0.1.1 证据边界**：本文件中的截图来自 v0.1.0 主布局，仅用于产品结构参考；v0.1.1 新增的模型设置页与 AI 助手页尚未重截。不要把旧截图当作 v0.1.1 的 UI 验收证据。真实模型连接和真实用户试用均未进行。

## 真实路由截图（D5）

- 截图不是离线模板渲染：同提交启动 uvicorn，SQLite 中创建真实暂停任务，Playwright 访问 `/app/review-tasks/{task_id}`。
- 宽度：1280 / 768 / 390 / 360；证据 JSON 同时记录取消 POST、恢复 POST 与完成态页面检查。
