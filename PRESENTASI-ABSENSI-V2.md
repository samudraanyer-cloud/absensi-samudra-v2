# Presentasi Absensi v2 — Samudra Fotokopi

> **Catatan bukti:** Dokumen ini dibuat dari analisis statik kode di workspace `/root/.hermes/cache/scratch/absensi-v2-audit` (tanpa menjalankan server/bot, tanpa koneksi DB produksi/internet). Klaim teknis diberi rujukan `file:line` atau nama fungsi. Jika belum bisa dipastikan dari kode, ditulis **"belum jelas dari kode"**.

## 1) Ringkasan untuk Owner

**Absensi v2** adalah sistem operasional untuk Samudra Fotokopi yang menggabungkan **absensi karyawan, bonus, kasbon, lembur, libur, penggajian, slip, laporan, dashboard web, panel admin, dan bridge cabang** dalam satu codebase Python. Aplikasi dijalankan dari `run.py` yang menginisialisasi DB, menyinkronkan admin channel, lalu menjalankan FastAPI (uvicorn), polling bot Telegram (aiogram), dan 3 background loop (`channel_rekap_loop`, `libur_rollover_loop`, `lembur_pengumuman_loop`) secara paralel (`run.py:103-167`).

**Yang paling penting untuk Budi:**
- **Absensi berbasis lokasi/IP toko**, bukan MAC/device binding. Endpoint `/api/absen` memverifikasi IP klien terhadap jaringan toko terdaftar (`api_server.py:26-87`, `database.py:959-986`, `database.py:1044-1158`).
- **Bot Telegram adalah antarmuka utama karyawan/admin**: menu karyawan, persetujuan, input manual, laporan, gaji, lembur, toko, sistem (`bot.py:283-305`, `bot.py:3573-3615`).
- **Dashboard web + Panel Admin** memberi kontrol browser: ringkasan, data karyawan, toko, lembur, kasbon, aturan bonus, file/DB/log/backup/diagnosa (`api_server.py:443-789`, `dashboard_web.py:412-980`, `panel_admin.py:573-1875`).
- **Multi-cabang memakai box/agen lokal** (`shop_agent.py`, `pemasangan-cabang.sh`) yang meneruskan absen ke server pusat; box cabang adalah jembatan, bukan tempat simpan data absen.

## 2) Apa Tujuan Aplikasi Ini

### Tujuan utama
1. **Mencatat kehadiran karyawan secara terkontrol** saat HP terhubung ke WiFi/jaringan toko yang dikenali, dengan jam masuk WIB dan pencegahan absen ganda per hari (`database.py:1044-1158`, `database.py:429-444`).
2. **Menghitung bonus kehadiran otomatis**: bonus datang pagi (OnTime) + bonus urutan terpagi/GerCep, dengan aturan berbeda Senin–Sabtu/Minggu (`database.py:228-296`, `database.py:304-402`, `database.py:555-623`).
3. **Mengelola kompensasi dan kewajiban karyawan**: saldo bonus, kasbon/cicilan, lembur tunai/saldo, penggajian, potongan kasbon, dan slip gaji PDF/amplop (`database.py:446-554`, `database.py:1175-1705`, `database.py:1540-1705`, `database.py:3348-3558`, `slip_pdf.py:32-187`).
4. **Memberi visibilitas operasional** ke admin/owner lewat Telegram, dashboard web, panel admin, laporan PDF, dan notifikasi channel (`bot.py`, `dashboard_web.py`, `panel_admin.py`, `laporan.py`).

### Masalah operasional yang dibantu
| Masalah | Solusi di kode | Bukti |
|---|---|---|
| Absen harus dari lokasi toko | Cek IP klien masuk rentang/IP toko; tolak jika tidak dikenali | `api_server.py:26-87`, `database.py:959-986` |
| Bonus pagi/terpagi rawan sengketa | Aturan cutoff & nominal di DB, peringkat dihitung ulang dari jam sebenarnya | `database.py:228-402`, `database.py:304-368` |
| Kasbon rumit saat gajian | Kasbon aktif/cicilan FIFO, potongan dihitung, payroll menyelesaikan status | `database.py:446-554`, `database.py:1572-1705` |
| Koreksi data sensitif | Absen manual, audit admin/role, konfirmasi frasa untuk aksi berisiko | `database.py:1624-1887`, `database.py:3559-3905`, `bot.py:3982-4372` |
| Operasi cabang jauh | Agen toko meneruskan absen + skrip pemasangan + pantau koneksi/Tailscale | `shop_agent.py:1-120`, `pemasangan-cabang.sh:1-516`, `bot.py:1900-2755` |

## 3) Siapa Saja Pengguna dan Apa yang Bisa Mereka Lakukan

### A. Karyawan (Telegram)
**Pintu masuk:** `/start`/menu utama `kb_main` (`bot.py:283-305`). Akses karyawan diverifikasi lewat `get_employee_by_tg` / `_get_emp_or_notify` (`database.py:403-410`, `bot.py:240-262`).

| Menu / kemampuan | Isi / fungsi | Bukti |
|---|---|---|
| 📍 Absen | Tombol absen per toko aktif (URL agen toko), tombol test koneksi, riwayat absen | `bot.py:703-860`, `bot.py:883-930` |
| 🎁 Bonus | Saldo, riwayat bonus, persetujuan gaji, riwayat gaji, bonus terbanyak, tentang bonus | `bot.py:931-1158` |
| 💸 Kasbon | Ajukan/lihat status kasbon (menu kasbon karyawan) | `bot.py:1354+` (handler `menu:kasbon`) |
| 🏖️ Libur | Set libur hari ini/besok/lainnya, riwayat, lihat siapa libur hari ini | `bot.py:1159-1353`, `database.py:3213-3305` |
| 🌙 Lembur | Status lembur hari ini/besok, saldo lembur, ubah libur jadi lembur sesuai aturan | `bot.py:7665-7800`, `database.py:1175-1540` |
| 👤 Profil | Ubah data/profil; ubah nama diajukan/langsung berlaku sesuai alur | `bot.py:1434+`, `database.py:2962-3087` |
| 🏆 Peringkat | Melihat peringkat (earliest/bonus dll.) | `bot.py:6123-6400`, `database.py:756-875` |
| 🛡️ Panel Admin | Muncul hanya jika `role == admin` | `bot.py:283-305` |

### B. Admin (Telegram)
**Pintu masuk:** tombol `🛡️ Panel Admin` → `cb_admin_home` (`bot.py:3573-3615`). Otorisasi admin: `_get_admin_or_notify` (`bot.py:252-262`).

| Menu admin (Panel Admin) | Fungsi utama | Bukti |
|---|---|---|
| 📊 Ringkasan | Ringkasan operasional/admin | `bot.py:3573-3615`, handler `admin:ringkasan` |
| ✅ Persetujuan | Persetujuan pendaftaran/nama/kasbon/gaji terkait antrean | `bot.py:516+`, `bot.py:3573-3615` |
| 📝 Input Manual | Input absen manual/koreksi, kasbon, lembur/libur operasional | `bot.py:7303-7600`, `bot.py:6841-7302` |
| 💸 Penggajian | Daftar slip/draft/pending/lunas, cetak, tandai lunas, hapus lunas | `bot.py:4575-5200` |
| 👥 Karyawan | Tambah/edit/nonaktifkan/aktifkan, histori, bonus/kasbon per karyawan | `bot.py:3725-4372` |
| 🏆 Peringkat | Peringkat GerCep/bonus | `bot.py:6123-6250` |
| 📈 Laporan | Laporan gaji/bonus/kasbon/absen/libur/lembur + PDF + laporan keuangan | `bot.py:6400-6675`, `laporan.py:1-640` |
| ⚙️ Aturan Bonus | Atur cutoff/nominal bonus | handler `admin:bonus_rules` |
| 🔗 Link Absen | Kelola toko/kode/agent URL/IP range | `bot.py:6704-6845` |
| 🔄⚙️ Sistem | Software/hardware, pusat/cabang/bridge, panduan, backup/diagnosa entry | `bot.py:1900-2755` |
| 🌐 Masuk Website | URL dashboard web | `bot.py:3590-3594` |

