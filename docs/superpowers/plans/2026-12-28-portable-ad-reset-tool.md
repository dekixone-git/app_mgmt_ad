# Portable AD Reset Tool — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Single-file portable EXE (Python/Flask) yang memungkinkan 2 admin lokal login dua-lapis dan melakukan reset password + enable/disable akun AD via LDAPS, tanpa RDP ke DC.

**Architecture:** Flask app di laptop admin; state sesi server-side in-memory (kredensial AD tidak pernah ke disk); LDAP operations via `ldap3` over LDAPS; SQLite lokal (`admins.db`) untuk akun admin + audit log; `config.json` di samping EXE; first-run wizard localhost-only lalu rebind ke 0.0.0.0.

**Tech Stack:** Python 3.11+, Flask, ldap3, bcrypt, PyInstaller, pytest.

**Spec:** `docs/superpowers/specs/2026-12-28-portable-ad-reset-tool-design.md`

## Global Constraints

- Python 3.11+; deps: `flask`, `ldap3`, `bcrypt`; dev deps: `pytest`, `pyinstaller`.
- bcrypt cost ≥ 12.
- Kredensial AD hanya di memori proses; **tidak** ke disk, **tidak** ke log, **tidak** ke audit.
- LDAPS wajib TLS, port default 636; `ldaps_verify` = `"full"` (default) atau `"none"` (hanya via pilihan eksplisit di wizard/settings).
- Session cookie: nama `s`, `HttpOnly`, `SameSite=Lax`, tanpa `Secure` (HTTP internal), token `secrets.token_urlsafe(32)`.
- Rate limit login: 5 kegagalan → cooldown 30 detik (HTTP 429).
- Auto-lock: idle 15 menit (konfigurabel di `session_timeout_min`) → drop kredensial AD saja; sesi admin lokal bertahan.
- Tepat 2 akun admin lokal; tiap admin hanya boleh ganti password sendiri.
- Runtime files (`config.json`, `admins.db`) di folder EXE (`data_dir()`), bukan AppData; keduanya di-`.gitignore`.
- DC default `10.2.7.2`.
- Reset password = satu `conn.modify` berisi `unicodePwd` (UTF-16LE quoted) **dan** `pwdLastSet=0`.
- `userAccountControl` diubah read-modify-write, mempertahankan bit lain (bit `ACCOUNTDISABLE` = 2).
- Audit log tidak menyimpan password.
- Binding: `127.0.0.1` saat unconfigured (wizard), `0.0.0.0` setelah setup selesai.
- Frontend HTML/CSS/vanilla JS statis, tanpa build step.
- Verifikasi terhadap DC nyata (`10.2.7.2`) memakai **user uji khusus**, bukan akun produksi.

## Review Focus

- **Password dengan karakter spesial/unicode** — `unicodePwd` harus di-quote + UTF-16LE untuk semua karakter; salah quoting = reset gagal di DC. → test di Task 4.
- **`userAccountControl` read-modify-write** — harus membaca nilai existing lalu set/clear hanya bit 2; overwrite buta = akun rusak (flag lain hilang). → test di Task 4.
- **Idle timeout boundary** — request tepat setelah 15 menit harus drop kredensial AD dan balas 401 (bukan 500, bukan tetap pakai kredensial lama); sesi lokal tetap hidup. → test di Task 5.
- **Error LDAP mentah bocor sebagai 500** — semua operasi AD harus dibungkus `AdError` dan dirender jadi pesan UI/HTTP 400; DC mati, password ditolak kebijakan, hak kurang. → test di Task 6.
- **Wizard terlihat dari LAN saat unconfigured** — bind 127.0.0.1 saat unconfigured + guard `remote_addr` di route `/setup`; setelah setup, guard harus menolak POST ulang. → test di Task 7.

---

### Task 1: Scaffold + config module

