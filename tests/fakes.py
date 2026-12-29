# tests/fakes.py
# Test doubles for ldap3, shared by ad and web tests.

from ldap3 import MODIFY_REPLACE


class FakeAttr:
    """Mimics an ldap3 attribute holder: entry["attr"].value."""

    def __init__(self, value):
        self.value = value


class FakeEntry:
    """Mimics a real ldap3 entry: mapping-style access via `entry["attr"]`.

    The real `EntryBase` exposes the DN only through the `entry_dn`
    property (there is no `.dn` attribute), so this fake deliberately
    provides only `entry_dn` — tests must exercise the same shape as a
    real `Connection.entries` result.
    """

    def __init__(self, dn, attributes):
        self.entry_dn = dn
        self._attributes = {name: FakeAttr(value) for name, value in attributes.items()}

    def __getitem__(self, name):
        return self._attributes[name]

    def __contains__(self, name):
        return name in self._attributes


class FakeConn:
    """Minimal ldap3.Connection stand-in.

    With `entries` given, every search returns those entries unchanged
    (simple mode). Without `entries`, a search synthesizes one entry for
    the searched base carrying `uac`, so set_disabled exercises the LDAP
    roundtrip instead of reading the ctor arg directly.
    """

    def __init__(self, entries=None, bind_error=None, uac=512, pwd_last_set=0):
        self.bind_error = bind_error
        self.result = {"result": 0}
        self.modify_calls = []
        self.search_calls = []
        self.entries = []
        self._bound = bind_error is None
        self._uac = uac
        self._attrs = {"userAccountControl": uac, "pwdLastSet": pwd_last_set}
        self._entries = None if entries is None else list(entries)

    @property
    def bound(self) -> bool:
        return self._bound

    def search(self, base, filter, attributes=None, **_ignored):
        # Extra ldap3 kwargs (search_scope, size_limit, ...) are ignored.
        self.search_calls.append((base, filter, attributes))
        if self._entries is None:
            self.entries = [FakeEntry(base, dict(self._attrs))]
        else:
            self.entries = list(self._entries)
        return True

    def modify(self, dn, changes):
        self.modify_calls.append(dict(changes))
        for attr in ("userAccountControl", "pwdLastSet"):
            if attr not in changes:
                continue
            operation, value = changes[attr][-1]
            if operation == MODIFY_REPLACE:
                if attr == "pwdLastSet" and value == -1:
                    # AD replaces -1 with the current timestamp (non-zero).
                    value = 133000000000000000
                self._attrs[attr] = value
                if attr == "userAccountControl":
                    self._uac = value
        return True

    def extend(self, *args, **kwargs):
        # Present for ldap3.Connection interface parity; unused by ad.py.
        return None

    def unbind(self):
        self._bound = False


class PagedFakeConn(FakeConn):
    """FakeConn that serves pages keyed by the incoming paged cookie.

    Mirrors LDAP paged-results control shape:
    result["controls"]["1.2.840.113556.1.4.319"]["value"]["cookie"].
    An unpaged search emulates AD's server-side MaxPageSize failure.
    """

    def __init__(self, pages):
        super().__init__(entries=[])
        self._pages = pages
        self.page_calls = []

    def search(self, base, filter, attributes=None, **kwargs):
        self.search_calls.append((base, filter, attributes))
        paged_size = kwargs.get("paged_size")
        paged_cookie = kwargs.get("paged_cookie")
        self.page_calls.append({"paged_size": paged_size,
                                "paged_cookie": paged_cookie})
        if not paged_size:
            self.entries = list(next(iter(self._pages.values()))[0])
            self.result = {"result": 4, "description": "sizeLimitExceeded",
                           "message": "MaxPageSize exceeded"}
            return False
        key = None if paged_cookie in (b"", "") else paged_cookie
        entries, next_cookie = self._pages[key]
        self.entries = list(entries)
        self.result = {"result": 0, "description": "success"}
        if next_cookie is not None:
            self.result["controls"] = {
                "1.2.840.113556.1.4.319": {"value": {"cookie": next_cookie}}
            }
        return True