### C. Karyawan/Admin lewat Web
| Area web | Pengguna | Fungsi | Bukti |
|---|---|---|---|
| Dashboard `/dashboard` | Admin/token | Ringkasan, status karyawan hari ini, pintu cepat | `api_server.py:497-505`, `dashboard_web.py:412-572` |
| `/dashboard/karyawan` | Admin/token | Tambah/simpan/ganti gaji/nama/bonus | `api_server.py:503-766`, `dashboard_web.py:584-686` |
| `/dashboard/toko`, `/dashboard/lembur`, `/dashboard/kasbon`, `/dashboard/aturan` | Admin/token | Kelola toko, lembur, kasbon, aturan bonus | `api_server.py:509-789`, `dashboard_web.py:686-980` |
| Panel `/panel/*` | Admin/token panel | Berkas, DB, SQL read-only, menu bot, log, backup, diagnosa, pengaturan, restart layanan | `panel_admin.py:310-1875` |

### D. Sistem/Integrasi
| Aktor sistem | Peran | Bukti |
|---|---|---|
| Agen cabang (`shop_agent.py`) | Menerima request absen di LAN toko, baca MAC lokal, forward ke server pusat dengan header toko/klien | `shop_agent.py:1-120` |
| Webhook WA `/api/wa/libur` | Terima pesan WA libur, parse, catat/validasi | `api_server.py:382-414`, `wa_libur.py:1-117` |
| Loop background | Rekap channel harian, rollover libur, pengumuman/tanya lembur | `run.py:137-163`, `bot.py:8223-8682` |

## 4) Peta Fitur Utama

| Modul | Fungsi penting (contoh) | Input | Output | Dampak bisnis | Bukti |
|---|---|---|---|---|---|
| Absensi | `catat_absen_dari_lokasi_detail`, endpoint `/api/absen*` | `emp_id`, IP klien, toko, waktu WIB | HTML kartu sukses/tolak, row attendance, bonus | Kehadiran tercatat hanya dari lokasi sah | `database.py:1044-1158`, `api_server.py:26-381` |
| Bonus | `get_bonus_rules`, `aturan_hari`, `peringkat_terpagi`, `_hitung_ulang_peringkat`, `_catat_bonus` | jam absen, aturan cutoff, ledger | bonus awarded, saldo bonus, riwayat | Insentif datang pagi/cepat transparan | `database.py:228-402`, `database.py:3348-3558` |
| Kasbon | `kasbon_cicilan_aktif`, `potongan_kasbon_gajian`, kasbon web/bot | nominal, cicilan, status | kasbon aktif/lunas/potongan gaji | Kontrol pinjaman karyawan & potong gaji | `database.py:1540-1705`, `bot.py:6841-7302`, `api_server.py:530-613` |
| Gaji/Slip | `process_payroll_and_reset`, `_sync_gaji_slip_draft`, `buat_slip` | data karyawan, bonus, kasbon, lembur, periode | draft/pending/accepted payroll, PDF slip/amplop | Pembayaran gaji lebih rapi & terdokumentasi | `database.py:446-554`, `bot.py:4372-5200`, `slip_pdf.py:32-187` |
| Lembur | `init_lembur`, `catat_lembur`, `putusan_pembayaran_lembur`, `tutup_saldo_lembur` | tanggal, nominal, keputusan tunai/saldo | status lembur, saldo lembur, masuk gaji | Lembur tidak hilang dari pencatatan | `database.py:1175-1540`, `bot.py:7665-8250` |
| Libur | `catat_libur`, `hapus_libur`, `libur_pada`, rollover/pesan channel | emp, tanggal, status | catatan libur, pesan channel, status besok→hari ini | Koordinasi libur harian lebih jelas | `database.py:3200-3305`, `bot.py:1159-1353`, `bot.py:8410-8518` |
| Laporan | `ambil_laporan`, `ringkasan_keuangan`, `buat_pdf` | jenis, rentang, sortir | tabel Telegram/PDF, ringkasan keuangan | Owner dapat rekap cepat | `laporan.py:160-640`, `bot.py:6400-6675` |
| Dashboard/Panel | FastAPI routes, `dashboard_web.py`, `panel_admin.py` | token sesi, form | HTML dashboard, aksi data, backup/diagnosa | Admin bisa kerja dari browser | `api_server.py:443-789`, `dashboard_web.py:412-980`, `panel_admin.py:573-1875` |
| Multi-cabang | `shop_agent.py`, `pemasangan-cabang.sh`, tabel `shops` | kode toko, IP/LAN/Tailscale, agent URL | link absen cabang, forwarding, cek koneksi | Ekspansi toko tanpa ubah pola absen | `database.py:932-1065`, `shop_agent.py:1-120`, `pemasangan-cabang.sh:1-516` |

## 5) Fitur yang Menonjol / Kuat

1. **Aturan absensi cukup operasional nyata.** Bukan sekadar "klik absen": ada jendela jam, cutoff berbeda Minggu, deteksi lokasi IP toko, tolak duplikat, dan koreksi manual admin (`database.py:429-444`, `database.py:1044-1158`, `database.py:1624-1887`).
2. **Bonus tidak hanya saldo statis; dihitung ulang dari urutan jam.** `peringkat_terpagi` dan `_hitung_ulang_peringkat` membuat koreksi manual tetap mempengaruhi peringkat/bonus (`database.py:304-402`, `database.py:1044-1158`).
3. **Payroll mencoba menjaga konsistensi data.** Draft slip bisa disinkronkan saat gaji/bonus berubah (`_sync_gaji_slip_draft`, `_sync_slip_draft_web`), dan payroll reset bonus/kasbon settled (`database.py:446-554`, `bot.py:4372-4475`, `api_server.py:697-737`).
4. **Audit trail untuk aksi sensitif.** Ada `admin_audit`, `role_audit_log`, konfirmasi frasa nonaktifkan/ubah role, dan pencatatan absen manual/hapus gaji (`database.py:3559-3905`, `bot.py:3982-4372`, `bot.py:5000-5200`).
5. **Channel Telegram dipakai sebagai papan operasional.** Ada notifikasi absen, rekap harian, pengumuman libur/lembur, dan pembersihan backlog/idempotent marker (`bot.py:126-250`, `bot.py:8223-8682`).
6. **Pemisahan peran jelas walau sederhana.** Karyawan vs admin dibatasi di bot; dashboard/panel pakai token/sesi cookie (`bot.py:252-262`, `dashboard_web.py:23-41`, `panel_admin.py:164-340`).
7. **Mode cabang pragmatis.** Agen cabang kecil, forward HTTP ke pusat, dan skrip pemasangan step-by-step untuk box Armbian/Tailscale (`shop_agent.py:1-120`, `pemasangan-cabang.sh:1-516`).

## 6) Empat Alur Penggunaan Nyata

