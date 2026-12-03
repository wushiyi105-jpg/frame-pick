"""SQLite 适配器。业务层不导入这里。"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, DateTime, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = Path(os.getenv("FRAME_PICK_DB", str(ROOT / "data" / "frame-pick.db")))


class Base(DeclarativeBase):
    pass


class Record(Base):
    __tablename__ = "records"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    kind: Mapped[str] = mapped_column(String(48), index=True)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    fields: Mapped[dict[str, Any]] = mapped_column(JSON)
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


DB_PATH.parent.mkdir(parents=True, exist_ok=True)
engine = create_engine(f"sqlite:///{DB_PATH}", future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


def init_db() -> None:
    Base.metadata.create_all(engine)


class RevisionConflict(ValueError):
    """页面修订号已过期。"""

    def __init__(self, message: str, current: int | None = None) -> None:
        super().__init__(message)
        self.current = current


class SqlStore:
    def save(self, kind: str, status: str, fields: dict[str, Any], result: dict[str, Any], record_id: str) -> str:
        with SessionLocal.begin() as db:
            if db.get(Record, record_id) is not None:
                return record_id
            db.add(Record(id=record_id, kind=kind, status=status, fields=fields, result=result))
        return record_id

    def update(self, record_id: str, kind: str, status: str, result: dict[str, Any],
               expected_revision: int | None) -> dict[str, Any]:
        """用 SQLite 写锁串行化选片更新，并校验页面修订号。"""
        with engine.raw_connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            row = cur.execute(
                "SELECT status, result FROM records WHERE id=? AND kind=?", (record_id, kind)
            ).fetchone()
            if row is None:
                conn.rollback()
                raise KeyError(record_id)
            current = json.loads(row[1]) if isinstance(row[1], str) else row[1]
            if expected_revision is not None and int(current.get("revision", 0)) != expected_revision:
                conn.rollback()
                raise RevisionConflict("页面已更新，请刷新后再提交")
            cur.execute(
                "UPDATE records SET status=?, result=?, updated_at=? WHERE id=? AND kind=?",
                (status, json.dumps(result, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), record_id, kind),
            )
            conn.commit()
        return result

    def get(self, record_id: str) -> dict[str, Any] | None:
        with SessionLocal() as db:
            row = db.get(Record, record_id)
            if row is None:
                return None
            return {"id": row.id, "kind": row.kind, "status": row.status, "fields": row.fields,
                    "result": row.result, "created_at": row.created_at.isoformat()}

    def list(self, kind: str, limit: int = 20) -> list[dict[str, Any]]:
        with SessionLocal() as db:
            rows = db.scalars(select(Record).where(Record.kind == kind).order_by(Record.created_at.desc()).limit(limit)).all()
            return [{"id": r.id, "status": r.status, "summary": r.result.get("summary", ""),
                     "created_at": r.created_at.isoformat()} for r in rows]

    # ---- AI 复核草稿 ----
    def save_review(self, source_record_id: str, result: dict[str, Any]) -> str:
        review_id = uuid4().hex[:12]
        fields = {"source_record_id": source_record_id, "revision": 1}
        with SessionLocal.begin() as db:
            db.add(Record(id=review_id, kind="frame-review", status="draft",
                          fields=fields, result=result))
        return review_id

    def get_review(self, review_id: str) -> dict[str, Any] | None:
        with SessionLocal() as db:
            row = db.get(Record, review_id)
            if row is None or row.kind != "frame-review":
                return None
            return {"id": row.id, "kind": row.kind, "status": row.status,
                    "fields": row.fields, "result": row.result,
                    "created_at": row.created_at.isoformat()}

    def update_review(self, review_id: str, body: str, expected_revision: int, edited_at: str) -> int:
        conn = sqlite3.connect(str(DB_PATH), timeout=8, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT fields, result FROM records WHERE id = ?", (review_id,)).fetchone()
            if row is None:
                conn.rollback()
                raise KeyError(review_id)
            fields = dict(json.loads(row["fields"]))
            result = dict(json.loads(row["result"]))
            current = int(fields.get("revision", 1))
            if current != int(expected_revision):
                conn.rollback()
                raise RevisionConflict(f"当前 revision={current}", current)
            result.setdefault("memo", {})["body"] = body[:6000]
            result["memo"]["edited_at"] = edited_at
            result["revision"] = current + 1
            fields["revision"] = current + 1
            conn.execute(
                "UPDATE records SET status='draft', fields=?, result=? WHERE id=?",
                (json.dumps(fields, ensure_ascii=False),
                 json.dumps(result, ensure_ascii=False), review_id),
            )
            conn.commit()
            return current + 1
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()


store = SqlStore()
