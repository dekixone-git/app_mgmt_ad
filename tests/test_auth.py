# tests/test_auth.py
import time

from app import ad_service
from tests.conftest import SERVICE_PASS, SERVICE_USER, login_full
from tests.fakes import FakeConn


def test_local_login_activates_ad_with_service_account(client, monkeypatch):
    ad_service.save_credentials(SERVICE_USER, SERVICE_PASS)
    import app.main as m
    seen = {}

    def fake_connect(cfg, user, password):
        seen.update(user=user, password=password)
        return FakeConn()

    monkeypatch.setattr(m.ad_module, "connect", fake_connect)
    monkeypatch.setattr(m.ad_module, "search_groups", lambda conn, base: [])
    r = client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    assert client.get("/api/groups").status_code == 200
    assert seen == {"user": SERVICE_USER, "password": SERVICE_PASS}


def test_service_account_not_configured_blocks_ad_and_redirects_to_settings(
        client, monkeypatch):
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    r = client.get("/")
    assert r.status_code == 302 and "/settings" in r.headers["Location"]
    assert client.get("/api/groups").status_code == 401
    # Settings remains reachable with the local layer only.
    assert client.get("/settings").status_code == 200


def test_corrupt_service_account_blocks_ad(client, monkeypatch):
    ad_service.service_path().write_text("{broken", encoding="utf-8")
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    r = client.get("/")
    assert r.status_code == 302 and "/settings" in r.headers["Location"]
    assert client.get("/api/groups").status_code == 401


def test_wrong_local_password_no_session(client):
    r = client.post("/login", data={"username": "admin1", "password": "nope"})
    assert r.status_code == 200  # kembali ke form dengan error
    assert client.get("/").status_code == 302


def test_service_bind_failure_returns_400(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m

    def bind_fail(*a, **k):
        raise m.ad_module.AdError("bind gagal")

    monkeypatch.setattr(m.ad_module, "connect", bind_fail)
    r = client.get("/api/groups")
    assert r.status_code == 400
    assert "bind gagal" in r.get_json()["error"]


def test_idle_timeout_ends_local_session_and_relogin_restores_ad(
        client, monkeypatch):
    token = login_full(client, monkeypatch)
    sessions = client.application.extensions["sessions"]
    sessions.sessions[token].last_active = time.time() - (15 * 60 + 1)
    assert client.get("/api/users?q=a").status_code == 401
    assert token not in sessions.sessions
    r = client.get("/")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    # Login local lagi → AD otomatis aktif kembali.
    r = client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    assert r.status_code == 302
    import app.main as m
    monkeypatch.setattr(m.ad_module, "search_groups", lambda conn, base: [])
    assert client.get("/api/groups").status_code == 200


def test_logout_destroys_session(client, monkeypatch):
    token = login_full(client, monkeypatch)
    client.post("/logout")
    assert token not in client.application.extensions["sessions"].sessions
    assert client.get("/").status_code == 302


def test_removed_ad_login_routes(client, monkeypatch):
    login_full(client, monkeypatch)
    assert client.get("/login/ad").status_code == 404
    assert client.post("/login/ad", data={}).status_code == 404
    assert client.post("/reauth-ad", data={}).status_code == 404


def test_probe_ad_sets_status_ok_and_failure(client, monkeypatch):
    import app.main as m
    ad_service.save_credentials(SERVICE_USER, SERVICE_PASS)
    app = client.application
    monkeypatch.setattr(m.ad_module, "connect", lambda *a, **k: FakeConn())
    m.probe_ad(app)
    assert app.extensions["ad_status"]["ok"] is True
    assert app.extensions["ad_status"]["username"] == SERVICE_USER

    def bind_fail(*a, **k):
        raise m.ad_module.AdError("dc tidak terjangkau")

    monkeypatch.setattr(m.ad_module, "connect", bind_fail)
    m.probe_ad(app)
    assert app.extensions["ad_status"]["ok"] is False
    assert "tidak terjangkau" in app.extensions["ad_status"]["message"]


def test_rate_limit_on_local_login(client):
    for _ in range(5):
        client.post("/login", data={"username": "admin1", "password": "bad"})
    assert client.post("/login", data={"username": "admin1", "password": "bad"}).status_code == 429
