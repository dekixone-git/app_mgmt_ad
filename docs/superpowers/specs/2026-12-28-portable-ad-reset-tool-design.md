# Portable AD Reset Tool — Design

**Tanggal:** 2026-12-28
**Status:** Draft (menunggu persetujuan)

## Intent & Latar Belakang

Di jaringan kantor, user terhubung ke SSID **DGIP**, lalu login dengan username/password Active Directory (AD). Akun user baru selalu dibuat dengan opsi *"User must change password at next logon"*, sehingga user wajib ganti password saat login pertama.

Saat ini, kalau user lupa password atau akunnya harus dinonaktifkan, admin jaringan harus membuka **Remote Desktop ke server AD** untuk melakukan reset / enable / disable. Itu lambat, bergantung pada akses RDP, dan menambah beban kerja admin.

**Tujuan:** membangun aplikasi **portable** yang dijalankan di laptop admin, supaya admin jaringan bisa **reset password user** dan **enable/disable akun** langsung dari browser — tanpa RDP ke server AD.

## Kebutuhan (What)

- Aplikasi admin-only. Tidak ada akses user biasa.
- Aplikasi **portable**: single-file EXE yang bisa dijalankan di laptop admin mana pun yang terhubung ke jaringan yang sama dengan Domain Controller (DC).
- Admin login ke aplikasi dengan **2 akun admin lokal** yang di-setup pertama kali.
- Setelah login lokal, admin **harus memasukkan username/password akun AD-nya sendiri sekali saat login** (tidak diminta ulang per operasi). Kredensial AD disimpan **di memori sesi server** selama sesi aktif, dan **dihapus** saat logout atau idle timeout — demi menjaga keamanan data.
- Dua operasi utama:
  1. **Reset password user AD** (admin mengetik password baru di form).
     Saat reset, sistem juga **mengaktifkan flag "User must change password at next logon"** supaya user dipaksa ganti password saat login berikutnya (konsisten dengan kebijakan AD yang ada).
  2. **Enable / Disable akun user AD**.
- Akses: dashboard dibuka di browser dari laptop yang menjalankan EXE, atau dari perangkat lain di **jaringan yang sama** via IP laptop tersebut.
- Tidak ada unlock akun (account lockout) — di luar scope (Point 1).
- Tidak ada self-service user. Hanya admin.

## Goals

- Portable: single-file EXE, tanpa install, tanpa server tambahan.
- Admin-only: 2 akun admin lokal, password ter-hash (bcrypt).
- Kredensial AD (username + password admin AD) di-input ulang setiap sesi, disimpan in-memory saja (tidak pernah ditulis ke disk, tidak di-log).
- Reset password + set flag "must change at next logon".
- Enable / disable akun.
- Pencarian user di AD (by username / display name) untuk memilih target.
- Audit log lokal (SQLite di samping EXE): siapa (admin lokal + akun AD), aksi apa, target user, waktu.
- Auto-lock sesi setelah 15 menit idle.
- First-run setup wizard: DC hostname/IP, port LDAPS, OU target, 2 akun admin, port HTTP.
- Frontend HTML/JS statis (tanpa Node build step).

## Non-Goals

- Self-service reset password oleh user.
- Unlock akun terkunci (account lockout).
- Manajemen group / OU / atribut lain di AD.
- Integrasi dengan captive portal / hotspot controller (Mikrotik, dll).
- Multi-domain / multi-forest.
- HTTPS pada dashboard (HTTP saja, karena aplikasi hanya berjalan di jaringan internal dan autentikasi 2-lapis + re-enter AD credential sudah menjadi kontrol utama). Bisa ditambahkan kemudian kalau dibutuhkan.

## Anti-Goals (gagal kalau terjadi)

- Kredensial AD tersimpan di disk atau log.
- User non-admin bisa mengakses dashboard.
- Reset password berhasil tapi flag "must change at next logon" tidak ter-set (user langsung login dengan password yang admin tahu).
- Aplikasi meninggalkan jejak kredensial di memori setelah logout/idle timeout.

## Constraints

- Windows (laptop admin + DC AD). Python 3.11+ sebagai runtime development.
- DC AD default: **`10.2.7.2`** (nilai default di setup wizard; bisa diubah admin). Uji coba terhadap DC ini memakai user uji khusus, bukan akun produksi.
- Konektivitas: LDAPS ke DC (port 636 default, 3269 global catalog) — TLS wajib.
- Delegasi: akun AD yang dipakai admin harus punya hak **Reset Password** dan **modify `userAccountControl`** di OU target. (Dokumentasi setup di luar scope aplikasi, tapi harus disebut di README.)
- Port HTTP aplikasi: default 8080, bisa diubah saat setup.
- Tergantung pada kebijakan password AD (complexity, panjang minimum) — aplikasi tidak memvalidasi sendiri, hanya meneruskan error dari AD kalau password ditolak.

## Pendekatan (Approaches)

Tiga pendekatan yang dipertimbangkan untuk "bagaimana aplikasi dibangun dan didistribusikan":

