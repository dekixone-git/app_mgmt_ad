# tests/test_auth.py
import time
from tests.conftest import login_full


def test_two_layer_login_flow(client, monkeypatch):
    login_full(client, monkeypatch)
    assert client.get("/").status_code == 200


def test_local_only_session_cannot_reach_dashboard(client):
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    r = client.get("/")
    assert r.status_code == 302 and "/login/ad" in r.headers["Location"]


def test_wrong_local_password_no_session(client):
    r = client.post("/login", data={"username": "admin1", "password": "nope"})
    assert r.status_code == 200  # kembali ke form dengan error
    assert client.get("/").status_code == 302


def test_ad_bind_failure_rejected(client, monkeypatch):
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    import app.main as m

    def bind_fail(*a, **k):
        raise m.ad_module.AdError("bind gagal")

    monkeypatch.setattr(m.ad_module, "connect", bind_fail)
    r = client.post("/login/ad", data={"ad_username": "CORP\\admin1", "ad_password": "bad"})
    assert r.status_code == 200  # form + error
    assert client.get("/").status_code == 302


def test_idle_timeout_drops_ad_credentials_only(client, monkeypatch):
    token = login_full(client, monkeypatch)
    with client.application.test_request_context():
        sess = client.application.extensions["sessions"]
        sess.sessions[token].last_active = time.time() - (15 * 60 + 1)
    assert client.get("/api/users?q=a").status_code == 401
    # lapis lokal masih hidup → halaman reauth AD bisa dibuka tanpa login lokal ulang
    assert client.get("/login/ad").status_code == 200


def test_logout_destroys_session(client, monkeypatch):
    login_full(client, monkeypatch)
    client.post("/logout")
    assert client.get("/").status_code == 302


def test_rate_limit_on_local_login(client):
    for _ in range(5):
        client.post("/login", data={"username": "admin1", "password": "bad"})
    assert client.post("/login", data={"username": "admin1", "password": "bad"}).status_code == 429
