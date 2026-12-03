"""FastAPI + Jinja 页面装配。"""
from __future__ import annotations

import csv
import io
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from frame_pick.adapters import media
from frame_pick.adapters.db import RevisionConflict, init_db, store
from frame_pick.adapters.model_api import OpenAICompatibleClient
from frame_pick.app import review_task
from frame_pick.app.assistant import generate_draft
from frame_pick.app.review import ReviewError, review_markdown
from frame_pick.app.service import execute
from frame_pick.domain.reconcile import DomainError
from frame_pick.domain.selection import apply_decision, build_result, finalize
from frame_pick.iface.config import PRODUCT
from frame_pick.iface.settings_store import SettingsError, SettingsStore
from frame_pick.ports.model_client import ModelClient, ModelError

ROOT = Path(__file__).resolve().parents[2]
SETTINGS_PATH = Path(os.environ.get("FRAME_PICK_SETTINGS", str(ROOT / "data" / "settings.json")))
SLUG = PRODUCT.get("slug") or PRODUCT.get("repo") or "frame-pick"
KIND = PRODUCT.get("kind") or SLUG
settings_store = SettingsStore(SETTINGS_PATH)
TEMPLATES = Jinja2Templates(directory=str(ROOT / "templates"))
TEMPLATES.env.globals["config_fingerprint"] = (
    lambda: review_task.config_fingerprint(settings_store.ai_config() or {})
)
TEMPLATES.env.globals["current_destination"] = lambda: review_task.destination_label(settings_store.ai_config() or {})
TEMPLATES.env.globals["current_model"] = lambda: (settings_store.ai_config() or {}).get("model", "")
TEMPLATES.env.globals["p"] = PRODUCT
try:
    _dist_version = __import__("importlib.metadata", fromlist=["version"]).version
    PRODUCT["version"] = _dist_version(PRODUCT.get("slug") or PRODUCT["name"].lower())
except Exception:
    pass

app = FastAPI(title=PRODUCT["name"])
app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")
app.mount("/sample-media", StaticFiles(directory=str(media.SAMPLE_DIR)), name="sample-media")
init_db()


def load_settings() -> dict[str, Any]:
    return settings_store.read()


def save_settings(display_name: str, unit: str) -> None:
    settings_store.save_profile(display_name, unit)


def build_model_client(config: dict[str, str]) -> ModelClient:
    return OpenAICompatibleClient(
        config["base_url"],
        config["model"],
        config["api_key"],
        ROOT / "prompts" / f"{SLUG}_extract.md",
    )


def _save_draft(text: str) -> dict[str, Any]:
    config = settings_store.ai_config()
    if config is None:
        raise SettingsError("尚未保存完整的 Base URL、模型名和 Key")
    draft = generate_draft(text, build_model_client(config), PRODUCT["fields"], config["model"])
    draft_id = uuid4().hex[:12]
    store.save("assistant-draft", "draft", draft["fields"], draft, draft_id)
    draft["draft_id"] = draft_id
    return draft


def _new_photo_record(photos: list[dict[str, Any]], source: str, archive_name: str,
                      record_id: str | None = None) -> dict[str, Any]:
    record_id = record_id or uuid4().hex[:12]
    result = build_result(photos, source=source, archive_name=archive_name, revision=1)
    fields = {
        "source": source,
        "archive_name": archive_name,
        "photo_count": len(photos),
        "paths": "\n".join(p["path"] for p in photos),
    }
    store.save(KIND, result["status"], fields, result, record_id)
    return {"id": record_id, "result": result}


def _workbench_context(request: Request, error: str = "", draft: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "values": draft["fields"] if draft else {},
        "records": store.list(KIND, 8),
        "draft": draft,
        "error": error,
    }


@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    photos = media.sample_photos()
    sample = build_result(photos, source="内置样例", archive_name="frame-pick-v0.1.3-sample.zip")
    sample_photos = [group["photos"][0] for group in sample["groups"]]
    return TEMPLATES.TemplateResponse(request, "landing.html", {"sample": sample, "sample_photos": sample_photos})


