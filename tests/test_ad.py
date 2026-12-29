# tests/test_ad.py
import ssl
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from ldap3 import MODIFY_REPLACE
from app import ad
from tests.fakes import FakeConn, FakeEntry, PagedFakeConn


def test_reset_password_must_change_uses_two_modifies_with_quoting():
    conn = FakeConn()
    ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026')
    assert len(conn.modify_calls) == 2
    pw_mod, flag_mod = conn.modify_calls
    assert set(pw_mod) == {"unicodePwd"}
    assert set(flag_mod) == {"pwdLastSet"}
    assert flag_mod["pwdLastSet"] == [(MODIFY_REPLACE, 0)]
    expected = ('"S3cret!"2026"').encode("utf-16-le")
    assert pw_mod["unicodePwd"] == [(MODIFY_REPLACE, expected)]


def test_reset_password_without_must_change_unexpires_password():
    conn = FakeConn()
    ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026', must_change=False)
    assert len(conn.modify_calls) == 2
    pw_mod, flag_mod = conn.modify_calls
    assert set(pw_mod) == {"unicodePwd"}
    assert set(flag_mod) == {"pwdLastSet"}
    assert flag_mod["pwdLastSet"] == [(MODIFY_REPLACE, -1)]
    expected = ('"S3cret!"2026"').encode("utf-16-le")
    assert pw_mod["unicodePwd"] == [(MODIFY_REPLACE, expected)]


def test_reset_password_clears_dont_expire_flag_for_must_change():
    conn = FakeConn(uac=512 + 65536, pwd_last_set=133000000000000000)
    cleared = ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026')
    assert cleared is True
    assert len(conn.modify_calls) == 3
    pw_mod, uac_mod, flag_mod = conn.modify_calls
    assert set(pw_mod) == {"unicodePwd"}
    assert uac_mod["userAccountControl"] == [(MODIFY_REPLACE, 512)]
    assert flag_mod["pwdLastSet"] == [(MODIFY_REPLACE, 0)]


def test_reset_password_without_dont_expire_does_not_touch_uac():
    conn = FakeConn(uac=512, pwd_last_set=133000000000000000)
    cleared = ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026')
    assert cleared is False
    assert len(conn.modify_calls) == 2
    assert set(conn.modify_calls[1]) == {"pwdLastSet"}


def test_reset_password_verifies_pwd_last_set_really_zero_for_must_change():
    class IgnoresPwdLastSet(FakeConn):
        def modify(self, dn, changes):
            result = super().modify(dn, changes)
            if "pwdLastSet" in changes:
                self._attrs["pwdLastSet"] = 133000000000000000
            return result

    conn = IgnoresPwdLastSet(uac=512, pwd_last_set=133000000000000000)
    with pytest.raises(ad.AdError) as exc:
        ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026')
    assert "password changed" in exc.value.message
    assert "verification failed" in exc.value.message
    assert "S3cret" not in exc.value.message


def test_reset_password_must_change_false_verifies_pwd_last_set_not_zero():
    class IgnoresPwdLastSet(FakeConn):
        def modify(self, dn, changes):
            result = super().modify(dn, changes)
            if "pwdLastSet" in changes:
                self._attrs["pwdLastSet"] = 0
            return result

    conn = IgnoresPwdLastSet(uac=512, pwd_last_set=0)
    with pytest.raises(ad.AdError) as exc:
        ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026', must_change=False)
    assert "password changed" in exc.value.message
    assert "verification failed" in exc.value.message
    assert "S3cret" not in exc.value.message


def test_reset_password_reports_flag_failure_after_password_changed():
    class SecondModifyFails(FakeConn):
        def __init__(self):
            super().__init__()
            self.modify_count = 0

        def modify(self, dn, changes):
            self.modify_count += 1
            result = super().modify(dn, changes)
            if self.modify_count == 2:
                self.result = {"result": 50,
                               "description": "insufficientAccessRights",
                               "message": "denied"}
            return result

    conn = SecondModifyFails()
    with pytest.raises(ad.AdError) as exc:
        ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026')
    assert "password changed" in exc.value.message
    assert "insufficientAccessRights" in exc.value.message
    assert "S3cret" not in exc.value.message
    assert len(conn.modify_calls) == 2