### Alur 1 — Karyawan absen pagi dari toko
1. Karyawan buka Telegram, pilih `📍 Absen` (`bot.py:703-760`). Bot menampilkan tombol per toko aktif yang punya `agent_url`.
2. HP membuka URL agen toko `/api/absen?emp_id=...` atau `/api/absen-toko?...` (`bot.py:720-760`, `shop_agent.py:59-120`).
3. Agen cabang membaca IP klien/MAC lokal lalu meneruskan ke server pusat dengan header `X-Shop-Agent/X-Shop-Client-IP/X-Shop-MAC` (`shop_agent.py:35-120`). Server pusat endpoint `/api/absen`/`/api/absen-toko` memvalidasi IP terhadap toko (`api_server.py:26-205`).
4. `db.catat_absen_dari_lokasi_detail` memeriksa karyawan aktif, duplikat hari ini, jendela jam, cutoff, bonus, lalu insert attendance+ledger (`database.py:1044-1158`).
5. Server mengembalikan kartu HTML sukses; jika bot client/channel aktif, notifikasi dikirim ke channel dan `channel_msg_id` disimpan (`api_server.py:70-87`, `database.py:1149-1174`).

### Alur 2 — Admin input koreksi/manual kasbon atau absen
1. Admin masuk `🛡️ Panel Admin` → `📝 Input Manual` (`bot.py:3573-3615`, `bot.py:7303-7600`).
2. Untuk absen manual: admin pilih karyawan/tanggal/jam/alasan. `catat_absen_manual` memvalidasi format, tidak masa depan, batas 31 hari, hitung bonus/terpagi ulang, tulis `admin_audit` (`database.py:1624-1887`, `bot.py:7303-7600`).
3. Untuk kasbon: admin input lewat bot/dashboard. Dashboard POST `/dashboard/kasbon/tambah|ubah|hapus` memanggil `db.tambah_kasbon`, `db.set_kasbon`, `db.hapus_kasbon` (`api_server.py:530-613`).
4. Efek bisnis: data koreksi/kasbon langsung mempengaruhi saldo, laporan, dan perhitungan gaji berikutnya.

### Alur 3 — Admin memproses gaji, karyawan menerima
1. Admin buka `💸 Penggajian` (`bot.py:4575-4860`). Bot menyinkronkan draft slip dengan data terbaru (`_sync_gaji_slip_draft`).
2. Admin dapat melihat estimasi, cetak slip/envelope PDF, kirim/menandai sesuai alur. PDF dibuat oleh `slip_pdf.py.buat_slip` (`bot.py:4750-4860`, `slip_pdf.py:32-187`).
3. Saat gaji diproses/diterima, fungsi payroll/terima gaji mengurus net salary, bonus reset, kasbon settled/cicilan, dan status payroll (`database.py:446-554`, handler `gaji:terima:*`, `slip2:tandai_ya:*` di `bot.py:1095-1138`, `bot.py:5000-5200`).
4. Karyawan melihat status di menu Bonus/Gaji dan riwayat; admin mendapat jejak/audit bila tindakan manual.

### Alur 4 — Pesan libur dari WhatsApp masuk ke sistem
1. WA agent/webhook mengirim POST ke `/api/wa/libur` dengan token bearer (`api_server.py:382-414`, token dari env `WA_AGENT_TOKEN` / `wa_libur.py:23-31`).
2. `wa_libur.proses_pesan` mendeteksi kata libur, parse tanggal ("besok", hari, tanggal eksplisit), mencocokkan nama karyawan (`wa_libur.py:33-117`, `database.py:3087-3305`).
3. Jika cocok satu karyawan dan tanggal jelas, sistem mencatat libur via `db.catat_libur`; jika tidak, disimpan sebagai `tidak_dikenali/bukan_libur/ditolak` di `wa_leave_messages` (`wa_libur.py:85-117`, `database.py:3087-3200`).
4. Dampak: admin dapat meninjau riwayat pesan WA; libur mempengaruhi tampilan status harian/rekap/aturan lembur.

## 7) Struktur Data / Informasi yang Dikelola

### Inventaris tabel (dari `CREATE TABLE` di `database.py`)
Ditemukan **21 pernyataan CREATE TABLE** dengan **20 nama tabel unik**; `pesan_channel` didefinisikan dua kali (migrasi/init) (`database.py:180`, `database.py:1888`).

| Tabel | Fungsi utama | Field kunci (ringkas) | Bukti |
|---|---|---|---|
| `employees` | Master karyawan/admin | `emp_id`, `full_name`, `telegram_id`, `role`, `salary_*`, `base_salary`, `bonus_balance`, `is_active` | `database.py:11` |
| `bonus_rules` | Aturan bonus/cutoff | `id=1`, `cutoff_time/wd/sun`, `early_bonus*`, `first/second/third_bonus` | `database.py:27` |
| `attendances` | Catatan absen harian | `emp_id`, `work_date`, `check_in_time`, `mac_address_used` (dipakai sebagai sumber/catatan), `is_early`, `is_first_arrival`, `bonus_awarded` | `database.py:39` |
| `bonus_ledger` | Mutasi bonus/saldo | `emp_id`, `entry_type`, `amount`, `balance_after`, `ref_date`, `payroll_id`, `notes` | `database.py:58` |
| `cash_advances` | Kasbon | `emp_id`, `amount`, `status`, `approved_at`, `settled_at`, `payroll_id`, `reason` | `database.py:74` |
| `leaves` | Libur | `emp_id`, `leave_date`, `leave_type`, `status` | `database.py:91` |
| `app_state` | State kecil/key-value | `kunci`, `nilai`, `updated_at` | `database.py:106` |
| `libur_channel` | Pesan channel libur | `id=1`, `channel_msg_id`, `tanggal` | `database.py:112` |
| `payrolls` | Slip/gaji | `emp_id`, `period_label`, `base_salary`, `total_bonus`, `total_kasbon`, `net_salary`, `accept_status`, `accepted_at` | `database.py:121` |
| `pesan_channel` | Log pesan channel untuk cleanup | `tanggal`, `jenis`, `msg_id` | `database.py:180`, `1888` |
| `shops` | Data toko/cabang | `shop_code`, `shop_name`, `agent_url`, `ip_ranges`, `is_active` | `database.py:932` |
| `lembur_rules` | Aturan lembur | `nominal`, `batas_ganti`, `jam_tanya` | `database.py:1180` |
| `lembur` | Data lembur | `emp_id`, `lembur_date`, `status`, `dibayar`, `nominal`, `isi_libur` | `database.py:1195` |
| `lembur_channel` | Pesan channel lembur | `id`, `channel_msg_id`, `tanggal` | `database.py:1220` |
| `kasbon_bayar` | Jejak pembayaran/cicilan kasbon | `kasbon_id`, `emp_id`, `payroll_id`, `tanggal`, `nominal`, `sisa_akhir` | `database.py:1555` |
| `registrations` | Pendaftaran akun Telegram | `telegram_id`, `submitted_name`, `emp_id`, `status`, `approved_by` | `database.py:2093` |
| `name_requests` | Riwayat permintaan ubah nama | `emp_id`, `old_name`, `new_name`, `status` | `database.py:2962` |
| `wa_leave_messages` | Log pesan WA libur | `wa_sender`, `sender_name`, `message`, `leave_date`, `emp_id`, `status` | `database.py:3087` |
| `role_audit_log` | Audit perubahan role | `target_emp_id`, `old_role`, `new_role`, `changed_by_emp_id`, `reason` | `database.py:3559` |
| `admin_audit` | Audit aksi admin | `ts`, `admin_emp_id`, `action`, `target_emp_id`, `reason`, `detail` | `database.py:3577` |

