# tests/test_setup.py
from app import ad_service, config, admin_store, audit
from tests.fakes import FakeConn
import app.main as m


def _setup_data(**overrides):
    data = {
        "dc_host": "10.2.7.2", "ldaps_port": "636",
        "base_dn": "DC=corp,DC=local", "http_port": "8080",
        "ldaps_verify": "full",
        "ad_service_user": "svc_adsetup",
        "ad_service_pass": "SvcSetup!9",
        "admin1_user": "admin1", "admin1_pass": "Secret1!A",
        "admin2_user": "admin2", "admin2_pass": "Secret2!B",
    }
    data.update(overrides)
    return data


def _patch_connect(monkeypatch):
    calls = []

    def fake_connect(cfg, username, password):
        calls.append({"cfg": dict(cfg), "username": username, "password": password})
        return FakeConn()

    monkeypatch.setattr(m.ad_module, "connect", fake_connect)
    return calls


def test_compute_bind():
    assert m.compute_bind(False) == ("127.0.0.1", 8080)
    assert m.compute_bind(True, {"http_port": 8081}) == ("0.0.0.0", 8081)


def test_setup_flow_creates_config_and_admins(tmp_path, monkeypatch, client):
    calls = _patch_connect(monkeypatch)
    r = client.post("/setup", data=_setup_data())
    assert r.status_code == 302
    assert r.headers["Location"] == "/setup/done"
    cfg = config.load_config()
    assert cfg["dc_host"] == "10.2.7.2" and cfg["base_dn"] == "DC=corp,DC=local"
    assert admin_store.count_admins() == 2
    assert ad_service.load_credentials() == ("svc_adsetup", "SvcSetup!9")
    assert calls[0]["username"] == "svc_adsetup"
    assert calls[0]["password"] == "SvcSetup!9"
    assert calls[0]["cfg"]["dc_host"] == "10.2.7.2"
    assert any(e["action"] == "setup_complete" for e in audit.recent())


def test_setup_redirect_targets_non_default_http_port(tmp_path, monkeypatch, client):
    _patch_connect(monkeypatch)
    r = client.post("/setup", data=_setup_data(http_port="18080"))
    assert r.status_code == 302
    assert ":18080/setup/done" in r.headers["Location"]
    assert config.load_config()["http_port"] == 18080


def test_setup_blocked_when_configured(tmp_path, monkeypatch, client):
    admin_store.init_db()
    config.save_config(dict(config.DEFAULTS))
    assert client.get("/setup").status_code == 403
    assert client.post("/setup", data={}).status_code == 403


def test_setup_form_served_when_unconfigured(tmp_path, monkeypatch, client):
    html = client.get("/setup").get_data(as_text=True)
    assert 'name="ad_service_user"' in html
    assert 'name="ad_service_pass"' in html


def test_setup_requires_service_account_fields(monkeypatch, client):
    _patch_connect(monkeypatch)
    data = _setup_data()
    del data["ad_service_user"]
    del data["ad_service_pass"]
    r = client.post("/setup", data=data)
    assert r.status_code == 200
    assert config.load_config() is None
    assert ad_service.service_path().exists() is False


def test_setup_bind_failure_saves_nothing_and_hides_password(monkeypatch, client):
    def bind_fail(cfg, username, password):
        raise m.ad_module.AdError("bind gagal")

    monkeypatch.setattr(m.ad_module, "connect", bind_fail)
    r = client.post("/setup", data=_setup_data(
        ad_service_user="svc_bad", ad_service_pass="BadSvcSecret!9",
        admin1_user="newadmin1", admin1_pass="NewAdmin1!A"))
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "bind gagal" in html
    assert "BadSvcSecret!9" not in html
    assert config.load_config() is None
    assert ad_service.service_path().exists() is False
    assert admin_store.verify_admin("newadmin1", "NewAdmin1!A") is False
