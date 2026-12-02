# Frame Pick v0.1.5

补能力版本：落地 AI 选片复核台的判断、解释、生成与工具反馈规划四项能力。

## 变更

- 复核目标为一条真实选片记录；模型只读取已整理的照片清单、组分布、已选/同名/重复统计和工具返回，不读取原图内容。
- 规划：第一步自动 `record_context`，有待处理项走 `pending_groups → photo_context → selection_basis → finish`，干净选片单 `record_context → finish`；最多 5 步，重复动作/工具失败/非法动作收口。
- 判断：未选组风险下限 high，仅有同名/重复下限 medium；引用白名单 `summary`/`metric:*`/`photo:*`/`group:*`/`tool:*`，定位不到写“来源未定位”。
- 解释：领域层计数作为第一条解释点插入，模型点名未选组与未入选照片，不改写数字。
- 生成：四段式选片处置备忘录可编辑、可保存、可导出；`expected_revision` 乐观锁，409 保留本次编辑并回填 revision。
- 新增四提示词、复核页模板、本地测试桩与证据采集脚本；dev 依赖补 Playwright。

## 验证

- 本机：21/21 通过，coverage 76%；`ruff check .` 通过；`mypy frame_pick` 22 个源文件 0 问题。
- UI 证据：`scripts/capture_review_v015.py` 起真实 uvicorn + 本地桩，Chromium 抓 6 张截图、复核 UI JSON、复核 Markdown 与桩轨迹；见 `docs/V0.1.5-VERIFICATION.md`。
- 代码提交：`af6322620e2eea855ce34f5472ae19b1b9281a61`；master CI run `46899523704` / job `143524957795` success。
- tag 与 Release 并入整批交付阶段统一处理。
- 边界：手机为 Playwright 视口模拟，不是真机；真实模型 Key、真实用户试用、弱网/旧安卓未验证；本地桩不代表真实模型输出质量。
