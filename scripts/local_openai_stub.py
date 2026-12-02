"""Local OpenAI-compatible test double for Frame Pick UI evidence only.

It is NOT a language model. It exercises the real HTTP adapter, tool planning,
judgment, explanation, memo save and revision-conflict paths without a key.
"""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _review_response(system: str, payload: dict) -> dict | None:
    if "Frame Pick 选片复核规划器" in system:
        history = payload.get("history") or []
        context = payload.get("context") or {}
        last = history[-1] if history else {}
        counts = context.get("counts") or {}
        if last.get("tool") == "record_context":
            action = "pending_groups" if counts.get("problems", 0) else "finish"
        elif last.get("tool") == "pending_groups":
            unresolved = [p for p in context.get("photos", []) if not p.get("selected")]
            if unresolved:
                action = "photo_context"
            else:
                action = "selection_basis"
        elif last.get("tool") == "photo_context":
            action = "selection_basis"
        else:
            action = "finish"
        args: dict[str, object] = {}
        if action == "photo_context":
            unresolved = [p for p in context.get("photos", []) if not p.get("selected")]
            first = unresolved[0] if unresolved else None
            args = {"photo_id": first["id"]} if first else {}
        return {"action": action, "args": args, "reason": f"根据 {last.get('tool')} 的真实返回继续"}

    if "Frame Pick 选片影响判断" in system:
        context = payload.get("context") or {}
        counts = context.get("counts") or {}
        unresolved = [p for p in context.get("photos", []) if not p.get("selected")]
        first = unresolved[0] if unresolved else {}
        source = f"photo:{first.get('id', '')}.filename" if first else "metric:已选"
        return {
            "severity": "high" if counts.get("problems", 0) else "low",
            "categories": ["未选交付张" if counts.get("problems", 0) else "已选齐套"],
            "rationale": (
                f"共 {counts.get('photo_count', 0)} 张照片、{counts.get('group_count', 0)} 组连拍，"
                f"{counts.get('selected_count', 0)} 张已选；"
                + ("存在未选交付张的组，未确认前不要锁定名单。" if counts.get("problems", 0)
                   else "每组均已选出交付张。")
            ),
            "citations": [
                {"source": "metric:已选", "label": "已选"},
                {"source": source, "label": "未入选照片"},
                {"source": "tool:2", "label": "待处理工具"},
            ],
            "uncertainties": ["构图与质量待人工比对"],
        }

    if "Frame Pick 选片解释" in system:
        context = payload.get("context") or {}
        counts = context.get("counts") or {}
        unresolved = [p for p in context.get("photos", []) if not p.get("selected")]
        first = unresolved[0] if unresolved else {}
        return {
            "summary": "选片清单按领域层规则完成复核，未选组需并排比较后再定片。",
            "points": [
                f"共 {counts.get('photo_count', 0)} 张照片、{counts.get('group_count', 0)} 组连拍，"
                f"{counts.get('selected_count', 0)} 张已选。",
                (f"未入选照片 {first.get('filename', '')}（{first.get('group', '')}）。" if first
                 else "未发现未入选照片。"),
            ],
            "citations": [
                {"source": "metric:已选", "label": "已选"},
                {"source": "tool:3", "label": "单张照片工具"},
            ],
            "uncertainty": "",
        }

    if "Frame Pick 选片处置备忘录" in system:
        context = payload.get("context") or {}
        counts = context.get("counts") or {}
        source = context.get("source") or {}
        return {
            "title": "选片处置备忘录（草稿）",
            "body": (
                f"一、当前状态：{counts.get('photo_count', 0)} 张照片、{counts.get('group_count', 0)} 组连拍，"
                f"{counts.get('selected_count', 0)} 张已选。\n"
                "二、交付前必须先处理：未选组在并排比较中定片，同名/内容重复按路径区分。\n"
                "三、交接给复核人：确认每组至少一张交付张后再锁定名单。\n"
                "四、边界：不验证原图真伪、拍摄质量、版权归属或客户验收。\n"
                f"五、来源压缩包：{source.get('archive', '')}。"
            ),
            "citations": [{"source": "metric:已选", "label": "已选"}],
        }
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "FramePickLocalStub/0.0"
    log_path: Path | None = None

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
            messages = payload.get("messages") or []
            system = next((m.get("content", "") for m in messages if m.get("role") == "system"), "")
            user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        except (json.JSONDecodeError, AttributeError):
            self.send_error(400, "bad json")
            return
        if "只回复 ok" in user:
            content = "ok"
        else:
            try:
                review = _review_response(system, json.loads(user))
            except (json.JSONDecodeError, AttributeError):
                review = None
            content = json.dumps(
                review if review is not None else {"fields": {}, "missing": [], "notes": []},
                ensure_ascii=False,
            )
        body = json.dumps({"choices": [{"message": {"content": content}}]}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if self.log_path:
            with self.log_path.open("a", encoding="utf-8") as out:
                out.write(json.dumps({"user": user, "returned": json.loads(content)}, ensure_ascii=False) + "\n")

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8798)
    parser.add_argument("--log", default="")
    args = parser.parse_args()
    Handler.log_path = Path(args.log) if args.log else None
    if Handler.log_path:
        Handler.log_path.parent.mkdir(parents=True, exist_ok=True)
        Handler.log_path.write_text("", encoding="utf-8")
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
