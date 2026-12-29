import ssl
from datetime import datetime, timezone

from ldap3 import SUBTREE, MODIFY_REPLACE, Connection, Server, Tls
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars


class AdError(Exception):
    """LDAP failure whose message is safe to show in the admin UI."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _attr(entry, name, default=""):
    try:
        value = entry[name].value
    except (KeyError, LDAPException):
        return default
    return default if value is None else value


def _is_zero_pwd_last_set(value) -> bool:
    """True when pwdLastSet means "must change at next logon".

    ldap3 formats pwdLastSet (with the bundled AD schema loaded, which is
    the Server default) as an AD timestamp datetime, so the raw 0 becomes
    datetime(1601, 1, 1, UTC); without schema it stays an int or string.
    """
    if isinstance(value, datetime):
        return value == datetime(1601, 1, 1, tzinfo=timezone.utc)
    try:
        return int(value) == 0
    except (TypeError, ValueError):
        return False


_PAGED_RESULTS_OID = "1.2.840.113556.1.4.319"
_USER_PAGE_SIZE = 500


def _page_cookie(conn):
    controls = (conn.result or {}).get("controls") or {}
    control = controls.get(_PAGED_RESULTS_OID) or {}
    value = control.get("value") if isinstance(control, dict) else None
    if not isinstance(value, dict):
        return None
    return value.get("cookie") or None


def _check_result(conn, operation: str) -> None:
    result = conn.result or {}
    code = result.get("result", 0)
    if code != 0:
        detail = " ".join(
            str(part) for part in (result.get("description"), result.get("message")) if part
        )
        raise AdError(f"{operation} failed: {detail}" if detail else f"{operation} failed ({code})")


def connect(cfg: dict, username: str, password: str):
    # Fail closed: only explicit "none" disables verification.
    tls = Tls(validate=ssl.CERT_NONE if cfg["ldaps_verify"] == "none" else ssl.CERT_REQUIRED)
    server = Server(cfg["dc_host"], port=cfg["ldaps_port"], use_ssl=True, tls=tls)
    try:
        conn = Connection(server, user=username, password=password, auto_bind=True)
    except (LDAPException, OSError) as e:
        raise AdError(str(e)) from e
    _check_result(conn, "bind")
    if not conn.bound:
        raise AdError("bind failed: connection is not bound")
    return conn


def search_users(conn, base_dn: str, query: str) -> list[dict]:
    escaped = escape_filter_chars(query)
    search_filter = (
        "(&(objectCategory=person)(objectClass=user)"
        f"(|(sAMAccountName=*{escaped}*)(displayName=*{escaped}*)))"
    )
    users = []
    cookie = None
    while True:
        try:
            conn.search(base_dn, search_filter, search_scope=SUBTREE,
                        attributes=["sAMAccountName", "displayName",
                                    "userAccountControl", "pwdLastSet"],
                        paged_size=_USER_PAGE_SIZE, paged_cookie=cookie)
        except (LDAPException, OSError) as e:
            raise AdError(f"user search failed: {e}") from e
        _check_result(conn, "user search")
        for entry in conn.entries:
            uac = int(_attr(entry, "userAccountControl", 0))
            users.append({
                "dn": entry.entry_dn,
                "sam": _attr(entry, "sAMAccountName", ""),
                "display_name": _attr(entry, "displayName", ""),
                "disabled": bool(uac & 2),
                "must_change_pwd": _is_zero_pwd_last_set(_attr(entry, "pwdLastSet")),
                "uac": uac,
            })
        cookie = _page_cookie(conn)
        if not cookie:
            break
    return users


def reset_password(conn, dn: str, new_password: str) -> None:
    quoted = ('"%s"' % new_password).encode("utf-16-le")
    try:
        conn.modify(dn, {
            "unicodePwd": [(MODIFY_REPLACE, quoted)],
            "pwdLastSet": [(MODIFY_REPLACE, 0)],
        })
    except (LDAPException, OSError) as e:
        raise AdError(f"password reset failed: {e}") from e
    _check_result(conn, "password reset")


def set_disabled(conn, dn: str, disabled: bool) -> None:
    search_filter = f"(distinguishedName={escape_filter_chars(dn)})"
    try:
        conn.search(dn, search_filter, attributes=["userAccountControl"])
    except (LDAPException, OSError) as e:
        raise AdError(f"account lookup failed: {e}") from e
    _check_result(conn, "account lookup")
    if not conn.entries:
        raise AdError(f"account not found: {dn}")
    current = int(_attr(conn.entries[0], "userAccountControl", 0))
    new_uac = (current | 2) if disabled else (current & ~2)
    try:
        conn.modify(dn, {"userAccountControl": [(MODIFY_REPLACE, new_uac)]})
    except (LDAPException, OSError) as e:
        raise AdError(f"account update failed: {e}") from e
    _check_result(conn, "account update")
