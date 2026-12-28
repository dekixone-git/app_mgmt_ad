# tests/test_setup.py
from app import config, admin_store, audit
import app.main as m


def test_compute_bind():
    assert m.compute_bind(False) == ("127.0.0.1", 8080)
    assert m.compute_bind(True, {"http_port": 8081}) == ("0.0.0.0", 8081)


def test_setup_flow_creates_config_and_admins(tmp_path, monkeypatch, client):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    r = client.post("/setup", data={
        "dc_host": "10.2.7.2", "ldaps_port": "636", "base_dn": "DC=corp,DC=local",
        "http_port": "8080", "ldaps_verify": "full",
        "admin1_user": "admin1", "admin1_pass": "Secret1!A",
        "admin2_user": "admin2", "admin2_pass": "Secret2!B",
    })
    assert r.status_code == 302
    assert r.headers["Location"] == "/setup/done"
    cfg = config.load_config()
    assert cfg["dc_host"] == "10.2.7.2" and cfg["base_dn"] == "DC=corp,DC=local"
    assert admin_store.count_admins() == 2
    assert any(e["action"] == "setup_complete" for e in audit.recent())


def test_setup_redirect_targets_non_default_http_port(tmp_path, monkeypatch, client):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    r = client.post("/setup", data={
        "dc_host": "10.2.7.2", "ldaps_port": "636", "base_dn": "DC=corp,DC=local",
        "http_port": "18080", "ldaps_verify": "full",
        "admin1_user": "admin1", "admin1_pass": "Secret1!A",
        "admin2_user": "admin2", "admin2_pass": "Secret2!B",
    })
    assert r.status_code == 302
    assert ":18080/setup/done" in r.headers["Location"]
    assert config.load_config()["http_port"] == 18080


def test_setup_blocked_when_configured(tmp_path, monkeypatch, client):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    admin_store.init_db()
    config.save_config(dict(config.DEFAULTS))
    assert client.get("/setup").status_code == 403
    assert client.post("/setup", data={}).status_code == 403


def test_setup_form_served_when_unconfigured(tmp_path, monkeypatch, client):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    assert client.get("/setup").status_code == 200
