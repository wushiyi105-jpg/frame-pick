from __future__ import annotations

import copy
import json
from pathlib import Path

from fastapi.testclient import TestClient

from frame_pick.adapters.db import RevisionConflict
from frame_pick.app.review import build_context, run_review
from frame_pick.domain.selection import build_result
from frame_pick.iface import web
from frame_pick.iface.settings_store import SettingsStore


def _fp() -> str:
    from frame_pick.iface import web
    return web.review_task.config_fingerprint(web.settings_store.ai_config() or {})

ROOT = Path(__file__).resolve().parents[1]


def _photo(
    photo_id: str, filename: str, group: str, rating: int, selected: bool, sha: str, path: str | None = None
) -> dict:
    return {
        "id": photo_id,
        "path": path or f"{group}/{filename}",
        "filename": filename,
        "group": group,
        "bytes": 1024,
        "width": 640,
        "height": 480,
        "sha256": sha,
        "rating": rating,
        "selected": selected,
    }


def _problem_record() -> dict:
    photos = [
        _photo("p001", "a.jpg", "S1", 5, True, "a" * 64),
        _photo("p002", "b.jpg", "S1", 3, False, "b" * 64),
        _photo("p003", "c.jpg", "S2", 4, False, "c" * 64),
        _photo("p004", "d.jpg", "S2", 1, False, "d" * 64),
    ]
    result = build_result(photos, source="测试", archive_name="problem.zip")
    return {"id": "rec-ai-test", "kind": "frame-pick", "fields": {"archive_name": "problem.zip"}, "result": result}


def _clean_record() -> dict:
    photos = [
        _photo("p001", "a.jpg", "S1", 5, True, "a" * 64),
        _photo("p002", "b.jpg", "S2", 5, True, "b" * 64),
    ]
    result = build_result(photos, source="测试", archive_name="clean.zip")
    return {"id": "rec-clean", "kind": "frame-pick", "fields": {"archive_name": "clean.zip"}, "result": result}


class MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def save(self, kind, status, fields, result, record_id):
        self.rows[record_id] = {
            "id": record_id,
            "kind": kind,
            "status": status,
            "fields": copy.deepcopy(fields),
            "result": copy.deepcopy(result),
            "created_at": "2026-12-02T00:00:00+00:00",
        }
        return record_id

    def get(self, record_id):
        row = self.rows.get(record_id)
        return copy.deepcopy(row) if row else None

    def list(self, kind, limit=20):
        return [
            {
                "id": row["id"],
                "status": row["status"],
                "summary": row["result"].get("summary", ""),
                "created_at": row["created_at"],
            }
            for row in self.rows.values()
            if row["kind"] == kind
        ][:limit]

    def save_review(self, source_record_id, result):
        review_id = "rev-" + uuid4_hex()
        self.rows[review_id] = {
            "id": review_id,
            "kind": "frame-review",
            "status": "draft",
            "fields": {"source_record_id": source_record_id, "revision": 1},
            "result": copy.deepcopy(result),
            "created_at": "2026-12-02T00:00:00+00:00",
        }
        return review_id

    def get_review(self, review_id):
        row = self.rows.get(review_id)
        if row is None or row["kind"] != "frame-review":
            return None
        return copy.deepcopy(row)

    def update_review(self, review_id, body, expected_revision, edited_at):
        row = self.rows.get(review_id)
        if row is None:
            raise KeyError(review_id)
        current = int(row["fields"].get("revision", 1))
        if current != int(expected_revision):
            raise RevisionConflict(f"当前 revision={current}", current)
        row["result"]["memo"]["body"] = body[:6000]
        row["result"]["memo"]["edited_at"] = edited_at
        row["result"]["revision"] = current + 1
        row["fields"]["revision"] = current + 1
        return current + 1


def uuid4_hex() -> str:
    import uuid

    return uuid.uuid4().hex[:12]


