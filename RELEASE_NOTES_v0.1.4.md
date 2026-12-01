# Frame Pick v0.1.4

补件版本：关闭设置页保存/刷新证据与包级 mypy CI 两项缺口。

## 变更

- 设置保存改为 `POST /app/settings` → `303 /app/settings?saved=1`；页面显示“设置已保存”，刷新后提示消失，称呼与单位保留。
- 新增 `FRAME_PICK_SETTINGS` 覆盖设置文件路径，测试与 UI 采集隔离本机设置。
- 包级 mypy 进入 dev 依赖和 CI：`uv run mypy frame_pick`，21 个源文件 0 问题。
- 新增设置保存/刷新测试；本机与 CI 均 17/17，coverage 76.97%。
- 4 张同提交 Edge 截图：桌面 1280 初始/保存/刷新、手机 390/DPR 2 保存后。

## 验证

- 代码提交：`b34ce9a33dd6d5351292e39c9b42d6d458ce2e65`
- master CI：`46683085360`，job `142769521584`；`Package mypy` 与 pytest 步骤 success，17/17、coverage 76.97%，空库迁移与 v0.1.1 旧库升级通过。
- tag CI：发布时在 Release 说明中记录。
- 证据：`assets/evidence/frame-pick-v0.1.4-settings-ui.json`；4 张截图在 `assets/shots/`。
- 边界：手机为 Playwright 390×844/DPR 2 模拟，不是真机；真实用户、真实模型连接、弱网/旧安卓未验证。
