"""AI 选片复核：判断、解释、选片备忘录，以及读取工具结果的有限规划。

模型只读应用层整理过的照片清单、组分布、评分选择和指标。组、已选、同名、
内容重复、未选组由领域层计算；工具不接受任意路径、原图、网络地址或未登记动作。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, ValidationError

from frame_pick.ports.model_client import ModelClient, ModelError

MAX_STEPS = 5
MAX_TEXT = 6000
LIMITS = "只核对本次导入清单内照片与选择状态，不验证原图真伪、拍摄质量、版权归属或客户验收；原图只读，不删除或覆盖。"
ALLOWED_TOOLS = {
    "record_context": "读取本次选片单的状态、照片/组/已选/重复和指标；无参数。",
    "pending_groups": "读取尚未选出交付张的连拍组和未入选照片；无参数。",
    "photo_context": "读取一张清单内照片的组、路径、评分、入选和同名/重复标记；参数只能是本次表中的 photo_id。",
    "selection_basis": "按领域层结果汇总未选组、同名/重复照片和可交付前置条件；无参数。",
}


class ReviewError(ValueError):
    """用户可读的复核失败；页面保留原记录并给重试/手工处理入口。"""


class Citation(BaseModel):
    source: str = Field(default="", max_length=120)
    label: str = Field(default="", max_length=160)
    value: str = Field(default="", max_length=240)


class Judgment(BaseModel):
    severity: Literal["none", "low", "medium", "high"]
    categories: list[str] = Field(default_factory=list, max_length=8)
    rationale: str = Field(min_length=1, max_length=2000)
    citations: list[Citation] = Field(default_factory=list, max_length=12)
    uncertainties: list[str] = Field(default_factory=list, max_length=8)


class Explanation(BaseModel):
    summary: str = Field(min_length=1, max_length=2000)
    points: list[str] = Field(default_factory=list, max_length=8)
    citations: list[Citation] = Field(default_factory=list, max_length=12)
    uncertainty: str = Field(default="", max_length=600)


class Memo(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=MAX_TEXT)
    citations: list[Citation] = Field(default_factory=list, max_length=12)


class PlanDecision(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=600)


def _text(value: Any, limit: int = 240) -> str:
    return str(value if value is not None else "")[:limit]


def _photo_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for photo in result.get("photos", []):
        rows.append(
            {
                "id": _text(photo.get("id"), 24),
                "filename": _text(photo.get("filename"), 200),
                "path": _text(photo.get("path"), 500),
                "group": _text(photo.get("group"), 80),
                "rating": int(photo.get("rating", 0) or 0),
                "selected": bool(photo.get("selected", False)),
                "same_name": bool(photo.get("same_name", False)),
                "same_content": bool(photo.get("same_content", False)),
                "sha256": _text(photo.get("sha256"), 16),
            }
        )
    return rows


def _group_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for group in result.get("groups", []):
        photos = group.get("photos", [])
        selected = [_text(p.get("filename"), 200) for p in photos if p.get("selected")]
        rows.append(
            {
                "name": _text(group.get("name"), 80),
                "count": len(photos),
                "selected_count": int(group.get("selected_count", len(selected))),
                "selected_files": selected,
            }
        )
    return rows


def _counts(photos: list[dict[str, Any]], groups: list[dict[str, Any]]) -> dict[str, Any]:
    missing_groups = [g["name"] for g in groups if g["selected_count"] == 0]
    unresolved = [p["id"] for p in photos if not p["selected"]]
    duplicate_names = sum(1 for p in photos if p["same_name"])
    duplicate_content = sum(1 for p in photos if p["same_content"])
    return {
        "photo_count": len(photos),
        "group_count": len(groups),
        "selected_count": sum(1 for p in photos if p["selected"]),
        "duplicate_names": duplicate_names,
        "duplicate_content": duplicate_content,
        "missing_groups": missing_groups,
        "unresolved_count": len(unresolved),
        "problems": len(missing_groups) + duplicate_names + duplicate_content,
    }


def build_context(record: dict[str, Any], *, include_notes: bool = False) -> dict[str, Any]:
    """只发送复核所需的业务字段；原图目录、上传文件、Key 和设置不进模型。"""
    result = record.get("result") or {}
    fields = record.get("fields") or {}
    photos = _photo_rows(result)
    groups = _group_rows(result)
    counts = _counts(photos, groups)
    metrics = [
        {"label": _text(item.get("label"), 40), "value": _text(item.get("value"), 80)}
        for item in result.get("metrics", [])
    ]
    issues: list[dict[str, Any]] = []
    for name in counts["missing_groups"]:
        issues.append({"code": "missing_pick", "group": name, "message": "该连拍组尚未选出交付张"})
    for photo in photos:
        if photo["same_name"]:
            issues.append(
                {
                    "code": "same_name",
                    "photo_id": photo["id"],
                    "group": photo["group"],
                    "message": "同名文件，按完整路径区分，不合并、不覆盖",
                }
            )
        if photo["same_content"]:
            issues.append(
                {
                    "code": "same_content",
                    "photo_id": photo["id"],
                    "group": photo["group"],
                    "message": "内容相同的照片，保留独立记录",
                }
            )
    return {
        "record_id": _text(record.get("id"), 40),
        "title": _text(result.get("title", "照片选片单"), 160),
        "status": _text(result.get("status"), 20),
        "finalized": bool(result.get("finalized", False)),
        "summary": _text(result.get("summary"), 2000),
        "source": {
            "archive": _text(fields.get("archive_name", "上传 ZIP"), 240),
            "source": _text(fields.get("source", "上传"), 120),
        },
        "photos": photos,
        "groups": groups,
        "issues": issues,
        "metrics": metrics,
        "counts": counts,
        "allowed_tools": ALLOWED_TOOLS,
        "limits": LIMITS,
        "notes_included": include_notes,
    }


def _tool_record_context(context: dict[str, Any]) -> dict[str, Any]:
    counts = context["counts"]
    return {
        "summary": context["summary"],
        "status": context["status"],
        "finalized": context["finalized"],
        "source": context["source"],
        "counts": counts,
        "metrics": context["metrics"],
        "quick_summary": (
            f"共 {counts['photo_count']} 张照片、{counts['group_count']} 组连拍，"
            f"{counts['selected_count']} 张已选；{len(counts['missing_groups'])} 组未选交付张，"
            f"{counts['duplicate_names']} 张同名、{counts['duplicate_content']} 张内容重复。"
        ),
    }


def _tool_pending_groups(context: dict[str, Any]) -> dict[str, Any]:
    missing = [g for g in context["groups"] if g["selected_count"] == 0]
    unresolved = [p for p in context["photos"] if not p["selected"]]
    return {
        "missing_groups": missing,
        "unresolved_photos": unresolved,
        "missing_count": len(missing),
        "unresolved_count": len(unresolved),
        "summary": (
            f"{len(missing)} 组尚未选出交付张，{len(unresolved)} 张未入选。"
            if missing or unresolved
            else "每组都已选出交付张。"
        ),
    }


def _tool_photo_context(context: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    if set(args) - {"photo_id"}:
        raise ReviewError("photo_context 只接受 photo_id 参数")
    photo_id = _text(args.get("photo_id"), 24).strip()
    if not photo_id:
        raise ReviewError("photo_context 需要本次清单中的 photo_id")
    item = next((row for row in context["photos"] if row["id"] == photo_id), None)
    if item is None:
        raise ReviewError("照片不在本次选片清单中，不能读取任意文件")
    meanings = {
        True: "已选为本组交付张。",
        False: "未选为本组交付张。",
    }
    return {
        "id": item["id"],
        "filename": item["filename"],
        "path": item["path"],
        "group": item["group"],
        "rating": item["rating"],
        "selected": item["selected"],
        "same_name": item["same_name"],
        "same_content": item["same_content"],
        "meaning": meanings[item["selected"]],
        "summary": f"{item['filename']}（{item['group']}）：{'已选' if item['selected'] else '未选'}",
    }


def _tool_selection_basis(context: dict[str, Any]) -> dict[str, Any]:
    counts = context["counts"]
    blocking_groups = counts["missing_groups"]
    actions: list[str] = []
    if blocking_groups:
        actions.append("未选出交付张的组先在并排比较中定片，确认前不要锁定交付名单。")
    if counts["duplicate_names"]:
        actions.append("同名文件按完整路径区分，确认是否为同一镜头误传；不合并、不覆盖。")
    if counts["duplicate_content"]:
        actions.append("内容相同的照片保留独立记录，交付前确认是否重复入选。")
    if counts["problems"] == 0:
        actions.append("每组均已选出交付张；仍建议人工比对评分和构图后再确认交付。")
    return {
        "safe_to_finalize": len(blocking_groups) == 0,
        "blocking_groups": blocking_groups,
        "actions": actions,
        "limits": LIMITS,
        "summary": (
            f"还有 {len(blocking_groups)} 组未选交付张，{counts['duplicate_names']} 张同名、"
            f"{counts['duplicate_content']} 张内容重复；不能直接确认交付。"
            if counts["problems"]
            else f"{counts['group_count']} 组均已选出交付张；可进入人工比对后再锁定。"
        ),
        "note": "组、已选、同名、内容重复和未选组由领域层按本次清单计算；模型只解释和起草建议。",
    }


def execute_tool(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if name not in ALLOWED_TOOLS:
        raise ReviewError(f"未登记的工具：{name}")
    if not isinstance(args, dict):
        raise ReviewError("工具参数必须是对象")
    if name != "photo_context" and args:
        raise ReviewError(f"{name} 不接受参数")
    if name == "record_context":
        return _tool_record_context(context)
    if name == "pending_groups":
        return _tool_pending_groups(context)
    if name == "photo_context":
        return _tool_photo_context(context, args)
    if name == "selection_basis":
        return _tool_selection_basis(context)
    raise ReviewError(f"未登记的工具：{name}")


def _resolve_source(
    context: dict[str, Any],
    history: list[dict[str, Any]],
    source: str,
) -> tuple[str, str] | None:
    source = source.strip()
    if source == "summary":
        return "选片摘要", context["summary"]
    if source.startswith("metric:"):
        label = source.split(":", 1)[1]
        metric = next((item for item in context["metrics"] if item["label"] == label), None)
        if metric is None:
            return None
        return f"指标 · {label}", metric["value"]
    if source.startswith("photo:"):
        rest = source.split(":", 1)[1]
        if "." not in rest:
            return None
        photo_id, field = rest.rsplit(".", 1)
        item = next((row for row in context["photos"] if row["id"] == photo_id), None)
        if item is None or field not in item:
            return None
        return f"照片 {item['filename']} · {field}", str(item[field])
    if source.startswith("group:"):
        name = source.split(":", 1)[1]
        group = next((row for row in context["groups"] if row["name"] == name), None)
        if group is None:
            return None
        return f"连拍组 {name}", f"{group['count']} 张，{group['selected_count']} 已选"
    if source.startswith("tool:"):
        try:
            step_no = int(source.split(":", 1)[1])
        except ValueError:
            return None
        step = next((item for item in history if int(item.get("step", 0)) == step_no), None)
        if step is None or step.get("error"):
            return None
        return f"工具 {step['tool']} 第 {step_no} 步", str(step.get("summary") or "")[:200]
    return None


def _normalize_citations(
    context: dict[str, Any],
    history: list[dict[str, Any]],
    raw: list[Citation],
) -> tuple[list[dict[str, str]], list[str]]:
    citations: list[dict[str, str]] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for citation in raw:
        source = citation.source.strip()
        if not source or source in seen:
            continue
        resolved = _resolve_source(context, history, source)
        if resolved is None:
            dropped.append(source)
            continue
        label, value = resolved
        citations.append({"source": source, "label": label, "value": value})
        seen.add(source)
    return citations, dropped


SEVERITY_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}


def _floor_severity(counts: dict[str, Any]) -> str:
    if counts["missing_groups"]:
        return "high"
    if counts["duplicate_names"] or counts["duplicate_content"]:
        return "medium"
    return "none"


def _parse_judgment(
    payload: dict[str, Any],
    context: dict[str, Any],
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        judgment = Judgment.model_validate(payload)
    except ValidationError as exc:
        raise ReviewError(f"模型判断字段不符合约定：{exc.errors()[0].get('msg', '校验失败')}") from None
    citations, dropped = _normalize_citations(context, history, judgment.citations)
    counts = context["counts"]
    floor = _floor_severity(counts)
    severity: str = judgment.severity
    if counts["problems"] and SEVERITY_RANK[severity] < SEVERITY_RANK[floor]:
        severity = floor
    uncertainties = [str(item)[:400] for item in judgment.uncertainties] + [f"来源未定位：{item}" for item in dropped]
    if counts["problems"]:
        note = (
            f"本次有 {len(counts['missing_groups'])} 组未选交付张、{counts['duplicate_names']} 张同名、"
            f"{counts['duplicate_content']} 张内容重复，未通过交付前检查"
        )
        if not any("未选" in item or "重复" in item for item in uncertainties):
            uncertainties.append(note)
    if not any("拍摄质量" in item or "版权" in item or "客户验收" in item for item in uncertainties):
        uncertainties.append(LIMITS)
    return {
        "severity": severity,
        "categories": [str(item)[:60] for item in judgment.categories],
        "rationale": judgment.rationale,
        "citations": citations,
        "uncertainties": uncertainties,
    }


def _parse_explanation(
    payload: dict[str, Any],
    context: dict[str, Any],
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        explanation = Explanation.model_validate(payload)
    except ValidationError as exc:
        raise ReviewError(f"模型解释字段不符合约定：{exc.errors()[0].get('msg', '校验失败')}") from None
    citations, dropped = _normalize_citations(context, history, explanation.citations)
    counts = context["counts"]
    fact = (
        f"领域层结果：{counts['photo_count']} 张照片、{counts['group_count']} 组连拍，"
        f"{counts['selected_count']} 张已选；{len(counts['missing_groups'])} 组未选，"
        f"{counts['duplicate_names']} 张同名、{counts['duplicate_content']} 张内容重复。"
    )
    points = [fact] + [str(item)[:500] for item in explanation.points]
    uncertainty = explanation.uncertainty
    if dropped:
        uncertainty = (uncertainty + "；" if uncertainty else "") + f"来源未定位：{', '.join(dropped)}"
    if not uncertainty:
        uncertainty = LIMITS
    return {
        "summary": explanation.summary,
        "points": points,
        "citations": citations,
        "uncertainty": uncertainty,
    }


def _parse_memo(
    payload: dict[str, Any],
    context: dict[str, Any],
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        memo = Memo.model_validate(payload)
    except ValidationError as exc:
        raise ReviewError(f"模型生成字段不符合约定：{exc.errors()[0].get('msg', '校验失败')}") from None
    citations, dropped = _normalize_citations(context, history, memo.citations)
    body = memo.body.strip()
    if not body:
        raise ReviewError("模型没有生成可保存的选片备忘录")
    counts = context["counts"]
    pending_notice = ""
    if counts["problems"]:
        pending_notice = (
            f"待核实：{len(counts['missing_groups'])} 组未选交付张、{counts['duplicate_names']} 张同名、"
            f"{counts['duplicate_content']} 张内容重复；未确认前不要锁定交付名单。"
        )
        if pending_notice not in body:
            body = (body[: MAX_TEXT - len(pending_notice) - 2].rstrip() + "\n\n" + pending_notice).strip()
    boundary = f"核验边界：{LIMITS}"
    if boundary not in body:
        body = (body[: MAX_TEXT - len(boundary) - 2].rstrip() + "\n\n" + boundary).strip()
    return {
        "title": memo.title,
        "body": body,
        "citations": citations,
        "dropped_sources": dropped,
        "pending_notice": pending_notice,
        "saved_at": "",
        "edited_at": "",
    }


def run_review(
    record: dict[str, Any],
    client: ModelClient,
    model_label: str = "",
    *,
    include_notes: bool = False,
    tool_executor: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    tool_call = tool_executor or execute_tool

    context = build_context(record, include_notes=include_notes)
    first = tool_call("record_context", {}, context)
    history: list[dict[str, Any]] = [
        {
            "step": 1,
            "tool": "record_context",
            "args": {},
            "summary": first["quick_summary"],
            "result": first,
        }
    ]
    stop_reason = "step_limit"
    for step_no in range(2, MAX_STEPS + 1):
        try:
            raw = client.plan_trace(context, history)
            decision = PlanDecision.model_validate(raw)
        except ModelError:
            raise
        except ValidationError:
            stop_reason = "invalid_action"
            break
        if decision.action == "finish":
            stop_reason = "finished"
            history.append(
                {
                    "step": step_no,
                    "tool": "finish",
                    "args": {},
                    "summary": decision.reason or "模型判断资料已足够，结束规划",
                    "result": {},
                }
            )
            break
        key = (decision.action, json.dumps(decision.args, ensure_ascii=False, sort_keys=True))
        if any(
            item["tool"] == decision.action
            and json.dumps(item.get("args", {}), ensure_ascii=False, sort_keys=True) == key[1]
            for item in history
        ):
            stop_reason = "duplicate_action"
            history.append(
                {
                    "step": step_no,
                    "tool": decision.action,
                    "args": decision.args,
                    "error": "重复调用同一工具和参数，已停止",
                    "summary": "重复动作，已停止",
                }
            )
            break
        try:
            tool_result = tool_call(decision.action, decision.args, context)
        except ReviewError as exc:
            stop_reason = "tool_error"
            history.append(
                {
                    "step": step_no,
                    "tool": decision.action,
                    "args": decision.args,
                    "error": str(exc),
                    "summary": f"工具失败：{exc}",
                }
            )
            continue
        history.append(
            {
                "step": step_no,
                "tool": decision.action,
                "args": decision.args,
                "summary": str(tool_result.get("summary") or "工具返回结果"),
                "result": tool_result,
            }
        )
        stop_reason = "max_steps"
    if stop_reason == "step_limit":
        stop_reason = "max_steps"

    judgment = _parse_judgment(client.judge_trace(context, history), context, history)
    explanation = _parse_explanation(client.explain_trace(context, history, judgment), context, history)
    memo = _parse_memo(client.generate_memo(context, history, judgment, explanation), context, history)
    severity_label = {
        "none": "无风险",
        "low": "低风险",
        "medium": "中风险",
        "high": "高风险",
    }.get(judgment["severity"], judgment["severity"])
    counts = context["counts"]
    return {
        "mode": "frame-review",
        "source_record_id": context["record_id"],
        "source": context["source"],
        "title": f"选片复核 · {context['source']['archive']}",
        "status": context["status"],
        "status_label": "已锁定" if context["finalized"] else "待确认交付",
        "revision": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model_label": model_label,
        "sent_scope": {
            "include_notes": include_notes,
            "fields": "记录 ID、压缩包名、选片摘要、指标、照片组/文件/路径/评分/入选/同名重复标记和工具返回",
            "excluded": "原图绝对路径、上传原文件、照片内容、模型 Key、设置和原始表单",
        },
        "judgment": judgment,
        "explanation": explanation,
        "memo": memo,
        "tool_trace": history,
        "stop_reason": stop_reason,
        "severity_label": severity_label,
        "counts": counts,
        "summary": f"{severity_label} · {judgment['rationale'][:80]}",
    }


def review_markdown(review: dict[str, Any]) -> str:
    result = review.get("result") or {}
    memo = result.get("memo") or {}
    judgment = result.get("judgment") or {}
    explanation = result.get("explanation") or {}
    lines = [
        f"# {memo.get('title', '选片处置备忘录')}",
        "",
        f"- 源记录：{result.get('source_record_id', '')}",
        f"- 压缩包：{(result.get('source') or {}).get('archive', '')}",
        f"- 判断：{result.get('severity_label', '')}",
        f"- 选片状态：{result.get('status_label', '')}",
        "",
        "## 判断",
        "",
        str(judgment.get("rationale", "")),
        "",
    ]
    for item in judgment.get("uncertainties", []):
        lines.append(f"- 待核实：{item}")
    lines += ["", "### 判断引用", ""]
    for item in judgment.get("citations", []):
        lines.append(f"- `{item['source']}` · {item['label']}：{item['value']}")
    lines += ["", "## 解释", "", str(explanation.get("summary", "")), ""]
    for item in explanation.get("points", []):
        lines.append(f"- {item}")
    if explanation.get("uncertainty"):
        lines += ["", f"待核实：{explanation['uncertainty']}"]
    lines += ["", "## 工具轨迹", "", "| 步 | 工具 | 返回摘要 | 错误 |", "| --- | --- | --- | --- |"]
    for step in result.get("tool_trace", []):
        lines.append(
            f"| {step.get('step', '')} | `{step.get('tool', '')}` | "
            f"{str(step.get('summary', '')).replace('|', '/')} | {str(step.get('error', '') or '').replace('|', '/')} |"
        )
    lines += ["", "## 选片处置备忘录", "", str(memo.get("body", "")), ""]
    if memo.get("edited_at"):
        lines.append(f"最后编辑：{memo['edited_at']}")
    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "ALLOWED_TOOLS",
    "Citation",
    "Explanation",
    "Judgment",
    "Memo",
    "PlanDecision",
    "ReviewError",
    "build_context",
    "execute_tool",
    "review_markdown",
    "run_review",
]