### Catatan struktur penting
- **Saldo bonus** disimpan di `employees.bonus_balance`, tetapi mutasi rinci ada di `bonus_ledger`; ada fungsi `_recalc_bonus/_catat_bonus` untuk sinkronisasi (`database.py:3348-3558`).
- **Kasbon punya dua lapisan**: `cash_advances` sebagai hutang utama dan `kasbon_bayar` untuk jejak potong/cicilan (`database.py:74`, `1555`, `1572-1705`).
- **State operasional channel** disimpan di `app_state`/tabel channel khusus, bukan di tabel absensi saja (`database.py:106-1220`, `bot.py:126-250`).

## 8) Arsitektur Sederhana

```text
[Karyawan Telegram] --polling--> [bot.py / aiogram]
                                    |           \
                                    |            +--> [database.py / SQLite absensi.db]
                                    |                         ^
[Admin Telegram] ----polling--------+                         |
                                                              |
[Browser Dashboard/Panel] --HTTP--> [api_server.py / FastAPI] +--> [dashboard_web.py / panel_admin.py]
                                            |
                                            +--> /api/absen*, /api/wa/libur, /dashboard*, /panel*

[HP Karyawan di WiFi Toko/Cabang] --HTTP--> [shop_agent.py di box cabang]
                                                    |
                                                    +--forward + header toko/IP/MAC--> [api_server.py pusat]

[WA agent] --POST token--> /api/wa/libur --> [wa_libur.py parser] --> [database.py]
```

### Komponen utama
| Komponen | Peran | Bukti |
|---|---|---|
| `run.py` | Entry point; init DB, sync admin channel, jalankan uvicorn+bot+loop | `run.py:103-167` |
| `database.py` | Schema, migrasi, aturan bisnis, query, audit, payroll, bonus, kasbon, lembur, libur | `database.py:1-3905` |
| `bot.py` | UI Telegram karyawan/admin, callback/FSM, notifikasi, rekap, laporan | `bot.py:1-8681` |
| `api_server.py` | Endpoint absensi, WA webhook, login/dashboard, panel mount | `api_server.py:1-789` |
| `dashboard_web.py` | UI web dashboard admin (HTML render) | `dashboard_web.py:1-980` |
| `panel_admin.py` | Panel admin teknis: file/DB/log/backup/diagnosa/restart | `panel_admin.py:1-1875` |
| `shop_agent.py` | Agen LAN toko/cabang; forward ke pusat | `shop_agent.py:1-120` |
| `pemasangan-cabang.sh` | Instalasi/idempoten box cabang Armbian+Tailscale+shop-agent | `pemasangan-cabang.sh:1-516` |
| `laporan.py` / `slip_pdf.py` | PDF laporan dan slip/amplop gaji | `laporan.py:1-640`, `slip_pdf.py:1-187` |

### Catatan arsitektur/multi-cabang
- **Server pusat** menyimpan SQLite dan logika bisnis; box cabang tidak menyimpan data absen, hanya jembatan (`shop_agent.py` docstring, `pemasangan-cabang.sh:20-24`).
- **Verifikasi lokasi utama = IP/range toko** (`ip_di_lokasi`, `cari_toko_dari_ip`). MAC tetap dibaca agen (`mac_dari_ip`) dan diteruskan sebagai header, tetapi alur absensi utama di server memutuskan sah/tidak dari IP/jaringan toko (`shop_agent.py:35-58`, `api_server.py:26-205`, `database.py:959-986`).
- **Panel Admin bisa jalan standalone port 8010** (`panel_admin.py:1898-1912`) dan juga dimount ke app utama saat env sesuai (`api_server.py:96-132`, `api_server.py:491-505`).

## 9) Temuan Penting

### Kekuatan
- **Cakupan operasional end-to-end**: absen → bonus → kasbon/lembur/libur → gaji → slip → laporan → audit.
- **Jejak audit ada** untuk role/admin action/absen manual/koreksi penting (`admin_audit`, `role_audit_log`).
- **Desain pragmatis untuk UMKM multi-toko**: agen cabang sederhana + Tailscale/LAN.
- **Idempotensi/pembersihan channel**: marker rekap harian, backlog cleanup, dedupe/hapus pesan channel (`bot.py:8435-8682`).

### Risiko / kelemahan yang terlihat
1. **Monolit file sangat besar**: `bot.py` 8681 baris, `database.py` 3905 baris. Risiko regresi dan sulit onboarding tinggi (`wc -l`).
2. **Logika kritis tersebar di beberapa layer**: validasi/perhitungan ada di bot, api_server, dashboard_web, dan database. Contoh sinkron slip draft ada di bot dan web (`bot.py:4372-4475`, `api_server.py:697-737`).
3. **Keamanan bergantung konfigurasi env/token**. Token admin/panel/WA diambil dari env; jika env lemah, permukaan risiko naik. Isi secret tidak dibaca, tapi desainnya token-based (`api_server.py:382-414`, `dashboard_web.py:23-41`, `panel_admin.py:164-340`).
4. **SQL/raw HTML banyak ditulis manual**. Fleksibel, tapi rawan bug escaping/maintenance; panel bahkan punya SQL editor read-only dengan guard (`dashboard_web.py`, `panel_admin.py:849-930`).
5. **Tidak ada berkas test otomatis sama sekali di proyek** (hasil cek `ls` root: tidak ada `pytest.ini` / `test_*.py` / folder test). Semua verifikasi tampak dilakukan manual. Ini risiko regresi nyata karena tidak ada jaring pengaman saat mengubah logika bonus/gaji/absen.

### Bagian yang tampak sensitif
- **Payroll & kasbon settlement**: menyentuh saldo, potongan, status lunas (`database.py:446-554`, `bot.py:4575-5200`).
- **Absen manual/koreksi**: bisa mengubah bonus/peringkat/audit (`database.py:1624-1887`).
- **Role/admin management & nonaktifkan karyawan**: ada proteksi admin terakhir dan frasa konfirmasi (`database.py:3559-3905`).
- **Webhook WA libur**: endpoint eksternal dengan token; salah parsing bisa salah catat libur (`api_server.py:382-414`, `wa_libur.py:85-117`).

### Bagian yang mungkin membingungkan pengguna
- **Istilah bonus/OnTime/GerCep/peringkat** bisa membingungkan tanpa penjelasan; bot sudah punya "Tentang Bonus" tapi tetap konsep padat (`bot.py:931-1010`).
- **Draft/pending/lunas gaji** memiliki konsekuensi berbeda (sinkron draft vs beku saat pending/lunas) (`bot.py:4372-4475`).
- **Absen "dari lokasi" vs agen membaca MAC**: secara teknis agen baca MAC, tetapi keputusan sah/tidak di server pusat berbasis IP toko; ini bisa rancu saat troubleshooting (`shop_agent.py:35-58`, `api_server.py:26-205`).

## 10) Lampiran: daftar lengkap menu & tabel

> Lampiran ini dibuat dari hasil grep statik (`grep -nE`, parsing dekorator bot/route/tabel). Jika pemetaan belum pasti, ditulis `belum jelas`.

### A. Menu karyawan (bot Telegram, `kb_main`)

| Tombol (persis kode) | callback_data | Handler | Baris handler |
|---|---|---|---:|
| 📍 Absen | `menu:absen` | `cb_menu_absen` | 704 |
| 🎁 Bonus | `menu:bonus` | `cb_menu_bonus` | 932 |
| 💸 Kasbon | `menu:kasbon` | `cb_menu_kasbon` | 1355 |
| 🏖️ Libur | `menu:libur` | `cb_menu_libur` | 1160 |
| 🌙 Lembur | `menu:lembur` | `cb_menu_lembur` | 7665 |
| 👤 Profil | `menu:ubah_data` | `cb_menu_ubah_data` | 1435 |
| 🏆 Peringkat | `admin:ranking` | `cb_admin_ranking` | 6124 |

