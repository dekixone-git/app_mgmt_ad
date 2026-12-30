# tests/conftest.py
# Function-scoped fixtures: every test gets its own tmp_path-backed data
# dir, admin DB, and audit DB (ruling R10).
import pytest

from app import admin_store, ad_service, audit, config
from tests.fakes import FakeConn

SERVICE_USER = "svc_adreset"
SERVICE_PASS = "SvcSecret!9"


@pytest.fixture(autouse=True)
def fake_dpapi(monkeypatch):
    """Deterministic, portable stand-in for Windows DPAPI in tests.

    `tests/test_ad_service.py` exercises the real DPAPI functions directly.
    """

    def protect(data: bytes) -> bytes:
        return b"enc:" + data[::-1]

    def unprotect(data: bytes) -> bytes:
        if not data.startswith(b"enc:"):
            raise ValueError("not protected by fake")
        return data[4:][::-1]

    monkeypatch.setattr(ad_service, "_protect", protect)
    monkeypatch.setattr(ad_service, "_unprotect", unprotect)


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
    """Save the service account, patch ad.connect → FakeConn, login locally.

    The AD layer is automatic now; there is no /login/ad step. Returns the
    session token so tests can manipulate the SessionStore.
    """
    from app import main as main_module

    ad_service.save_credentials(SERVICE_USER, SERVICE_PASS)
    monkeypatch.setattr(main_module.ad_module, "connect", lambda *a, **k: FakeConn())
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    token = next(iter(client.application.extensions["sessions"].sessions))
    return token