class FakeReviewModel:
    def plan_trace(self, context, history):
        last = history[-1]
        if last["tool"] == "record_context":
            if context["counts"]["problems"]:
                return {"action": "pending_groups", "args": {}, "reason": "有待处理组"}
            return {"action": "finish", "args": {}, "reason": "资料足够"}
        if last["tool"] == "pending_groups":
            unresolved = [p for p in context["photos"] if not p["selected"]]
            if unresolved:
                return {
                    "action": "photo_context",
                    "args": {"photo_id": unresolved[0]["id"]},
                    "reason": "读取第一条未入选照片",
                }
            return {"action": "selection_basis", "args": {}, "reason": "读取交付依据"}
        if last["tool"] == "photo_context":
            return {"action": "selection_basis", "args": {}, "reason": "读取交付依据"}
        return {"action": "finish", "args": {}, "reason": "资料足够"}

    def judge_trace(self, context, history):
        return {
            "severity": "high",
            "categories": ["未选交付张"],
            "rationale": "本次有 1 组尚未选出交付张，不能直接锁定交付名单。",
            "citations": [
                {"source": "metric:已选", "label": "已选"},
                {"source": "photo:p003.filename", "label": "未入选照片"},
                {"source": "tool:2", "label": "待处理组工具"},
            ],
            "uncertainties": ["构图与质量待人工比对"],
        }

    def explain_trace(self, context, history, judgment):
        return {
            "summary": "S2 组尚未选出交付张，先并排比较再定片。",
            "points": ["S2 的 c.jpg、d.jpg 均未入选。", "同名与内容重复按路径区分。"],
            "citations": [
                {"source": "group:S2", "label": "未选组"},
                {"source": "photo:p003.filename", "label": "未入选照片"},
            ],
            "uncertainty": "",
        }

    def generate_memo(self, context, history, judgment, explanation):
        if context["counts"]["problems"]:
            body = (
                "一、当前状态：4 张照片、2 组连拍，1 张已选；S2 组未选交付张。\n"
                "二、交付前必须先处理：在 S2 组并排比较 c.jpg、d.jpg，选出交付张。\n"
                "三、交接给复核人：确认每组至少一张交付张后再锁定名单。\n"
                "四、边界：不验证原图真伪、拍摄质量、版权归属或客户验收。"
            )
        else:
            body = (
                "一、当前状态：2 组连拍均已选出交付张。\n"
                "二、建议：人工比对评分和构图后再确认交付。\n"
                "三、边界：不验证原图真伪、拍摄质量、版权归属或客户验收。"
            )
        return {
            "title": "选片处置备忘录（草稿）",
            "body": body,
            "citations": [{"source": "group:S1", "label": "组"}],
        }

    def propose_fields(self, text):
        return {"fields": {}}

    def test_connection(self):
        return None


def test_build_context_counts_and_excludes_paths():
    context = build_context(_problem_record())
    assert context["counts"]["group_count"] == 2
    assert len(context["counts"]["missing_groups"]) == 1
    assert context["counts"]["selected_count"] == 1
    dumped = json.dumps(context, ensure_ascii=False)
    assert "uploads" not in dumped
    assert "sha256" in dumped and len(context["photos"][0]["sha256"]) == 16


def test_run_review_uses_tool_results_and_injects_pending_notice():
    review = run_review(_problem_record(), FakeReviewModel(), model_label="fake")
    assert review["counts"]["problems"] >= 1
    assert [step["tool"] for step in review["tool_trace"]] == [
        "record_context",
        "pending_groups",
        "photo_context",
        "selection_basis",
        "finish",
    ]
    assert review["judgment"]["severity"] == "high"
    assert any(item["source"] == "photo:p003.filename" for item in review["judgment"]["citations"])
    assert "待核实" in review["memo"]["body"]
    assert "拍摄质量" in review["judgment"]["uncertainties"][-1]


def test_clean_record_finishes_after_context_without_pending_notice():
    review = run_review(_clean_record(), FakeReviewModel(), model_label="fake")
    assert [step["tool"] for step in review["tool_trace"]] == ["record_context", "finish"]
    assert review["counts"]["problems"] == 0
    assert "待核实：" not in review["memo"]["body"]
    assert "核验边界" in review["memo"]["body"]


