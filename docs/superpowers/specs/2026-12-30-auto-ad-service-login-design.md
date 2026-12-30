# Auto AD Login dengan Service Account Khusus — Design

Tanggal: 2026-12-30
Status: Disetujui untuk diimplementasikan

## Intent

Admin tidak lagi diminta memasukkan username/password AD setiap kali membuka
aplikasi. Saat `ADAdminTool.exe` dijalankan dan admin login ke UI lokal, lapisan
AD langsung aktif memakai satu **service account AD khusus** yang kredensialnya
diisi sekali dan disimpan terenkripsi di laptop server. Tujuan: akses lebih
praktis dan cepat, terutama saat tool dibuka ulang atau diakses dari laptop lain
di LAN.

## Goals

- Login admin cukup satu lapis: login ke UI lokal.
- Tidak ada halaman `/login/ad` atau `/reauth-ad` di alur normal.
- Kredensial service account hanya diisi sekali lewat Setup (instalasi baru) atau
  Settings (instalasi lama / ganti akun).
- Idle timeout mengakhiri seluruh sesi lokal; setelah login lokal ulang AD otomatis
  aktif kembali.
- Password service account tidak pernah tampil di UI, audit, `config.json`,
  `admins.db`, atau log.

## Non-goals

- Windows SSO / Kerberos / SSPI (laptop server tidak domain-joined).
- Multi service account per admin atau per group.
- Menyimpan kredensial AD admin pribadi.
- Rotasi password otomatis.

## Anti-goals (dianggap gagal bila terjadi)

- Password service account tersimpan plaintext di disk atau muncul di HTML/log/audit.
- File kredensial hasil copy ke laptop/akun Windows lain bisa didekripsi.
- Aplikasi tetap membuka dashboard/API AD ketika service account belum diatur atau
  gagal didekripsi.
- Idle timeout masih menyisakan sesi lokal yang bisa dipakai tanpa login ulang.

## Constraints

- Environment: Windows, EXE portable onefile PyInstaller, Flask + ldap3 + bcrypt +
  SQLite. Tanpa dependency baru (DPAPI via `ctypes` ke `crypt32`).
- Server laptop saat ini WORKGROUP, jadi Windows SSO tidak mungkin.
- Aturan lama "kredensial AD tidak pernah disimpan" diganti secara sadar oleh
  keputusan user: service account boleh disimpan **terenkripsi DPAPI**, bukan
  plaintext, hanya untuk service account.
- Password reset dua tahap, verifikasi readback, LDAPS fail-closed, audit, dan
  prosedur recovery yang sudah ada tetap berlaku.

## Approaches

1. **Service account tersimpan dengan DPAPI (dipilih)** — sekali isi di
   Setup/Settings, disimpan terenkripsi terikat laptop + user Windows, dipakai
   semua sesi. Cocok untuk laptop WORKGROUP dan akses LAN. Trade-off: kredensial
   ada di disk (terenkripsi) dan merupakan identitas bersama; butuh service account
   least-privilege.
2. Windows Credential Manager — mirip opsi 1, lebih repot dikelola, tanpa manfaat
   tambahan.
3. Windows SSO/Negotiate — tanpa menyimpan password, tetapi butuh laptop join
   domain dan EXE berjalan sebagai akun domain; tidak bisa dipakai sekarang.

## Design

### 1. Penyimpanan kredensial (`app/ad_service.py`)

- File: `ad_service.json` di folder data (sebelah EXE / `config.data_dir()`).
- Isi: `{"version": 1, "username": "<service account>", "secret": "<base64 blob>"}`.
  Hanya username yang plaintext; password dienkripsi **Windows DPAPI** scope
  `CurrentUser` (plus entropy tetap milik aplikasi) dengan
  `CryptProtectData`/`CryptUnprotectData` via `ctypes`. `CRYPTPROTECT_UI_FORBIDDEN`.
- API modul:
  - `service_path() -> Path`
  - `is_configured() -> bool` (file ada, bisa dibaca, secret bisa didekripsi dan
    username tidak kosong)
  - `load_credentials() -> tuple[str, str]` (raise `AdServiceError` untuk file
    hilang/rusak/gagal dekripsi)
  - `current_username() -> str | None`
  - `save_credentials(username, password)` (validasi non-kosong, tulis atomik:
    temp file + `os.replace`)
