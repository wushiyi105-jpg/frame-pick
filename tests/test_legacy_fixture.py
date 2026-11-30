"""v0.1.1 旧库夹具：确认迁移版本与旧文本结果仍能读出。"""
import sqlite3
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "frame-pick-v0.1.1.db"


def test_legacy_database_keeps_old_record():
    conn = sqlite3.connect(FIXTURE)
    version = conn.execute("select version_num from alembic_version").fetchone()[0]
    assert version == "0001"
    rows = conn.execute("select id, kind, result from records").fetchall()
    assert len(rows) == 1
    record_id, kind, result = rows[0]
    assert record_id == "ac92d6bc47a7"
    assert kind == "frame-pick"
    assert '"groups"' not in result
    assert '"sections"' in result
    conn.close()
