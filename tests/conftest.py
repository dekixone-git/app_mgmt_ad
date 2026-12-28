# tests/conftest.py
# Function-scoped fixtures: every test gets its own tmp_path-backed data
# dir, admin DB, and audit DB (ruling R10).
import pytest

from app import admin_store, audit, config
from tests.fakes import FakeConn


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    admin_store.create_admins([("admin1", "Secret1!A"), ("admin2", "Secret2!B")])
    return tmp_path


@pytest.fixture
def client(tmp_db, monkeypatch):
    from app import main as main_module

    # cfg = config.load_config() or dict(config.DEFAULTS) — no save (R4).
    app = main_module.create_app()
    app.testing = True
    return app.test_client()


def login_full(client, monkeypatch):
    """Complete the two-layer login, patching ad.connect → FakeConn.

    Returns the session token so tests can manipulate the SessionStore.
    """
    from app import main as main_module

    monkeypatch.setattr(main_module.ad_module, "connect", lambda *a, **k: FakeConn())
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    client.post("/login/ad", data={"ad_username": "CORP\\admin1", "ad_password": "AdSecret!9"})
    token = next(iter(client.application.extensions["sessions"].sessions))
    return token
