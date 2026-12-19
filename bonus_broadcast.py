"""Broadcast rekap bonus ke channel — tugas terjadwal, tanpa draft.

Loop menyusun rekap bonus bulan berjalan pada tanggal 15 dan hari terakhir
(setelah jam kirim dari tabel aturan, catch-up sampai 12.00), lalu langsung
mengirimnya ke channel. Tidak ada DM, tombol konfirmasi, atau draft.
"""

from __future__ import annotations

import asyncio
import calendar
import html
from typing import Any, List

from aiogram import Bot, Router

import database as db
from bot import (GARIS, LABEL_BONUS, MEDALI, _label_bulan_rank,
                 bonus_per_bulan, bonus_per_jenis, fmt_rp, kirim_channel)

router = Router()

LOOP_DETIK = 20
BATAS_CATCHUP = (12, 0)
MAX_BARIS = 7


def _kunci_kirim(tanggal: str) -> str:
    return f"bcbonus_kirim:{tanggal}"


def _esc(nama: Any) -> str:
    return html.escape(str(nama or ""))


def _baris_rank(rows: List[dict]) -> str:
    if not rows:
        return "<i>belum ada data</i>"
    baris = []
    for i, r in enumerate(rows[:MAX_BARIS], start=1):
        medal = MEDALI.get(i, f"{i}.")
        baris.append(f"{medal} {_esc(r.get('full_name'))} — "
                     f"{fmt_rp(r.get('metric'))}")
    return "\n".join(baris)


def susun_teks() -> str:
    """Susun rekap bonus bulan berjalan dalam format HTML Telegram."""
    now = db.now_wib()
    bulan = now.strftime("%Y-%m")
    per_total = bonus_per_bulan(bulan)
    per_jenis = bonus_per_jenis(bulan)
    total_ontime = sum(int(r.get("metric") or 0) for r in per_jenis["ontime"])
    total_gercep = sum(int(r.get("metric") or 0) for r in per_jenis["gercep"])
    total_semua = sum(int(r.get("metric") or 0) for r in per_total)
    baris = [
        f"🎁 <b>Bonus Terbanyak · {_label_bulan_rank(bulan)}</b>",
        f"<i>Per {now.strftime('%d-%m')} · total bonus yang sudah diperoleh</i>",
        GARIS,
        "",
        "<b>🏅 Peringkat Bonus Bulan Ini</b>",
        _baris_rank(per_total),
        "",
        GARIS,
        f"<b>1️⃣ {LABEL_BONUS['ontime']}</b> — total {fmt_rp(total_ontime)}",
        _baris_rank(per_jenis["ontime"]),
        "",
        f"<b>2️⃣ {LABEL_BONUS['gercep']}</b> — total {fmt_rp(total_gercep)}",
        _baris_rank(per_jenis["gercep"]),
        "",
        GARIS,
        f"💰 <b>Total bonus terkumpul: {fmt_rp(total_semua)}</b>",
        "",
        "<i>Termasuk bonus manual. Angka masih berjalan sampai akhir bulan.</i>",
    ]
    return "\n".join(baris)


def _aturan() -> dict:
    """Baca baris aturan 'bonus_rekap'; None -> default jam 08:40 & aktif."""
    try:
        import panel_jadwal as pj
        rule = pj.aturan("bonus_rekap")
    except Exception as exc:  # noqa: BLE001
        print(f"[bc-bonus] baca aturan gagal: {type(exc).__name__}: {exc}",
              flush=True)
        rule = None
    if not rule:
        return {"aktif": 1, "jam": "08:40"}
    return rule


def _jam_rule(rule: dict) -> tuple[int, int]:
    try:
        jam, menit = (int(x) for x in str(rule.get("jam") or "08:40").split(":")[:2])
    except (TypeError, ValueError):
        return 8, 40
    return jam, menit


def _hari_kirim(now) -> bool:
    if now.day == 15:
        return True
    akhir = calendar.monthrange(now.year, now.month)[1]
    return now.day == akhir


async def bonus_loop(bot: Bot) -> None:
    """Tiap 20 detik: pada tanggal 15 & akhir bulan, kirim rekap ke channel."""
    while True:
        await asyncio.sleep(LOOP_DETIK)
        try:
            rule = _aturan()
            if not rule or not int(rule.get("aktif") or 0):
                continue
            jam, menit = _jam_rule(rule)
            now = db.now_wib()
            if not _hari_kirim(now):
                continue
            if (now.hour, now.minute) < (jam, menit):
                continue
            if (now.hour, now.minute) > BATAS_CATCHUP:
                continue
            tanggal = now.strftime("%Y-%m-%d")
            if db.get_app_state(_kunci_kirim(tanggal)):
                continue
            pesan = await kirim_channel(bot, susun_teks())
            if pesan is None:
                print("[bc-bonus] channel tidak aktif", flush=True)
                continue
            db.simpan_pesan_channel(tanggal, "bonus", int(pesan.message_id))
            db.set_app_state(_kunci_kirim(tanggal), db.now_str())
            print(f"[bc-bonus] rekap {tanggal} terkirim ke channel "
                  f"msg={pesan.message_id}", flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - loop tidak boleh mati
            print(f"[bc-bonus] loop error: {type(exc).__name__}: {exc}", flush=True)
