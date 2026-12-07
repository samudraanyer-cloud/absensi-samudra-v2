import asyncio
import os

import load_env  # noqa
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

import database as db
import tutup_toko as tt

CHANNEL = int(os.getenv("CHANNEL_ID") or "0")

async def main():
    bot = Bot(token=os.getenv("BOT_TOKEN"))
    tanggal = db.now_wib().strftime("%Y-%m-%d")
    dibuat = []
    for toko in db.list_shops():
        kode = toko.get("shop_code") or ""
        if not kode or kode == "TEMPAT_LAIN":
            continue
        nama = toko.get("shop_name") or kode
        teks = tt.render({"shop_name": nama, "shop_code": kode}, {})
        # kirim placeholder tanpa tombol dulu (pola asli tutup_loop)
        kirim = await bot.send_message(CHANNEL, teks, parse_mode="HTML",
                                       reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
        if not kirim:
            print(f"gagal kirim {kode}")
            continue
        rid = tt.simpan_pesan(tanggal, kode, nama, int(kirim.message_id))
        await bot.edit_message_text(chat_id=CHANNEL, message_id=int(kirim.message_id),
                                    text=teks, parse_mode="HTML",
                                    reply_markup=tt.keyboard(rid, {}))
        dibuat.append((rid, kode, int(kirim.message_id)))
        print(f"[simulasi] {kode} rid={rid} msg={kirim.message_id}")

    # tandai dua alat supaya contoh keadaan terisi (contoh: Toko 1 komputer dipakai)
    emp = db.get_employee_by_tg(int(os.getenv("ADMIN_TG_ID") or 0)) or {}
    for rid, kode, _mid in dibuat:
        if kode == "TOKO1":
            tt.tandai(rid, "komputer", "dipakai", emp)
    print("simulasi terkirim:", dibuat)
    await bot.session.close()

asyncio.run(main())
