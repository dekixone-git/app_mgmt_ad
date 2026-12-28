import ssl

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


def _check_result(conn, operation: str) -> None:
    result = conn.result or {}
    code = result.get("result", 0)
    if code != 0:
        detail = " ".join(
            str(part) for part in (result.get("description"), result.get("message")) if part
        )
        raise AdError(f"{operation} failed: {detail}" if detail else f"{operation} failed ({code})")


def connect(cfg: dict, username: str, password: str):
    tls = Tls(validate=ssl.CERT_REQUIRED if cfg["ldaps_verify"] == "full" else ssl.CERT_NONE)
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
    try:
        conn.search(base_dn, search_filter, search_scope=SUBTREE,
                    attributes=["sAMAccountName", "displayName",
                                "userAccountControl", "pwdLastSet"])
    except (LDAPException, OSError) as e:
        raise AdError(f"user search failed: {e}") from e
    _check_result(conn, "user search")
    users = []
    for entry in conn.entries:
        uac = int(_attr(entry, "userAccountControl", 0))
        users.append({
            "dn": entry.dn,
            "sam": _attr(entry, "sAMAccountName", ""),
            "display_name": _attr(entry, "displayName", ""),
            "disabled": bool(uac & 2),
            "must_change_pwd": _attr(entry, "pwdLastSet") == 0,
            "uac": uac,
        })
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
    search_filter = f"(distinguishedName={dn})"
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