**Files:**
- Create: `requirements.txt`, `.gitignore`, `app/__init__.py`, `app/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: —
- Produces:
  - `config.DEFAULTS: dict` → `{"dc_host": "10.2.7.2", "ldaps_port": 636, "base_dn": "", "http_port": 8080, "session_timeout_min": 15, "ldaps_verify": "full"}`
  - `config.data_dir() -> Path` (folder EXE saat frozen, else root repo; override via `config._data_dir_override`)
  - `config.resource_dir() -> Path` (`sys._MEIPASS` saat frozen, else root repo)
  - `config.config_path() -> Path`, `config.load_config() -> dict | None`, `config.save_config(cfg: dict) -> None`, `config.is_configured() -> bool`

- [ ] **Step 1: git init + scaffold files**

`git init` di root repo. Buat `requirements.txt` (flask, ldap3, bcrypt, pytest, pyinstaller), `.gitignore` (`__pycache__/`, `.pytest_cache/`, `build/`, `dist/`, `config.json`, `admins.db`), `app/__init__.py` kosong.

- [ ] **Step 2: Write the failing test**

```python
# tests/test_config.py
from pathlib import Path
from app import config


def test_defaults_and_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    assert config.load_config() is None
    assert config.is_configured() is False
    assert config.DEFAULTS["dc_host"] == "10.2.7.2"
    assert config.DEFAULTS["ldaps_port"] == 636
    assert config.DEFAULTS["session_timeout_min"] == 15
    assert config.DEFAULTS["ldaps_verify"] == "full"

    cfg = dict(config.DEFAULTS, base_dn="DC=corp,DC=local", http_port=8081)
    config.save_config(cfg)
    assert config.load_config() == cfg
    assert config.is_configured() is True
    assert config.config_path() == tmp_path / "config.json"


def test_corrupt_config_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    tmp_path.joinpath("config.json").write_text("{not json", encoding="utf-8")
    assert config.load_config() is None
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python -m pytest tests/test_config.py -v`
Expected: FAIL (`ModuleNotFoundError: app` atau `AttributeError`)

- [ ] **Step 4: Implement `app/config.py`**

Signatures persis seperti blok Produces. `data_dir()`: `Path(sys.executable).parent` bila `getattr(sys, "frozen", False)` else `Path(__file__).resolve().parent.parent`; hormati `_data_dir_override` bila ter-set. `resource_dir()`: `Path(sys._MEIPASS)` saat frozen else root repo. `load_config()`: `None` bila file tidak ada atau JSON tidak valid; merge hasil baca di atas `DEFAULTS` untuk field yang hilang. `is_configured()`: `load_config() is not None`.

- [ ] **Step 5: Run test to verify it passes**

Run: `python -m pytest tests/test_config.py -v`
Expected: PASS (2 tests)

- [ ] **Step 6: Commit**

```bash
git add requirements.txt .gitignore app/ tests/
git commit -m "feat: project scaffold and config module"
```

---

### Task 2: Local admin store (SQLite + bcrypt)

**Files:**
- Create: `app/admin_store.py`
- Test: `tests/test_admin_store.py`

**Interfaces:**
- Consumes: `config.data_dir()` (Task 1)
- Produces:
  - `admin_store.db_path() -> Path` → `data_dir()/"admins.db"`; override via `admin_store._db_override`
  - `admin_store.init_db() -> None` (buat tabel `admins(username TEXT PRIMARY KEY, pw_hash TEXT NOT NULL)` + `audit_log(id INTEGER PRIMARY KEY, ts TEXT, local_admin TEXT, ad_user TEXT, action TEXT, target TEXT, detail TEXT, status TEXT)` bila belum ada; idempotent)
  - `admin_store.create_admins(admins: list[tuple[str, str]]) -> None` — **tepat 2** tuple (username, plaintext); raise `ValueError` bila bukan 2; hash bcrypt cost 12
  - `admin_store.count_admins() -> int`
  - `admin_store.verify_admin(username: str, password: str) -> bool`
  - `admin_store.change_own_password(username: str, old: str, new: str) -> bool` — False bila old salah / user tidak ada

- [ ] **Step 1: Write the failing test**

```python
# tests/test_admin_store.py
from app import admin_store

