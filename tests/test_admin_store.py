# tests/test_admin_store.py
from app import admin_store

ADMINS = [("admin1", "Secret1!A"), ("admin2", "Secret2!B")]


def test_connection_waits_for_sqlite_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    conn = admin_store._connect()
    try:
        timeout_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    finally:
        conn.close()
    assert timeout_ms >= 10000


def test_create_exactly_two_and_verify(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    admin_store.init_db()
    admin_store.create_admins(ADMINS)
    assert admin_store.count_admins() == 2
    assert admin_store.verify_admin("admin1", "Secret1!A") is True
    assert admin_store.verify_admin("admin1", "wrong") is False
    assert admin_store.verify_admin("ghost", "Secret1!A") is False


def test_create_admins_rejects_wrong_count(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    admin_store.init_db()
    try:
        admin_store.create_admins([("only", "x1!")])
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_change_own_password(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    admin_store.init_db()
    admin_store.create_admins(ADMINS)
    assert admin_store.change_own_password("admin1", "Secret1!A", "New1!AAAA") is True
    assert admin_store.verify_admin("admin1", "New1!AAAA") is True
    assert admin_store.verify_admin("admin1", "Secret1!A") is False
    assert admin_store.change_own_password("admin1", "bad-old", "zz") is False
    # admin2 tidak terpengaruh
    assert admin_store.verify_admin("admin2", "Secret2!B") is True
