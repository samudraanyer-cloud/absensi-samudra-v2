"""Fitur "Pindah Jaga" — pindah toko tugas pada hari yang sama.

Absensi pagi mencatat toko asal karyawan. Bila setelah absen ia diminta
bertugas di toko lain, tombol Pindah Jaga mencatat perpindahan itu di tabel
`pindah_jaga`. Status jaga = perpindahan TERAKHIR pada tanggal tersebut,
atau toko absen bila belum pernah pindah.

Modul ini juga menyediakan `cek_boleh_kerja()` yang dipakai tugas-tugas
terjadwal (jadwal_tugas, tutup_toko, bersih_toko) supaya hanya karyawan yang
status jaganya sama dengan toko tugas yang boleh menekan tombolnya.

Modul ini tidak diimpor bot.py (mencegah impor sirkular); run.py mendaftarkan
router-nya.
"""

from __future__ import annotations

import html
from typing import Any, Optional, Tuple

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

import database as db

router = Router()

TEMPAT_LAIN = "TEMPAT_LAIN"

SKEMA = """
CREATE TABLE IF NOT EXISTS pindah_jaga (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id     TEXT NOT NULL,
    work_date  TEXT NOT NULL,
    dari_toko  TEXT NOT NULL,
    ke_toko    TEXT NOT NULL,
    dibuat     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pindah_jaga_emp_date
    ON pindah_jaga(emp_id, work_date);
"""


def init_db() -> None:
    """Buat tabel pindah_jaga bila belum ada (idempoten)."""
    with db.get_conn() as conn:
        conn.executescript(SKEMA)
        conn.commit()


def _tanggal(tanggal: Optional[str] = None) -> str:
    return str(tanggal) if tanggal else db.now_wib().strftime("%Y-%m-%d")


def toko_absen(emp_id: str, tanggal: Optional[str] = None) -> str:
    """Kode toko dari absensi pagi; kosong bila belum absen."""
    try:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT mac_address_used FROM attendances"
                " WHERE emp_id = ? AND work_date = ? LIMIT 1",
                (str(emp_id or ""), _tanggal(tanggal)),
            ).fetchone()
    except Exception as exc:  # noqa: BLE001
        print(f"[pindah-jaga] baca absen gagal: {exc}", flush=True)
        return ""
    if not row:
        return ""
    mac = str(row["mac_address_used"] or "").strip()
    if mac.upper().startswith("LOKASI:"):
        mac = mac.split(":", 1)[1].strip()
    return mac.split()[0] if mac else ""


def status_jaga(emp_id: str, tanggal: Optional[str] = None) -> str:
    """Toko hasil pindah jaga terakhir, fallback ke toko absensi pagi."""
    tanggal = _tanggal(tanggal)
    init_db()
    try:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT ke_toko FROM pindah_jaga"
                " WHERE emp_id = ? AND work_date = ?"
                " ORDER BY id DESC LIMIT 1",
                (str(emp_id or ""), tanggal),
            ).fetchone()
    except Exception as exc:  # noqa: BLE001
        print(f"[pindah-jaga] baca status gagal: {exc}", flush=True)
        row = None
    if row and row["ke_toko"]:
        return str(row["ke_toko"])
    return toko_absen(emp_id, tanggal)


def nama_toko(kode: str) -> str:
    """Nama toko dari tabel shops; fallback ke kodenya."""
    kode = str(kode or "").strip()
    if not kode:
        return ""
    try:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT shop_name FROM shops WHERE shop_code = ?", (kode,)
            ).fetchone()
    except Exception as exc:  # noqa: BLE001
        print(f"[pindah-jaga] baca nama toko gagal: {exc}", flush=True)
        row = None
    return str(row["shop_name"]) if row and row["shop_name"] else kode


def cek_boleh_kerja(tg_id: int, shop_code: Any,
                    tanggal: Optional[str] = None) -> Tuple[bool, str]:
    """Boleh tidaknya karyawan mengerjakan tugas milik `shop_code`.

    Admin bebas. Karyawan hanya boleh bila status jaganya sama dengan toko
    tugas; yang belum absen atau masih di toko lain ditolak dengan pesan.
    """
    try:
        emp = db.get_employee_by_tg(int(tg_id))
    except (TypeError, ValueError):
        emp = None
    if not emp or not emp.get("is_active"):
        return False, "Akun Telegram Anda belum terdaftar sebagai karyawan."
    if (emp.get("role") or "") == "admin":
        return True, ""

    kini = status_jaga(emp.get("emp_id") or "", tanggal)
    target = str(shop_code or "").strip()
    if kini and kini == target:
        return True, ""
    if not kini:
        return False, "Kamu belum absen hari ini. Silakan absen dulu."
    return False, 'Kamu bertugas di toko lain, silakan pindah "jaga toko" dahulu.'


# ------------------------------------------------------------------ render
def _tombol(teks: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=teks, callback_data=data)


def kb_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_tombol("🚶 Pindah Jaga", "pj:pilih")],
        [_tombol("↩️ Kembali", "back:home"), _tombol("📍 Absen", "menu:absen")],
    ])


