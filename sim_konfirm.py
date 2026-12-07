"""Kirim simulasi checklist tutup toko ke DM admin (baris UJI, bukan data asli)."""
import asyncio
import os

import load_env  # noqa: F401
from aiogram import Bot

import database as db
import tutup_toko as tt

ADMIN = int(os.getenv("ADMIN_TG_ID") or "0")
TANGGAL = db.now_wib().strftime("%Y-%m-%d") + " (UJI)"


async def main():
    bot = Bot(token=os.getenv("BOT_TOKEN"))
    tt.init_db()

    # bersihkan sisa uji sebelumnya
    with db.get_conn() as conn:
        lama = conn.execute(
            "SELECT id FROM tutup_toko WHERE tanggal LIKE '%(UJI)%'").fetchall()
        for r in lama:
            conn.execute("DELETE FROM tutup_toko_item WHERE tutup_id=?", (r["id"],))
            conn.execute("DELETE FROM tutup_toko WHERE id=?", (r["id"],))

    pesan = {"shop_name": "Toko 2 (SIMULASI)", "shop_code": "TOKO2U", "tanggal": TANGGAL}
    teks = tt.render(pesan, {})
    m = await bot.send_message(
        ADMIN, teks,
        reply_markup=tt.keyboard(0, {}), parse_mode="HTML")
    tid = tt.simpan_pesan(TANGGAL, "TOKO2U", "Toko 2 (SIMULASI)", int(m.message_id))

    # kirim ulang dengan keyboard yang menunjuk id asli
    await bot.edit_message_text(
        chat_id=ADMIN, message_id=int(m.message_id),
        text=teks, reply_markup=tt.keyboard(tid, {}), parse_mode="HTML")

    # catat id supaya bisa dibersihkan
    with open("/tmp/sim_konfirm.json", "w", encoding="utf-8") as fh:
        import json
        json.dump({"tutup_id": tid, "msg_id": int(m.message_id), "tanggal": TANGGAL}, fh)

    print(f"terkirim ke DM msg_id={m.message_id} tutup_id={tid}")
    await bot.session.close()


asyncio.run(main())
