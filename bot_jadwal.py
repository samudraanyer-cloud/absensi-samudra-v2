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
    ubah_nama = State()
    ubah_pertanyaan = State()
    ubah_teks_selesai = State()
    ubah_jam = State()
    ubah_ulang = State()


HARI_PENDEK = ("Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min")
ALUR_LABEL = {"ya_tidak": "Ya/Tidak", "tinta": "Cek tinta",
              "tutup_toko": "Checklist 6 komponen",
              "materai": "Stok materai",
              "stok_opname": "Stok opname (Sudah → konfirmasi)"}


def _teks() -> str:
    rows = pj.daftar()
    if not rows:
        return ("<b>📣 Broadcast Channel</b>\n\n"
                "<i>Broadcast satu kali atau tugas berulang.</i>\n\n"
                "Belum ada tugas.")
    return ("<b>📣 Broadcast Channel</b>\n\n"
            "<i>Broadcast satu kali atau tugas berulang.</i>\n\n"
            f"Total {len(rows)} tugas")


def _teks_daftar() -> str:
    rows = pj.daftar()
    if not rows:
        return "<b>🔁 TUGAS Berulang</b>\n\nBelum ada tugas."
    baris = ["<b>🔁 TUGAS Berulang</b>", ""]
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
    rows = [
        [InlineKeyboardButton(text="📄 Tugas sekali", callback_data="jt:sekali")],
        [InlineKeyboardButton(text="🔁 TUGAS Berulang", callback_data="jt:berulang")],
        [InlineKeyboardButton(text="⬅️ Kembali", callback_data="admin:home")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _kb_daftar() -> InlineKeyboardMarkup:
    rows = []
    for r in pj.daftar():
        rows.append([InlineKeyboardButton(
            text=f"✏️ {r['nama']}", callback_data=f"jt:ubah:{r['key']}")])
    rows.append([InlineKeyboardButton(text="➕ Tambah tugas", callback_data="jt:tambah")])
    rows.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data="jt:bc")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "admin:jadwal")
async def cb_jadwal(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks(), _kb())


@router.callback_query(F.data == "jt:bc")
async def cb_bc(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    import fitur as _fitur
    sekali_on = _fitur.aktif("bc_sekali")
    rutin_on = _fitur.aktif("bc_rutin")
    if not sekali_on and not rutin_on:
        await cb.answer("Broadcast dimatikan di Setting.", show_alert=True)
        await _render(
            cb,
            "<b>📣 Broadcast Channel</b>\n\nBroadcast dimatikan di Setting.",
            InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Kembali", callback_data="admin:jadwal")],
            ]),
        )
        return
    rows = []
    if sekali_on:
        rows.append([InlineKeyboardButton(text="📄 Tugas sekali", callback_data="jt:sekali")])
    if rutin_on:
        rows.append([InlineKeyboardButton(text="🔁 TUGAS Berulang", callback_data="jt:berulang")])
    rows.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data="admin:jadwal")])
    await _render(
        cb,
        "<b>📣 Broadcast Channel</b>\n\nPilih jenis broadcast:",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data == "jt:sekali")
async def cb_sekali(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    rows = [
        [InlineKeyboardButton(text="➕ Tambah tugas sekali", callback_data="admin:notice")],
        [InlineKeyboardButton(text="⬅️ Kembali", callback_data="jt:bc")],
    ]
    await _render(
        cb,
        "<b>📄 Tugas sekali</b>\n\nBroadcast satu kali lewat menu notice.",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data == "jt:berulang")
async def cb_berulang(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks_daftar(), _kb_daftar())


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
        f"{pj.HARI[int(d['hari'])]} {d['jam']} · ulang {menit} menit\n\n" + _teks_daftar(),
        reply_markup=_kb_daftar(),
        parse_mode="HTML")


def _parse_jam(teks: str) -> str | None:
    """Normalisasi jam ke HH:MM; terima HH.MM dan bentuk 2059."""
    s = (teks or "").strip().replace(".", ":")
    if ":" not in s and s.isdigit() and len(s) in (3, 4):
        s = s[:-2] + ":" + s[-2:]
    if not re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", s):
        return None
    jam, menit = s.split(":")
    return f"{int(jam):02d}:{menit}"


def _label_hari(r: Dict[str, Any]) -> str:
    return ("Tiap hari" if int(r.get("tiap_hari") or 0)
            else pj.HARI[int(r["hari"])])


