# tests/test_dashboard.py
from app import audit
from tests.conftest import login_full

FAKE_USERS = [{"dn": "CN=Boss,DC=x", "sam": "boss", "display_name": "The Boss",
               "disabled": False, "must_change_pwd": True, "uac": 512}]
FAKE_GROUPS = [{"name": "TI", "dn": "OU=users,OU=TI,DC=x"},
               {"name": "HCDI", "dn": "OU=users,OU=HCDI,DC=x"}]


def test_groups_list(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    monkeypatch.setattr(m.ad_module, "search_groups", lambda conn, base: FAKE_GROUPS)
    r = client.get("/api/groups")
    assert r.status_code == 200
    assert r.get_json() == FAKE_GROUPS


def test_search_users(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    monkeypatch.setattr(m.ad_module, "search_groups", lambda conn, base: FAKE_GROUPS)
    seen = {}
    monkeypatch.setattr(m.ad_module, "search_users",
                        lambda conn, base, q: seen.update(base=base, q=q) or FAKE_USERS)
    r = client.get("/api/users", query_string={"group": FAKE_GROUPS[0]["dn"], "q": "bo"})
    assert r.status_code == 200
    assert r.get_json()[0]["sam"] == "boss"
    assert seen == {"base": FAKE_GROUPS[0]["dn"], "q": "bo"}


def test_search_users_empty_query_forwarded(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    monkeypatch.setattr(m.ad_module, "search_groups", lambda conn, base: FAKE_GROUPS)
    seen = {}
    monkeypatch.setattr(m.ad_module, "search_users",
                        lambda conn, base, q: seen.update(base=base, q=q) or [])
    r = client.get("/api/users", query_string={"group": FAKE_GROUPS[0]["dn"]})
    assert r.status_code == 200
    assert seen == {"base": FAKE_GROUPS[0]["dn"], "q": ""}


def test_groups_list_surfaces_ad_error_as_400(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m

    def boom(conn, base):
        raise m.ad_module.AdError("ldap down")

    monkeypatch.setattr(m.ad_module, "search_groups", boom)
    r = client.get("/api/groups")
    assert r.status_code == 400
    assert "ldap down" in r.get_json()["error"]


def test_groups_list_cached_for_subsequent_user_searches(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    calls = []

    def fake_groups(conn, base):
        calls.append(base)
        return FAKE_GROUPS

    monkeypatch.setattr(m.ad_module, "search_groups", fake_groups)
    monkeypatch.setattr(m.ad_module, "search_users", lambda conn, base, q: [])
    assert client.get("/api/groups").status_code == 200
    assert client.get("/api/users", query_string={
        "group": FAKE_GROUPS[0]["dn"], "q": "a"}).status_code == 200
    assert client.get("/api/users", query_string={
        "group": FAKE_GROUPS[0]["dn"], "q": "ab"}).status_code == 200
    assert len(calls) == 1


def test_search_users_requires_valid_group(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    monkeypatch.setattr(m.ad_module, "search_groups", lambda conn, base: FAKE_GROUPS)

    def unexpected(conn, base, q):
        raise AssertionError("search_users should not run")

    monkeypatch.setattr(m.ad_module, "search_users", unexpected)
    r = client.get("/api/users", query_string={"q": "bo"})
    assert r.status_code == 400
    assert "group" in r.get_json()["error"].lower()
    r = client.get("/api/users", query_string={"group": "OU=evil,DC=x", "q": "bo"})
    assert r.status_code == 400
    assert "group" in r.get_json()["error"].lower()


def test_reset_password_success_audited(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    calls = {}
    monkeypatch.setattr(
        m.ad_module, "reset_password",
        lambda conn, dn, pw, must_change: calls.update(dn=dn, must_change=must_change))
    r = client.post("/api/users/reset-password",
                    json={"dn": "CN=Boss,DC=x", "password": "New1!AAAA",
                          "must_change": True})
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert calls == {"dn": "CN=Boss,DC=x", "must_change": True}
    assert any(e["action"] == "reset_password" and e["target"] == "CN=Boss,DC=x"
               and e["detail"] == "must_change" for e in audit.recent())


def test_reset_password_must_change_false_forwarded(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    calls = {}
    monkeypatch.setattr(
        m.ad_module, "reset_password",
        lambda conn, dn, pw, must_change: calls.update(dn=dn, must_change=must_change))
    r = client.post("/api/users/reset-password",
                    json={"dn": "CN=Boss,DC=x", "password": "New1!AAAA",
                          "must_change": False})
    assert r.status_code == 200
    assert calls == {"dn": "CN=Boss,DC=x", "must_change": False}
    assert audit.recent()[0]["detail"] == "default_password"


def test_reset_password_cleared_dont_expire_reported_and_audited(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    monkeypatch.setattr(m.ad_module, "reset_password",
                        lambda conn, dn, pw, must_change: True)
    r = client.post("/api/users/reset-password",
                    json={"dn": "CN=Boss,DC=x", "password": "New1!AAAA",
                          "must_change": True})
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "cleared_password_never_expires": True}
    assert audit.recent()[0]["detail"] == (
        "must_change; cleared_password_never_expires")


def test_reset_password_rejects_non_boolean_must_change(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m

    def unexpected(conn, dn, pw, must_change):
        raise AssertionError("reset_password should not run")

    monkeypatch.setattr(m.ad_module, "reset_password", unexpected)
    r = client.post("/api/users/reset-password",
                    json={"dn": "CN=Boss,DC=x", "password": "New1!AAAA",
                          "must_change": "false"})
    assert r.status_code == 400
    assert "must_change" in r.get_json()["error"]


def test_ad_error_surfaces_as_400_not_500(client, monkeypatch):
    login_full(client, monkeypatch)
    import app.main as m
    def boom(conn, dn, pw, must_change):
        raise m.ad_module.AdError("password tidak memenuhi kebijakan")
    monkeypatch.setattr(m.ad_module, "reset_password", boom)
    r = client.post("/api/users/reset-password",
                    json={"dn": "CN=Boss,DC=x", "password": "weak",
                          "must_change": True})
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


def test_dashboard_renders_group_search_and_must_change_controls(client, monkeypatch):
    login_full(client, monkeypatch)
    r = client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    for marker in ('id="group-list"', 'id="search-input"', 'id="must-change"',
                   "User must change password at next logon"):
        assert marker in html


def test_dashboard_user_table_has_four_columns(client, monkeypatch):
    login_full(client, monkeypatch)
    html = client.get("/").get_data(as_text=True)
    headers = ["<th>NIP</th>", "<th>NAMA</th>", "<th>Status</th>",
               "<th>Must Change Password</th>"]
    positions = []
    for header in headers:
        assert header in html
        positions.append(html.index(header))
    assert positions == sorted(positions)


def test_dashboard_script_exposes_active_and_disabled_status(client, monkeypatch):
    login_full(client, monkeypatch)
    js = client.get("/static/app.js").get_data(as_text=True)
    for marker in ('textContent = "active"', 'textContent = "disabled"',
                   "appendStatusBadge", "appendMustChangeBadge",
                   "user.display_name || \"-\"", "user.sam || \"-\"",
                   "cleared_password_never_expires",
                   'dataset.label = "NIP"', 'dataset.label = "NAMA"'):
        assert marker in js


def test_ui_pages_have_viewport_and_responsive_layout(client, monkeypatch):
    for path in ("/login",):
        html = client.get(path).get_data(as_text=True)
        assert 'name="viewport"' in html

    login_full(client, monkeypatch)
    dash = client.get("/").get_data(as_text=True)
    assert 'name="viewport"' in dash
    assert 'class="dashboard-grid"' in dash
    assert 'class="table-wrap"' in dash
    assert 'class="ad-indicator' in dash

    settings = client.get("/settings").get_data(as_text=True)
    assert 'class="settings-grid"' in settings
    assert 'name="ad_service_user"' in settings
    assert 'name="ad_service_pass"' in settings

    audit_html = client.get("/audit").get_data(as_text=True)
    assert 'class="table-wrap"' in audit_html

    css = client.get("/static/style.css").get_data(as_text=True)
    assert "@media" in css
    assert "max-width: 900px" not in css
    assert ".ad-indicator" in css
    assert ".panel-wide" in css
