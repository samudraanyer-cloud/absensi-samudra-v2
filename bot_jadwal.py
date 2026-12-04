"""Menu "Jadwal Tugas" di bot admin — tambah/kurangi tugas dari Telegram.

Disimpan di panel_admin (web) dan di sini lewat tabel yang sama
(`jadwal_tugas_aturan`), jadi keduanya selalu sinkron.

Modul ini tidak diimpor bot.py (mencegah impor sirkular); run.py mendaftarkan
router-nya.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import database as db
import panel_jadwal as pj
from bot import AdminStates, _get_admin_or_notify, _render, kb_input

router = Router()


class States(StatesGroup):
    nama = State()
    pertanyaan = State()
    hari = State()
    jam = State()
    ulang = State()


HARI_PENDEK = ("Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min")
ALUR_LABEL = {"ya_tidak": "Ya/Tidak", "tinta": "Cek tinta",
              "tutup_toko": "Checklist 6 komponen"}


def _teks() -> str:
    rows = pj.daftar()
    if not rows:
        return "<b>📋 Jadwal Tugas</b>\n\nBelum ada tugas."
    baris = ["<b>📋 Jadwal Tugas</b>", "", "<i>Tugas otomatis yang dikirim ke channel.</i>", ""]
    for r in rows:
        jam = str(r.get("jam") or "")
        hari = ("Tiap hari" if int(r.get("tiap_hari") or 0)
                else HARI_PENDEK[int(r.get("hari") or 0)])
        tanda = "" if r.get("aktif") else " <i>(nonaktif)</i>"
        baris.append(
            f"• <b>{r['nama']}</b>{tanda}\n"
            f"  {hari} {jam} · ulang {r['ulang_menit']} mnt · "
            f"{ALUR_LABEL.get(r.get('alur'), r.get('alur'))}"
        )
    baris.append("")
    baris.append(f"Total {len(rows)} tugas")
    return "\n".join(baris)


def _kb() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="📣 Notice / Tugas baru", callback_data="admin:notice")],
            [InlineKeyboardButton(text="➕ Tambah tugas", callback_data="jt:tambah")]]
    for r in pj.daftar():
        rows.append([InlineKeyboardButton(
            text=f"✏️ {r['nama']}", callback_data=f"jt:ubah:{r['key']}")])
    rows.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "admin:jadwal")
async def cb_jadwal(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks(), _kb())


@router.callback_query(F.data == "jt:tambah")
async def cb_tambah(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await state.update_data(key="")
    await state.set_state(States.nama)
    await _render(
        cb,
        "<b>Tambah tugas · 1/5</b>\n\n"
        "Masukkan <b>nama tugas</b> (yang dilihat karyawan):\n"
        "<i>contoh: Matikan AC</i>",
        kb_input("admin:jadwal"),
    )


@router.message(States.nama)
async def msg_nama(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    nama = (message.text or "").strip()
    if len(nama) < 3:
        await message.answer("Nama tugas terlalu pendek. Coba lagi:",
                             reply_markup=kb_input("admin:jadwal"))
        return
    await state.update_data(nama=nama)
    await state.set_state(States.pertanyaan)
    await message.answer(
        "<b>Tambah tugas · 2/5</b>\n\n"
        "Masukkan <b>pertanyaan</b> yang dikirim ke channel:\n"
        "<i>contoh: AC sudah dimatikan?</i>",
        reply_markup=kb_input("admin:jadwal"), parse_mode="HTML")


@router.message(States.pertanyaan)
async def msg_pertanyaan(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    tanya = (message.text or "").strip()
    if len(tanya) < 5:
        await message.answer("Pertanyaan terlalu pendek. Coba lagi:",
                             reply_markup=kb_input("admin:jadwal"))
        return
    await state.update_data(pertanyaan=tanya)
    await state.set_state(States.hari)
    baris = [[InlineKeyboardButton(text=HARI_PENDEK[i], callback_data=f"jt:hari:{i}")]
             for i in range(0, 7, 4)]
    baris = [
        [InlineKeyboardButton(text="📆 Setiap hari", callback_data="jt:hari:-1")],
        [InlineKeyboardButton(text=HARI_PENDEK[i], callback_data=f"jt:hari:{i}") for i in (0, 1, 2, 3)],
        [InlineKeyboardButton(text=HARI_PENDEK[i], callback_data=f"jt:hari:{i}") for i in (4, 5, 6)],
        [InlineKeyboardButton(text="❌ Batal", callback_data="admin:jadwal")],
    ]
    await message.answer("<b>Tambah tugas · 3/5</b>\n\nPilih <b>hari</b>:",
                         reply_markup=InlineKeyboardMarkup(inline_keyboard=baris),
                         parse_mode="HTML")


@router.callback_query(F.data.startswith("jt:hari:"))
async def cb_hari(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    try:
        hari = int((cb.data or "").split(":")[-1])
    except ValueError:
        await cb.answer("Hari tidak dikenal.")
        return
    await state.update_data(hari=hari, tiap_hari=(1 if hari == -1 else 0))
    await state.set_state(States.jam)
    label_hari = "Setiap hari" if hari == -1 else pj.HARI[hari]
    await _render(
        cb,
        f"<b>Tambah tugas · 4/5</b>\n\nHari: <b>{label_hari}</b>\n\n"
        "Masukkan <b>jam kirim</b> (WIB), contoh: <code>09:00</code>",
        kb_input("admin:jadwal"),
    )


@router.message(States.jam)
async def msg_jam(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    jam = (message.text or "").strip().replace(".", ":")
    if not re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", jam):
        await message.answer("Jam harus bentuk <code>HH:MM</code>, mis. <code>09:00</code>. Coba lagi:",
                             reply_markup=kb_input("admin:jadwal"), parse_mode="HTML")
        return
    await state.update_data(jam=jam)
    await state.set_state(States.ulang)
    await message.answer(
        f"<b>Tambah tugas · 5/5</b>\n\nJam: <b>{jam}</b>\n\n"
        "Kalau karyawan jawab <b>Belum</b>, berapa menit kemudian ditanya lagi?\n"
        "Ketik angka (contoh: <code>60</code>):",
        reply_markup=kb_input("admin:jadwal"), parse_mode="HTML")


@router.message(States.ulang)
async def msg_ulang(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    try:
        menit = int((message.text or "").strip())
    except ValueError:
        await message.answer("Harus angka. Coba lagi:",
                             reply_markup=kb_input("admin:jadwal"))
        return
    if not (1 <= menit <= 1440):
        await message.answer("Antara 1 sampai 1440 menit. Coba lagi:",
                             reply_markup=kb_input("admin:jadwal"))
        return

    d = await state.get_data()
    kurang = [k for k in ("nama", "pertanyaan", "hari", "jam") if d.get(k) in (None, "")]
    if kurang:
        await state.clear()
        await message.answer(
            "Data belum lengkap (" + ", ".join(kurang) + "). Silakan ulangi dari menu "
            "📋 Jadwal Tugas.", reply_markup=_kb(), parse_mode="HTML")
        return
    await state.clear()
    pj.init_tabel()
    k = pj._kunci_aman(d.get("nama") or "tugas")
    with db.get_conn() as conn:
        ada = conn.execute("SELECT key FROM jadwal_tugas_aturan WHERE key=?",
                           (k,)).fetchone()
        tiap = 1 if (d.get("tiap_hari") or int(d.get("hari", 0)) == -1) else 0
        hari_simpan = 0 if tiap else int(d["hari"])
        if ada:
            conn.execute(
                "UPDATE jadwal_tugas_aturan SET nama=?, pertanyaan=?, hari=?, jam=?,"
                " ulang_menit=?, tiap_hari=?, updated_at=? WHERE key=?",
                (d["nama"], d["pertanyaan"], hari_simpan, d["jam"], menit, tiap,
                 db.now_str(), k))
        else:
            conn.execute(
                "INSERT INTO jadwal_tugas_aturan (key, nama, pertanyaan, hari, jam,"
                " ulang_menit, alur, teks_selesai, aktif, tiap_hari, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,1,?,?,?)",
                (k, d["nama"], d["pertanyaan"], hari_simpan, d["jam"], menit,
                 "ya_tidak", "{toko} sudah " + d["nama"].lower(), tiap,
                 db.now_str(), db.now_str()))

    await message.answer(
        f"✅ Tugas <b>{d['nama']}</b> disimpan.\n\n"
        f"{pj.HARI[int(d['hari'])]} {d['jam']} · ulang {menit} menit\n\n" + _teks(),
        reply_markup=_kb(),
        parse_mode="HTML")


@router.callback_query(F.data.startswith("jt:ubah:"))
async def cb_ubah(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 2)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    await state.clear()
    label_hari = ("Tiap hari" if int(r.get("tiap_hari") or 0)
                  else pj.HARI[int(r["hari"])])
    await _render(
        cb,
        f"<b>{r['nama']}</b>\n"
        f"{label_hari} {r['jam']} · ulang {r['ulang_menit']} menit\n"
        f"Status: {'aktif' if r['aktif'] else 'nonaktif'}\n\n"
        f"<i>{r['pertanyaan']}</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text=("⏸️ Nonaktifkan" if r["aktif"] else "▶️ Aktifkan"),
                callback_data=f"jt:toggle:{key}")],
            [InlineKeyboardButton(text="🗑️ Hapus tugas", callback_data=f"jt:hapus:{key}")],
            [InlineKeyboardButton(text="⬅️ Kembali", callback_data="admin:jadwal")],
        ]),
    )


@router.callback_query(F.data.startswith("jt:toggle:"))
async def cb_toggle(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 2)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    with db.get_conn() as conn:
        conn.execute("UPDATE jadwal_tugas_aturan SET aktif=?, updated_at=? WHERE key=?",
                     (0 if r["aktif"] else 1, db.now_str(), key))
    await cb.answer("Dinonaktifkan" if r["aktif"] else "Diaktifkan")
    await _render(cb, _teks(), _kb())


@router.callback_query(F.data.startswith("jt:hapus:"))
async def cb_hapus(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 2)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    if key in pj.TAK_BISA_HAPUS:
        await cb.answer(
            f"{r['nama']} adalah fitur inti — bisa dinonaktifkan, tidak bisa dihapus.",
            show_alert=True)
        return
    with db.get_conn() as conn:
        conn.execute("DELETE FROM jadwal_tugas_aturan WHERE key=?", (key,))
    await cb.answer(f"{r['nama']} dihapus")
    await _render(cb, _teks(), _kb())
