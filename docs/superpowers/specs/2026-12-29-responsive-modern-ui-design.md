# Desain UI Full-Screen, Responsif, Modern, dan Profesional

**Tanggal:** 2026-12-29
**Status:** Disetujui pengguna ("Oke lanjut")

## Intent & Why

Tampilan aplikasi saat ini dibatasi container `max-width: 900px`, topbar sederhana, panel aksi berada di bawah tabel, dan halaman standalone (login, login AD, setup, setup selesai) belum memiliki meta `viewport`. Pengguna menginginkan UI yang memanfaatkan seluruh layar, nyaman diakses dari PC maupun perangkat mobile, serta terlihat modern dan profesional.

## Goals

- Layout full-screen (tidak dibatasi 900px) dengan padding responsif.
- Nyaman digunakan di desktop dan mobile: navigasi, form, tabel user, audit log, dan panel aksi tetap jelas serta dapat disentuh.
- Tampilan modern-profesional: palet slate/navy + aksen biru, card rounded, shadow halus, badge/tombol/input konsisten, fokus keyboard terlihat.
- Semua halaman ikut diperbarui: dashboard, audit, settings, login lokal, login AD, setup, setup selesai.
- Perilaku dan kontrak fungsional tetap: ID elemen, struktur data API, logika reset/enable-disable, audit, dan backend tidak berubah.

## Non-Goals

- Tidak mengubah fitur, alur login, API, atau struktur database.
- Tidak menambah library/framework frontend eksternal atau build tool.
- Tidak mengubah nama kolom tabel user (`NIP`, `NAMA`, `Status`, `Must Change Password`) atau logika JS yang mengandalkan urutan sel.

## Constraints

- CSS/HTML/JS tetap di-bundle PyInstaller (`app/templates`, `app/static`).
- Test yang ada harus tetap lulus; tambah test untuk viewport meta, struktur layout full-screen/responsif, dan marker CSS/HTML penting.
- Tidak ada perubahan yang memerlukan koneksi DC nyata untuk verifikasi otomatis.

## Approaches

1. **Modern app shell dengan CSS murni (dipilih).** Perbarui `style.css`, tambahkan wrapper/kelas dan `viewport` meta di template; tetap satu stylesheet tanpa dependensi. Trade-off: perubahan CSS cukup besar, tetapi risiko fungsional rendah dan bundle tetap ringan.
2. **Framework CSS eksternal (mis. Tailwind/Bootstrap).** Lebih cepat untuk komponen, tetapi menambah aset/CDN yang tidak cocok dengan aplikasi portable offline dan memperbesar perubahan template.
3. **Redesign terbatas dashboard saja.** Lebih kecil, tetapi halaman login/setup/mobile tetap tidak konsisten dan masalah `viewport` tidak selesai.

## Design (Keputusan)

- **App shell:** topbar sticky gelap (slate/navy) dengan brand dan navigasi responsif; konten `<main>` full-width dengan padding clamp; background abu-abu lembut.
- **Dashboard:** grid desktop 2 kolom (`minmax(0, 1fr)` + panel aksi sticky ±340px); mobile satu kolom dan panel aksi tampil setelah tabel/di bawah. Tabel user berada dalam wrapper scroll; pada layar sempit baris tabel berubah menjadi kartu dengan label kolom via CSS `::before`, tanpa mengubah struktur 4 sel yang diakses JS.
- **Form & tombol:** input/tombol lebar penuh pada mobile, target sentuh memadai, radius dan fokus konsisten; tombol primer biru, aksi bahaya/sekunder jelas.
- **Badge:** `active` hijau, `disabled` merah, `must_change_pwd` kuning; tetap memakai kelas yang sudah ada.
- **Login / Login AD / Setup / Setup Selesai:** layout viewport penuh dengan latar gradasi halus dan kartu terpusat; setup memakai kartu lebih lebar dan grid 2 kolom di desktop.
- **Settings:** grid 2 kolom di desktop, 1 kolom di mobile.
- **Audit:** panel full-width dengan wrapper tabel responsif (scroll horizontal di layar sempit).
- **Viewport & aksesibilitas:** tambahkan `<meta name="viewport" content="width=device-width, initial-scale=1">` di semua template standalone; pertahankan label/role yang ada dan tambahkan `:focus-visible`.

## Verification

- Test baru memastikan viewport meta ada di semua halaman, dan marker CSS/HTML responsif/full-screen tersedia.
- `pytest -q`, `node --check app/static/app.js`, rebuild EXE, smoke test `GET /login → 200` dan aset statis baru termuat.