Catatan: `🛡️ Panel Admin` (`admin:home`, `cb_admin_home:3574`) muncul kondisional hanya jika `emp.role == admin` (`bot.py:283-305`).

### B. Menu/callback bot (semua `@router.callback_query`)

Total handler callback: **180** (dari `grep -nE "@router.callback_query" bot.py`).

#### Kelompok `admin` (59)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `admin:keuangan` | `cb_admin_keuangan` | 1750 | 1751 |
| `admin:sistem` | `cb_admin_sistem` | 1957 | 1958 |
| `admin:home` | `cb_admin_home` | 3573 | 3574 |
| `admin:ringkasan` | `cb_admin_ringkasan` | 3620 | 3621 |
| `admin:karyawan` | `cb_admin_karyawan` | 3643 | 3644 |
| `admin:nonaktif_list` | `cb_admin_nonaktif_list` | 3673 | 3674 |
| `admin:aktifkan_emp:*` | `cb_aktifkan_emp` | 3695 | 3696 |
| `admin:emp_baru` | `cb_emp_baru` | 3706 | 3707 |
| `admin:emp:*` | `cb_admin_emp_detail` | 3792 | 3793 |
| `admin:kasbon_emp:*` | `cb_kasbon_emp` | 3904 | 3905 |
| `admin:edit_data:*` | `cb_edit_data` | 3912 | 3913 |
| `admin:peran_opsi:*` | `cb_peran_opsi` | 3988 | 3989 |
| `admin:nonaktif_mulai:*` | `cb_nonaktif_mulai` | 4125 | 4126 |
| `admin:persetujuan` | `cb_admin_persetujuan` | 4259 | 4260 |
| `admin:reg_list` | `cb_admin_reg_list` | 4267 | 4268 |
| `admin:slip_list` | `cb_slip_list` | 4575 | 4576 |
| `admin:ubah_gaji:*` | `cb_admin_ubah_gaji` | 5163 | 5164 |
| `admin:emp_bonus:*` | `cb_emp_bonus` | 5269 | 5270 |
| `admin:hist_absen_all` | `cb_hist_absen_all` | 5656 | 5657 |
| `admin:hist_absen:*` | `cb_hist_absen` | 5669 | 5670 |
| `admin:hist_libur:*` | `cb_hist_libur` | 5690 | 5691 |
| `admin:hist_gaji:*` | `cb_hist_gaji` | 5705 | 5706 |
| `admin:ranking` | `cb_admin_ranking` | 6123 | 6124 |
| `admin:libur` | `cb_admin_libur` | 6233 | 6234 |
| `admin:libur_baru` | `cb_libur_baru` | 6241 | 6242 |
| `admin:libur_emp:*` | `cb_libur_pilih_emp` | 6267 | 6268 |
| `admin:libur_tgl:*` | `cb_libur_tgl_cepat` | 6318 | 6319 |
| `admin:libur_hapus:*` | `cb_libur_hapus` | 6351 | 6352 |
| `admin:libur_riwayat` | `cb_libur_riwayat_admin` | 6361 | 6362 |
| `admin:laporan` | `cb_admin_laporan` | 6578 | 6579 |
| `admin:pengeluaran` | `cb_admin_pengeluaran_alias` | 6588 | 6589 |
| `admin:name_list` | `cb_admin_name_list` | 6652 | 6653 |
| `admin:toko` | `cb_admin_toko` | 6703 | 6704 |
| `admin:ingat:*` | `cb_ingat_gaji` | 6812 | 6813 |
| `admin:kasbon` | `cb_admin_kasbon` | 6840 | 6841 |
| `admin:kasbon_baru` | `cb_kasbon_baru` | 6866 | 6867 |
| `admin:kasbon_riwayat` | `cb_kasbon_riwayat_admin` | 6963 | 6964 |
| `admin:input_manual` | `cb_input_manual` | 7302 | 7303 |
| `admin:absen_manual` | `cb_absen_manual` | 7310 | 7311 |
| `admin:absen_manual_baru` | `cb_absen_manual_baru` | 7318 | 7319 |
| `admin:absen_manual_emp:*` | `cb_absen_manual_emp` | 7348 | 7349 |
| `admin:am_tgl:manual` | `cb_am_tgl_manual` | 7385 | 7386 |
| `admin:am_tgl:*` | `cb_am_tgl` | 7413 | 7414 |
| `admin:am_jam:*` | `cb_am_jam` | 7462 | 7463 |
| `admin:am_skip_alasan` | `cb_am_skip_alasan` | 7513 | 7514 |
| `admin:absen_manual_hari` | `cb_absen_manual_hari` | 7586 | 7587 |
| `admin:am_edit:*` | `cb_am_edit` | 7593 | 7594 |
| `admin:am_hapus:*` | `cb_am_hapus` | 7610 | 7611 |
| `admin:lembur` | `cb_admin_lembur` | 7936 | 7937 |
| `admin:lembur_baru` | `cb_lembur_admin_baru` | 7944 | 7945 |
| `admin:lembur_pilih:*` | `cb_lembur_admin_pilih` | 7982 | 7983 |
| `admin:lembur_simpan` | `cb_lembur_admin_simpan` | 7997 | 7998 |
| `admin:lembur_putuskan` | `cb_lembur_putuskan` | 8070 | 8071 |
| `admin:lembur_putuskan:*` | `cb_lembur_putuskan_satu` | 8077 | 8078 |
| `admin:lembur_saldo` | `cb_lembur_saldo` | 8115 | 8116 |
| `admin:lembur_aturan` | `cb_lembur_aturan` | 8141 | 8142 |
| `admin:lembur_nominal` | `cb_lembur_nominal` | 8161 | 8162 |
| `admin:lembur_batas` | `cb_lembur_batas` | 8191 | 8192 |
| `admin:bonus_rules` | `cb_admin_bonus_rules` | 8321 | 8322 |

#### Kelompok `sys` (29)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `sys:tentang` | `cb_sys_tentang` | 2102 | 2103 |
| `sys:software` | `cb_sys_software` | 2152 | 2153 |
| `sys:hardware` | `cb_sys_hardware` | 2233 | 2234 |
| `sys:pusat` | `cb_sys_pusat` | 2247 | 2248 |
| `sys:panduan:pusat` | `cb_panduan_pusat_1` | 2497 | 2498 |
| `sys:panduan:pusat2` | `cb_panduan_pusat_2` | 2509 | 2510 |
| `sys:panduan:pusat3` | `cb_panduan_pusat_3` | 2519 | 2520 |
| `sys:panduan:pusat4` | `cb_panduan_pusat_4` | 2529 | 2530 |
| `sys:panduan:pusat5` | `cb_panduan_pusat_5` | 2539 | 2540 |
| `sys:bantuan` | `cb_sys_bantuan` | 2548 | 2549 |
| `sys:panduan:2` | `cb_panduan_2` | 2563 | 2564 |
| `sys:panduan:4` | `cb_panduan_4` | 2576 | 2577 |
| `sys:panduan:skrip` | `cb_panduan_skrip` | 2589 | 2590 |
| `sys:panduan:3` | `cb_panduan_3` | 2608 | 2609 |
| `sys:bantuan` | `cb_sys_bantuan` | 2621 | 2622 |
| `sys:kelola` | `cb_sys_kelola` | 2673 | 2674 |
| `sys:cabang` | `cb_sys_cabang` | 2699 | 2700 |
| `sys:cab:*` | `cb_cab_pantau` | 2912 | 2913 |
| `sys:srv_tambah` | `cb_srv_tambah` | 2943 | 2944 |
| `sys:srv_hapus` | `cb_srv_hapus` | 3020 | 3021 |
| `sys:srv_hapus_ok:*` | `cb_srv_hapus_ok` | 3037 | 3038 |
| `sys:backup` | `cb_backup` | 3405 | 3406 |
| `sys:backup_ok` | `cb_backup_jalan` | 3412 | 3413 |
| `sys:backup_riwayat` | `cb_backup_riwayat` | 3462 | 3463 |
| `sys:status_server` | `cb_status_server` | 3495 | 3496 |
| `sys:refresh` | `cb_sys_refresh` | 3507 | 3508 |
| `sys:restart` | `cb_sys_restart` | 3523 | 3524 |
| `sys:restart_batal` | `cb_sys_restart_batal` | 3547 | 3548 |
| `sys:restart_ok` | `cb_sys_restart_ok` | 3553 | 3554 |

