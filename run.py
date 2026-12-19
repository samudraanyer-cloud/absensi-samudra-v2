import asyncio
import importlib
import uvicorn

import load_env  # noqa: F401  (memuat .env sebelum modul lain membaca env)
import os
from aiogram import Bot, Dispatcher

import database as db
from bot import (router, channel_rekap_loop, libur_rollover_loop,
                 lembur_pengumuman_loop, pengingat_gajian_loop, cek_absen_loop)
import tutup_toko
import bersih_toko
import jadwal_tugas
import pindah_jaga
import bot_jadwal
import notice
import bonus_broadcast
import pembersih_channel
from api_server import set_bot_client, app as fastapi_app

BOT_TOKEN = os.getenv("BOT_TOKEN", "ISI_BOT_TOKEN_ANDA")
ADMIN_TG_ID = int(os.getenv("ADMIN_TG_ID") or "0")
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT") or "8000")
CHANNEL_ID = int(os.getenv("CHANNEL_ID") or "0")
TOKEN_VALID = (bool(BOT_TOKEN) and BOT_TOKEN != "ISI_BOT_TOKEN_ANDA"
               and ":" in BOT_TOKEN)


async def aman(loop_fn, nama: str, bot: Bot) -> None:
    """Jalankan loop latar; kalau mati karena error tak terduga, hidupkan lagi.

    Loop yang berhenti diam-diam adalah kegagalan senyap: tidak ada alarm, tapi
    pengumuman libur/rekap/gajian tidak pernah terkirim lagi sampai box di-reboot.
    """
    while True:
        try:
            await loop_fn(bot)
            print(f"[loop:{nama}] berhenti sendiri — dijalankan ulang", flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"[loop:{nama}] mati: {type(exc).__name__}: {exc} — "
                  "dijalankan ulang 60 detik lagi", flush=True)
            await asyncio.sleep(60)


async def main() -> None:
    db.init_db(admin_telegram_id=ADMIN_TG_ID)
    pindah_jaga.init_db()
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
    dp.include_router(pindah_jaga.router)
    dp.include_router(tutup_toko.router)
    dp.include_router(jadwal_tugas.router)
    dp.include_router(bot_jadwal.router)
    dp.include_router(bersih_toko.router)
    dp.include_router(notice.router)
    dp.include_router(bonus_broadcast.router)

    await asyncio.gather(
        server.serve(),
        dp.start_polling(bot),
        aman(channel_rekap_loop, "rekap", bot),
        aman(libur_rollover_loop, "libur-rollover", bot),
        aman(lembur_pengumuman_loop, "lembur-pengumuman", bot),
        aman(pengingat_gajian_loop, "gajian", bot),
        aman(cek_absen_loop, "cek-absen", bot),
        aman(tutup_toko.tutup_loop, "tutup-toko", bot),
        aman(bersih_toko.bersih_loop, "bersih-toko", bot),
        aman(jadwal_tugas.jadwal_loop, "jadwal-tugas", bot),
        aman(notice.notice_loop, "notice", bot),
        aman(pembersih_channel.bersih_loop, "pembersih", bot),
        aman(bonus_broadcast.bonus_loop, "bc-bonus", bot),
    )


if __name__ == "__main__":
    asyncio.run(main())