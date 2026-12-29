import ssl
from datetime import datetime, timezone

from ldap3 import BASE, SUBTREE, MODIFY_REPLACE, Connection, Server, Tls
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import parse_dn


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
_PAGE_SIZE = 500


def _page_cookie(conn):
    controls = (conn.result or {}).get("controls") or {}
    control = controls.get(_PAGED_RESULTS_OID) or {}
    value = control.get("value") if isinstance(control, dict) else None
    if not isinstance(value, dict):
        return None
    return value.get("cookie") or None


def _unescape_dn_value(value: str) -> str:
    if "\\" not in value:
        return value
    raw = bytearray()
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            pair = value[i + 1:i + 3]
            if len(pair) == 2 and all(c in "0123456789abcdefABCDEF" for c in pair):
                raw.append(int(pair, 16))
                i += 3
                continue
            raw.extend(value[i + 1].encode("utf-8"))
            i += 2
            continue
        raw.extend(ch.encode("utf-8"))
        i += 1
    return raw.decode("utf-8", errors="replace")


def _parse_rdns(dn: str) -> list[tuple[str, str]]:
    return [
        (attr.lower(), _unescape_dn_value(value))
        for attr, value, _separator in parse_dn(dn, strip=True)
    ]


def _paged_search(conn, base_dn, search_filter, attributes, operation):
    entries = []
    cookie = None
    while True:
        try:
            conn.search(base_dn, search_filter, search_scope=SUBTREE,
                        attributes=attributes, paged_size=_PAGE_SIZE,
                        paged_cookie=cookie)
        except (LDAPException, OSError) as e:
            raise AdError(f"{operation} failed: {e}") from e
        _check_result(conn, operation)
        entries.extend(conn.entries)
        cookie = _page_cookie(conn)
        if not cookie:
            break
    return entries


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