- Semua kegagalan DPAPI/IO menjadi `AdServiceError` dengan pesan aman untuk UI,
  tanpa pernah memuat password.
- Tidak ada fallback plaintext. Di luar Windows, `save`/`load` raise error
  (fail closed); test memakai injeksi protector (`_protect`/`_unprotect`) atau
  DPAPI asli di Windows.

### 2. Sesi & idle timeout (`app/auth.py`)

- `Session` disederhanakan: `local_admin`, `ad_user`, `last_active` (password AD
  tidak lagi disimpan di sesi; `ad_ok`/`ad_password` dihapus).
- `SessionStore.get(token)`: bila idle melewati `timeout_min`, sesi **dihapus
  seluruhnya** dari store dan return `None`. Tidak ada lagi drop AD saja.
- `create_local(local_admin, ad_user)` membuat sesi dengan `ad_user` = username
  service account (atau `""` bila belum diatur).
- `attach_ad`/`drop_ad`/`ad_ok` dihapus; `destroy` dan `touch` tetap.
- `RateLimiter` tetap untuk login lokal.

### 3. Alur login & otorisasi (`app/main.py`)

- `POST /login` (sukses): buat sesi dengan `ad_user = ad_service.current_username()
  or ""`, audit `login_local`, redirect `/`.
- `require_local`: sesi valid (setelah `get()` menerapkan idle). Dipakai untuk
  `/settings` dan `/logout`-related.
- `require_ad`: sesi valid **dan** `ad_service` terkonfigurasi. Bila belum:
  - request `/api/*` → `401 {"ok": false, "error": "service account AD belum diatur"}`
  - request halaman → redirect `/settings`.
- `_ad_call`: muat kredensial via `ad_service.load_credentials()`; bila gagal →
  JSON 400 error aman. Bind dengan `ad.connect(cfg, service_user, service_pass)`
  per request (pola yang sama seperti sebelumnya). `session.ad_user` diisi
  username service account agar audit mencatatnya.
- `_ad_login`, route `/login/ad` dan `/reauth-ad`, serta template `login_ad.html`
  dihapus. Konstanta audit `ACTION_LOGIN_AD`/`ACTION_REAUTH_AD` tidak dipakai lagi
  (data audit lama tetap tampil).
- Status AD untuk indikator UI disimpan di `app.extensions["ad_status"]`
  (`ok`, `message`, `username`, `checked_at`). Setiap `_ad_call` sukses
  memperbarui `ok=True`; error bind memperbarui `ok=False` + pesan.
- `serve()`: setelah server pertama kali berjalan, jalankan thread daemon yang
  melakukan uji bind service account (jika terkonfigurasi) dan mengisi
  `ad_status`. Non-fatal: bila DC tidak terjangkau, server dan login lokal tetap
  jalan; dashboard menampilkan status AD gagal.

### 4. Setup pertama kali (`/setup`, `app/templates/setup.html`)

- Wizard menambah bagian "Akun Layanan AD": `ad_service_user`,
  `ad_service_pass` (wajib, minimal 1 karakter; disarankan password kuat).
- Urutan validasi: field dasar → field service account → uji bind ke AD memakai
  konfigurasi yang diisi. Bind gagal = error di form, belum ada file/DB yang
  diubah.
- Setelah valid: simpan kredensial (`ad_service.save_credentials`), simpan
  `config.json`, buat 2 admin, audit `setup_complete`, rebind seperti sekarang.
- Jika penyimpanan kredensial/DPAPI gagal → error dan tidak ada state tersimpan.

### 5. Settings & instalasi lama (`/settings`, `app/templates/settings.html`)

- `/settings` cukup `@require_local` agar instalasi lama bisa mengatur service
  account tanpa dashboard.
- Panel/field baru "Akun Layanan AD": tampilkan username saat ini (read-only info),
  input `ad_service_user`, input password `ad_service_pass` (kosong = tidak
  mengganti). Tidak pernah menampilkan password.