| # | Pendekatan | Trade-off | Keputusan |
|---|-----------|-----------|-----------|
| A | **Python + Flask + PyInstaller single-file EXE** (~50–100 MB) | Distribusi paling mudah (satu EXE), tanpa runtime Python di target, LDAP via `ldap3` sudah matang untuk LDAPS, UI HTML/JS statis tanpa build step. Kekurangan: EXE agak besar. | **Dipilih** |
| B | .NET 8 self-contained single-file EXE (~30–70 MB) | Native Windows, lebih kecil, tapi setup awal lebih rumit dan ekosistem LDAP di .NET kurang nyaman untuk pemakaian cepat. | Tidak dipilih |
| C | Web frontend + backend yang dijalankan manual (`python app.py`) | Paling ringan, tapi admin harus punya Python di laptop — tidak portable. | Tidak dipilih |

**Pendekatan lain yang dipertimbangkan dan di-skip:**
- Akun service AD di aplikasi (kredensial disimpan terenkripsi) — ditolak karena user ingin tiap admin memakai akun AD-nya sendiri dan re-enter setiap sesi demi keamanan.
- Link reset sekali pakai untuk user — di luar scope (admin-only).

## Desain

### Arsitektur

```
[Browser laptop admin]  <-- HTTP (LAN, port 8080) --  [Flask app di laptop admin]
                                                             |
                                                             | LDAPS (636/3269, TLS)
                                                             v
                                                      [Domain Controller]
```

### Komponen

- **Backend:** Python 3.11, Flask, `ldap3` (LDAPS + TLS), `bcrypt` (hash password admin lokal), `pyinstaller` (packaging).
- **Frontend:** HTML + CSS + vanilla JS statis, disajikan Flask. Tanpa bundler.
- **Storage lokal (di samping EXE):**
  - `config.json` — DC hostname/IP, port LDAPS, OU target (base DN), port HTTP, session timeout.
  - `admins.db` (SQLite) — 2 akun admin lokal (username + bcrypt hash), audit log.

### Alur Login (dua lapis)

1. **Lapis 1 — Admin lokal:** admin membuka `http://<laptop-IP>:8080`, login dengan akun admin lokal (dari `admins.db`).
2. **Lapis 2 — Kredensial AD:** setelah login lokal berhasil, admin diminta memasukkan **username/password AD-nya sendiri** (format `DOMAIN\username` atau UPN). Aplikasi mencoba bind ke DC via LDAPS dengan kredensial itu. Kalau gagal → error, tidak masuk dashboard.
3. Kredensial AD untuk sesi ini disimpan **di memori proses Flask** (session server-side), tidak pernah ditulis ke disk atau log. Dipakai ulang untuk setiap operasi selama sesi aktif (tidak minta re-input per operasi).
4. **Auto-lock:** setelah 15 menit tanpa aktivitas, **kredensial AD di-drop dari memori** dan admin diminta **login ulang lapis AD saja** (username/password AD). Sesi admin lokal tetap aktif — tidak perlu login ulang lapis lokal.
5. **Logout** manual juga menghapus session + kredensial AD dari memori.

### First-Run Setup Wizard

Saat EXE pertama kali dijalankan dan `config.json` belum ada:
1. Wizard **hanya listening di `127.0.0.1`** (localhost) — admin harus membuka browser **di laptop yang menjalankan EXE** (`http://localhost:<port>`). Ini mencegah orang di jaringan lain mengklaim tool dengan membuat 2 admin sendiri atau mengarahkan ke DC mereka.
2. Setelah wizard selesai dan kedua admin lokal dibuat, app **restart binding ke `0.0.0.0`** sehingga bisa diakses dari LAN (sesuai konfigurasi port).
3. Wizard **wajib diselesaikan** — tidak ada alur skip. Setelah selesai, tidak bisa diulang dari Settings (untuk hindari admin yang salah satu lupa password lalu mengubah arah app). Kalau perlu konfigurasi ulang, admin hapus `config.json` dan `admins.db` lalu restart EXE.
4. Isi wizard: DC hostname/IP + port LDAPS (default 636) + base DN / OU target, port HTTP aplikasi (default 8080), lalu 2 akun admin lokal (username + password, bcrypt-hashed ke `admins.db`).

### Pemulihan akun admin lokal

Kalau kedua admin lokal lupa password atau tidak bisa akses, **tidak ada backdoor**. Prosedur pemulihan:
1. Hentikan EXE.
2. Hapus file `admins.db` dan `config.json` di folder EXE.
3. Jalankan ulang EXE → wizard first-run muncul kembali di `http://localhost:<port>`.
4. Buat 2 admin baru dan selesai.

Prosedur ini ditulis di README. Tidak ada recovery key.

### Dashboard

Setelah login (kedua lapis):
- **Search bar:** cari user di AD (by `sAMAccountName` atau `displayName`), hasil menampilkan: username, display name, status enabled/disabled, status "must change password at next logon".
- **Klik user** → panel aksi:
  - **Reset password:** form password baru (× 2, konfirmasi) → tombol Reset. Aplikasi set `unicodePwd` via LDAPS + set flag "must change at next logon". Sukses → toast + masuk audit log.
  - **Enable / Disable:** tombol toggle sesuai status sekarang. Sukses → toast + masuk audit log.