def test_review_page_save_conflict_and_markdown(tmp_path, monkeypatch):
    store = MemoryStore()
    settings = SettingsStore(tmp_path / "settings.json")
    settings.save_ai("https://example.com/v1", "fake-model", "sk-test-1234")
    monkeypatch.setattr(web, "store", store)
    monkeypatch.setattr(web, "settings_store", settings)
    monkeypatch.setattr(web, "build_model_client", lambda config: FakeReviewModel())
    record = _problem_record()
    store.save("frame-pick", record["result"]["status"], record["fields"], record["result"], record["id"])
    client = TestClient(web.app)

    consent = client.get("/app/records/rec-ai-test/review")
    assert consent.status_code == 200
    assert "复核前确认" in consent.text

    response = client.post("/app/records/rec-ai-test/review", data={"confirm_send": "1", "config_fingerprint": _fp()}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/app/reviews/")
    review_id = response.headers["location"].rsplit("/", 1)[-1]

    page = client.get(f"/app/reviews/{review_id}")
    assert page.status_code == 200
    assert "高风险" in page.text
    assert "工具轨迹" in page.text
    assert "选片处置备忘录" in page.text
    assert page.text.count('class="review-table trace"') == 1

    body = "人工复核：先在 S2 组定片，再锁定名单。"
    saved = client.post(
        f"/app/reviews/{review_id}/memo",
        data={
            "memo_body": body,
            "expected_revision": "1",
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    page = client.get(f"/app/reviews/{review_id}?saved=1")
    assert "选片备忘录已保存" in page.text
    assert body in page.text

    stale = client.post(
        f"/app/reviews/{review_id}/memo",
        data={
            "memo_body": "旧页面这次编辑不能丢。",
            "expected_revision": "1",
        },
        follow_redirects=False,
    )
    assert stale.status_code == 409
    assert "旧页面这次编辑不能丢" in stale.text
    assert "可直接再次保存" in stale.text
    assert 'name="expected_revision" value="2"' in stale.text

    recovered = client.post(
        f"/app/reviews/{review_id}/memo",
        data={
            "memo_body": "旧页面这次编辑不能丢。",
            "expected_revision": "2",
        },
        follow_redirects=False,
    )
    assert recovered.status_code == 303

    exported = client.get(f"/app/reviews/{review_id}.md")
    assert exported.status_code == 200
    assert "旧页面这次编辑不能丢" in exported.text
    assert "photo:p003.filename" in exported.text


class FeedbackModel(FakeReviewModel):
    """同一条选片单里按上一步工具的真实返回值改选动作。"""

    def plan_trace(self, context, history):
        last = history[-1]
        if last["tool"] == "record_context":
            return {"action": "pending_groups", "args": {}, "reason": "先读待处理组"}
        if last["tool"] == "pending_groups":
            if last.get("error"):
                return {"action": "finish", "args": {}, "reason": "待处理组读取失败，停止并请人工确认"}
            unresolved = last.get("result", {}).get("unresolved_photos") or []
            if unresolved:
                return {
                    "action": "photo_context",
                    "args": {"photo_id": unresolved[0]["id"]},
                    "reason": "读到未入选照片，核对第一张",
                }
            return {"action": "selection_basis", "args": {}, "reason": "工具返回无待处理，改看交付依据"}
        return {"action": "finish", "args": {}, "reason": "资料足够"}


def test_same_planner_branches_on_controlled_tool_result(monkeypatch):
    import frame_pick.app.review as review_mod

    record = _problem_record()
    real = review_mod.execute_tool
    mode = {"value": "dirty"}

    def controlled(name, args, context):
        if name == "pending_groups":
            if mode["value"] == "error":
                raise review_mod.ReviewError("待处理组暂时不可读")
            if mode["value"] == "clean":
                return {
                    "missing_groups": [],
                    "unresolved_photos": [],
                    "missing_count": 0,
                    "unresolved_count": 0,
                    "summary": "每组都已选出交付张。",
                }
        return real(name, args, context)

    monkeypatch.setattr(review_mod, "execute_tool", controlled)
    model = FeedbackModel()

    dirty = run_review(record, model, model_label="fake-model")
    assert dirty["tool_trace"][1]["tool"] == "pending_groups"
    assert dirty["tool_trace"][2]["tool"] == "photo_context"
    assert dirty["tool_trace"][2]["args"]["photo_id"] == dirty["tool_trace"][1]["result"]["unresolved_photos"][0]["id"]

    mode["value"] = "clean"
    clean = run_review(record, model, model_label="fake-model")
    assert clean["tool_trace"][1]["result"]["unresolved_photos"] == []
    assert clean["tool_trace"][2]["tool"] == "selection_basis"

    mode["value"] = "error"
    failed = run_review(record, model, model_label="fake-model")
    assert "不可读" in failed["tool_trace"][1]["error"]
    assert failed["tool_trace"][2]["tool"] == "finish"
    assert "读取失败" in failed["tool_trace"][2]["summary"]