- Aturan simpan:
  - password diisi → username wajib; uji bind dengan kredensial baru + config
    tersimpan; sukses → simpan; gagal → error, tidak ada perubahan.
  - username diubah tetapi password kosong → error minta password.
  - username sama + password kosong → tidak ada perubahan.
- Audit `settings_update` menambah nama field `ad_service_account` (tanpa nilai
  password). `ad_user` audit memakai username service account.
- Bila service account belum diatur, halaman Settings menampilkan peringatan
  bahwa dashboard terkunci sampai akun layanan diisi. Setelah simpan sukses,
  sesi saat ini diarahkan ke `/`.

### 6. UI

- `base.html`: indikator status AD di topbar (hijau: `AD: <username>` saat
  `ad_status.ok`; merah: `AD: gagal` dengan tooltip/pesan singkat; abu-abu:
  `AD: belum diatur`).
- `settings.html`: panel "Akun Layanan AD".
- `setup.html`: field service account.
- `dashboard.html`: tidak berubah struktur; jika AD belum diatur pengguna sudah
  diarahkan ke Settings.
- `login_ad.html` dihapus. CSS disesuaikan bila perlu untuk indikator status.

### 7. Ketahanan & pesan error

- Semua pesan `AdServiceError` aman ditampilkan (tanpa password/secret).
- Jika `ad_service.json` corrupt/tidak bisa didekripsi (mis. dipindah laptop):
  `load_credentials` gagal → halaman Settings menampilkan pesan "kredensial tidak
  dapat dibaca; isi ulang service account", dashboard/API terblokir sampai diisi
  ulang. Tidak ada fallback plaintext.
- Config AD berubah (dc_host/base_dn/verify) tidak otomatis menghapus kredensial;
  pengujian bind berikutnya memakai config baru.

### 8. Audit

- Aksi user (reset/enable/disable) tetap mencatat `local_admin` = admin yang
  login, `ad_user` = username service account.
- Login lokal mencatat `login_local`; tidak ada aksi login AD per sesi.
- Perubahan service account dicatat sebagai `settings_update` dengan detail nama
  field, tanpa password.

## Testing

- Unit `ad_service`: roundtrip save/load dengan DPAPI (skip bila bukan Windows),
  file corrupt, salah entropy/decrypt gagal, username kosong ditolak, tidak ada
  password plaintext di file.
- `auth`: idle timeout menghapus seluruh sesi (`get` → None; `/` redirect
  `/login`), login lokal langsung mengaktifkan AD, logout, rate limit.
- `main`: 
  - login lokal tanpa `/login/ad` → dashboard 200 (dengan FakeConn).
  - service account belum diatur → halaman redirect `/settings`, API 401.
  - `/login/ad` dan `/reauth-ad` mengembalikan 404.
  - `_ad_call` memakai username/password service account untuk bind.
  - reset/enable/disable audit mencatat `local_admin` dan `ad_user` service.
  - settings: simpan service account (uji bind), bind gagal tidak menyimpan,
    ganti username tanpa password ditolak, password tidak muncul di HTML/audit,
    audit field `ad_service_account`.
  - setup: wajib isi service account, bind gagal tidak menyimpan config/admins,
    flow sukses menyimpan `ad_service.json`.
- Pastikan test lama yang memakai `/login/ad` diperbarui (`tests/conftest.py`
  `login_full` hanya login lokal; fixture menyiapkan service account palsu).

## Verification / Acceptance

- `pytest -q` dan `node --check app/static/app.js` lulus.
- Build ulang `dist/ADAdminTool.exe`, smoke test di folder temp (tidak menyentuh
  `dist/admins.db`), cek halaman login, service account saved terenkripsi.
- Uji nyata ke DC dengan service account uji khusus: login lokal → dashboard
  terbuka tanpa login AD; reset/enable/disable bekerja; idle → login lokal ulang;
  audit menampilkan service account.
- README dan checklist acceptance manual diperbarui (termasuk cara membuat
  service account & delegasi, lokasi `ad_service.json`, dan catatan recovery:
  hapus `ad_service.json` untuk memaksa isi ulang).
