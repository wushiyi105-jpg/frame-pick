"""连拍分组与选片：保留文件名、组和旋转。"""
from __future__ import annotations

from typing import Any

from ._base import DomainError, finish, list_section, rows, table_section


def run(fields: dict[str, Any]) -> dict[str, Any]:
    photos = rows(str(fields.get("photos", "")), ("file", "shot", "time", "rating", "rot"), "照片")
    decisions = rows(str(fields.get("decisions", "")), ("file", "decision"), "选片决定")
    files = {p["file"] for p in photos}
    for d in decisions:
        if d["file"] not in files:
            raise DomainError(f"选片决定指向不存在的照片：{d['file']}")
    dm = {d["file"]: d["decision"] for d in decisions}
    groups: dict[str, list[dict[str, str]]] = {}
    for p in photos:
        groups.setdefault(p["shot"], []).append(p)
    out, dup = [], []
    for shot, items in sorted(groups.items()):
        top = max(items, key=lambda x: int(x["rating"]))
        out.append([shot, len(items), top["file"], top["rating"], "；".join(f"{x['file']}:{dm.get(x['file'], '未定')}" for x in items)])
        names = [x["file"] for x in items]
        if len(names) != len(set(names)):
            dup.append(shot)
    kept = [f for f, d in dm.items() if d in {"keep", "pick"}]
    status = "partial" if len(kept) < len(groups) else "ok"
    summary = f"{len(groups)} 组连拍，{len(kept)} 张已选，{len(dup)} 组有重名。"
    sections = [table_section("连拍组", ["组", "张数", "最高分", "分数", "选择"], out),
                list_section("重名与待选", (dup and [f"{x} 组存在重名" for x in dup] or []) + ([] if len(kept) >= len(groups) else ["有组尚未选出交付张"]) or ["全部组已选。"])]
    return finish(status, "照片选片单", summary,
                  [{"label": "组", "value": str(len(groups))}, {"label": "已选", "value": str(len(kept))},
                   {"label": "重名", "value": str(len(dup)), "tone": "bad" if dup else "good"}],
                  sections, "选片清单.csv", ["shot", "count", "best", "rating", "selection"], out)
