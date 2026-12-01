# Frame Pick

**照片选片：把同组连拍放进一个 ZIP，生成缩略图、按组比较、点星入选，最后带走一份交付清单。**

Frame Pick 只解决一个明确时刻：一组连拍里，只留能交付的那几张。照片是真实 JPG 文件，原图只读；同名文件按完整路径区分，不合并、不覆盖。

## 真实样例

内置样例是 13 张实际 JPG，打包在 `assets/sample-photos/frame-pick-v0.1.3-sample.zip`：

- 4 组连拍：S1 4 张（含 `batch-a/S1_01.jpg` 与 `batch-b/S1_01.jpg` 同名不同路径），S2/S3/S4 各 3 张。
- 每张都由服务端 Pillow 解码并生成 480×360 缩略图，落地页、工作台结果和导出清单使用同一份本地文件。
- 这 4 张主题原图由图片生成模型生成，再各裁三种构图模拟连拍；不是相机实拍，也不是客户素材。样例用于验证导入、缩略、同名路径和选片闭环，不代表真实拍摄效果。

落地页显示 4 张组首图；工作台点「装入内置样例」可看到完整 13 张。

## 跑起来

```powershell
uv sync --locked
uv run python -m frame_pick web --port 8000
```

打开 `http://127.0.0.1:8000`。数据库默认 `data/frame-pick.db`，可用 `FRAME_PICK_DB` 覆盖。

## 主流程

1. **导入**：上传 ZIP（JPG/PNG/WebP，最多 200 张、ZIP 80 MB、解压 150 MB、单张 30 MB、4000 万像素）。服务端按 `S1_` 前缀或目录分组，生成缩略图并计算尺寸、字节和 SHA-256。
2. **比较**：同组缩略图并排看，可打开原图、并排对比前两张；每张可评 0–5 星。
3. **入选**：每组点「选这张」；同名文件按路径区分，内容重复的路径也保留独立记录。
4. **确认**：每组至少选 1 张后「确认交付名单」，记录锁定，后续修改返回 400。
5. **导出**：CSV 每行保留组、文件名、路径、尺寸、字节、评分、入选和 SHA-256；Markdown 是同一份结果的阅读版。

页面上的决策提交带 `expected_revision`；旧页面重复提交会返回 409，不会覆盖别人刚保存的选择。

## 页面

| 页面 | 路径 | 用途 |
| --- | --- | --- |
| 落地页 | `/` | 真实样例、指标、开始入口 |
| 工作台 | `/app` | ZIP 上传、内置样例、最近记录 |
| 记录列表 | `/app/records` | 历史选片记录 |
| 结果详情 | `/app/records/{id}` | 分组缩略图、星级、入选、并排对比、确认交付 |
| 缩略图 / 原图 | `/media/{id}/{photo_id}.jpg`、`/photo/{id}/{photo_id}` | 服务端缩略图与原图只读访问 |
| CSV / Markdown | `/app/records/{id}.csv`、`.md` | 可复核导出 |
| AI 助手 | `/app/assistant` | 旧版文本字段草稿；不影响照片选片 |
| 设置 / 帮助 | `/app/settings`、`/help` | 本机偏好、导入限制、失败恢复 |

## 导入边界

- ZIP 内路径不得为绝对路径、含 `..`、层级超过 6 层；重复路径直接拒绝。
- 只解码 JPG/PNG/WebP；坏图、伪造扩展名、像素超限都会报错，并清理本次上传目录和缩略图目录。
- 上传先落 `data/tmp/<id>.zip`，成功后删除；失败不写入记录。
- 原图保留在 `data/uploads/<id>/`，缩略图在 `data/thumbs/<id>/`；导出只引用路径，不复制原图。

## AI 边界

AI 助手是旧版文本表单的辅助，不是照片选片核心。它通过 OpenAI 兼容的 `/chat/completions` 提取字段候选，每条标「待确认」；未配置、鉴权失败、限流、超时或 JSON 不合法时保留原文并明确提示，不用本地规则假装成功。模型设置页 `/app/settings/ai` 支持保存、替换、删除 Key 和主动测试连接；Key 以 Fernet 密文本机保存，页面只显示末四位。CI 不调用第三方模型。

## 工程

FastAPI + Jinja + SQLite + SQLAlchemy + Alembic + Pydantic + Typer + Pillow，Python ≥3.10。分层为 `domain/`、`app/`、`ports/`、`adapters/`、`iface/`；Web 与 CLI 共用 `app/service.execute`。

```powershell
uv run ruff check .
uv run mypy frame_pick
uv run pytest
uv run alembic upgrade head
```

## 已知边界

- 本地单机版，无多用户登录；身份与偏好存 `data/settings.json`。
- 样例是生成图裁切模拟连拍，不是真实相机连拍，也不是客户素材；真实用户试用与收费假设尚未验证。
- 本机无 Docker；CI 只跑 Python 测试和迁移，不声明容器化交付。
- 照片工作台不做 RAW 解码、人脸识别、云端同步或多人协作。
- 旧版 CSV 文本流程仍保留以兼容既有记录，但新入口只走照片 ZIP。

## 许可

MIT。

## 界面证据

以下为本机实跑、Playwright + Edge 截图的真实页面，不是效果图。截图在 `assets/shots/`：

![落地页 1280](assets/shots/frame-pick-v0.1.3-landing-1280.png)

![工作台 1280](assets/shots/frame-pick-v0.1.3-workbench-1280.png)

![结果 390](assets/shots/frame-pick-v0.1.3-result-390.png)

- 桌面 1280、手机 390 跑完整主流程；360 验证窄屏布局。含同名路径、星级、入选、并排对比、确认交付、400/409 和 1.2s 响应延迟忙态。
- 完整截图清单、哈希、触区测量与失败状态见 `assets/evidence/frame-pick-v0.1.3-ui.json`；手机主流程录屏见 `assets/frame-pick-v0.1.3-mobile-flow.webm`（Playwright 390×844 模拟，不是真机）。

### v0.1.4 设置保存

![设置保存 1280](assets/shots/frame-pick-v0.1.4-settings-1280-saved.png)

![设置保存 390](assets/shots/frame-pick-v0.1.4-settings-390-saved.png)

- 桌面 1280 初始、保存后、去查询串刷新，以及手机 390 保存后共 4 张同提交截图；保存为真实表单 POST，303 到 `?saved=1` 后显示“设置已保存”，刷新后提示消失、称呼/单位保留。
- 逐项检查与哈希见 `assets/evidence/frame-pick-v0.1.4-settings-ui.json`；手机为 390×844/DPR 2 模拟，不是真机。

## 作者

小米 · GitHub [@wushiyi105-jpg](https://github.com/wushiyi105-jpg) · 17612850106