@app.get("/app", response_class=HTMLResponse)
def workbench(request: Request):
    draft = None
    draft_id = request.query_params.get("draft")
    if draft_id:
        rec = store.get(draft_id)
        if rec and rec["kind"] == "assistant-draft":
            draft = rec
    return TEMPLATES.TemplateResponse(request, "index.html", _workbench_context(request, draft=draft))


@app.post("/app/import")
async def import_photos(request: Request, archive: UploadFile = File(...)):
    filename = archive.filename or "photos.zip"
    if not filename.lower().endswith(".zip"):
        return TEMPLATES.TemplateResponse(request, "index.html",
                                         _workbench_context(request, "只支持 ZIP；请把照片按目录打包后上传。"),
                                         status_code=400)
    record_id = uuid4().hex[:12]
    tmp = ROOT / "data" / "tmp" / f"{record_id}.zip"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with tmp.open("wb") as out:
            while chunk := await archive.read(1024 * 1024):
                total += len(chunk)
                if total > media.MAX_ARCHIVE_BYTES:
                    raise media.MediaError("ZIP 超过 80 MB")
                out.write(chunk)
        photos = media.import_archive(tmp, record_id)
        rec = _new_photo_record(photos, "上传 ZIP", filename, record_id)
    except (media.MediaError, OSError) as exc:
        return TEMPLATES.TemplateResponse(request, "index.html", _workbench_context(request, str(exc)),
                                         status_code=400)
    finally:
        tmp.unlink(missing_ok=True)
    return RedirectResponse(f"/app/records/{rec['id']}", status_code=303)


@app.post("/app/sample")
def import_sample(request: Request):
    record_id = uuid4().hex[:12]
    try:
        photos = media.import_sample(record_id)
    except media.MediaError as exc:
        return TEMPLATES.TemplateResponse(request, "index.html", _workbench_context(request, str(exc)), status_code=400)
    rec = _new_photo_record(photos, "内置样例", "frame-pick-v0.1.3-sample.zip", record_id)
    return RedirectResponse(f"/app/records/{rec['id']}", status_code=303)


@app.get("/app/records", response_class=HTMLResponse)
def record_list(request: Request):
    return TEMPLATES.TemplateResponse(request, "list.html", {"records": store.list(KIND, 40)})


