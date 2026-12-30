from app import ad_service, audit, config
from tests.conftest import SERVICE_PASS, SERVICE_USER, login_full
from tests.fakes import FakeConn
import app.main as m


def test_settings_shows_service_account_form_without_password(client, monkeypatch):
    login_full(client, monkeypatch)
    html = client.get("/settings").get_data(as_text=True)
    assert 'name="ad_service_user"' in html
    assert 'name="ad_service_pass"' in html
    assert f'value="{SERVICE_USER}"' in html
    assert SERVICE_PASS not in html


def test_settings_saves_new_service_account_and_audits_without_password(
        client, monkeypatch):
    login_full(client, monkeypatch)
    calls = []

    def fake_connect(cfg, username, password):
        calls.append((cfg.get("dc_host"), username, password))
        return FakeConn()

    monkeypatch.setattr(m.ad_module, "connect", fake_connect)
    r = client.post("/settings", data={
        "ad_service_user": "svc_new", "ad_service_pass": "NewSvc!9"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    assert ad_service.load_credentials() == ("svc_new", "NewSvc!9")
    assert calls and calls[0][1:] == ("svc_new", "NewSvc!9")
    entry = audit.recent()[0]
    assert entry["action"] == "settings_update"
    assert entry["detail"] == "ad_service_account"
    assert entry["ad_user"] == "svc_new"
    assert "NewSvc!9" not in str(entry)
    assert "NewSvc!9" not in str(config.load_config() or {})
    token = next(iter(client.application.extensions["sessions"].sessions))
    session = client.application.extensions["sessions"].sessions[token]
    assert session.ad_user == "svc_new"
    dash = client.get("/").get_data(as_text=True)
    assert "AD: svc_new" in dash
    assert "ad-ok" in dash


def test_settings_bind_failure_keeps_old_service_account(client, monkeypatch):
    login_full(client, monkeypatch)

    def bind_fail(cfg, username, password):
        raise m.ad_module.AdError("bind gagal")

    monkeypatch.setattr(m.ad_module, "connect", bind_fail)
    r = client.post("/settings", data={
        "ad_service_user": "svc_new", "ad_service_pass": "NewSvc!9"})
    assert r.status_code == 200
    assert "bind gagal" in r.get_data(as_text=True)
    assert ad_service.load_credentials() == (SERVICE_USER, SERVICE_PASS)


def test_settings_requires_password_when_username_changes(client, monkeypatch):
    login_full(client, monkeypatch)

    def unexpected(*a, **k):
        raise AssertionError("bind must not be attempted without a password")

    monkeypatch.setattr(m.ad_module, "connect", unexpected)
    r = client.post("/settings", data={
        "ad_service_user": "svc_new", "ad_service_pass": ""})
    assert r.status_code == 200
    assert "Password service account wajib diisi" in r.get_data(as_text=True)
    assert ad_service.load_credentials() == (SERVICE_USER, SERVICE_PASS)


def test_settings_blank_password_same_username_is_noop(client, monkeypatch):
    login_full(client, monkeypatch)
    r = client.post("/settings", data={
        "ad_service_user": SERVICE_USER, "ad_service_pass": ""})
    assert r.status_code == 302 and r.headers["Location"].endswith("/settings")
    assert ad_service.load_credentials() == (SERVICE_USER, SERVICE_PASS)


def test_setup_service_account_unlocks_dashboard_for_existing_install(
        client, monkeypatch):
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    assert client.get("/").status_code == 302
    html = client.get("/settings").get_data(as_text=True)
    assert "Akun Layanan AD" in html
    monkeypatch.setattr(m.ad_module, "connect", lambda *a, **k: FakeConn())
    r = client.post("/settings", data={
        "ad_service_user": "svc_first", "ad_service_pass": "FirstSvc!9"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    assert client.get("/").status_code == 200


def test_settings_shows_error_for_corrupt_service_file(client, monkeypatch):
    login_full(client, monkeypatch)
    ad_service.service_path().write_text("{corrupt", encoding="utf-8")
    html = client.get("/settings").get_data(as_text=True)
    assert "rusak" in html
    monkeypatch.setattr(m.ad_module, "connect", lambda *a, **k: FakeConn())
    r = client.post("/settings", data={
        "ad_service_user": "svc_fixed", "ad_service_pass": "FixedSvc!9"})
    assert r.status_code == 302
    assert ad_service.load_credentials() == ("svc_fixed", "FixedSvc!9")
