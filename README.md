# Absensi Samudra v2

Aplikasi absensi karyawan berbasis lokasi untuk **Samudra Fotokopi & Percetakan**
(1 server pusat + banyak toko cabang). Satu proses menjalankan bot Telegram,
web dashboard, dan penjadwal harian.

## Isi
| Berkas | Fungsi |
|---|---|
| `run.py` | titik masuk: DB init, uvicorn (port 8000), bot polling, 3 loop latar |
| `setup_wizard.py` | wizard pemasangan `/setup` 5 langkah + halaman status |
| `install.sh` | installer server utama (Armbian/Debian): paket, venv, `.env`, systemd |
| `requirements.txt` | daftar dependensi Python |
| `database.py` | skema + seluruh logika bisnis (absen, bonus, kasbon, lembur, gaji) |
| `bot.py` | bot Telegram: menu karyawan + panel admin |
| `api_server.py` | endpoint absen (halaman HP) + dashboard web |
| `dashboard_web.py` | tampilan dashboard |
| `panel_admin.py` | panel teknis (berkas, DB, log, backup, diagnosa) |
| `laporan.py` / `slip_pdf.py` | laporan & slip gaji PDF |
| `shop_agent.py` | agen di box cabang (jembatan absen ke pusat) |
| `pemasangan-cabang.sh` | pemasangan box cabang dari nol |

## Pasang cepat
```bash
git clone https://github.com/NAMA-AKUN/absensi-samudra-v2.git
cd absensi-samudra-v2
sudo bash install.sh
```

Ganti `NAMA-AKUN` dengan alamat repo privat Anda. Setelah installer selesai,
buka `http://IP-BOX:8000/setup` dari HP yang
terhubung WiFi toko, masukkan kode pemasangan, lalu ikuti wizard. Panduan
lengkap: [`PANDUAN-INSTALASI.txt`](PANDUAN-INSTALASI.txt).

## Dokumentasi
- [`PANDUAN-INSTALASI.txt`](PANDUAN-INSTALASI.txt) — dari nol sampai siap pakai:
  flashing box, installer, wizard, karyawan, box cabang, troubleshooting,
  perawatan, dan keamanan.
- [`PANDUAN-PENGGUNAAN.txt`](PANDUAN-PENGGUNAAN.txt) — operasional harian:
  peran karyawan/admin, menu bot, dashboard, aturan bonus & gaji, rutinitas,
  dan tanya-jawab karyawan.
- [`PRESENTASI-ABSENSI-V2.md`](PRESENTASI-ABSENSI-V2.md) — penjelasan lengkap:
  tujuan, semua menu, alur kerja, struktur 20 tabel, arsitektur multi-cabang,
  kekuatan & risiko.
- [`TERPASANG-di-hg680p-absen.txt`](TERPASANG-di-hg680p-absen.txt) — catatan
  pemasangan & perbaikan di box produksi.

## Catatan keamanan
- `.env` berisi token dan sandi; pastikan modenya `600`
  (`chmod 600 /opt/absensi-v2/.env`). Jangan commit `.env`.
- Kode pemasangan hanya untuk sekali pemasangan awal. Jangan dibagikan.
- Pakai `ADMIN_TOKEN` yang panjang dan acak.
- Jangan membuka port 8000 ke internet. Akses admin dari luar toko lewat
  **Tailscale**, bukan IP publik.
- Backup berisi salinan `.env`; simpan di tempat aman.

## Catatan
Tidak ada berkas test otomatis. Tidak ada secret di repo ini.
