# Auto AD Login dengan Service Account — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Admin cukup login ke UI lokal; lapisan AD otomatis aktif memakai service account AD yang kredensialnya tersimpan terenkripsi DPAPI.

**Architecture:** Modul baru `app/ad_service.py` menyimpan username + password terenkripsi Windows DPAPI (`ad_service.json`). `SessionStore` tidak lagi menyimpan password AD; idle timeout menghapus seluruh sesi. `main.py` menghapus `/login/ad` & `/reauth-ad`, bind ke AD memakai service account per request, Setup/Settings menyediakan form service account dengan uji bind.

**Tech Stack:** Flask, ldap3, bcrypt, SQLite, ctypes DPAPI (`crypt32`), pytest, PyInstaller.

**Spec:** `docs/superpowers/specs/2026-12-30-auto-ad-service-login-design.md`

## Global Constraints

- Tanpa dependency baru; DPAPI lewat `ctypes` ke `crypt32`.
- Password service account tidak pernah plaintext di disk, HTML, audit, atau log.
- Tidak ada fallback plaintext; gagal dekripsi = gagal tertutup (arahkan ke Settings).
- `/api/*` mengembalikan JSON 401/400; halaman redirect `/login` atau `/settings`.
- Idle timeout menghapus seluruh sesi (`session_timeout_min`).
- LDAPS fail-closed (`full`/`none`), dua tahap reset password, verifikasi readback tetap.

## Review Focus

- `ad_service.json` dipindah laptop/akun Windows → dekripsi gagal, bukan crash 500; UI minta isi ulang.
- File `ad_service.json` corrupt/terpotong → Settings tetap bisa dibuka setelah login lokal.
- `_ad_call`/API saat service account belum diatur → 401 JSON, bukan 500 atau bind dengan kredensial kosong.
- Password service account yang baru diisi di Settings tidak boleh muncul di respons HTML, audit, atau `config.json`.
- Idle tepat di batas waktu pada request API dan halaman → sesi hilang total, harus login lokal lagi.

---

### Task 1: Modul penyimpanan DPAPI `app/ad_service.py`

**Files:**
- Create: `app/ad_service.py`
- Test: `tests/test_ad_service.py`
- Modify: `tests/conftest.py` (fake protector autouse + `login_full`)

**Interfaces:**
- Produces: `AdServiceError(message)`, `service_path() -> Path`, `is_configured() -> bool`, `current_username() -> str | None`, `load_credentials() -> tuple[str, str]`, `save_credentials(username: str, password: str) -> None`, `_protect(bytes) -> bytes`, `_unprotect(bytes) -> bytes`, `_dpapi_protect(bytes) -> bytes`, `_dpapi_unprotect(bytes) -> bytes`.

- [ ] Tulis test: roundtrip save/load, password tidak ada plaintext di file, username/password kosong ditolak, file corrupt & secret rusak raise `AdServiceError`, `is_configured`/`current_username`, DPAPI asli (skip non-Windows).
- [ ] Implementasi modul dengan `ctypes` DPAPI `CurrentUser`, entropy tetap, tulis file atomik.
- [ ] Jalankan `pytest tests/test_ad_service.py -q` → PASS.

### Task 2: Sesi & idle timeout (`app/auth.py`)

**Files:**
- Modify: `app/auth.py`, `tests/test_auth.py`

**Interfaces:**
- Produces: `Session(local_admin, ad_user, last_active)`, `SessionStore.create_local(local_admin, ad_user="") -> str`, `get(token) -> Session | None`, `touch(token)`, `destroy(token)`.

- [ ] Update test: idle menghapus sesi (`get` → None, token hilang), login lokal → AD otomatis, route `/login/ad` & `/reauth-ad` 404, bind failure API 400, service belum diatur → redirect `/settings` + API 401, logout, rate limit.
- [ ] Implementasi: hapus `ad_password`/`ad_ok`/`attach_ad`/`drop_ad`/`ad_ok`; timeout `pop` sesi.
- [ ] `pytest tests/test_auth.py -q` → PASS (setelah Task 3 selesai untuk route main).

