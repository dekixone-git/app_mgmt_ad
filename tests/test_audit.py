# tests/test_audit.py
from app import audit


def test_connection_waits_for_sqlite_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    conn = audit._connect()
    try:
        timeout_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    finally:
        conn.close()
    assert timeout_ms >= 10000


def test_record_and_recent_order(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    audit.record("reset_password", "admin1", "CORP\\boss", "CN=u1", "via dashboard", "ok")
    audit.record("disable", "admin2", "CORP\\admin2", "CN=u2", "", "ok")
    rows = audit.recent()
    assert rows[0]["action"] == "disable"
    assert rows[0]["local_admin"] == "admin2"
    assert rows[1]["action"] == "reset_password"
    assert rows[1]["target"] == "CN=u1"


def test_recent_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    for i in range(7):
        audit.record("login_local", f"a{i}", "", "", "", "ok")
    assert len(audit.recent(limit=5)) == 5