@app.get("/app/records/{record_id}.md", response_class=PlainTextResponse)
def export_md(record_id: str):
    rec = store.get(record_id)
    if rec is None:
        return PlainTextResponse("记录不存在", status_code=404)
    return PlainTextResponse(_markdown(rec), media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{record_id}.md"'})


@app.get("/app/records/{record_id}.csv", response_class=PlainTextResponse)
def export_csv(record_id: str):
    rec = store.get(record_id)
    if rec is None:
        return PlainTextResponse("记录不存在", status_code=404)
    content = rec["result"].get("artifact", {}).get("content", "")
    if not content:
        rows = [{"label": m["label"], "value": m["value"]} for m in rec["result"].get("metrics", [])]
        out = io.StringIO()
        w = csv.DictWriter(out, fieldnames=["label", "value"])
        w.writeheader()
        w.writerows(rows)
        content = out.getvalue()
    return PlainTextResponse(content, media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{record_id}.csv"'})


@app.get("/app/records/{record_id}", response_class=HTMLResponse)
def record_detail(request: Request, record_id: str, notice: str = "", error: str = ""):
    rec = store.get(record_id)
    if rec is None:
        return PlainTextResponse("记录不存在", status_code=404)
    return TEMPLATES.TemplateResponse(request, "record.html", {"rec": rec, "notice": notice, "error": error})


def _record_or_none(record_id: str) -> dict[str, Any] | None:
    rec = store.get(record_id)
    if rec is None or rec["kind"] != KIND:
        return None
    return rec


def _photo_record(record_id: str) -> dict[str, Any] | None:
    rec = _record_or_none(record_id)
    if rec is None or not rec["result"].get("photos"):
        return None
    return rec


def _review_view(request: Request, rec: dict[str, Any] | None, review: dict[str, Any] | None,
                 error: str = "", saved: bool = False, status_code: int = 200) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(request, "review.html", {
        "rec": rec,
        "review": review,
        "ai": settings_store.ai_view(),
        "error": error,
        "saved": saved,
    }, status_code=status_code)


@app.post("/app/records/{record_id}/decide")
def decide(request: Request, record_id: str, photo_id: str = Form(...), action: str = Form(...),
           rating: int = Form(0), expected_revision: int = Form(0)):
    rec = _record_or_none(record_id)
    if rec is None:
        return PlainTextResponse("记录不存在", status_code=404)
    try:
        result = apply_decision(rec["result"], photo_id, action, rating)
    except DomainError as exc:
        return TEMPLATES.TemplateResponse(request, "record.html",
                                         {"rec": rec, "notice": "", "error": str(exc)}, status_code=400)
    try:
        store.update(record_id, KIND, result["status"], result, expected_revision if expected_revision else None)
    except RevisionConflict:
        return TEMPLATES.TemplateResponse(request, "record.html",
                                         {"rec": rec, "notice": "",
                                          "error": "页面已更新，请刷新后再提交"}, status_code=409)
    notice = "已选出交付张" if action == "select" else ("已取消选择" if action == "unselect" else f"评分 {rating} 已保存")
    return RedirectResponse(f"/app/records/{record_id}?notice={quote(notice)}#p-{photo_id}", status_code=303)


@app.post("/app/records/{record_id}/finalize")
def confirm_delivery(request: Request, record_id: str, expected_revision: int = Form(0)):
    rec = _record_or_none(record_id)
    if rec is None:
        return PlainTextResponse("记录不存在", status_code=404)
    try:
        result = finalize(rec["result"])
    except DomainError as exc:
        return TEMPLATES.TemplateResponse(request, "record.html",
                                         {"rec": rec, "notice": "", "error": str(exc)}, status_code=400)
    try:
        store.update(record_id, KIND, result["status"], result, expected_revision if expected_revision else None)
    except RevisionConflict:
        return TEMPLATES.TemplateResponse(request, "record.html",
                                         {"rec": rec, "notice": "",
                                          "error": "页面已更新，请刷新后再提交"}, status_code=409)
    return RedirectResponse(f"/app/records/{record_id}?notice={quote('已确认交付，名单已锁定')}", status_code=303)


@app.get("/app/records/{record_id}/review", response_class=HTMLResponse)
def review_page(request: Request, record_id: str):
    rec = _photo_record(record_id)
    if rec is None:
        return PlainTextResponse("选片记录不存在", status_code=404)
    return _review_view(request, rec, None)


@app.post("/app/records/{record_id}/review")
def review_run(request: Request, record_id: str, confirm_send: str = Form(""), config_fingerprint: str = Form("")):
    rec = _photo_record(record_id)
    if rec is None:
        return PlainTextResponse("选片记录不存在", status_code=404)
    if confirm_send != "1":
        return _review_view(request, rec, None, error="请先勾选确认发送范围，再让模型复核。", status_code=400)
    config = settings_store.ai_config()
    if config is None or config_fingerprint != review_task.config_fingerprint(config):
        return PlainTextResponse("确认页已过期；请重新打开确认页后再发送。", status_code=409)
    if config is None:
        return _review_view(
            request, rec, None,
            error="尚未保存完整的 Base URL、模型名和 Key；请先到模型设置，或继续手工选片。",
        )
    try:
        token = str(rec.get("created_at") or record_id)
        state = review_task.new_task(rec, config, f"review:{record_id}:{token}", token)
        state, _created = review_task.create_task(state)
        if state["status"] != "done":
            state = _drive_task(state, rec, config)
        if state["status"] != "done":
            return RedirectResponse(f"/app/review-tasks/{state['task_id']}", status_code=303)
        return RedirectResponse(f"/app/reviews/{_save_completed_review(state)}", status_code=303)
    except (ModelError, ReviewError, SettingsError) as exc:
        message = exc.message if isinstance(exc, ModelError) else str(exc)
        return _review_view(request, rec, None, error=message, status_code=400)


def _drive_task(state: dict[str, Any], rec: dict[str, Any], config: dict[str, str]) -> dict[str, Any]:
    def save(st: dict[str, Any], expected: int) -> None:
        review_task.save_task(st, expected)

    state = review_task.drive(state, rec, build_model_client(config), config, save)
    if state["status"] == "done" and not state.get("review_id"):
        _save_completed_review(state)
        return state
    expected = int(state["version"])
    state["version"] = expected + 1
    review_task.save_task(state, expected)
    return state


def _save_completed_review(state: dict[str, Any]) -> str:
    if state.get("review_id"):
        return str(state["review_id"])
    review = dict(state.get("result") or {})
    review_id = f"review-{state['task_id']}"
    store.save(
        "frame-review", "draft",
        {"source_record_id": state["run_id"], "revision": 1},
        review, review_id,
    )
    expected = int(state["version"])
    state["version"] = expected + 1
    state["review_id"] = review_id
    review_task.save_task(state, expected)
    return review_id


@app.get("/app/review-tasks/{task_id}", response_class=HTMLResponse)
def review_task_page(request: Request, task_id: str):
    state = review_task.get_task(task_id)
    if state is None:
        return PlainTextResponse("复核任务不存在", status_code=404)
    return TEMPLATES.TemplateResponse(request, "review_task.html", {"task": state})


@app.post("/app/review-tasks/{task_id}/advance")
def review_task_advance(task_id: str):
    state = review_task.get_task(task_id)
    if state is None:
        return RedirectResponse("/app/records", status_code=303)
    rec = _photo_record(str(state["run_id"]))
    config = settings_store.ai_config()
    if rec is None or config is None:
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    if state["status"] == "done":
        return RedirectResponse(f"/app/reviews/{_save_completed_review(state)}", status_code=303)
    if state["status"] in ("paused", "failed"):
        try:
            review_task.resume_task(state)
        except review_task.TaskConflict:
            pass
        state = review_task.get_task(task_id) or state
    try:
        state = _drive_task(state, rec, config)
    except review_task.TaskConflict:
        state = review_task.get_task(task_id) or state
    if state["status"] == "done":
        return RedirectResponse(f"/app/reviews/{_save_completed_review(state)}", status_code=303)
    return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)


@app.post("/app/review-tasks/{task_id}/cancel")
def review_task_cancel(task_id: str):
    state = review_task.get_task(task_id)
    if state is not None and state["status"] in ("running", "paused", "failed"):
        try:
            review_task.cancel_task(state, int(state["version"]))
        except review_task.TaskConflict:
            pass
    return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)


