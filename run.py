import asyncio
import importlib
import uvicorn

import load_env  # noqa: F401  (memuat .env sebelum modul lain membaca env)
import os
from aiogram import Bot, Dispatcher

import database as db
from bot import (router, channel_rekap_loop, libur_rollover_loop,
                 lembur_pengumuman_loop, pengingat_gajian_loop)
import tutup_toko
import jadwal_tugas
import bot_jadwal
import notice
import pembersih_channel
from api_server import set_bot_client, app as fastapi_app

BOT_TOKEN = os.getenv("BOT_TOKEN", "ISI_BOT_TOKEN_ANDA")
ADMIN_TG_ID = int(os.getenv("ADMIN_TG_ID") or "0")
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT") or "8000")
CHANNEL_ID = int(os.getenv("CHANNEL_ID") or "0")
TOKEN_VALID = (bool(BOT_TOKEN) and BOT_TOKEN != "ISI_BOT_TOKEN_ANDA"
               and ":" in BOT_TOKEN)


async def main() -> None:
    db.init_db(admin_telegram_id=ADMIN_TG_ID)
    try:
        db.migrasi_periode_bayar_bulanan()
    except Exception as exc:  # noqa: BLE001 - jangan gagalkan startup
        print(f"[migrasi-periode] gagal: {exc}", flush=True)

    config = uvicorn.Config(fastapi_app, host=HOST, port=PORT, log_level="info")
    server = uvicorn.Server(config)

    # Pemasangan awal: token belum ada/placeholder. Jalankan API saja supaya
    # wizard /setup bisa dibuka; bot & loop latar mulai setelah token valid.
    if not TOKEN_VALID:
        print("[setup] BOT_TOKEN belum valid — API berjalan tanpa bot. "
              f"Buka http://{HOST}:{PORT}/setup", flush=True)
        await server.serve()
        return

    # Admin channel Telegram otomatis jadi admin di sistem (idempoten, tiap start).
    if CHANNEL_ID:
        try:
            admins = db.sync_channel_admins(BOT_TOKEN, CHANNEL_ID)
            print(f"[admin-sync] admin channel: {admins}", flush=True)
        except Exception as exc:  # noqa: BLE001 - jangan gagalkan startup
            print(f"[admin-sync] gagal: {exc}", flush=True)

    # Paksa IPv4: jaringan toko tidak punya rute IPv6, sedangkan DNS mengembalikan
    # AAAA lebih dulu sehingga bot gagal "Network is unreachable" saat start.
    try:
        import socket
        _asli = socket.getaddrinfo

        def _ipv4_saja(host, port, family=0, type=0, proto=0, flags=0):
            return _asli(host, port, socket.AF_INET, type, proto, flags)

        socket.getaddrinfo = _ipv4_saja
    except Exception as exc:  # noqa: BLE001
        print(f"[ipv4] gagal set: {exc}", flush=True)

    bot = Bot(token=BOT_TOKEN)
    set_bot_client(bot)

    dp = Dispatcher()
    dp.include_router(router)
    dp.include_router(tutup_toko.router)
    dp.include_router(jadwal_tugas.router)
    dp.include_router(bot_jadwal.router)
    dp.include_router(notice.router)

    await asyncio.gather(
        server.serve(),
        dp.start_polling(bot),
        channel_rekap_loop(bot),
        libur_rollover_loop(bot),
        lembur_pengumuman_loop(bot),
        pengingat_gajian_loop(bot),
        tutup_toko.tutup_loop(bot),
        jadwal_tugas.jadwal_loop(bot),
        notice.notice_loop(bot),
        pembersih_channel.bersih_loop(bot),
    )


if __name__ == "__main__":
    asyncio.run(main())