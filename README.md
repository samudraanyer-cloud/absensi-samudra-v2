# Absensi Samudra v2

Aplikasi absensi karyawan berbasis lokasi untuk **Samudra Fotokopi & Percetakan**
(1 server pusat + banyak toko cabang). Satu proses menjalankan bot Telegram,
web dashboard, dan penjadwal harian.

## Isi
| Berkas | Fungsi |
|---|---|
| `run.py` | titik masuk: DB init, uvicorn (port 8000), bot polling, 3 loop latar |
| `database.py` | skema + seluruh logika bisnis (absen, bonus, kasbon, lembur, gaji) |
| `bot.py` | bot Telegram: menu karyawan + panel admin |
| `api_server.py` | endpoint absen (halaman HP) + dashboard web |
| `dashboard_web.py` | tampilan dashboard |
| `panel_admin.py` | panel teknis (berkas, DB, log, backup, diagnosa) |
| `laporan.py` / `slip_pdf.py` | laporan & slip gaji PDF |
| `wa_libur.py` | webhook pesan libur dari WhatsApp |
| `shop_agent.py` | agen di box cabang (jembatan absen ke pusat) |
| `pemasangan-cabang.sh` | pemasangan box cabang dari nol |

## Cara jalan
```bash
apt install -y python3 python3-venv
python3 -m venv venv && . venv/bin/activate
pip install aiogram fastapi uvicorn reportlab
cp .env.example .env    # isi token & sandi
python run.py
```

## Dokumentasi
- `PRESENTASI-ABSENSI-V2.md` — penjelasan lengkap: tujuan, semua menu, alur kerja,
  struktur 20 tabel, arsitektur multi-cabang, kekuatan & risiko.
- `TERPASANG-di-hg680p-absen.txt` — catatan pemasangan & perbaikan di box produksi.

## Catatan
Tidak ada berkas test otomatis. Tidak ada secret di repo ini.