@app.post("/app/review-tasks/{task_id}/reconfirm")
def review_task_reconfirm(task_id: str, config_fingerprint: str = Form("")):
    state = review_task.get_task(task_id)
    if state is None:
        return RedirectResponse("/app/records", status_code=303)
    config = settings_store.ai_config()
    if config is None:
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    if state["status"] != "config_changed":
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    if config_fingerprint != review_task.config_fingerprint(config):
        return PlainTextResponse("确认页已过期；请重新打开任务页后再确认。", status_code=409)
    expected = int(state["version"])
    state["version"] = expected + 1
    state["status"] = "running"
    state["config_fingerprint"] = review_task.config_fingerprint(config)
    state["destination"] = review_task.destination_label(config)
    state["model_label"] = config["model"]
    state["deadline_at"] = (datetime.now(timezone.utc) + review_task.TASK_TTL).isoformat()
    state["last_error"] = ""
    review_task.save_task(state, expected)
    return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)


@app.post("/app/review-tasks/{task_id}/resume")
def review_task_resume(task_id: str):
    state = review_task.get_task(task_id)
    if state is not None:
        try:
            review_task.resume_task(state)
        except review_task.TaskConflict:
            pass
    return review_task_advance(task_id)


@app.get("/app/reviews/{review_id}.md", response_class=PlainTextResponse)
def review_export_md(review_id: str):
    review = store.get_review(review_id)
    if review is None:
        return PlainTextResponse("AI 复核记录不存在", status_code=404)
    return PlainTextResponse(review_markdown(review), media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{review_id}.md"'})


@app.get("/app/reviews/{review_id}", response_class=HTMLResponse)
def review_detail(request: Request, review_id: str, saved: int = 0):
    review = store.get_review(review_id)
    if review is None:
        return PlainTextResponse("AI 复核记录不存在", status_code=404)
    rec = _photo_record(str(review["result"].get("source_record_id", "")))
    if rec is None:
        return PlainTextResponse("原选片记录不存在", status_code=404)
    return _review_view(request, rec, review, saved=bool(saved))


@app.post("/app/reviews/{review_id}/memo")
def review_save_memo(request: Request, review_id: str, memo_body: str = Form(""), expected_revision: int = Form(...)):
    review = store.get_review(review_id)
    if review is None:
        return PlainTextResponse("AI 复核记录不存在", status_code=404)
    body = memo_body.strip()
    if not body:
        return PlainTextResponse("选片备忘录不能为空", status_code=400)
    result = review["result"]
    result["memo"]["body"] = body[:6000]
    result["memo"]["edited_at"] = datetime.now(timezone.utc).isoformat()
    try:
        store.update_review(review_id, body, expected_revision, result["memo"]["edited_at"])
    except RevisionConflict as exc:
        current = store.get_review(review_id)
        if current is None:
            return PlainTextResponse("AI 复核记录不存在", status_code=404)
        rec = _photo_record(str(current["result"].get("source_record_id", "")))
        if rec is None:
            return PlainTextResponse("原选片记录不存在", status_code=404)
        current["result"]["memo"]["body"] = body[:6000]
        return _review_view(
            request, rec, current,
            error=f"{exc}；你刚才的编辑已保留，可直接再次保存。",
            status_code=409,
        )
    return RedirectResponse(f"/app/reviews/{review_id}?saved=1", status_code=303)


@app.get("/media/{record_id}/{photo_id}.jpg")
def photo_thumb(record_id: str, photo_id: str):
    rec = _record_or_none(record_id)
    if rec is None or not any(p["id"] == photo_id for p in rec["result"].get("photos", [])):
        return PlainTextResponse("照片不存在", status_code=404)
    try:
        path = media.thumbnail_path(record_id, photo_id)
    except media.MediaError:
        return PlainTextResponse("照片地址无效", status_code=404)
    if not path.is_file():
        return PlainTextResponse("缩略图不存在", status_code=404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/photo/{record_id}/{photo_id}")
def photo_original(record_id: str, photo_id: str):
    rec = _record_or_none(record_id)
    if rec is None:
        return PlainTextResponse("记录不存在", status_code=404)
    photo = next((p for p in rec["result"].get("photos", []) if p["id"] == photo_id), None)
    if photo is None:
        return PlainTextResponse("照片不存在", status_code=404)
    try:
        path = media.original_path(record_id, photo["path"])
    except media.MediaError:
        return PlainTextResponse("照片地址无效", status_code=404)
    if not path.is_file():
        return PlainTextResponse("原图不存在", status_code=404)
    media_type = mimetypes.guess_type(photo["path"])[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type)


@app.post("/app/run")
async def run_product(request: Request):
    form = await request.form()
    fields: dict[str, Any] = {}
    for item in PRODUCT["fields"]:
        name = item["name"]
        if item.get("type") == "file":
            upload = form.get(name)
            if isinstance(upload, UploadFile) and upload.filename:
                fields[name] = {"filename": upload.filename, "size": 0}
            else:
                fields[name] = ""
        else:
            fields[name] = str(form.get(name, ""))
    try:
        data = execute(fields)
        store.save(KIND, data["status"], data["fields"], data["result"], data["id"])
    except DomainError as exc:
        return TEMPLATES.TemplateResponse(request, "index.html", _workbench_context(request, str(exc)), status_code=400)
    return RedirectResponse(f"/app/records/{data['id']}", status_code=303)


def _markdown(rec: dict[str, Any]) -> str:
    lines = [f"# {rec['result']['title']}", "", rec["result"]["summary"], ""]
    for m in rec["result"].get("metrics", []):
        lines.append(f"- **{m['label']}**：{m['value']}")
    for section in rec["result"].get("sections", []):
        lines += ["", f"## {section['heading']}"]
        if section.get("type") == "table":
            lines.append("| " + " | ".join(section["columns"]) + " |")
            lines.append("| " + " | ".join("---" for _ in section["columns"]) + " |")
            for row in section["rows"]:
                lines.append("| " + " | ".join(str(v) for v in row) + " |")
        elif section.get("type") == "list":
            for item in section.get("items", []):
                lines.append(f"- {item}")
        else:
            lines.append(section.get("text", ""))
    return "\n".join(lines) + "\n"


@app.get("/app/assistant")
def assistant_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "assistant.html", {"p": PRODUCT, "ai": settings_store.ai_view(), "text": "", "proposal": None, "draft_id": "", "error": ""})


@app.post("/app/assistant")
def assistant_run(request: Request, text: str = Form("")):
    ai = settings_store.ai_view()
    try:
        draft = _save_draft(text)
    except SettingsError as exc:
        return TEMPLATES.TemplateResponse(request, "assistant.html", {"p": PRODUCT, "ai": ai, "text": text, "proposal": None, "draft_id": "", "error": str(exc)})
    except ModelError as exc:
        return TEMPLATES.TemplateResponse(request, "assistant.html", {"p": PRODUCT, "ai": ai, "text": text, "proposal": None, "draft_id": "", "error": exc.message})
    return TEMPLATES.TemplateResponse(request, "assistant.html", {"p": PRODUCT, "ai": ai, "text": text, "proposal": draft, "draft_id": draft["draft_id"], "error": ""})


@app.get("/app/me", response_class=HTMLResponse)
def me(request: Request):
    return TEMPLATES.TemplateResponse(request, "me.html", {"settings": load_settings()})


@app.get("/app/settings")
def settings_page(request: Request, saved: int = 0):
    return TEMPLATES.TemplateResponse(request, "settings.html", {"p": PRODUCT, "settings": load_settings(), "ai": settings_store.ai_view(), "saved": bool(saved)})


@app.post("/app/settings")
def save_profile(display_name: str = Form("本机用户"), unit: str = Form("件")):
    save_settings(display_name, unit)
    return RedirectResponse("/app/settings?saved=1", status_code=303)


@app.get("/app/settings/ai")
def ai_settings_page(request: Request, saved: int = 0):
    return TEMPLATES.TemplateResponse(request, "settings_ai.html", {"p": PRODUCT, "ai": settings_store.ai_view(), "error": "", "saved": bool(saved)})


@app.post("/app/settings/ai")
def save_ai(base_url: str = Form(""), model: str = Form(""), api_key: str = Form("")):
    settings_store.save_ai(base_url, model, api_key)
    return RedirectResponse("/app/settings/ai?saved=1", status_code=303)


@app.post("/app/settings/ai/test")
def test_ai(request: Request):
    config = settings_store.ai_config()
    if config is None:
        return TEMPLATES.TemplateResponse(request, "settings_ai.html", {"p": PRODUCT, "ai": settings_store.ai_view(), "error": "先保存 Base URL、模型名和 Key，再测试", "saved": False})
    try:
        build_model_client(config).test_connection()
    except (ModelError, SettingsError) as exc:
        message = exc.message if isinstance(exc, ModelError) else str(exc)
        settings_store.mark_test(False, message)
        return TEMPLATES.TemplateResponse(request, "settings_ai.html", {"p": PRODUCT, "ai": settings_store.ai_view(), "error": message, "saved": False})
    settings_store.mark_test(True)
    return RedirectResponse("/app/settings/ai?saved=1", status_code=303)


@app.post("/app/settings/ai/delete-key")
def delete_ai_key():
    settings_store.delete_key()
    return RedirectResponse("/app/settings/ai?saved=1", status_code=303)


@app.get("/help", response_class=HTMLResponse)
def help_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "help.html", {})




