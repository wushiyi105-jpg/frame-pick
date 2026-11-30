"""选片结果：组、评分、入选和交付清单。"""
from __future__ import annotations

import copy
import csv
import io
import re
from typing import Any

from ._base import DomainError

_STAR = re.compile(r"^[0-5]$")


def _natural_key(value: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", value)]


def _group_photos(photos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for photo in photos:
        photo["rating"] = max(0, min(5, int(photo.get("rating", 0) or 0)))
        photo["selected"] = bool(photo.get("selected", False))
        groups.setdefault(str(photo.get("group") or "未分组"), []).append(photo)
    out = []
    for name in sorted(groups, key=_natural_key):
        items = sorted(groups[name], key=lambda p: _natural_key(str(p["path"])))
        out.append({"name": name, "photos": items})
    return out


def _refresh(photos: list[dict[str, Any]]) -> dict[str, Any]:
    groups = _group_photos(photos)
    for group in groups:
        group["selected_count"] = sum(1 for p in group["photos"] if p["selected"])
        group["best"] = max(group["photos"], key=lambda p: (int(p["rating"]), -int(p["bytes"])))["id"] if group["photos"] else ""
    name_counts: dict[str, int] = {}
    hash_counts: dict[str, int] = {}
    for p in photos:
        name_counts[p["filename"]] = name_counts.get(p["filename"], 0) + 1
        hash_counts[p["sha256"]] = hash_counts.get(p["sha256"], 0) + 1
    for p in photos:
        p["same_name"] = name_counts[p["filename"]] > 1
        p["same_content"] = hash_counts[p["sha256"]] > 1
    selected = sum(1 for p in photos if p["selected"])
    duplicate_names = sum(1 for p in photos if p["same_name"])
    duplicate_content = sum(1 for p in photos if p["same_content"])
    missing_groups = [g["name"] for g in groups if g["selected_count"] == 0]
    status = "ok" if groups and not missing_groups else "partial"
    summary = (
        f"{len(groups)} 组连拍，{len(photos)} 张照片，{selected} 张已选；"
        f"{duplicate_names} 张同名文件，{duplicate_content} 张内容重复。"
    )
    if missing_groups:
        summary += " 还有组未选交付张。"
    return {
        "groups": groups,
        "photos": [p for g in groups for p in g["photos"]],
        "selected_count": selected,
        "duplicate_names": duplicate_names,
        "duplicate_content": duplicate_content,
        "missing_groups": missing_groups,
        "status": status,
        "summary": summary,
    }


def _sections(photos: list[dict[str, Any]], groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [[p["group"], p["filename"], p["path"], f'{p["width"]}×{p["height"]}',
             p["bytes"], p["rating"], "是" if p["selected"] else "否", p["sha256"][:16]]
            for p in photos]
    group_rows = [[g["name"], len(g["photos"]), g["selected_count"],
                   next((p["filename"] for p in g["photos"] if p["selected"]), "—"),
                   "；".join(p["path"] for p in g["photos"] if p["selected"]) or "待选"]
                  for g in groups]
    notes = []
    if any(p["same_name"] for p in photos):
        notes.append("存在同名文件：以完整路径区分，不合并、不覆盖；导出清单同时保留路径与摘要。")
    if any(p["same_content"] for p in photos):
        notes.append("存在内容相同的照片：保留独立记录，避免把不同路径误当成同一文件。")
    if any(not p["selected"] for p in photos):
        notes.append("未入选的原图仍在记录目录，只写选择状态，不删除或覆盖。")
    if not notes:
        notes.append("每组均已选出交付张；导出只引用原路径，不复制或覆盖原图。")
    return [
        {"heading": "逐张照片", "type": "table",
         "columns": ["组", "文件", "路径", "尺寸", "字节", "评分", "入选", "SHA-256"],
         "rows": rows},
        {"heading": "交付名单", "type": "table",
         "columns": ["组", "张数", "已选", "交付文件", "路径"], "rows": group_rows},
        {"heading": "核验提示", "type": "list", "items": notes},
    ]


def _artifact(photos: list[dict[str, Any]]) -> dict[str, str]:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["group", "filename", "path", "width", "height", "bytes", "rating", "selected", "sha256"])
    for p in photos:
        writer.writerow([p["group"], p["filename"], p["path"], p["width"], p["height"],
                         p["bytes"], p["rating"], int(p["selected"]), p["sha256"]])
    return {"name": "选片清单.csv", "content": out.getvalue()}


def build_result(photos: list[dict[str, Any]], *, source: str, archive_name: str,
                 revision: int = 1, finalized: bool = False) -> dict[str, Any]:
    state = _refresh(photos)
    status = "ok" if finalized else state["status"]
    if finalized and state["missing_groups"]:
        raise DomainError("还有组未选交付张，不能确认交付")
    metrics = [
        {"label": "连拍组", "value": str(len(state["groups"]))},
        {"label": "照片", "value": str(len(state["photos"]))},
        {"label": "已选", "value": str(state["selected_count"]), "tone": "good" if state["selected_count"] else "bad"},
        {"label": "同名/重复", "value": f'{state["duplicate_names"]}/{state["duplicate_content"]}',
         "tone": "bad" if state["duplicate_names"] or state["duplicate_content"] else "good"},
    ]
    return {
        "status": status,
        "title": "照片选片单",
        "summary": state["summary"],
        "source": source,
        "archive_name": archive_name,
        "revision": revision,
        "finalized": finalized,
        "photos": state["photos"],
        "groups": state["groups"],
        "metrics": metrics,
        "sections": _sections(state["photos"], state["groups"]),
        "artifact": _artifact(state["photos"]),
    }


def apply_decision(result: dict[str, Any], photo_id: str, action: str, rating: int = 0) -> dict[str, Any]:
    if result.get("finalized"):
        raise DomainError("已确认交付，不能再改选片；请新建一单")
    if action not in {"select", "unselect", "rate"}:
        raise DomainError("未知操作")
    if rating and not _STAR.match(str(rating)):
        raise DomainError("评分只能是 0–5")
    photos = copy.deepcopy(result.get("photos", []))
    if not any(p["id"] == photo_id for p in photos):
        raise DomainError("照片不在本记录中")
    for p in photos:
        if p["id"] != photo_id:
            continue
        if action == "select":
            p["selected"] = True
        elif action == "unselect":
            p["selected"] = False
        else:
            p["rating"] = int(rating)
        break
    return build_result(photos, source=result.get("source", "上传"),
                        archive_name=result.get("archive_name", ""),
                        revision=int(result.get("revision", 0)) + 1, finalized=False)


def finalize(result: dict[str, Any]) -> dict[str, Any]:
    if result.get("finalized"):
        return result
    photos = copy.deepcopy(result.get("photos", []))
    fresh = build_result(photos, source=result.get("source", "上传"),
                         archive_name=result.get("archive_name", ""),
                         revision=int(result.get("revision", 0)) + 1, finalized=True)
    return fresh