def test_search_groups_discovers_units_with_users_ou():
    conn = FakeConn(entries=[
        FakeEntry("OU=users,OU=TI,DC=dgip,DC=go,DC=id", {}),
        FakeEntry("OU=users,OU=HCDI,DC=dgip,DC=go,DC=id", {}),
        FakeEntry("OU=users,OU=Nested,OU=TI,DC=dgip,DC=go,DC=id", {}),
        FakeEntry("OU=users,DC=dgip,DC=go,DC=id", {}),
    ])
    groups = ad.search_groups(conn, "DC=dgip,DC=go,DC=id")
    assert groups == [
        {"name": "HCDI", "dn": "OU=users,OU=HCDI,DC=dgip,DC=go,DC=id"},
        {"name": "TI", "dn": "OU=users,OU=TI,DC=dgip,DC=go,DC=id"},
    ]


def test_search_groups_parses_escaped_and_case_insensitive_dns():
    escaped_dn = r"OU=users,OU=Sales\, East,DC=dgip,DC=go,DC=id"
    upper_dn = "ou=USERS,ou=TI,DC=DGIP,DC=GO,DC=ID"
    conn = FakeConn(entries=[
        FakeEntry(escaped_dn, {}),
        FakeEntry(upper_dn, {}),
        FakeEntry("OU=users,OU=Other,DC=other,DC=x", {}),
    ])
    groups = ad.search_groups(conn, "DC=dgip,DC=go,DC=id")
    assert groups == [
        {"name": "Sales, East", "dn": escaped_dn},
        {"name": "TI", "dn": upper_dn},
    ]


def test_search_groups_follows_paged_results():
    first = [FakeEntry("OU=users,OU=TI,DC=dgip,DC=go,DC=id", {})]
    second = [FakeEntry("OU=users,OU=HCDI,DC=dgip,DC=go,DC=id", {})]
    conn = PagedFakeConn({None: (first, b"page-2"),
                          b"page-2": (second, None)})
    groups = ad.search_groups(conn, "DC=dgip,DC=go,DC=id")
    assert [g["name"] for g in groups] == ["HCDI", "TI"]
    assert [call["paged_cookie"] for call in conn.page_calls] == [None, b"page-2"]


def test_search_users_parses_uac_and_pwdlastset():
    conn = FakeConn(entries=[
        FakeEntry("CN=Boss,DC=x", {"sAMAccountName": "boss", "displayName": "The Boss",
                                   "userAccountControl": 514, "pwdLastSet": 0}),
        FakeEntry("CN=U2,DC=x", {"sAMAccountName": "u2", "displayName": "User Two",
                                 "userAccountControl": 512,
                                 "pwdLastSet": 133000000000000000}),
    ])  # 514 = 512+2 → disabled
    users = ad.search_users(conn, "DC=x", "bo")
    assert users[0] == {"dn": "CN=Boss,DC=x", "sam": "boss", "display_name": "The Boss",
                        "disabled": True, "must_change_pwd": True, "uac": 514}
    assert users[1]["disabled"] is False
    assert users[1]["must_change_pwd"] is False


def test_search_users_parses_formatted_pwd_last_set():
    # Real ldap3 with Server(get_info='SCHEMA') formats pwdLastSet as an AD
    # timestamp datetime; raw int 0 becomes datetime(1601, 1, 1, UTC).
    epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
    set_at = datetime(2022, 6, 18, 4, 26, 40, tzinfo=timezone.utc)
    conn = FakeConn(entries=[
        FakeEntry("CN=A,DC=x", {"sAMAccountName": "a", "userAccountControl": 512,
                                "pwdLastSet": epoch}),
        FakeEntry("CN=B,DC=x", {"sAMAccountName": "b", "userAccountControl": 512,
                                "pwdLastSet": "0"}),
        FakeEntry("CN=C,DC=x", {"sAMAccountName": "c", "userAccountControl": 512,
                                "pwdLastSet": set_at}),
    ])
    users = ad.search_users(conn, "DC=x", "")
    assert users[0]["must_change_pwd"] is True
    assert users[1]["must_change_pwd"] is True
    assert users[2]["must_change_pwd"] is False