def _teks_ubah(r: Dict[str, Any]) -> str:
    """Layar edit: ringkas nilai tugas yang sedang diubah."""
    key = r["key"]
    baris = [
        "<b>✏️ Edit tugas</b>",
        "",
        f"<b>{r['nama']}</b>",
        f"🗓️ Hari: {_label_hari(r)}",
        f"⏰ Jam: {r['jam']}",
        f"🔁 Ulang: {r['ulang_menit']} menit",
        f"🧭 Alur: {ALUR_LABEL.get(r.get('alur'), r.get('alur'))}",
        f"Status: {'aktif' if r['aktif'] else 'nonaktif'}",
        "",
        f"❓ <i>{r['pertanyaan']}</i>",
        f"💬 <i>{r.get('teks_selesai') or '-'}</i>",
    ]
    if key in pj.TAK_BISA_HAPUS:
        baris += ["", "<i>ⓘ Tugas ini tidak bisa dihapus; perubahan jam "
                      "langsung dipakai modul pengirimnya.</i>"]
    return "\n".join(baris)


def _kb_ubah(r: Dict[str, Any]) -> InlineKeyboardMarkup:
    """Tombol per bidang pada layar edit."""
    key = r["key"]
    rows = [
        [InlineKeyboardButton(text="📝 Nama tugas", callback_data=f"jt:e:nama:{key}")],
        [InlineKeyboardButton(text="❓ Pertanyaan", callback_data=f"jt:e:tanya:{key}")],
        [InlineKeyboardButton(text="💬 Teks setelah selesai",
                              callback_data=f"jt:e:selesai:{key}")],
        [InlineKeyboardButton(text="🗓️ Hari", callback_data=f"jt:e:hari:{key}")],
        [InlineKeyboardButton(text="⏰ Jam kirim (HH:MM)", callback_data=f"jt:e:jam:{key}")],
        [InlineKeyboardButton(text="🔁 Ulang (N mnt)", callback_data=f"jt:e:ulang:{key}")],
        [InlineKeyboardButton(
            text=("⏸️ Nonaktifkan" if r["aktif"] else "▶️ Aktifkan"),
            callback_data=f"jt:toggle:{key}")],
    ]
    if key not in pj.TAK_BISA_HAPUS:
        rows.append([InlineKeyboardButton(text="🗑️ Hapus tugas",
                                          callback_data=f"jt:hapus:{key}")])
    rows.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data="jt:berulang")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _simpan_bidang(message: Message, state: FSMContext, kolom: str,
                         nilai: Any, label: str) -> None:
    """Simpan satu bidang ke tabel, lalu tampilkan lagi layar edit."""
    d = await state.get_data()
    key = str(d.get("key") or "")
    await state.clear()
    if not key:
        await message.answer("Sesi edit tidak dikenal. Silakan buka lagi dari "
                             "📋 Jadwal Tugas.", reply_markup=_kb())
        return
    with db.get_conn() as conn:
        cur = conn.execute(
            f"UPDATE jadwal_tugas_aturan SET {kolom}=?, updated_at=? WHERE key=?",
            (nilai, db.now_str(), key))
        terpengaruh = cur.rowcount
    r = pj.aturan(key)
    if not terpengaruh or not r:
        await message.answer("Tugas sudah tidak ada. Kembali ke daftar.",
                             reply_markup=_kb())
        return
    await message.answer(f"✅ {label} disimpan.", parse_mode="HTML")
    await message.answer(_teks_ubah(r), reply_markup=_kb_ubah(r), parse_mode="HTML")


async def _mulai_ubah(cb: CallbackQuery, state: FSMContext, key: str,
                      st: Any, judul: str, preview: str,
                      instruksi: str) -> None:
    """Simpan key ke state lalu tampilkan prompt masukan bidang."""
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    await state.clear()
    await state.update_data(key=key)
    await state.set_state(st)
    await _render(cb, f"<b>{judul}</b>\n\n{preview}\n\n{instruksi}",
                  kb_input("admin:jadwal"))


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
    await _render(cb, _teks_ubah(r), _kb_ubah(r))


@router.callback_query(F.data.startswith("jt:e:nama:"))
async def cb_e_nama(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 3)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    await _mulai_ubah(cb, state, key, States.ubah_nama,
                      "📝 Ubah nama tugas",
                      f"Sekarang: <i>{r['nama']}</i>",
                      "Ketik nama baru (minimal 3 karakter):")


@router.callback_query(F.data.startswith("jt:e:tanya:"))
async def cb_e_tanya(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 3)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    await _mulai_ubah(cb, state, key, States.ubah_pertanyaan,
                      "❓ Ubah pertanyaan",
                      f"Sekarang:\n<i>{r['pertanyaan']}</i>",
                      "Ketik pertanyaan baru (minimal 5 karakter):")


@router.callback_query(F.data.startswith("jt:e:selesai:"))
async def cb_e_selesai(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 3)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    await _mulai_ubah(cb, state, key, States.ubah_teks_selesai,
                      "💬 Ubah teks setelah selesai",
                      f"Sekarang:\n<i>{r.get('teks_selesai') or '-'}</i>",
                      "Ketik teks baru (minimal 3 karakter, "
                      "<code>{toko}</code> tetap dipakai sebagai nama toko):")


