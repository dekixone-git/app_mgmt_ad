# ADAdminTool — Admin Tool untuk Reset Password & Enable/Disable Akun Active Directory

Aplikasi **admin-only** untuk mereset password user Active Directory (AD) dan mengaktifkan/menonaktifkan akun, tanpa perlu RDP ke server AD. Tersedia dua mode deployment:

- **Windows**: satu file EXE (`ADAdminTool.exe`) yang dijalankan di laptop admin dan diakses lewat browser.
- **Ubuntu Server / Docker**: image container + `docker-compose.yml`, data persisten di `./data`.

Tool ini tidak memiliki self-service untuk user biasa.

## Ringkasan & Fitur

- **Reset password user AD** dengan opsi checkbox **"User must change password at next logon"** (default dicentang). Aplikasi mengubah `unicodePwd` lebih dulu, lalu pada operasi LDAP **terpisah** mengatur `pwdLastSet`: dicentang → `pwdLastSet = 0` (user wajib mengganti password saat login berikutnya); tidak dicentang → `pwdLastSet = -1` (password baru langsung berlaku sebagai password default; memerlukan hak **Unexpire-Password** pada service account). Dua operasi terpisah diperlukan karena AD memperbarui `pwdLastSet` otomatis saat `unicodePwd` diubah dan akan menimpa nilai dari request yang sama. Bila akun memiliki flag `UF_DONT_EXPIRE_PASSWD` (**Password never expires**), flag tersebut dihapus lebih dulu (seperti perilaku ADUC) karena AD tidak menegakkan "must change" selama flag itu aktif. Setelah reset, aplikasi membaca ulang atribut dari AD untuk memverifikasi `pwdLastSet` dan `userAccountControl`.
- **Enable / Disable akun** (`userAccountControl`, bit `ACCOUNTDISABLE` 0x0002).
- **Pencarian user per Group unit/OU**: dashboard menampilkan daftar Group otomatis dari OU unit yang punya `OU=users` di bawah base DN; admin memilih Group lalu mencari berdasarkan **Nama atau NIP** (`sAMAccountName`/`displayName`/`cn`/`givenName`/`sn`). Tabel hasil menampilkan kolom **NIP** (`sAMAccountName`), **NAMA** (`displayName`, lalu `cn`, lalu gabungan `givenName`+`middleName`+`sn`; nilai yang sama dengan NIP diabaikan; kosong tampil `-`), **Status** (`active`/`disabled`), dan **Must Change Password** (`must_change_pwd` atau `-`). Akun sistem di `CN=Users` tidak ditampilkan di daftar Group.
- **Audit log** lokal (SQLite) berisi **50 entri terakhir**: waktu, admin lokal, akun AD, aksi, target, detail (mis. mode reset `must_change` atau `default_password`), status. Audit log **tidak pernah menyimpan password**; kolom akun AD mencatat nama service account yang dipakai.
- **Settings**: ubah DC host, port LDAPS, base DN, port HTTP, session timeout, mode verifikasi LDAPS (`full`/`none`), ganti password admin lokal milik sendiri, dan atur **Akun Layanan AD** (service account khusus).
- **Login lokal + service account AD otomatis**: admin cukup login ke UI lokal; operasi AD memakai service account khusus yang kredensialnya disimpan terenkripsi (Windows DPAPI di EXE, Fernet dengan kunci secret di Docker/Linux). Auto-lock setelah idle (default 15 menit) mengakhiri sesi lokal; login lokal berikutnya otomatis mengaktifkan AD lagi.
- **Portable / container**: Windows memakai satu file `ADAdminTool.exe` tanpa instalasi Python; Ubuntu memakai Docker Compose dengan Gunicorn dan volume data persisten.
- **Tidak ada unlock akun** (account lockout) — di luar scope.
- **Admin-only**, tanpa self-service, tanpa SSO Windows/Kerberos (AD diakses dengan bind LDAPS memakai service account).

## Cara Menjalankan

### A. Windows (EXE portable)

