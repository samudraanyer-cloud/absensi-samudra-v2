"""Pantau simulasi tutup toko: hapus 10 menit setelah klik terakhir.

Jalan di server dengan nohup. Cara kerja:
- baca /root/sim_tutup.json -> daftar tutup_id yang sedang disimulasikan
- tiap 20 detik hitung "sidik" = (jumlah item, menit terakhir). Kalau berubah,
  berarti ada klik baru -> timer direset.
- kalau 10 menit tidak ada klik BARU dan sudah ada minimal 1 klik:
    * hapus pesan di channel
    * hapus baris tutup_toko + tutup_toko_item hari ini
      (WAJIB, kalau tidak, jadwal 20.59 menganggap sudah terkirim)
    * keluar
- batas aman 6 jam supaya tidak jalan selamanya.
"""

import asyncio
import json
import os
import time

import load_env  # noqa: F401
from aiogram import Bot

import database as db
import tutup_toko as tt

CHANNEL = int(os.getenv("CHANNEL_ID") or "0")
MARK = "/root/sim_tutup.json"
LOG = "/root/sim_tutup.log"
BATAS_DETIK = 6 * 3600


def log(teks: str) -> None:
    waktu = db.now_wib().strftime("%H:%M:%S")
    baris = f"[{waktu}] {teks}"
    print(baris, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(baris + "\n")
    except OSError:
        pass


def sidik(ids):
    """(jumlah item, menit terakhir) untuk semua id simulasi."""
    jml = 0
    terakhir = ""
    for rid in ids:
        items = tt.ambil_item(int(rid))
        jml += len(items)
        for v in items.values():
            at = str(v.get("at") or "")
            if at > terakhir:
                terakhir = at
    return (jml, terakhir)


async def main() -> None:
    with open(MARK, encoding="utf-8") as fh:
        data = json.load(fh)
    ids = [int(x) for x in (data.get("ids") or [])]
    menit = int(data.get("menit") or 10)
    if not ids:
        log("tidak ada id simulasi, berhenti")
        return
    log(f"pantau simulasi ids={ids}, hapus {menit} menit setelah klik terakhir")

    bot = Bot(token=os.getenv("BOT_TOKEN"))
    awal = time.time()
    akhir_sidik = sidik(ids)
    kapan_berubah = time.time()
    log(f"sidik awal={akhir_sidik}")

    while True:
        await asyncio.sleep(20)
        if time.time() - awal > BATAS_DETIK:
            log("batas 6 jam tercapai, berhenti tanpa menghapus")
            break

        kini = sidik(ids)
        if kini != akhir_sidik:
            akhir_sidik = kini
            kapan_berubah = time.time()
            log(f"klik baru terdeteksi: {kini}")
            continue

        if kini[0] == 0:
            continue                      # belum ada klik sama sekali

        diam = time.time() - kapan_berubah
        if diam < menit * 60:
            continue

        log(f"tidak ada klik {menit} menit terakhir — menghapus pesan")
        for rid in ids:
            with db.get_conn() as conn:
                row = conn.execute("SELECT * FROM tutup_toko WHERE id = ?",
                                   (rid,)).fetchone()
            if not row:
                continue
            mid = row["msg_id"]
            if mid:
                try:
                    await bot.delete_message(CHANNEL, int(mid))
                    log(f"pesan {mid} ({row['shop_code']}) dihapus")
                except Exception as exc:  # noqa: BLE001
                    log(f"gagal hapus pesan {mid}: {exc}")
            with db.get_conn() as conn:
                conn.execute("DELETE FROM tutup_toko_item WHERE tutup_id = ?", (rid,))
                conn.execute("DELETE FROM tutup_toko WHERE id = ?", (rid,))
            log(f"baris DB id={rid} dibersihkan (supaya 20.59 tetap jalan)")

        try:
            os.remove(MARK)
        except OSError:
            pass
        log("selesai")
        break

    await bot.session.close()


asyncio.run(main())