@router.callback_query(F.data.startswith("jt:e:jam:"))
async def cb_e_jam(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 3)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    await _mulai_ubah(cb, state, key, States.ubah_jam,
                      "⏰ Ubah jam kirim",
                      f"Jadwal sekarang: <i>{_label_hari(r)} {r['jam']}</i>\n"
                      f"(diulang tiap {r['ulang_menit']} menit bila belum dijawab)",
                      "Ketik jam baru (WIB), contoh <code>09:00</code> atau "
                      "<code>2059</code>:")


@router.callback_query(F.data.startswith("jt:e:ulang:"))
async def cb_e_ulang(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 3)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    await _mulai_ubah(cb, state, key, States.ubah_ulang,
                      "🔁 Ubah ulang",
                      f"Sekarang: <i>{r['ulang_menit']} menit</i>",
                      "Ketik angka menit baru (1–1440):")


@router.callback_query(F.data.startswith("jt:e:hari:"))
async def cb_e_hari(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    key = (cb.data or "").split(":", 3)[-1]
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    await state.clear()
    baris = [
        [InlineKeyboardButton(text="📆 Setiap hari", callback_data=f"jt:h:{key}:-1")],
        [InlineKeyboardButton(text=HARI_PENDEK[i], callback_data=f"jt:h:{key}:{i}")
         for i in (0, 1, 2, 3)],
        [InlineKeyboardButton(text=HARI_PENDEK[i], callback_data=f"jt:h:{key}:{i}")
         for i in (4, 5, 6)],
        [InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"jt:ubah:{key}")],
    ]
    await _render(cb, f"<b>🗓️ Pilih hari</b>\n\nSekarang: {_label_hari(r)}",
                  InlineKeyboardMarkup(inline_keyboard=baris))


@router.callback_query(F.data.startswith("jt:h:"))
async def cb_hari_ubah(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    bagian = (cb.data or "").split(":", 3)
    if len(bagian) != 4:
        await cb.answer("Hari tidak dikenal.")
        return
    key, teks_hari = bagian[2], bagian[3]
    try:
        hari = int(teks_hari)
    except ValueError:
        await cb.answer("Hari tidak dikenal.")
        return
    if hari != -1 and not (0 <= hari <= 6):
        await cb.answer("Hari tidak dikenal.")
        return
    r = pj.aturan(key)
    if not r:
        await cb.answer("Tugas tidak ditemukan.", show_alert=True)
        return
    nilai_hari = 0 if hari == -1 else hari
    tiap = 1 if hari == -1 else 0
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE jadwal_tugas_aturan SET hari=?, tiap_hari=?, updated_at=? WHERE key=?",
            (nilai_hari, tiap, db.now_str(), key))
    await cb.answer("Hari disimpan")
    r = pj.aturan(key)
    if not r:
        await _render(cb, _teks(), _kb())
        return
    await _render(cb, _teks_ubah(r), _kb_ubah(r))


@router.message(States.ubah_nama)
async def msg_ubah_nama(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    nama = (message.text or "").strip()
    if len(nama) < 3:
        await message.answer("Nama tugas terlalu pendek (minimal 3 karakter). "
                             "Coba lagi:", reply_markup=kb_input("admin:jadwal"))
        return
    await _simpan_bidang(message, state, "nama", nama, "Nama tugas")


@router.message(States.ubah_pertanyaan)
async def msg_ubah_pertanyaan(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    tanya = (message.text or "").strip()
    if len(tanya) < 5:
        await message.answer("Pertanyaan terlalu pendek (minimal 5 karakter). "
                             "Coba lagi:", reply_markup=kb_input("admin:jadwal"))
        return
    await _simpan_bidang(message, state, "pertanyaan", tanya, "Pertanyaan")


@router.message(States.ubah_teks_selesai)
async def msg_ubah_teks_selesai(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    teks = (message.text or "").strip()
    if len(teks) < 3:
        await message.answer("Teks terlalu pendek (minimal 3 karakter). Coba lagi:",
                             reply_markup=kb_input("admin:jadwal"))
        return
    if "{toko}" not in teks:
        teks = "{toko} " + teks
    await _simpan_bidang(message, state, "teks_selesai", teks,
                         "Teks setelah selesai")


@router.message(States.ubah_jam)
async def msg_ubah_jam(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    jam = _parse_jam(message.text or "")
    if not jam:
        await message.answer(
            "Jam harus bentuk <code>HH:MM</code> (mis. <code>09:00</code>). "
            "Coba lagi:", reply_markup=kb_input("admin:jadwal"), parse_mode="HTML")
        return
    await _simpan_bidang(message, state, "jam", jam, "Jam kirim")


@router.message(States.ubah_ulang)
async def msg_ubah_ulang(message: Message, state: FSMContext) -> None:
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
    await _simpan_bidang(message, state, "ulang_menit", menit, "Ulang (menit)")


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
    await _render(cb, _teks_daftar(), _kb_daftar())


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
    await _render(cb, _teks_daftar(), _kb_daftar())