def test_search_users_sends_escaped_filter_and_records_call():
    conn = FakeConn(entries=[])
    users = ad.search_users(conn, "DC=x", 'a*b(c)\\')
    assert users == []
    (base, search_filter, attributes) = conn.search_calls[0]
    assert base == "DC=x"
    escaped = "a\\2ab\\28c\\29\\5c"
    assert search_filter == ("(&(objectCategory=person)(objectClass=user)"
                             f"(|(sAMAccountName=*{escaped}*)"
                             f"(displayName=*{escaped}*)"
                             f"(cn=*{escaped}*)"
                             f"(givenName=*{escaped}*)"
                             f"(sn=*{escaped}*)))")
    assert attributes == ["sAMAccountName", "displayName", "cn", "givenName",
                          "middleName", "sn", "userAccountControl", "pwdLastSet"]


def test_search_users_uses_cn_when_display_name_is_nip():
    conn = FakeConn(entries=[
        FakeEntry("CN=Andi Rahmansyah,OU=users,OU=PH,DC=dgip,DC=go,DC=id", {
            "sAMAccountName": "197506092009121002",
            "displayName": "197506092009121002",
            "cn": "Andi Rahmansyah",
            "givenName": "Andi",
            "sn": "Rahmansyah",
            "userAccountControl": 512,
            "pwdLastSet": 0,
        }),
    ])
    users = ad.search_users(conn, "OU=users,OU=PH,DC=dgip,DC=go,DC=id", "")
    assert users[0]["sam"] == "197506092009121002"
    assert users[0]["display_name"] == "Andi Rahmansyah"


def test_search_users_builds_name_from_given_and_surname_when_other_names_are_nip():
    conn = FakeConn(entries=[
        FakeEntry("CN=197506092009121002,DC=x", {
            "sAMAccountName": "197506092009121002",
            "displayName": "197506092009121002",
            "cn": "197506092009121002",
            "givenName": "Andi",
            "middleName": "",
            "sn": "Rahmansyah",
            "userAccountControl": 512,
            "pwdLastSet": 0,
        }),
    ])
    users = ad.search_users(conn, "DC=x", "")
    assert users[0]["display_name"] == "Andi Rahmansyah"


def test_search_users_ignores_numeric_names_equal_to_nip():
    conn = FakeConn(entries=[
        FakeEntry("CN=u,DC=x", {
            "sAMAccountName": "197506092009121002",
            "displayName": "197506092009121002",
            "cn": "197506092009121002",
            "givenName": "197506092009121002",
            "sn": "197506092009121002",
            "userAccountControl": 512,
            "pwdLastSet": 0,
        }),
    ])
    users = ad.search_users(conn, "DC=x", "")
    assert users[0]["display_name"] == ""


def test_search_users_empty_query_uses_single_wildcard_filter():
    conn = FakeConn(entries=[])
    ad.search_users(conn, "OU=users,OU=TI,DC=x", "")
    (base, search_filter, _attributes) = conn.search_calls[0]
    assert base == "OU=users,OU=TI,DC=x"
    assert search_filter == (
        "(&(objectCategory=person)(objectClass=user)(sAMAccountName=*))"
    )


def test_search_users_follows_paged_results_until_all_users_returned():
    first = [FakeEntry("CN=A,DC=x", {"sAMAccountName": "a",
                                     "userAccountControl": 512, "pwdLastSet": 0})]
    second = [FakeEntry("CN=B,DC=x", {"sAMAccountName": "b",
                                      "userAccountControl": 514, "pwdLastSet": 0})]
    conn = PagedFakeConn({None: (first, b"page-2"),
                          b"page-2": (second, None)})
    users = ad.search_users(conn, "DC=x", "")
    assert [u["sam"] for u in users] == ["a", "b"]
    assert [call["paged_cookie"] for call in conn.page_calls] == [None, b"page-2"]
    assert all(call["paged_size"] for call in conn.page_calls)


def test_search_users_missing_display_name_falls_back_to_empty():
    conn = FakeConn(entries=[
        FakeEntry("CN=X,DC=x", {"sAMAccountName": "x", "userAccountControl": 512,
                                "pwdLastSet": 133000000000000000}),
    ])
    users = ad.search_users(conn, "DC=x", "x")
    assert users[0]["display_name"] == ""
    assert users[0]["sam"] == "x"