def _clean_text(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return " ".join(value.split())


def _is_nip_like(value: str, sam: str) -> bool:
    candidate = _clean_text(value)
    if not candidate:
        return True
    sam_value = _clean_text(sam)
    if sam_value and candidate.casefold() == sam_value.casefold():
        return True
    compact = candidate.replace(" ", "").replace(".", "").replace("-", "")
    return compact.isdigit() and len(compact) >= 6


def _display_name(entry, sam: str) -> str:
    for attr in ("displayName", "cn"):
        candidate = _clean_text(_attr(entry, attr, ""))
        if candidate and not _is_nip_like(candidate, sam):
            return candidate
    parts = []
    for attr in ("givenName", "middleName", "sn"):
        part = _clean_text(_attr(entry, attr, ""))
        if part and not _is_nip_like(part, sam):
            parts.append(part)
    if parts:
        return " ".join(parts)
    name = _clean_text(_attr(entry, "name", ""))
    if name and not _is_nip_like(name, sam):
        return name
    return ""


def search_users(conn, base_dn: str, query: str) -> list[dict]:
    query = query.strip()
    if query:
        escaped = escape_filter_chars(query)
        search_filter = (
            "(&(objectCategory=person)(objectClass=user)"
            f"(|(sAMAccountName=*{escaped}*)(displayName=*{escaped}*)"
            f"(cn=*{escaped}*)(givenName=*{escaped}*)(sn=*{escaped}*)))"
        )
    else:
        search_filter = (
            "(&(objectCategory=person)(objectClass=user)(sAMAccountName=*))"
        )
    entries = _paged_search(
        conn, base_dn, search_filter,
        ["sAMAccountName", "displayName", "cn", "givenName", "middleName",
         "sn", "userAccountControl", "pwdLastSet"],
        "user search")
    users = []
    for entry in entries:
        uac = int(_attr(entry, "userAccountControl", 0))
        sam = _attr(entry, "sAMAccountName", "")
        users.append({
            "dn": entry.entry_dn,
            "sam": sam,
            "display_name": _display_name(entry, sam),
            "disabled": bool(uac & 2),
            "must_change_pwd": _is_zero_pwd_last_set(_attr(entry, "pwdLastSet")),
            "uac": uac,
        })
    return users


def search_groups(conn, base_dn: str) -> list[dict]:
    entries = _paged_search(
        conn, base_dn, "(&(objectClass=organizationalUnit)(ou=users))",
        ["distinguishedName"], "group search")
    try:
        base = [(attr, value.casefold()) for attr, value in _parse_rdns(base_dn)]
    except LDAPException as e:
        raise AdError(f"group search failed: {e}") from e
    groups = {}
    for entry in entries:
        try:
            rdns = _parse_rdns(entry.entry_dn)
        except LDAPException:
            continue
        if len(rdns) != len(base) + 2:
            continue
        normalized = [(attr, value.casefold()) for attr, value in rdns]
        if normalized[0] != ("ou", "users") or normalized[2:] != base:
            continue
        attr, name = rdns[1]
        if attr != "ou" or not name:
            continue
        groups[entry.entry_dn] = {"name": name, "dn": entry.entry_dn}
    return sorted(groups.values(), key=lambda g: g["name"].casefold())


_UAC_DONT_EXPIRE_PASSWD = 0x10000


def _read_account_state(conn, dn: str):
    try:
        conn.search(dn, "(objectClass=*)", search_scope=BASE,
                    attributes=["userAccountControl", "pwdLastSet"])
    except (LDAPException, OSError) as e:
        raise AdError(f"account state read failed: {e}") from e
    _check_result(conn, "account state read")
    if not conn.entries:
        raise AdError(f"account not found: {dn}")
    entry = conn.entries[0]
    try:
        uac = int(_attr(entry, "userAccountControl", 0))
    except (TypeError, ValueError):
        uac = 0
    return uac, _attr(entry, "pwdLastSet")


def reset_password(conn, dn: str, new_password: str,
                   must_change: bool = True) -> bool:
    """Reset password and return True if 'Password never expires' was cleared.

    pwdLastSet is written in a separate Modify request because AD updates
    pwdLastSet automatically while processing unicodePwd and would otherwise
    overwrite the flag from the same request. The final state is read back
    because pwdLastSet=0 cannot force a change while UF_DONT_EXPIRE_PASSWD is
    set on the account.
    """
    quoted = ('"%s"' % new_password).encode("utf-16-le")
    try:
        conn.modify(dn, {"unicodePwd": [(MODIFY_REPLACE, quoted)]})
    except (LDAPException, OSError) as e:
        raise AdError(f"password reset failed: {e}") from e
    _check_result(conn, "password reset")

    def state():
        try:
            return _read_account_state(conn, dn)
        except AdError as e:
            raise AdError(f"password changed but {e.message}") from e

    if must_change:
        uac, _ = state()
        cleared_dont_expire = False
        if uac & _UAC_DONT_EXPIRE_PASSWD:
            try:
                conn.modify(dn, {"userAccountControl": [
                    (MODIFY_REPLACE, uac & ~_UAC_DONT_EXPIRE_PASSWD)]})
            except (LDAPException, OSError) as e:
                raise AdError(
                    "password changed but clearing 'Password never expires' "
                    f"failed: {e}") from e
            try:
                _check_result(conn, "clearing 'Password never expires'")
            except AdError as e:
                raise AdError(f"password changed but {e.message}") from e
            cleared_dont_expire = True

        try:
            conn.modify(dn, {"pwdLastSet": [(MODIFY_REPLACE, 0)]})
        except (LDAPException, OSError) as e:
            raise AdError(
                f"password changed but must-change flag update failed: {e}") from e
        try:
            _check_result(conn, "must-change flag update")
        except AdError as e:
            raise AdError(f"password changed but {e.message}") from e

        uac, pwd_last_set = state()
        if (uac & _UAC_DONT_EXPIRE_PASSWD) or not _is_zero_pwd_last_set(pwd_last_set):
            raise AdError(
                "password changed but must-change verification failed: "
                "pwdLastSet is not 0 or 'Password never expires' is still set")
        return cleared_dont_expire

    try:
        conn.modify(dn, {"pwdLastSet": [(MODIFY_REPLACE, -1)]})
    except (LDAPException, OSError) as e:
        raise AdError(
            f"password changed but default-password flag update failed: {e}") from e
    try:
        _check_result(conn, "default-password flag update")
    except AdError as e:
        raise AdError(f"password changed but {e.message}") from e

    _, pwd_last_set = state()
    if pwd_last_set in (None, "") or _is_zero_pwd_last_set(pwd_last_set):
        raise AdError(
            "password changed but default-password verification failed: "
            "pwdLastSet is still 0")
    return False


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