1. Salin `dist\ADAdminTool.exe` ke folder khusus di laptop admin (mis. `C:\ADAdminTool\`). Folder ini harus bisa ditulis karena aplikasi membuat file runtime di folder yang sama dengan EXE.
2. Jalankan `ADAdminTool.exe` (double-click atau dari PowerShell). EXE ini **windowed** (tanpa jendela console).
3. **First-run / belum terkonfigurasi** (belum ada `config.json`): aplikasi mendengarkan di **`127.0.0.1:8080`** (localhost saja). Buka browser **di laptop yang menjalankan EXE** ke `http://localhost:8080/setup`. Wizard `/setup` hanya bisa diakses dari localhost; akses dari perangkat lain ditolak (403). Isi:
   - DC Host (default `10.2.7.2`), LDAPS Port (default `636`), Base DN / OU target, dan mode LDAPS Verify (`full`/`none`).
   - **Akun Layanan AD**: username dan password service account khusus. Aplikasi menguji bind ke AD saat wizard diselesaikan; bind gagal = setup ditolak.
   - HTTP Port aplikasi (default `8080`).
   - Dua akun admin lokal (username berbeda, password masing-masing minimal 8 karakter).
4. Setelah wizard selesai, aplikasi **rebind** ke `0.0.0.0:<http_port>` (semua interface jaringan) dan bisa diakses dari laptop/perangkat lain di LAN melalui `http://<ip-laptop>:<port>` (halaman selesai setup menampilkan alamatnya). Windows Firewall mungkin meminta izin saat pertama kali dijalankan — izinkan hanya untuk jaringan internal/terbatas.
5. **Menjalankan ulang / graceful restart**: hentikan proses lalu jalankan EXE lagi. Di build windowed tidak ada console untuk Ctrl+C; hentikan lewat Task Manager atau PowerShell. **Catatan penting**: EXE onefile PyInstaller berjalan sebagai **dua proses `ADAdminTool.exe`** (bootloader induk yang mengekstrak arsip + proses anak yang menjalankan aplikasi). Menghentikan hanya proses induk (mis. `Stop-Process` pada PID dari `Start-Process`) **tidak** menghentikan proses anak yang memegang port. Hentikan **semua** proses `ADAdminTool.exe`, misalnya:
   ```powershell
   Get-Process ADAdminTool -ErrorAction SilentlyContinue | Stop-Process -Force
   ```
   atau `taskkill /IM ADAdminTool.exe /F`. Untuk debug dengan output console, lihat bagian Build di bawah (build varian console **hanya untuk debug**).
6. **File runtime** dibuat di folder yang sama dengan EXE:
   - `config.json` — konfigurasi (DC host, port LDAPS, base DN, port HTTP, session timeout, `ldaps_verify`). Tidak berisi password.
   - `admins.db` — SQLite berisi hash bcrypt 2 akun admin lokal dan audit log.
   - `ad_service.json` — username service account (plaintext) dan password-nya terenkripsi **Windows DPAPI** (scope user Windows yang menjalankan EXE). Tidak berisi password plaintext.
   Ketiganya tidak ikut di-commit ke git dan boleh dihapus untuk reset (lihat prosedur pemulihan admin).

### B. Ubuntu Server (Docker Compose)

Prasyarat: Docker Engine + plugin `docker compose` (sudah termasuk di Docker Engine modern), `openssl`, dan akses jaringan container ke DC pada port LDAPS.

1. Salin seluruh folder project (atau clone repo) ke server Ubuntu, lalu masuk ke folder project.
2. Buat folder runtime jika belum ada dan siapkan `.env`:
   ```bash
   mkdir -p data secrets certs
   cp .env.example .env
   # opsional: edit ADADMIN_HTTP_PORT (port publik di host, default 8080)
   ```
3. Buat **kunci enkripsi Fernet** untuk service account (wajib; jangan di-commit):
   ```bash
   openssl rand -base64 32 | tr '+/' '-_' > secrets/ad_service.key
   chmod 600 secrets/ad_service.key
   ```
   Kunci ini dipakai untuk mengenkripsi password service account di `data/ad_service.json`. **Backup kunci ini bersama folder `data/`**; jika hilang, service account harus diisi ulang. Container menolak start bila kunci ini kosong/tidak ada.
4. **Sertifikat LDAPS** untuk mode `full`: salin file CA internal berisi sertifikat PEM dengan **ekstensi `.crt`** ke folder `certs/`, mis. `certs/corporate-ca.crt` (file `.pem` tidak diproses otomatis; ganti namanya menjadi `.crt`). Saat container start, entrypoint menjalankan `update-ca-certificates` sehingga `ldap3` memercayai CA tersebut. Mode `none` tetap bisa tanpa CA, tetapi tidak disarankan (lihat bagian 5).
5. **Migrasi dari Windows (opsional)**: hentikan EXE lama, lalu salin dua file berikut ke `./data/`:
   ```bash
   cp /path/ke/dist/admins.db /path/ke/dist/config.json ./data/
   ```
   `admins.db` membawa akun admin lokal dan riwayat audit. `ad_service.json` dari Windows **tidak perlu disalin** (terenkripsi DPAPI dan tidak bisa didekripsi di Linux); setelah login lokal pertama, isi ulang service account di **Settings → Akun Layanan AD**.
6. Build dan jalankan:
   ```bash
   docker compose up -d --build
   docker compose ps
   docker compose logs -f app
   ```
   Container mendengarkan port `8080` di dalam network Docker; port publik diatur `ADADMIN_HTTP_PORT` di `.env` (default `8080`).
7. **First-run (instalasi baru)**: buka `http://<ip-server>:<port>/setup` dari browser. Di Docker, `ADADMIN_SETUP_ALLOW_REMOTE=1` (default Compose) mengizinkan wizard diakses dari perangkat lain **hanya selama aplikasi belum terkonfigurasi**; setelah setup berhasil, `/setup` otomatis mengembalikan 403. Setelah itu buka `http://<ip-server>:<port>/login`. Untuk instalasi hasil migrasi, langsung login dengan admin lokal dari `admins.db` lalu lengkapi service account di Settings bila diminta.
8. Cek kesehatan container: `GET /healthz` mengembalikan `200 {"ok": true}` tanpa login. Status container terlihat di `docker compose ps` (healthcheck).
9. Update aplikasi:
   ```bash
   # backup dulu data/ dan secrets/ (lihat langkah backup di bawah)
   docker compose up -d --build
   ```
10. **Backup** (hentikan container dulu agar SQLite konsisten):
    ```bash
    docker compose stop
    tar czf adadmin-backup-$(date +%F).tar.gz data secrets certs .env
    docker compose start
    ```
    Simpan `data/` dan `secrets/ad_service.key` bersama-sama; tanpa kunci, `ad_service.json` tidak dapat didekripsi. File `certs/` dan `.env` ikut disimpan agar konfigurasi mudah dipulihkan.
11. **Reset admin lokal di Docker**: jika `.env` berisi `ADADMIN_SETUP_ALLOW_REMOTE=0`, ubah sementara ke `1` (trafik port Docker terlihat sebagai IP bridge, bukan localhost, sehingga `/setup` butuh flag ini). Jalankan `docker compose down`, backup/pindahkan lalu hapus `data/admins.db`, `data/config.json`, dan `data/ad_service.json` (kunci `secrets/ad_service.key` boleh tetap), lalu `docker compose up -d` dan selesaikan `/setup` lagi. Setelah setup berhasil `/setup` kembali 403 dan flag boleh dikembalikan ke `0`. Menghapus `admins.db` juga menghapus audit log lama.

Catatan Docker:

- Container start sebagai root hanya di entrypoint untuk menyiapkan CA, kepemilikan `/data`, dan memuat secret, lalu menjalankan aplikasi sebagai user non-root `appuser` (UID 10001). Jangan override `user:` di Compose; entrypoint akan menolak start jika tidak dijalankan sebagai root.
- Gunakan **1 worker Gunicorn** (sudah di-set di Dockerfile) karena sesi login, rate limiter, dan cache group disimpan di memori proses. **Jangan** menaikkan `--workers` atau menjalankan beberapa replica container; sesi tidak akan konsisten antar-worker.
- `http_port` di `config.json` / Settings diabaikan dalam mode Docker; port internal selalu `8080` dan port publik hanya lewat mapping Compose.
- `ad_service.json` di Docker memakai skema `fernet` dengan kunci dari `secrets/ad_service.key` → `/run/secrets/ad_service_key` → `ADADMIN_SERVICE_KEY` (di-inject entrypoint). Jangan menaruh kunci di image atau commit.
- `certs/` di-mount read-only ke `/usr/local/share/ca-certificates`; restart container setelah menambah/mengganti sertifikat CA (`docker compose restart`).
- Variabel lingkungan utama: `ADADMIN_HTTP_PORT` (Compose), `ADADMIN_SETUP_ALLOW_REMOTE` (Compose), `ADADMIN_DATA_DIR` (internal `/data`), `ADADMIN_CONTAINER=1` (internal), `ADADMIN_SERVICE_KEY_FILE` (internal), `ADADMIN_SERVICE_KEY` (diisi entrypoint dari secret).

## 1. Cara Kerja Login Lokal + Service Account AD Otomatis

1. **Login admin lokal**: buka `http://<ip-host>:<port>`, login dengan salah satu dari 2 akun admin lokal (password diverifikasi terhadap hash bcrypt di `admins.db`). Cookie sesi bersifat `HttpOnly`, `SameSite=Lax`, dan token di-generate acak; sesi disimpan di memori proses.
2. **Lapisan AD otomatis**: setelah login lokal berhasil, aplikasi langsung memakai **service account AD** yang tersimpan untuk bind LDAPS ke DC pada setiap operasi AD. Admin **tidak** diminta username/password AD lagi.
3. **Penyimpanan kredensial service account**: password selalu dienkripsi di `ad_service.json`, bukan plaintext. Di Windows memakai **DPAPI** (`CurrentUser`, plus entropy aplikasi) sehingga hanya bisa didekripsi akun Windows yang sama di laptop yang sama; di Linux/Docker memakai **Fernet** dengan kunci di `secrets/ad_service.key` (di-inject sebagai secret). Password tidak pernah ditulis ke disk dalam bentuk plaintext, `config.json`, `admins.db`, audit log, atau log aplikasi. Saat aplikasi mulai berjalan, aplikasi melakukan uji bind di background dan menampilkan status AD di topbar (hijau = aktif, merah = gagal, abu-abu = belum diatur).
4. **Instalasi lama / pindah mesin**: jika `ad_service.json` belum ada atau tidak bisa didekripsi (mis. file DPAPI dipindah laptop, file dari Windows dibawa ke Docker, atau kunci Fernet hilang/berbeda), setelah login lokal admin diarahkan ke **Settings** untuk mengisi Akun Layanan AD. Dashboard dan API AD terkunci sampai akun layanan terisi dan lolos uji bind.
5. **Auto-lock (default 15 menit idle, dapat diubah di Settings)**: setelah tidak ada aktivitas melewati batas idle, **seluruh sesi lokal dihapus**; admin diminta login ke UI lokal lagi, dan setelah itu AD otomatis aktif kembali. Setiap request yang masuk memperpanjang timer idle.
6. **Logout** menghapus sesi dari memori dan menghapus cookie.
7. **Rate limit login gagal**: berlaku untuk login lokal — **5 percobaan gagal per alamat IP** memicu blokir sementara **30 detik** (HTTP 429 "Terlalu banyak percobaan gagal; coba lagi nanti"). Login sukses mereset hitungan.

## 2. Setup Delegasi AD (Service Account)

Aplikasi memakai **satu service account AD khusus** (bukan akun pribadi admin) untuk bind LDAPS. Karena itu service account tersebut harus didelegasikan hak di **OU target** (base DN yang diisi di wizard) — bukan di seluruh domain, kecuali memang diinginkan. Buat akun khusus (mis. `svc_adreset`), jangan dipakai login interaktif, dan gunakan password panjang/acak.

Konsekuensi keamanan yang disadari: di Windows, siapa pun yang bisa login ke akun Windows pemilik laptop server dapat memakai service account tersebut (DPAPI `CurrentUser`); di Docker/Linux, siapa pun yang bisa membaca `secrets/ad_service.key` atau menjalankan perintah di dalam container dapat memakai service account tersebut. Batasi akses ke server/laptop, lindungi kunci dan folder `data/`, dan gunakan service account least-privilege.

Hak minimum yang dibutuhkan pada objek user di OU target:

| Operasi aplikasi | Atribut / hak AD yang dibutuhkan |
|---|---|
| Login (bind LDAPS) | Service account AD valid; tidak perlu hak khusus. |
| Cari Group & user (`/api/groups`, `/api/users`) | Baca daftar OU (`ou=users`) di bawah base DN, lalu baca `sAMAccountName`, `displayName`, `userAccountControl`, `pwdLastSet` pada user di `OU=users,OU=<unit>` (biasanya sudah dimiliki *Authenticated Users* / *Domain Users*; jika di-hardening, delegasikan Read). |
| Reset password + flag must-change | Hak **Reset Password** (extended right) dan ability memodifikasi `unicodePwd` + `pwdLastSet` (serta `userAccountControl` untuk menghapus flag *Password never expires* bila dicentang). Password diubah lewat modify `unicodePwd`, lalu modify terpisah mengatur `pwdLastSet = 0` (dicentang) atau `-1` (tidak dicentang; butuh extended right **Unexpire-Password**). Aplikasi membaca ulang `pwdLastSet`/`userAccountControl` dan menampilkan error bila hasilnya tidak sesuai. |
| Enable / Disable akun | Baca dan tulis `userAccountControl` pada objek user di OU target. |

Catatan teknis:

- Reset password lewat LDAP hanya diterima AD bila koneksi terenkripsi — aplikasi selalu memakai **LDAPS** (`use_ssl=True`), bukan LDAP polos.
- Jika service account tidak punya hak, error LDAP dari DC ditampilkan apa adanya di UI (tidak disembunyikan).
- Aplikasi tidak memvalidasi kebijakan password AD; password baru diteruskan ke AD dan error complexity/minimum length dari DC ditampilkan ke admin.

### Contoh langkah delegasi (ADUC)

Contoh di bawah adalah **panduan umum**; nama menu/opsi dapat sedikit berbeda tergantung versi Windows Server. **Verifikasi di lab/OU uji lebih dulu dan catat perubahan sebelum diterapkan ke produksi.** Ganti nama OU, domain, dan akun/group sesuai lingkungan Anda.

**A. Lewat wizard "Delegate Control" di Active Directory Users and Computers (ADUC):**

1. Buka **Active Directory Users and Computers** dengan akun yang berhak mendelegasikan (mis. Domain Admin / Enterprise Admin).
2. Klik kanan **OU target** → **Delegate Control…** → **Next**.
3. Tambahkan service account AD yang akan memakai tool (mis. `CORP\svc_adreset`) → **Next**.
4. Pilih **Create a custom task to delegate** → **Next**.
5. Pilih **Only the following objects in the folder** → centang **User objects** → **Next**.
6. Centang **General** dan **Property-specific** (plus bila tersedia, opsi *Reset Password* tidak muncul di sini — reset password diatur di langkah terpisah di bawah), lalu pada daftar izin centang minimal:
   - **Read** dan **Write** untuk atribut `userAccountControl`
   - **Read** dan **Write** untuk atribut `pwdLastSet`
   - **Read** untuk atribut `sAMAccountName`, `displayName`, `userAccountControl`, `pwdLastSet` (bila pembacaan belum diizinkan secara default)
   → **Next** → **Finish**.
7. Untuk **Reset Password**, jalankan **Delegate Control** lagi pada OU yang sama → pilih akun/group yang sama → **Create a custom task** → pilih **Only the following objects in the folder** → **User objects** → lalu centang tugas bawaan **Reset user passwords and force password change at next logon** (opsi ini memberi extended right *Reset Password* beserta hak terkait `pwdLastSet`) → **Next** → **Finish**.
   - Jika ingin memakai opsi checkbox **tidak dicentang** (password langsung berlaku sebagai password default), pastikan service account juga punya extended right **Unexpire-Password** (biasanya diberikan pada level root domain; verifikasi nama/scope-nya di lingkungan Anda). Tanpa hak ini, AD dapat menolak atau tetap memaksa user mengganti password meski checkbox tidak dicentang.
8. Uji dengan service account tersebut pada **user uji khusus** di OU target: search, reset password (kedua mode checkbox), disable, enable.

**B. Contoh templat `dsacls` (perlu verifikasi):**

> **Peringatan:** perintah `dsacls` di bawah adalah **templat yang belum diverifikasi terhadap DC produksi Anda**. Sintaks/ACE dapat berbeda antar versi Windows Server. Jalankan dan uji dulu di OU uji/lab, periksa hasilnya dengan `dsacls "OU=..."`, dan jangan menempel langsung ke OU produksi tanpa verifikasi pemilik DC.

```powershell
# Templat — GANTI OU, domain, dan trustee sesuai lingkungan Anda.
# Trustee: service account AD yang memakai tool, mis. CORP\svc_adreset
# /I:S = warisan (inheritance) ke objek anak; /G = grant.

# 1) Hak baca/tulis atribut yang dibutuhkan pada objek user (userAccountControl, pwdLastSet)
#    (format dsacls: trustee:rights;attribute;objectClass — verifikasi nama atribut/ACE di lab)
#    Catatan: akses tulis langsung ke unicodePwd (WP;unicodePwd;user) TIDAK dipakai AD untuk
#    reset password dan kemungkinan besar redundan/tidak efektif; reset password diberikan
#    lewat extended right "Reset Password" di langkah 2 di bawah.
dsacls "OU=Users,DC=corp,DC=local" /I:S /G "CORP\svc_adreset:WP;userAccountControl;user"
dsacls "OU=Users,DC=corp,DC=local" /I:S /G "CORP\svc_adreset:WP;pwdLastSet;user"

# 2) Extended right "Reset Password" (GUID standar 00299570-246d-11d0-a768-00aa006e0529)
#    pada objek user di OU tersebut — verifikasi hasilnya dengan:
#    dsacls "OU=Users,DC=corp,DC=local"
dsacls "OU=Users,DC=corp,DC=local" /I:S /G "CORP\svc_adreset:CA;00299570-246d-11d0-a768-00aa006e0529;user"
```

> Catatan: bila ragu, gunakan jalur **A (ADUC Delegate Control)** dan uji di OU uji. Aplikasi hanya membutuhkan hak di atas; tidak perlu Domain Admin penuh.

### Koneksi LDAPS ke DC

- Gunakan **LDAPS** ke DC pada **port 636** (default), atau **port 3269** untuk Global Catalog (bila memang memakai GC). Aplikasi tidak memakai LDAP polos (389) maupun StartTLS.
- Port LDAPS dan DC host diatur di wizard / Settings. `ldaps_verify` mengatur verifikasi sertifikat server (lihat bagian 5).
- Pastikan host aplikasi (laptop admin atau server Docker) dapat menjangkau `dc_host:ldaps_port` (firewall jaringan) dan sertifikat DC terpercaya bila memakai mode `full`. Di Docker, pastikan juga nama `dc_host` dapat di-resolve oleh DNS container (atau gunakan IP DC).

## 3. Prosedur Pemulihan Admin Lokal

Jika kedua admin lokal lupa password atau tidak bisa login (dan **tidak ada backdoor** maupun recovery key):

1. Hentikan **semua** proses `ADAdminTool.exe` (lihat catatan dua proses di bagian Cara Menjalankan).
2. Di folder tempat EXE berada, hapus (atau pindahkan sebagai backup) tiga file:
   - `admins.db`
   - `config.json`
   - `ad_service.json`
3. Jalankan ulang `ADAdminTool.exe`.
4. Aplikasi kembali ke kondisi belum terkonfigurasi dan mendengarkan di **`http://127.0.0.1:8080`** (localhost saja). Buka browser di laptop tersebut ke `http://127.0.0.1:8080/setup` (atau `http://localhost:8080/setup`) dan selesaikan wizard: buat 2 akun admin lokal baru, isi ulang konfigurasi DC/LDAPS/Base DN/port HTTP, dan isi **Akun Layanan AD** (service account).
5. Setelah selesai, aplikasi rebind ke `0.0.0.0:<http_port>` dan siap dipakai lagi.

Untuk mengganti service account saja (tanpa reset admin), gunakan panel **Akun Layanan AD** di Settings. Jika `ad_service.json` corrupt atau tidak bisa didekripsi (mis. file dipindah dari laptop lain, file DPAPI dibawa ke Linux, atau kunci Fernet hilang), login lokal tetap bisa, aplikasi mengarahkan ke Settings, dan admin cukup mengisi ulang username + password service account di sana.

Untuk **Docker/Ubuntu**, langkah reset admin ada di bagian **B.11** di atas (hapus `data/admins.db`, `data/config.json`, `data/ad_service.json`, biarkan `secrets/ad_service.key`, lalu setup ulang).

Konsekuensi: menghapus `admins.db` juga menghapus riwayat **audit log** lama. Karena itu lakukan backup file sebelum dihapus bila riwayat audit masih dibutuhkan.

## 4. Catatan Keamanan

- **HTTP internal tanpa TLS**: dashboard dan login berjalan di HTTP biasa (cookie sesi tidak memakai atribut `Secure`). Password admin lokal dan password user yang di-reset melewati jaringan LAN dalam bentuk yang dilindungi hanya oleh HTTP — jangan mengekspos port aplikasi ke internet/Wi-Fi publik, dan batasi akses jaringan (firewall Windows, VLAN/ACL internal, hanya laptop/segmen admin). Untuk keamanan lebih tinggi, pertimbangkan reverse proxy HTTPS di kemudian hari (belum termasuk di tool ini).
- **Kredensial service account tersimpan terenkripsi**: password service account disimpan di `ad_service.json` dalam bentuk terenkripsi, bukan plaintext. Di Windows memakai DPAPI (`CurrentUser`, plus entropy aplikasi) sehingga file tidak bisa didekripsi di akun Windows atau laptop lain. Di Linux/Docker memakai Fernet dengan kunci `secrets/ad_service.key`; tanpa kunci itu file tidak bisa didekripsi, dan tanpa file `ad_service.json` kunci saja tidak cukup. Jika dipindah mesin atau kunci hilang/berbeda, admin diminta mengisi ulang di Settings. Siapa pun yang bisa login ke akun Windows pemilik laptop server (Windows) atau membaca kunci/menjalankan perintah dalam container (Docker) dapat memakai service account ini (konsekuensi yang disadari dari opsi auto-login); batasi akses server dan gunakan service account least-privilege. Password tidak pernah ditulis ke `config.json`, `admins.db`, audit log, atau file log.
- **Docker**: aplikasi berjalan sebagai user non-root `appuser` (UID 10001) setelah entrypoint root menyiapkan container; jangan publish port ke internet, lindungi `secrets/ad_service.key` (`chmod 600`) dan folder `data/`, serta backup keduanya. Secret di-inject entrypoint dari file secret ke environment proses aplikasi, bukan ditulis ke image. Container menolak start bila secret kosong/tidak ada.
- **Identitas audit**: aksi reset/enable/disable mencatat admin lokal yang login di kolom `Admin Lokal` dan nama service account di kolom `User AD`.
- **Password admin lokal** disimpan sebagai hash **bcrypt** (cost 12) di `admins.db`, bukan plaintext.
- **Audit log tidak pernah menyimpan password** — hanya metadata: waktu (UTC), admin lokal, akun AD, aksi, target (DN/username), detail perubahan setting (nama field, bukan nilai password), status. Audit log menampilkan 50 entri terakhir.
- **Rate limit login gagal**: 5 percobaan gagal per IP → blokir 30 detik (mengurangi brute-force dari LAN).
- **Binding `0.0.0.0`** setelah setup (Windows) atau mapping port Compose (Docker) berarti aplikasi dapat diakses dari perangkat lain di jaringan yang dapat menjangkau port tersebut. Di Windows saat belum terkonfigurasi, aplikasi hanya bind ke `127.0.0.1:8080` dan wizard menolak akses non-localhost. Di Docker, `/setup` dapat diakses dari jaringan **hanya** saat belum terkonfigurasi jika `ADADMIN_SETUP_ALLOW_REMOTE=1`; setelah setup berhasil, `/setup` otomatis 403. Jangan biarkan server terbuka ke internet saat first-run.
- **Tidak ada tambah/hapus admin dari UI**; tiap admin hanya bisa mengganti password-nya sendiri lewat Settings (perlu password lama).

## 5. Verifikasi Sertifikat LDAPS: `full` vs `none`

- **`full` (disarankan, default)**: `ldap3` memakai `ssl.CERT_REQUIRED` - sertifikat DC harus valid dan **dipercaya oleh trust store sistem**: di Windows, CA internal di-install ke trust store Windows laptop admin; di Docker/Linux, salin CA internal berformat PEM dengan ekstensi `.crt` ke folder `certs/` (di-mount ke `/usr/local/share/ca-certificates` dan diproses `update-ca-certificates` saat container start). Hostname/IP pada sertifikat harus cocok dengan `dc_host`. Bila tidak terpenuhi, bind/login gagal dengan error sertifikat - perbaiki sertifikat/CA atau isi `dc_host` sesuai nama di sertifikat.
- **`none`**: `ldap3` memakai `ssl.CERT_NONE` — TLS tetap terenkripsi, tetapi **sertifikat DC tidak diverifikasi**. Koneksi rentan terhadap **MITM** (penyerang di jaringan bisa menyamar sebagai DC dan menangkap kredensial service account yang dikirim saat bind). Mode ini hanya untuk darurat sementara atau lab dengan DC self-signed yang belum bisa dipasang CA-nya, dan sebaiknya segera dikembalikan ke `full`.

Risiko khusus sertifikat **self-signed** di DC: dengan `full`, sertifikat self-signed akan ditolak kecuali sertifikat/CA-nya diimpor ke trust store sistem (Windows: trust store laptop; Docker: folder `certs/`) dan namanya cocok dengan `dc_host`. Jangan gunakan `none` sebagai solusi permanen hanya karena sertifikat self-signed; lebih baik install CA internal atau impor sertifikat DC yang benar.

## Catatan & Limitasi

- **Tidak ada unlock akun** (account lockout) — hanya reset password dan enable/disable.
- **Tidak ada tambah/hapus akun admin lokal dari UI**; jumlah admin tetap 2 dari wizard. Ganti password hanya untuk diri sendiri. Untuk mengganti username/jumlah admin, gunakan prosedur pemulihan admin (hapus `admins.db` + `config.json`, setup ulang).
- **Mengubah `http_port` di Settings (Windows) butuh restart EXE** agar binding baru berlaku; nilai tersimpan di `config.json` dan dipakai saat start berikutnya. Di **Docker**, `http_port` diabaikan (field read-only 8080); ubah mapping port di `docker-compose.yml`/`.env` lalu jalankan ulang Compose. Perubahan `dc_host`, `ldaps_port`, `base_dn`, `ldaps_verify`, `session_timeout_min` dibaca untuk request berikutnya (timeout sesi baru juga langsung diterapkan).
- **Tanpa SSO / login terintegrasi Windows**: bind ke AD memakai username/password service account (simple bind) di atas LDAPS, bukan Kerberos/SSPI. Endpoint `/api/*` mengandalkan cookie sesi lokal; lapisan AD otomatis memakai service account tersimpan.
- **Service account bersama**: semua admin lokal yang login memakai service account yang sama untuk operasi AD; identitas admin tetap tercatat di audit (`Admin Lokal`). Ganti password service account di AD lalu perbarui lewat Settings → Akun Layanan AD.
- **Portabilitas `ad_service.json`**: di Windows file hanya bisa didekripsi di laptop + akun Windows yang sama; di Docker/Linux file hanya bisa didekripsi dengan `secrets/ad_service.key` yang sama. Copy Windows → Docker/Linux (atau sebaliknya) akan meminta isi ulang service account di Settings setelah login lokal.
- **Docker: satu proses/worker**: sesi, rate limiter, dan cache Group ada di memori Gunicorn. Image memakai 1 worker + thread; jangan menaikkan `--workers` atau membuat replica ganda tanpa memindahkan state ke store bersama (di luar scope).
- **Tidak ada HTTPS** di aplikasi (lihat catatan keamanan).
- **Single DC / single domain**: belum mendukung multi-domain/multi-forest; satu `dc_host` dan satu `base_dn` per konfigurasi.
- **Daftar Group mengikuti struktur OU**: Group di dashboard adalah OU unit yang memiliki child `OU=users` di bawah `base_dn`. Akun sistem di `CN=Users` (mis. Administrator, Guest, krbtgt) tidak ditampilkan.
- **Batas 72 byte password**: bcrypt **menolak** (tidak pernah memotong) password > 72 byte untuk admin lokal — setup/ganti password gagal bila password terlalu panjang; gunakan password admin lokal yang wajar (minimal 8 karakter).
- Audit log dibatasi tampilan 50 entri terakhir (data lama tetap ada di `admins.db`).
- Aplikasi mengandalkan `ldap3` untuk format `pwdLastSet` dan error dari AD; pengujian terhadap DC nyata tetap wajib (lihat checklist di bawah).

## Build dari Source (untuk pengembang)

Prasyarat: Python 3.14 (`.venv` di repo) dengan dependensi di `requirements-dev.txt` (`flask`, `ldap3`, `bcrypt`, `gunicorn`, `cryptography`, `pytest`, `pyinstaller`). Dependensi runtime saja ada di `requirements.txt` dan dipakai oleh image Docker.

```powershell
# dari root repo
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m PyInstaller ADAdminTool.spec --noconfirm
```

- Spec: `ADAdminTool.spec` — **onefile**, `Analysis(['app/main.py'], pathex=['.'])`, `datas=[("app/templates", "app/templates"), ("app/static", "app/static")]`, hidden import `ldap3` (termasuk `ldap3.core.exceptions`, `ldap3.utils.conv`), nama `ADAdminTool`, `console=False` (windowed).
- Output: `dist\ADAdminTool.exe` (single-file). `build\` dan `dist\` tidak di-commit.
- **Varian console hanya untuk debug**: ubah sementara `console=True` di `ADAdminTool.spec` lalu build ulang untuk melihat traceback startup di terminal; jangan distribusikan varian console. EXE yang didistribusikan tetap `console=False`. Alternatif tanpa build: jalankan `.\.venv\Scripts\python.exe -m app.main` dari root repo (akan memakai `config.json`/`admins.db` di root repo).
- Tes: `.\.venv\Scripts\python.exe -m pytest -q`.

### Build & jalankan Docker dari source

```bash
# dari root repo (butuh secrets/ad_service.key untuk `up`)
docker compose build
docker compose config
docker compose up -d
```

`requirements.txt` sengaja hanya berisi dependensi runtime agar image ramping dan tidak membawa pytest/PyInstaller. Untuk menguji image tanpa Compose, lihat `Dockerfile` (entrypoint + Gunicorn 1 worker) dan `docker-compose.yml` (secret, volume, healthcheck).

## Checklist Acceptance Manual (bersama pemilik DC `10.2.7.2`)

Checklist berikut **dijalankan manual** bersama pemilik DC `10.2.7.2` menggunakan **user uji khusus** (bukan akun produksi). Jangan dijalankan otomatis oleh tool/CI.

- [ ] 1. Wizard first-run dari localhost (termasuk isi **Akun Layanan AD** yang valid); bind gagal harus ditolak. Setelah selesai, akses dari laptop kedua via `http://<ip>:8080` berhasil dan `ad_service.json` ada (password tidak plaintext).
- [ ] 2. Login lokal saja (tanpa diminta kredensial AD) → dashboard terbuka, status AD di topbar hijau (`AD: <service account>`), daftar Group tampil.
- [ ] 3. Pilih Group unit → cari user uji berdasarkan Nama dan NIP → reset password dengan checkbox **dicentang** → user uji login dan **diminta ganti password**. Jika akun uji sempat memakai *Password never expires*, pastikan aplikasi menonaktifkan flag tersebut dan menampilkan verifikasi berhasil.
- [ ] 4. Reset password user uji dengan checkbox **tidak dicentang** → user uji login dengan password baru **tanpa diminta ganti password** (password default langsung berlaku; jika gagal dengan akses ditolak, berikan extended right **Unexpire-Password** ke service account lalu uji ulang).
- [ ] 5. Disable user uji → login ditolak DC → enable kembali → login normal.
- [ ] 6. Idle sesuai `session_timeout_min` → seluruh sesi berakhir dan diminta login lokal ulang; setelah login, AD otomatis aktif kembali tanpa diminta kredensial AD.
- [ ] 7. Audit log menampilkan semua aksi di langkah 3–6 dengan `Admin Lokal` = admin yang login dan `User AD` = service account; tidak ada password di audit/config/HTML.
- [ ] 8. Settings → ganti Akun Layanan AD: bind salah ditolak dan kredensial lama tetap; bind benar tersimpan (audit detail `ad_service_account`, tanpa password). Hapus/pindahkan `ad_service.json` → login lokal diarahkan ke Settings untuk isi ulang.

### Checklist Docker / Ubuntu

- [ ] 1. `docker compose config` valid; `secrets/ad_service.key` ada dan tidak ikut git; `docker compose up -d --build` sukses; `docker compose ps` menunjukkan healthy dan `GET /healthz` = 200.
- [ ] 2. Instalasi baru: `/setup` bisa dibuka dari laptop lain selama belum terkonfigurasi (dengan `ADADMIN_SETUP_ALLOW_REMOTE=1`), bind service account gagal ditolak, bind valid menyimpan `data/config.json`, `data/admins.db`, `data/ad_service.json` (password tidak plaintext). Setelah selesai `/setup` = 403.
- [ ] 3. Migrasi Windows: `dist/admins.db` + `dist/config.json` disalin ke `data/`; login lokal berhasil, audit lama muncul, dan Settings meminta pengisian ulang Akun Layanan AD (karena `ad_service.json` DPAPI tidak kompatibel). Setelah diisi, dashboard dan operasi AD berjalan.
- [ ] 4. Login lokal → dashboard `AD: <service account>` hijau; `http_port` di Settings read-only 8080; ganti `ADADMIN_HTTP_PORT` di `.env` lalu `docker compose up -d` mengubah port publik tanpa mengubah config aplikasi.
- [ ] 5. Restart container (`docker compose restart`): data, admin, service account, dan audit tetap ada. Hapus/ubah `secrets/ad_service.key` → login lokal tetap bisa, Settings menampilkan error kunci dan meminta isi ulang setelah kunci benar.
- [ ] 6. LDAPS `full`: salin CA internal ke `certs/`, restart container, bind ke DC berhasil tanpa mode `none`. Tanpa CA yang benar, bind gagal dengan error sertifikat.
- [ ] 7. Backup `data/` + `secrets/` lalu restore ke folder baru: aplikasi kembali dengan admin, audit, dan service account yang sama (tanpa isi ulang).
