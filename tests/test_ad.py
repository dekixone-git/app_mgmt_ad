# tests/test_ad.py
from ldap3 import MODIFY_REPLACE
from app import ad
from tests.fakes import FakeConn


def test_reset_password_single_modify_with_quoting():
    conn = FakeConn()
    ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026')
    assert len(conn.modify_calls) == 1
    mods = conn.modify_calls[0]
    assert set(mods) == {"unicodePwd", "pwdLastSet"}
    assert mods["pwdLastSet"] == [(MODIFY_REPLACE, 0)]
    # controller ruling: corrected to include the closing quote produced by
    # the spec algorithm ('"%s"' % new_password); brief line 34 omitted it.
    expected = ('"S3cret!"2026"').encode("utf-16-le")
    assert mods["unicodePwd"] == [(MODIFY_REPLACE, expected)]


def test_search_users_parses_uac_and_pwdlastset():
    conn = FakeConn(entries=[
        {"dn": "CN=Boss,DC=x", "sAMAccountName": "boss", "displayName": "The Boss",
         "userAccountControl": 514, "pwdLastSet": 0},          # 514 = 512+2 → disabled
        {"dn": "CN=U2,DC=x", "sAMAccountName": "u2", "displayName": "User Two",
         "userAccountControl": 512, "pwdLastSet": 133000000000000000},
    ])
    users = ad.search_users(conn, "DC=x", "bo")
    assert users[0] == {"dn": "CN=Boss,DC=x", "sam": "boss", "display_name": "The Boss",
                        "disabled": True, "must_change_pwd": True, "uac": 514}
    assert users[1]["disabled"] is False
    assert users[1]["must_change_pwd"] is False


def test_set_disabled_preserves_other_flags():
    conn = FakeConn(uac=512 + 65536)  # NORMAL_ACCOUNT + DONT_EXPIRE_PASSWORD
    ad.set_disabled(conn, "CN=u1", True)
    assert conn.modify_calls[0]["userAccountControl"] == [(MODIFY_REPLACE, 512 + 65536 + 2)]
    ad.set_disabled(conn, "CN=u1", False)
    assert conn.modify_calls[1]["userAccountControl"] == [(MODIFY_REPLACE, 512 + 65536)]


def test_connect_wraps_bind_error(monkeypatch):
    monkeypatch.setattr(ad, "Connection", lambda *a, **k: FakeConn(bind_error=True))
    try:
        ad.connect({"dc_host": "10.2.7.2", "ldaps_port": 636, "ldaps_verify": "full"},
                   "CORP\\u", "bad")
        raise AssertionError("expected AdError")
    except ad.AdError:
        pass