ADMINS = [("admin1", "Secret1!A"), ("admin2", "Secret2!B")]


def test_create_exactly_two_and_verify(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    admin_store.init_db()
    admin_store.create_admins(ADMINS)
    assert admin_store.count_admins() == 2
    assert admin_store.verify_admin("admin1", "Secret1!A") is True
    assert admin_store.verify_admin("admin1", "wrong") is False
    assert admin_store.verify_admin("ghost", "Secret1!A") is False


def test_create_admins_rejects_wrong_count(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    admin_store.init_db()
    try:
        admin_store.create_admins([("only", "x1!")])
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_change_own_password(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_store, "_db_override", tmp_path / "admins.db")
    admin_store.init_db()
    admin_store.create_admins(ADMINS)
    assert admin_store.change_own_password("admin1", "Secret1!A", "New1!AAAA") is True
    assert admin_store.verify_admin("admin1", "New1!AAAA") is True
    assert admin_store.verify_admin("admin1", "Secret1!A") is False
    assert admin_store.change_own_password("admin1", "bad-old", "zz") is False
    # admin2 tidak terpengaruh
    assert admin_store.verify_admin("admin2", "Secret2!B") is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_admin_store.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `app/admin_store.py`**

`sqlite3` stdlib; bcrypt cost 12 (`bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=12))`, cek `checkpw`). Semua fungsi buka koneksi baru per call (`connect(db_path())`), panggil `init_db()` di awal setiap fungsi publik agar aman dipakai berdiri sendiri. `_db_override: Path | None = None` di module-level.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_admin_store.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Commit**

```bash
git add app/admin_store.py tests/test_admin_store.py
git commit -m "feat: local admin store with bcrypt"
```

---

### Task 3: Audit log

**Files:**
- Create: `app/audit.py`
- Test: `tests/test_audit.py`

**Interfaces:**
- Consumes: tabel `audit_log` dari `admin_store.init_db()` (Task 2)
- Produces:
  - `audit.record(action: str, local_admin: str, ad_user: str, target: str, detail: str, status: str) -> None`
  - `audit.recent(limit: int = 50) -> list[dict]` — terbaru dulu; tiap dict: `ts, local_admin, ad_user, action, target, detail, status`
  - Konstanta aksi: `ACTION_RESET_PASSWORD = "reset_password"`, `ACTION_ENABLE = "enable"`, `ACTION_DISABLE = "disable"`, `ACTION_LOGIN_LOCAL = "login_local"`, `ACTION_LOGIN_AD = "login_ad"`, `ACTION_REAUTH_AD = "reauth_ad"`, `ACTION_LOGOUT = "logout"`, `ACTION_SETTINGS = "settings_update"`, `ACTION_SETUP = "setup_complete"`
  - Override DB: `audit._db_override`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_audit.py
from app import audit


def test_record_and_recent_order(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    audit.record("reset_password", "admin1", "CORP\\boss", "CN=u1", "via dashboard", "ok")
    audit.record("disable", "admin2", "CORP\\admin2", "CN=u2", "", "ok")
    rows = audit.recent()
    assert rows[0]["action"] == "disable"
    assert rows[0]["local_admin"] == "admin2"
    assert rows[1]["action"] == "reset_password"
    assert rows[1]["target"] == "CN=u1"


def test_recent_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "_db_override", tmp_path / "admins.db")
    for i in range(7):
        audit.record("login_local", f"a{i}", "", "", "", "ok")
    assert len(audit.recent(limit=5)) == 5
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_audit.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `app/audit.py`**

`sqlite3`; `ts` = `datetime.now(timezone.utc).isoformat()`. Panggil `admin_store.init_db()` dulu (tabel `audit_log` dibuat di sana). `recent()` ORDER BY id DESC LIMIT.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_audit.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add app/audit.py tests/test_audit.py
git commit -m "feat: audit log"
```

---

### Task 4: AD connector (LDAPS operations)

**Files:**
- Create: `app/ad.py`, `tests/fakes.py`
- Test: `tests/test_ad.py`

**Interfaces:**
- Consumes: —
- Produces:
  - `ad.AdError(Exception)` — atribut `message: str` siap tampilkan ke UI
  - `ad.connect(cfg: dict, username: str, password: str)` → ldap3 `Connection` (bound); raise `AdError` bila bind gagal / DC unreachable
  - `ad.search_users(conn, base_dn: str, query: str) -> list[dict]`
  - `ad.reset_password(conn, dn: str, new_password: str) -> None`
  - `ad.set_disabled(conn, dn: str, disabled: bool) -> None`
  - Entry dict shape (dipakai Task 6): `{"dn": str, "sam": str, "display_name": str, "disabled": bool, "must_change_pwd": bool, "uac": int}`
  - `tests/fakes.py::FakeConn` — mock ldap3 yang dipakai juga Task 6: ctor `FakeConn(entries=None, bind_error=None, uac=512)`; atribut `modify_calls: list[dict]`, `search_calls: list[tuple]`; method `search(base, filter, attributes)`, `extend`, `unbind()`, properti `bound: bool`

- [ ] **Step 1: Write the failing test**

```python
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
    expected = ('"S3cret!"2026').encode("utf-16-le")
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_ad.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `app/ad.py` dan `tests/fakes.py`**

`ad.py` — import `Server, Tls, Connection, SUBTREE, MODIFY_REPLACE` dari ldap3 ke namespace module (sehingga test bisa patch `ad.Connection`). `connect`: `Tls(validate=ssl.CERT_REQUIRED if cfg["ldaps_verify"] == "full" else ssl.CERT_NONE)`; `Server(cfg["dc_host"], port=cfg["ldaps_port"], use_ssl=True, tls=tls)`; `Connection(server, user=username, password=password, auto_bind=True)`; tangkap `LDAPException`/`OSError` → `raise AdError(str(e))`. Filter search: `(&(objectCategory=person)(objectClass=user)(|(sAMAccountName=*{q}*)(displayName=*{q}*)))` — escape nilai query dengan `ldap3.utils.conv.escape_filter_chars`. `must_change_pwd` = `pwdLastSet == 0`; `disabled` = `bool(uac & 2)`. `reset_password` — algoritma quoting (satu-satunya body yang di-spek penuh):

```python
def reset_password(conn, dn, new_password):
    quoted = ('"%s"' % new_password).encode("utf-16-le")
    conn.modify(dn, {
        "unicodePwd": [(MODIFY_REPLACE, quoted)],
        "pwdLastSet": [(MODIFY_REPLACE, 0)],
    })
```

`set_disabled`: baca `userAccountControl` existing via `conn.search` (extend FakeConn bila perlu), lalu set/clear bit 2 pada nilai itu. Semua operasi cek `conn.result["result"] != 0` → `AdError`. `fakes.FakeConn` meniru bentuk attribute ldap3 (`entry["userAccountControl"].value` style) — implement sebagai `FakeAttr(value)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_ad.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add app/ad.py tests/fakes.py tests/test_ad.py
git commit -m "feat: AD connector for LDAPS operations"
```

---

### Task 5: Sessions + two-layer login + auto-lock + rate limit

**Files:**
- Create: `app/auth.py`, `app/main.py`
- Test: `tests/test_auth.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: `admin_store` (Task 2), `ad.connect` (Task 4), `config` (Task 1), `audit` (Task 3)
- Produces:
  - `auth.Session` — dataclass: `local_admin: str`, `ad_user: str`, `ad_password: str`, `last_active: float`, `ad_ok: bool`
  - `auth.SessionStore(timeout_min: int)` dengan: `create_local(local_admin: str) -> str` (token), `attach_ad(token, ad_user, ad_password) -> bool`, `get(token) -> Session | None` (drop kredensial AD bila idle > timeout; tetap return Session dengan `ad_ok=False`), `touch(token) -> None`, `drop_ad(token) -> None`, `destroy(token) -> None`, `ad_ok(token) -> bool`
  - `auth.RateLimiter(max_failures=5, cooldown_s=30)` dengan `allowed(key: str) -> bool`, `record_failure(key: str) -> None`, `reset(key: str) -> None`
  - `main.app` — Flask app factory instance; `main.create_app() -> Flask`
  - Routes (dipakai Task 6/7): `GET/POST /login`, `GET/POST /login/ad`, `POST /reauth-ad`, `POST /logout`
  - Dekorator: `main.require_local` (session lokal wajib), `main.require_ad` (local + `ad_ok`; else 401 JSON / redirect `/login/ad`)
  - `tests/conftest.py::client` fixture — app test client dengan `config._data_dir_override`, `admin_store._db_override`, `audit._db_override` menunjuk `tmp_path`; admin `admin1/Secret1!A`, `admin2/Secret2!B` sudah dibuat; `main.ad_module` (alias `app.ad`) di-patch lewat helper `login_full(client, monkeypatch)` yang mem-patch `ad.connect` → `FakeConn(bound ok)` dan menyelesaikan login dua lapis

- [ ] **Step 1: Write the failing test**

```python
# tests/test_auth.py
import time
from tests.conftest import login_full


def test_two_layer_login_flow(client, monkeypatch):
    login_full(client, monkeypatch)
    assert client.get("/").status_code == 200


def test_local_only_session_cannot_reach_dashboard(client):
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    r = client.get("/")
    assert r.status_code == 302 and "/login/ad" in r.headers["Location"]


def test_wrong_local_password_no_session(client):
    r = client.post("/login", data={"username": "admin1", "password": "nope"})
    assert r.status_code == 200  # kembali ke form dengan error
    assert client.get("/").status_code == 302


def test_ad_bind_failure_rejected(client, monkeypatch):
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    import app.main as m

    def bind_fail(*a, **k):
        raise m.ad_module.AdError("bind gagal")

    monkeypatch.setattr(m.ad_module, "connect", bind_fail)
    r = client.post("/login/ad", data={"ad_username": "CORP\\admin1", "ad_password": "bad"})
    assert r.status_code == 200  # form + error
    assert client.get("/").status_code == 302


def test_idle_timeout_drops_ad_credentials_only(client, monkeypatch):
    token = login_full(client, monkeypatch)
    with client.application.test_request_context():
        sess = client.application.extensions["sessions"]
        sess.sessions[token].last_active = time.time() - (15 * 60 + 1)
    assert client.get("/api/users?q=a").status_code == 401
    # lapis lokal masih hidup → halaman reauth AD bisa dibuka tanpa login lokal ulang
    assert client.get("/login/ad").status_code == 200


def test_logout_destroys_session(client, monkeypatch):
    login_full(client, monkeypatch)
    client.post("/logout")
    assert client.get("/").status_code == 302


def test_rate_limit_on_local_login(client):
    for _ in range(5):
        client.post("/login", data={"username": "admin1", "password": "bad"})
    assert client.post("/login", data={"username": "admin1", "password": "bad"}).status_code == 429
```

```python
# tests/conftest.py — isi sesuai Interfaces (fixtures client, login_full, patching _db_override & _data_dir_override ke tmp_path)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_auth.py -v`
Expected: FAIL (`ModuleNotFoundError: app.auth`)

- [ ] **Step 3: Implement `app/auth.py`**

Dataclass + store persis Interfaces. `SessionStore` pakai `threading.Lock` (dict `self.sessions: dict[str, Session]`). `get()`: bila `now - last_active > timeout_min*60` → kosongkan `ad_user`/`ad_password` + `ad_ok=False`; setelah itu update `last_active = now`. `attach_ad` melakukan bind test? **Tidak** — bind test dilakukan route (Task 5 step 4) via `ad.connect`; store hanya menyimpan.

- [ ] **Step 4: Implement `app/main.py` (login layer)**

`create_app()`: `app = Flask(__name__, template_folder=str(config.resource_dir() / "app" / "templates"), static_folder=str(config.resource_dir() / "app" / "static"))`; `app.extensions["sessions"] = SessionStore(cfg["session_timeout_min"])`; `app.extensions["limiter"] = RateLimiter()`; `ad_module = ad` disimpan sebagai attr module untuk patching. Cookie: `resp.set_cookie("s", token, httponly=True, samesite="Lax")`.

Flow: `POST /login` → `verify_admin` → sukses: `create_local` + `audit.record(ACTION_LOGIN_LOCAL, ...)` → redirect `/login/ad`; gagal: `record_failure(ip)` + re-render form. `POST /login/ad` → `require_local` → `ad.connect(cfg, ad_username, ad_password)` → sukses: `attach_ad` + `audit.record(ACTION_LOGIN_AD, ...)` → redirect `/`; gagal: form + pesan error. `POST /reauth-ad` = sama dengan `POST /login/ad` untuk sesi yang AD-nya sudah di-drop. `POST /logout` → `destroy` + hapus cookie + audit. `before_request`: bila cookie `s` valid → `touch()`. Rate limit berlaku di `/login` dan `/login/ad` (key = `request.remote_addr`), 429 saat `allowed()` False. Templates awal: `login.html`, `login_ad.html` (form minimal; dashboard menyusul Task 6), halaman `/` placeholder 200.

- [ ] **Step 5: Run test to verify it passes**

Run: `python -m pytest tests/test_auth.py -v`
Expected: PASS (7 tests)

- [ ] **Step 6: Commit**

```bash
git add app/auth.py app/main.py tests/test_auth.py tests/conftest.py
git commit -m "feat: two-layer login, session store, auto-lock, rate limit"
```

---

### Task 6: Dashboard UI + API routes

**Files:**
- Create: `app/templates/base.html`, `app/templates/dashboard.html`, `app/templates/audit.html`, `app/templates/settings.html`, `app/static/style.css`, `app/static/app.js`
- Modify: `app/main.py` (tambah routes di bawah)
- Test: `tests/test_dashboard.py`

**Interfaces:**
- Consumes: `ad.search_users/reset_password/set_disabled` (Task 4), `audit.record/recent` (Task 3), `admin_store.change_own_password` (Task 2), `main.require_ad` (Task 5)
- Produces:
  - `GET /` → dashboard (require_ad)
  - `GET /api/users?q=<query>` → JSON `list[entry-dict]` (shape Task 4)
  - `POST /api/users/reset-password` body `{"dn": str, "password": str}` → `{"ok": true}` / 400 `{"ok": false, "error": str}`
  - `POST /api/users/set-disabled` body `{"dn": str, "disabled": bool}` → idem
  - `GET /api/audit` → JSON `audit.recent()`
  - `GET/POST /settings` — POST menerima update `dc_host, ldaps_port, base_dn, http_port, session_timeout_min, ldaps_verify` dan/atau `new_password` (+`old_password`) untuk ganti password sendiri; `audit.record(ACTION_SETTINGS, ...)`; ganti port HTTP butuh restart EXE (tampilkan info itu di UI)
  - `app.js` behavior: search box → fetch `/api/users?q=`; klik user → panel aksi (form reset password ×2 + tombol enable/disable); HTTP 401 → redirect `/login/ad`; error 400 → tampilkan pesan

- [ ] **Step 1: Write the failing test**

```python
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


def test_dashboard_requires_ad_layer(client):
    client.post("/login", data={"username": "admin1", "password": "Secret1!A"})
    assert client.get("/").status_code == 302
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_dashboard.py -v`
Expected: FAIL (404 pada `/api/users`)

- [ ] **Step 3: Implement routes + templates**

Routes persis Interfaces; setiap handler AD dibungkus `try/except ad.AdError as e` → 400 `{"ok": false, "error": e.message}`; koneksi AD per-request via `ad.connect(cfg, sess.ad_user, sess.ad_password)`. `base.html`: satu kolom, nav (Dashboard/Audit/Settings/Logout). `dashboard.html`: search box + tabel hasil (sam, display_name, badge disabled, badge must_change_pwd) + panel aksi. `app.js`: vanilla fetch; `renderUsers`, `submitReset`, `toggleDisabled`; 401 → `location.href = "/login/ad"`. `style.css`: minimal, readable (tanpa framework).

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_dashboard.py -v`
Expected: PASS (5 tests)

- [ ] **Step 5: Run the full suite**

Run: `python -m pytest -v`
Expected: semua PASS

- [ ] **Step 6: Commit**

```bash
git add app/ tests/
git commit -m "feat: dashboard UI with search, reset, enable/disable, audit, settings"
```

---

### Task 7: First-run wizard + bind lifecycle

**Files:**
- Create: `app/templates/setup.html`
- Modify: `app/main.py` (routes `/setup` + `serve()` loop), `app/auth.py` tidak berubah
- Test: `tests/test_setup.py`

**Interfaces:**
- Consumes: `config` (Task 1), `admin_store` (Task 2), `audit` (Task 3)
- Produces:
  - `main.compute_bind(is_configured: bool, cfg: dict | None = None) -> tuple[str, int]` → `("127.0.0.1", 8080)` bila unconfigured; `("0.0.0.0", cfg["http_port"])` bila configured
  - `main.serve() -> None` — loop `werkzeug.serving.make_server` di background thread; `rebind_event` (`threading.Event`, tersedia sebagai `main.rebind_event`) di-set oleh POST `/setup` sukses → shutdown server lama → rebind sesuai `compute_bind(config.load_config() is not None, cfg)`
  - `GET/POST /setup` — **hanya** bila `not config.is_configured()`; guard tambahan `request.remote_addr` harus `127.0.0.1`/`::1` (else 403); POST body: `dc_host, ldaps_port, base_dn, http_port, ldaps_verify, admin1_user, admin1_pass, admin2_user, admin2_pass` → `config.save_config`, `admin_store.create_admins`, `audit.record(ACTION_SETUP, ...)`, set `rebind_event`, redirect ke halaman "setup selesai — buka http://<ip>:<http_port>"

- [ ] **Step 1: Write the failing test**

```python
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
    cfg = config.load_config()
    assert cfg["dc_host"] == "10.2.7.2" and cfg["base_dn"] == "DC=corp,DC=local"
    assert admin_store.count_admins() == 2
    assert any(e["action"] == "setup_complete" for e in audit.recent())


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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_setup.py -v`
Expected: FAIL (404 pada `/setup`, `compute_bind` tidak ada)

- [ ] **Step 3: Implement `/setup` + `serve()`**

`/setup` persis Interfaces (validasi: `admin1_pass`/`admin2_pass` minimal 8 char; `ldaps_verify` hanya `full|none`; `create_admins` raise ValueError → form error). `serve()` sesuai algoritma di Interfaces — ini body kedua yang di-spek penuh:

```python
def serve():
    cfg = config.load_config()
    host, port = compute_bind(cfg is not None, cfg)
    while True:
        srv = make_server(host, port, app)
        Thread(target=srv.serve_forever, daemon=True).start()
        rebind_event.wait()
        rebind_event.clear()
        srv.shutdown()
        cfg = config.load_config()
        host, port = compute_bind(cfg is not None, cfg)
```

`setup.html`: form wizard satu halaman (3 seksi: DC, HTTP, 2 admin). Tampilkan peringatan di template: buka dari laptop yang menjalankan EXE.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_setup.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Run the full suite**

Run: `python -m pytest -v`
Expected: semua PASS

- [ ] **Step 6: Commit**

```bash
git add app/ tests/
git commit -m "feat: first-run setup wizard with localhost-only binding and rebind"
```

---

### Task 8: PyInstaller packaging + README + acceptance vs real DC

**Files:**
- Create: `ADAdminTool.spec`, `README.md`
- Modify: tidak ada kode aplikasi (kecuali perbaikan yang terungkap saat smoke test)

**Interfaces:**
- Consumes: `config.resource_dir()` / `data_dir()` (Task 1) — template/static dibaca dari `resource_dir()` sehingga bundling bekerja
- Produces: `dist/ADAdminTool.exe` (single-file), `README.md` (setup delegasi AD, prosedur pemulihan admin, catatan keamanan)

- [ ] **Step 1: Write `ADAdminTool.spec`**

Onefile; `datas=[("app/templates", "app/templates"), ("app/static", "app/static")]`; hidden imports ldap3; nama `ADAdminTool`; console=False (windowed) — catat: bila smoke test butuh output, jalankan versi console untuk debug.

- [ ] **Step 2: Build**

Run: `python -m PyInstaller ADAdminTool.spec --noconfirm`
Expected: `dist/ADAdminTool.exe` ada, tanpa error build.

- [ ] **Step 3: Smoke test EXE (PowerShell)**

```powershell
$d = "$PWD\dist"; $p = Start-Process "$d\ADAdminTool.exe" -WorkingDirectory $d -PassThru
Start-Sleep -Seconds 5
(Invoke-WebRequest -UseBasicParsing http://localhost:8080/setup).StatusCode
Stop-Process -Id $p.Id
```
Expected: `200`. Hapus `dist/config.json` + `dist/admins.db` hasil smoke test setelah selesai.

- [ ] **Step 4: Write `README.md`**

Wajib memuat: (1) cara kerja 2 lapis login + auto-lock; (2) **setup delegasi AD** — akun AD admin perlu hak Reset Password + modify `userAccountControl`/`pwdLastSet` di OU target; (3) **prosedur pemulihan admin lokal** — matikan EXE, hapus `admins.db` + `config.json`, jalankan ulang, wizard muncul di localhost; (4) catatan keamanan: HTTP internal (tanpa TLS), kredensial AD in-memory saja, rate limit; (5) konfigurasi LDAPS `full` vs `none` + risiko self-signed.

- [ ] **Step 5: Acceptance test vs real DC (manual, bersama admin — user uji khusus)**

Checklist yang dijalankan bersama pemilik DC `10.2.7.2` (bukan otomatis):
1. Wizard first-run dari localhost; setelah selesai, akses dari laptop kedua via `http://<ip>:8080` berhasil.
2. Login dua lapis dengan akun AD berhak reset → dashboard terbuka.
3. Search user uji → reset password → user uji login dan **diminta ganti password** (flag bekerja).
4. Disable user uji → login ditolak DC → enable kembali → login normal.
5. Idle 15 menit → diminta re-enter kredensial AD saja; sesi lokal tetap.
6. Audit log menampilkan semua aksi di langkah 3–5.
Hasil dicatat di PR/commit message; kegagalan → perbaiki dan ulangi step 2–5 sesuai kebutuhan.

- [ ] **Step 6: Run the full suite one last time**

Run: `python -m pytest -v`
Expected: semua PASS

- [ ] **Step 7: Commit**

```bash
git add ADAdminTool.spec README.md
git commit -m "build: PyInstaller packaging, README, acceptance checklist"
```