#### Kelompok `toko` (2)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `toko:tambah` | `cb_toko_tambah` | 6710 | 6711 |
| `toko:edit:*` | `cb_toko_edit` | 6750 | 6751 |

#### Kelompok `gaji` (7)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `gaji:lihat` | `cb_gaji_lihat` | 1054 | 1055 |
| `gaji:terima:*` | `cb_gaji_terima` | 1095 | 1096 |
| `gaji:riwayat` | `cb_gaji_riwayat` | 1138 | 1139 |
| `gaji:riwayat_admin` | `cb_riwayat_gaji_admin` | 5006 | 5007 |
| `gaji:hapus_list` | `cb_hapus_gaji_list` | 5039 | 5040 |
| `gaji:hapus:*` | `cb_hapus_gaji_konfirm` | 5074 | 5075 |
| `gaji:hapus_ya:*` | `cb_hapus_gaji_ya` | 5109 | 5110 |

#### Kelompok `slip2` (13)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `slip2:segarkan` | `cb_slip_segarkan` | 4551 | 4552 |
| `slip2:estimasi_pilih` | `cb_estimasi_pilih` | 4625 | 4626 |
| `slip2:est:*` | `cb_estimasi` | 4649 | 4650 |
| `slip2:est2:*` | `cb_estimasi_slip` | 4704 | 4705 |
| `slip2:buka:*` | `cb_slip_buka` | 4750 | 4751 |
| `slip2:cetak:*` | `cb_slip_cetak` | 4763 | 4764 |
| `slip2:potong:*` | `cb_slip_potong` | 4804 | 4805 |
| `slip2:set:*` | `cb_slip_set` | 4845 | 4846 |
| `slip2:nom:*` | `cb_slip_nom` | 4859 | 4860 |
| `slip2:serah:*` | `cb_slip_serah` | 4908 | 4909 |
| `slip2:batal:*` | `cb_slip_batal` | 4957 | 4958 |
| `slip2:tandai:*` | `cb_slip_tandai` | 4971 | 4972 |
| `slip2:tandai_ya:*` | `cb_slip_tandai_ya` | 5124 | 5125 |

#### Kelompok `lembur` (8)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `lembur:klik:*` | `cb_lembur_klik` | 7703 | 7704 |
| `lembur:batal` | `cb_lembur_batal` | 7746 | 7747 |
| `lembur:ya:*` | `cb_lembur_ya` | 7754 | 7755 |
| `lembur:ganti` | `cb_lembur_ganti` | 7794 | 7795 |
| `lembur:ganti_ya:*` | `cb_lembur_ganti_ya` | 7831 | 7832 |
| `lembur:riwayat` | `cb_lembur_riwayat` | 7858 | 7859 |
| `lembur:hari_ini_siapa` | `cb_lembur_siapa` | 7879 | 7880 |
| `lembur:bayar:*` | `cb_lembur_bayar` | 8084 | 8085 |

#### Kelompok `libur` (6)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `libur:klik` | `cb_libur_klik` | 1202 | 1203 |
| `libur:set:*` | `cb_libur_set` | 1218 | 1219 |
| `libur:batal` | `cb_libur_batal` | 1267 | 1268 |
| `libur:ya:*` | `cb_libur_ya` | 1275 | 1276 |
| `libur:riwayat` | `cb_libur_riwayat` | 1306 | 1307 |
| `libur:hari_ini_siapa` | `cb_libur_siapa` | 1334 | 1335 |

#### Kelompok `absen` (2)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `absen:sekarang` | `cb_absen_sekarang` | 862 | 863 |
| `absen:riwayat` | `cb_absen_riwayat` | 883 | 884 |

#### Kelompok `kasbon` (10)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `kasbon:nilai` | `cb_kasbon_nilai` | 1382 | 1383 |
| `kasbon:riwayat` | `cb_kasbon_riwayat` | 1405 | 1406 |
| `kasbon:in:*` | `cb_kasbon_pilih_emp` | 6886 | 6887 |
| `kasbon:skip_reason` | `cb_kasbon_skip_reason` | 6944 | 6945 |
| `kasbon:rw:*` | `cb_kasbon_detail` | 7042 | 7043 |
| `kasbon:edit_nominal:*` | `cb_kasbon_edit_nominal` | 7050 | 7051 |
| `kasbon:edit_reason:*` | `cb_kasbon_edit_reason` | 7088 | 7089 |
| `kasbon:skip_edit_reason` | `cb_kasbon_skip_edit_reason` | 7129 | 7130 |
| `kasbon:hapus:*` | `cb_kasbon_konfirmasi_hapus` | 7144 | 7145 |
| `kasbon:hapus_ya:*` | `cb_kasbon_hapus_ya` | 7170 | 7171 |

#### Kelompok `bonus` (12)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `bonus:tentang` | `cb_tentang_bonus` | 993 | 994 |
| `bonus:lihat` | `cb_bonus_lihat` | 1009 | 1010 |
| `bonus:riwayat` | `cb_bonus_riwayat` | 1023 | 1024 |
| `bonus:riwayat:*` | `cb_bonus_riwayat_emp` | 5277 | 5278 |
| `bonus:rw:*` | `cb_bonus_detail` | 5329 | 5330 |
| `bonus:edit_nominal:*` | `cb_bonus_edit_nominal` | 5355 | 5356 |
| `bonus:edit_note:*` | `cb_bonus_edit_note` | 5398 | 5399 |
| `bonus:skip_edit_note` | `cb_bonus_skip_edit_note` | 5435 | 5436 |
| `bonus:hapus:*` | `cb_bonus_konfirmasi_hapus` | 5451 | 5452 |
| `bonus:hapus_ya:*` | `cb_bonus_hapus_ya` | 5477 | 5478 |
| `bonus:tambah:*` | `cb_bonus_mulai` | 5495 | 5497 |
| `bonus:skip_note` | `cb_bonus_skip_note` | 5593 | 5594 |

#### Kelompok `reg` (4)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `reg:start` | `cb_reg_start` | 598 | 599 |
| `reg:link:*` | `cb_reg_link` | 4274 | 4275 |
| `reg:setid:*` | `cb_reg_setid` | 4307 | 4308 |
| `reg:rej:*` | `cb_reg_reject` | 4358 | 4359 |

#### Kelompok `name` (2)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `name:acc:*` | `cb_name_approve` | 6659 | 6660 |
| `name:rej:*` | `cb_name_reject` | 6669 | 6670 |