def test_search_users_raises_on_nonzero_result_code():
    conn = FakeConn(entries=[])
    conn.result = {"result": 53, "description": "unwillingToPerform",
                   "message": "server busy"}
    with pytest.raises(ad.AdError) as exc:
        ad.search_users(conn, "DC=x", "bo")
    assert "unwillingToPerform" in exc.value.message


def test_set_disabled_preserves_other_flags():
    conn = FakeConn(uac=512 + 65536)  # NORMAL_ACCOUNT + DONT_EXPIRE_PASSWORD
    ad.set_disabled(conn, "CN=u1", True)
    assert conn.modify_calls[0]["userAccountControl"] == [(MODIFY_REPLACE, 512 + 65536 + 2)]
    ad.set_disabled(conn, "CN=u1", False)
    assert conn.modify_calls[1]["userAccountControl"] == [(MODIFY_REPLACE, 512 + 65536)]


def test_set_disabled_escapes_dn_in_search_filter():
    conn = FakeConn(uac=514)
    dn = "CN=User (Tmp)\\ Sales,DC=x"
    ad.set_disabled(conn, dn, False)
    (base, search_filter, attributes) = conn.search_calls[0]
    assert base == dn
    assert search_filter == "(distinguishedName=CN=User \\28Tmp\\29\\5c Sales,DC=x)"
    assert attributes == ["userAccountControl"]
    assert conn.modify_calls[0]["userAccountControl"] == [(MODIFY_REPLACE, 512)]


def test_set_disabled_raises_when_user_not_found():
    conn = FakeConn(entries=[])
    with pytest.raises(ad.AdError) as exc:
        ad.set_disabled(conn, "CN=ghost", True)
    assert "CN=ghost" in exc.value.message
    assert conn.modify_calls == []


def test_set_disabled_raises_on_nonzero_result_code():
    conn = FakeConn(uac=514)
    conn.result = {"result": 50, "description": "insufficientAccessRights",
                   "message": "denied"}
    with pytest.raises(ad.AdError) as exc:
        ad.set_disabled(conn, "CN=u1", True)
    assert "denied" in exc.value.message


def test_reset_password_raises_on_nonzero_result_code():
    conn = FakeConn()
    conn.result = {"result": 19, "description": "constraintViolation",
                   "message": "password policy"}
    with pytest.raises(ad.AdError) as exc:
        ad.reset_password(conn, "CN=u1,DC=x", 'S3cret!"2026')
    assert "password policy" in exc.value.message
    assert len(conn.modify_calls) == 1


def test_connect_builds_server_and_passes_kwargs(monkeypatch):
    ok = FakeConn()
    factory = MagicMock(return_value=ok)
    monkeypatch.setattr(ad, "Connection", factory)
    for verify, expected_validate in (("full", ssl.CERT_REQUIRED),
                                      ("none", ssl.CERT_NONE)):
        factory.reset_mock()
        conn = ad.connect({"dc_host": "10.2.7.2", "ldaps_port": 636,
                           "ldaps_verify": verify}, "CORP\\u", "pw")
        assert conn is ok
        server = factory.call_args.args[0]
        assert server.host == "10.2.7.2"
        assert server.port == 636
        assert server.ssl is True
        assert server.tls.validate == expected_validate
        assert factory.call_args.kwargs == {"user": "CORP\\u", "password": "pw",
                                            "auto_bind": True}


def test_connect_unexpected_ldaps_verify_fails_closed(monkeypatch):
    ok = FakeConn()
    factory = MagicMock(return_value=ok)
    monkeypatch.setattr(ad, "Connection", factory)
    ad.connect({"dc_host": "10.2.7.2", "ldaps_port": 636,
                "ldaps_verify": "bogus"}, "CORP\\u", "pw")
    server = factory.call_args.args[0]
    assert server.tls.validate == ssl.CERT_REQUIRED


def test_connect_wraps_bind_error(monkeypatch):
    monkeypatch.setattr(ad, "Connection", lambda *a, **k: FakeConn(bind_error=True))
    try:
        ad.connect({"dc_host": "10.2.7.2", "ldaps_port": 636, "ldaps_verify": "full"},
                   "CORP\\u", "bad")
        raise AssertionError("expected AdError")
    except ad.AdError:
        pass
