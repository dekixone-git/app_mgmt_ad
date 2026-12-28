# tests/test_dashboard.py
from app import audit
from tests.conftest import login_full

FAKE_USERS = [{"dn": "CN=Boss,DC=x", "sam": "boss", "display_name": "The Boss",
               "disabled": False, "must_change_pwd": True, "uac": 512}]


def test_search_users(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    monkeypatch.setattr(m.ad_module, "search_users", lambda conn, base, q: FAKE_USERS)
    r = client.get("/api/users?q=bo")
    assert r.status_code == 200
    assert r.get_json()[0]["sam"] == "boss"


def test_reset_password_success_audited(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    calls = {}
    monkeypatch.setattr(m.ad_module, "reset_password", lambda conn, dn, pw: calls.update(dn=dn))
    r = client.post("/api/users/reset-password",
                    json={"dn": "CN=Boss,DC=x", "password": "New1!AAAA"})
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert calls["dn"] == "CN=Boss,DC=x"
    assert any(e["action"] == "reset_password" and e["target"] == "CN=Boss,DC=x"
               for e in audit.recent())


def test_ad_error_surfaces_as_400_not_500(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    def boom(conn, dn, pw):
        raise m.ad_module.AdError("password tidak memenuhi kebijakan")
    monkeypatch.setattr(m.ad_module, "reset_password", boom)
    r = client.post("/api/users/reset-password",
                    json={"dn": "CN=Boss,DC=x", "password": "weak"})
    assert r.status_code == 400
    assert "kebijakan" in r.get_json()["error"]


def test_settings_change_own_password(client, monkeypatch):
    login_full(client, monkeypatch)
    r = client.post("/settings", data={"old_password": "Secret1!A", "new_password": "New1!AAAA"})
    assert r.status_code == 302
    from app import admin_store
    assert admin_store.verify_admin("admin1", "New1!AAAA") is True


def test_settings_rejects_short_new_password(client, monkeypatch):
    login_full(client, monkeypatch)
    r = client.post("/settings", data={"old_password": "Secret1!A",
                                       "new_password": "short"})
    assert r.status_code == 200
    from app import admin_store
    assert admin_store.verify_admin("admin1", "Secret1!A") is True


def test_dashboard_requires_ad_layer(client):
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    assert client.get("/").status_code == 302