### Task 3: Alur auth service account di `app/main.py`

**Files:**
- Modify: `app/main.py`, `tests/conftest.py`, `tests/test_auth.py`
- Delete: `app/templates/login_ad.html`

**Interfaces:**
- Consumes: `ad_service.load_credentials()`, `ad_service.current_username()`, `SessionStore.create_local(local_admin, ad_user)`.
- Produces: `probe_ad(app)`, `app.extensions["ad_status"] = {ok, username, message, checked_at}`, `require_ad` gate ke `/settings`, `_ad_call` bind dengan service account.

- [ ] `main.py`: hapus `/login/ad`, `/reauth-ad`, `_ad_login`; login local buat sesi dengan `ad_user=service username`; `require_ad` cek sesi + `ad_service.load_credentials()`; `_ad_call` bind service account dan update `ad_status`; `serve()` jalankan `probe_ad` daemon; context processor `ad_status`; `settings` pakai `@require_local`; hapus konstanta audit login AD.
- [ ] `conftest.py`: `login_full` hanya POST `/login` (setelah `ad_service.save_credentials`), fake DPAPI autouse untuk test.
- [ ] `pytest tests/test_auth.py tests/test_dashboard.py -q` → PASS.

### Task 4: Setup wizard + Settings service account

**Files:**
- Modify: `app/main.py`, `app/templates/setup.html`, `app/templates/settings.html`
- Test: `tests/test_setup.py`, `tests/test_dashboard.py`

**Interfaces:**
- Setup form fields: `ad_service_user`, `ad_service_pass`; wajib, bind test sebelum simpan.
- Settings form fields: `ad_service_user`, `ad_service_pass`; password kosong = tidak ganti; bind test sebelum simpan; audit detail `ad_service_account`.

- [ ] Test setup: sukses menyimpan kredensial dan bisa login lokal → dashboard; bind gagal → 200 error tanpa config/admins/service; field kosong ditolak.
- [ ] Test settings: simpan service account sukses redirect `/`; bind gagal tidak mengubah; ganti username tanpa password ditolak; password tidak muncul di HTML/audit/config; service belum ada → dashboard redirect `/settings`.
- [ ] Implementasi handler setup & settings + template field.
- [ ] `pytest tests/test_setup.py tests/test_dashboard.py -q` → PASS.

### Task 5: UI status AD + CSS + pembersihan

**Files:**
- Modify: `app/templates/base.html`, `app/templates/dashboard.html` (bila perlu), `app/static/style.css`, `tests/test_dashboard.py`
- Delete: `app/templates/login_ad.html`

- [ ] Test UI: topbar `ad-indicator` ada, settings punya `ad_service_user`/`ad_service_pass`, setup punya field service account, login_ad 404.
- [ ] Implementasi indikator status AD (hijau/merah/abu-abu) + CSS responsif.
- [ ] `node --check app/static/app.js`; `pytest -q` → semua PASS.

### Task 6: Dokumentasi, build EXE, smoke test, commit

**Files:**
- Modify: `README.md`, `docs/superpowers/specs/2026-12-30-auto-ad-service-login-design.md` (bila ada penyesuaian)
- Restore: `docs/superpowers/specs/2026-12-29-responsive-modern-ui-design.md` (deletion tak sengaja)

- [ ] Update README: alur login baru, `ad_service.json`, DPAPI, service account & delegasi, recovery, keamanan, checklist manual.
- [ ] `pytest -q`, `node --check app/static/app.js`.
- [ ] Build ulang `dist/ADAdminTool.exe` (dist_new → copy ke dist, jangan sentuh `dist/admins.db`/`config.json`).
- [ ] Smoke test di folder temp `C:\Users\Acer\AppData\Local\Temp\opencode\adadmin_smoke` port 18081 (copy EXE + admins.db + config temp), pastikan `/login` 200, indikator/aset baru ada, tidak ada proses tersisa.
- [ ] Commit di branch `feat/portable-ad-reset-tool`.