#### Kelompok `rules` (1)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `rules:*` | `cb_rules_pilih` | 8328 | 8329 |

#### Kelompok `rank` (4)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `rank:bm:*` | `cb_rank_bonus_bulan` | 5896 | 5897 |
| `rank:p:*` | `cb_rank_periode` | 6138 | 6139 |
| `rank:t:*` | `cb_rank_tanggal` | 6148 | 6149 |
| `rank:*` | `cb_rank_show` | 6163 | 6164 |

#### Kelompok `lap` (2)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `lap:jenis:*` | `cb_lap_jenis` | 6598 | 6599 |
| `lap:pdf` | `cb_lap_pdf` | 6608 | 6609 |

#### Kelompok `keu` (4)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `keu:prev,keu:next` | `cb_keu_geser_bulan` | 1759 | 1760 |
| `keu:mode:*` | `cb_keu_mode` | 1770 | 1771 |
| `keu:custom` | `cb_keu_custom` | 1801 | 1802 |
| `keu:pdf` | `cb_keu_pdf` | 1854 | 1855 |

#### Kelompok `menu` (6)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `menu:absen` | `cb_menu_absen` | 703 | 704 |
| `menu:bonus` | `cb_menu_bonus` | 931 | 932 |
| `menu:libur` | `cb_menu_libur` | 1159 | 1160 |
| `menu:kasbon` | `cb_menu_kasbon` | 1354 | 1355 |
| `menu:ubah_data` | `cb_menu_ubah_data` | 1434 | 1435 |
| `menu:lembur` | `cb_menu_lembur` | 7664 | 7665 |

#### Kelompok `ubah` (1)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `ubah:nama` | `cb_ubah_nama` | 1458 | 1459 |

#### Kelompok `setuju` (2)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `setuju:muat` | `cb_setuju_muat` | 516 | 517 |
| `setuju:gaji:*` | `cb_setuju_gaji` | 523 | 524 |

#### Kelompok `input` (1)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `input:batal` | `cb_input_batal` | 576 | 577 |

#### Kelompok `back` (2)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `back:home` | `cb_back_home` | 582 | 583 |
| `back:*` | `cb_generic_back` | 8630 | 8631 |

#### Kelompok `noop` (1)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `noop` | `cb_noop` | 5001 | 5002 |

#### Kelompok `lainnya` (2)

| callback_data / pola | Handler | Baris decorator | Baris handler |
|---|---|---:|---:|
| `roleopt:*` | `cb_role_option_pilih` | 4024 | 4025 |
| `saltype:*` | `cb_sal_type` | 5185 | 5186 |

### C. Route web

#### C1. `api_server.py` (`@app.get/@app.post`, 26 route)

| Method | Path | Fungsi | Baris |
|---|---|---|---:|
| GET | `/api/absen` | `endpoint_absen` | 26 |
| GET | `/api/absen-toko` | `endpoint_absen_toko` | 133 |
| GET | `/api/absen-tes` | `endpoint_absen_tes` | 205 |
| GET | `/api/absen-lokasi` | `endpoint_absen_lokasi` | 314 |
| POST | `/api/wa/libur` | `endpoint_wa_libur` | 382 |
| GET | `/api/status` | `api_status` | 415 |
| GET | `/dashboard/masuk` | `web_login_form` | 443 |
| POST | `/dashboard/masuk` | `web_login_proses` | 449 |
| GET | `/dashboard/keluar` | `web_logout` | 476 |
| GET | `/panel` | `panel_ke_dashboard` | 491 |
| GET | `/dashboard` | `web_ringkasan` | 497 |
| GET | `/dashboard/karyawan` | `web_karyawan` | 503 |
| GET | `/dashboard/lembur` | `web_lembur` | 509 |
| GET | `/dashboard/kasbon` | `web_kasbon` | 515 |
| POST | `/dashboard/kasbon/tambah` | `web_kasbon_tambah` | 530 |
| POST | `/dashboard/karyawan/bonus` | `web_karyawan_bonus` | 547 |
| POST | `/dashboard/kasbon/ubah` | `web_kasbon_ubah` | 581 |
| POST | `/dashboard/kasbon/hapus` | `web_kasbon_hapus` | 605 |
| GET | `/dashboard/toko` | `web_toko` | 614 |
| GET | `/dashboard/aturan` | `web_aturan` | 620 |
| POST | `/dashboard/karyawan/tambah` | `web_karyawan_tambah` | 635 |
| POST | `/dashboard/karyawan/simpan` | `web_karyawan_simpan` | 697 |
| POST | `/dashboard/karyawan/nama` | `web_karyawan_nama` | 739 |
| POST | `/dashboard/karyawan/gaji` | `web_karyawan_gaji` | 751 |
| POST | `/dashboard/toko/simpan` | `web_toko_simpan` | 767 |
| POST | `/dashboard/aturan/simpan` | `web_aturan_simpan` | 777 |

#### C2. `panel_admin.py` (62 deklarasi raw, 34 route unik karena banyak route didaftarkan ganda `@app` dan `@router`)

| Method | Path | Fungsi | Baris deklarasi |
|---|---|---|---|
| GET | `/panel/masuk` | `masuk_get` | 310 |
| GET | `/masuk` | `masuk_get` | 311 |
| POST | `/panel/masuk` | `masuk_post` | 319 |
| POST | `/masuk` | `masuk_post` | 320 |
| GET | `/panel/keluar` | `keluar` | 338 |
| GET | `/keluar` | `keluar` | 339 |
| GET | `/` | `ringkasan` | 573 |
| GET | `/` | `ringkasan` | 574 |
| GET | `/berkas` | `berkas` | 643 |
| GET | `/berkas` | `berkas` | 644 |
| GET | `/berkas/lihat` | `berkas_lihat` | 693 |
| GET | `/berkas/lihat` | `berkas_lihat` | 694 |
| POST | `/berkas/simpan` | `berkas_simpan` | 733 |
| POST | `/berkas/simpan` | `berkas_simpan` | 734 |
| GET | `/berkas/unduh` | `berkas_unduh` | 764 |
| GET | `/berkas/unduh` | `berkas_unduh` | 765 |
| GET | `/db` | `db_index` | 776 |
| GET | `/db` | `db_index` | 777 |
| GET | `/db/tabel/{tabel}` | `db_tabel` | 808 |
| GET | `/db/tabel/{tabel}` | `db_tabel` | 809 |
| POST | `/db/sql` | `db_sql` | 849 |
| POST | `/db/sql` | `db_sql` | 850 |
| GET | `/karyawan` | `karyawan` | 931 |
| GET | `/karyawan` | `karyawan` | 932 |
| GET | `/absen` | `absen` | 975 |
| GET | `/absen` | `absen` | 976 |
| GET | `/gaji` | `gaji` | 1029 |
| GET | `/gaji` | `gaji` | 1030 |
| GET | `/bonus` | `bonus` | 1080 |
| GET | `/bonus` | `bonus` | 1081 |
| GET | `/kasbon` | `kasbon` | 1142 |
| GET | `/kasbon` | `kasbon` | 1143 |
| GET | `/libur` | `libur` | 1185 |
| GET | `/libur` | `libur` | 1186 |
| GET | `/peringkat` | `peringkat` | 1222 |
| GET | `/peringkat` | `peringkat` | 1223 |
| GET | `/menu` | `menu_get` | 1293 |
| GET | `/menu` | `menu_get` | 1294 |
| POST | `/menu/simpan` | `menu_simpan` | 1330 |
| POST | `/menu/simpan` | `menu_simpan` | 1331 |
| GET | `/log` | `log_page` | 1388 |
| GET | `/log` | `log_page` | 1389 |
| GET | `/backup` | `backup_page` | 1463 |
| GET | `/backup` | `backup_page` | 1464 |
| POST | `/backup/buat` | `backup_buat` | 1526 |
| POST | `/backup/buat` | `backup_buat` | 1527 |
| POST | `/backup/jadwal` | `backup_jadwal` | 1539 |
| POST | `/backup/jadwal` | `backup_jadwal` | 1540 |
| POST | `/backup/cron` | `backup_cron` | 1564 |
| POST | `/backup/cron` | `backup_cron` | 1565 |
| GET | `/backup/unduh/{nama}` | `backup_unduh` | 1578 |
| GET | `/backup/unduh/{nama}` | `backup_unduh` | 1579 |
| POST | `/backup/pulihkan` | `backup_pulihkan` | 1591 |
| POST | `/backup/pulihkan` | `backup_pulihkan` | 1592 |
| GET | `/diagnosa` | `diagnosa` | 1637 |
| GET | `/diagnosa` | `diagnosa` | 1638 |
| GET | `/diagnosa/laporan` | `laporan` | 1662 |
| GET | `/diagnosa/laporan` | `laporan` | 1663 |
| GET | `/pengaturan` | `pengaturan` | 1779 |
| GET | `/pengaturan` | `pengaturan` | 1780 |
| POST | `/layanan/restart` | `layanan_restart` | 1874 |
| POST | `/layanan/restart` | `layanan_restart` | 1875 |

