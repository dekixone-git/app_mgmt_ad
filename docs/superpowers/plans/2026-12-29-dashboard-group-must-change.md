# Dashboard Group & Must-Change Option Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dashboard mengelompokkan user per unit/OU AD untuk pencarian Nama/NIP, dan reset password punya opsi "User must change password at next logon".

**Architecture:** Daftar Group diambil dari `OU=users` di bawah tiap OU unit pada `base_dn`. Pencarian user dijalankan pada DN `OU=users,OU=<unit>,<base_dn>` yang sudah divalidasi server terhadap daftar group. Reset password memakai modify LDAP berurutan: `unicodePwd`, (bila perlu) hapus flag `UF_DONT_EXPIRE_PASSWD` pada `userAccountControl`, lalu `pwdLastSet=-1` (password default) atau `pwdLastSet=0` (wajib ganti saat login pertama), diikuti verifikasi baca-balik `pwdLastSet`/`userAccountControl`. Ini diperlukan karena AD memperbarui `pwdLastSet` otomatis saat `unicodePwd` diubah dan `pwdLastSet=0` tidak berlaku selama "Password never expires" aktif.

**Tech Stack:** Flask, ldap3 (LDAP paged search), SQLite, vanilla JS/CSS, pytest, PyInstaller onefile.

**Spec:** Desain disetujui di percakapan 2026-12-29 (tidak ada file spec terpisah).

## Global Constraints

- Aplikasi admin-only; tidak ada perubahan aturan login 2 lapis, auto-lock, audit, atau wizard setup.
- Password tidak boleh dicatat di log/audit.
- Akun sistem di `CN=Users` tidak ditampilkan di daftar Group.
- Semua test lama tetap lulus; tambah test baru sebelum kode produksi (TDD).
- Setelah perubahan, rebuild `dist\ADAdminTool.exe` dan verifikasi start.

## Review Focus

- `pwdLastSet` saat checkbox tidak dicentang: harus berperilaku password default (tidak dipaksa ganti) — verifikasi manual dengan user uji di DC.
- Group DN dari client tidak boleh dipercaya mentah; server harus memvalidasi terhadap daftar group AD.
- Pencarian kosong setelah memilih group harus menampilkan seluruh user group (bukan error).
- Pilihan checkbox harus di-reset ke default dicentang setiap memilih user baru.
- Group tanpa user / OU bernama `OU=users` di level domain tidak boleh membuat error.

---

### Task 1: Backend AD — group discovery & reset option

**Files:**
- Modify: `app/ad.py`
- Modify: `app/main.py`
- Test: `tests/test_ad.py`, `tests/test_dashboard.py`, `tests/fakes.py`

**Interfaces:**
- `ad.search_groups(conn, base_dn: str) -> list[dict]` returns `[{"name": str, "dn": str}]` terurut nama; `dn` adalah DN `OU=users,...`.
- `ad.reset_password(conn, dn: str, new_password: str, must_change: bool = True) -> None`.
- `GET /api/groups` → `200 [{"name":..., "dn":...}]`.
- `GET /api/users?group=<group_dn>&q=<query>` → `200 [...]`; tanpa/invalid group → `400 {"ok": false, "error": ...}`.
- `POST /api/users/reset-password` JSON `{dn, password, must_change}`; `must_change` harus boolean (default `True` bila tidak dikirim).

- [ ] Test: `search_groups` menemukan unit dari `OU=users,OU=<unit>` (mengabaikan nested), `reset_password(..., must_change=False)` mengirim `unicodePwd` lalu `pwdLastSet=-1` dalam dua modify terpisah.
- [ ] Test: `/api/groups`, `/api/users` validasi group, `/api/users/reset-password` forward `must_change`.
- [ ] Implement `_paged_search` bersama, `search_groups`, parameter `must_change`, route `/api/groups`, validasi group di `/api/users`.
- [ ] Jalankan `pytest tests/test_ad.py tests/test_dashboard.py -q` lalu seluruh suite.

### Task 2: UI dashboard — Group, pencarian, checkbox, notifikasi

**Files:**
- Modify: `app/templates/dashboard.html`
- Modify: `app/static/app.js`
- Modify: `app/static/style.css`

**Interfaces:**
- Elemen: `#group-list`, `#group-error`, `#search-input`, `#must-change`, `#result-hint`.
- JS memuat `/api/groups`, memilih group (tombol aktif), memanggil `/api/users?group=<dn>&q=<q>` (debound 250 ms), mengirim `must_change` boolean saat reset.

- [ ] Tampilkan daftar tombol Group; kolom cari nonaktif sebelum group dipilih.
- [ ] Pencarian nama/NIP di group terpilih; hasil kosong menampilkan "Tidak ada user ditemukan".
- [ ] Checkbox "User must change password at next logon" default dicentang tiap pilih user; penjelasan di bawahnya.
- [ ] Notifikasi sukses berbeda untuk dicentang vs tidak; badge `must_change_pwd` diperbarui sesuai pilihan.
- [ ] CSS rapi untuk group-list, tombol aktif, checkbox.

### Task 3: Dokumentasi, verifikasi, rebuild EXE

**Files:**
- Modify: `README.md`

- [ ] Dokumentasikan Group = OU unit (`OU=users`), pencarian Nama/NIP, opsi checkbox reset password, dan checklist acceptance untuk dua mode reset.
- [ ] Jalankan seluruh `pytest -q`.
- [ ] Rebuild `dist\ADAdminTool.exe`; smoke test halaman login/dashboard; commit perubahan.
