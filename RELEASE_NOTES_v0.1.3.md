# Frame Pick v0.1.3

照片选片从文本 CSV 升级为真实 JPG/ZIP 工作台。

## 这一版做了什么

- 服务端接收 ZIP，校验路径穿越、扩展名、大小、像素；Pillow 解码并生成 480×360 JPEG 缩略图，计算尺寸、字节和 SHA-256。失败清理解压目录与缩略图目录。
- 按文件名前缀或父目录自动分组；同名文件按完整路径区分，内容相同的路径也保留独立记录。
- 4 组、13 张真实 JPG 样例：S1 4 张（含 `batch-a/S1_01.jpg` 与 `batch-b/S1_01.jpg` 同名不同路径），S2/S3/S4 各 3 张。样例是生成图裁切模拟连拍，不是相机实拍或客户素材。
- 结果页：分组缩略图、星级、入选/取消、并排对比、确认交付锁定；旧版文本记录仍可只读回放。
- 决策写入 `BEGIN IMMEDIATE` + `expected_revision`：旧页面返回 409，不覆盖新选择。
- CSV/Markdown 导出保留路径、尺寸、评分、入选和 SHA-256；原图不复制、不覆盖。

## 验收证据

- 本机 `uv run pytest`：16 tests passed；coverage 76.16%（CI 门槛 70%）。
- Edge headless 158.0.4370.45：19 张截图，覆盖 1280 / 390 / 360、同名路径、星级、入选、并排对比、确认交付、400、409 和 1.2s 延迟忙态。
- 手机主流程录屏 390×844，18.04 秒；Playwright 模拟，不是手机真机。
- 旧 v0.1.1 DB 夹具：`alembic upgrade head` 后仍能渲染旧文本记录；CI 同时验证空库迁移。
- 样例 ZIP 13 张、`same_name=2`；导出 CSV 13 行、4 张入选。发布前由 `scripts/verify_release.py` 复算。

## 已知边界

- 本地单机，无登录/多用户；数据在 `data/` 或 `FRAME_PICK_DB`。
- 不做 RAW、人脸识别、云同步或多人协作。
- 样例不是客户素材；真实用户试用与收费假设尚未验证。
- 本机无 Docker；CDP/Playwright 是浏览器模拟，不声明真机或真实运营商网络。

MIT · 作者 小米 · GitHub [@wushiyi105-jpg](https://github.com/wushiyi105-jpg)