### D. Daftar 20 tabel unik + jumlah kolom

| Tabel | Baris CREATE TABLE | Jumlah kolom | Kolom (grep parse) |
|---|---:|---:|---|
| `employees` | 11 | 11 | `emp_id`, `full_name`, `telegram_id`, `role`, `salary_type`, `salary_schedule`, `base_salary`, `bonus_balance`, `is_active`, `created_at`, `updated_at` |
| `bonus_rules` | 27 | 9 | `id`, `cutoff_time`, `early_bonus`, `first_bonus`, `window_start_wd`, `window_end_wd`, `window_start_sun`, `window_end_sun`, `updated_at` |
| `attendances` | 39 | 11 | `id`, `emp_id`, `work_date`, `check_in_time`, `mac_address_used`, `is_early`, `is_first_arrival`, `bonus_awarded`, `channel_msg_id`, `channel_deleted`, `created_at` |
| `bonus_ledger` | 58 | 9 | `id`, `emp_id`, `entry_type`, `amount`, `balance_after`, `ref_date`, `payroll_id`, `notes`, `created_at` |
| `cash_advances` | 74 | 10 | `id`, `emp_id`, `amount`, `reason`, `status`, `approved_by`, `approved_at`, `settled_at`, `payroll_id`, `created_at` |
| `leaves` | 91 | 5 | `id`, `emp_id`, `leave_date`, `leave_type`, `created_at` |
| `app_state` | 106 | 3 | `kunci`, `nilai`, `updated_at` |
| `libur_channel` | 112 | 6 | `id`, `emp_id`, `leave_date`, `status`, `channel_msg_id`, `updated_at` |
| `payrolls` | 121 | 11 | `id`, `emp_id`, `period_label`, `salary_type`, `base_salary`, `total_bonus`, `total_kasbon`, `net_salary`, `print_format`, `paid_by`, `paid_at` |
| `pesan_channel` | 180 | 5 | `id`, `tanggal`, `jenis`, `msg_id`, `created_at` |
| `shops` | 932 | 6 | `shop_code`, `shop_name`, `agent_url`, `is_active`, `created_at`, `updated_at` |
| `lembur_rules` | 1180 | 5 | `id`, `nominal`, `batas_ganti`, `jam_tanya`, `updated_at` |
| `lembur` | 1195 | 12 | `id`, `emp_id`, `lembur_date`, `status`, `dibayar`, `nominal`, `isi_libur`, `catatan`, `asked_at`, `decided_at`, `created_at`, `updated_at` |
| `lembur_channel` | 1220 | 6 | `id`, `emp_id`, `lembur_date`, `status`, `channel_msg_id`, `updated_at` |
| `kasbon_bayar` | 1555 | 8 | `id`, `kasbon_id`, `emp_id`, `payroll_id`, `tanggal`, `nominal`, `sisa_akhir`, `created_at` |
| `registrations` | 2093 | 10 | `id`, `telegram_id`, `telegram_name`, `submitted_name`, `emp_id`, `status`, `approved_by`, `created_at`, `updated_at`, `matched_emp_id` |
| `name_requests` | 2962 | 7 | `id`, `emp_id`, `old_name`, `new_name`, `status`, `created_at`, `updated_at` |
| `wa_leave_messages` | 3087 | 8 | `id`, `wa_sender`, `sender_name`, `message`, `leave_date`, `emp_id`, `status`, `created_at` |
| `role_audit_log` | 3559 | 7 | `id`, `target_emp_id`, `old_role`, `new_role`, `changed_by_emp_id`, `reason`, `created_at` |
| `admin_audit` | 3577 | 7 | `id`, `ts`, `admin_emp_id`, `action`, `target_emp_id`, `reason`, `detail` |

Catatan: `pesan_channel` memiliki 2 pernyataan CREATE TABLE di `database.py:180` dan `database.py:1888` (duplikat definisi/migrasi); dihitung 1 tabel unik.

**PENTING — tabel di atas = definisi DASAR saja. Skema NYATA di DB produksi lebih banyak kolomnya** (diverifikasi langsung dengan `pragma_table_info` pada `absensi.db` di hg680p-absen, 2 Des 2026), karena ada migrasi otomatis ALTER TABLE:

| Tabel | Kolom dasar | Kolom NYATA di DB | Kolom tambahan hasil migrasi |
|---|---:|---:|---|
| `bonus_rules` | 9 | **15** | `second_bonus`, `second_window`, `third_bonus`, `cutoff_wd`, `cutoff_sun`, `early_bonus_sun` |
| `cash_advances` | 10 | **14** | `sisa`, `cicilan`, `rencana_kali`, `catatan_cicilan` |
| `payrolls` | 11 | **17** | `accept_status`, `accepted_at`, `notified_at`, `total_lembur`, `lembur_belum`, `kasbon_potong` |
| `shops` | 6 | **7** | `ip_ranges` |
| `leaves` | 5 | **6** | `status` |

Artinya: membaca `CREATE TABLE` saja TIDAK cukup untuk memahami skema. Selalu cek juga daftar `ALTER TABLE ... ADD COLUMN` di `database.py`, atau langsung `pragma table_info` di DB. Ini sumber bug klasik saat menambah fitur (kolom ada di DB tapi tidak ada di CREATE TABLE, atau sebaliknya).

## 11) Penutup

Absensi v2 adalah aplikasi internal yang **ambisius dan sangat operasional**: bukan hanya absen, tapi paket manajemen kerja harian toko. Kekuatan utamanya ada pada integrasi Telegram + web + aturan bisnis nyata (bonus, kasbon, lembur, payroll, cabang). Kelemahan utamanya adalah **kompleksitas dan ukuran codebase monolit**, sehingga pemeliharaan/perubahan perlu disiplin tinggi, terutama di area sensitif seperti payroll, koreksi absen, dan hak admin.

**Status penyajian:** dokumen ini adalah peta baca cepat untuk owner/manager; untuk keputusan teknis lanjutan, gunakan rujukan `file:line` di atas sebagai titik audit awal.