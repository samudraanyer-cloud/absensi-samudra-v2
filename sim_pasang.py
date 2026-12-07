"""Simulasi checklist tutup toko di channel — tambah catatan, hapus 10 menit
setelah klik terakhir.

File ini berdiri sendiri; TIDAK mengubah notice.py / bot.py / tutup_toko.py.
Dijalankan sekali dari CLI untuk menyiapkan pesan, lalu loop pantau berjalan
sendiri sampai menghapus pesan.
"""

import asyncio
import json
import os
import sys

import load_env  # noqa: F401
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

import database as db
import tutup_toko as tt

CHANNEL = int(os.getenv("CHANNEL_ID") or "0")
SIMARK = "/root/sim_tutup.json"
MENIT = 10

CATATAN = ("\n\n🧪 <b>INI SIMULASI</b>\n"
           "<i>Yang mengisi: perwakilan toko — silakan klik.</i>\n"
           "<i>Pesan ini dihapus otomatis 10 menit setelah klik terakhir.</i>")


def teks_simulasi(tutup_id: int) -> str:
    """Teks pesan yang tampil di channel (dengan catatan simulasi)."""
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM tutup_toko WHERE id = ?", (tutup_id,)).fetchone()
    if not row:
        return ""
    pesan = dict(row)
    items = tt.ambil_item(tutup_id)
    dasar = tt.render(pesan, items)
    return dasar + CATATAN


async def pasang(bot: Bot) -> None:
    """Edit pesan simulasi yang sudah ada supaya memuat catatan."""
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM tutup_toko WHERE msg_id > 0 ORDER BY id DESC LIMIT 6").fetchall()]
    target = [r for r in rows if (r.get("shop_code") or "") in ("TOKO1", "TOKO2")]
    ids = []
    for r in target:
        try:
            await bot.edit_message_text(
                chat_id=CHANNEL, message_id=int(r["msg_id"]),
                text=teks_simulasi(int(r["id"])), parse_mode="HTML",
                reply_markup=tt.keyboard(int(r["id"]), tt.ambil_item(int(r["id"]))))
            ids.append(int(r["id"]))
            print(f"catatan ditambahkan: {r['shop_code']} msg={r['msg_id']}")
        except Exception as exc:  # noqa: BLE001
            if "not modified" in str(exc).lower():
                ids.append(int(r["id"]))   # sudah terpasang sebelumnya
                print(f"catatan sudah ada: {r['shop_code']} msg={r['msg_id']}")
            else:
                print(f"gagal edit {r['shop_code']}: {exc}")
    with open(SIMARK, "w", encoding="utf-8") as fh:
        json.dump({"ids": ids, "menit": MENIT}, fh)
    print("ditandai simulasi:", ids)


if __name__ == "__main__":
    async def _main():
        bot = Bot(token=os.getenv("BOT_TOKEN"))
        await pasang(bot)
        await bot.session.close()

    asyncio.run(_main())
