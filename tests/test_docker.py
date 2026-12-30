import threading

from app import config
from tests.conftest import login_full
from tests.fakes import FakeConn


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


REMOTE = {"REMOTE_ADDR": "10.0.0.50"}


def test_healthz_available_without_login(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.get_json() == {"ok": True}


def test_remote_setup_allowed_by_env_in_container_when_unconfigured(
        client, monkeypatch):
    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    monkeypatch.setenv("ADADMIN_SETUP_ALLOW_REMOTE", "1")
    r = client.get("/setup", environ_base=REMOTE)
    assert r.status_code == 200


def test_remote_setup_denied_without_env_when_unconfigured(client, monkeypatch):
    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    monkeypatch.delenv("ADADMIN_SETUP_ALLOW_REMOTE", raising=False)
    assert client.get("/setup", environ_base=REMOTE).status_code == 403
    assert client.post("/setup", data={}, environ_base=REMOTE).status_code == 403


def test_remote_setup_denied_in_local_mode_even_with_env_flag(
        client, monkeypatch):
    monkeypatch.delenv("ADADMIN_CONTAINER", raising=False)
    monkeypatch.setenv("ADADMIN_SETUP_ALLOW_REMOTE", "1")
    assert client.get("/setup", environ_base=REMOTE).status_code == 403
    assert client.post("/setup", data={}, environ_base=REMOTE).status_code == 403


def test_remote_setup_locked_after_configured_even_with_flag(client, monkeypatch):
    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    monkeypatch.setenv("ADADMIN_SETUP_ALLOW_REMOTE", "1")
    config.save_config(dict(config.DEFAULTS))
    assert client.get("/setup", environ_base=REMOTE).status_code == 403
    assert client.post("/setup", data=_setup_data(),
                       environ_base=REMOTE).status_code == 403


def test_setup_done_remote_follows_remote_setup_flag_in_container(
        client, monkeypatch):
    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    monkeypatch.delenv("ADADMIN_SETUP_ALLOW_REMOTE", raising=False)
    assert client.get("/setup/done", environ_base=REMOTE).status_code == 403
    monkeypatch.setenv("ADADMIN_SETUP_ALLOW_REMOTE", "1")
    r = client.get("/setup/done", environ_base=REMOTE)
    assert r.status_code == 200
    assert "Setup Selesai" in r.get_data(as_text=True)


def test_setup_done_remote_denied_in_local_mode_even_with_env_flag(
        client, monkeypatch):
    monkeypatch.delenv("ADADMIN_CONTAINER", raising=False)
    monkeypatch.setenv("ADADMIN_SETUP_ALLOW_REMOTE", "1")
    assert client.get("/setup/done", environ_base=REMOTE).status_code == 403


def test_container_compute_bind_always_8080(monkeypatch):
    import app.main as m

    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    assert m.compute_bind(False) == ("0.0.0.0", 8080)
    assert m.compute_bind(True, {"http_port": 18080}) == ("0.0.0.0", 8080)


def test_local_compute_bind_unchanged(monkeypatch):
    import app.main as m

    monkeypatch.delenv("ADADMIN_CONTAINER", raising=False)
    assert m.compute_bind(False) == ("127.0.0.1", 8080)
    assert m.compute_bind(True, {"http_port": 9090}) == ("0.0.0.0", 9090)


def test_container_setup_forces_port_8080_and_relative_redirect(
        client, monkeypatch):
    import app.main as m

    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    monkeypatch.setattr(m.ad_module, "connect", lambda *a, **k: FakeConn())
    r = client.post("/setup", data=_setup_data(http_port="18080"))
    assert r.status_code == 302
    assert r.headers["Location"] == "/setup/done"
    assert config.load_config()["http_port"] == 8080


def test_container_setup_form_explains_docker_port(client, monkeypatch):
    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    html = client.get("/setup").get_data(as_text=True)
    assert 'name="http_port"' in html
    assert "readonly" in html
    assert "Docker" in html or "docker-compose" in html


def test_container_settings_shows_and_keeps_port_8080(client, monkeypatch):
    login_full(client, monkeypatch)
    old_cfg = dict(config.DEFAULTS)
    old_cfg.update(base_dn="DC=corp,DC=local", http_port=18080)
    config.save_config(old_cfg)
    monkeypatch.setenv("ADADMIN_CONTAINER", "1")

    html = client.get("/settings").get_data(as_text=True)
    assert 'name="http_port"' in html
    assert 'value="8080"' in html
    assert "readonly" in html

    r = client.post("/settings", data={
        "dc_host": "10.9.9.9", "ldaps_port": "636",
        "base_dn": "DC=corp,DC=local", "http_port": "9999",
        "session_timeout_min": "30", "ldaps_verify": "full",
    })
    assert r.status_code == 302
    saved = config.load_config()
    assert saved["dc_host"] == "10.9.9.9"
    assert saved["http_port"] == 8080


def test_container_setup_done_uses_request_host(client, monkeypatch):
    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    r = client.get("/setup/done", headers={"Host": "adadmin.internal:8088"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "http://adadmin.internal:8088" in html
    assert "Docker" in html or "container" in html


def test_container_app_starts_ad_probe_in_background(tmp_db, monkeypatch):
    import app.main as m

    started = threading.Event()
    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    monkeypatch.setattr(m, "probe_ad", lambda app: started.set())
    m.create_app()
    assert started.wait(2.0)


def test_non_container_app_does_not_start_probe_at_factory(tmp_db, monkeypatch):
    import app.main as m

    started = threading.Event()
    monkeypatch.delenv("ADADMIN_CONTAINER", raising=False)
    monkeypatch.setattr(m, "probe_ad", lambda app: started.set())
    m.create_app()
    assert started.wait(0.05) is False