def teks_menu(emp: dict) -> str:
    kini = status_jaga(emp.get("emp_id") or "")
    status = nama_toko(kini) if kini else "Belum absen"
    return (
        "🚶 <b>Pindah Jaga</b>\n\n"
        f"Nama        : <b>{html.escape(str(emp.get('full_name') or '-'))}</b>\n"
        f"ID          : <code>{html.escape(str(emp.get('emp_id') or '-'))}</code>\n"
        f"Status Jaga : <b>{html.escape(status)}</b>"
    )


def teks_pilih(emp: dict) -> str:
    kini = status_jaga(emp.get("emp_id") or "")
    nama = nama_toko(kini) if kini else "Belum absen"
    return (f"Kamu berada di <b>{html.escape(nama)}</b>.\n"
            "Akan pindah jaga ke:")


def kb_pilih() -> InlineKeyboardMarkup:
    toko = [t for t in db.list_shops(aktif_saja=True)
            if str(t.get("shop_code") or "") != TEMPAT_LAIN]
    rows = []
    for i in range(0, len(toko), 2):
        baris = []
        for t in toko[i:i + 2]:
            kode = str(t.get("shop_code") or "")
            nama = str(t.get("shop_name") or kode)
            baris.append(_tombol(nama, f"pj:ke:{kode}"))
        rows.append(baris)
    rows.append([_tombol("↩️ Kembali", "pj:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def teks_konfirmasi(kode: str) -> str:
    return (f"Kamu akan pindah jaga ke "
            f"<b>{html.escape(nama_toko(kode))}</b>?")


def kb_konfirmasi(kode: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        _tombol("✅ Ya", f"pj:ya:{kode}"),
        _tombol("❌ Tidak jadi", "pj:pilih"),
    ]])


def teks_sukses(kode: str, dari: str, jam: str) -> str:
    return (
        "✅ <b>Pindah jaga tercatat</b>\n"
        f"Status Jaga : <b>{html.escape(nama_toko(kode))}</b>\n"
        f"(dari {html.escape(nama_toko(dari))}, {jam})"
    )


def kb_sukses() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_tombol("🚶 Pindah Jaga", "pj:pilih")],
        [_tombol("🏠 Menu Utama", "back:home")],
    ])


# ---------------------------------------------------------------- handlers
async def _edit(cb: CallbackQuery, teks: str,
                kb: InlineKeyboardMarkup) -> None:
    try:
        await cb.message.edit_text(teks, reply_markup=kb, parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc).lower():
            raise
    await cb.answer()


async def _emp_aktif(cb: CallbackQuery) -> Optional[dict]:
    emp = db.get_employee_by_tg(cb.from_user.id)
    if not emp or not emp.get("is_active"):
        await cb.answer(
            "Akun Telegram Anda belum terdaftar sebagai karyawan. "
            "Tekan /start di bot dulu.",
            show_alert=True,
        )
        return None
    return emp


@router.callback_query(F.data == "pj:menu")
async def cb_menu(cb: CallbackQuery) -> None:
    init_db()
    emp = await _emp_aktif(cb)
    if not emp:
        return
    await _edit(cb, teks_menu(emp), kb_menu())


@router.callback_query(F.data == "pj:pilih")
async def cb_pilih(cb: CallbackQuery) -> None:
    init_db()
    emp = await _emp_aktif(cb)
    if not emp:
        return
    await _edit(cb, teks_pilih(emp), kb_pilih())


@router.callback_query(F.data.startswith("pj:ke:"))
async def cb_ke(cb: CallbackQuery) -> None:
    init_db()
    emp = await _emp_aktif(cb)
    if not emp:
        return
    bagian = (cb.data or "").split(":", 2)
    kode = bagian[2] if len(bagian) == 3 else ""
    if not kode:
        await cb.answer("Tombol tidak dikenal.")
        return
    kini = status_jaga(emp.get("emp_id") or "")
    if kode == kini:
        await cb.answer(f"Kamu sudah di {nama_toko(kini)}.")
        return
    await _edit(cb, teks_konfirmasi(kode), kb_konfirmasi(kode))


@router.callback_query(F.data.startswith("pj:ya:"))
async def cb_ya(cb: CallbackQuery) -> None:
    init_db()
    emp = await _emp_aktif(cb)
    if not emp:
        return
    bagian = (cb.data or "").split(":", 2)
    kode = bagian[2] if len(bagian) == 3 else ""
    if not kode:
        await cb.answer("Tombol tidak dikenal.")
        return

    emp_id = emp.get("emp_id") or ""
    kini = status_jaga(emp_id)
    dari = toko_absen(emp_id)
    if not dari:
        await cb.answer("Kamu belum absen hari ini. Silakan absen dulu.",
                        show_alert=True)
        return
    if kode == kini:
        await cb.answer(f"Kamu sudah di {nama_toko(kini)}.")
        return

    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO pindah_jaga"
            " (emp_id, work_date, dari_toko, ke_toko, dibuat)"
            " VALUES (?, ?, ?, ?, ?)",
            (emp_id, _tanggal(), kini or dari, kode, db.now_str()),
        )
        conn.commit()

    jam = db.now_wib().strftime("%H:%M")
    await _edit(cb, teks_sukses(kode, kini or dari, jam), kb_sukses())


@router.callback_query(F.data.startswith("pj:"))
async def cb_lain(cb: CallbackQuery) -> None:
    init_db()
    if not await _emp_aktif(cb):
        return
    await cb.answer("Tombol tidak dikenal.")