- **Audit log tab:** daftar 50 aktivitas terakhir (waktu, admin lokal, akun AD, aksi, target user).
- **Settings tab:** ubah DC / port / OU / port HTTP / session timeout / ganti password admin lokal (hanya password milik sendiri).
- **Akun admin lokal:** tepat 2 akun, dibuat saat setup. Tidak ada tambah/hapus akun dari UI. Masing-masing admin hanya bisa mengganti password-nya sendiri.

### Operasi AD (detail teknis)

- **Koneksi:** `ldap3` `Server(host, port=636, use_ssl=True, tls=Tls(validate=CERT_REQUIRED))`. Sertifikat DC: pakai trust store Windows (via `ssl.SSLContext.load_default_certs()`); kalau DC pakai self-signed, admin bisa menandai "trust this DC" di setup (pin sertifikat / skip validasi — pilihan eksplisit di setup, default = validasi penuh).
- **Cari user:** LDAP filter `(&(objectCategory=person)(objectClass=user)(|(sAMAccountName=*query*)(displayName=*query*)))` di dalam OU target (base DN).
- **Reset password:** modifikasi atribut `unicodePwd` dengan password baru (UTF-16LE, quoted), lalu modifikasi `pwdLastSet = 0` dalam request LDAP **terpisah setelahnya**. `pwdLastSet = 0` menyebabkan AD menandai password "harus diganti saat login berikutnya" - inilah flag "must change at next logon". (Catatan hasil uji DC: `pwdLastSet` harus dikirim pada request terpisah karena AD memperbarui `pwdLastSet` otomatis saat `unicodePwd` diubah dan menimpa nilai dari request yang sama. Bila akun memiliki `UF_DONT_EXPIRE_PASSWD` / "Password never expires", flag itu harus dihapus lebih dulu karena `pwdLastSet = 0` tidak berlaku selama flag aktif; setelah itu state AD diverifikasi baca-balik. Meng-clear `pwdLastSet` membutuhkan hak "Change Password" / "Reset Password" di objek target; dokumentasikan di README.)
- **Enable/Disable:** modifikasi `userAccountControl` dengan meng-clear / meng-set bit `ACCOUNTDISABLE` (0x0002), dipetakan ke nilai `userAccountControl` yang ada sekarang (read-modify-write).
- **Error handling:** error LDAP dari DC (misal password tidak memenuhi kebijakan complexity, akun AD admin tidak punya hak, DC tidak reachable) ditampilkan apa adanya di UI, tidak di-swallow.

### Keamanan

- Password admin lokal di-hash dengan bcrypt (cost ≥ 12).
- Session cookie: `HttpOnly`, `SameSite=Lax`, di-generate dengan `secrets.token_urlsafe(32)`. Tidak `Secure` (HTTP internal), tapi disebut di README.
- Kredensial AD hanya di memori proses Python. Tidak masuk file, tidak masuk log.
- Auto-lock 15 menit (konfigurabel): hanya kredensial AD yang di-drop dari memori; sesi admin lokal tetap aktif.
- Rate-limit sederhana pada endpoint login (misal 5 percobaan, lalu cooldown 30 detik) untuk mencegah brute-force dari perangkat lain di LAN.
- Bind address `0.0.0.0` supaya bisa diakses dari LAN; hanya port 8080 (default) yang dibuka — firewall Windows akan meminta izin saat pertama kali dijalankan.
- Audit log tidak menyimpan password, hanya metadata aksi.

### Packaging (PyInstaller)

- `pyinstaller --onefile app.py` — single EXE.
- File data (HTML/CSS/JS) di-bundle sebagai resource PyInstaller (`--add-data`), dibaca via `sys._MEIPASS`.
- File runtime (`config.json`, `admins.db`) di-generate di folder yang sama dengan EXE (portable-friendly, tidak masuk `AppData`).
- Ikon + nama EXE: `ADAdminTool.exe` (atau nama lain yang diminta admin).
- Output di `dist/`. README singkat menjelaskan cara setup delegasi di AD (akun admin AD harus punya hak Reset Password + modify userAccountControl di OU target).

### Struktur Repo

```
radiusdot1x/
├── app/
│   ├── __init__.py
│   ├── main.py            # entry point Flask
│   ├── auth.py            # login lokal + kredensial AD + session
│   ├── ad.py              # operasi LDAP/LDAPS
│   ├── audit.py           # audit log SQLite
│   ├── config.py          # load/save config.json
│   └── templates/ + static/
├── tests/
├── docs/superpowers/specs/
└── README.md
```

## Yang Ditinggalkan ke Builder

- Detil UI (warna, layout, copy) — dijaga sederhana dan fungsional.
- Pilihan library tambahan (misal util untuk formatting waktu, dsb).
- Implementasi flag "must change at next logon" — perlu eksperimen terhadap DC nyata (modifikasi `unicodePwd` + `pwdLastSet = 0`).
- Strategi pengujian (unit test untuk helper, manual test untuk LDAPS ke DC nyata).
- Penamaan internal fungsi/variabel.
