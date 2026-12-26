import load_env  # noqa: F401
import asyncio
import html as _html
import os
import json
import random
import re
import subprocess
import time as _jam_sistem
from types import SimpleNamespace
from datetime import date, datetime, timedelta, time
from typing import Any, Dict, Optional

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import database as db
import laporan as lap
import slip_pdf
import sistem

BOT_TOKEN = os.getenv("BOT_TOKEN", "ISI_BOT_TOKEN_ANDA")
CHANNEL_ID = int(os.getenv("CHANNEL_ID") or "0")
TEST_MODE = (os.getenv("TEST_MODE") or "1").strip().lower() in ("1", "true", "yes", "on")
TEST_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "channel-tertahan.log")

LOCAL_API_BASE_URL = os.getenv("LOCAL_API_BASE_URL", "http://192.168.1.10:8000")
SERVER_PUBLIC_URL = (os.getenv("SERVER_PUBLIC_URL") or LOCAL_API_BASE_URL).rstrip("/")
# Alamat dashboard web (port 8000). Panel admin lama (8010) sudah jadi sub-menu
# di dalamnya, jadi satu tautan cukup.
DASHBOARD_URL = os.getenv("DASHBOARD_URL") or (SERVER_PUBLIC_URL + "/dashboard")
URL_FITUR = (SERVER_PUBLIC_URL.rstrip("/") if SERVER_PUBLIC_URL else "http://127.0.0.1") + "/setup/fitur"
BOT_URL = (os.getenv("BOT_URL") or "https://t.me/SamudraAbsenbot").strip()
# Tautan deep-link: langsung membuka menu Bonus & Gaji di dalam bot.
LINK_BONUS = f"{BOT_URL}?start=bonus"

router = Router()


# Layar "Sistem" versi lama (hardware/software/status/backup/restart) sudah
# digantikan menu Monitoring. Handler ini didaftarkan LEBIH DULU supaya tombol
# lama di pesan yang masih tersimpan langsung membuka menu baru, bukan layar
# duplikat. Tidak menyentuh sys:cabang (kelola toko/bridge) dan sys:panduan:*.
sys_lama = {"sys:hardware", "sys:software", "sys:status_server", "sys:pusat",
            "sys:refresh", "sys:backup", "sys:backup_riwayat", "sys:restart"}


@router.callback_query(F.data.in_(sys_lama))
async def cb_sys_lama_ke_monitoring(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _mon_ringkasan(), _kb_mon_utama())


async def _noop_answer(*_args, **_kwargs) -> None:
    return None


class RegStates(StatesGroup):
    waiting_name = State()
    waiting_rename = State()


class AdminStates(StatesGroup):
    waiting_sal_type = State()
    waiting_sal_sched = State()
    waiting_sal_amount = State()
    waiting_new_emp_id = State()
    waiting_new_emp_name = State()
    waiting_new_emp_sal = State()
    waiting_bonus_target = State()
    # Kelola bonus: tambah / kurang / set saldo
    waiting_bonus_nominal = State()
    waiting_bonus_note = State()
    waiting_bonus_edit_nominal = State()
    waiting_bonus_edit_note = State()
    waiting_rule_value = State()
    waiting_shop_code = State()
    waiting_shop_name = State()
    waiting_shop_url = State()
    waiting_shop_ip = State()
    waiting_edit_shop_name = State()
    # Ubah data karyawan dengan ID tetap
    waiting_edit_name = State()
    waiting_edit_salary = State()
    # Perubahan hak akses terukur (opsi + alasan + frasa)
    waiting_role_option = State()
    waiting_role_reason = State()
    waiting_role_phrase = State()
    # Nonaktifkan karyawan terukur
    waiting_deactivate_phrase = State()
    # Input kasbon manual (admin)
    waiting_kasbon_nominal = State()
    waiting_kasbon_reason = State()
    # Nominal potongan kasbon saat menyusun slip (DRAFT)
    waiting_slip_potongan = State()
    # Nominal uang muka gaji (bukan kasbon) saat penyerahan lebih awal
    waiting_gaji_muka = State()
    # Koreksi kasbon yang salah input
    waiting_kasbon_edit_nominal = State()
    waiting_kasbon_edit_reason = State()
    # Libur manual (admin): pilih karyawan -> tanggal
    waiting_libur_tanggal = State()
    # Aturan lembur (admin)
    waiting_lembur_nominal = State()
    waiting_lembur_batas = State()
    # Absen manual (admin): karyawan -> tanggal -> jam -> alasan
    waiting_absen_manual_tanggal = State()
    waiting_absen_manual_jam = State()
    waiting_absen_manual_alasan = State()
    # Persetujuan di bot admin (tanpa dashboard)
    waiting_setuju_gaji = State()
    waiting_setuju_nama = State()
    waiting_setuju_pendaftaran = State()
    # Tambah server (Server Pusat)
    waiting_srv_nama = State()
    waiting_srv_ip = State()
    waiting_srv_port = State()
    # Laporan keuangan: rentang custom (ketik tgl-bulan-tahun)
    keu_custom_mulai = State()
    keu_custom_selesai = State()
    # Peringkat: rentang custom GerCep (ketik tgl-bulan-tahun)
    rank_rentang_mulai = State()
    rank_rentang_selesai = State()
    # Peringkat: rentang custom bonus (ketik tgl-bulan-tahun)
    rank_bonus_rentang_mulai = State()
    rank_bonus_rentang_selesai = State()
    # Riwayat kasbon: rentang tanggal INPUT kasbon (ketik tgl-bulan-tahun)
    kasbon_rentang_mulai = State()
    kasbon_rentang_selesai = State()
    # Laporan: rentang custom (ketik tgl 8 digit)
    lap_tgl_mulai = State()
    lap_tgl_selesai = State()
    # Monitoring: ubah ambang alert lewat pesan "suhu=70, ram=85, ..."
    waiting_alert = State()


def fmt_rp(val: int | float | None) -> str:
    return f"Rp {int(val or 0):,}".replace(",", ".")


GARIS = "━━━━━━━━━━"
SERVICE_NAME = "absensi-v2"


def fmt_rp_tanda(val: int | float | None) -> str:
    """Nominal bonus dengan tanda +/- yang benar (fmt_rp menghapus tanda minus)."""
    n = int(val or 0)
    tanda = "+" if n > 0 else ("-" if n < 0 else "")
    return f"{tanda}Rp {abs(n):,}".replace(",", ".")


async def kirim_ke_admin(bot: Bot, teks: str, reply_markup=None) -> int:
    """Kirim pesan ke semua admin yang punya akun Telegram. Return jumlah terkirim."""
    terkirim = 0
    for adm in db.list_employees():
        if adm.get("role") != "admin" or not adm.get("telegram_id"):
            continue
        try:
            await bot.send_message(int(adm["telegram_id"]), teks,
                                   reply_markup=reply_markup, parse_mode="HTML")
            terkirim += 1
        except Exception:  # noqa: BLE001 - admin mungkin memblokir bot
            pass
    return terkirim


def channel_aktif() -> bool:
    return bool(CHANNEL_ID) and not TEST_MODE


def _delete_channel_error_kind(exc: Exception) -> str:
    """Klasifikasi error delete Telegram: gone=aman dihapus dari DB, transient=coba lagi."""
    msg = str(exc or "").lower()
    gone_tokens = (
        "message to delete not found",
        "message can't be deleted",
        "message cant be deleted",
        "message_id_invalid",
        "message identifier is not specified",
        "message identifier isn't specified",
        "message to be deleted not found",
    )
    if any(tok in msg for tok in gone_tokens):
        return "gone"
    return "transient"


async def hapus_pesan_channel(bot: Bot, msg_id: int, *, konteks: str = "") -> str:
    """Hapus pesan channel. Return: deleted|gone|transient|skipped."""
    if not channel_aktif():
        return "skipped"
    try:
        mid = int(msg_id)
    except (TypeError, ValueError):
        return "gone"
    if mid <= 0:
        return "gone"
    try:
        await bot.delete_message(CHANNEL_ID, mid)
        return "deleted"
    except Exception as exc:  # noqa: BLE001
        kind = _delete_channel_error_kind(exc)
        label = konteks or "channel"
        print(
            f"[channel] delete {label} msg={mid} {kind}: {type(exc).__name__}: {exc}",
            flush=True,
        )
        return kind


async def kirim_channel(bot: Bot, teks: str, parse_mode: str = "HTML", reply_markup=None,
                        senyap: bool = False):
    """Kirim ke channel. `senyap=True` = tanpa bunyi notifikasi (dipakai saat susulan)."""
    if not CHANNEL_ID:
        return None
    if TEST_MODE:
        try:
            with open(TEST_LOG, "a", encoding="utf-8") as fh:
                fh.write(f"[{db.now_str()}] TERTAHAN (mode uji): {teks[:350]}\n")
        except OSError:
            pass
        return None
    return await bot.send_message(CHANNEL_ID, teks, parse_mode=parse_mode,
                                  reply_markup=reply_markup,
                                  disable_notification=senyap)


HARI_ID = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")


def teks_jadwal_gaji(emp: Dict[str, Any]) -> str:
    """Jadwal gajian dalam bahasa manusia: 'Bulanan tgl 6', 'Mingguan tiap Jumat'."""
    tipe = (emp.get("salary_type") or "bulanan").strip().lower()
    jadwal = str(emp.get("salary_schedule") or "").strip()
    if tipe == "harian":
        return "Harian (dibayar tiap hari)"
    if tipe == "mingguan":
        nama = {"senin": "Senin", "selasa": "Selasa", "rabu": "Rabu", "kamis": "Kamis",
                "jumat": "Jumat", "jum'at": "Jumat", "sabtu": "Sabtu", "minggu": "Minggu"}
        hari = nama.get(jadwal.lower(), jadwal)
        return f"Mingguan tiap {hari}" if hari else "Mingguan"
    if jadwal.isdigit():
        return f"Bulanan tgl {int(jadwal)}"
    return f"Bulanan tgl {jadwal}" if jadwal else "Bulanan"


def nama_hari_id(tgl) -> str:
    """Nama hari Bahasa Indonesia untuk tanggal (WIB)."""
    return HARI_ID[tgl.weekday()]


def _gabung_nama(nama_list: list) -> str:
    """'<b>A</b> & <b>B</b>' — dipakai saat lebih dari satu orang libur di hari yang sama."""
    tebal = [f"<b>{n}</b>" for n in nama_list if n]
    if not tebal:
        return ""
    if len(tebal) == 1:
        return tebal[0]
    return ", ".join(tebal[:-1]) + " & " + tebal[-1]


def _teks_libur_channel(nama: str, besok_hari: str | None = None) -> str:
    """Teks pengumuman libur di channel (satu nama)."""
    return _teks_libur_channel_multi([nama], besok_hari)


def _teks_libur_channel_multi(nama_list: list, besok_hari: str | None = None) -> str:
    """Teks pengumuman libur di channel; mendukung beberapa nama sekaligus."""
    gabung = _gabung_nama(nama_list)
    if not gabung:
        return ""
    if besok_hari:
        return (f"🌙 Besok ({besok_hari}) {gabung} libur ✅\n"
                f"Yang masuk besok: jangan tidur kemalaman, besok kalian yang jaga 💪")
    return (f"🏖️ {gabung} libur hari ini ✅\n"
            f"Yang masuk hari ini: semangat bestie, hari ini kalian yang diandalkan 💪")


def _teks_libur_tanggal(tanggal: str, besok_hari: str | None = None) -> str:
    """Teks pengumuman channel berisi SEMUA karyawan yang libur pada tanggal itu."""
    try:
        rows = db.libur_hari(tanggal) or db.libur_tercatat(tanggal)
    except Exception:  # noqa: BLE001
        rows = []
    return _teks_libur_channel_multi([r.get("full_name") or r.get("emp_id") for r in rows],
                                     besok_hari)


async def ganti_pesan_libur(bot: Bot, teks: str, senyap: bool = False):
    """Hapus pesan status libur sebelumnya di channel, lalu kirim yang baru."""
    lama = db.get_channel_libur()
    if lama and lama.get("channel_msg_id"):
        try:
            await bot.delete_message(CHANNEL_ID, int(lama["channel_msg_id"]))
        except Exception:  # noqa: BLE001 - mungkin sudah dihapus manual
            pass
        db.clear_channel_libur()

    pesan = await kirim_channel(bot, teks, senyap=senyap)
    return getattr(pesan, "message_id", None)


async def _get_emp_or_notify(target: Message | CallbackQuery) -> Optional[Dict[str, Any]]:
    emp = db.get_employee_by_tg(target.from_user.id)
    if not emp:
        msg = "Akun Telegram Anda belum terhubung ke karyawan aktif di Absensi Samudra. Tekan /start."
        if isinstance(target, CallbackQuery):
            await target.answer(msg, show_alert=True)
        else:
            await target.answer(msg)
        return None
    return emp


async def _get_admin_or_notify(target: Message | CallbackQuery) -> Optional[Dict[str, Any]]:
    emp = await _get_emp_or_notify(target)
    if not emp:
        return None
    if emp.get("role") != "admin":
        msg = "Menu ini khusus untuk Admin."
        if isinstance(target, CallbackQuery):
            await target.answer(msg, show_alert=True)
        else:
            await target.answer(msg)
        return None
    return emp


def kb_dua_kolom(pasangan: list) -> InlineKeyboardMarkup:
    """Tombol kanan-kiri: tiap baris 2 tombol sejajar (kiri, kanan).

    Entri: (teks_kiri, data_kiri, teks_kanan, data_kanan). Bila tombol kanan
    None, tombol kiri dibuat selebar baris sendiri (baris terakhir ganjil).
    Entri 2 nilai (teks, data) juga diterima = satu tombol selebar baris.
    """
    rows = []
    for entri in pasangan:
        if len(entri) == 2:
            kiri_t, kiri_d, kanan_t, kanan_d = entri[0], entri[1], None, None
        else:
            kiri_t, kiri_d, kanan_t, kanan_d = entri[:4]
        baris = [InlineKeyboardButton(text=kiri_t, callback_data=kiri_d)]
        if kanan_t and kanan_d:
            baris.append(InlineKeyboardButton(text=kanan_t, callback_data=kanan_d))
        rows.append(baris)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_main(emp: Dict[str, Any]) -> InlineKeyboardMarkup:
    """Menu utama karyawan. Tombol mengikuti toggle fitur opsional.

    Absen & Ganti Nama selalu ada. Pasangan 2 kolom hanya dibuat bila kedua
    tombolnya tersedia; bila salah satu mati, sisanya jadi selebar baris.
    """
    import fitur as _fitur

    def _tombol(teks: str, data: str):
        return InlineKeyboardButton(text=teks, callback_data=data)

    rows = [[_tombol("📍 Absen", "menu:absen")],
            [_tombol("🚶 Pindah Jaga", "pj:menu")]]
    pasangan = []
    if _fitur.aktif("bonus"):
        bonus = _tombol("🎁 Bonus & Peringkat", "menu:bonus")
    elif _fitur.aktif("peringkat"):
        bonus = _tombol("🏆 Peringkat", "admin:ranking")
    else:
        bonus = None
    kasbon = _tombol("💸 Kasbon", "menu:kasbon") if _fitur.aktif("kasbon") else None
    libur = _tombol("🏖️ Libur", "menu:libur") if _fitur.aktif("libur") else None
    lembur = _tombol("🌙 Lembur", "menu:lembur") if _fitur.aktif("lembur") else None
    ganti = _tombol("👤 Ganti Nama", "menu:ubah_data")
    for kiri, kanan in ((bonus, kasbon), (libur, lembur), (ganti, None)):
        if kiri and kanan:
            pasangan.append((kiri.text, kiri.callback_data, kanan.text, kanan.callback_data))
        elif kiri:
            pasangan.append((kiri.text, kiri.callback_data))
        elif kanan:
            pasangan.append((kanan.text, kanan.callback_data))
    rows.extend(kb_dua_kolom(pasangan).inline_keyboard)
    if emp.get("role") == "admin":
        rows.append([InlineKeyboardButton(text="🛡️➡️ Panel Admin", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_back(target: str = "home") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="↩️ Kembali", callback_data=f"back:{target}")]]
    )


def kb_kasbon_reason(target: str = "admin:kasbon") -> InlineKeyboardMarkup:
    """Keyboard langkah keterangan kasbon: boleh dilewati."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⏭️ Kosongkan",
                                  callback_data="kasbon:skip_reason")],
            [
                InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
                InlineKeyboardButton(text="↩️ Kembali", callback_data=f"back:{target}"),
            ],
        ]
    )


def kb_input(target: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
                InlineKeyboardButton(text="↩️ Kembali", callback_data=f"back:{target}"),
            ]
        ]
    )


async def _render(target: Message | CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup) -> None:
    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=reply_markup, parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            # Tekan dobel / konten sama: Telegram menolak "message is not modified".
            if "not modified" not in str(exc).lower():
                raise
        await _jawab(target)
    else:
        await target.answer(text, reply_markup=reply_markup, parse_mode="HTML")


async def _jawab(cb: CallbackQuery, teks: str = "") -> None:
    """cb.answer() yang tahan query kedaluwarsa (tombol lama)."""
    try:
        await cb.answer(teks)
    except Exception:  # noqa: BLE001
        pass


async def show_home(target: Message | CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    emp = db.get_employee_by_tg(target.from_user.id)
    if not emp:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📝 Daftar Absensi", callback_data="reg:start")],
                [InlineKeyboardButton(text="🤖 Buka Bot", url=BOT_URL)],
            ]
        )
        text = teks_sambutan()
        await _render(target, text, kb)
        return

    text = (
        "<b>🏠 Absensi Samudra</b>\n"
        f"{GARIS}\n"
        f"Nama  : <b>{emp['full_name']}</b>\n"
        f"ID    : <code>{emp['emp_id']}</code>\n"
        f"Bonus : <b>{fmt_rp(emp['bonus_balance']).lstrip('+')}</b>\n\n"
        "<b>Cara absen</b>\n"
        "1. Tekan <b>📍 Absen</b>.\n"
        "2. Pilih toko tempat Anda berada.\n"
        "3. Absen sah hanya dari <b>WiFi toko</b> itu.\n\n"
        "Pilih menu:"
    )
    await _render(target, text, kb_main(emp))


def teks_sambutan() -> str:
    """Pesan sambutan + tata cara absen untuk pengguna yang belum terdaftar."""
    return (
        f"<b>Selamat Datang di Absensi Samudra</b>\n"
        f"Bot resmi: {BOT_URL}\n\n"
        "Nomor Telegram Anda belum terdaftar. Silakan tekan <b>📝 Daftar Absensi</b>, "
        "lalu tunggu Admin mengaitkan akun Anda ke ID karyawan.\n\n"
        "<b>Tata cara absen:</b>\n"
        "1. <b>Sudah daftar absen</b> — akun Telegram Anda sudah dikaitkan Admin ke ID karyawan.\n"
        "2. <b>Lokasi absen di toko</b> dan HP terhubung ke <b>WiFi toko</b>; lokasi terbaca otomatis "
        "dari jaringan, jadi absen dari luar toko akan tercatat \"dari tempat lain\".\n"
        "3. Buka menu <b>📍 Absen</b> lalu tekan <b>Absen Sekarang</b> — jam masuk dan bonus langsung muncul.\n\n"
        "<i>Belum terdaftar? Tekan tombol di bawah ini.</i>"
    )


# Deep link (?start=bonus / ?start=approve) HARUS didaftarkan lebih dulu:
# aiogram memakai handler pertama yang cocok, dan CommandStart() biasa juga
# cocok untuk /start bertoken -- itu sebabnya dulu selalu jatuh ke beranda.
@router.message(CommandStart(deep_link=True))
async def cmd_start_deep(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Shortcut: t.me/<bot>?start=approve langsung membuka Daftar Masuk (khusus Admin)."""
    payload = (command.args or "").strip().lower()
    if payload in {"bonus", "gaji"}:
        await state.clear()
        emp = db.get_employee_by_tg(message.from_user.id)
        if not emp:
            await message.answer(
                "Akun Anda belum terdaftar. Tekan /start lalu pilih 📝 Daftar Absensi.",
                reply_markup=kb_back("home"))
            return
        await message.answer(
            "<b>💰 Bonus & Penggajian</b>\n\n"
            f"Saldo bonus Anda saat ini: <b>{fmt_rp(emp.get('bonus_balance'))}</b>\n\n"
            "Pilih informasi yang ingin dilihat:",
            reply_markup=kb_menu_bonus(), parse_mode="HTML")
        return
    if payload in {"approve", "approval", "daftar", "masuk", "reg"}:
        await state.clear()
        emp = db.get_employee_by_tg(message.from_user.id)
        if not emp or emp.get("role") != "admin":
            await message.answer("Shortcut ini khusus Admin.", reply_markup=kb_back("home"))
            return
        await _render(message, _teks_persetujuan(), _kb_persetujuan())
        return
    await show_home(message, state)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await show_home(message, state)


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    """/menu -- ringkasan monitoring untuk admin, menu biasa untuk karyawan."""
    await show_home(message, state)


@router.message(Command("approve", "daftar", "masuk"))
async def cmd_approve(message: Message, state: FSMContext) -> None:
    """Perintah cepat untuk membuka Daftar Masuk tanpa masuk menu admin."""
    await state.clear()
    emp = db.get_employee_by_tg(message.from_user.id)
    if not emp or emp.get("role") != "admin":
        await message.answer("Perintah ini khusus Admin.")
        return
    await _render(message, _teks_persetujuan(), _kb_persetujuan())


def _teks_setuju_bot() -> str:
    """Ringkasan yang menunggu persetujuan, untuk bot admin."""
    with db.get_conn() as conn:
        gaji = [dict(r) for r in conn.execute(
            """SELECT p.id, p.emp_id, p.period_label, p.net_salary, e.full_name
               FROM payrolls p LEFT JOIN employees e ON e.emp_id = p.emp_id
               WHERE p.accept_status = 'pending' ORDER BY p.id DESC""").fetchall()]
    nama = db.list_name_requests("pending")
    reg = db.list_registrations("pending")
    teks = ("<b>✅ Persetujuan</b>\n"
            f"{GARIS}\n"
            f"Terima gaji    : <b>{len(gaji)}</b>\n"
            f"Ubah nama      : <b>{len(nama)}</b>\n"
            f"Pendaftaran    : <b>{len(reg)}</b>\n")
    if not (gaji or nama or reg):
        return teks + "\n<i>Tidak ada yang menunggu persetujuan.</i>"
    if gaji:
        teks += "\n<b>Gaji menunggu diterima</b>\n"
        for g in gaji:
            teks += (f"• <b>{g['full_name'] or g['emp_id']}</b> — "
                     f"{fmt_rp(g['net_salary']).lstrip('+')} ({g['period_label']})\n")
    if nama:
        teks += "\n<b>Ubah nama menunggu</b>\n"
        for r in nama:
            teks += f"• <b>#{r['id']}</b> {r['old_name']} → <b>{r['new_name']}</b>\n"
    if reg:
        teks += "\n<b>Pendaftaran menunggu</b>\n"
        for r in reg:
            teks += (f"• <b>#{r['id']}</b> {r['submitted_name']} "
                     f"(<code>{r['telegram_id']}</code>)\n")
    teks += "\n<i>Tekan tombol untuk memproses.</i>"
    return teks


def _kb_setuju_bot() -> InlineKeyboardMarkup:
    with db.get_conn() as conn:
        gaji = [dict(r) for r in conn.execute(
            """SELECT p.id, p.emp_id FROM payrolls p
               WHERE p.accept_status = 'pending' ORDER BY p.id DESC""").fetchall()]
    nama = db.list_name_requests("pending")
    reg = db.list_registrations("pending")
    rows = []
    for g in gaji:
        rows.append([InlineKeyboardButton(
            text=f"✅ Ajak terima gaji {g['emp_id']}"[:26],
            callback_data=f"setuju:gaji:{g['id']}")])
    for r in nama:
        rows.append([
            InlineKeyboardButton(text=f"✅ Nama #{r['id']}", callback_data=f"name:acc:{r['id']}"),
            InlineKeyboardButton(text=f"❌ Nama #{r['id']}", callback_data=f"name:rej:{r['id']}"),
        ])
    for r in reg:
        rows.append([
            InlineKeyboardButton(text=f"🔗 Kaitkan #{r['id']}"[:24],
                                 callback_data=f"reg:link:{r['id']}"),
            InlineKeyboardButton(text=f"❌ Tolak #{r['id']}", callback_data=f"reg:rej:{r['id']}"),
        ])
    rows.append([
        InlineKeyboardButton(text="🔄 Muat Ulang", callback_data="setuju:muat"),
        InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "setuju:muat")
async def cb_setuju_muat(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_setuju_bot(), _kb_setuju_bot())


@router.callback_query(F.data.startswith("setuju:gaji:"))
async def cb_setuju_gaji(cb: CallbackQuery) -> None:
    """Admin mengajak karyawan menerima gaji: tombol Terima Gaji dikirim otomatis."""
    if not await _get_admin_or_notify(cb):
        return
    pid = int(cb.data.split(":")[2])
    with db.get_conn() as conn:
        row = conn.execute(
            """SELECT p.*, e.full_name, e.telegram_id FROM payrolls p
               LEFT JOIN employees e ON e.emp_id = p.emp_id WHERE p.id = ?""",
            (pid,)).fetchone()
    if not row:
        await cb.answer("Data gaji tidak ditemukan.", show_alert=True)
        return
    if row["accept_status"] != "pending":
        await cb.answer("Gaji ini sudah diproses.", show_alert=True)
        return
    if not row["telegram_id"]:
        await cb.answer("Karyawan belum terhubung ke Telegram.", show_alert=True)
        return
    try:
        await cb.bot.send_message(
            int(row["telegram_id"]),
            "<b>Pemberitahuan Gaji</b>\n"
            f"{GARIS}\n"
            f"Periode : <b>{row['period_label']}</b>\n"
            f"Total   : <b>{fmt_rp(row['net_salary']).lstrip('+')}</b>\n\n"
            "Tekan tombol di bawah setelah gaji Anda terima.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Terima Gaji",
                                     callback_data=f"gaji:terima:{pid}")
            ]]),
            parse_mode="HTML",
        )
    except Exception as exc:  # noqa: BLE001
        await cb.answer(f"Gagal kirim ke karyawan: {str(exc)[:120]}", show_alert=True)
        return
    await cb.answer("Tombol Terima Gaji terkirim")
    await _render(cb, _teks_setuju_bot(), _kb_setuju_bot())


@router.message(Command("setuju", "menunggu"))
async def cmd_setuju(message: Message, state: FSMContext) -> None:
    """Buka daftar persetujuan langsung dari bot admin, tanpa dashboard."""
    await state.clear()
    emp = db.get_employee_by_tg(message.from_user.id)
    if not emp or emp.get("role") != "admin":
        await message.answer("Perintah ini khusus Admin.")
        return
    await message.answer(_teks_setuju_bot(), reply_markup=_kb_setuju_bot(),
                         parse_mode="HTML")


@router.callback_query(F.data == "input:batal")
async def cb_input_batal(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await show_home(cb, state)


@router.callback_query(F.data == "back:home")
async def cb_back_home(cb: CallbackQuery, state: FSMContext) -> None:
    await show_home(cb, state)


# ---------------- PENDAFTARAN ----------------
async def _cek_anggota_channel(bot: Bot, tg_id: int) -> bool:
    if not CHANNEL_ID:
        return True
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_ID, user_id=tg_id)
        return member.status in ("creator", "administrator", "member", "restricted")
    except Exception:
        return False


@router.callback_query(F.data == "reg:start")
async def cb_reg_start(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(RegStates.waiting_name)
    await _render(
        cb,
        "<b>Pendaftaran Absensi Samudra</b>\n\nSilakan masukkan <b>Nama Lengkap</b> Anda:",
        kb_input("home"),
    )


@router.message(RegStates.waiting_name)
async def msg_reg_name(message: Message, state: FSMContext) -> None:
    nama = (message.text or "").strip()
    if len(nama) < 3:
        await message.answer("Nama minimal 3 karakter. Silakan masukkan kembali:", reply_markup=kb_input("home"))
        return

    if not await _cek_anggota_channel(message.bot, message.from_user.id):
        await state.clear()
        await message.answer(
            "<b>Pendaftaran Belum Dapat Diproses</b>\n\n"
            "Bergabunglah ke channel Absensi Samudra terlebih dahulu, lalu tekan /start untuk mendaftar.",
            reply_markup=kb_back("home"),
            parse_mode="HTML",
        )
        return

    tg_id = message.from_user.id
    tg_name = message.from_user.full_name or nama
    ts = db.now_str()

    with db.get_conn() as conn:
        akun = conn.execute(
            "SELECT emp_id, full_name FROM employees WHERE telegram_id = ? AND is_active = 1",
            (tg_id,),
        ).fetchone()
        if akun:
            await state.clear()
            await message.answer(
                f"Selamat! Akun Anda sudah terdaftar di <b>Absensi Samudra</b> sebagai "
                f"<b>{akun['full_name']}</b> (<code>{akun['emp_id']}</code>).",
                reply_markup=kb_back("home"),
                parse_mode="HTML",
            )
            return

        menunggu = conn.execute(
            "SELECT id, submitted_name FROM registrations WHERE telegram_id = ? AND status = 'pending'",
            (tg_id,),
        ).fetchone()
        if menunggu:
            await state.clear()
            await message.answer(
                f"Pendaftaran atas nama <b>{menunggu['submitted_name']}</b> sedang menunggu pengaitan ID oleh Admin.",
                reply_markup=kb_back("home"),
                parse_mode="HTML",
            )
            return

        cur = conn.execute(
            """
            INSERT INTO registrations (telegram_id, telegram_name, submitted_name, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
            """,
            (tg_id, tg_name, nama, ts),
        )
        new_reg_id = int(cur.lastrowid or 0)
        conn.commit()

    await state.clear()
    await message.answer(
        "<b>Pendaftaran Terkirim</b>\n\n"
        f"Nama : <b>{nama}</b>\n\n"
        "Menunggu Admin mengaitkan akun Anda ke ID karyawan yang tersedia. Tekan /start setelah selesai.",
        reply_markup=kb_back("home"),
        parse_mode="HTML",
    )

    # Admin langsung dapat tombol aksi — tidak perlu membuka dashboard/menu.
    kb_adm = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Setujui & Kaitkan",
                                  callback_data=f"reg:link:{new_reg_id}")],
            [InlineKeyboardButton(text="❌ Tolak", callback_data=f"reg:rej:{new_reg_id}")],
        ]
    )
    for adm in db.list_employees():
        if adm.get("role") == "admin" and adm.get("telegram_id"):
            try:
                await message.bot.send_message(
                    adm["telegram_id"],
                    "<b>📥 Pendaftaran Baru — perlu dikaitkan</b>\n\n"
                    f"Nama     : <b>{nama}</b>\n"
                    f"Telegram : {tg_name} (<code>{tg_id}</code>)\n"
                    f"Nomor    : <b>#{new_reg_id}</b>\n\n"
                    "Tekan <b>🔗 Kaitkan</b> di bawah untuk memilih ID karyawan, "
                    "tanpa membuka dashboard.",
                    reply_markup=kb_adm,
                    parse_mode="HTML",
                )
            except Exception:
                pass


# ---------------- MENU ABSEN & NOTIFIKASI CHANNEL ----------------
@router.callback_query(F.data == "menu:absen")
async def cb_menu_absen(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    # Satu tombol per toko: agen toko di jaringan lokal masing-masing yang
    # memverifikasi lokasi, jadi HP cukup membuka IP toko tempat ia berada.
    toko_aktif = [t for t in db.list_shops(aktif_saja=True)
                  if (t.get("agent_url") or "").strip() and t.get("shop_code") != "TEMPAT_LAIN"]
    rows = [
        [InlineKeyboardButton(
            text=f"🏪 Absen di {t['shop_name']}",
            url=f"{t['agent_url'].rstrip('/')}/api/absen?emp_id={emp['emp_id']}")]
        for t in toko_aktif
    ]
    if not rows:
        rows = [[InlineKeyboardButton(text="🌐 Buka Halaman Absen",
                                      url=f"{SERVER_PUBLIC_URL}/api/absen-lokasi?emp_id={emp['emp_id']}")]]
    # Uji koneksi: aman dipakai di luar jam absen, tidak mencatat apa pun.
    if toko_aktif:
        baris_uji = [InlineKeyboardButton(
            text=f"🧪 Test {t['shop_name']}",
            url=f"{t['agent_url'].rstrip('/')}/api/absen-tes"
                f"?emp_id={emp['emp_id']}&toko={t['shop_code']}")
            for t in toko_aktif][:2]
        rows.append(baris_uji)
    rows.append([InlineKeyboardButton(text="📜 Riwayat Absen", callback_data="absen:riwayat")])
    rows.append([InlineKeyboardButton(text="🏠 Menu Absen", callback_data="back:home")])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    rules = db.get_bonus_rules()
    now = db.now_wib()
    buka, pesan_jendela = db.is_within_attendance_window(now, rules)
    jam_wd = f"{rules['window_start_wd'][:5]}–{rules['window_end_wd'][:5]}"
    jam_sun = f"{rules['window_start_sun'][:5]}–{rules['window_end_sun'][:5]}"
    status = (f"🟢 <b>Dibuka</b> — absen sekarang pukul {now.strftime('%H:%M')} WIB"
              if buka else
              f"🔴 <b>Ditutup</b> — sekarang pukul {now.strftime('%H:%M')} WIB")
    await _render(
        cb,
        "<b>📍 Absen</b>\n"
        f"{GARIS}\n"
        f"{status}\n"
        f"Jam absen Senin–Sabtu : <b>{jam_wd} WIB</b>\n"
        f"Jam absen Minggu      : <b>{jam_sun} WIB</b>\n\n"
        "Pilih <b>toko tempat Anda berada sekarang</b>. Tombol hanya bisa dibuka dari "
        "<b>WiFi toko</b> tersebut — bila dibuka dari luar, absen <b>ditolak</b>.\n\n"
        "<i>Di luar jam di atas absen tidak berlaku. Bila terlewat, hubungi admin "
        "untuk dicatat lewat Absen Manual.</i>\n\n"
        "🧪 <b>Test Absen</b> — untuk memastikan HP Anda benar-benar bisa absen "
        "(boleh dicoba kapan saja, di luar jam absen). Hasil uji <b>tidak</b> "
        "dicatat dan <b>tidak</b> dikirim ke channel.",
        kb,
    )


async def bersihkan_channel_sebelum_absen(bot: Bot, hari_ini: str) -> None:
    """Saat muncul absen hari baru: hapus daftar absen & apresiasi hari sebelumnya.

    Hanya dijalankan sekali per pergantian hari (penanda disimpan di app_state).
    Penanda diset hanya bila channel aktif dan pembersihan dicoba.
    """
    penanda = f"bersih_channel:{hari_ini}"
    if db.get_app_state(penanda):
        return
    if not db.absen_hari_ada(hari_ini):
        return
    if not channel_aktif():
        return

    deleted_absen = 0
    deleted_apresiasi = 0
    deleted_tabel = 0

    try:
        for row in db.attendance_channel_lama(hari_ini):
            res = await hapus_pesan_channel(
                bot, row["channel_msg_id"], konteks=f"bersih-absen:{row['work_date']}")
            if res in ("deleted", "gone"):
                db.tandai_attendance_channel_deleted(int(row["id"]))
                deleted_absen += 1
    except Exception as exc:  # noqa: BLE001
        print(f"[channel] bersih absen lama error: {exc}", flush=True)

    try:
        for g in db.greeting_msg_lama(hari_ini):
            res = await hapus_pesan_channel(
                bot, g["msg_id"], konteks=f"bersih-greeting:{g['tanggal']}")
            if res in ("deleted", "gone"):
                db.hapus_app_state(g["kunci"])
                deleted_apresiasi += 1
    except Exception as exc:  # noqa: BLE001
        print(f"[channel] bersih greeting lama error: {exc}", flush=True)

    try:
        lama = db.pesan_channel_lama(hari_ini)
        ok_ids: list[int] = []
        for mid in lama:
            res = await hapus_pesan_channel(bot, mid, konteks="bersih-tabel")
            if res in ("deleted", "gone"):
                ok_ids.append(int(mid))
                deleted_tabel += 1
        if ok_ids:
            db.hapus_catatan_pesan_channel(ok_ids)
    except Exception as exc:  # noqa: BLE001
        print(f"[channel] bersih tabel lama error: {exc}", flush=True)

    db.set_app_state(penanda, "1")
    print(
        f"[channel] bersih hari sebelumnya: {deleted_absen} absen, "
        f"{deleted_apresiasi} apresiasi, {deleted_tabel} tabel",
        flush=True,
    )


async def proses_absen_dan_notifikasi_channel(bot: Bot, emp_id: str, shop_code: str = "TOKO1", catatan: str = "", ip_klien: str = "") -> tuple[bool, str]:
    """Catat absen SETELAH lokasi IP diverifikasi, lalu kabari channel tanpa nominal bonus.

    Absen dari tombol chat tidak sah: IP pengirim harus termasuk jaringan toko.
    Nominal bonus sengaja ditahan sampai rekap 08:31/09:31 biar ada kejutan
    semangat pagi; yang dikirim sekarang cukup nama, jam, dan lokasi.
    """
    toko = db.get_shop(shop_code) or {}
    if not ip_klien:
        return False, (
            "Absen ditolak: lokasi Anda tidak terdeteksi.\n\n"
            "Absen hanya sah bila dilakukan di toko dan HP terhubung ke WiFi toko. "
            "Buka menu 📍 Absen lalu tekan <b>Buka Halaman Absen</b> dari HP yang terhubung WiFi toko."
        )
    if not db.ip_di_lokasi(ip_klien, toko):
        return False, (
            f"Absen ditolak: IP Anda ({ip_klien}) bukan jaringan <b>{toko.get('shop_name', shop_code)}</b>.\n\n"
            "Sambungkan HP ke <b>WiFi toko</b> lalu ulangi lewat <b>Buka Halaman Absen</b>."
        )
    await bersihkan_channel_sebelum_absen(bot, db.now_wib().strftime("%Y-%m-%d"))
    ok, pesan, detail = db.catat_absen_dari_lokasi_detail(emp_id, shop_code, catatan or f"ip {ip_klien}")
    if ok and detail:
        teks_ch = (
            "✅ <b>ABSENSI BERHASIL</b>\n"
            f"Nama  : <b>{detail['full_name']}</b> (<code>{detail['emp_id']}</code>)\n"
            f"Waktu : <b>{detail['check_in_time']} WIB</b> ({detail.get('shop_name') or detail['shop_code']})"
        )
        msg_ch = await kirim_channel(bot, teks_ch)
        if msg_ch and getattr(msg_ch, "message_id", None):
            db.set_attendance_channel_msg_id(int(detail["att_id"]), int(msg_ch.message_id))
        pesan = teks_karyawan_absen(detail)
    return ok, pesan


def teks_karyawan_absen(detail: Dict[str, Any]) -> str:
    """Pesan konfirmasi absen untuk karyawan (dengan nominal bonus hari ini)."""
    jam = str(detail.get("check_in_time") or "")[:5].replace(":", ".")
    bonus = int(detail.get("bonus_awarded") or 0)
    return (
        f"<b>{detail.get('full_name')}</b> Absen Masuk Pukul <b>{jam} WIB</b> "
        f"via <b>{detail.get('shop_name') or detail.get('shop_code')}</b>.\n"
        f"Bonus <b>{fmt_rp(bonus)}</b>\n\n"
        "Cek bonus di menu <b>🎁 Bonus &amp; Gaji</b>."
    )


@router.callback_query(F.data == "absen:sekarang")
async def cb_absen_sekarang(cb: CallbackQuery) -> None:
    """DINONAKTIFKAN: absen dari tombol chat tidak membawa bukti lokasi."""
    await cb.answer(
        "Absen lewat tombol ini dinonaktifkan. Gunakan Buka Halaman Absen dari HP yang "
        "terhubung WiFi toko.", show_alert=True
    )
    try:
        await cb.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(
                    text="🌐 Buka Halaman Absen",
                    url=f"{(db.get_shop('TOKO1') or {}).get('agent_url') or SERVER_PUBLIC_URL}/api/absen-lokasi?emp_id="
                        + (db.get_employee_by_tg(cb.from_user.id) or {}).get("emp_id", ""))],
                [InlineKeyboardButton(text="↩️ Kembali", callback_data="back:home")],
            ]
        ))
    except Exception:
        pass


@router.callback_query(F.data == "absen:riwayat")
async def cb_absen_riwayat(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT work_date, check_in_time, bonus_awarded
            FROM attendances
            WHERE emp_id = ?
            ORDER BY work_date DESC
            LIMIT 15
            """,
            (emp["emp_id"],),
        ).fetchall()

    lines = ["<b>Riwayat Absensi (15 Terakhir)</b>\n"]
    if not rows:
        lines.append("Belum ada catatan absensi.")
    else:
        for r in rows:
            lines.append(
                f"• <code>{r['work_date']}</code> | {r['check_in_time'][:5]} WIB | Bonus: <b>{fmt_rp(r['bonus_awarded'])}</b>"
            )
    await _render(cb, "\n".join(lines), kb_back("absen"))


# ---------------- MENU BONUS & GAJI ----------------
def kb_menu_bonus() -> InlineKeyboardMarkup:
    import fitur as _fitur
    rows = [
        [
            InlineKeyboardButton(text="💰 Saldo", callback_data="bonus:lihat"),
            InlineKeyboardButton(text="📜 Riwayat Bonus", callback_data="bonus:riwayat"),
        ],
    ]
    if _fitur.aktif("gaji"):
        rows.append([
            InlineKeyboardButton(text="💼 Persetujuan Gaji", callback_data="gaji:lihat"),
            InlineKeyboardButton(text="🧾 Riwayat Gaji", callback_data="gaji:riwayat"),
        ])
    rows.append([InlineKeyboardButton(text="🏆 Bonus Terbanyak", callback_data="rank:bonus")])
    rows.append([InlineKeyboardButton(text="🏆 Peringkat Karyawan", callback_data="admin:ranking")])
    rows.append([InlineKeyboardButton(text="❓ Tentang Bonus", callback_data="bonus:tentang")])
    rows.append([InlineKeyboardButton(text="↩️ Menu Absen", callback_data="back:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "menu:bonus")
async def cb_menu_bonus(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await _render(
        cb,
        "<b>🎁 Bonus, Gaji & Peringkat</b>\n"
        f"{GARIS}\n"
        f"Saldo bonus : <b>{fmt_rp(emp['bonus_balance']).lstrip('+')}</b>\n\n"
        "Pilih informasi:",
        kb_menu_bonus(),
    )


def _teks_tentang_bonus() -> str:
    import fitur as _fitur
    r = db.get_bonus_rules()
    ontime_on = _fitur.aktif("bonus") and _fitur.aktif("bonus_ontime")
    gercep_on = _fitur.aktif("bonus") and _fitur.aktif("bonus_gercep")
    sub = []
    if ontime_on:
        sub.append(
            "<b>a) Absen OnTime</b> (datang pagi)\n"
            f"   • Senin–Sabtu: sebelum <b>{r['cutoff_wd'][:5]}</b> → "
            f"<b>{fmt_rp(r['early_bonus'])}</b>\n"
            f"   • Minggu: sebelum <b>{r['cutoff_sun'][:5]}</b> → "
            f"<b>{fmt_rp(r['early_bonus_sun'])}</b>"
        )
    if gercep_on:
        sub.append(
            "<b>b) Absen GerCep</b> (urutan terpagi)\n"
            f"   • Urutan ke-1: <b>{fmt_rp(r['first_bonus'])}</b>\n"
            f"   • Urutan ke-2: <b>{fmt_rp(r['second_bonus'] or 0)}</b>\n"
            f"   • Urutan ke-3: <b>{fmt_rp(r['third_bonus'] or 0)}</b>\n"
            "   <i>Urutan dihitung dari jam absen yang tercatat.</i>"
        )
    if ontime_on and gercep_on:
        sub.append(
            "<b>c) Batas Maksimal</b>\n"
            f"   Satu hari maksimal <b>{fmt_rp(int(r['early_bonus']) + int(r['first_bonus']))}</b> "
            "(OnTime + GerCep urutan ke-1)."
        )
    if ontime_on and gercep_on:
        urutan = ["a", "b", "c"]
    elif ontime_on or gercep_on:
        urutan = ["a"]
    else:
        urutan = []
    bagian = "\n\n".join(
        teks.replace("<b>a)", f"<b>{urutan[i]})").replace("<b>b)", f"<b>{urutan[i]})")
             .replace("<b>c)", f"<b>{urutan[i]})")
        for i, teks in enumerate(sub)
    )
    if not bagian:
        bagian = "<i>Tidak ada jenis bonus yang aktif saat ini.</i>"
    return (
        "<b>❓ Tentang Bonus</b>\n"
        f"{GARIS}\n\n"
        "<b>1. Cara Mendapatkan Bonus</b>\n"
        "• Absen masuk <b>dari WiFi toko</b> lewat menu 📍 Absen.\n"
        "• Datang sebelum jam cutoff hari itu.\n"
        "• Absen pertama hari itu berpeluang bonus <b>GerCep</b> (gerak cepat).\n"
        "• Absen hanya sah pada jam toko buka (lihat bagian 3).\n\n"
        "<b>2. Perhitungan Bonus</b>\n"
        f"{bagian}\n\n"
        "<b>3. Kapan Bonus Bisa Diambil</b>\n"
        "• Bonus <b>terkumpul</b> di saldo bonus Anda.\n"
        "• Saldo dicairkan <b>bersamaan dengan gajian</b> sesuai jadwal gaji Anda.\n"
        "• Setelah gaji diterima, saldo bonus <b>direset ke Rp 0</b> untuk periode berikutnya.\n"
        "• Lihat saldo & riwayat di menu 💰 Saldo / 📜 Riwayat Bonus.\n\n"
        "<i>Jam absen sah:</i>\n"
        f"<i>Senin–Sabtu {r['window_start_wd'][:5]}–{r['window_end_wd'][:5]}</i>\n"
        f"<i>Minggu {r['window_start_sun'][:5]}–{r['window_end_sun'][:5]}</i>\n\n"
        f"{GARIS}\n"
        "<b>⚠️ Catatan Penting</b>\n"
        "Nominal bonus <b>dapat berubah sewaktu-waktu</b> tanpa pemberitahuan "
        "sebelumnya.\n\n"
        "• Bonus yang <b>sudah tercatat</b> memakai nominal yang berlaku "
        "<b>pada hari itu</b> — tidak ikut berubah.\n"
        "• Perubahan nominal oleh admin berlaku <b>untuk hari ini dan seterusnya</b>.\n"
        "• Artinya: kalau hari ini nominal diubah dan berbeda dari kemarin, "
        "bonus hari ini ikut angka terbaru, sedangkan bonus kemarin tetap "
        "memakai angka kemarin.\n\n"
        "<i>Contoh: kemarin bonus pagi Rp 5.000, hari ini admin ubah jadi "
        "Rp 6.000. Bonus kemarin tetap Rp 5.000; bonus hari ini Rp 6.000.</i>"
    )


@router.callback_query(F.data == "bonus:tentang")
async def cb_tentang_bonus(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await _render(
        cb,
        _teks_tentang_bonus(),
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💰 Saldo Saya", callback_data="bonus:lihat"),
             InlineKeyboardButton(text="📜 Riwayat", callback_data="bonus:riwayat")],
            [InlineKeyboardButton(text="↩️ Kembali", callback_data="menu:bonus")],
        ]),
    )


@router.callback_query(F.data == "bonus:lihat")
async def cb_bonus_lihat(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await _render(
        cb,
        f"<b>💰 Saldo Bonus</b>\n"
        f"{GARIS}\n"
        f"Saldo saat ini : <b>{fmt_rp(emp['bonus_balance']).lstrip('+')}</b>",
        kb_back("bonus"),
    )


@router.callback_query(F.data == "bonus:riwayat")
async def cb_bonus_riwayat(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT ref_date, entry_type, amount, balance_after
            FROM bonus_ledger
            WHERE emp_id = ?
            ORDER BY id DESC
            LIMIT 15
            """,
            (emp["emp_id"],),
        ).fetchall()

    lines = ["<b>Riwayat Bonus (15 Transaksi Terakhir)</b>\n"]
    if not rows:
        lines.append("Belum ada mutasi bonus.")
    else:
        for r in rows:
            amt = int(r["amount"] or 0)
            tanda = "+" if amt > 0 else ("-" if amt < 0 else "")
            lines.append(
                f"• <code>{r['ref_date']}</code> | {r['entry_type']} | "
                f"{tanda}{fmt_rp(abs(amt))} (Saldo: {fmt_rp(r['balance_after'])})"
            )
    await _render(cb, "\n".join(lines), kb_back("bonus"))


@router.callback_query(F.data == "gaji:lihat")
async def cb_gaji_lihat(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    p = db.gaji_menunggu(emp["emp_id"])
    if not p:
        await _render(
            cb,
            "<b>Persetujuan Gaji</b>\n\nSaat ini tidak ada pembayaran gaji yang menunggu konfirmasi Anda.",
            kb_back("bonus"),
        )
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Setuju / Terima", callback_data=f"gaji:terima:{p['id']}")],
            [InlineKeyboardButton(text="↩️ Kembali", callback_data="back:bonus")],
        ]
    )
    per = db.periode_gaji(emp)
    sisa_kasbon = db.total_kasbon_aktif(emp["emp_id"])
    pot = int(p["total_kasbon"] or 0)
    lembur = int(p["total_lembur"] or 0) if "total_lembur" in p.keys() else 0
    await _render(
        cb,
        f"<b>💸 Gaji Periode {p['period_label']}</b>\n"
        f"{GARIS}\n"
        f"Jadwal gaji     : {per['keterangan']}\n\n"
        f"Gaji pokok      : <b>{fmt_rp(int(p['base_salary']))}</b>\n"
        f"Bonus           : <b>+{fmt_rp(int(p['total_bonus']))}</b>\n"
        + (f"Lembur          : <b>+{fmt_rp(lembur)}</b>\n" if lembur else "") +
        f"Potongan kasbon : <b>-{fmt_rp(pot)}</b>\n"
        f"<b>Diterima        : {fmt_rp(int(p['net_salary']))}</b>\n"
        f"{GARIS}\n"
        f"Sisa kasbon sekarang : <b>{fmt_rp(sisa_kasbon)}</b>\n"
        f"Sisa setelah gajian  : <b>{fmt_rp(max(0, sisa_kasbon - pot))}</b>\n\n"
        "Tekan <b>Setuju / Terima</b> setelah gaji Anda terima.",
        kb,
    )


@router.callback_query(F.data.startswith("gaji:terima:"))
async def cb_gaji_terima(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    pid = int(cb.data.split(":")[2])
    ok, msg, res = db.terima_gaji(pid)
    if not ok or not res:
        await cb.answer(msg[:190], show_alert=True)
        return
    if res["emp_id"] != emp["emp_id"]:
        await cb.answer("Data gaji ini bukan milik akun Anda.", show_alert=True)
        return

    await cb.answer("Penerimaan gaji dikonfirmasi")
    sisa = int(res.get("sisa_kasbon", 0) or 0)
    await _render(
        cb,
        f"<b>✅ Gaji LUNAS</b>\n"
        f"{GARIS}\n"
        f"Periode          : <b>{res['period_label']}</b>\n"
        f"Gaji pokok       : <b>{fmt_rp(res['base_salary'])}</b>\n"
        f"Bonus dicairkan  : <b>{fmt_rp(res['total_bonus'])}</b>\n"
        f"Kasbon dipotong  : <b>{fmt_rp(res['total_kasbon'])}</b>\n"
        f"<b>Diterima         : {fmt_rp(res['net_salary'])}</b>\n"
        f"Sisa kasbon      : <b>{fmt_rp(sisa)}</b>\n\n"
        "Catatan tersimpan pada riwayat gaji Anda.",
        kb_back("bonus"),
    )
    teks_admin = (f"Gaji {res['full_name']} periode {res['period_label']} LUNAS. "
                  f"Sisa kasbon: {fmt_rp(sisa).lstrip('+')}")
    for adm in db.list_employees():
        if adm.get("role") == "admin" and adm.get("telegram_id"):
            try:
                await cb.bot.send_message(
                    adm["telegram_id"],
                    f"<b>✅ Gaji LUNAS</b>\n{GARIS}\n{teks_admin}",
                    parse_mode="HTML",
                )
            except Exception:
                pass


@router.callback_query(F.data == "gaji:riwayat")
async def cb_gaji_riwayat(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    rows = db.riwayat_gaji(emp["emp_id"], 10)
    lines = ["<b>Riwayat Gaji (10 Terakhir)</b>\n"]
    if not rows:
        lines.append("Belum ada riwayat gaji.")
    else:
        for r in rows:
            status = {"accepted": "✅ LUNAS", "pending": "⏳ Menunggu Konfirmasi",
                      "draft": "📝 Draft"}.get(r.get("accept_status"), "—")
            lines.append(
                f"• <b>{r['period_label']}</b> — <i>{status}</i>\n"
                f"  Bonus: +{fmt_rp(r['total_bonus'])} | Kasbon: -{fmt_rp(r['total_kasbon'])}"
            )
    await _render(cb, "\n".join(lines), kb_back("bonus"))


# ---------------- MENU LIBUR ----------------
@router.callback_query(F.data == "menu:libur")
async def cb_menu_libur(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📅 Libur Hari Ini", callback_data="libur:set:today"),
                InlineKeyboardButton(text="🌙 Libur Besok", callback_data="libur:set:tomorrow"),
            ],
            [
                InlineKeyboardButton(text="📜 Riwayat Libur", callback_data="libur:riwayat"),
                InlineKeyboardButton(text="👥 Siapa Libur?", callback_data="libur:hari_ini_siapa"),
            ],
            [InlineKeyboardButton(text="🌙 Lembur", callback_data="menu:lembur")],
            [InlineKeyboardButton(text="↩️ Menu Absen", callback_data="back:home")],
        ]
    )
    now = db.now_wib()
    tgl_ini = now.strftime("%Y-%m-%d")
    besok = now.date() + timedelta(days=1)
    ini = db.libur_hari(tgl_ini)
    esok = db.libur_hari(besok.strftime("%Y-%m-%d"))

    def status_tgl(rows, kata):
        if not rows:
            return f"{kata}: <i>belum ada</i>"
        nama = []
        for r in rows:
            tebal = f"<b>{r['full_name']}</b>"
            if r["emp_id"] == emp["emp_id"]:
                tebal += " <i>(Anda)</i>"
            nama.append(tebal)
        return f"{kata}: " + ", ".join(nama)

    await _render(
        cb,
        "<b>🏖️ Libur</b>\n"
        f"{GARIS}\n"
        f"{status_tgl(ini, 'Hari ini')}\n"
        f"{status_tgl(esok, 'Besok (' + nama_hari_id(besok) + ')')}\n\n"
        f"<i>Maksimal {db.libur_maks_per_hari()} karyawan libur per hari.</i>\n"
        "Pilih menu:",
        kb,
    )


@router.callback_query(F.data == "libur:klik")
async def cb_libur_klik(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Libur Hari Ini", callback_data="libur:set:today")],
            [InlineKeyboardButton(text="Libur Besok", callback_data="libur:set:tomorrow")],
            [InlineKeyboardButton(text="↩️ Kembali", callback_data="back:libur")],
        ]
    )
    await _render(cb, "<b>Pengajuan Libur</b>\n\nPilih tanggal libur:", kb)


@router.callback_query(F.data.startswith("libur:set:"))
async def cb_libur_set(cb: CallbackQuery) -> None:
    """Langkah 1: tanya konfirmasi dulu, belum menyimpan apa pun."""
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    mode = cb.data.split(":")[2]
    now = db.now_wib()
    target = now.date() if mode == "today" else now.date() + timedelta(days=1)
    d_str = target.strftime("%Y-%m-%d")

    # Sudah libur di tanggal itu? Tampilkan saja statusnya, tanpa tombol Iya.
    milik_sendiri = db.emp_libur_pada(emp["emp_id"], d_str)
    if milik_sendiri:
        await _render(cb, (f"Anda sudah tercatat libur pada <b>{d_str}</b> "
                           f"({nama_hari_id(target)})."),
                      kb_back("libur"))
        return
    batas = db.libur_maks_per_hari()
    seharinya = db.libur_tercatat(d_str)
    if len(seharinya) >= batas:
        nama_lain = ", ".join(f"<b>{r['full_name']}</b>" for r in seharinya)
        await _render(cb, (f"Tanggal {d_str} sudah dipakai {nama_lain}.\n\n"
                           f"Aturan: <b>maksimal {batas} karyawan libur per hari</b>."),
                      kb_back("libur"))
        return

    if mode == "today":
        judul = "<b>📅 Libur Hari Ini</b>"
        rinci = (f"Tanggal : <code>{d_str}</code> ({nama_hari_id(target)})\n"
                 "Status  : langsung diumumkan di channel")
        tombol = "✅ Iya, Libur Hari Ini"
    else:
        judul = "<b>🌙 Libur Besok</b>"
        rinci = (f"Tanggal : <code>{d_str}</code> ({nama_hari_id(target)})\n"
                 "Status  : dijadwalkan, diumumkan otomatis pukul 00:00 WIB")
        tombol = "✅ Iya, Libur Besok"

    await _render(
        cb,
        f"{judul}\n"
        f"{GARIS}\n"
        f"Nama    : <b>{emp['full_name']}</b>\n"
        f"{rinci}\n\n"
        "<b>Yakin ingin mengajukan libur?</b>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=tombol, callback_data=f"libur:ya:{mode}")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="libur:batal")],
        ]),
    )


@router.callback_query(F.data == "libur:batal")
async def cb_libur_batal(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await _render(cb, "Pengajuan libur dibatalkan.", kb_back("libur"))


@router.callback_query(F.data.startswith("libur:ya:"))
async def cb_libur_ya(cb: CallbackQuery) -> None:
    """Langkah 2: baru di sini libur disimpan dan diumumkan ke channel."""
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    mode = cb.data.split(":")[2]
    now = db.now_wib()
    target = now.date() if mode == "today" else now.date() + timedelta(days=1)
    d_str = target.strftime("%Y-%m-%d")
    jenis = "today" if mode == "today" else "tomorrow"
    ok, pesan = db.catat_libur(emp["emp_id"], d_str, jenis)

    if ok:
        if mode == "today":
            db.set_status_libur(emp["emp_id"], d_str, "AKTIF_HARI_INI")
            teks_channel = _teks_libur_tanggal(d_str)
            status_ch = "AKTIF_HARI_INI"
        else:
            db.set_status_libur(emp["emp_id"], d_str, "TERJADWAL_BESOK")
            teks_channel = _teks_libur_tanggal(d_str, besok_hari=nama_hari_id(target))
            status_ch = "TERJADWAL_BESOK"
        msg_id = await ganti_pesan_libur(cb.bot, teks_channel)
        db.set_channel_libur(emp["emp_id"], d_str, status_ch, msg_id)
        if msg_id:
            pesan += "\n\n<i>Status sudah diumumkan di channel.</i>"

    await _render(cb, pesan, kb_back("libur"))


@router.callback_query(F.data == "libur:riwayat")
async def cb_libur_riwayat(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    rows = db.riwayat_libur_emp(emp["emp_id"], 30)
    if not rows:
        teks = ("<b>📜 Riwayat Libur</b>\n"
                f"{GARIS}\n"
                "<i>Belum ada riwayat libur.</i>")
    else:
        from datetime import datetime as _dt
        hari_ini = db.now_wib().strftime("%Y-%m-%d")
        baris = []
        for r in rows:
            tgl = r["leave_date"]
            try:
                nm = nama_hari_id(_dt.strptime(tgl, "%Y-%m-%d").date())
            except ValueError:
                nm = "-"
            tanda = " · <i>terjadwal</i>" if tgl > hari_ini else ""
            baris.append(f"• <code>{tgl}</code> {nm}{tanda}")
        teks = ("<b>📜 Riwayat Libur</b>\n"
                f"{GARIS}\n"
                f"Total: <b>{len(rows)}</b> hari\n\n" + "\n".join(baris))
    await _render(cb, teks, kb_back("libur"))


@router.callback_query(F.data == "libur:hari_ini_siapa")
async def cb_libur_siapa(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    now = db.now_wib()
    today_str = now.strftime("%Y-%m-%d")
    rows = db.libur_hari(today_str)
    kepala = ("<b>👥 Siapa Libur Hari Ini?</b>\n"
              f"{GARIS}\n"
              f"<code>{today_str}</code> ({nama_hari_id(now.date())})\n\n")
    if not rows:
        teks = kepala + "<i>Tidak ada karyawan yang libur hari ini.</i>"
    else:
        teks = kepala + "\n".join(f"• <b>{r['full_name']}</b> ({r['emp_id']})"
                                   for r in rows)
    await _render(cb, teks, kb_back("libur"))


# ---------------- MENU KASBON ----------------
@router.callback_query(F.data == "menu:kasbon")
async def cb_menu_kasbon(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    kas = db.ringkasan_kasbon_emp(emp["emp_id"])
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💵 Sisa Kasbon", callback_data="kasbon:nilai"),
                InlineKeyboardButton(text="📜 Riwayat", callback_data="kasbon:riwayat"),
            ],
            [InlineKeyboardButton(text="↩️ Menu Absen", callback_data="back:home")],
        ]
    )
    await _render(
        cb,
        "<b>💸 Kasbon Saya</b>\n"
        f"{GARIS}\n"
        f"Kasbon aktif : <b>{fmt_rp(kas['aktif']).lstrip('+')}</b>"
        + (f" ({kas['jumlah']} transaksi)" if kas["jumlah"] else "")
        + "\n"
        + (f"Sudah lunas  : {fmt_rp(kas['lunas']).lstrip('+')}\n" if kas["lunas"] else "")
        + "\n<i>Kasbon dipotong otomatis saat gaji diserahkan.</i>",
        kb,
    )


@router.callback_query(F.data == "kasbon:nilai")
async def cb_kasbon_nilai(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    with db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM cash_advances
            WHERE emp_id = ? AND status = 'approved'
            """,
            (emp["emp_id"],),
        ).fetchone()
    await _render(
        cb,
        f"<b>💵 Sisa Kasbon</b>\n"
        f"{GARIS}\n"
        f"Belum dilunasi : <b>{fmt_rp(row['total']).lstrip('+')}</b>",
        kb_back("kasbon"),
    )


@router.callback_query(F.data == "kasbon:riwayat")
async def cb_kasbon_riwayat(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT amount, status, reason, created_at
            FROM cash_advances
            WHERE emp_id = ?
            ORDER BY id DESC
            LIMIT 15
            """,
            (emp["emp_id"],),
        ).fetchall()
    lines = ["<b>Riwayat Kasbon (15 Terakhir)</b>\n"]
    if not rows:
        lines.append("Belum ada riwayat kasbon.")
    else:
        for r in rows:
            lines.append(
                f"• <code>{r['created_at'][:10]}</code> | <b>{fmt_rp(r['amount'])}</b> | "
                f"[{r['status']}] {r['reason'] or '-'}"
            )
    await _render(cb, "\n".join(lines), kb_back("kasbon"))


# ---------------- PROFIL / UBAH NAMA ----------------
@router.callback_query(F.data == "menu:ubah_data")
async def cb_menu_ubah_data(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Ubah Nama", callback_data="ubah:nama")],
            [InlineKeyboardButton(text="↩️ Menu Absen", callback_data="back:home")],
        ]
    )
    await _render(
        cb,
        "<b>👤 Profil Saya</b>\n"
        f"{GARIS}\n"
        f"Nama   : <b>{emp['full_name']}</b>\n"
        f"ID     : <code>{emp['emp_id']}</code>\n"
        f"Akses  : <b>{emp['role']}</b>\n"
        f"Bonus  : <b>{fmt_rp(emp['bonus_balance']).lstrip('+')}</b>\n\n"
        "<i>Perubahan nama diproses setelah disetujui Admin.</i>",
        kb,
    )


@router.callback_query(F.data == "ubah:nama")
async def cb_ubah_nama(cb: CallbackQuery, state: FSMContext) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await state.set_state(RegStates.waiting_rename)
    await _render(cb, "<b>Ubah Nama</b>\n\nSilakan ketik <b>nama baru</b> Anda:", kb_input("ubah_data"))


@router.message(RegStates.waiting_rename)
async def msg_ubah_nama(message: Message, state: FSMContext) -> None:
    emp = await _get_emp_or_notify(message)
    if not emp:
        await state.clear()
        return
    nama = (message.text or "").strip()
    if len(nama) < 3:
        await message.answer("Nama minimal 3 karakter. Silakan coba lagi:", reply_markup=kb_input("ubah_data"))
        return

    ok, pesan = db.ajukan_ubah_nama(emp["emp_id"], nama)
    await state.clear()
    await message.answer(pesan, reply_markup=kb_back("home"), parse_mode="HTML")

    if ok:
        # Auto approve: nama langsung dipakai. Admin cukup diberi tahu,
        # tanpa tombol persetujuan.
        await kirim_ke_admin(
            message.bot,
            "<b>✏️ Nama karyawan diubah</b>\n"
            f"{GARIS}\n"
            f"ID   : <code>{emp['emp_id']}</code>\n"
            f"Dari : {emp['full_name']}\n"
            f"Jadi : <b>{nama}</b>\n\n"
            "<i>Perubahan langsung berlaku (tanpa persetujuan admin).</i>",
        )


# ---------------- PANEL ADMIN ----------------
# ---------------- LAPORAN KEUANGAN (sub menu) ----------------
# Rentang: BULAN (dengan tombol ◀️/▶️) atau CUSTOM (tgl-bulan-tahun ketik).
MODE_KEU = ("bulan", "custom")

SESI_KEU: dict[int, dict] = {}

BULAN_ID = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
            "Agustus", "September", "Oktober", "November", "Desember")


def _uid_keu(target) -> int:
    """ID admin dari CallbackQuery/Message (Message juga punya from_user)."""
    user = getattr(target, "from_user", None)
    if user is None:
        user = getattr(target, "sender", None)
    return getattr(user, "id", 0) or 0


def _sesi_keu(cb) -> dict:
    uid = _uid_keu(cb)
    s = SESI_KEU.get(uid)
    if not s:
        hari = db.now_wib().date()
        s = SESI_KEU[uid] = {"mode": "bulan", "bulan": hari.strftime("%Y-%m"),
                             "mulai": "", "selesai": ""}
    return s


def _geser_bulan(ym: str, n: int) -> str:
    """Geser bulan 'YYYY-MM' sebanyak n bulan (n boleh negatif)."""
    try:
        th, bl = (int(x) for x in ym.split("-")[:2])
    except ValueError:
        hari = db.now_wib().date()
        th, bl = hari.year, hari.month
    total = th * 12 + (bl - 1) + n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _rentang_bulan(ym: str) -> tuple[str, str]:
    """(tgl 1, tgl akhir bulan) untuk 'YYYY-MM' — akhir bulan ikut kalender."""
    import calendar as _cal
    try:
        th, bl = (int(x) for x in ym.split("-")[:2])
    except ValueError:
        hari = db.now_wib().date()
        th, bl = hari.year, hari.month
    akhir = _cal.monthrange(th, bl)[1]
    return f"{th:04d}-{bl:02d}-01", f"{th:04d}-{bl:02d}-{akhir:02d}"


def _parse_tgl_ketik(teks: str) -> Optional[str]:
    """'04052026' -> '2026-05-04'. Delapan digit: tgl(2) bulan(2) tahun(4)."""
    t = "".join(ch for ch in (teks or "") if ch.isdigit())
    if len(t) != 8:
        return None
    try:
        return datetime.strptime(t, "%d%m%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _label_tgl(iso: str) -> str:
    """'2026-05-04' -> '04052026' (format 8 digit tgl-bulan-tahun)."""
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d%m%Y")
    except ValueError:
        return iso


def _label_rentang_keu(s: dict) -> str:
    if s.get("mode") == "custom" and s.get("mulai") and s.get("selesai"):
        return f"{_label_tgl(s['mulai'])} s/d {_label_tgl(s['selesai'])}"
    return _label_tgl(_rentang_bulan(s.get("bulan", ""))[0]) + " s/d " + \
        _label_tgl(_rentang_bulan(s.get("bulan", ""))[1])


def _rentang_keu(s: dict) -> tuple[str, str]:
    """(mulai, selesai) ISO sesuai mode sesi: bulan kalender atau custom."""
    if s.get("mode") == "custom" and s.get("mulai") and s.get("selesai"):
        a, b = sorted([s["mulai"], s["selesai"]])
        return a, b
    return _rentang_bulan(s.get("bulan") or "")


def _ringkas_keu(s: dict) -> dict:
    """Angka keuangan satu rentang, dihitung dari tabel yang ada."""
    mulai, selesai = _rentang_keu(s)
    rk = lap.ringkasan_keuangan(mulai, selesai)
    with db.get_conn() as conn:
        # gaji yang belum cair (draft + menunggu)
        belum = conn.execute(
            """SELECT COALESCE(SUM(net_salary),0) t, COUNT(*) c FROM payrolls
               WHERE accept_status IN ('draft','pending')""").fetchone()
        # lembur yang sudah dibayar tunai pada rentang
        tunai = conn.execute(
            """SELECT COALESCE(SUM(nominal),0) t FROM lembur
               WHERE dibayar='TUNAI' AND substr(created_at,1,10) BETWEEN ? AND ?""",
            (mulai, selesai)).fetchone()
        # kasbon dilunasi pada rentang, dipisah cara bayarnya:
        #   potong gaji  -> tercatat di kasbon_bayar dengan payroll_id
        #   tunai        -> settled TANPA jejak potong gaji
        lunas_tunai = conn.execute(
            """SELECT COALESCE(SUM(amount),0) t FROM cash_advances
               WHERE status='settled' AND substr(settled_at,1,10) BETWEEN ? AND ?
                 AND id NOT IN (SELECT kasbon_id FROM kasbon_bayar)""",
            (mulai, selesai)).fetchone()
        # potong gaji diambil dari slip itu SENDIRI (bukan kasbon_bayar, yang
        # hanya terisi saat slip sudah diterima karyawan).
        potong_gaji = conn.execute(
            """SELECT COALESCE(SUM(total_kasbon),0) t FROM payrolls
               WHERE substr(paid_at,1,10) BETWEEN ? AND ?""",
            (mulai, selesai)).fetchone()
        # pelunasan kasbon (tunai atau lewat gaji) pada rentang
        lunas = conn.execute(
            """SELECT COALESCE(SUM(amount),0) t FROM cash_advances
               WHERE status='settled' AND substr(settled_at,1,10) BETWEEN ? AND ?""",
            (mulai, selesai)).fetchone()
        # yang SUDAH dibayarkan pada rentang: gaji pokok & bonus lewat slip.
        # Diambil dari slip yang dibayar di rentang (bukan potongan lebih dulu),
        # jadi angkanya bisa dicek langsung dari slip yang ditandatangani.
        dibayar = conn.execute(
            """SELECT COALESCE(SUM(base_salary),0) g, COALESCE(SUM(total_bonus),0) b,
                      COALESCE(SUM(total_lembur),0) l
               FROM payrolls WHERE substr(paid_at,1,10) BETWEEN ? AND ?""",
            (mulai, selesai)).fetchone()
        # potongan gaji yang belum punya jejak kasbon_bayar (dasar cara baru):
        potong_lain = conn.execute(
            """SELECT COALESCE(SUM(p.total_kasbon),0) t FROM payrolls p
               WHERE substr(p.paid_at,1,10) BETWEEN ? AND ?
                 AND p.total_kasbon > COALESCE((SELECT SUM(nominal) FROM kasbon_bayar k
                                                WHERE k.payroll_id = p.id),0)""",
            (mulai, selesai)).fetchone()
        # Bonus: tunjangan masuk slip (yang dibayar di rentang) + bonus yang
        # benar-benar dibayar (entry payroll_reset = saat slip diterima).
        bonus_dibayar_reset = conn.execute(
            """SELECT COALESCE(SUM(ABS(amount)),0) t FROM bonus_ledger
               WHERE entry_type='payroll_reset'
                 AND substr(created_at,1,10) BETWEEN ? AND ?""",
            (mulai, selesai)).fetchone()
        bonus_tersedia = conn.execute(
            """SELECT COALESCE(SUM(amount),0) t FROM bonus_ledger
               WHERE entry_type<>'payroll_reset' AND amount > 0""").fetchone()
        orang_bonus = conn.execute(
            """SELECT COUNT(*) c FROM employees WHERE COALESCE(bonus_balance,0) <> 0""").fetchone()
    saldo_lem = db.ringkasan_saldo_lembur()
    return {
        **rk,
        "mulai": mulai, "selesai": selesai,
        "gaji_belum": int(belum["t"] or 0), "gaji_belum_n": int(belum["c"] or 0),
        "lembur_tunai": int(tunai["t"] or 0),
        "kasbon_lunas": int(lunas["t"] or 0),
        "kasbon_lunas_tunai": int(lunas_tunai["t"] or 0),
        "kasbon_potong_gaji": int(potong_gaji["t"] or 0),
        "potong_tanpa_jejak": int(potong_lain["t"] or 0),
        "gaji_dibayar": int(dibayar["g"] or 0),
        "bonus_dibayar": int(dibayar["b"] or 0),
        "lembur_keluar": int(dibayar["l"] or 0),
        "bonus_dibayar_reset": int(bonus_dibayar_reset["t"] or 0),
        "bonus_tersedia": int(bonus_tersedia["t"] or 0),
        "bonus_berjalan": int(rk["saldo_bonus"]),
        "bonus_orang": int(orang_bonus["c"] or 0),
        "bonus_total": int(bonus_tersedia["t"] or 0) + int(rk["bonus_gaji"]),
        "bonus_belum": int(rk["saldo_bonus"]),
        "bonus_sudah": int(rk["bonus_gaji"]) + int(bonus_dibayar_reset["t"] or 0),
        "saldo_lembur": int(saldo_lem["total"] or 0),
        "saldo_lembur_orang": int(saldo_lem["orang"] or 0),
    }


def _teks_keuangan(s: dict) -> str:
    r = _ringkas_keu(s)
    rp = lambda v: fmt_rp(int(v)).lstrip("+")  # noqa: E731
    total_keluar = r["bersih"] + r["lembur_tunai"]
    total_wajib = r["gaji_belum"] + r["saldo_bonus"] + r["saldo_lembur"]
    return (
        f"<b>💰 LAPORAN KEUANGAN GAJI &amp; KASBON</b>\n"
        f"{GARIS}\n"
        f"Periode : <code>{_label_rentang_keu(s)}</code>\n\n"
        f"<b>1️⃣ KAS KELUAR (UANG YANG SUDAH DIBERIKAN)</b>\n"
        f"· Gaji pokok diberikan  : <b>{rp(r['gaji_dibayar'])}</b>"
        f" ({r['gajian']} slip dibayar)\n"
        f"    ├ Bonus              : {rp(r['bonus_dibayar'])}\n"
        f"    ├ Bonus berjalan     : {rp(r['bonus_berjalan'])}"
        f" ({r['bonus_orang']} karyawan)\n"
        f"    ├ Total bonus        : {rp(r['bonus_total'])}\n"
        f"    ├ Bonus belum diberi : {rp(r['bonus_belum'])}"
        f" (saldo ditahan)\n"
        f"    └ Bonus sudah diberi : {rp(r['bonus_sudah'])}"
        f" ({rp(r['bonus_dibayar'])} lewat slip + {rp(r['bonus_dibayar_reset'])} saat slip diterima)\n"
        f"· Lembur diberikan      : <b>{rp(r['lembur_tunai'])}</b>"
        f" (tunai; {rp(r['lembur_keluar'])} lewat slip)\n"
        f"· Potongan kasbon       : -{rp(r['kasbon_gaji'])}\n"
        f"------------------------------------\n"
        f"Total Kas Keluar        : <b>{rp(total_keluar)}</b>\n"
        f"<i>Gaji diterima karyawan = gaji pokok + bonus - potongan kasbon.</i>\n\n"
        f"<b>2️⃣ KEWAJIBAN BERJALAN (BELUM DIBAYAR)</b>\n"
        f"· Gaji belum cair ({r['gaji_belum_n']} slip) : {rp(r['gaji_belum'])}\n"
        f"· Saldo bonus berjalan       : {rp(r['saldo_bonus'])}\n"
        f"· Saldo lembur ({r['saldo_lembur_orang']} orang)   : {rp(r['saldo_lembur'])}\n"
        f"------------------------------------\n"
        f"Total Kewajiban Berjalan   : <b>{rp(total_wajib)}</b>\n\n"
        f"<b>3️⃣ MUTASI AKTIVITAS PERIODE INI</b>\n"
        f"· Kasbon:\n"
        f"    ├ Kasbon baru diberikan : +{rp(r['kasbon_periode'])}\n"
        f"    ├ Pelunasan tunai       : -{rp(r['kasbon_lunas_tunai'])}\n"
        f"    └ Potongan dari gaji    : -{rp(r['kasbon_potong_gaji'])}\n"
        f"· Bonus:\n"
        f"    └ Bonus baru diperoleh  : +{rp(r['bonus_periode'])}\n"
        f"  <i>(Cek: {rp(r['bonus_dibayar'])} masuk ke slip yang dibayar; "
        f"sisa/pergerakan saldo bonus = {rp(r['saldo_bonus'])})</i>\n\n"
        f"<b>4️⃣ PIUTANG KARYAWAN (KASBON)</b>\n"
        f"· Kasbon aktif saat ini    : <b>{rp(r['kasbon_aktif'])}</b>\n\n"
        f"<i>Total kas keluar = gajian bersih + lembur tunai. "
        f"Saldo bonus/lembur belum dicairkan sehingga masuk kewajiban berjalan.</i>"
    )


def _kb_keuangan(s: dict) -> InlineKeyboardMarkup:
    mode = s.get("mode", "bulan")
    rows = []
    if mode == "bulan":
        b = s.get("bulan") or ""
        try:
            th, bl = (int(x) for x in b.split("-")[:2])
            judul = f"{BULAN_ID[bl - 1]} {th}"
        except (ValueError, IndexError):
            judul = b
        rows.append([
            InlineKeyboardButton(text="◀️", callback_data="keu:prev"),
            InlineKeyboardButton(text=f"📅 {judul}", callback_data="keu:mode:bulan"),
            InlineKeyboardButton(text="▶️", callback_data="keu:next"),
        ])
    else:
        rows.append([InlineKeyboardButton(
            text=f"🗓️ {_label_tgl(s.get('mulai') or '')} s/d "
                 f"{_label_tgl(s.get('selesai') or '')}",
            callback_data="keu:mode:custom")])
        rows.append([InlineKeyboardButton(
            text="✏️ Ubah tanggal", callback_data="keu:custom")])
    # Satu tombol saja: tekan untuk pindah ke mode lain.
    if mode == "bulan":
        rows.append([InlineKeyboardButton(text="🗓️ Rentang custom (ketik tanggal)",
                                          callback_data="keu:mode:custom")])
    else:
        rows.append([InlineKeyboardButton(text="📅 Kembali ke per bulan",
                                          callback_data="keu:mode:bulan")])
    rows.append([InlineKeyboardButton(
        text="📄 Export PDF Keuangan", callback_data="keu:pdf")])
    rows.append([InlineKeyboardButton(text="↩️ Laporan", callback_data="admin:laporan")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "admin:keuangan")
async def cb_admin_keuangan(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    s = _sesi_keu(cb)
    await _render(cb, _teks_keuangan(s), _kb_keuangan(s))


@router.callback_query(F.data.in_(("keu:prev", "keu:next")))
async def cb_keu_geser_bulan(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    s = _sesi_keu(cb)
    s["mode"] = "bulan"
    s["bulan"] = _geser_bulan(s.get("bulan") or "", -1 if cb.data == "keu:prev" else 1)
    await _render(cb, _teks_keuangan(s), _kb_keuangan(s))


@router.callback_query(F.data.startswith("keu:mode:"))
async def cb_keu_mode(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    s = _sesi_keu(cb)
    mode = cb.data.split(":")[2]
    if mode not in MODE_KEU:
        mode = "bulan"
    s["mode"] = mode
    if mode == "custom":
        # langsung minta tanggal mulai
        await state.set_state(AdminStates.keu_custom_mulai)
        await _render(cb, _teks_minta_tgl_mulai(s), kb_input("admin:keuangan"))
        return
    await _render(cb, _teks_keuangan(s), _kb_keuangan(s))


def _teks_minta_tgl_mulai(s: dict) -> str:
    a, b = _rentang_keu(s)
    return (
        f"<b>🗓️ Rentang Custom</b>\n"
        f"{GARIS}\n"
        f"Rentang sekarang: <code>{_label_tgl(a)} s/d {_label_tgl(b)}</code>\n\n"
        "Ketik <b>tanggal mulai</b> dengan format <b>8 digit</b>\n"
        "<code>ttblththth</code> — tgl(2) bulan(2) tahun(4)\n"
        "Contoh 4 Mei 2026: <code>04052026</code>\n"
        "Contoh 9 Oktober 2026: <code>09102026</code>"
    )


@router.callback_query(F.data == "keu:custom")
async def cb_keu_custom(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await state.set_state(AdminStates.keu_custom_mulai)
    s = _sesi_keu(cb)
    await _render(cb, _teks_minta_tgl_mulai(s), kb_input("admin:keuangan"))


@router.message(AdminStates.keu_custom_mulai)
async def st_keu_custom_mulai(msg: Message, state: FSMContext) -> None:
    emp = await _get_admin_or_notify(msg)
    if not emp:
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer("Format tanggal salah. Ketik 8 digit, contoh "
                         "<code>04052026</code> (4 Mei 2026).",
                         parse_mode="HTML")
        return
    await state.update_data(keu_mulai=tgl)
    await state.set_state(AdminStates.keu_custom_selesai)
    await msg.answer(
        f"Mulai: <code>{_label_tgl(tgl)}</code>\n"
        "Sekarang ketik <b>tanggal akhir</b> (8 digit):\n"
        "<code>ttblththth</code> — contoh <code>28112026</code>",
        parse_mode="HTML", reply_markup=kb_input("admin:keuangan"))


@router.message(AdminStates.keu_custom_selesai)
async def st_keu_custom_selesai(msg: Message, state: FSMContext) -> None:
    emp = await _get_admin_or_notify(msg)
    if not emp:
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer("Format tanggal salah. Ketik 8 digit, contoh "
                         "<code>04052026</code> (4 Mei 2026).",
                         parse_mode="HTML")
        return
    data = await state.get_data()
    mulai = data.get("keu_mulai") or tgl
    a, b = sorted([mulai, tgl])
    s = _sesi_keu(msg)
    s["mode"] = "custom"
    s["mulai"], s["selesai"] = a, b
    await state.clear()
    teks = (f"<i>Rentang custom: {_label_tgl(a)} s/d {_label_tgl(b)}</i>\n\n"
            + _teks_keuangan(s))
    await msg.answer(teks, reply_markup=_kb_keuangan(s), parse_mode="HTML")


@router.callback_query(F.data == "keu:pdf")
async def cb_keu_pdf(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    s = _sesi_keu(cb)
    r = _ringkas_keu(s)
    try:
        path = lap.buat_pdf_keuangan(r)
    except Exception as exc:  # noqa: BLE001
        await cb.answer(f"Gagal membuat PDF: {exc}"[:190], show_alert=True)
        return
    await cb.answer("PDF dibuat")
    await cb.message.answer_document(
        FSInputFile(path),
        caption=(f"<b>💰 Laporan Keuangan</b>\n"
                 f"Periode <code>{_label_tgl(r['mulai'])} s/d "
                 f"{_label_tgl(r['selesai'])}</code>"),
        parse_mode="HTML",
    )



# ---------------- REFRESH & RESTART LAYANAN ----------------
_RESTART_MENUNGGU: dict[int, float] = {}   # uid -> waktu konfirmasi


def _mono() -> float:
    """Jam monotonik.

    Catatan: `time` di modul ini sudah dipakai untuk datetime.time,
    jadi jam sistem diambil lewat alias _jam_sistem.
    """
    return _jam_sistem.monotonic()


def _info_layanan() -> dict:
    """Status & uptime layanan dari systemd (read-only)."""
    info = {"aktif": False, "sejak": "-", "uptime": "-", "memori": "-", "versi": "-"}
    try:
        out = subprocess.run(["systemctl", "is-active", SERVICE_NAME],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        info["aktif"] = out == "active"
        prop = subprocess.run(
            ["systemctl", "show", SERVICE_NAME, "-p", "ActiveEnterTimestamp",
             "-p", "MemoryCurrent", "-p", "NRestarts"],
            capture_output=True, text=True, timeout=5).stdout
        d = dict(line.split("=", 1) for line in prop.strip().splitlines() if "=" in line)
        info["sejak"] = d.get("ActiveEnterTimestamp", "-") or "-"
        mem = d.get("MemoryCurrent", "")
        if mem.isdigit() and int(mem) > 0:
            info["memori"] = f"{int(mem) / 1024 / 1024:.0f} MB"
        info["restart_n"] = d.get("NRestarts", "0")
        # uptime dihitung dari timestamp
        try:
            from datetime import datetime as _dt
            t = _dt.strptime(info["sejak"], "%a %Y-%m-%d %H:%M:%S %Z")
            delta = db.now_wib().replace(tzinfo=None) - t
            j, sisa = divmod(int(delta.total_seconds()), 3600)
            m = sisa // 60
            info["uptime"] = f"{j}j {m}m" if j else f"{m}m"
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        info["galat"] = str(exc)
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "VERSI"), "r", encoding="utf-8") as f:
            info["versi"] = f.read().strip()
    except Exception:  # noqa: BLE001
        pass
    return info


def _kb_sistem() -> InlineKeyboardMarkup:
    """Sistem dibagi dua: SOFTWARE (aplikasi) dan HARDWARE (mesin)."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💻 Software", callback_data="sys:software"),
            InlineKeyboardButton(text="🖥️ Hardware", callback_data="sys:hardware"),
        ],
        [InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home")],
    ])


def _teks_sistem() -> str:
    i = _info_layanan()
    srv = _srv_semua()
    cabang = srv[1:]
    try:
        cabang_asli = sistem.cabang_saja()
    except Exception:  # noqa: BLE001
        cabang_asli = {}
    n_cabang = len(cabang_asli)
    return (
        f"<b>⚙️ Sistem</b>\n"
        f"{GARIS}\n"
        f"<b>💻 Software</b> — aplikasi absensi\n"
        f"  Versi {i['versi']} · {'🟢 jalan' if i['aktif'] else '🔴 mati'}"
        f" · uptime {i['uptime']}\n"
        f"  Toko terdaftar {n_cabang + 1} (pusat + {n_cabang} cabang)\n\n"
        f"<b>🖥️ Hardware</b> — mesin &amp; jaringan\n"
        f"  Pusat: {_pendek(srv[0]['nama'], 28)}\n"
        + (f"  Cabang: {n_cabang} box (dibaca lewat Tailscale)\n" if n_cabang else
           "  Cabang: belum ada\n")
        + "\n<i>Pilih salah satu pintu di bawah.</i>"
    )


@router.callback_query(F.data == "admin:sistem")
async def cb_admin_sistem(cb: CallbackQuery, state: FSMContext) -> None:
    """Panel Admin -> Sistem: monitoring pusat/cabang, konektivitas, backup."""
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _mon_ringkasan(), _kb_mon_utama())


# ---------------- ABSENSI PUSAT (box toko pusat + box toko cabang) ----------------
# Toko pusat = box tempat bot ini berjalan (selalu ada, tidak bisa dihapus); box
# ini juga tujuan link absen seluruh karyawan, termasuk karyawan cabang.
# Server cabang disimpan di app_state (tanpa ubah struktur DB) sebagai JSON:
# {ip, port, nama, ssh, token}. Status diuji dengan TCP connect ke port-nya.
KUNCI_SRV = "server_daftar"


def _srv_tambahan() -> list[dict]:
    """Daftar server tambahan (tersimpan di app_state, kunci server_daftar)."""
    baris = ""
    try:
        with db.get_conn() as conn:
            r = conn.execute("SELECT nilai FROM app_state WHERE kunci = ?",
                             (KUNCI_SRV,)).fetchone()
        baris = (r["nilai"] if r else "") or ""
    except Exception:  # noqa: BLE001
        baris = ""
    try:
        data = json.loads(baris or "[]")
        return [d for d in data if isinstance(d, dict) and d.get("ip")]
    except Exception:  # noqa: BLE001
        return []


def _srv_simpan(daftar: list[dict]) -> None:
    nilai = json.dumps(daftar, ensure_ascii=False)
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO app_state (kunci, nilai, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(kunci) DO UPDATE SET nilai = excluded.nilai,
                                              updated_at = excluded.updated_at""",
            (KUNCI_SRV, nilai, db.now_str()))
        conn.commit()


def _port_hidup(ip: str, port: int, jeda: float = 1.2) -> bool:
    import socket
    s_ = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s_.settimeout(jeda)
    try:
        return s_.connect_ex((ip, port)) == 0
    except Exception:  # noqa: BLE001
        return False
    finally:
        s_.close()


def _srv_semua() -> list[dict]:
    """Server utama dulu, lalu server tambahan -- masing-masing dengan status."""
    import socket as _sock
    utama = {"nama": f"{_mon_nama_pusat()} ({_sock.gethostname()})", "ip": "lokal",
             "port": int(os.getenv("PORT") or 8000), "utama": True}
    try:
        for d in _ip_lokal():
            if d.get("if") in ("wlan0", "eth0"):
                utama["ip"] = d["ip"]
                break
    except Exception:  # noqa: BLE001
        pass
    utama["status"] = "🟢 aktif" if _info_layanan().get("aktif") else "🔴 mati"
    hasil = [utama]
    for d in _srv_tambahan():
        port = int(d.get("port") or 8000)
        ip = str(d.get("ip"))
        # Status di daftar TIDAK diuji tiap halaman dibuka (biar ringan dan
        # tidak membebani box cabang). Uji hanya saat Cek Koneksi ditekan;
        # hasilnya disimpan sebagai status_terakhir.
        status = d.get("status_terakhir") or "⚪ belum dicek"
        hasil.append({**d, "port": port, "utama": False, "status": status})
    return hasil


def _srv_label(nama: str) -> str:
    singkat = {"lokal": "server ini", "hg680p": "HG680P", "ax810": "AX810",
               "vps": "VPS"}
    return singkat.get(nama, nama[:14])


def _teks_pusat(pesan: str = "") -> str:
    """Ringkasan server absensi (box tempat bot ini berjalan)."""
    i = _info_layanan()
    status = "🟢 aktif" if i["aktif"] else "🔴 mati"
    return (
        f"<b>🖥️ Server Saya</b>\n"
        f"{GARIS}\n"
        f"Peran   : <b>server absensi toko pusat</b>\n"
        f"Perangkat: {_pendek(_baca('/proc/device-tree/model').rstrip(chr(0)) or '-', 34)}\n"
        f"Status  : {status} · uptime <b>{i['uptime']}</b>\n"
        f"Memori  : {i['memori']} · versi <b>{i['versi']}</b>\n"
        f"Waktu   : <code>{db.now_wib().strftime('%d-%m-%Y %H:%M:%S')} WIB</code>\n\n"
        "<i>Server ini tujuan link absen semua karyawan — termasuk karyawan "
        "toko cabang.</i>"
        + (f"\n\n{pesan}" if pesan else "")
    )


def _kb_pusat() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📊 Status Lengkap", callback_data="sys:status_server"),
            InlineKeyboardButton(text="🔄 Segarkan", callback_data="sys:refresh"),
        ],
        [InlineKeyboardButton(text="♻️ Restart Layanan", callback_data="sys:restart")],
        [InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem")],
    ])


def _teks_tentang() -> str:
    """Halaman Tentang: identitas aplikasi untuk pemilik & pembeli."""
    i = _info_layanan()
    model = _baca("/proc/device-tree/model").rstrip(chr(0)) or "ARM64"
    ip_rows = ""
    try:
        for d in _ip_lokal():
            ip_rows += (f"  {d['jenis']:<12} <code>{d['ip']}</code>\n")
    except Exception:  # noqa: BLE001
        ip_rows = "  <i>tidak terdeteksi</i>\n"
    return (
        f"<b>ℹ️ Tentang Aplikasi</b>\n"
        f"{GARIS}\n"
        f"<b>Absensi Samudra</b>\n"
        f"Absensi, bonus, gaji &amp; kasbon untuk toko multi-cabang.\n\n"
        f"Versi aplikasi : <b>{i['versi']}</b>\n"
        f"Berjalan sejak : <code>{i['sejak']}</code>\n"
        f"Uptime         : <b>{i['uptime']}</b>\n"
        f"Perangkat      : {_pendek(model, 40)}\n"
        f"Memori         : {i['memori']}\n\n"
        f"<b>Alamat akses</b>\n{ip_rows}\n"
        f"<b>Komponen</b>\n"
        f"  • Bot Telegram (absensi karyawan + panel admin)\n"
        f"  • Dashboard web <code>:{os.getenv('PORT') or 8000}/dashboard</code>\n"
        f"  • Agen toko di tiap cabang (bridge)\n\n"
        f"<i>Data absen, gaji, dan bonus hanya tersimpan di server ini. "
        f"Backup berkala ada di 💾 Backup.</i>"
    )


@router.callback_query(F.data == "sys:tentang")
async def cb_sys_tentang(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks_tentang(), InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💾 Backup", callback_data="sys:backup"),
            InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem"),
        ],
    ]))


# ================== 💻 SOFTWARE (aplikasi absensi) ==================
def _teks_software() -> str:
    i = _info_layanan()
    try:
        with db.get_conn() as conn:
            toko = conn.execute("SELECT COUNT(*) c FROM shops WHERE is_active=1").fetchone()["c"]
            emp = conn.execute("SELECT COUNT(*) c FROM employees WHERE is_active=1").fetchone()["c"]
    except Exception:  # noqa: BLE001
        toko = emp = 0
    cabang = _srv_tambahan()
    return (
        f"<b>💻 Software</b>\n"
        f"{GARIS}\n"
        f"Aplikasi   : <b>Absensi Samudra</b> v{i['versi']}\n"
        f"Status     : {'🟢 berjalan' if i['aktif'] else '🔴 mati'}"
        f" · uptime {i['uptime']}\n"
        f"Data       : {emp} karyawan aktif · {toko} toko terdaftar\n"
        f"Komponen   : bot Telegram + dashboard :{os.getenv('PORT') or 8000}\n\n"
        "<i>Semua soal aplikasi: toko, cabang, backup, panduan, versi.</i>"
    )


def _kb_software() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📍 Toko & Cabang", callback_data="sys:cabang"),
            InlineKeyboardButton(text="💾 Backup", callback_data="sys:backup"),
        ],
        [
            InlineKeyboardButton(text="📘 Panduan", callback_data="sys:bantuan"),
            InlineKeyboardButton(text="ℹ️ Versi", callback_data="sys:tentang"),
        ],
        [InlineKeyboardButton(text="♻️ Restart Aplikasi", callback_data="sys:restart")],
        [InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem")],
    ])


@router.callback_query(F.data == "sys:software")
async def cb_sys_software(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks_software(), _kb_software())


# ================== 🖥️ HARDWARE (mesin, lewat Tailscale) ==================
def _kartu_mesin(nama: str, m: dict | None, alamat: str) -> str:
    """Ringkas satu mesin: model, CPU, RAM, suhu, storage."""
    if not m:
        return (f"• <b>{nama}</b>\n  <code>{alamat}</code>\n"
                "  <i>tidak terbaca</i>\n")
    ram, disk = m.get("ram") or {}, m.get("disk") or {}
    suhu = m.get("suhu")
    tanda = ("🔥" if (suhu or 0) >= 80 else "🌡️" if (suhu or 0) >= 70
             else "🟠" if (suhu or 0) >= 60 else "🟢")
    ket = f"{suhu:.0f}°C {tanda}" if suhu is not None else "n/a"
    return (f"• <b>{nama}</b> · <code>{alamat}</code>\n"
            f"  {_pendek(str(m.get('model') or '-'), 26)}\n"
            f"  CPU {m.get('cpu') or 0:.0f}% · RAM {(ram.get('persen') or 0):.0f}%"
            f" · Disk {(disk.get('persen') or 0):.0f}% · {ket}\n"
            f"  Uptime {m.get('uptime', '-')}\n")


def _teks_hardware() -> str:
    """Semua mesin: pusat (dibaca lokal) + cabang (dibaca lewat Tailscale)."""
    lokal = _status_server()
    ip_pusat = ""
    try:
        for d in _ip_lokal():
            if d.get("if") == "tailscale0":
                ip_pusat = d["ip"]
                break
    except Exception:  # noqa: BLE001
        pass
    teks = (f"<b>🖥️ Hardware</b>\n"
            f"{GARIS}\n"
            f"<b>Server pusat (mesin ini)</b>\n")
    teks += _kartu_mesin("Pusat", {
        "model": lokal["model"], "cpu": lokal["cpu"], "uptime": lokal["uptime"],
        "suhu": lokal["suhu"],
        "ram": {"persen": (lokal["ram"]["dipakai_kb"] / lokal["ram"]["total_kb"] * 100
                           if lokal["ram"]["total_kb"] else 0)},
        "disk": {"persen": lokal["disk"]["persen"]},
    }, ip_pusat or "-")

    daftar = _srv_tambahan()
    if not daftar:
        teks += "\n<i>Belum ada box cabang. Tambah di 💻 Software → 📍 Toko &amp; Cabang.</i>"
        return teks
    teks += "\n<b>Box cabang (lewat Tailscale)</b>\n"
    for i, d in enumerate(daftar):
        ip, port = str(d.get("ip")), int(d.get("port") or 8000)
        hidup, ms = _ping(ip, jumlah=1)
        m = None
        if hidup:
            u = _uji_jalur_cabang(ip, port)
            m = u.get("metrik")
            if m is None:
                m = {"model": "-", "cpu": None, "uptime": "-", "suhu": None,
                     "ram": {}, "disk": {}}
        teks += _kartu_mesin(f"{d.get('nama') or ip} ({ms or '?'} ms)", m,
                             f"{ip}:{port}")
    teks += ("\n<i>Pusat dibaca langsung dari mesin ini; cabang dibaca lewat "
             "Tailscale. Data tidak diubah.</i>")
    return teks


def _kb_hardware() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="📊 Rincian Pusat", callback_data="sys:status_server")]]
    for i, d in enumerate(_srv_tambahan()):
        rows.append([InlineKeyboardButton(
            text=f"🖥️ Rincian {d.get('nama') or d.get('ip')}"[:42],
            callback_data=f"sys:cab:{i}")])
    rows.append([InlineKeyboardButton(text="🔄 Segarkan", callback_data="sys:hardware")])
    rows.append([InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "sys:hardware")
async def cb_sys_hardware(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await cb.answer("Membaca hardware…")
    try:
        teks = _teks_hardware()
    except Exception as exc:  # noqa: BLE001
        await cb.answer(f"Gagal membaca: {exc}"[:180], show_alert=True)
        return
    await _render(cb, teks, _kb_hardware())


@router.callback_query(F.data == "sys:pusat")
async def cb_sys_pusat(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks_pusat(), _kb_pusat())


SKRIP_CABANG = "pemasangan-cabang.sh"


def _kode_toko_contoh() -> str:
    """Contoh kode toko dari daftar toko yang ada (TOKO1, TOKO2, ...)."""
    try:
        with db.get_conn() as conn:
            rows = [r["shop_code"] for r in conn.execute(
                "SELECT shop_code FROM shops WHERE is_active=1 ORDER BY shop_code")]
    except Exception:  # noqa: BLE001
        rows = []
    for k in rows:
        if k.startswith("TOKO"):
            return "TOKO3"
    return "TOKO2"


def _teks_panduan_1() -> str:
    """Panduan 1: gambaran & apa yang disiapkan."""
    srv = _srv_semua()
    return (
        f"<b>📘 Panduan · 1/4 — Gambaran</b>\n"
        f"{GARIS}\n"
        f"<b>Server pusat (sudah ada)</b>\n"
        f"  {srv[0]['nama']} · <code>{srv[0]['ip']}:{srv[0]['port']}</code>\n"
        "  Menyimpan SEMUA data: absen, bonus, gaji, kasbon. Hanya satu.\n\n"
        "<b>Box cabang (yang akan dipasang)</b>\n"
        "  Box kecil Armbian di toko cabang. <b>Bukan</b> server kedua — "
        "tugasnya meneruskan absen karyawan ke pusat sambil membawa MAC HP "
        "sebagai bukti lokasi.\n\n"
        "<b>Yang perlu disiapkan</b>\n"
        "  1. 1 box Armbian (B860H/HG680P dll) + adaptor + kabel LAN\n"
        "  2. Koneksi internet toko (WiFi atau kabel)\n"
        "  3. Akun Tailscale yang sama dengan pusat\n"
        "  4. Kode toko baru (mis. <code>TOKO3</code>) — harus sama dengan "
        "nama toko di 🔗 Link Absen\n\n"
        "<i>Tidak perlu flash/instal ulang Armbian bila box sudah punya OS. "
        "Kalau masih kosong, pasang Armbian/Ubuntu dulu lewat SD card "
        "(di luar panduan ini).</i>"
    )


def _teks_panduan_2() -> str:
    """Panduan 2: langkah di box cabang (1-5)."""
    return (
        f"<b>📘 Panduan · 2/4 — Di box cabang (langkah 1-5)</b>\n"
        f"{GARIS}\n"
        "Masuk ke box cabang (monitor+keyboard, atau SSH dari jaringan toko). "
        "Semua perintah dijalankan sebagai root.\n\n"
        "<b>1) Cek sistem</b>\n"
        "  <code>cat /etc/os-release; uname -m</code>\n"
        "  Harus Armbian/Ubuntu (aarch64 atau x86_64).\n\n"
        "<b>2) Paket dasar</b>\n"
        "  <code>apt update &amp;&amp; apt install -y curl openssh-server "
        "python3</code>\n\n"
        "<b>3) Tailscale</b>\n"
        "  <code>curl -fsSL https://tailscale.com/install.sh | sh</code>\n"
        "  <code>tailscale up --accept-routes</code>\n"
        "  Buka tautan yang muncul, login akun <b>sama</b> dengan pusat.\n"
        "  Cek: <code>tailscale ip -4</code> → keluar 100.x.y.z\n\n"
        "<b>4) SSH aktif</b>\n"
        "  <code>systemctl enable --now ssh</code>\n\n"
        "<b>5) Tulis alamatnya</b>\n"
        "  <code>hostname -I</code> → IP LAN toko (untuk link absen)\n"
        "  <code>tailscale ip -4</code> → IP Tailscale (untuk didaftarkan)\n\n"
        "<i>Langkah 1-5 ini bisa dilewati semua: halaman 4/4 punya skrip "
        "otomatis yang mengerjakan 1-10 sekaligus.</i>"
    )


def _teks_panduan_3() -> str:
    """Panduan 3: langkah di server pusat + uji."""
    return (
        f"<b>📘 Panduan · 3/4 — Di server pusat &amp; uji</b>\n"
        f"{GARIS}\n"
        "<b>A. Daftarkan cabang di bot</b>\n"
        "  ⚙️ Sistem → 🏬 Cabang &amp; Bridge → ➕ Tambah Cabang\n"
        "  • Nama : nama toko (mis. Toko 3)\n"
        "  • IP   : IP <b>Tailscale</b> box cabang (100.x.y.z)\n"
        "  • Port : 8000\n\n"
        "<b>B. Uji jalur</b>\n"
        "  Tekan 🔍 Cek Koneksi pada cabang itu. Harus 🟢 <b>Siap</b>.\n"
        "  🔴 mati = box/jaringan; ⚠️ = box hidup tapi jalur ke pusat macet.\n\n"
        "<b>C. Daftarkan alamat absen toko</b>\n"
        "  🔗 Link Absen → tambah/ubah toko dengan alamat "
        "<code>http://&lt;IP LAN box&gt;:8000</code>\n"
        "  Alamat inilah yang dipakai karyawan toko itu untuk absen.\n\n"
        "<b>D. Coba absen sungguhan</b>\n"
        "  Minta 1 karyawan toko itu absen dari HP-nya. Absen harus tercatat "
        "dengan penanda lokasi toko yang benar.\n\n"
        "<i>Setelah ini cabang siap dipakai.</i>"
    )


def _teks_panduan_4() -> str:
    """Panduan 4: skrip otomatis 10 langkah."""
    kode = _kode_toko_contoh()
    return (
        f"<b>📘 Panduan · 4/4 — Skrip otomatis (cara cepat)</b>\n"
        f"{GARIS}\n"
        "Skrip ini mengerjakan <b>10 langkah</b> sekaligus di box cabang: "
        "cek sistem, paket dasar, Tailscale, SSH, agen toko, layanan "
        "shop-agent, uji agen, uji jalur ke pusat, tampilkan alamat, ringkasan.\n\n"
        "<b>Cara pakai</b>\n"
        "  1. Kirim berkas <code>" + SKRIP_CABANG + "</code> ke box cabang "
        "(mis. lewat scp/USB), taruh di <code>/root</code>\n"
        "  2. Jalankan sebagai root:\n"
        "  <code>bash /root/" + SKRIP_CABANG + f" {kode} 100.64.43.50</code>\n"
        "  → ganti <code>" + kode + "</code> dengan kode toko baru\n\n"
        "<b>Aman</b>\n"
        "  • Bisa dijalankan berulang (tidak merusak yang sudah ada)\n"
        "  • Tidak menyimpan data absen di cabang\n"
        "  • Hanya memasang agen penerus + layanan\n\n"
        "<i>Setelah skrip selesai, lanjut halaman 3/4 (daftarkan &amp; uji "
        "dari server pusat).</i>"
    )


# ---- Panduan SERVER PUSAT (5 langkah, dari nol) ----
def _panduan_pusat_1() -> str:
    return (
        f"<b>🖥️ Panduan Server Pusat · 1/5 — Persiapan</b>\n"
        f"{GARIS}\n"
        "<b>Yang dibutuhkan</b>\n"
        "  • 1 box Linux (Armbian/Ubuntu) menyala 24 jam, mis. HG680P/AX810\n"
        "  • Akses root (monitor+keyboard, atau SSH)\n"
        "  • Internet toko yang stabil\n"
        "  • <b>Akun Telegram</b> untuk admin\n"
        "  • <b>Token bot</b> dari @BotFather (t.me/BotFather → /newbot)\n"
        "  • 1 <b>grup/channel</b> Telegram untuk rekap &amp; persetujuan\n\n"
        "<b>Hasil akhir box pusat</b>\n"
        "  • Bot absensi jalan sebagai layanan (auto-start)\n"
        "  • Dashboard web di port 8000\n"
        "  • Database absen/gaji/bonus tersimpan di sini\n\n"
        "<i>Box pusat = satu-satunya server. Cabang hanya jembatan "
        "(lihat 📘 Panduan Cabang).</i>"
    )


def _panduan_pusat_2() -> str:
    return (
        f"<b>🖥️ Panduan Server Pusat · 2/5 — Pasang aplikasi</b>\n"
        f"{GARIS}\n"
        "<b>1) Paket dasar</b>\n"
        "  <code>apt update</code>\n"
        "  <code>apt install -y python3 python3-venv python3-pip sqlite3 "
        "curl openssh-server</code>\n\n"
        "<b>2) Salin aplikasi</b>\n"
        "  Salin seluruh isi paket ke <code>/opt/absensi-v2</code>\n"
        "  (bot.py, run.py, api_server.py, database.py, laporan.py, "
        "slip_pdf.py, panel_admin.py, dashboard_web.py, load_env.py, "
        "shop_agent.py, folder laporan/) — atau dari arsip "
        "backup <code>.tar.gz</code>.\n\n"
        "<b>3) Virtual environment &amp; pustaka</b>\n"
        "  <code>cd /opt/absensi-v2</code>\n"
        "  <code>python3 -m venv venv</code>\n"
        "  <code>venv/bin/pip install -q --upgrade pip</code>\n"
        "  <code>venv/bin/pip install -q aiogram fastapi uvicorn reportlab "
        "fpdf2</code>\n\n"
        "<b>4) Folder data</b>\n"
        "  <code>mkdir -p laporan slips</code>\n"
        "  <i>Database dibuat otomatis saat pertama kali jalan.</i>"
    )


def _panduan_pusat_3() -> str:
    return (
        f"<b>🖥️ Panduan Server Pusat · 3/5 — Isi .env</b>\n"
        f"{GARIS}\n"
        "Buat berkas <code>/opt/absensi-v2/.env</code> (mode 600), isi:\n\n"
        "<code>BOT_TOKEN=</code> token dari @BotFather\n"
        "<code>ADMIN_TG_ID=</code> ID Telegram admin (angka)\n"
        "<code>CHANNEL_ID=</code> ID grup/channel rekap (angka, mulai -100…)\n"
        "<code>ADMIN_TOKEN=</code> sandi dashboard web (bebas, kuat)\n"
        "<code>HOST=0.0.0.0</code>\n"
        "<code>PORT=8000</code>\n"
        "<code>SERVER_PUBLIC_URL=http://IP-TAILSCALE-PUSAT:8000</code>\n"
        "<code>TEST_MODE=0</code>\n\n"
        "<b>Cara dapat ID</b>\n"
        "  • Admin: kirim /start ke @userinfobot\n"
        "  • Channel/grup: tambahkan bot ke grup, kirim pesan, lihat "
        "<code>getUpdates</code> atau pakai @RawDataBot\n\n"
        "<b>Penting</b>\n"
        "  • Bot harus <b>admin</b> di channel itu\n"
        "  • Channel inilah yang dipakai bot untuk kirim rekap harian &amp; "
        "persetujuan gaji\n"
        "  • Amankan: <code>chmod 600 .env</code>"
    )


def _panduan_pusat_4() -> str:
    return (
        f"<b>🖥️ Panduan Server Pusat · 4/5 — Jalankan sebagai layanan</b>\n"
        f"{GARIS}\n"
        "Agar bot hidup sendiri setelah reboot:\n\n"
        "Buat <code>/etc/systemd/system/absensi.service</code>:\n"
        "<code>[Unit]</code>\n"
        "<code>Description=Absensi Samudra</code>\n"
        "<code>After=network-online.target</code>\n"
        "<code>[Service]</code>\n"
        "<code>Type=simple</code>\n"
        "<code>WorkingDirectory=/opt/absensi-v2</code>\n"
        "<code>EnvironmentFile=/opt/absensi-v2/.env</code>\n"
        "<code>ExecStart=/opt/absensi-v2/venv/bin/python /opt/absensi-v2/run.py</code>\n"
        "<code>Restart=always</code>\n"
        "<code>[Install]</code>\n"
        "<code>WantedBy=multi-user.target</code>\n\n"
        "Lalu:\n"
        "<code>systemctl daemon-reload</code>\n"
        "<code>systemctl enable --now absensi</code>\n"
        "<code>systemctl status absensi</code>\n\n"
        "<i>Paket ini memakai nama <code>absensi</code>; bila box contoh "
        "memakai <code>absensi-v2</code>, sesuaikan.</i>"
    )


def _panduan_pusat_5() -> str:
    return (
        f"<b>🖥️ Panduan Server Pusat · 5/5 — Pemeriksaan akhir</b>\n"
        f"{GARIS}\n"
        "<b>1. Bot menjawab</b>\n"
        "  Kirim <code>/start</code> ke bot → menu muncul.\n\n"
        "<b>2. Admin dikenali</b>\n"
        "  Menu <b>🛡️ Panel Admin</b> terbuka (berarti ADMIN_TG_ID benar).\n\n"
        "<b>3. Channel aktif</b>\n"
        "  Bot mengirim pesan uji ke channel/grup (CHANNEL_ID benar &amp; bot "
        "jadi admin).\n\n"
        "<b>4. Dashboard web</b>\n"
        "  Buka <code>http://IP-PUSAT:8000/dashboard</code> → masukkan "
        "ADMIN_TOKEN → masuk.\n\n"
        "<b>5. Daftar toko &amp; karyawan</b>\n"
        "  🔗 Link Absen → tambahkan Toko 1 (alamat IP box pusat).\n"
        "  👥 Karyawan → tambahkan karyawan pertama.\n\n"
        "<b>6. Uji absen</b>\n"
        "  Dari HP di WiFi toko, buka link absen toko → tercatat.\n\n"
        "<b>7. Backup</b>\n"
        "  💾 Backup → Jalankan Backup, pastikan berhasil.\n\n"
        "<i>Bila semua lolos, server pusat siap. Untuk cabang baru lihat "
        "📘 Panduan Cabang (tombol di bawah).</i>"
    )


@router.callback_query(F.data == "sys:panduan:pusat")
async def cb_panduan_pusat_1(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _panduan_pusat_1(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="▶️ Lanjut 2/5", callback_data="sys:panduan:pusat2")],
        [InlineKeyboardButton(text="↩️ Panduan", callback_data="sys:bantuan")],
    ]))



@router.callback_query(F.data == "sys:panduan:pusat2")
async def cb_panduan_pusat_2(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _panduan_pusat_2(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="▶️ Lanjut 3/5", callback_data="sys:panduan:pusat3")],
        [InlineKeyboardButton(text="↩️ Sebelumnya", callback_data="sys:panduan:pusat")],
    ]))


@router.callback_query(F.data == "sys:panduan:pusat3")
async def cb_panduan_pusat_3(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _panduan_pusat_3(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="▶️ Lanjut 4/5", callback_data="sys:panduan:pusat4")],
        [InlineKeyboardButton(text="↩️ Sebelumnya", callback_data="sys:panduan:pusat2")],
    ]))


@router.callback_query(F.data == "sys:panduan:pusat4")
async def cb_panduan_pusat_4(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _panduan_pusat_4(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="▶️ Lanjut 5/5", callback_data="sys:panduan:pusat5")],
        [InlineKeyboardButton(text="↩️ Sebelumnya", callback_data="sys:panduan:pusat3")],
    ]))


@router.callback_query(F.data == "sys:panduan:pusat5")
async def cb_panduan_pusat_5(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _panduan_pusat_5(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📘 Panduan Cabang", callback_data="sys:bantuan")],
        [InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem")],
    ]))

@router.callback_query(F.data == "sys:bantuan")
async def cb_sys_bantuan(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks_panduan_1(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🖥️ Panduan Server Pusat (dari nol)",
                              callback_data="sys:panduan:pusat")],
        [InlineKeyboardButton(text="▶️ Panduan Cabang 2/4", callback_data="sys:panduan:2")],
        [InlineKeyboardButton(text="📜 Skrip pemasangan cabang",
                              callback_data="sys:panduan:4")],
        [InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem")],
    ]))


@router.callback_query(F.data == "sys:panduan:2")
async def cb_panduan_2(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_panduan_2(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="▶️ Lanjut 3/4", callback_data="sys:panduan:3")],
        [
            InlineKeyboardButton(text="↩️ Sebelumnya", callback_data="sys:bantuan"),
            InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem"),
        ],
    ]))


@router.callback_query(F.data == "sys:panduan:4")
async def cb_panduan_4(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_panduan_4(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬇️ Kirim berkas skrip", callback_data="sys:panduan:skrip")],
        [
            InlineKeyboardButton(text="↩️ Sebelumnya", callback_data="sys:panduan:3"),
            InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem"),
        ],
    ]))


@router.callback_query(F.data == "sys:panduan:skrip")
async def cb_panduan_skrip(cb: CallbackQuery) -> None:
    """Kirim berkas pemasangan-cabang.sh lewat Telegram (siap disalin ke box)."""
    if not await _get_admin_or_notify(cb):
        return
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), SKRIP_CABANG)
    if not os.path.exists(path):
        await cb.answer("Berkas skrip tidak ada di server.", show_alert=True)
        return
    await cb.answer("Mengirim berkas…")
    await cb.message.answer_document(
        FSInputFile(path),
        caption=("<b>📜 Skrip pemasangan box cabang</b>\n"
                 "Kirim berkas ini ke box cabang, taruh di <code>/root</code>, "
                 "lalu jalankan:\n"
                 "<code>bash /root/" + SKRIP_CABANG + " TOKO3 100.64.43.50</code>"),
        parse_mode="HTML")


@router.callback_query(F.data == "sys:panduan:3")
async def cb_panduan_3(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_panduan_3(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏬 Buka Cabang & Bridge", callback_data="sys:cabang")],
        [
            InlineKeyboardButton(text="↩️ Sebelumnya", callback_data="sys:panduan:2"),
            InlineKeyboardButton(text="📜 Skrip otomatis", callback_data="sys:panduan:4"),
        ],
    ]))


@router.callback_query(F.data == "sys:bantuan")
async def cb_sys_bantuan(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks_bantuan_sistem(),
                  InlineKeyboardMarkup(inline_keyboard=[[
                      InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem")]]))


def _teks_cabang(pesan: str = "") -> str:
    """Daftar bridge -- status = hasil Cek Koneksi terakhir (tanpa uji ulang)."""
    daftar = [x for x in _srv_semua() if not x.get("utama")]
    pusat = _srv_semua()[0]["nama"]
    if not daftar:
        isi = ("<i>Belum ada toko cabang yang didaftarkan.</i>\n\n"
               "Tekan <b>➕ Tambah Bridge Cabang</b> bila ada toko cabang yang "
               "menyalurkan absen lewat box lokalnya.")
    else:
        isi = f"Terdaftar : <b>{len(daftar)}</b>\n\n"
        for x in daftar:
            isi += (f"🏬 <b>{x.get('nama') or x.get('ip')}</b>\n"
                    f"  {x['status']}\n"
                    f"  <code>{x['ip']}:{x['port']}</code> · "
                    f"{x.get('jenis', 'LAN')}\n\n")
        isi += ("<i>Tekan <b>🔍 Cek Koneksi</b> untuk menguji jalur ke pusat. "
                "Status di atas adalah hasil cek terakhir.</i>\n")
    return (
        f"<b>🏬 Bridge Toko Cabang</b>\n"
        f"{GARIS}\n"
        f"{isi}"
        + (f"\n{pesan}\n" if pesan else "")
        + f"\n<b>Yang dipantau:</b> box armbian di toko cabang cuma <b>jembatan</b> "
          f"— meneruskan absen karyawan ke server <b>{pusat}</b>. CPU/RAM/suhu "
          "cabang tidak dipantau karena di situ tidak ada aplikasi absensi."
    )


def _kb_cabang() -> InlineKeyboardMarkup:
    rows = []
    for i, d in enumerate(_srv_tambahan()):
        rows.append([InlineKeyboardButton(
            text=f"🔍 Cek Koneksi · {d.get('nama') or d.get('ip')}"[:42],
            callback_data=f"sys:cab:{i}")])
    rows.append([
        InlineKeyboardButton(text="➕ Tambah Cabang", callback_data="sys:srv_tambah"),
        InlineKeyboardButton(text="⚙️ Kelola Cabang", callback_data="sys:kelola"),
    ])
    rows.append([InlineKeyboardButton(text="↩️ Sistem", callback_data="admin:sistem")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "sys:kelola")
async def cb_sys_kelola(cb: CallbackQuery, state: FSMContext) -> None:
    """Area khusus mengubah data cabang -- dipisah agar tidak salah pencet."""
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    daftar = _srv_tambahan()
    isi = ("<i>Belum ada cabang terdaftar.</i>" if not daftar else
           "\n\n".join(f"• <b>{x.get('nama') or x.get('ip')}</b>\n"
                        f"  <code>{x.get('ip')}:{x.get('port') or 8000}</code> · "
                        f"{x.get('jenis', 'LAN')}" for x in daftar))
    rows = [[InlineKeyboardButton(text="➕ Tambah Cabang", callback_data="sys:srv_tambah")]]
    if daftar:
        rows.append([InlineKeyboardButton(text="🗑️ Hapus Cabang",
                                          callback_data="sys:srv_hapus")])
    rows.append([InlineKeyboardButton(text="↩️ Toko & Cabang", callback_data="sys:cabang")])
    await _render(
        cb,
        f"<b>⚙️ Kelola Cabang</b>\n"
        f"{GARIS}\n"
        f"{isi}\n\n"
        "<i>Di sini tempat <b>mengubah</b> data cabang. Halaman sebelumnya "
        "hanya untuk melihat & menguji.</i>",
        InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data == "sys:cabang")
async def cb_sys_cabang(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks_cabang(), _kb_cabang())


# ---------------- PANTAU CABANG (CPU/RAM/suhu/IP/koneksi ke pusat) ----------------
# Tiap STB absensi mengekspos status ringkas di /api/status (tanpa login).
# Pusat membaca endpoint itu lewat Tailscale/LAN, lalu membandingkannya dengan
# koneksi balik ke pusat (ping) supaya kelihatan jalur mana yang bermasalah.


def _ping(ip: str, jumlah: int = 2, jeda: int = 2) -> tuple[bool, int | None]:
    """(hidup, ms rata-rata) -- ICMP lewat perintah ping sistem."""
    try:
        p = subprocess.run(["ping", "-c", str(jumlah), "-W", str(jeda), ip],
                           capture_output=True, text=True, timeout=jumlah * (jeda + 1) + 3)
        out = (p.stdout or "") + (p.stderr or "")
        if p.returncode != 0:
            return False, None
        import re as _re
        m = _re.search(r"min/avg/max[^=]*=\s*([\d.]+)/([\d.]+)", out)
        return True, (int(round(float(m.group(2)))) if m else None)
    except Exception:  # noqa: BLE001
        return False, None


def _host_pusat() -> str:
    try:
        return os.uname().nodename
    except Exception:  # noqa: BLE001
        return ""


def _status_cabang(ip: str, port: int, jeda: float = 4.0) -> dict:
    """Baca /api/status dari box cabang; None di 'data' bila gagal.

    Bila host yang menjawab = host pusat ini, berarti alamat cabang menunjuk
    balik ke pusat (NAT/proxy/port-forward). Hasilnya ditandai "sama_dengan"
    supaya tidak ditampilkan sebagai angka cabang.
    """
    import urllib.request
    url = f"http://{ip}:{port}/api/status"
    hasil = {"online": False, "data": None, "galat": "", "sama_dengan": ""}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "absensi-pusat"})
        with urllib.request.urlopen(req, timeout=jeda) as r:
            isi = r.read().decode("utf-8", "replace")
        hasil["data"] = json.loads(isi)
        hasil["online"] = True
        host = str((hasil["data"] or {}).get("host") or "")
        if host and host == _host_pusat():
            hasil["sama_dengan"] = host
    except Exception as exc:  # noqa: BLE001
        hasil["galat"] = type(exc).__name__

    # Agen HTTP tidak menjawab -> coba jalur SSH (kunci dipasang lewat
    # pemasangan-pantau.sh). Hasilnya berbentuk sama, jadi penampil metrik
    # yang sudah ada tidak perlu diubah.
    if not hasil["online"]:
        try:
            import pantau_cabang
            ssh = pantau_cabang.baca(ip, port)
            if ssh.get("ok") and ssh.get("data"):
                hasil["data"] = ssh["data"]
                hasil["online"] = True
                hasil["galat"] = ""
                hasil["sumber"] = "ssh"
                host = str((hasil["data"] or {}).get("host") or "")
                if host and host == _host_pusat():
                    hasil["sama_dengan"] = host
        except Exception as exc:  # noqa: BLE001
            hasil["galat_ssh"] = type(exc).__name__
    return hasil


def _uji_jalur_cabang(ip: str, port: int, jeda: float = 8.0) -> dict:
    """Uji satu box cabang. Hanya MEMBACA (GET) -- tidak menulis apa pun.

    Yang dinilai:
      1. Jembatan  : ping ke box (hidup / mati, berapa ms)
      2. Ke pusat  : apakah permintaan sampai & dijawab pusat (dari jawaban
                     pintu absen) + berapa lama
      3. Pintu     : apakah endpoint absen merespons
    Jawaban 400/403 DARI pusat = jalur sehat (pusat menolak karena kode toko
    uji memang tidak terdaftar), bukan gangguan.
    """
    import socket as _sk
    import time as _waktu
    import urllib.request
    hidup, ms = _ping(ip, jumlah=2)
    hasil = {"hidup": hidup, "ms": ms, "pusat": None, "absen": None,
             "detik": None, "sebab": "", "tip": ""}

    def ambil(url: str):
        req = urllib.request.Request(url, headers={"User-Agent": "absensi-pusat-uji"})
        return urllib.request.urlopen(req, timeout=jeda).read().decode("utf-8", "replace")

    url = f"http://{ip}:{port}/api/absen-toko?emp_id=UJI&toko=UJI"
    t0 = _waktu.monotonic()
    try:
        ambil(url)
        hasil.update(pusat=True, absen=True)
    except Exception as exc:  # noqa: BLE001
        kode = getattr(exc, "code", None)
        hasil["absen"] = kode in (400, 401, 403, 422)
        hasil["pusat"] = bool(hasil["absen"])       # dijawab pusat = jalur sampai
        if not hasil["absen"]:
            if isinstance(exc, _sk.timeout) or "timed out" in str(exc).lower():
                hasil["sebab"] = "batas waktu"
                hasil["tip"] = ("Internet box cabang / Tailscale lambat atau putus. "
                                "Cek di box: <code>tailscale status</code>, "
                                "<code>ping 100.64.43.50</code>.")
            elif isinstance(exc, _sk.gaierror):
                hasil["sebab"] = "alamat tidak dikenal"
                hasil["tip"] = "IP cabang salah atau DNS bermasalah."
            elif isinstance(exc, ConnectionRefusedError):
                hasil["sebab"] = "port ditolak"
                hasil["tip"] = ("Port tidak dilayani di box itu. Cek: "
                                "<code>systemctl status shop-agent</code>.")
            else:
                hasil["sebab"] = type(exc).__name__
                hasil["tip"] = "Periksa box cabang (nyala, jaringan, agen toko)."
    hasil["detik"] = round(_waktu.monotonic() - t0, 2)

    # Metrik box cabang ITU SENDIRI. Agen versi baru menjawab /status-lokal;
    # kalau agen lama (belum ada rute itu), /api/status akan diteruskan ke pusat
    # dan hasilnya kita TOLAK (host sama dengan pusat = bukan data cabang).
    if hasil["pusat"]:
        for jalur in ("/status-lokal", "/api/status"):
            try:
                m = json.loads(ambil(f"http://{ip}:{port}{jalur}"))
            except Exception:  # noqa: BLE001
                continue
            host = str(m.get("host") or "")
            if host and host == _host_pusat():
                continue          # itu data pusat, bukan cabang
            hasil["metrik"] = m
            break
    return hasil


def _teks_metrik_cabang(m: dict | None) -> str:
    """Bagian metrik box cabang (CPU/RAM/suhu/storage/IP) bila tersedia."""
    if not m:
        return ("\n<b>Kondisi box</b>\n"
                "  <i>tidak tersedia — agen di cabang belum versi baru</i>\n\n")
    ram, disk = m.get("ram") or {}, m.get("disk") or {}
    suhu = m.get("suhu")
    tanda = ("🔥" if (suhu or 0) >= 80 else "🌡️" if (suhu or 0) >= 70
             else "🟠" if (suhu or 0) >= 60 else "🟢")
    ket_suhu = f"<b>{suhu:.1f}°C</b> {tanda}" if suhu is not None else "<i>n/a</i>"
    cpu = m.get("cpu") or 0.0
    ip_rows = ""
    for x in (m.get("ip") or []):
        ip_rows += (f"  {x.get('jenis', '-'):<10} <code>{x.get('ip')}</code>"
                    f" {'🟢' if x.get('aktif') else '⚪'}\n")
    asal = " · via SSH" if str(m.get("sumber") or "") == "ssh" else " · via agen"
    return (
        f"\n<b>Kondisi box cabang</b>{asal}\n"
        f"  Perangkat : {_pendek(str(m.get('model') or '-'), 30)} · "
        f"{m.get('n_cpu', '-')} core\n"
        f"  Uptime    : <b>{m.get('uptime', '-')}</b>\n"
        f"  Suhu      : {ket_suhu}\n"
        f"  CPU       : <b>{cpu:.0f}%</b> {_bar(cpu, 8)}\n"
        f"  RAM       : <b>{(ram.get('persen') or 0):.0f}%</b>\n"
        f"  Storage   : <b>{(disk.get('persen') or 0):.0f}%</b>\n"
        + (f"  IP        :\n{ip_rows}" if ip_rows else "  IP        : <i>n/a</i>\n")
        + "\n"
    )


def _teks_pantau(d: dict) -> str:
    nama = d.get("nama") or d.get("ip")
    ip, port = d.get("ip"), int(d.get("port") or 8000)
    u = _uji_jalur_cabang(ip, port)

    jal = ("🟢 hidup" + (f" · {u['ms']} ms" if u["ms"] is not None else "")
           if u["hidup"] else "🔴 tidak menjawab ping")
    if u["pusat"]:
        ke_pusat = f"🟢 sampai · dijawab pusat ({u['detik']} dtk)"
    else:
        ke_pusat = f"🔴 tidak terjawab ({u['detik']} dtk)"
    pintu = "🟢 menjawab" if u["absen"] else "🔴 tidak menjawab"

    if u["hidup"] and u["pusat"] and u["absen"]:
        kesimpulan = ("✅ <b>Siap</b> — absen karyawan toko ini sampai ke server "
                      "pusat.")

        def tindakan():
            return "Tidak perlu tindakan."
    elif not u["hidup"]:
        kesimpulan = ("⚠️ <b>Box cabang tidak terjangkau</b> — karyawan toko ini "
                      "<b>tidak bisa absen</b>.")
    else:
        kesimpulan = ("⚠️ <b>Box hidup, tetapi absen tidak sampai ke pusat</b> — "
                      "karyawan toko ini <b>belum bisa absen</b>.")
    if u["hidup"] and u["pusat"] and u["absen"]:
        tindakan = "Tidak perlu tindakan."
    elif not u["hidup"]:
        tindakan = ("Nyalakan box cabang, pastikan tersambung listrik &amp; WiFi. "
                    "Lalu cek ulang di sini.")
    else:
        tindakan = u["tip"] or ("Cek koneksi internet box cabang; "
                                "pastikan agen toko berjalan.")

    return (
        f"<b>🏬 {nama}</b>\n"
        f"{GARIS}\n"
        f"Peran  : jembatan absen (bukan server absensi)\n"
        f"Alamat : <code>{ip}:{port}</code> · {d.get('jenis', 'LAN')}\n\n"
        f"<b>Uji jalur</b>\n"
        f"  Jembatan   : {jal}\n"
        f"  Ke pusat   : {ke_pusat}\n"
        f"  Pintu absen: {pintu}\n"
        + (f"  Sebab      : <b>{u['sebab']}</b>\n" if u["sebab"] else "")
        + f"\n{kesimpulan}\n"
        + _teks_metrik_cabang(u.get("metrik"))
        + f"<b>Yang perlu dilakukan</b>\n  {tindakan}\n\n"
        f"<i>Diuji {db.now_wib().strftime('%H:%M:%S')} WIB · data tidak diubah</i>"
    )


def _kb_pantau(idx: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔍 Cek Koneksi Lagi", callback_data=f"sys:cab:{idx}")],
        [InlineKeyboardButton(text="↩️ Bridge Cabang", callback_data="sys:cabang")],
    ])


@router.callback_query(F.data.startswith("sys:cab:"))
async def cb_cab_pantau(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    try:
        idx = int(cb.data.split(":")[2])
        d = _srv_tambahan()[idx]
    except (ValueError, IndexError, TypeError):
        await cb.answer("Cabang tidak ditemukan.", show_alert=True)
        return
    await cb.answer("Mengecek koneksi…")
    teks = _teks_pantau(d)
    jam = db.now_wib().strftime("%d-%m %H:%M")
    if "Jembatan siap" in teks:
        ringkas = f"🟢 siap · dicek {jam}"
    elif "Jembatan mati" in teks:
        ringkas = f"🔴 mati · dicek {jam}"
    else:
        ringkas = f"⚠️ terganggu · dicek {jam}"
    daftar = _srv_tambahan()
    for x in daftar:
        if str(x.get("ip")) == str(d.get("ip")):
            x["status_terakhir"] = ringkas
    try:
        _srv_simpan(daftar)
    except Exception:  # noqa: BLE001
        pass
    await _render(cb, teks, _kb_pantau(idx))


@router.callback_query(F.data == "sys:srv_tambah")
async def cb_srv_tambah(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await state.set_state(AdminStates.waiting_srv_nama)
    await _render(
        cb,
        f"<b>➕ Tambah Bridge Cabang</b>\n"
        f"{GARIS}\n"
        "Ketik <b>nama toko cabang</b>, mis. <code>Toko 2</code> atau "
        "<code>Cabang Ciomas</code>.\n\n"
        "<i>Kirim /batal untuk membatalkan.</i>",
        kb_input("admin:sistem"))


@router.message(AdminStates.waiting_srv_nama)
async def st_srv_nama(msg: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(msg):
        return
    nama = " ".join((msg.text or "").split())[:24]
    if len(nama) < 2:
        await msg.answer("Nama terlalu pendek. Contoh: <code>AX810</code>",
                         parse_mode="HTML")
        return
    await state.update_data(srv_nama=nama)
    await state.set_state(AdminStates.waiting_srv_ip)
    await msg.answer(f"Cabang: <b>{nama}</b>\n\nKetik <b>IP Tailscale</b> box "
                     "absensi toko itu (kolom 100.x.y.z), mis. "
                     "<code>100.115.22.46</code>.\n\n"
                     "<i>Pakai Tailscale bila toko jauh/beda jaringan; IP LAN "
                     "boleh juga selama pusat bisa menjangkau.</i>",
                     parse_mode="HTML", reply_markup=kb_input("admin:sistem"))


@router.message(AdminStates.waiting_srv_ip)
async def st_srv_ip(msg: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(msg):
        return
    import ipaddress
    ip = (msg.text or "").strip()
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        await msg.answer("IP tidak valid. Contoh: <code>192.168.2.5</code>",
                         parse_mode="HTML")
        return
    await state.update_data(srv_ip=ip)
    await state.set_state(AdminStates.waiting_srv_port)
    await msg.answer("Port yang dipakai jembatan itu, umumnya <code>8000</code>:",
                     parse_mode="HTML", reply_markup=kb_input("admin:sistem"))


@router.message(AdminStates.waiting_srv_port)
async def st_srv_port(msg: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(msg):
        return
    port = "".join(ch for ch in (msg.text or "") if ch.isdigit())
    if not port or not (1 <= int(port) <= 65535):
        await msg.answer("Port harus angka 1-65535. Contoh: <code>8000</code>",
                         parse_mode="HTML")
        return
    data = await state.get_data()
    daftar = _srv_tambahan()
    daftar = [d for d in daftar if str(d.get("ip")) != data.get("srv_ip")]
    ip_baru = str(data.get("srv_ip"))
    jenis = "Tailscale" if ip_baru.startswith("100.") else "LAN"
    daftar.append({"nama": data.get("srv_nama") or ip_baru,
                   "ip": ip_baru, "port": int(port), "jenis": jenis})
    _srv_simpan(daftar)
    await state.clear()
    hidup = _port_hidup(data.get("srv_ip"), int(port))
    pesan = ("✅ Bridge cabang ditambahkan dan <b>terhubung</b>." if hidup
             else "⚠️ Cabang ditambahkan, tapi belum terjangkau (cek IP/port).")
    await msg.answer(_teks_cabang(pesan), reply_markup=_kb_cabang(), parse_mode="HTML")


@router.callback_query(F.data == "sys:srv_hapus")
async def cb_srv_hapus(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    daftar = _srv_tambahan()
    if not daftar:
        await cb.answer("Belum ada bridge cabang.", show_alert=True)
        return
    rows = [[InlineKeyboardButton(text=f"🗑️ {d['nama']} ({d['ip']})"[:40],
                                  callback_data=f"sys:srv_hapus_ok:{i}")]
            for i, d in enumerate(daftar)]
    rows.append([InlineKeyboardButton(text="↩️ Kelola Cabang", callback_data="sys:cabang")])
    await _render(cb, f"<b>🗑️ Hapus Cabang</b>\n{GARIS}\nPilih bridge toko cabang "
                      "yang mau dihapus dari daftar.", InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("sys:srv_hapus_ok:"))
async def cb_srv_hapus_ok(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    try:
        idx = int(cb.data.split(":")[2])
        daftar = _srv_tambahan()
        nama = daftar[idx]["nama"]
        daftar.pop(idx)
        _srv_simpan(daftar)
    except (ValueError, IndexError):
        await cb.answer("Cabang tidak ditemukan.", show_alert=True)
        return
    await _render(cb, _teks_cabang(f"🗑️ Cabang <b>{nama}</b> dihapus."), _kb_pusat())


# ---------------- STATUS SERVER (CPU / suhu / RAM / storage) ----------------
def _baca(p: str) -> str:
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:  # noqa: BLE001
        return ""


def _cpu_persen() -> float | None:
    """Beban CPU dari selisih /proc/stat (~0,25 detik). None bila gagal."""
    def baca():
        baris = _baca("/proc/stat").splitlines()[0].split()
        nilai = [int(x) for x in baris[1:]]
        total = sum(nilai)
        idle = nilai[3] + (nilai[4] if len(nilai) > 4 else 0)
        return total, idle

    try:
        t1, i1 = baca()
        _jam_sistem.sleep(0.25)
        t2, i2 = baca()
        dt, di = t2 - t1, i2 - i1
        if dt <= 0:
            return None
        return max(0.0, min(100.0, (1.0 - di / dt) * 100.0))
    except Exception:  # noqa: BLE001
        return None


def _suhu_c() -> float | None:
    """Suhu CPU dari thermal zone / hwmon (mili-derajat Celsius)."""
    kandidat = []
    for i in range(4):
        kandidat.append(f"/sys/class/thermal/thermal_zone{i}/temp")
    for i in range(4):
        kandidat.append(f"/sys/class/hwmon/hwmon{i}/temp1_input")
    for p in kandidat:
        v = _baca(p)
        if v.isdigit():
            n = int(v)
            if 1000 <= n <= 150000:      # 1..150 C dalam mili-derajat
                return n / 1000.0
    return None


def _ram() -> dict:
    d = {}
    for baris in _baca("/proc/meminfo").splitlines():
        bagi = baris.split(":")
        if len(bagi) == 2:
            d[bagi[0]] = bagi[1].strip()
    def kb(kunci: str) -> int:
        v = d.get(kunci, "0 kB").split()[0]
        return int(v) if v.isdigit() else 0
    total = kb("MemTotal")
    tersedia = kb("MemAvailable") or kb("MemFree")
    return {"total_kb": total, "tersedia_kb": tersedia,
            "dipakai_kb": max(0, total - tersedia)}


def _storage() -> dict:
    """Pemakaian disk untuk partisi akar (tempat DB & log)."""
    try:
        st = os.statvfs("/")
        total = st.f_blocks * st.f_frsize
        bebas = st.f_bavail * st.f_frsize
        dipakai = total - st.f_bfree * st.f_frsize
        persen = (dipakai / total * 100.0) if total else 0.0
        return {"total": total, "dipakai": dipakai, "bebas": bebas, "persen": persen}
    except Exception:  # noqa: BLE001
        return {"total": 0, "dipakai": 0, "bebas": 0, "persen": 0.0}


def _ukuran(n: float) -> str:
    for satuan in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or satuan == "TB":
            return f"{n:.1f} {satuan}" if satuan not in ("B", "KB") else f"{n:.0f} {satuan}"
        n /= 1024.0
    return f"{n:.1f} TB"


def _pendek(teks: str, maks: int = 34) -> str:
    """Potong teks di batas kata terakhir yang masih muat."""
    teks = " ".join(str(teks or "").split())
    if len(teks) <= maks:
        return teks
    potong = teks[:maks].rsplit(" ", 1)[0]
    return (potong or teks[:maks]).rstrip(" ,-(") + "\u2026"


def _bar(persen: float, lebar: int = 10) -> str:
    """Bar progres berbasis blok."""
    p = max(0.0, min(100.0, persen))
    isi = int(round(p / 100.0 * lebar))
    return "█" * isi + "░" * (lebar - isi)


def _ip_lokal() -> list[dict]:
    """Semua IPv4 perangkat ini (kec. loopback) + statusnya benar-benar dipakai.

    IP diambil dari interface (ioctl SIOCGIFADDR). Status "dipakai" ditentukan
    oleh tabel rute: IP yang pernah terpilih sebagai sumber rute = aktif
    (mis. IP yang dipakai mengakses internet). Sisanya = terpasang tapi pasif.
    """
    import fcntl
    import socket
    import struct

    def ip_if(nama: str) -> str:
        s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            paket = struct.pack("256s", nama[:15].encode())
            return socket.inet_ntoa(fcntl.ioctl(s_.fileno(), 0x8915, paket)[20:24])
        except Exception:  # noqa: BLE001
            return ""
        finally:
            s_.close()

    # Jalur "aktif" = interface yang dipakai rute default (jalur internet).
    # /proc/net/route: destination hex little-endian; 00000000 = default.
    aktif_if = set()
    for baris in _baca("/proc/net/route").splitlines()[1:]:
        bagian = baris.split()
        if len(bagian) >= 8 and bagian[1] == "00000000" and bagian[0]:
            aktif_if.add(bagian[0])
    # urutan perangkat: kabel dulu, lalu WiFi, lalu Tailscale
    urutan = {"eth0": 0, "wlan0": 1, "tailscale0": 2}
    hasil = []
    try:
        nama_if = sorted(os.listdir("/sys/class/net"),
                         key=lambda n: (urutan.get(n, 9), n))
    except Exception:  # noqa: BLE001
        nama_if = []
    for nama in nama_if:
        if nama == "lo":
            continue
        ip = ip_if(nama)
        if not ip:
            continue
        if nama == "tailscale0":
            jenis = "🌐 Tailscale"
        elif os.path.isdir(f"/sys/class/net/{nama}/wireless"):
            jenis = "📶 WiFi"
        else:
            jenis = "🔌 Kabel"
        hasil.append({"if": nama, "jenis": jenis, "ip": ip,
                      "aktif": nama in aktif_if})
    return hasil


def _status_server() -> dict:
    cpu = _cpu_persen()
    try:
        la1, la5, la15 = os.getloadavg()
    except Exception:  # noqa: BLE001
        la1 = la5 = la15 = 0.0
    try:
        n_cpu = os.cpu_count() or 1
    except Exception:  # noqa: BLE001
        n_cpu = 1
    ram = _ram()
    disk = _storage()
    try:
        up = float(_baca("/proc/uptime").split()[0])
        hari, sisa = divmod(int(up), 86400)
        jam, sisa2 = divmod(sisa, 3600)
        menit = sisa2 // 60
        uptime = (f"{hari}h {jam}j" if hari else (f"{jam}j {menit}m" if jam else f"{menit}m"))
    except Exception:  # noqa: BLE001
        uptime = "-"
    suhu = _suhu_c()
    return {
        "cpu": cpu, "n_cpu": n_cpu,
        "load1": la1, "load5": la5, "load15": la15,
        "suhu": suhu, "ram": ram, "disk": disk, "uptime": uptime,
        "freq": _baca("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq"),
        "model": _baca("/proc/device-tree/model").rstrip("\x00") or "ARM64",
    }


def _teks_ip_lokal() -> str:
    """Bagian "Alamat IP" untuk menu Status Server."""
    daftar = _ip_lokal()
    if not daftar:
        return "<b>Alamat IP</b>\n  <i>tidak terdeteksi</i>\n"
    baris = "\n".join(
        f"  {d['jenis']:<12} <code>{d['ip']}</code>"
        f" {'🟢' if d['aktif'] else '⚪'}" for d in daftar)
    aktif = sum(1 for d in daftar if d["aktif"])
    return (f"<b>Alamat IP</b> ({len(daftar)} IP · {aktif} jalur internet)\n"
            f"{baris}\n"
            "  <i>🟢 jalur internet utama · ⚪ cadangan / khusus akses</i>\n")


def _bar(persen: float, lebar: int = 10) -> str:  # noqa: F811
    """Bar progres blok (versi lebar fleksibel untuk pantau cabang)."""
    p = max(0.0, min(100.0, persen))
    isi = int(round(p / 100.0 * lebar))
    return "█" * isi + "░" * (lebar - isi)


def status_json() -> dict:
    """Ringkasan mesin untuk /api/status (dibaca pusat). Bebas data karyawan."""
    s_ = _status_server()
    ram, disk = s_["ram"], s_["disk"]
    total = ram["total_kb"] * 1024
    persen = (ram["dipakai_kb"] / ram["total_kb"] * 100.0) if ram["total_kb"] else 0.0
    return {
        "app": SERVICE_NAME,
        "host": os.uname().nodename if hasattr(os, "uname") else "-",
        "model": s_["model"], "n_cpu": s_["n_cpu"], "uptime": s_["uptime"],
        "cpu": round(s_["cpu"], 1) if s_["cpu"] is not None else None,
        "suhu": round(s_["suhu"], 1) if s_["suhu"] is not None else None,
        "ram": {"total_kb": ram["total_kb"], "dipakai_kb": ram["dipakai_kb"],
                "persen": round(persen, 1)},
        "disk": {"persen": round(disk["persen"], 1), "total": disk["total"],
                 "bebas": disk["bebas"]},
        "ip": [{"if": d["if"], "jenis": d["jenis"], "ip": d["ip"],
                "aktif": d["aktif"]} for d in _ip_lokal()],
        "layanan_aktif": bool(_info_layanan().get("aktif")),
        "waktu": db.now_wib().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _teks_status_server() -> str:
    s = _status_server()
    rp = s["ram"]
    ram_persen = (rp["dipakai_kb"] / rp["total_kb"] * 100.0) if rp["total_kb"] else 0.0
    dk = s["disk"]
    suhu = s["suhu"]
    if suhu is None:
        ket_suhu = "<i>tidak tersedia</i>"
    else:
        if suhu >= 80:
            tanda = "🔥"
        elif suhu >= 70:
            tanda = "🌡️"
        elif suhu >= 60:
            tanda = "🟠"
        else:
            tanda = "🟢"
        ket_suhu = f"<b>{suhu:.1f}°C</b> {tanda}"
    cpu = s["cpu"]
    ket_cpu = f"<b>{cpu:.0f}%</b>" if cpu is not None else "<i>n/a</i>"
    bar_cpu = _bar(cpu or 0.0)
    freq = ""
    if s["freq"].isdigit():
        freq = f" ({int(s['freq']) / 1000:.0f} MHz)"
    pakai_load = s["load1"] / s["n_cpu"] * 100 if s["n_cpu"] else 0
    return (
        f"<b>📊 Status Lengkap Server</b>\n"
        f"{GARIS}\n"
        f"<code>{_pendek(s['model'])}</code> · {s['n_cpu']} core{freq}\n"
        f"Uptime: <b>{s['uptime']}</b>\n\n"
        f"<b>CPU</b> {bar_cpu} {ket_cpu}\n"
        f"  Load: {s['load1']:.2f} · {s['load5']:.2f} · {s['load15']:.2f}"
        f" ({pakai_load:.0f}% dari {s['n_cpu']} core)\n\n"
        f"<b>Suhu</b> {ket_suhu}\n\n"
        f"<b>RAM</b> {_bar(ram_persen)} <b>{ram_persen:.0f}%</b>\n"
        f"  Dipakai : {_ukuran(rp['dipakai_kb'] * 1024)}"
        f" / {_ukuran(rp['total_kb'] * 1024)}\n"
        f"  Tersedia: {_ukuran(rp['tersedia_kb'] * 1024)}\n\n"
        f"<b>Storage</b> {_bar(dk['persen'])} <b>{dk['persen']:.0f}%</b>\n"
        f"  Dipakai : {_ukuran(dk['dipakai'])} / {_ukuran(dk['total'])}\n"
        f"  Bebas   : {_ukuran(dk['bebas'])}\n\n"
        + _teks_ip_lokal()
        + f"\n<i>Diperbarui {db.now_wib().strftime('%H:%M:%S')} WIB</i>"
    )


def _kb_status_server() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Perbarui", callback_data="sys:status_server")],
        [InlineKeyboardButton(text="↩️ Hardware", callback_data="sys:hardware")],
    ])


# ---------------- BACKUP MANUAL + RIWAYAT ----------------
BACKUP_SKRIP = "/root/bin/absensi-backup.sh"
BACKUP_RIWAYAT = "/opt/absensi-v2/backup_riwayat.txt"
BACKUP_TUJUAN = "PC8 · D:\\BACKUP HERMES\\Absensi HG680P-Absen"

BACKUP_SKRIP_PC1 = "/root/bin/absensi-backup-pc1.sh"
BACKUP_RIWAYAT_PC1 = "/opt/absensi-v2/backup_riwayat_pc1.txt"
BACKUP_TUJUAN_PC1 = "PC1 · D:\\BACKUP ABSENSI\\<tanggal>"
BACKUP_JADWAL_PC1 = "tiap hari 11:00 WIB"

_BACKUP_SIBUK: dict[int, float] = {}


def _baca_riwayat(batas: int = 10, jalur: str = BACKUP_RIWAYAT) -> list[dict]:
    """Baris riwayat: waktu|status|file/ket|ukuran|host (terbaru di atas)."""
    hasil = []
    try:
        with open(jalur, "r", encoding="utf-8", errors="replace") as f:
            baris = [b.rstrip("\n") for b in f if b.strip()]
    except FileNotFoundError:
        return []
    except Exception:  # noqa: BLE001
        return []
    for b in reversed(baris):
        bagian = b.split("|")
        if len(bagian) < 4:
            continue
        waktu, status, ket, ukuran = bagian[0], bagian[1], bagian[2], bagian[3]
        host = bagian[4] if len(bagian) > 4 else ""
        hasil.append({"waktu": waktu, "status": status, "ket": ket,
                      "ukuran": ukuran, "host": host})
        if len(hasil) >= batas:
            break
    return hasil


def _baca_riwayat_pc1(batas: int = 10) -> list[dict]:
    """Riwayat backup PC1 (terbaru di atas)."""
    return _baca_riwayat(batas, jalur=BACKUP_RIWAYAT_PC1)


def _waktu_rapi(stempel: str) -> str:
    """20261128-002420 -> 28/11/2026 00:24"""
    try:
        return (stempel[6:8] + "/" + stempel[4:6] + "/" + stempel[0:4] + " "
                + stempel[9:11] + ":" + stempel[11:13])
    except Exception:  # noqa: BLE001
        return stempel


def _teks_backup(pesan: str = "") -> str:
    riw_pc1 = _baca_riwayat_pc1(5)
    ada_pc1 = os.path.exists(BACKUP_SKRIP_PC1)
    if riw_pc1:
        sukses_pc1 = sum(1 for r in riw_pc1 if r["status"] == "ok")
        terakhir_pc1 = riw_pc1[0]
        baris_pc1 = (
            f"Terakhir : <b>{_waktu_rapi(terakhir_pc1['waktu'])}</b>"
            + (" ✅" if terakhir_pc1["status"] == "ok" else " ❌")
        )
    else:
        sukses_pc1 = 0
        baris_pc1 = "Terakhir : <i>belum pernah</i>"

    riw = _baca_riwayat(5)
    ada_skrip = os.path.exists(BACKUP_SKRIP)
    if riw:
        sukses = sum(1 for r in riw if r["status"] == "ok")
        terakhir = riw[0]
        baris_terakhir = (
            f"Terakhir : <b>{_waktu_rapi(terakhir['waktu'])}</b>"
            + (" ✅" if terakhir["status"] == "ok" else " ❌")
        )
    else:
        sukses = 0
        baris_terakhir = "Terakhir : <i>belum pernah</i>"
    return (
        f"<b>💾 Backup</b>\n"
        f"{GARIS}\n"
        f"<b>PC1</b> (utama, otomatis {BACKUP_JADWAL_PC1})\n"
        f"Tujuan   : <b>{BACKUP_TUJUAN_PC1}</b>\n"
        f"{baris_pc1}\n"
        f"Riwayat  : {len(riw_pc1)} terakhir · {sukses_pc1} berhasil\n"
        + (f"Skrip    : {'siap ✅' if ada_pc1 else '<b>tidak ada ❌</b>'}\n")
        + f"\n<b>PC8</b> (manual)\n"
        f"Tujuan   : <b>{BACKUP_TUJUAN}</b>\n"
        f"{baris_terakhir}\n"
        f"Riwayat  : {len(riw)} terakhir · {sukses} berhasil\n"
        + (f"Skrip    : {'siap ✅' if ada_skrip else '<b>tidak ada ❌</b>'}\n")
        + (f"\n{pesan}\n" if pesan else "\n")
        + "Isi: database + kode program. Proses ±20-40 detik (PC1) / ±5-20 detik (PC8)."
    )


def _kb_backup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💾 Backup ke PC1", callback_data="sys:backup_pc1"),
         InlineKeyboardButton(text="📜 Riwayat PC1", callback_data="sys:backup_riwayat_pc1")],
        [InlineKeyboardButton(text="💾 Backup ke PC8", callback_data="sys:backup_ok"),
         InlineKeyboardButton(text="📜 Riwayat PC8", callback_data="sys:backup_riwayat")],
        [InlineKeyboardButton(text="↩️ Software", callback_data="sys:software")],
    ])


@router.callback_query(F.data == "sys:backup")
async def cb_backup(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_backup(), _kb_backup())


async def _jalankan_backup(cb: CallbackQuery, *, skrip: str, tujuan: str, timeout: int) -> None:
    """Jalankan skrip backup (ABSENSI_BACKUP_JSON=1) dan render hasilnya."""
    if not await _get_admin_or_notify(cb):
        return
    uid = cb.from_user.id
    kini = _mono()
    if uid in _BACKUP_SIBUK and kini - _BACKUP_SIBUK[uid] < 120:
        await cb.answer("Backup masih berjalan, tunggu…", show_alert=True)
        return
    _BACKUP_SIBUK[uid] = kini
    await _render(cb, "<b>💾 Backup sedang berjalan…</b>\n\n"
                      f"Menyiapkan database, mengirim ke <b>{tujuan}</b>, lalu memverifikasi.\n"
                      "Mohon tunggu, bot tetap jalan.", _kb_backup())
    try:
        proses = await asyncio.create_subprocess_exec(
            "/bin/bash", skrip,
            env={**os.environ, "ABSENSI_BACKUP_JSON": "1"},
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        keluaran, _ = await asyncio.wait_for(proses.communicate(), timeout=timeout)
        teks_out = (keluaran or b"").decode("utf-8", "replace").strip()
        data = {}
        for baris in teks_out.splitlines():
            baris = baris.strip()
            if baris.startswith("{"):
                try:
                    data = json.loads(baris)
                    break
                except Exception:  # noqa: BLE001
                    pass
        if not data:
            pesan = f"❌ <b>Backup gagal</b>\n<code>{teks_out[-300:] or 'tanpa keluaran'}</code>"
        elif data.get("status") == "ok":
            ukuran = int(data.get("ukuran") or 0)
            pesan = ("✅ <b>backup berhasil</b>\n"
                     f"File   : <code>{data.get('file', '-')}</code>\n"
                     f"Ukuran : {_ukuran(ukuran)}\n"
                     f"Tujuan : {data.get('host', '-')} · {tujuan}")
        else:
            pesan = ("❌ <b>Backup gagal</b>\n"
                     f"Alasan : {data.get('pesan', 'tidak diketahui')}")
    except asyncio.TimeoutError:
        pesan = f"❌ <b>Backup gagal</b>\nProses melebihi {timeout} detik (tujuan mungkin mati)."
    except Exception as exc:  # noqa: BLE001
        pesan = f"❌ <b>Backup gagal</b>\n<code>{str(exc)[:200]}</code>"
    finally:
        _BACKUP_SIBUK.pop(uid, None)
    await _render(cb, _teks_backup(pesan), _kb_backup())


@router.callback_query(F.data == "sys:backup_ok")
async def cb_backup_jalan(cb: CallbackQuery) -> None:
    await _jalankan_backup(cb, skrip=BACKUP_SKRIP, tujuan=BACKUP_TUJUAN, timeout=180)


@router.callback_query(F.data == "sys:backup_pc1")
async def cb_backup_jalan_pc1(cb: CallbackQuery) -> None:
    await _jalankan_backup(cb, skrip=BACKUP_SKRIP_PC1, tujuan=BACKUP_TUJUAN_PC1, timeout=300)


def _teks_riwayat(judul: str, tujuan: str, riw: list[dict], total: int, catatan: str) -> str:
    if not riw:
        return (f"<b>{judul}</b>\n\n<i>Belum ada backup yang tercatat.</i>\n\n"
                "Jalankan backup pertama lewat tombol backup.")
    baris = []
    for r in riw:
        if r["status"] == "ok":
            uk = _ukuran(int(r["ukuran"] or 0))
            baris.append(f"✅ <code>{_waktu_rapi(r['waktu'])}</code> · {uk}"
                         + (f" · {r['host']}" if r["host"] else ""))
        else:
            baris.append(f"❌ <code>{_waktu_rapi(r['waktu'])}</code> · {r['ket'][:60]}")
    return (f"<b>{judul}</b>\n{GARIS}\n"
            f"Tujuan: <b>{tujuan}</b>\nTotal tercatat: {total} kali\n\n"
            + "\n".join(baris)
            + (f"\n\n<i>{catatan}</i>" if catatan else ""))


@router.callback_query(F.data == "sys:backup_riwayat")
async def cb_backup_riwayat(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    riw = _baca_riwayat(15)
    await _render(
        cb,
        _teks_riwayat("📜 Riwayat Backup PC8", BACKUP_TUJUAN, riw,
                      len(_baca_riwayat(999)),
                      "Arsip lama di PC8 dirotasi otomatis (simpan 14 terakhir)."),
        _kb_backup(),
    )


@router.callback_query(F.data == "sys:backup_riwayat_pc1")
async def cb_backup_riwayat_pc1(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    riw = _baca_riwayat_pc1(15)
    await _render(
        cb,
        _teks_riwayat("📜 Riwayat Backup PC1", BACKUP_TUJUAN_PC1, riw,
                      len(_baca_riwayat_pc1(999)),
                      f"Otomatis {BACKUP_JADWAL_PC1}. Folder tujuan per hari."),
        _kb_backup(),
    )


@router.callback_query(F.data == "sys:status_server")
async def cb_status_server(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    try:
        teks = _teks_status_server()
    except Exception as exc:  # noqa: BLE001
        await cb.answer(f"Gagal membaca status: {exc}"[:190], show_alert=True)
        return
    await _render(cb, teks, _kb_status_server())


@router.callback_query(F.data == "sys:refresh")
async def cb_sys_refresh(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    global SESI_LAP, SESI_KEU
    SESI_LAP.clear()
    SESI_KEU.clear()
    with db.get_conn() as conn:
        n_emp = conn.execute("SELECT COUNT(*) c FROM employees WHERE is_active=1").fetchone()["c"]
        n_att = conn.execute("SELECT COUNT(*) c FROM attendances WHERE work_date=?",
                             (db.now_wib().strftime("%Y-%m-%d"),)).fetchone()["c"]
    cek = f"{n_emp} karyawan aktif · {n_att} absen hari ini"
    await cb.answer("Data dimuat ulang", show_alert=False)
    await _render(cb, _teks_pusat(f"✅ <i>Refresh selesai — {cek}</i>"), _kb_pusat())


@router.callback_query(F.data == "sys:restart")
async def cb_sys_restart(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    _RESTART_MENUNGGU[cb.from_user.id] = _mono()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Ya, restart sekarang", callback_data="sys:restart_ok")],
        [InlineKeyboardButton(text="❌ Batal", callback_data="sys:restart_batal")],
    ])
    await _render(
        cb,
        f"<b>♻️ Restart Layanan</b>\n"
        f"{GARIS}\n"
        "Layanan <b>absensi</b> di server pusat akan dimuat ulang:\n"
        "• Bot berhenti ±5-10 detik\n"
        "• Absen &amp; dashboard tidak tersedia sementara\n"
        "• Absen dari toko cabang juga tertunda selama itu\n"
        "• Data <b>tidak</b> terpengaruh\n\n"
        "Lanjutkan?",
        kb,
    )


@router.callback_query(F.data == "sys:restart_batal")
async def cb_sys_restart_batal(cb: CallbackQuery) -> None:
    _RESTART_MENUNGGU.pop(cb.from_user.id, None)
    await _render(cb, _teks_pusat(), _kb_pusat())


@router.callback_query(F.data == "sys:restart_ok")
async def cb_sys_restart_ok(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    mulai = _RESTART_MENUNGGU.pop(cb.from_user.id, None)
    if not mulai or _mono() - mulai > 60:
        await _render(cb, "⏱️ Konfirmasi kedaluwarsa. Silakan ulangi.\n\n"
                          + _teks_pusat(), _kb_pusat())
        return

    await _render(cb, "<b>♻️ Merestart layanan…</b>\n\n"
                      "Bot akan menyala kembali dalam ±10 detik. "
                      "Kirim /start bila bot sudah tidak membalas.", _kb_pusat())
    # systemd sendiri yang menghidupkan ulang (Restart=always)
    subprocess.Popen(["systemctl", "restart", SERVICE_NAME],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


@router.callback_query(F.data == "admin:home")
async def cb_admin_home(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if not await _get_admin_or_notify(cb):
        return
    # Panel admin: pola 2 kolom (kanan-kiri) per baris, termasuk baris terakhir.
    # Peringkat dihapus dari panel (sudah ada di dashboard karyawan yang juga
    # bisa dibuka admin). Persetujuan pindah ke menu Input Manual. Aturan Bonus,
    # Link Absen, dan Masuk Website pindah ke menu Setting.
    import fitur as _fitur
    gaji_on = _fitur.aktif("gaji") and _fitur.aktif("panel_gaji")
    karyawan_on = _fitur.aktif("panel_karyawan")
    broadcast_on = _fitur.aktif("bc_sekali") or _fitur.aktif("bc_rutin")
    pasangan = [("📊 Ringkasan", "admin:ringkasan", "📝 Input Manual", "admin:input_manual")]
    if gaji_on and karyawan_on:
        pasangan.append(("💰 GAJI", "admin:slip_list", "👥 Karyawan", "admin:karyawan"))
    elif gaji_on:
        pasangan.append(("💰 GAJI", "admin:slip_list"))
    elif karyawan_on:
        pasangan.append(("👥 Karyawan", "admin:karyawan"))
    pasangan.append(("📈 Laporan", "admin:laporan", "⚙️ Setting", "admin:setting"))
    if broadcast_on:
        pasangan.append(("📣 Broadcast Channel", "admin:jadwal"))
    pasangan.append(("🔄⚙️ Sistem", "admin:sistem"))
    kb = kb_dua_kolom(pasangan)
    kb.inline_keyboard.append([
        InlineKeyboardButton(text="🏠 Menu Utama", callback_data="back:home"),
    ])
    today_str = db.now_wib().strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        hadir = conn.execute("SELECT COUNT(*) AS c FROM attendances WHERE work_date = ?",
                             (today_str,)).fetchone()["c"]
        libur = conn.execute("SELECT COUNT(*) AS c FROM leaves WHERE leave_date = ?",
                             (today_str,)).fetchone()["c"]
        n_draft = conn.execute(
            "SELECT COUNT(*) AS c FROM payrolls WHERE accept_status = 'draft'").fetchone()["c"]
        n_tunggu = conn.execute(
            "SELECT COUNT(*) AS c FROM payrolls WHERE accept_status = 'pending'").fetchone()["c"]
    total_staf = len([e for e in db.list_employees(include_inactive=False)
                      if e.get("role") != "admin"])
    belum = max(0, total_staf - hadir)
    # Gajian terdekat: karyawan aktif dengan jumlah hari paling sedikit.
    terdekat = []
    try:
        for e in db.list_employees(include_inactive=False):
            if e.get("role") == "admin":
                continue
            per = db.periode_gaji(e)
            j = db.jendela_serah(per)
            if db.slip_lunas(e["emp_id"], per["label"]):
                continue
            terdekat.append((int(j["hari"]), e["full_name"], per["jatuh_tempo"]))
        terdekat.sort()
    except Exception:  # noqa: BLE001
        terdekat = []
    baris_gaji = ""
    if terdekat:
        h, nama, tempo = terdekat[0]
        sisa = ("hari ini" if h == 0 else
                f"{h} hari lagi" if h > 0 else f"lewat {abs(h)} hari")
        kawanan = [n for hh, n, _ in terdekat if hh == h][1:]
        siapa = nama + (f" +{len(kawanan)}" if kawanan else "")
        d, m = tempo[8:10], tempo[5:7]
        baris_gaji = f"Gajian terdekat: <b>{siapa}</b> — {sisa} ({d}/{m})\n"
    await _render(
        cb,
        "<b>🛡️ Panel Admin</b>\n"
        f"{GARIS}\n"
        f"Hadir hari ini : <b>{hadir}</b>"
        + (f" • libur <b>{libur}</b>" if libur else "")
        + f" • belum absen <b>{belum}</b>\n"
        + baris_gaji
        + f"Slip belum diserahkan : <b>{n_draft}</b> draft"
        + (f" • <b>{n_tunggu}</b> menunggu" if n_tunggu else "")
        + "\n\n"
        "Pilih menu:",
        kb,
    )


@router.callback_query(F.data == "admin:ringkasan")
async def cb_admin_ringkasan(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    today_str = db.now_wib().strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        hadir = conn.execute("SELECT COUNT(*) AS c FROM attendances WHERE work_date = ?", (today_str,)).fetchone()["c"]
        libur = conn.execute("SELECT COUNT(*) AS c FROM leaves WHERE leave_date = ?", (today_str,)).fetchone()["c"]
        n_draft = conn.execute("SELECT COUNT(*) AS c FROM payrolls WHERE accept_status = 'draft'").fetchone()["c"]
        n_tunggu = conn.execute("SELECT COUNT(*) AS c FROM payrolls WHERE accept_status = 'pending'").fetchone()["c"]
    total_staf = len([e for e in db.list_employees(include_inactive=False)
                      if e.get("role") != "admin"])
    belum = max(0, total_staf - hadir)
    terdekat = []
    try:
        for e in db.list_employees(include_inactive=False):
            if e.get("role") == "admin":
                continue
            per = db.periode_gaji(e)
            j = db.jendela_serah(per)
            if db.slip_lunas(e["emp_id"], per["label"]):
                continue
            terdekat.append((int(j["hari"]), e["full_name"], per["jatuh_tempo"]))
        terdekat.sort()
    except Exception:  # noqa: BLE001
        terdekat = []
    baris_gaji = ""
    if terdekat:
        h, nama, tempo = terdekat[0]
        sisa = ("hari ini" if h == 0 else
                f"{h} hari lagi" if h > 0 else f"lewat {abs(h)} hari")
        kawanan = [n for hh, n, _ in terdekat if hh == h][1:]
        siapa = nama + (f" +{len(kawanan)}" if kawanan else "")
        d, m = tempo[8:10], tempo[5:7]
        baris_gaji = f"Gajian terdekat: <b>{siapa}</b> — {sisa} ({d}/{m})\n"
    await _render(
        cb,
        f"<b>📊 Ringkasan Hari Ini</b>\n"
        f"{GARIS}\n"
        f"Tanggal       : <code>{today_str}</code>\n"
        f"Hadir         : <b>{hadir}</b>\n"
        f"Libur         : <b>{libur}</b>\n"
        f"Belum absen   : <b>{belum}</b>\n"
        + baris_gaji
        + f"Slip draft    : <b>{n_draft}</b>\n"
        f"Slip menunggu : <b>{n_tunggu}</b>",
        kb_back("admin:home"),
    )


@router.callback_query(F.data == "admin:karyawan")
async def cb_admin_karyawan(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emps = db.list_employees(include_inactive=False)
    nonaktif_cnt = len(db.list_employees(include_inactive=True)) - len(emps)
    # Dua tombol per baris supaya daftar panjang tidak memanjang ke bawah.
    tombol = [
        InlineKeyboardButton(text=f"{e['emp_id']} · {e['full_name']}"[:26],
                             callback_data=f"admin:emp:{e['emp_id']}")
        for e in emps
    ]
    rows = [tombol[i:i + 2] for i in range(0, len(tombol), 2)]
    rows.append([
        InlineKeyboardButton(text="➕ Tambah", callback_data="admin:emp_baru"),
        InlineKeyboardButton(text=f"🗄️ Nonaktif ({nonaktif_cnt})",
                             callback_data="admin:nonaktif_list"),
    ])
    rows.append([InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home")])
    await _render(
        cb,
        "<b>👥 Daftar Karyawan</b>\n"
        f"{GARIS}\n"
        f"Karyawan aktif : <b>{len(emps)}</b>\n"
        f"Nonaktif       : <b>{nonaktif_cnt}</b>\n\n"
        "Pilih nama untuk membuka detail & tindakan:",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data == "admin:nonaktif_list")
async def cb_admin_nonaktif_list(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    nonaktif = [e for e in db.list_employees(include_inactive=True) if not e.get("is_active")]
    rows = [
        [InlineKeyboardButton(text=f"♻️ {e['emp_id']} · {e['full_name']}"[:34],
                              callback_data=f"admin:aktifkan_emp:{e['emp_id']}")]
        for e in nonaktif
    ]
    rows.append([InlineKeyboardButton(text="↩️ Daftar Karyawan", callback_data="admin:karyawan")])
    teks = (
        "<b>🗄️ Karyawan Nonaktif</b>\n"
        f"{GARIS}\n"
        f"Jumlah : <b>{len(nonaktif)}</b>\n\n"
        "Tekan nama untuk mengaktifkan kembali:"
        if nonaktif
        else "<b>🗄️ Karyawan Nonaktif</b>\n\n<i>Tidak ada karyawan nonaktif.</i>"
    )
    await _render(cb, teks, InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("admin:aktifkan_emp:"))
async def cb_aktifkan_emp(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    ok, pesan = db.reactivate_employee(emp_id)
    await cb.answer("Diaktifkan" if ok else pesan[:190], show_alert=not ok)
    await cb_admin_nonaktif_list(cb)


# ---------------- TAMBAH KARYAWAN ----------------
@router.callback_query(F.data == "admin:emp_baru")
async def cb_emp_baru(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.set_state(AdminStates.waiting_new_emp_id)
    await _render(
        cb,
        "<b>Langkah 1/3 · Tambah Karyawan</b>\n\nMasukkan <b>ID Karyawan</b> (contoh: <code>EMP-002</code>):",
        kb_input("admin:karyawan"),
    )


@router.message(AdminStates.waiting_new_emp_id)
async def msg_new_emp_id(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    kode = db.valid_emp_id(message.text or "")
    if not kode:
        await message.answer("ID tidak valid (2–20 karakter huruf/angka/-/_/.). Coba lagi:", reply_markup=kb_input("admin:karyawan"))
        return
    if db.get_employee_by_id(kode):
        await message.answer(f"ID <code>{kode}</code> sudah digunakan. Masukkan ID lain:", reply_markup=kb_input("admin:karyawan"), parse_mode="HTML")
        return
    await state.update_data(new_emp_id=kode)
    await state.set_state(AdminStates.waiting_new_emp_name)
    await message.answer(
        f"<b>Langkah 2/3 · Tambah Karyawan</b> (ID: <code>{kode}</code>)\n\nMasukkan <b>Nama Lengkap Karyawan</b>:",
        reply_markup=kb_input("admin:karyawan"),
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_new_emp_name)
async def msg_new_emp_name(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    nama = (message.text or "").strip()
    if len(nama) < 2:
        await message.answer("Nama terlalu pendek. Coba lagi:", reply_markup=kb_input("admin:karyawan"))
        return
    await state.update_data(new_emp_name=nama)
    await state.set_state(AdminStates.waiting_new_emp_sal)
    await message.answer(
        "<b>Langkah 3/3 · Tambah Karyawan</b>\n\nMasukkan <b>Gaji Pokok</b> (angka saja, ketik <code>0</code> jika belum ada):",
        reply_markup=kb_input("admin:karyawan"),
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_new_emp_sal)
async def msg_new_emp_sal(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    digits = "".join(ch for ch in (message.text or "") if ch.isdigit()) or "0"
    data = await state.get_data()
    ts = db.now_str()
    try:
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO employees (
                    emp_id, full_name, telegram_id, role, salary_type,
                    salary_schedule, base_salary, bonus_balance, is_active, created_at, updated_at
                ) VALUES (?, ?, NULL, 'karyawan', 'bulanan', '1', ?, 0, 1, ?, ?)
                """,
                (data["new_emp_id"], data["new_emp_name"], int(digits), ts, ts),
            )
            conn.commit()
    except Exception as exc:
        await state.clear()
        await message.answer(f"Gagal menyimpan data karyawan: {exc}", reply_markup=kb_input("admin:karyawan"))
        return

    await state.clear()
    await message.answer(
        f"Karyawan <b>{data['new_emp_name']}</b> (<code>{data['new_emp_id']}</code>) berhasil ditambahkan "
        f"dengan gaji pokok <b>{fmt_rp(int(digits))}</b>.",
        reply_markup=kb_back("admin:karyawan"),
        parse_mode="HTML",
    )


# ---------------- DETAIL KARYAWAN, UBAH DATA, OPSI HAK AKSES & NONAKTIF ----------------
@router.callback_query(F.data.startswith("admin:emp:"))
async def cb_admin_emp_detail(cb: CallbackQuery, emp_id: str = "") -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    emp_id = emp_id or cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Data karyawan tidak ditemukan.", show_alert=True)
        return

    is_self = emp["emp_id"] == adm["emp_id"]
    aktif = bool(emp.get("is_active"))

    # Data & keuangan (kiri) berdampingan dengan mutasi karyawan (kanan)
    rows = [
        [
            InlineKeyboardButton(text="💼 Gaji & Jadwal", callback_data=f"admin:ubah_gaji:{emp_id}"),
            InlineKeyboardButton(text="📝 Ubah Data", callback_data=f"admin:edit_data:{emp_id}"),
        ],
        [
            InlineKeyboardButton(text="🎁 Bonus", callback_data=f"admin:emp_bonus:{emp_id}"),
            InlineKeyboardButton(text="💸 Kasbon", callback_data=f"admin:kasbon_emp:{emp_id}"),
        ],
        [
            InlineKeyboardButton(text="🕒 Absen", callback_data=f"admin:hist_absen:{emp_id}"),
            InlineKeyboardButton(text="🏖️ Libur", callback_data=f"admin:hist_libur:{emp_id}"),
        ],
        # Riwayat gaji berdiri sendiri karena teksnya paling sering dipakai
        [InlineKeyboardButton(text="🧾 Riwayat Gaji", callback_data=f"admin:hist_gaji:{emp_id}")],
    ]
    # Aksi sensitif dikelompokkan terpisah di bawah, dengan label jelas.
    if not is_self and aktif:
        rows.append([
            InlineKeyboardButton(text="🔐 Hak Akses", callback_data=f"admin:peran_opsi:{emp_id}"),
            InlineKeyboardButton(text="⛔ Nonaktifkan", callback_data=f"admin:nonaktif_mulai:{emp_id}"),
        ])
    rows.append([InlineKeyboardButton(text="↩️ Daftar Karyawan", callback_data="admin:karyawan")])

    tg_status = (f"<code>{emp['telegram_id']}</code>" if emp.get("telegram_id")
                 else "<i>belum terhubung</i>")
    status = "aktif" if aktif else "NONAKTIF"
    kas = db.ringkasan_kasbon_emp(emp_id)
    kasbon_baris = f"Kasbon  : <b>{fmt_rp(kas['aktif']).lstrip('+')}</b>"
    if kas["jumlah"]:
        kasbon_baris += f" ({kas['jumlah']} transaksi)"
    if kas["lunas"]:
        kasbon_baris += f" · lunas {fmt_rp(kas['lunas']).lstrip('+')}"

    text = (
        "<b>👤 Detail Karyawan</b>\n"
        f"{GARIS}\n"
        f"Nama    : <b>{emp['full_name']}</b>\n"
        f"ID      : <code>{emp['emp_id']}</code>\n"
        f"Akses   : <b>{emp['role']}</b> · {status}\n"
        f"Telegram: {tg_status}\n\n"
        "<b>Keuangan</b>\n"
        f"Gaji    : <b>{fmt_rp(emp['base_salary'])}</b>\n"
        f"Jadwal  : {teks_jadwal_gaji(emp)}\n"
        f"Bonus   : <b>{fmt_rp(emp['bonus_balance']).lstrip('+')}</b>\n"
        f"{kasbon_baris}\n"
    )
    if is_self:
        text += "\n<i>Akun Anda sendiri — hak akses & status tidak bisa diubah di sini.</i>"
    text += "\nPilih tindakan:"
    await _render(cb, text, InlineKeyboardMarkup(inline_keyboard=rows))


def _kb_kembali_kasbon(kid: int) -> InlineKeyboardMarkup:
    """Tombol kembali: ke menu kasbon karyawan pemilik kasbon ini."""
    k = db.ambil_kasbon(kid)
    eid = (k or {}).get("emp_id")
    return kb_back(f"admin:kasbon_emp:{eid}" if eid else "admin:kasbon_riwayat")


async def _render_kasbon_emp(cb: CallbackQuery, emp_id: str) -> None:
    """Tampilkan daftar kasbon satu karyawan (dipakai handler & tombol Kembali)."""
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    rows = db.riwayat_kasbon_emp(emp_id, 15)
    kas = db.ringkasan_kasbon_emp(emp_id)
    status_lbl = {"approved": "aktif", "pending": "menunggu", "settled": "lunas",
                  "rejected": "ditolak"}
    if not rows:
        teks = (f"<b>💸 Kasbon — {emp['full_name']}</b>\n\n"
                "Belum ada kasbon tercatat untuk karyawan ini.")
    else:
        baris = []
        for r in rows:
            tgl = (r["created_at"] or "")[:10]
            baris.append(
                f"• <code>{tgl}</code> — {fmt_rp(r['amount'])} "
                f"[{status_lbl.get(r['status'], r['status'])}]"
                + (f"\n   <i>{r['reason']}</i>" if r["reason"] else ""))
        teks = (f"<b>💸 Kasbon — {emp['full_name']}</b> (<code>{emp_id}</code>)\n"
                f"Total aktif: <b>{fmt_rp(kas['aktif'])}</b>"
                + (f" • sudah lunas: {fmt_rp(kas['lunas'])}" if kas["lunas"] else "")
                + "\n\n" + "\n".join(baris)
                + "\n\nTekan tombol untuk mengubah / menghapus kasbon yang salah input.")
    kb_rows = [[InlineKeyboardButton(text="➕ Input Kasbon Baru",
                                     callback_data=f"kasbon:in:{emp_id}")]]
    for r in rows:
        if r["status"] in ("approved", "pending"):
            label = f"✏️ #{r['id']} {fmt_rp(r['amount'])}"
            kb_rows.append([InlineKeyboardButton(text=label[:60],
                                                 callback_data=f"kasbon:rw:{r['id']}")])
    kb_rows.append([InlineKeyboardButton(text="↩️ Kembali", callback_data=f"admin:emp:{emp_id}")])
    await _render(cb, teks, InlineKeyboardMarkup(inline_keyboard=kb_rows))


@router.callback_query(F.data.startswith("admin:kasbon_emp:"))
async def cb_kasbon_emp(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render_kasbon_emp(cb, cb.data.split(":")[2])


# Poin 4: Ubah data karyawan dengan ID yang sama
@router.callback_query(F.data.startswith("admin:edit_data:"))
async def cb_edit_data(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    await state.update_data(edit_emp_id=emp_id)
    await state.set_state(AdminStates.waiting_edit_name)
    await _render(
        cb,
        f"<b>Langkah 1/2 · Ubah Data Karyawan (ID Tetap: <code>{emp_id}</code>)</b>\n\n"
        f"Nama saat ini: <b>{emp['full_name']}</b>\n"
        "Masukkan <b>nama baru</b>, atau ketik <code>-</code> untuk mempertahankan nama saat ini:",
        kb_input(f"admin:emp:{emp_id}"),
    )


@router.message(AdminStates.waiting_edit_name)
async def msg_edit_name(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    data = await state.get_data()
    emp_id = data["edit_emp_id"]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await state.clear()
        return
    isi = (message.text or "").strip()
    nama_baru = emp["full_name"] if isi == "-" else isi
    if len(nama_baru) < 2:
        await message.answer("Nama minimal 2 karakter. Coba lagi:", reply_markup=kb_input(f"admin:emp:{emp_id}"))
        return
    await state.update_data(edit_name=nama_baru)
    await state.set_state(AdminStates.waiting_edit_salary)
    await message.answer(
        f"<b>Langkah 2/2 · Ubah Gaji Pokok (ID Tetap: <code>{emp_id}</code>)</b>\n\n"
        f"Gaji pokok saat ini: <b>{fmt_rp(emp['base_salary'])}</b>\n"
        "Masukkan <b>gaji pokok baru</b> (angka saja), atau ketik <code>-</code> untuk mempertahankan nilai saat ini:",
        reply_markup=kb_input(f"admin:emp:{emp_id}"),
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_edit_salary)
async def msg_edit_salary(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    data = await state.get_data()
    emp_id = data["edit_emp_id"]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await state.clear()
        return
    isi = (message.text or "").strip()
    if isi == "-":
        gaji_baru = int(emp["base_salary"] or 0)
    else:
        digits = "".join(ch for ch in isi if ch.isdigit())
        if not digits:
            await message.answer("Masukkan angka gaji pokok atau ketik <code>-</code>:", reply_markup=kb_input(f"admin:emp:{emp_id}"), parse_mode="HTML")
            return
        gaji_baru = int(digits)

    ok, pesan = db.update_employee_profile(emp_id, full_name=data["edit_name"], base_salary=gaji_baru)
    await state.clear()
    if ok and _sync_gaji_slip_draft(emp_id):
        pesan += "\n\n<i>Slip gaji DRAFT periode ini ikut diperbarui ke gaji pokok terbaru.</i>"
    await message.answer(pesan, reply_markup=kb_back(f"admin:emp:{emp_id}"), parse_mode="HTML")


# Poin 3 & 5: Perubahan hak akses berbentuk Opsi terukur (bukan klik geser)
@router.callback_query(F.data.startswith("admin:peran_opsi:"))
async def cb_peran_opsi(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    emp_id = cb.data.split(":")[2]
    if emp_id == adm["emp_id"]:
        await cb.answer("Anda tidak dapat mengubah hak akses akun Anda sendiri.", show_alert=True)
        return
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return

    await state.update_data(role_target_emp_id=emp_id)
    await state.set_state(AdminStates.waiting_role_option)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="👤 Karyawan", callback_data=f"roleopt:karyawan:{emp_id}"),
             InlineKeyboardButton(text="🛡️ Admin", callback_data=f"roleopt:admin:{emp_id}")],
            [
                InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
                InlineKeyboardButton(text="↩️ Kembali", callback_data=f"admin:emp:{emp_id}"),
            ],
        ]
    )
    await _render(
        cb,
        "<b>Langkah 1/3 · Pilih Opsi Hak Akses</b>\n\n"
        f"Karyawan       : <b>{emp['full_name']}</b> (<code>{emp_id}</code>)\n"
        f"Hak Akses Saat Ini: <b>{emp['role']}</b>\n\n"
        "Pilih opsi hak akses tujuan:",
        kb,
    )


@router.callback_query(AdminStates.waiting_role_option, F.data.startswith("roleopt:"))
async def cb_role_option_pilih(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    _, new_role, emp_id = cb.data.split(":")
    if emp_id == adm["emp_id"]:
        await cb.answer("Anda tidak dapat mengubah hak akses akun Anda sendiri.", show_alert=True)
        return
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    if emp.get("role") == new_role:
        await cb.answer(f"Hak akses sudah {new_role}. Pilih opsi lain.", show_alert=True)
        return
    if new_role == "admin" and not emp.get("telegram_id"):
        await cb.answer("Opsi Admin ditolak: akun Telegram karyawan belum terhubung.", show_alert=True)
        return

    await state.update_data(role_target_emp_id=emp_id, role_target_new=new_role)
    await state.set_state(AdminStates.waiting_role_reason)
    await _render(
        cb,
        f"<b>Langkah 2/3 · Alasan Perubahan Hak Akses</b>\n\n"
        f"Target : <b>{emp['full_name']}</b> (<code>{emp_id}</code>)\n"
        f"Opsi   : <b>{emp['role']} → {new_role}</b>\n\n"
        "Tuliskan <b>alasan perubahan hak akses</b>:",
        kb_input(f"admin:emp:{emp_id}"),
    )


@router.message(AdminStates.waiting_role_reason)
async def msg_role_reason(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    alasan = (message.text or "").strip()
    data = await state.get_data()
    emp_id = data["role_target_emp_id"]
    new_role = data["role_target_new"]
    if len(alasan) < 4:
        await message.answer("Alasan minimal 4 karakter. Silakan coba lagi:", reply_markup=kb_input(f"admin:emp:{emp_id}"))
        return

    phrase = f"SETUJU ADMIN {emp_id}" if new_role == "admin" else f"TURUNKAN {emp_id}"
    await state.update_data(role_reason=alasan, role_expected_phrase=phrase)
    await state.set_state(AdminStates.waiting_role_phrase)
    await message.answer(
        f"<b>Langkah 3/3 · Konfirmasi Frasa</b>\n\n"
        f"Ketik persis kalimat berikut untuk menetapkan hak akses <b>{new_role}</b>:\n"
        f"<code>{phrase}</code>",
        reply_markup=kb_input(f"admin:emp:{emp_id}"),
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_role_phrase)
async def msg_role_phrase(message: Message, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(message)
    if not adm:
        await state.clear()
        return
    data = await state.get_data()
    emp_id = data["role_target_emp_id"]
    new_role = data["role_target_new"]
    expected = data["role_expected_phrase"]
    masukan = (message.text or "").strip()

    if masukan.upper() != expected:
        await message.answer(
            f"Frasa tidak sesuai. Ketik persis:\n<code>{expected}</code>",
            reply_markup=kb_input(f"admin:emp:{emp_id}"),
            parse_mode="HTML",
        )
        return

    ok, pesan = db.set_employee_role_checked(
        target_emp_id=emp_id,
        new_role=new_role,
        admin_emp_id=adm["emp_id"],
        confirm_phrase=masukan,
        reason=data.get("role_reason", ""),
    )
    await state.clear()

    emp = db.get_employee_by_id(emp_id)
    if ok and emp and emp.get("telegram_id"):
        try:
            await message.bot.send_message(
                emp["telegram_id"],
                f"<b>Pembaruan Hak Akses</b>\n\nHak akses Anda di Absensi Samudra diubah menjadi <b>{new_role}</b>.",
                parse_mode="HTML",
            )
        except Exception:
            pass

    await message.answer(pesan, reply_markup=kb_back(f"admin:emp:{emp_id}"), parse_mode="HTML")


# Nonaktifkan karyawan (tidak bisa menonaktifkan diri sendiri)
@router.callback_query(F.data.startswith("admin:nonaktif_mulai:"))
async def cb_nonaktif_mulai(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    emp_id = cb.data.split(":")[2]
    if emp_id == adm["emp_id"]:
        await cb.answer("Anda tidak dapat menonaktifkan akun Anda sendiri.", show_alert=True)
        return

    info = db.get_employee_liabilities(emp_id)
    if not info.get("exists") or not info.get("is_active"):
        await cb.answer("Karyawan tidak ditemukan atau sudah nonaktif.", show_alert=True)
        return

    phrase = f"NONAKTIFKAN {emp_id}"
    await state.update_data(deact_emp_id=emp_id, deact_phrase=phrase)
    await state.set_state(AdminStates.waiting_deactivate_phrase)

    peringatan = []
    if info["kasbon_aktif"] > 0:
        peringatan.append(f"⚠️ Kasbon aktif: <b>{fmt_rp(info['kasbon_aktif'])}</b>")
    if info["gaji_pending_count"] > 0:
        peringatan.append(f"⚠️ Gaji menunggu konfirmasi: <b>{info['gaji_pending_count']}</b>")
    if info["bonus_balance"] > 0:
        peringatan.append(f"ℹ️ Saldo bonus tersisa: <b>{fmt_rp(info['bonus_balance'])}</b>")
    if info["role"] == "admin":
        peringatan.append("⚠️ Karyawan berstatus <b>ADMIN</b>")

    teks_tanggungan = "\n".join(peringatan) if peringatan else "• Tidak ada tanggungan aktif."
    await _render(
        cb,
        "<b>Konfirmasi Menonaktifkan Karyawan</b>\n\n"
        f"Nama : <b>{info['full_name']}</b> (<code>{emp_id}</code>)\n"
        f"Peran: <b>{info['role']}</b>\n\n"
        f"<b>Ringkasan Status:</b>\n{teks_tanggungan}\n\n"
        "<i>Riwayat absensi, bonus, dan gaji tetap disimpan. Akun bisa diaktifkan kembali kapan saja.</i>\n\n"
        f"Ketik persis untuk melanjutkan:\n<code>{phrase}</code>",
        kb_input(f"admin:emp:{emp_id}"),
    )


@router.message(AdminStates.waiting_deactivate_phrase)
async def msg_deactivate_phrase(message: Message, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(message)
    if not adm:
        await state.clear()
        return
    data = await state.get_data()
    emp_id = data["deact_emp_id"]
    phrase = data["deact_phrase"]
    masukan = (message.text or "").strip()

    if masukan.upper() != phrase:
        await message.answer(
            f"Frasa tidak sesuai. Ketik persis:\n<code>{phrase}</code>",
            reply_markup=kb_input(f"admin:emp:{emp_id}"),
            parse_mode="HTML",
        )
        return

    ok, pesan = db.deactivate_employee_checked(emp_id, adm["emp_id"], masukan)
    await state.clear()
    await message.answer(pesan, reply_markup=kb_back("admin:karyawan" if ok else f"admin:emp:{emp_id}"), parse_mode="HTML")


# ---------------- DAFTAR MASUK: WAJIB KAITKAN KE ID MANUAL ----------------
def _teks_reg_list() -> str:
    rows = db.list_registrations("pending")
    if not rows:
        return "<b>Daftar Masuk — Absensi Samudra</b>\n\nTidak ada pendaftaran yang menunggu."
    lines = ["<b>Daftar Masuk — Absensi Samudra</b>\n"]
    for r in rows:
        lines.append(
            f"• <b>#{r['id']}</b> — <b>{r['submitted_name']}</b>\n"
            f"  Telegram: {r['telegram_name']} (<code>{r['telegram_id']}</code>)"
        )
    return "\n".join(lines)


def _kb_reg_list() -> InlineKeyboardMarkup:
    rows = []
    for r in db.list_registrations("pending"):
        rows.append([
            InlineKeyboardButton(text=f"🔗 #{r['id']} · {r['submitted_name']}"[:30],
                                 callback_data=f"reg:link:{r['id']}"),
            InlineKeyboardButton(text="❌ Tolak", callback_data=f"reg:rej:{r['id']}"),
        ])
    rows.append([InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _teks_persetujuan() -> str:
    """Satu layar untuk semua yang menunggu persetujuan admin."""
    reg = db.list_registrations("pending")
    nama = db.list_name_requests("pending")
    teks = ("<b>✅ Persetujuan</b>\n"
            f"{GARIS}\n"
            f"Pendaftaran baru : <b>{len(reg)}</b>\n"
            f"Ubah nama        : <b>{len(nama)}</b>\n")
    if not reg and not nama:
        return teks + "\n<i>Tidak ada yang menunggu persetujuan.</i>"

    if reg:
        teks += "\n<b>Pendaftaran menunggu</b>\n"
        for r in reg:
            teks += (f"• <b>#{r['id']}</b> {r['submitted_name']}\n"
                     f"   {r['telegram_name']} (<code>{r['telegram_id']}</code>)\n")
    if nama:
        teks += "\n<b>Ubah nama menunggu</b>\n"
        for r in nama:
            teks += (f"• <b>#{r['id']}</b> <code>{r['emp_id']}</code>\n"
                     f"   {r['old_name']} → <b>{r['new_name']}</b>\n")
    teks += "\n<i>Tekan tombol sesuai nomor (#) di atas.</i>"
    return teks


def _kb_persetujuan(kembali: str = "admin:home") -> InlineKeyboardMarkup:
    rows = []
    for r in db.list_registrations("pending"):
        rows.append([
            InlineKeyboardButton(text=f"🔗 Kaitkan #{r['id']}"[:24],
                                 callback_data=f"reg:link:{r['id']}"),
            InlineKeyboardButton(text=f"❌ Tolak #{r['id']}", callback_data=f"reg:rej:{r['id']}"),
        ])
    for r in db.list_name_requests("pending"):
        rows.append([
            InlineKeyboardButton(text=f"✅ Nama #{r['id']}", callback_data=f"name:acc:{r['id']}"),
            InlineKeyboardButton(text=f"❌ Nama #{r['id']}", callback_data=f"name:rej:{r['id']}"),
        ])
    rows.append([InlineKeyboardButton(text="↩️ Input Manual", callback_data=kembali)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "admin:persetujuan")
async def cb_admin_persetujuan(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_persetujuan(), _kb_persetujuan("admin:input_manual"))


# Alias lama supaya tombol/pesan yang sudah terkirim tetap berfungsi.
@router.callback_query(F.data == "admin:reg_list")
async def cb_admin_reg_list(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_persetujuan(), _kb_persetujuan("admin:input_manual"))


@router.callback_query(F.data.startswith("reg:link:"))
async def cb_reg_link(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    rid = int(cb.data.split(":")[2])
    reg = db.get_registration(rid)
    if not reg:
        await cb.answer("Pendaftaran tidak ditemukan.", show_alert=True)
        return
    belum = [e for e in db.list_employees(include_inactive=False) if not e.get("telegram_id")]
    if not belum:
        await cb.answer(
            "Belum ada ID manual yang kosong. Buat ID karyawan manual terlebih dahulu di menu Karyawan.",
            show_alert=True,
        )
        return
    rows = [
        [InlineKeyboardButton(text=f"{e['emp_id']} · {e['full_name']}"[:32],
                              callback_data=f"reg:setid:{rid}:{e['emp_id']}")
         for e in belum]
    ]
    rows.append([InlineKeyboardButton(text="↩️ Persetujuan", callback_data="admin:persetujuan")])
    await _render(
        cb,
        "<b>🔗 Kaitkan ke ID Karyawan</b>\n"
        f"{GARIS}\n"
        f"Pendaftar : <b>{reg['submitted_name']}</b>\n"
        f"Nomor     : <b>#{rid}</b>\n\n"
        "Pilih ID karyawan yang sudah dibuat sebelumnya:",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("reg:setid:"))
async def cb_reg_setid(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    _, _, rid_s, emp_id = cb.data.split(":")
    rid = int(rid_s)
    reg = db.get_registration(rid)
    if not reg:
        await cb.answer("Pendaftaran tidak ditemukan.", show_alert=True)
        return

    # Nama yang dipakai = nama yang dia tulis saat mendaftar (menimpa nama buatan
    # Admin), sedangkan ID karyawan tetap seperti yang dibuat Admin.
    ok, pesan = db.tautkan_telegram(
        emp_id, reg["telegram_id"], reg["telegram_name"],
        nama_tampil=(reg["submitted_name"] or "").strip() or None,
    )
    if ok:
        with db.get_conn() as conn:
            conn.execute(
                """
                UPDATE registrations
                SET status = 'approved', emp_id = ?, matched_emp_id = ?, approved_by = ?, updated_at = ?
                WHERE id = ?
                """,
                (emp_id, emp_id, adm["emp_id"], db.now_str(), rid),
            )
            conn.commit()
        emp_taut = db.get_employee_by_id(emp_id)
        nama_tampil = (emp_taut or {}).get("full_name") or reg["submitted_name"]
        try:
            await cb.bot.send_message(
                reg["telegram_id"],
                "🎉 <b>Selamat!</b>\n\n"
                "Anda telah berhasil daftar ke <b>Absensi Samudra</b>.\n"
                f"Akun Anda telah dikaitkan ke ID <code>{emp_id}</code> (<b>{nama_tampil}</b>).\n"
                "Silakan tekan /start untuk membuka menu.",
                parse_mode="HTML",
            )
        except Exception:
            pass
        await kirim_channel(
            cb.bot,
            "🎉 <b>Anggota Baru — Absensi Samudra</b>\n\n"
            f"Selamat datang <b>{nama_tampil}</b> (<code>{emp_id}</code>) telah berhasil terdaftar di <b>Absensi Samudra</b>.",
        )

    await _render(cb, f"{pesan}\n\n" + _teks_persetujuan(), _kb_persetujuan())


@router.callback_query(F.data.startswith("reg:rej:"))
async def cb_reg_reject(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    reg_id = int(cb.data.split(":")[2])
    ok, pesan = db.reject_registration(reg_id, adm["emp_id"])
    await cb.answer("Ditolak" if ok else pesan[:190], show_alert=not ok)
    await _render(cb, f"{pesan}\n\n" + _teks_persetujuan(), _kb_persetujuan())


from datetime import datetime as _dt_g


def _sync_gaji_slip_draft(emp_id: str, emp: Optional[Dict[str, Any]] = None) -> bool:
    """Samakan angka slip DRAFT dengan data terbaru sebelum dicetak/diserahkan.

    Yang disamakan:
      • gaji pokok  -> gaji karyawan saat ini
      • bonus       -> bonus dalam rentang kerja slip (bulanan) / saldo terbaru
      • lembur      -> lembur dalam rentang kerja slip (bulanan) / saldo terbaru
      • potongan    -> tidak boleh melebihi gaji pokok & sisa kasbon
      • uang muka   -> total uang muka gaji open periode slip
    Slip pending/sudah diserahkan TIDAK disentuh (angka sudah dibekukan dan
    sudah dilihat karyawan). Slip dengan bonus_ditahan=1 tetap menahan bonus.
    """
    emp = emp or db.get_employee_by_id(emp_id) or {}
    db.init_payroll_status()
    db.init_gaji_muka()
    gaji_baru = int(emp.get("base_salary") or 0)
    per_sekarang = db.periode_gaji(emp)
    diubah = 0
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM payrolls WHERE emp_id = ? AND accept_status = 'draft'",
            (emp_id,)).fetchall()
        for r in rows:
            gaji_lama = int(r["base_salary"] or 0)
            bonus_lama = int(r["total_bonus"] or 0)
            lembur = (int(r["total_lembur"] or 0) if "total_lembur" in r.keys()
                      else int(r["lembur_belum"] or 0) if "lembur_belum" in r.keys() else 0)
            potongan_lama = int(r["total_kasbon"] or 0)
            ditahan = int(r["bonus_ditahan"] or 0) if "bonus_ditahan" in r.keys() else 0
            lama = r["period_label"] != per_sekarang.get("label")
            if ditahan:
                bonus_target = 0
                lembur_target = 0
            elif lama:
                # Slip periode lama (tunggakan): hitung dari rentang kerja
                # periode slip itu sendiri; fallback ke angka beku bila gagal.
                per_lama = db.periode_untuk_label(emp, r["period_label"])
                mulai, selesai = db.rentang_kerja(per_lama) if per_lama else ("", "")
                if per_lama and mulai and selesai:
                    bonus_target = db.bonus_rentang(emp_id, mulai, selesai)
                    lembur_target = db.lembur_rentang(emp_id, mulai, selesai)
                else:
                    bonus_target = bonus_lama
                    lembur_target = lembur
            elif r["period_label"] == per_sekarang.get("label"):
                mulai, selesai = db.rentang_kerja(per_sekarang)
                bonus_target = db.bonus_rentang(emp_id, mulai, selesai)
                lembur_target = db.lembur_rentang(emp_id, mulai, selesai)
            else:
                bonus_target = bonus_lama
                lembur_target = lembur
            uang_lama = (int(r["total_gaji_muka"] or 0)
                         if "total_gaji_muka" in r.keys() else 0)
            uang = db._total_gaji_muka_conn(conn, emp_id, r["period_label"])
            # Potongan tidak boleh melebihi gaji pokok baru maupun sisa kasbon.
            kasbon = int(conn.execute(
                "SELECT COALESCE(SUM(amount),0) AS t FROM cash_advances "
                "WHERE emp_id = ? AND status = 'approved'",
                (emp_id,)).fetchone()["t"] or 0)
            potongan = min(potongan_lama, gaji_baru if gaji_baru > 0 else 0, kasbon)
            if (gaji_lama == gaji_baru and bonus_lama == bonus_target
                    and lembur == lembur_target and potongan == potongan_lama
                    and uang_lama == uang):
                continue
            bersih = gaji_baru + bonus_target + lembur_target - potongan - uang
            conn.execute(
                "UPDATE payrolls SET base_salary = ?, total_bonus = ?, total_kasbon = ?, "
                "kasbon_potong = ?, total_gaji_muka = ?, net_salary = ? WHERE id = ?",
                (gaji_baru, bonus_target, potongan, str(potongan), uang, bersih, r["id"]))
            diubah += 1
        conn.commit()
    return diubah > 0


# ---------------- SLIP GAJI & SERAHKAN GAJI ----------------
def _angka_gaji(emp_id: str,
               potongan_kasbon: int | None = None) -> dict:
    """Angka gaji karyawan. Satu jalur hitung untuk pratinjau & slip.

    potongan_kasbon = None -> pakai seluruh kasbon aktif (perilaku default).
    Nilai lain -> potongan sesuai keputusan admin (full/sebagian) saat cetak slip.
    """
    emp = db.get_employee_by_id(emp_id)
    if potongan_kasbon is None:
        with db.get_conn() as conn:
            kasbon = conn.execute(
                "SELECT COALESCE(SUM(amount), 0) AS t FROM cash_advances "
                "WHERE emp_id = ? AND status = 'approved'", (emp_id,)).fetchone()["t"]
        potongan = int(kasbon or 0)
    else:
        potongan = max(0, int(potongan_kasbon))
    gaji = int((emp or {}).get("base_salary") or 0)
    bonus = int((emp or {}).get("bonus_balance") or 0)
    lembur = db.saldo_lembur_emp(emp_id) if emp else 0
    return {"emp": emp, "gaji": gaji, "bonus": bonus, "kasbon": potongan,
            "lembur": lembur, "bersih": gaji + bonus + lembur - potongan}


# =====================================================================
# SLIP GAJI BARU: DRAFT -> SERAHKAN -> (BATAL / TANDai DITERIMA)
# =====================================================================
def _teks_slip(emp: Dict[str, Any], per: Dict[str, Any],
               p: Dict[str, Any]) -> str:
    """Rincian slip dalam satu tempat, angka dari payroll (sumber tunggal).

    Slip DRAFT dibaca dengan gaji pokok karyawan saat ini (admin bisa
    mengubah nominal sebelum slip diserahkan).
    """
    st = p.get("accept_status") or "draft"
    if st == "draft":
        _sync_gaji_slip_draft(emp["emp_id"], emp)
        with db.get_conn() as conn:
            baru = conn.execute("SELECT * FROM payrolls WHERE id = ?",
                                (p["id"],)).fetchone()
        if baru:
            p = dict(baru)
            st = p.get("accept_status") or "draft"
    label = {"draft": "📝 DRAFT (belum diserahkan)",
             "pending": "⏳ MENUNGGU KONFIRMASI KARYAWAN",
             "accepted": "✅ LUNAS"}.get(st, st)
    gaji = int(p["base_salary"] or 0)
    bonus = int(p["total_bonus"] or 0)
    lembur = int(p["total_lembur"] or 0) if "total_lembur" in p.keys() else 0
    pot = int(p["total_kasbon"] or 0)
    uang_muka = int(p["total_gaji_muka"] or 0) if "total_gaji_muka" in p.keys() else 0
    ditahan = int(p["bonus_ditahan"] or 0) if "bonus_ditahan" in p.keys() else 0
    bersih = int(p["net_salary"] or 0)
    sisa_kasbon = db.total_kasbon_aktif(emp["emp_id"])
    sisa_setelah = max(0, sisa_kasbon - pot)
    try:
        tempo_tgl = datetime.strptime(str(per["jatuh_tempo"])[:10], "%Y-%m-%d").date()
        hari = (int(per["hari_lebih_awal"]) if per.get("hari_lebih_awal") is not None
                else (tempo_tgl - db.now_wib().date()).days)
    except Exception:  # noqa: BLE001
        hari = 0
    info_hari = (f"{hari} hari lagi" if hari >= 0 else f"lewat {abs(hari)} hari")
    return (
        f"<b>🧾 Slip Gaji — {emp['full_name']}</b>\n"
        f"{GARIS}\n"
        f"Status      : {label}\n"
        f"Periode     : <code>{per['label']}</code>\n"
        f"Rentang kerja : {per['mulai']} s/d {per['selesai']}\n"
        f"Jatuh tempo : <code>{per['jatuh_tempo']}</code> ({info_hari})"
        + ("  🔔\n" if per["sudah_waktunya"] and st == "draft" else "\n") +
        f"{GARIS}\n"
        f"Gaji pokok  : <b>{fmt_rp(gaji)}</b>\n"
        f"Bonus       : <b>+{fmt_rp(bonus)}</b>\n"
        + (f"Lembur      : <b>+{fmt_rp(lembur)}</b>\n" if lembur else "") +
        ("Bonus/lembur: ditahan sampai gajian\n" if ditahan else "")
        + (f"Uang muka gaji : <b>-{fmt_rp(uang_muka)}</b>\n" if uang_muka else "")
        + f"Potongan kasbon : <b>-{fmt_rp(pot)}</b>\n"
        f"<b>Diterima   : {fmt_rp(bersih)}</b>\n"
        f"{GARIS}\n"
        f"Sisa kasbon sekarang : <b>{fmt_rp(sisa_kasbon)}</b>\n"
        f"Sisa setelah gajian  : <b>{fmt_rp(sisa_setelah)}</b>"
    )


def _kb_slip(emp_id: str, p: Dict[str, Any]) -> InlineKeyboardMarkup:
    st = p.get("accept_status") or "draft"
    pid = p["id"]
    if st == "accepted":
        # Slip LUNAS = arsip. Cetak amplop hanya untuk gaji yang belum dibayar,
        # supaya tidak tertukar dengan gaji periode berikutnya.
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📜 Lihat Riwayat Gaji",
                                  callback_data="gaji:riwayat_admin")],
            [InlineKeyboardButton(text="📄 Cetak Ulang (arsip)",
                                  callback_data=f"slip2:cetak:{pid}:envelope")],
            [InlineKeyboardButton(text="↩️ Daftar Slip", callback_data="admin:slip_list")],
        ])
    baris = [[
        InlineKeyboardButton(text="📄 Print Slip", callback_data=f"slip2:cetak:{pid}:pdf"),
        InlineKeyboardButton(text="✉️ Amplop", callback_data=f"slip2:cetak:{pid}:envelope"),
    ]]
    if st == "draft":
        baris.append([InlineKeyboardButton(text="✏️ Ubah Potongan Kasbon",
                                           callback_data=f"slip2:potong:{pid}")])
        baris.append([InlineKeyboardButton(text="📨 Serahkan Gaji",
                                           callback_data=f"slip2:serah:{pid}")])
    elif st == "pending":
        baris.append([InlineKeyboardButton(text="⏳ Menunggu Konfirmasi Karyawan",
                                           callback_data="noop")])
        baris.append([InlineKeyboardButton(text="❌ Batalkan Serahkan",
                                           callback_data=f"slip2:batal:{pid}")])
        baris.append([InlineKeyboardButton(text="✅ Tandai Sudah Diterima (admin)",
                                           callback_data=f"slip2:tandai:{pid}")])
    baris.append([InlineKeyboardButton(text="↩️ Daftar Slip", callback_data="admin:slip_list")])
    return InlineKeyboardMarkup(inline_keyboard=baris)


async def _render_slip(cb, emp_id: str, p: Dict[str, Any],
                       periode: Optional[Dict[str, Any]] = None) -> None:
    emp = db.get_employee_by_id(emp_id) or {}
    per = periode or db.periode_gaji(emp)
    await _render(cb, _teks_slip(emp, per, p), _kb_slip(emp_id, p))


def _sync_semua_slip_draft() -> dict:
    """Segarkan SEMUA slip DRAFT (semua karyawan, termasuk nonaktif).

    Dipakai tombol "Segarkan Semua": gaji pokok, bonus, lembur, dan potongan
    disamakan dengan data terbaru, sehingga kenaikan gaji / bonus baru langsung
    masuk ke slip draft. Slip pending/lunas TIDAK disentuh.
    """
    hasil = {"diubah": 0, "diperiksa": 0, "contoh": []}
    try:
        emps = db.list_employees(include_inactive=True)
    except Exception:  # noqa: BLE001
        emps = db.list_employees(include_inactive=False)
    for e in emps:
        hasil["diperiksa"] += 1
        try:
            berubah = _sync_gaji_slip_draft(e["emp_id"], e)
        except Exception:  # noqa: BLE001
            berubah = False
        if berubah:
            hasil["diubah"] += 1
            hasil["contoh"].append(e.get("full_name") or e.get("emp_id"))
    return hasil


@router.callback_query(F.data == "slip2:segarkan")
async def cb_slip_segarkan(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await cb.answer("Menyegarkan semua slip draft…")
    h = _sync_semua_slip_draft()
    nama = ", ".join(h["contoh"][:6])
    if len(h["contoh"]) > 6:
        nama += f", +{len(h['contoh']) - 6} lainnya"
    pesan = (f"✅ <b>Semua slip draft disegarkan</b>\n"
             f"{GARIS}\n"
             f"Diperiksa : <b>{h['diperiksa']}</b> karyawan\n"
             f"Diubah    : <b>{h['diubah']}</b> slip\n"
             + (f"Slip yang berubah: {nama}\n" if nama else
                "Tidak ada yang perlu diubah — semua sudah selesai.\n")
             + "\n<i>Gaji pokok, bonus, lembur, dan potongan kini sama dengan "
               "data terbaru. Slip yang sudah diserahkan/lunas tidak disentuh.</i>")
    await _render(cb, pesan, InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Daftar Slip", callback_data="admin:slip_list")],
        [InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home")],
    ]))


@router.callback_query(F.data == "admin:slip_list")
async def cb_slip_list(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emps = [e for e in db.list_employees(include_inactive=False)
            if e.get("role") != "admin"]
    rows = []
    n_draft = n_tunggu = n_lunas = n_tempo = n_tunggak = 0
    for e in emps:
        _sync_gaji_slip_draft(e["emp_id"], e)
        per = db.periode_gaji(e)
        try:
            tempo_tgl = datetime.strptime(
                str(per["jatuh_tempo"])[:10], "%Y-%m-%d").date()
            hari = (int(per["hari_lebih_awal"]) if per.get("hari_lebih_awal") is not None
                    else (tempo_tgl - db.now_wib().date()).days)
        except Exception:  # noqa: BLE001
            hari = 0
        info_hari = (f"{hari} hari lagi" if hari >= 0 else f"lewat {abs(hari)} hari")
        w = f"{per['jatuh_tempo']} ({info_hari})"
        slip = db.slip_aktif(e["emp_id"], per["label"])
        if slip:
            st = slip["accept_status"]
            tanda = {"draft": "📝", "pending": "⏳"}.get(st, "•")
            n_draft += st == "draft"
            n_tunggu += st == "pending"
            label = f"{tanda} {e['full_name']}"
        elif db.slip_lunas(e["emp_id"], per["label"]):
            label = f"✅ {e['full_name']}"
            n_lunas += 1
        else:
            tempo = per["sudah_waktunya"]
            n_tempo += tempo
            label = f"{'🔔' if tempo else '•'} {e['full_name']}"
        rows.append([InlineKeyboardButton(
            text=f"{label} — {w}"[:60] if w else label[:60],
            callback_data=f"slip2:buka:{e['emp_id']}")])
        # Slip DRAFT/pending periode LAMA (tunggakan): tetap bisa dibuka dan
        # diserahkan walau periode karyawan sudah berganti.
        for t in db.slip_tunggakan(e["emp_id"], per["label"]):
            n_tunggak += 1
            tanda = "⏳" if t["accept_status"] == "pending" else "📝"
            rows.append([InlineKeyboardButton(
                text=(f"{tanda} Tunggakan {e['full_name']} · {t['period_label']}"
                      f" · {fmt_rp(int(t['net_salary'])).lstrip('+')}")[:60],
                callback_data=f"slip2:buka_pid:{t['id']}")])
        # Penyerahan lebih awal TIDAK tampil di daftar: tempatnya di dalam slip
        # (klik karyawan -> print amplop -> Serahkan Gaji Lebih Awal).
    rows.append([
        InlineKeyboardButton(text="📜 Riwayat Gaji", callback_data="gaji:riwayat_admin"),
        InlineKeyboardButton(text="🔄 Segarkan Semua", callback_data="slip2:segarkan"),
        InlineKeyboardButton(text="🗑️ Hapus Gaji", callback_data="gaji:hapus_list"),
    ])
    rows.append([InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home")])
    await _render(
        cb,
        "<b>💰 GAJI</b>\n"
        f"{GARIS}\n"
        f"📝 Draf        : {n_draft}\n"
        f"⏳ Menunggu    : {n_tunggu}\n"
        f"🔔 Jatuh tempo : {n_tempo}\n"
        f"✅ Lunas       : {n_lunas}\n"
        + (f"🧾 Tunggakan   : {n_tunggak}\n" if n_tunggak else "")
        + f"{GARIS}\n"
        "Pilih karyawan. Di dalamnya: atur potongan, print slip, serahkan.",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("slip2:awal:"))
async def cb_slip_awal(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    per = db.periode_serah_awal(emp)
    hari = int(per.get("hari_lebih_awal") or 0)
    boleh = bool(per.get("boleh_bonus"))
    gaji = int(emp.get("base_salary") or 0)
    mulai, selesai = db.rentang_kerja(per)
    bonus = db.bonus_rentang(emp_id, mulai, selesai)
    lembur = db.lembur_rentang(emp_id, mulai, selesai)
    uang = db.total_gaji_muka(emp_id, per["label"])
    tempo_tgl = datetime.strptime(per["jatuh_tempo"], "%Y-%m-%d").strftime("%d-%m-%Y")
    sekarang = db.now_wib().strftime("%Y-%m-%d")
    if hari > 0:
        status_waktu = f"{sekarang} — {hari} hari lebih awal"
    elif hari == 0:
        status_waktu = f"{sekarang} — sesuai jadwal"
    else:
        status_waktu = f"{sekarang} — lewat {abs(hari)} hari"
    if boleh:
        bonus_txt = fmt_rp(bonus)
        lembur_txt = fmt_rp(lembur)
    else:
        bonus_txt = f"ditahan (dibayar pada gajian {tempo_tgl})"
        lembur_txt = "ditahan"
    teks = (
        "<b>📨 Serahkan Gaji Lebih Awal?</b>\n"
        f"Karyawan : {emp['full_name']}\n"
        f"Jadwal   : {per['keterangan']} (periode {per['label']}, "
        f"jatuh tempo {per['jatuh_tempo']})\n"
        f"Rentang kerja : {mulai} s/d {selesai}\n"
        f"Sekarang : {status_waktu}\n"
        f"Gaji pokok : {fmt_rp(gaji)}\n"
        f"Bonus      : {bonus_txt}\n"
        f"Lembur     : {lembur_txt}\n"
        f"Uang muka  : {fmt_rp(uang)}\n"
        "Catatan: karyawan minta dipercepat; bukan gaji bulan depan."
    )
    await _render(cb, teks, InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"💵 Serahkan Penuh ({fmt_rp(gaji)})",
                              callback_data=f"slip2:awal_penuh:{emp_id}")],
        [InlineKeyboardButton(text="✍️ Sebagian — Ketik Nominal",
                              callback_data=f"slip2:awal_sebagian:{emp_id}")],
        [InlineKeyboardButton(text="↩️ Daftar Slip", callback_data="admin:slip_list")],
    ]))


@router.callback_query(F.data.startswith("slip2:awal_penuh:"))
async def cb_slip_awal_penuh(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    await state.clear()
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    per = db.periode_serah_awal(emp)
    ok, msg, p = db.pastikan_slip(emp_id, admin_emp_id=adm.get("emp_id", ""),
                                  periode=per)
    if not ok:
        await cb.answer(msg[:190], show_alert=True)
        return
    await cb.answer(msg[:190])
    await _render_slip(cb, emp_id, p, per)


@router.callback_query(F.data.startswith("slip2:awal_sebagian:"))
async def cb_slip_awal_sebagian(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    per = db.periode_serah_awal(emp)
    await state.update_data(gaji_muka_emp=emp_id, gaji_muka_per=per)
    await state.set_state(AdminStates.waiting_gaji_muka)
    gaji = int(emp.get("base_salary") or 0)
    uang = db.total_gaji_muka(emp_id, per["label"])
    sisa = max(0, gaji - uang)
    await _render(
        cb,
        "<b>✍️ Uang Muka Gaji — Sebagian</b>\n"
        f"{GARIS}\n"
        f"Karyawan : <b>{emp['full_name']}</b>\n"
        f"Periode  : <code>{per['label']}</code> "
        f"(jatuh tempo {per['jatuh_tempo']})\n"
        f"Gaji pokok : <b>{fmt_rp(gaji)}</b>\n"
        f"Uang muka sudah ada : <b>{fmt_rp(uang)}</b>\n"
        f"Sisa yang bisa diajukan : <b>{fmt_rp(sisa)}</b>\n\n"
        "Ketik nominal yang diserahkan sekarang (angka saja):",
        kb_input(f"slip2:awal:{emp_id}"),
    )


@router.message(AdminStates.waiting_gaji_muka)
async def msg_gaji_muka(message: Message, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(message)
    if not adm:
        await state.clear()
        return
    data = await state.get_data()
    emp_id = data.get("gaji_muka_emp")
    per = data.get("gaji_muka_per") or {}
    teks = (message.text or "").strip()
    if not emp_id:
        await state.clear()
        await message.answer("Sesi berakhir, buka slip lagi.",
                             reply_markup=kb_back("admin:slip_list"))
        return
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await state.clear()
        await message.answer("Karyawan tidak ditemukan.",
                             reply_markup=kb_back("admin:slip_list"))
        return
    if not teks.isdigit():
        await message.answer("Masukkan angka saja (tanpa titik/koma):",
                             reply_markup=kb_input(f"slip2:awal:{emp_id}"))
        return
    nominal = int(teks)
    gaji = int(emp.get("base_salary") or 0)
    if nominal < 1 or nominal > gaji:
        await message.answer(
            f"Nominal harus antara Rp 1 dan {fmt_rp(gaji)}.",
            reply_markup=kb_input(f"slip2:awal:{emp_id}"))
        return
    if not per:
        per = db.periode_serah_awal(emp)
    label = per.get("label") or db.periode_serah_awal(emp)["label"]
    ok, msg, row = db.catat_gaji_muka(
        emp_id, nominal, period_label=label, admin_emp_id=adm.get("emp_id", ""))
    if not ok:
        await state.clear()
        await message.answer(msg, reply_markup=kb_back("admin:slip_list"),
                             parse_mode="HTML")
        return
    total = db.total_gaji_muka(emp_id, label)
    sisa = max(0, gaji - total)
    tempo_txt = datetime.strptime(per["jatuh_tempo"], "%Y-%m-%d").strftime("%d-%m-%Y")
    dm_ok = False
    tg = emp.get("telegram_id")
    if tg:
        try:
            await message.bot.send_message(
                int(tg),
                f"💵 Uang Muka Gaji — {emp['full_name']}\n"
                f"Nominal : {fmt_rp(nominal)}\n"
                f"Periode : {label} (jatuh tempo {tempo_txt})\n"
                f"Sisa yang dibayar pada gajian: {fmt_rp(sisa)}\n"
                "Catatan: ini uang muka gaji, bukan kasbon. "
                "Akan dipotong otomatis saat gajian.",
            )
            dm_ok = True
        except Exception:  # noqa: BLE001
            dm_ok = False
    await state.clear()
    catatan = ("" if dm_ok else
               "\n\n<i>⚠️ DM ke karyawan gagal — sampaikan manual.</i>")
    await message.answer(
        "✅ <b>Uang muka gaji dicatat</b>\n"
        f"{GARIS}\n"
        f"Karyawan : <b>{emp['full_name']}</b>\n"
        f"Nominal  : <b>{fmt_rp(nominal)}</b>\n"
        f"Periode  : <code>{label}</code>\n"
        f"Total uang muka : <b>{fmt_rp(total)}</b>\n"
        f"Sisa dibayar saat gajian : <b>{fmt_rp(sisa)}</b>\n"
        "Bukan kasbon — tidak masuk menu kasbon." + catatan,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 Daftar Slip",
                                  callback_data="admin:slip_list")]]),
        parse_mode="HTML")


@router.callback_query(F.data == "slip2:estimasi_pilih")
async def cb_estimasi_pilih(cb: CallbackQuery) -> None:
    """Pintu cetak amplop/slip tanpa peduli periode — untuk MELIHAT gaji."""
    if not await _get_admin_or_notify(cb):
        return
    emps = [e for e in db.list_employees(include_inactive=False)
            if e.get("role") != "admin"]
    rows = []
    for e in emps:
        rows.append([InlineKeyboardButton(
            text=f"✉️ {e['full_name']} ({e['emp_id']})"[:42],
            callback_data=f"slip2:est:{e['emp_id']}")])
    rows.append([InlineKeyboardButton(text="↩️ Daftar Slip", callback_data="admin:slip_list")])
    await _render(
        cb,
        "<b>✉️ Cetak Amplop / Lihat Gaji</b>\n"
        f"{GARIS}\n"
        "Pilih karyawan. Angka dihitung <b>saat ini</b>: gaji pokok + bonus "
        "terkumpul + lembur − kasbon.\n\n"
        "<i>Ini hanya untuk melihat/mencetak — tidak mengubah status gaji dan "
        "tidak dihitung sebagai pembayaran.</i>",
        InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("slip2:est:"))
async def cb_estimasi(cb: CallbackQuery) -> None:
    """Cetak amplop gaji live untuk satu karyawan."""
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    await _tampil_estimasi(cb, emp, emp_id, cetak=True)


async def _tampil_estimasi(cb: CallbackQuery, emp: dict, emp_id: str,
                           cetak: bool = False) -> str:
    """Gaji pokok + bonus live + lembur − kasbon. Tanpa periode/lunas."""
    ang = _angka_gaji(emp_id)
    gaji, bonus, kasbon = int(ang["gaji"]), int(ang["bonus"]), int(ang["kasbon"])
    lembur = int(ang.get("lembur") or 0)
    bersih = gaji + bonus + lembur - kasbon
    today = db.now_wib().strftime("%d-%m-%Y")
    try:
        ripple = db.rincian_bonus_berjalan(emp_id)
    except Exception:  # noqa: BLE001
        ripple = {"ontime": 0, "gercep": 0, "total": bonus}
    teks = _teks_gaji_estimasi(emp, gaji, bonus, lembur, kasbon, bersih, ripple)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✉️ Cetak Amplop", callback_data=f"slip2:est:{emp_id}"),
         InlineKeyboardButton(text="📄 Cetak Slip A4",
                              callback_data=f"slip2:est2:{emp_id}")],
        [InlineKeyboardButton(text="📜 Riwayat Gaji", callback_data="gaji:riwayat_admin"),
         InlineKeyboardButton(text="↩️ Daftar", callback_data="admin:slip_list")],
    ])
    # Penyerahan gaji: tombol tampil untuk semua karyawan yang belum LUNAS.
    # Bila periode berjalan sudah punya slip draft/pending, tombol membuka slip
    # itu; bila belum ada, tombol membuat slip awal periode berjalan.
    try:
        per_awal = db.periode_gaji(emp)
        label = per_awal.get("label")
        lunas = db.slip_lunas(emp_id, label)
        tempo = datetime.strptime(per_awal["jatuh_tempo"], "%Y-%m-%d").date()
        selisih = (tempo - db.now_wib().date()).days
        tempo_txt = tempo.strftime("%d-%m-%Y")
        info_hari = (f"{selisih} hari lagi" if selisih >= 0
                     else f"lewat {abs(selisih)} hari")
        if not lunas:
            aktif = db.slip_aktif(emp_id, label)
            if aktif:
                baris_serah = [InlineKeyboardButton(
                    text=f"🧾 Slip & Serahkan Gaji · {label}",
                    callback_data=f"slip2:buka_pid:{aktif['id']}")]
            else:
                baris_serah = [InlineKeyboardButton(
                    text=f"📨 Serahkan Gaji — {label} (tempo {tempo_txt}, {info_hari})",
                    callback_data=f"slip2:awal:{emp_id}")]
            kb = InlineKeyboardMarkup(inline_keyboard=[
                baris_serah] + kb.inline_keyboard)
    except Exception:  # noqa: BLE001 - jangan ganggu tampilan slip normal
        pass
    if cetak:
        catatan = (f"ESTIMASI per {today} — angka berubah mengikuti absen terbaru.")
        try:
            path = slip_pdf.buat_slip(emp, gaji, bonus, kasbon, bersih,
                                      f"HINGGA {today}", "envelope", catatan, lembur, ripple)
        except Exception as exc:  # noqa: BLE001
            await cb.answer(f"Gagal mencetak: {exc}"[:190], show_alert=True)
            path = None
        if path:
            await cb.answer("Amplop dibuat")
            await cb.message.answer_document(
                FSInputFile(path),
                caption=(f"✉️ <b>Amplop gaji {emp.get('full_name')}</b>\n"
                         f"Gaji <code>{fmt_rp(gaji).lstrip('+')}</code> · "
                         f"bonus <code>{fmt_rp(bonus).lstrip('+')}</code> · "
                         f"bersih <b>{fmt_rp(bersih).lstrip('+')}</b>\n"
                         f"<i>Dihitung {today}.</i>"),
                parse_mode="HTML")
    await _render(cb, teks, kb)
    return teks


@router.callback_query(F.data.startswith("slip2:est2:"))
async def cb_estimasi_slip(cb: CallbackQuery) -> None:
    """Cetak slip A4 (rincian lengkap) dengan angka live."""
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        return
    ang = _angka_gaji(emp_id)
    gaji, bonus, kasbon = int(ang["gaji"]), int(ang["bonus"]), int(ang["kasbon"])
    lembur = int(ang.get("lembur") or 0)
    bersih = gaji + bonus + lembur - kasbon
    try:
        ripple = db.rincian_bonus_berjalan(emp_id)
    except Exception:  # noqa: BLE001
        ripple = {"ontime": 0, "gercep": 0, "total": bonus}
    path = slip_pdf.buat_slip(emp, gaji, bonus, kasbon, bersih,
                              f"HINGGA {db.now_wib().strftime('%d-%m-%Y')}", "pdf", "",
                              lembur, ripple)
    await cb.answer("Slip dibuat")
    await cb.message.answer_document(FSInputFile(path),
                                     caption=f"📄 Slip {emp.get('full_name')}",
                                     parse_mode="HTML")


def _teks_gaji_estimasi(emp, gaji, bonus, lembur, kasbon, bersih, ripple) -> str:
    """Gaji + bonus live saat ini. Tidak bicara periode atau status lunas."""
    return (
        f"<b>💰 Gaji {emp.get('full_name')}</b>\n"
        f"{GARIS}\n"
        f"Dihitung : <code>{db.now_wib().strftime('%d-%m-%Y %H:%M')} WIB</code>\n\n"
        f"Gaji pokok        : {fmt_rp(gaji).lstrip('+')}\n"
        f"Bonus terkumpul   : <b>{fmt_rp(bonus).lstrip('+')}</b>\n"
        + (f"  · OnTime        : {fmt_rp(ripple.get('ontime', 0)).lstrip('+')}\n"
           f"  · GerCep        : {fmt_rp(ripple.get('gercep', 0)).lstrip('+')}\n"
           if bonus else "")
        + f"Lembur            : {fmt_rp(lembur).lstrip('+')}\n"
        f"Potongan kasbon   : -{fmt_rp(kasbon).lstrip('+')}\n"
        f"------------------------------------\n"
        f"<b>Total             : {fmt_rp(bersih).lstrip('+')}</b>\n\n"
        "<i>Bonus mengikuti absen terbaru — angka bisa bertambah sampai gaji "
        "diberikan.</i>"
    )


def _teks_slip_tunggakan(emp: Dict[str, Any], p: Dict[str, Any]) -> str:
    """Slip periode lama (tunggakan) memakai angka BEKU dari payroll."""
    st = {"draft": "📝 DRAFT (belum diserahkan)",
          "pending": "⏳ MENUNGGU KONFIRMASI KARYAWAN",
          "accepted": "✅ LUNAS"}.get(p.get("accept_status"),
                                         str(p.get("accept_status")))
    gaji = int(p["base_salary"] or 0)
    bonus = int(p["total_bonus"] or 0)
    lembur = int(p["total_lembur"] or 0) if "total_lembur" in p.keys() else 0
    pot = int(p["total_kasbon"] or 0)
    uang = int(p["total_gaji_muka"] or 0) if "total_gaji_muka" in p.keys() else 0
    bersih = int(p["net_salary"] or 0)
    return (
        f"<b>🧾 Slip Gaji — {emp.get('full_name') or p['emp_id']}</b>\n"
        f"{GARIS}\n"
        f"Status      : {st}\n"
        f"Periode     : <code>{p['period_label']}</code> "
        f"<b>(tunggakan — periode sudah berganti)</b>\n"
        f"Dibuat      : <code>{(p.get('paid_at') or '')[:16].replace('T', ' ')}</code>\n"
        f"{GARIS}\n"
        f"Gaji pokok  : <b>{fmt_rp(gaji)}</b>\n"
        f"Bonus       : <b>+{fmt_rp(bonus)}</b>\n"
        + (f"Lembur      : <b>+{fmt_rp(lembur)}</b>\n" if lembur else "")
        + (f"Uang muka   : <b>-{fmt_rp(uang)}</b>\n" if uang else "")
        + f"Potongan kasbon : <b>-{fmt_rp(pot)}</b>\n"
        f"<b>Diterima   : {fmt_rp(bersih)}</b>\n"
        f"{GARIS}\n"
        "<i>Angka dibekukan saat slip dibuat — tidak ikut bonus periode berjalan.</i>"
    )


@router.callback_query(F.data.startswith("slip2:buka_pid:"))
async def cb_slip_buka_pid(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    try:
        pid = int(cb.data.split(":")[2])
    except (IndexError, ValueError):
        await cb.answer("Tombol tidak dikenal.")
        return
    with db.get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone()
    if not p:
        await cb.answer("Slip tidak ditemukan.", show_alert=True)
        return
    p = dict(p)
    emp = db.get_employee_by_id(p["emp_id"]) or {}
    per = db.periode_gaji(emp)
    if p["period_label"] != per.get("label"):
        await _render(cb, _teks_slip_tunggakan(emp, p), _kb_slip(p["emp_id"], p))
    else:
        await _render_slip(cb, p["emp_id"], p)


@router.callback_query(F.data.startswith("slip2:buka:"))
async def cb_slip_buka(cb: CallbackQuery) -> None:
    """Menekan nama karyawan = lihat gaji & bonus LIVE (bukan urusan lunas)."""
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    await _tampil_estimasi(cb, emp, emp_id)


@router.callback_query(F.data.startswith("slip2:cetak:"))
async def cb_slip_cetak(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    _, _, pid, fmt = cb.data.split(":")
    pid = int(pid)
    with db.get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone()
    if not p:
        await cb.answer("Slip tidak ditemukan.", show_alert=True)
        return
    p = dict(p)
    if p["accept_status"] == "draft":
        _sync_gaji_slip_draft(p["emp_id"], db.get_employee_by_id(p["emp_id"]))
        with db.get_conn() as conn:
            p = dict(conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone())
    emp = db.get_employee_by_id(p["emp_id"]) or {}
    per_cetak = db.periode_gaji(emp) if emp else {}
    r_mulai = r_selesai = None
    if (str(emp.get("salary_type") or "").lower() == "bulanan"
            and per_cetak.get("label") == p["period_label"]):
        r_mulai, r_selesai = db.rentang_kerja(per_cetak)
    try:
        path = slip_pdf.buat_slip(
            emp, int(p["base_salary"]), int(p["total_bonus"]), int(p["total_kasbon"]),
            int(p["net_salary"]), p["period_label"], fmt,
            catatan="Absensi Samudra — Dokumen perhitungan gaji.",
            lembur=int(p["total_lembur"] or 0) if "total_lembur" in p else 0,
            rincian_bonus=(db.rincian_bonus_slip(p, r_mulai, r_selesai)
                           if hasattr(db, "rincian_bonus_slip") else None),
        )
    except Exception as exc:  # noqa: BLE001
        await cb.answer(f"Gagal mencetak: {exc}"[:190], show_alert=True)
        return
    jenis = "Amplop Gaji" if fmt == "envelope" else "Slip Gaji"
    await cb.answer(f"{jenis} dibuat")
    await cb.message.answer_document(
        FSInputFile(path),
        caption=(f"{jenis} <b>{emp.get('full_name', p['emp_id'])}</b> — "
                 f"<code>{p['period_label']}</code>\n"
                 f"Kasbon dipotong <b>{fmt_rp(int(p['total_kasbon']))}</b>"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("slip2:potong:"))
async def cb_slip_potong(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    pid = int(cb.data.split(":")[2])
    with db.get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone()
    if not p:
        await cb.answer("Slip tidak ditemukan.", show_alert=True)
        return
    p = dict(p)
    if p["accept_status"] != "draft":
        await cb.answer("Slip sudah diserahkan. Batalkan dulu.", show_alert=True)
        return
    sisa = db.total_kasbon_aktif(p["emp_id"])
    maks = min(int(p["base_salary"] or 0), sisa)
    await state.update_data(slip_pid=pid)
    setengah = maks // 2
    await _render(
        cb,
        "<b>✏️ Ubah Potongan Kasbon</b>\n"
        f"{GARIS}\n"
        f"Sisa kasbon : <b>{fmt_rp(sisa)}</b>\n"
        f"Gaji pokok  : <b>{fmt_rp(int(p['base_salary']))}</b>\n"
        f"Maksimal    : <b>{fmt_rp(maks)}</b>\n"
        f"Sekarang    : <b>{fmt_rp(int(p['total_kasbon']))}</b>\n\n"
        "Pilih nominal potongan:",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"💰 Potong Penuh ({fmt_rp(maks).lstrip('+')})",
                                  callback_data=f"slip2:set:{pid}:{maks}")],
            [InlineKeyboardButton(text=f"➗ Potong 50% ({fmt_rp(setengah).lstrip('+')})",
                                  callback_data=f"slip2:set:{pid}:{setengah}")],
            [InlineKeyboardButton(text="🚫 Tidak Dipotong (0)",
                                  callback_data=f"slip2:set:{pid}:0")],
            [InlineKeyboardButton(text="✍️ Nominal Sendiri",
                                  callback_data=f"slip2:nom:{pid}")],
            [InlineKeyboardButton(text="↩️ Kembali", callback_data=f"slip2:buka:{p['emp_id']}")],
        ]),
    )


@router.callback_query(F.data.startswith("slip2:set:"))
async def cb_slip_set(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    _, _, pid, nominal = cb.data.split(":")
    ok, msg, p = db.ubah_potongan_slip(int(pid), int(nominal))
    if not ok:
        await cb.answer(msg[:190], show_alert=True)
        return
    await cb.answer("Potongan diperbarui")
    await _render_slip(cb, p["emp_id"], p)


@router.callback_query(F.data.startswith("slip2:nom:"))
async def cb_slip_nom(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    pid = int(cb.data.split(":")[2])
    with db.get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone()
    p = dict(p) if p else {}
    sisa = db.total_kasbon_aktif(p.get("emp_id", ""))
    maks = min(int(p.get("base_salary") or 0), sisa)
    await state.update_data(slip_pid=pid)
    await state.set_state(AdminStates.waiting_slip_potongan)
    await _render(
        cb,
        "<b>✍️ Nominal Potongan</b>\n"
        f"{GARIS}\n"
        f"Maksimal : <b>{fmt_rp(maks)}</b>\n\n"
        "Ketik nominal potongan (angka saja, 0 = tidak dipotong):",
        kb_input(f"slip2:buka:{p.get('emp_id','')}"),
    )


@router.message(AdminStates.waiting_slip_potongan)
async def msg_slip_nominal(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    data = await state.get_data()
    pid = data.get("slip_pid")
    teks = (message.text or "").strip()
    if not pid:
        await state.clear()
        await message.answer("Sesi berakhir, buka slip lagi.", reply_markup=kb_back("admin:slip_list"))
        return
    if not teks.isdigit():
        await message.answer("Masukkan angka saja (boleh 0):",
                             reply_markup=kb_back("admin:slip_list"))
        return
    ok, msg, p = db.ubah_potongan_slip(int(pid), int(teks))
    await state.clear()
    if not ok:
        await message.answer(msg, reply_markup=kb_back("admin:slip_list"), parse_mode="HTML")
        return
    emp = db.get_employee_by_id(p["emp_id"]) or {}
    per = db.periode_gaji(emp)
    await message.answer(_teks_slip(emp, per, p), reply_markup=_kb_slip(p["emp_id"], p),
                         parse_mode="HTML")


@router.callback_query(F.data.startswith("slip2:serah:"))
async def cb_slip_serah(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    pid = int(cb.data.split(":")[2])
    with db.get_conn() as conn:
        _p0 = conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone()
    if _p0 and (_p0["accept_status"] or "draft") == "draft":
        _sync_gaji_slip_draft(_p0["emp_id"])  # gaji yang diserahkan = gaji terbaru
    ok, msg, p = db.serahkan_gaji(pid)
    if not ok:
        await cb.answer(msg[:190], show_alert=True)
        return
    emp = db.get_employee_by_id(p["emp_id"]) or {}
    per = db.periode_gaji(emp)
    terkirim = False
    tg = emp.get("telegram_id")
    if tg:
        try:
            await cb.bot.send_message(
                int(tg),
                f"<b>💸 Gaji Diserahkan — Periode {p['period_label']}</b>\n"
                f"{GARIS}\n"
                f"Nama            : <b>{emp.get('full_name')}</b>\n"
                f"Jadwal gaji     : {per['keterangan']}\n"
                f"Gaji pokok      : <b>{fmt_rp(int(p['base_salary']))}</b>\n"
                f"Bonus           : <b>+{fmt_rp(int(p['total_bonus']))}</b>\n"
                + (f"Lembur          : <b>+{fmt_rp(int(p['total_lembur']))}</b>\n"
                   if int(p["total_lembur"] or 0) else "")
                + f"Potongan kasbon : <b>-{fmt_rp(int(p['total_kasbon']))}</b>\n"
                f"<b>Diterima        : {fmt_rp(int(p['net_salary']))}</b>\n"
                f"Sisa kasbon     : <b>{fmt_rp(max(0, db.total_kasbon_aktif(p['emp_id']) - int(p['total_kasbon'])))}</b>\n\n"
                "Tekan tombol di bawah setelah Anda menerima gaji.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="✅ Setuju / Terima",
                                         callback_data=f"gaji:terima:{pid}")]]),
                parse_mode="HTML",
            )
            terkirim = True
        except Exception:  # noqa: BLE001
            terkirim = False
    await cb.answer("Diserahkan ke karyawan" if terkirim else "Terkirim (DM gagal)")
    catatan = "" if terkirim else "\n\n<i>⚠️ DM ke karyawan gagal — sampaikan manual.</i>"
    await _render_slip(cb, p["emp_id"], p)
    await cb.message.answer(f"📨 Gaji diserahkan. Menunggu konfirmasi karyawan.{catatan}",
                            parse_mode="HTML")


@router.callback_query(F.data.startswith("slip2:batal:"))
async def cb_slip_batal(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    pid = int(cb.data.split(":")[2])
    ok, msg = db.batalkan_serah(pid)
    await cb.answer(msg[:190], show_alert=not ok)
    if not ok:
        return
    with db.get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone()
    await _render_slip(cb, dict(p)["emp_id"], dict(p))


@router.callback_query(F.data.startswith("slip2:tandai:"))
async def cb_slip_tandai(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    pid = int(cb.data.split(":")[2])
    with db.get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone()
    if not p:
        await cb.answer("Slip tidak ditemukan.", show_alert=True)
        return
    p = dict(p)
    emp = db.get_employee_by_id(p["emp_id"]) or {}
    await _render(
        cb,
        "<b>✅ Tandai Sudah Diterima?</b>\n"
        f"{GARIS}\n"
        f"Karyawan : <b>{emp.get('full_name')}</b>\n"
        f"Periode  : <code>{p['period_label']}</code>\n"
        f"Diterima : <b>{fmt_rp(int(p['net_salary']))}</b>\n"
        f"Potongan kasbon : <b>{fmt_rp(int(p['total_kasbon']))}</b>\n\n"
        "<i>Tindakan ini akan memotong kasbon dan menandai gaji LUNAS "
        "tanpa konfirmasi karyawan. Tercatat di audit.</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Ya, tandai LUNAS",
                                  callback_data=f"slip2:tandai_ya:{pid}")],
            [InlineKeyboardButton(text="❌ Batal", callback_data=f"slip2:buka:{p['emp_id']}")],
        ]),
    )


@router.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery) -> None:
    await cb.answer()


@router.callback_query(F.data == "gaji:riwayat_admin")
async def cb_riwayat_gaji_admin(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            """SELECT p.*, e.full_name FROM payrolls p
               LEFT JOIN employees e ON e.emp_id = p.emp_id
               ORDER BY p.id DESC LIMIT 25""").fetchall()]
    if not rows:
        await _render(cb, "<b>📜 Riwayat Gaji</b>\n\nBelum ada data gaji.",
                      kb_back("admin:slip_list"))
        return
    baris = []
    for r in rows:
        st = {"accepted": "✅ LUNAS", "pending": "⏳ Menunggu",
              "draft": "📝 Draft"}.get(r.get("accept_status"), "—")
        baris.append(
            f"• <code>{r['period_label']}</code> <b>{r['full_name'] or r['emp_id']}</b>\n"
            f"  {st} · bersih <b>{fmt_rp(int(r['net_salary']))}</b>"
            + (f" · kasbon -{fmt_rp(int(r['total_kasbon']))}"
               if int(r["total_kasbon"] or 0) else ""))
    await _render(
        cb,
        "<b>📜 Riwayat Gaji (25 terakhir)</b>\n"
        f"{GARIS}\n" + "\n".join(baris),
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🗑️ Hapus Gaji", callback_data="gaji:hapus_list")],
            [InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:slip_list")],
        ]),
    )


@router.callback_query(F.data == "gaji:hapus_list")
async def cb_hapus_gaji_list(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            """SELECT p.*, e.full_name FROM payrolls p
               LEFT JOIN employees e ON e.emp_id = p.emp_id
               WHERE p.accept_status = 'accepted'
               ORDER BY p.id DESC LIMIT 15""").fetchall()]
    if not rows:
        await _render(
            cb,
            "<b>🗑️ Hapus Gaji</b>\n"
            f"{GARIS}\n"
            "Tidak ada gaji berstatus <b>LUNAS</b> yang bisa dihapus.\n\n"
            "<i>Gaji DRAFT/MENUNGGU dibatalkan lewat menu slip, bukan dihapus.</i>",
            kb_back("admin:slip_list"),
        )
        return
    rows_kb = [[InlineKeyboardButton(
        text=f"🗑️ {r['period_label']} · {r['full_name']} · {fmt_rp(int(r['net_salary'])).lstrip('+')}"[:60],
        callback_data=f"gaji:hapus:{r['id']}")] for r in rows]
    rows_kb.append([InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:slip_list")])
    await _render(
        cb,
        "<b>🗑️ Hapus Gaji LUNAS</b>\n"
        f"{GARIS}\n"
        "Hanya gaji <b>LUNAS</b> yang bisa dihapus.\n"
        "<i>Kasbon dan bonus dikembalikan ke karyawan.</i>\n\n"
        "Pilih yang akan dihapus:",
        InlineKeyboardMarkup(inline_keyboard=rows_kb),
    )


@router.callback_query(F.data.startswith("gaji:hapus:"))
async def cb_hapus_gaji_konfirm(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    pid = int(cb.data.split(":")[2])
    with db.get_conn() as conn:
        p = conn.execute(
            """SELECT p.*, e.full_name FROM payrolls p
               LEFT JOIN employees e ON e.emp_id = p.emp_id WHERE p.id = ?""",
            (pid,)).fetchone()
    if not p:
        await cb.answer("Data tidak ditemukan.", show_alert=True)
        return
    p = dict(p)
    await _render(
        cb,
        "<b>🗑️ Hapus Gaji?</b>\n"
        f"{GARIS}\n"
        f"Karyawan : <b>{p['full_name']}</b>\n"
        f"Periode  : <code>{p['period_label']}</code>\n"
        f"Bersih   : <b>{fmt_rp(int(p['net_salary']))}</b>\n"
        f"Kasbon   : <b>{fmt_rp(int(p['total_kasbon']))}</b>\n\n"
        "<b>Akibatnya:</b>\n"
        f"• Kasbon <b>dikembalikan</b> {fmt_rp(int(p['total_kasbon']))} (hutang kembali)\n"
        f"• Bonus <b>dikembalikan</b> {fmt_rp(int(p['total_bonus']))} ke saldo karyawan\n"
        "• Data gaji hilang dari riwayat\n\n"
        "<i>Tindakan ini tercatat di audit.</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🗑️ Ya, hapus",
                                  callback_data=f"gaji:hapus_ya:{pid}")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="gaji:hapus_list")],
        ]),
    )


@router.callback_query(F.data.startswith("gaji:hapus_ya:"))
async def cb_hapus_gaji_ya(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    pid = int(cb.data.split(":")[2])
    ok, msg = db.hapus_gaji_lunas(pid, adm["emp_id"])
    if not ok:
        await cb.answer(msg[:190], show_alert=True)
        return
    await cb.answer("Gaji dihapus")
    await cb.message.answer(f"✅ {msg}", parse_mode="HTML")
    await cb_hapus_gaji_list(cb)


@router.callback_query(F.data.startswith("slip2:tandai_ya:"))
async def cb_slip_tandai_ya(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    pid = int(cb.data.split(":")[2])
    ok, msg, res = db.terima_gaji(pid)
    if not ok:
        await cb.answer(msg[:190], show_alert=True)
        return
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO admin_audit (ts, admin_emp_id, action, target_emp_id, reason, detail)
               VALUES (?, ?, 'gaji_tandai_lunas', ?, ?, ?)""",
            (db.now_str(), adm["emp_id"], res["emp_id"], "admin menandai LUNAS",
             f"periode {res['period_label']}"))
        conn.commit()
    await cb.answer("Ditandai LUNAS")
    teks_lunas = (f"✅ <b>Gaji {res['full_name']} periode {res['period_label']} LUNAS.</b>\n"
                  f"Sisa kasbon: <b>{fmt_rp(res.get('sisa_kasbon', 0))}</b>")
    # Beri tahu karyawan juga supaya catatannya transparan.
    emp = db.get_employee_by_id(res["emp_id"]) or {}
    if emp.get("telegram_id"):
        try:
            await cb.bot.send_message(
                int(emp["telegram_id"]),
                f"<b>✅ Gaji LUNAS</b>\n{GARIS}\n"
                f"Gaji {res['full_name']} periode {res['period_label']} LUNAS.\n"
                f"Sisa kasbon: <b>{fmt_rp(res.get('sisa_kasbon', 0))}</b>",
                parse_mode="HTML",
            )
        except Exception:  # noqa: BLE001
            pass
    await cb.message.answer(teks_lunas, parse_mode="HTML")
    with db.get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (pid,)).fetchone()
    await _render_slip(cb, res["emp_id"], dict(p))


@router.callback_query(F.data.startswith("admin:ubah_gaji:"))
async def cb_admin_ubah_gaji(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    import fitur as _fitur
    if not _fitur.aktif("gaji"):
        await cb.answer("Menu gaji dimatikan di Setting.", show_alert=True)
        return
    emp_id = cb.data.split(":")[2]
    await state.update_data(target_emp_id=emp_id)
    await state.set_state(AdminStates.waiting_sal_type)
    tipe = []
    if _fitur.aktif("gaji_harian"):
        tipe.append(("Harian", "saltype:harian"))
    if _fitur.aktif("gaji_mingguan"):
        tipe.append(("Mingguan", "saltype:mingguan"))
    if _fitur.aktif("gaji_bulanan"):
        tipe.append(("Bulanan", "saltype:bulanan"))
    baris_tipe = []
    for i in range(0, len(tipe), 2):
        baris_tipe.append([
            InlineKeyboardButton(text=t, callback_data=d)
            for t, d in tipe[i:i + 2]
        ])
    if not baris_tipe:
        baris_tipe = [[InlineKeyboardButton(text="Bulanan", callback_data="saltype:bulanan")]]
    rows = baris_tipe + [[
        InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
        InlineKeyboardButton(text="↩️ Kembali", callback_data=f"admin:emp:{emp_id}"),
    ]]
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    await _render(cb, "<b>Langkah 1/3 · Pengaturan Gaji</b>\n\nPilih tipe penggajian:", kb)


@router.callback_query(AdminStates.waiting_sal_type, F.data.startswith("saltype:"))
async def cb_sal_type(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    sal_type = cb.data.split(":")[1]
    emp_id = (await state.get_data()).get("target_emp_id", "karyawan")
    await state.update_data(sal_type=sal_type)
    await state.set_state(AdminStates.waiting_sal_sched)
    if sal_type == "mingguan":
        prompt = ("<b>Langkah 2/3 · Jadwal Gaji</b>\n\n"
                  "Masukkan hari gajian (contoh: <code>jumat</code>):")
    elif sal_type == "harian":
        prompt = ("<b>Langkah 2/3 · Jadwal Gaji</b>\n\n"
                  "Gaji harian dibayar tiap hari. Ketik <code>harian</code> untuk melanjutkan:")
    else:
        prompt = ("<b>Langkah 2/3 · Jadwal Gaji</b>\n\n"
                  "Masukkan tanggal gajian 1–31 (contoh: <code>25</code>):")
    await _render(cb, prompt, kb_input(f"admin:emp:{emp_id}"))


@router.message(AdminStates.waiting_sal_sched)
async def msg_sal_sched(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    emp_id = (await state.get_data()).get("target_emp_id", "karyawan")
    await state.update_data(sal_sched=(message.text or "").strip().lower())
    await state.set_state(AdminStates.waiting_sal_amount)
    await message.answer(
        "<b>Langkah 3/3 · Nominal Gaji Pokok</b>\n\nMasukkan nominal gaji pokok (angka saja):",
        reply_markup=kb_input(f"admin:emp:{emp_id}"),
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_sal_amount)
async def msg_sal_amount(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    digits = "".join(ch for ch in (message.text or "") if ch.isdigit())
    data = await state.get_data()
    emp_id = data["target_emp_id"]
    if not digits:
        await message.answer("Nominal harus berupa angka. Silakan coba lagi:", reply_markup=kb_input(f"admin:emp:{emp_id}"))
        return
    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE employees
            SET salary_type = ?, salary_schedule = ?, base_salary = ?, updated_at = ?
            WHERE emp_id = ?
            """,
            (data["sal_type"], data["sal_sched"], int(digits), db.now_str(), emp_id),
        )
        conn.commit()
    await state.clear()
    await message.answer(
        f"Gaji <code>{emp_id}</code> diperbarui menjadi <b>{fmt_rp(int(digits))}</b> ({data['sal_type']} • {data['sal_sched']}).",
        reply_markup=kb_back(f"admin:emp:{emp_id}"),
        parse_mode="HTML",
    )


async def _render_bonus_emp(cb: CallbackQuery, emp_id: str) -> None:
    """Menu kelola bonus satu karyawan."""
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await _render(cb, "Karyawan tidak ditemukan.", kb_back("admin:karyawan"))
        return
    r = db.ringkasan_bonus_emp(emp_id)
    await _render(
        cb,
        f"<b>🎁 Bonus — {emp['full_name']}</b> (<code>{emp_id}</code>)\n\n"
        f"Saldo bonus : <b>{fmt_rp(r['saldo']).lstrip('+')}</b>\n"
        f"Total masuk : {fmt_rp(r['masuk']).lstrip('+')}\n"
        f"Total keluar: {fmt_rp(r['keluar']).lstrip('+')}\n\n"
        "Pilih tindakan:",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➕ Tambah Bonus", callback_data=f"bonus:tambah:{emp_id}"),
             InlineKeyboardButton(text="➖ Kurangi Bonus", callback_data=f"bonus:kurang:{emp_id}")],
            [InlineKeyboardButton(text="✏️ Set Saldo", callback_data=f"bonus:set:{emp_id}")],
            [InlineKeyboardButton(text="📜 Riwayat Mutasi", callback_data=f"bonus:riwayat:{emp_id}")],
            [InlineKeyboardButton(text="↩️ Kembali", callback_data=f"admin:emp:{emp_id}")],
        ]),
    )


@router.callback_query(F.data.startswith("admin:emp_bonus:"))
async def cb_emp_bonus(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render_bonus_emp(cb, cb.data.split(":")[2])


@router.callback_query(F.data.startswith("bonus:riwayat:"))
async def cb_bonus_riwayat_emp(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    rows = db.riwayat_bonus_emp(emp_id, 15)
    jenis = {"early_arrival": "bonus hadir", "first_arrival": "bonus pertama",
             "manual_add": "manual", "payroll_reset": "potong gajian"}
    if not rows:
        teks = (f"<b>📜 Riwayat Bonus — {emp['full_name']}</b>\n\n"
                "Belum ada mutasi bonus.")
    else:
        baris = []
        for r in rows:
            baris.append(
                f"• #{r['id']} <code>{r['ref_date']}</code> "
                f"{jenis.get(r['entry_type'], r['entry_type'])}: "
                f"<b>{fmt_rp_tanda(r['amount'])}</b> "
                f"(saldo {fmt_rp(r['balance_after']).lstrip('+')})"
                + (f"\n   <i>{r['notes']}</i>" if r["notes"] else ""))
        teks = (f"<b>📜 Riwayat Bonus — {emp['full_name']}</b>\n\n" + "\n".join(baris)
                + "\n\n<i>Hanya mutasi manual yang bisa diubah/dihapus.</i>")
    kb_rows = [[InlineKeyboardButton(text="↩️ Kembali", callback_data=f"admin:emp_bonus:{emp_id}")]]
    for r in rows:
        if r["entry_type"] == "manual_add":
            kb_rows.insert(len(kb_rows) - 1, [InlineKeyboardButton(
                text=f"✏️ #{r['id']} {fmt_rp_tanda(r['amount'])}",
                callback_data=f"bonus:rw:{r['id']}")])
    await _render(cb, teks, InlineKeyboardMarkup(inline_keyboard=kb_rows))


def _kb_bonus_detail(lid: int, emp_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💵 Ubah nominal", callback_data=f"bonus:edit_nominal:{lid}"),
         InlineKeyboardButton(text="📝 Ubah keterangan", callback_data=f"bonus:edit_note:{lid}")],
        [InlineKeyboardButton(text="🗑️ Hapus mutasi", callback_data=f"bonus:hapus:{lid}")],
        [InlineKeyboardButton(text="↩️ Kembali", callback_data=f"bonus:riwayat:{emp_id}")],
    ])


def _kb_bonus_note(target_back: str, skip_cb: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏭️ Lewati", callback_data=skip_cb)],
        [InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
         InlineKeyboardButton(text="↩️ Kembali", callback_data=target_back)],
    ])


@router.callback_query(F.data.startswith("bonus:rw:"))
async def cb_bonus_detail(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    lid = int(cb.data.split(":")[2])
    r = db.ambil_bonus_ledger(lid)
    if not r:
        await _render(cb, f"Mutasi bonus #{lid} tidak ditemukan.", kb_back("admin:karyawan"))
        return
    jenis = {"early_arrival": "bonus hadir", "first_arrival": "bonus pertama",
             "manual_add": "manual", "payroll_reset": "potong gajian"}
    teks = (f"<b>Mutasi Bonus #{r['id']}</b>\n\n"
            f"Karyawan   : <b>{r['full_name'] or r['emp_id']}</b> (<code>{r['emp_id']}</code>)\n"
            f"Jenis      : {jenis.get(r['entry_type'], r['entry_type'])}\n"
            f"Nominal    : <b>{fmt_rp_tanda(r['amount'])}</b>\n"
            f"Keterangan : {r['notes'] or '(kosong)'}\n"
            f"Tanggal    : {r['ref_date']}\n"
            f"Saldo jadi : {fmt_rp(r['balance_after']).lstrip('+')}")
    if r["entry_type"] != "manual_add":
        await _render(cb, teks + "\n\n<i>Mutasi otomatis (absen/gajian) tidak bisa diubah.</i>",
                      kb_back(f"bonus:riwayat:{r['emp_id']}"))
        return
    await _render(cb, teks + "\n\nMau diapakan?", _kb_bonus_detail(lid, r["emp_id"]))


@router.callback_query(F.data.startswith("bonus:edit_nominal:"))
async def cb_bonus_edit_nominal(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    lid = int(cb.data.split(":")[2])
    r = db.ambil_bonus_ledger(lid)
    if not r or r["entry_type"] != "manual_add":
        await cb.answer("Mutasi ini tidak bisa diubah.", show_alert=True)
        return
    await state.update_data(bonus_ledger_id=lid)
    await state.set_state(AdminStates.waiting_bonus_edit_nominal)
    await _render(
        cb,
        f"<b>Ubah nominal mutasi #{lid}</b>\n\n"
        f"Nominal sekarang: <b>{fmt_rp_tanda(r['amount'])}</b>\n\n"
        "Ketik nominal baru. Awali tanda <code>-</code> untuk pengurangan "
        "(contoh <code>-10000</code>):",
        kb_input(f"bonus:riwayat:{r['emp_id']}"),
    )


@router.message(AdminStates.waiting_bonus_edit_nominal)
async def msg_bonus_edit_nominal(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    data = await state.get_data()
    lid = int(data.get("bonus_ledger_id") or 0)
    r = db.ambil_bonus_ledger(lid)
    isi = (message.text or "").strip()
    negatif = isi.startswith("-")
    digits = "".join(ch for ch in isi if ch.isdigit())
    if not digits or int(digits) == 0:
        await message.answer("Nominal tidak valid. Masukkan angka (boleh diawali -):",
                             reply_markup=kb_input(f"bonus:riwayat:{r['emp_id']}" if r else "admin:karyawan"))
        return
    nominal = -int(digits) if negatif else int(digits)
    ok, pesan = db.ubah_bonus_ledger(lid, amount=nominal)
    await state.clear()
    await message.answer(pesan, reply_markup=kb_back(
        f"bonus:riwayat:{r['emp_id']}" if r else "admin:karyawan"), parse_mode="HTML")


@router.callback_query(F.data.startswith("bonus:edit_note:"))
async def cb_bonus_edit_note(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    lid = int(cb.data.split(":")[2])
    r = db.ambil_bonus_ledger(lid)
    if not r or r["entry_type"] != "manual_add":
        await cb.answer("Mutasi ini tidak bisa diubah.", show_alert=True)
        return
    await state.update_data(bonus_ledger_id=lid)
    await state.set_state(AdminStates.waiting_bonus_edit_note)
    await _render(
        cb,
        f"<b>Ubah keterangan mutasi #{lid}</b>\n\n"
        f"Keterangan sekarang: <i>{r['notes'] or '(kosong)'}</i>\n\n"
        "Ketik keterangan baru, atau tekan <b>⏭️ Lewati</b> untuk mengosongkan.",
        _kb_bonus_note(f"bonus:rw:{lid}", "bonus:skip_edit_note"),
    )


@router.message(AdminStates.waiting_bonus_edit_note)
async def msg_bonus_edit_note(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    isi = (message.text or "").strip()
    if isi.lower() in ("-", "/skip", "skip", "kosong", "."):
        isi = ""
    data = await state.get_data()
    lid = int(data.get("bonus_ledger_id") or 0)
    r = db.ambil_bonus_ledger(lid)
    ok, pesan = db.ubah_bonus_ledger(lid, notes=isi)
    await state.clear()
    await message.answer(pesan, reply_markup=kb_back(
        f"bonus:riwayat:{r['emp_id']}" if r else "admin:karyawan"), parse_mode="HTML")


@router.callback_query(F.data == "bonus:skip_edit_note")
async def cb_bonus_skip_edit_note(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        await state.clear()
        return
    data = await state.get_data()
    lid = int(data.get("bonus_ledger_id") or 0)
    await state.clear()
    if not lid:
        await cb.answer("Sesi sudah berakhir, buka ulang dari riwayat.", show_alert=True)
        return
    r = db.ambil_bonus_ledger(lid)
    ok, pesan = db.ubah_bonus_ledger(lid, notes="")
    await _render(cb, pesan, kb_back(f"bonus:riwayat:{r['emp_id']}" if r else "admin:karyawan"))


@router.callback_query(F.data.startswith("bonus:hapus:"))
async def cb_bonus_konfirmasi_hapus(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    lid = int(cb.data.split(":")[2])
    r = db.ambil_bonus_ledger(lid)
    if not r:
        await _render(cb, f"Mutasi #{lid} tidak ditemukan.", kb_back("admin:karyawan"))
        return
    if r["entry_type"] != "manual_add":
        await cb.answer("Mutasi otomatis tidak bisa dihapus.", show_alert=True)
        return
    await _render(
        cb,
        f"<b>🗑️ Hapus mutasi bonus #{lid}?</b>\n\n"
        f"Karyawan   : <b>{r['full_name'] or r['emp_id']}</b>\n"
        f"Nominal    : <b>{fmt_rp_tanda(r['amount'])}</b>\n"
        f"Keterangan : {r['notes'] or '(kosong)'}\n\n"
        "Saldo bonus akan dihitung ulang setelah dihapus.",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Ya, hapus", callback_data=f"bonus:hapus_ya:{lid}")],
            [InlineKeyboardButton(text="↩️ Tidak, kembali", callback_data=f"bonus:rw:{lid}")],
        ]),
    )


@router.callback_query(F.data.startswith("bonus:hapus_ya:"))
async def cb_bonus_hapus_ya(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    lid = int(cb.data.split(":")[2])
    r = db.ambil_bonus_ledger(lid)
    eid = (r or {}).get("emp_id") or ""
    ok, pesan = db.hapus_bonus_ledger(lid)
    await _render(cb, pesan, kb_back(f"bonus:riwayat:{eid}" if eid else "admin:karyawan"))


# ---------------- tambah / kurang / set saldo ----------------
def _mode_label(mode: str) -> str:
    return {"tambah": "Tambah Bonus", "kurang": "Kurangi Bonus",
            "set": "Ubah Saldo Langsung"}.get(mode, "Bonus")


@router.callback_query(F.data.startswith("bonus:tambah:") | F.data.startswith("bonus:kurang:")
                       | F.data.startswith("bonus:set:"))
async def cb_bonus_mulai(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    _, mode, emp_id = cb.data.split(":", 2)
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    await state.update_data(bonus_emp=emp_id, bonus_mode=mode)
    await state.set_state(AdminStates.waiting_bonus_nominal)
    r = db.ringkasan_bonus_emp(emp_id)
    if mode == "set":
        teks = (f"<b>{_mode_label(mode)} — {emp['full_name']}</b>\n\n"
                f"Saldo sekarang: <b>{fmt_rp(r['saldo']).lstrip('+')}</b>\n\n"
                "Ketik <b>saldo baru</b> (angka saja):")
    else:
        contoh = "50000" if mode == "tambah" else "10000"
        teks = (f"<b>{_mode_label(mode)} — {emp['full_name']}</b>\n\n"
                f"Saldo sekarang: <b>{fmt_rp(r['saldo']).lstrip('+')}</b>\n\n"
                f"Ketik nominal yang mau di{'tambah' if mode == 'tambah' else 'kurangi'} "
                f"(angka saja, contoh <code>{contoh}</code>):")
    await _render(cb, teks, kb_input(f"admin:emp_bonus:{emp_id}"))


@router.message(AdminStates.waiting_bonus_nominal)
async def msg_bonus_nominal(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    data = await state.get_data()
    emp_id = data.get("bonus_emp")
    mode = data.get("bonus_mode") or "tambah"
    emp = db.get_employee_by_id(emp_id) if emp_id else None
    if not emp:
        await state.clear()
        return
    digits = "".join(ch for ch in (message.text or "") if ch.isdigit())
    if not digits or int(digits) <= 0:
        await message.answer("Nominal tidak valid. Masukkan angka lebih dari 0:",
                             reply_markup=kb_input(f"admin:emp_bonus:{emp_id}"))
        return
    nominal = int(digits)
    if mode == "kurang":
        nominal = -nominal
    await state.update_data(bonus_nominal=nominal)
    await state.set_state(AdminStates.waiting_bonus_note)
    saldo = db.ringkasan_bonus_emp(emp_id)["saldo"]
    if mode == "set":
        hasil = f"Saldo akan menjadi <b>{fmt_rp(int(digits)).lstrip('+')}</b>"
    else:
        hasil = (f"Saldo akan menjadi <b>{fmt_rp(saldo + nominal).lstrip('+')}</b>"
                 if mode == "tambah" else
                 f"Saldo akan menjadi <b>{fmt_rp(max(0, saldo + nominal)).lstrip('+')}</b>")
    await message.answer(
        f"{_mode_label(mode)}: <b>{fmt_rp(abs(nominal))}</b>\n{hasil}\n\n"
        "Ketik <b>keterangan</b> (opsional) atau tekan <b>⏭️ Lewati</b>:",
        reply_markup=_kb_bonus_note(f"admin:emp_bonus:{emp_id}", "bonus:skip_note"),
        parse_mode="HTML")


async def _simpan_bonus(target, state: FSMContext, catatan: str) -> None:
    """Simpan mutasi bonus; bisa dari pesan teks maupun tombol (CallbackQuery)."""
    data = await state.get_data()
    emp_id = data.get("bonus_emp")
    mode = data.get("bonus_mode") or "tambah"
    nominal = int(data.get("bonus_nominal") or 0)
    await state.clear()
    if not emp_id or nominal == 0:
        teks = "Sesi input bonus sudah berakhir, ulangi dari menu karyawan."
        if isinstance(target, CallbackQuery):
            await target.answer(teks, show_alert=True)
        else:
            await target.answer(teks)
        return
    if mode == "set":
        ok, pesan = db.set_bonus_manual(emp_id, nominal, catatan)
    else:
        ok, pesan = db.tambah_bonus_manual(emp_id, nominal, catatan)
    kb = kb_back(f"admin:emp_bonus:{emp_id}")
    if isinstance(target, CallbackQuery):
        await _render(target, pesan, kb)
    else:
        await target.answer(pesan, reply_markup=kb, parse_mode="HTML")


@router.message(AdminStates.waiting_bonus_note)
async def msg_bonus_note(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    isi = (message.text or "").strip()
    if isi.lower() in ("-", "/skip", "skip", "kosong", "."):
        isi = ""
    await _simpan_bonus(message, state, isi)


@router.callback_query(F.data == "bonus:skip_note")
async def cb_bonus_skip_note(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        await state.clear()
        return
    await _simpan_bonus(cb, state, "")


def _rekap_absen_harian(tanggal: str) -> tuple[list, dict]:
    """Absensi satu hari + daftar karyawan aktif yang belum absen."""
    with db.get_conn() as conn:
        hadir = [dict(r) for r in conn.execute(
            """
            SELECT a.emp_id, a.check_in_time, a.bonus_awarded, a.mac_address_used,
                   e.full_name
            FROM attendances a
            LEFT JOIN employees e ON e.emp_id = a.emp_id
            WHERE a.work_date = ?
            ORDER BY a.check_in_time ASC, a.id ASC
            """, (tanggal,)).fetchall()]
        libur = {r["emp_id"] for r in conn.execute(
            "SELECT emp_id FROM leaves WHERE leave_date = ?", (tanggal,)).fetchall()}
    sudah = {r["emp_id"] for r in hadir}
    aktif = [e for e in db.list_employees(include_inactive=False)
             if e["emp_id"] not in sudah]
    return hadir, {"belum": aktif, "libur": libur, "sudah": sudah}


def _teks_hist_absen_all(tanggal: str) -> str:
    hadir, info = _rekap_absen_harian(tanggal)
    total_aktif = len(db.list_employees(include_inactive=False))
    libur_hari_ini = [e for e in db.list_employees(include_inactive=False)
                      if e["emp_id"] in info["libur"]]
    teks = ("<b>🕒 Histori Absen</b>\n"
            f"{GARIS}\n"
            f"Tanggal : <code>{tanggal}</code>\n"
            f"Hadir   : <b>{len(hadir)}</b> dari <b>{total_aktif}</b> karyawan aktif\n"
            f"Libur   : <b>{len(libur_hari_ini)}</b>\n"
            f"Belum   : <b>{len(info['belum'])}</b>\n")
    if hadir:
        teks += "\n<b>Sudah absen</b>\n"
        rules_h = db.get_bonus_rules()
        hadiah = {int(rules_h.get("first_bonus") or 0): "🏆 ",
                  int(rules_h.get("second_bonus") or 0): "🥈 ",
                  int(rules_h.get("third_bonus") or 0): "🥉 "}
        for r in hadir:
            nama = r["full_name"] or r["emp_id"]
            bonus = int(r["bonus_awarded"] or 0)
            # Medali hanya untuk yang benar-benar masuk jendela detik terpagi.
            terpagi = bonus - int(rules_h.get("early_bonus") or 0)
            tanda = hadiah.get(terpagi, "") if terpagi > 0 else ""
            teks += (f"• {tanda}<code>{r['check_in_time'][:8]}</code> "
                     f"<b>{nama}</b> ({r['emp_id']})"
                     + (f" · +{fmt_rp(bonus).lstrip('+')}" if bonus else "")
                     + "\n")
    if info["belum"]:
        teks += "\n<b>Belum absen</b>\n"
        teks += "\n".join(f"• {e['full_name']} ({e['emp_id']})" for e in info["belum"])[:900]
        teks += "\n"
    teks += "\n<i>Data diambil dari absensi hari tersebut.</i>"
    return teks


@router.callback_query(F.data == "admin:hist_absen_all")
async def cb_hist_absen_all(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    today = db.now_wib().strftime("%Y-%m-%d")
    hadir, info = _rekap_absen_harian(today)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Muat Ulang", callback_data="admin:hist_absen_all")],
        [InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home")],
    ])
    await _render(cb, _teks_hist_absen_all(today), kb)


@router.callback_query(F.data.startswith("admin:hist_absen:"))
async def cb_hist_absen(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT work_date, check_in_time, bonus_awarded, mac_address_used
            FROM attendances WHERE emp_id = ? ORDER BY work_date DESC LIMIT 20
            """,
            (emp_id,),
        ).fetchall()
    lines = [f"<b>Histori Absen — <code>{emp_id}</code></b>\n"]
    for r in rows:
        lines.append(f"• <code>{r['work_date']}</code> {r['check_in_time'][:5]} | Bonus: {fmt_rp(r['bonus_awarded'])}\n  <i>{r['mac_address_used']}</i>")
    if not rows:
        lines.append("Belum ada data absensi.")
    await _render(cb, "\n".join(lines), kb_back(f"admin:emp:{emp_id}"))


@router.callback_query(F.data.startswith("admin:hist_libur:"))
async def cb_hist_libur(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT leave_date, leave_type FROM leaves WHERE emp_id = ? ORDER BY leave_date DESC LIMIT 20",
            (emp_id,),
        ).fetchall()
    lines = [f"<b>Histori Libur — <code>{emp_id}</code></b>\n"]
    lines.extend(f"• <code>{r['leave_date']}</code> ({r['leave_type']})" for r in rows) if rows else lines.append("Belum ada data libur.")
    await _render(cb, "\n".join(lines), kb_back(f"admin:emp:{emp_id}"))


@router.callback_query(F.data.startswith("admin:hist_gaji:"))
async def cb_hist_gaji(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    rows = db.riwayat_gaji(emp_id, 20)
    lines = [f"<b>Histori Gaji — <code>{emp_id}</code></b>\n"]
    for r in rows:
        status = {"accepted": "✅ LUNAS", "pending": "⏳ Menunggu",
                  "draft": "📝 Draft"}.get(r.get("accept_status"), "—")
        lines.append(
            f"• <b>{r['period_label']}</b> [{status}]\n"
            f"  Pokok: {fmt_rp(r['base_salary'])} | Bonus: {fmt_rp(r['total_bonus'])} | Kasbon: {fmt_rp(r['total_kasbon'])}\n"
            f"  <b>Bersih: {fmt_rp(r['net_salary'])}</b>"
        )
    if not rows:
        lines.append("Belum ada riwayat gaji.")
    await _render(cb, "\n".join(lines), kb_back(f"admin:emp:{emp_id}"))


# ---------------- PERINGKAT (GerCep akumulasi + Bonus) ----------------
SESI_RANK: dict[int, dict] = {}

# ---------------- PERINGKAT BONUS (dinamis + statis per bulan) ----------------
BULAN_RANK = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
              "Agustus", "September", "Oktober", "November", "Desember")


def _bulan_rank(cb) -> str:
    """Bulan aktif untuk peringkat bonus statis ('YYYY-MM'); default bulan ini."""
    s = _sesi_rank(cb)
    if not s.get("bulan"):
        s["bulan"] = db.now_wib().strftime("%Y-%m")
    return s["bulan"]


def _geser_bulan_rank(bulan: str, langkah: int) -> str:
    """Geser 'YYYY-MM'; tidak boleh maju melewati bulan berjalan."""
    try:
        th, bl = (int(x) for x in bulan.split("-")[:2])
    except ValueError:
        hari = db.now_wib().date()
        th, bl = hari.year, hari.month
    total = th * 12 + (bl - 1) + langkah
    baru = f"{total // 12:04d}-{total % 12 + 1:02d}"
    if baru > db.now_wib().strftime("%Y-%m"):
        baru = db.now_wib().strftime("%Y-%m")
    return baru


def _label_bulan_rank(bulan: str) -> str:
    try:
        th, bl = (int(x) for x in bulan.split("-")[:2])
        return f"{BULAN_RANK[bl - 1]} {th}"
    except (ValueError, IndexError):
        return bulan


# Jenis entri ledger: early_arrival = bonus OnTime (datang pagi),
# first_arrival = bonus GerCep (urutan terpagi).
JENIS_BONUS = {"ontime": "early_arrival", "gercep": "first_arrival"}
LABEL_BONUS = {"ontime": "Absen OnTime", "gercep": "Absen GerCep"}
MEDALI = {1: "🥇", 2: "🥈", 3: "🥉"}


def _tabel_bonus(rows: list, kosong: str = "belum ada data") -> str:
    """Tabel kecil 2 kolom (nama · nominal) untuk satu jenis bonus."""
    if not rows:
        return f"<i>{kosong}</i>"
    baris = []
    for i, r in enumerate(rows[:10], start=1):
        baris.append(f"{MEDALI.get(i, str(i) + '.')} {r['full_name']}"
                     f" — {fmt_rp(r['metric'])}")
    return "\n".join(baris)


def bonus_per_jenis(bulan: str) -> dict:
    """Bonus per karyawan untuk SATU bulan, dipisah OnTime & GerCep."""
    import calendar as _cal
    try:
        th, bl = (int(x) for x in bulan.split("-")[:2])
        akhir = f"{bulan}-{_cal.monthrange(th, bl)[1]:02d}"
    except ValueError:
        akhir = f"{bulan}-31"
    hasil = {"ontime": [], "gercep": [], "periode": (f"{bulan}-01", akhir)}
    with db.get_conn() as conn:
        for kunci, entry in JENIS_BONUS.items():
            rows = conn.execute(
                """SELECT e.full_name, COALESCE(SUM(b.amount),0) AS metric
                   FROM bonus_ledger b JOIN employees e ON e.emp_id = b.emp_id
                   WHERE b.entry_type = ? AND b.amount > 0
                     AND substr(b.ref_date,1,10) BETWEEN ? AND ?
                   GROUP BY e.emp_id, e.full_name
                   HAVING metric > 0
                   ORDER BY metric DESC, e.full_name ASC""",
                (entry, hasil["periode"][0], hasil["periode"][1])).fetchall()
            hasil[kunci] = [dict(r) for r in rows]
    return hasil


def bonus_berjalan_per_jenis() -> dict:
    """Bonus DINAMIS (saldo berjalan) dipisah OnTime, GerCep, dan manual.

    Sumber kebenaran adalah `employees.bonus_balance` (sudah konsisten dengan
    SUM(bonus_ledger.amount)). Rincian per jenis hanya dihitung dari entri
    positif yang BELUM masuk slip gaji mana pun (`payroll_id IS NULL`), karena
    entri yang sudah ditandai payroll_id sudah dibayar lewat gajian. Entri
    dibatasi ke rentang kerja periode berjalan karyawan; bila rentang tidak
    tersedia, seluruh entri `payroll_id IS NULL` dipakai. Sisanya adalah bonus
    manual/penyesuaian.

    Dua query untuk semua karyawan (tanpa N+1).
    """
    hasil = {"ontime": [], "gercep": [], "manual": [], "total": [], "nol": []}
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT e.emp_id, e.full_name, e.salary_type, e.salary_schedule,
                      COALESCE(e.bonus_balance,0) AS saldo,
                      (SELECT COUNT(*) FROM bonus_ledger b2
                        WHERE b2.emp_id = e.emp_id) AS n_ledger
               FROM employees e
               WHERE e.is_active = 1 AND e.role = 'karyawan'
                 AND COALESCE(e.bonus_balance,0) >= 0
               ORDER BY e.emp_id""").fetchall()
        entri = conn.execute(
            """SELECT emp_id, entry_type, amount, ref_date
               FROM bonus_ledger
               WHERE payroll_id IS NULL AND amount > 0
                 AND entry_type IN ('early_arrival','first_arrival')""").fetchall()
    per_emp = {}
    for b in entri:
        per_emp.setdefault(b["emp_id"], []).append(b)
    for r in rows:
        saldo = int(r["saldo"] or 0)
        punya_ledger = int(r["n_ledger"] or 0) > 0
        # Tampilkan hanya yang bersaldo positif atau pernah punya entri ledger.
        # Karyawan aktif bersaldo 0 tanpa ledger sama sekali tetap disembunyikan.
        if not (saldo > 0 or punya_ledger):
            continue
        emp = {"salary_type": r["salary_type"],
               "salary_schedule": r["salary_schedule"]}
        per = db.periode_gaji(emp)
        mulai, selesai = db.rentang_kerja(per)
        ontime = gercep = 0
        for b in per_emp.get(r["emp_id"], []):
            if mulai and selesai:
                tgl = str(b["ref_date"])[:10]
                if not (mulai <= tgl <= selesai):
                    continue
            if b["entry_type"] == "early_arrival":
                ontime += int(b["amount"] or 0)
            elif b["entry_type"] == "first_arrival":
                gercep += int(b["amount"] or 0)
        # Sisa = bonus manual/penyesuaian. Bisa negatif bila ada koreksi
        # pengurangan; tetap disertakan agar total rincian = saldo.
        manual = saldo - (ontime + gercep)
        dasar = {"emp_id": r["emp_id"], "full_name": r["full_name"]}
        if ontime > 0:
            hasil["ontime"].append(dict(dasar, metric=ontime))
        if gercep > 0:
            hasil["gercep"].append(dict(dasar, metric=gercep))
        if manual != 0:
            hasil["manual"].append(dict(dasar, metric=manual))
        hasil["total"].append(dict(dasar, metric=saldo))
        if saldo == 0:
            hasil["nol"].append(dict(dasar, metric=0))
    for kunci in ("ontime", "gercep", "manual", "total"):
        hasil[kunci].sort(key=lambda x: (-x["metric"], x["full_name"]))
    hasil["nol"].sort(key=lambda x: x["full_name"])
    return hasil


def bonus_per_bulan(bulan: str) -> list:
    """Total bonus diperoleh tiap karyawan pada satu bulan (dari bonus_ledger).

    Hanya entri positif (bonus yang benar-benar diperoleh); reset gajian dan
    penyesuaian negatif tidak dihitung sebagai "bonus terbanyak".
    """
    mulai = f"{bulan}-01"
    import calendar as _cal
    try:
        th, bl = (int(x) for x in bulan.split("-")[:2])
        akhir = f"{bulan}-{_cal.monthrange(th, bl)[1]:02d}"
    except ValueError:
        akhir = f"{bulan}-31"
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT e.emp_id, e.full_name, COALESCE(SUM(b.amount),0) AS metric
               FROM bonus_ledger b
               JOIN employees e ON e.emp_id = b.emp_id
               WHERE b.amount > 0 AND b.entry_type <> 'payroll_reset'
                 AND substr(b.ref_date,1,10) BETWEEN ? AND ?
               GROUP BY e.emp_id, e.full_name
               HAVING metric > 0
               ORDER BY metric DESC, e.full_name ASC""",
            (mulai, akhir)).fetchall()
        return [dict(r) for r in rows]


def bonus_per_jenis_rentang(mulai: str, selesai: str) -> dict:
    """Total bonus diperoleh tiap karyawan dalam rentang tanggal, per jenis.

    Hanya entri positif (bonus yang benar-benar diperoleh); reset gajian dan
    penyesuaian negatif tidak dihitung. Pola sama dengan `bonus_per_bulan`,
    dipisah OnTime & GerCep lewat `JENIS_BONUS`.
    """
    hasil = {"ontime": [], "gercep": []}
    with db.get_conn() as conn:
        for kunci, entry in JENIS_BONUS.items():
            rows = conn.execute(
                """SELECT e.emp_id, e.full_name, COALESCE(SUM(b.amount),0) AS metric
                   FROM bonus_ledger b
                   JOIN employees e ON e.emp_id = b.emp_id
                   WHERE b.entry_type = ? AND b.amount > 0
                     AND b.entry_type <> 'payroll_reset'
                     AND substr(b.ref_date,1,10) BETWEEN ? AND ?
                   GROUP BY e.emp_id, e.full_name
                   HAVING metric > 0
                   ORDER BY metric DESC, e.full_name ASC""",
                (entry, mulai, selesai)).fetchall()
            hasil[kunci] = [dict(r) for r in rows]
    return hasil


def _teks_rank_bonus_statis(bulan: str) -> str:
    """Bonus SATU bulan: satu baris per karyawan (Nama · OnTime · GerCep)."""
    d = bonus_per_jenis(bulan)
    ontime = {r["full_name"]: r["metric"] for r in d["ontime"]}
    gercep = {r["full_name"]: r["metric"] for r in d["gercep"]}
    gabung = {
        nama: (nama, ontime.get(nama, 0), gercep.get(nama, 0))
        for nama in set(ontime) | set(gercep)
    }
    urut = sorted(gabung.values(), key=lambda x: (-(x[1] + x[2]), x[0]))
    baris = [
        f"<b>🎁 Bonus Bulanan · {_label_bulan_rank(bulan)}</b>",
        GARIS,
        "<i>Nama · OnTime · GerCep</i>",
        "",
    ]
    if not urut:
        baris.append("<i>Belum ada bonus pada bulan ini.</i>")
    for idx, (nama, ot, gc) in enumerate(urut[:15], start=1):
        baris.append(f"{MEDALI.get(idx, f'{idx}.')} <b>{nama}</b> — "
                     f"{fmt_rp(ot)} · {fmt_rp(gc)}")
    tot_ot = sum(ontime.values())
    tot_gc = sum(gercep.values())
    if urut:
        baris += ["", f"Total OnTime: <b>{fmt_rp(tot_ot)}</b> · "
                      f"GerCep: <b>{fmt_rp(tot_gc)}</b>"]
    baris += ["", "<i>Bonus yang diperoleh pada bulan tersebut — "
                  "tidak terpengaruh sudah/belum diambil gajian.</i>"]
    return "\n".join(baris)


def _kb_rank_bonus_statis(bulan: str) -> InlineKeyboardMarkup:
    kini = db.now_wib().strftime("%Y-%m")
    kiri = _geser_bulan_rank(bulan, -1)
    kanan = _geser_bulan_rank(bulan, +1)
    navigasi = [
        InlineKeyboardButton(text="◀", callback_data=f"rank:bm:{kiri}"),
        InlineKeyboardButton(text=_label_bulan_rank(bulan), callback_data="rank:bm:noop"),
        InlineKeyboardButton(text="▶" if bulan != kini else "🔒",
                             callback_data=(f"rank:bm:{kanan}" if bulan != kini
                                            else "rank:bm:noop")),
    ]
    return InlineKeyboardMarkup(inline_keyboard=[
        navigasi,
        [
            InlineKeyboardButton(text="🎁 Bonus Berjalan", callback_data="rank:bonus"),
            InlineKeyboardButton(text="▸ Bulan", callback_data=f"rank:bm:{bulan}"),
            InlineKeyboardButton(text="📊 Rentang", callback_data="rank:brg"),
        ],
        [
            InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:ranking"),
            InlineKeyboardButton(text="🏠 Menu Utama", callback_data="back:home"),
        ],
    ])


@router.callback_query(F.data.startswith("rank:bm:"))
async def cb_rank_bonus_bulan(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    nilai = cb.data.split(":")[2]
    if nilai == "noop":
        await cb.answer()
        return
    s = _sesi_rank(cb)
    s["bulan"] = nilai
    await _render(cb, _teks_rank_bonus_statis(nilai), _kb_rank_bonus_statis(nilai))


# ---------------- PERINGKAT BONUS: menu, berjalan, rentang ----------------

def _teks_rank_bonus_menu() -> str:
    """Daftar bonus berjalan per karyawan: Nama · OnTime · GerCep."""
    d = bonus_berjalan_per_jenis()
    ontime = {r["emp_id"]: r["metric"] for r in d["ontime"]}
    gercep = {r["emp_id"]: r["metric"] for r in d["gercep"]}
    baris = ["<b>🎁 Bonus Berjalan</b>", GARIS,
             "<i>Nama · OnTime · GerCep</i>", ""]
    if not d["total"]:
        baris.append("<i>Belum ada bonus berjalan.</i>")
    for idx, r in enumerate(d["total"][:15], start=1):
        eid = r["emp_id"]
        medali = MEDALI.get(idx, f"{idx}.")
        baris.append(
            f"{medali} <b>{r['full_name']}</b> — "
            f"{fmt_rp(ontime.get(eid, 0))} · {fmt_rp(gercep.get(eid, 0))}")
    total = sum(r["metric"] for r in d["total"])
    if d["total"]:
        baris += ["", f"Total bonus berjalan: <b>{fmt_rp(total)}</b>"]
    baris += ["", "<i>Saldo bonus berjalan — berkurang saat gajian diambil.</i>"]
    return "\n".join(baris)


def _kb_rank_bonus_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="▸ Bonus Berjalan", callback_data="rank:bonus"),
            InlineKeyboardButton(text="📅 Bulan",
                                 callback_data=f"rank:bm:{db.now_wib().strftime('%Y-%m')}"),
            InlineKeyboardButton(text="📊 Rentang", callback_data="rank:brg"),
        ],
        [
            InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:ranking"),
            InlineKeyboardButton(text="🏠 Menu Utama", callback_data="back:home"),
        ],
    ])


@router.callback_query(F.data == "rank:bonus")
async def cb_rank_bonus_menu(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await _render(cb, _teks_rank_bonus_menu(), _kb_rank_bonus_menu())


def _teks_rank_bonus_berjalan() -> str:
    d = bonus_berjalan_per_jenis()
    baris = [
        "<b>🏅 Ranking Bonus Berjalan</b>",
        GARIS,
        f"<b>1️⃣ {LABEL_BONUS['ontime']}</b>", _tabel_bonus(d["ontime"]),
        "",
        f"<b>2️⃣ {LABEL_BONUS['gercep']}</b>", _tabel_bonus(d["gercep"]),
    ]
    if d["manual"]:
        baris += [
            "",
            "<b>3️⃣ Bonus lain / manual</b>", _tabel_bonus(d["manual"]),
        ]
    if d["nol"]:
        nol_baris = [f"• {r['full_name']} — {fmt_rp(r['metric'])}" for r in d["nol"]]
        baris += [
            "",
            "<b>Saldo 0 (sudah diambil)</b>", "\n".join(nol_baris),
        ]
    total = sum(r["metric"] for r in d["total"])
    if d["total"]:
        baris += ["", f"Total bonus berjalan: {fmt_rp(total)}"]
    baris += ["", "<i>Saldo bonus berjalan — berkurang saat gajian diambil.</i>"]
    return "\n".join(baris)


def _kb_rank_bonus_berjalan() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="↩️ Bonus Berjalan", callback_data="rank:bonus"),
            InlineKeyboardButton(text="↩️ Menu Absen", callback_data="back:home"),
        ],
    ])


@router.callback_query(F.data == "rank:bnow")
async def cb_rank_bonus_berjalan(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await _render(cb, _teks_rank_bonus_berjalan(), _kb_rank_bonus_berjalan())


def _teks_rank_bonus_rentang(mulai: str, selesai: str) -> str:
    d = bonus_per_jenis_rentang(mulai, selesai)
    return "\n".join([
        "<b>🏅 Ranking Bonus · Rentang Custom</b>",
        GARIS,
        f"<code>{_label_tgl(mulai)}</code> s/d <code>{_label_tgl(selesai)}</code>",
        "",
        f"<b>1️⃣ {LABEL_BONUS['ontime']}</b>", _tabel_bonus(d["ontime"]),
        "",
        f"<b>2️⃣ {LABEL_BONUS['gercep']}</b>", _tabel_bonus(d["gercep"]),
    ])


def _kb_rank_bonus_rentang() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Ubah Rentang", callback_data="rank:brg")],
        [
            InlineKeyboardButton(text="🎁 Bonus Berjalan", callback_data="rank:bonus"),
            InlineKeyboardButton(text="📅 Bulan",
                                 callback_data=f"rank:bm:{db.now_wib().strftime('%Y-%m')}"),
        ],
        [
            InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:ranking"),
            InlineKeyboardButton(text="🏠 Menu Utama", callback_data="back:home"),
        ],
    ])


def _teks_minta_rank_bonus_mulai() -> str:
    return (
        f"<b>📊 Rentang Bonus</b>\n"
        f"{GARIS}\n"
        "Ketik <b>tanggal mulai</b> dengan format <b>8 digit</b>\n"
        "<code>ttblththth</code> — tgl(2) bulan(2) tahun(4)\n"
        "Contoh 1 Oktober 2026: <code>01102026</code>"
    )


def _teks_minta_rank_bonus_selesai(mulai: str) -> str:
    return (
        f"Mulai: <code>{_label_tgl(mulai)}</code>\n"
        "Sekarang ketik <b>tanggal akhir</b> (8 digit):\n"
        "<code>ttblththth</code> — contoh <code>10102026</code>"
    )


@router.callback_query(F.data == "rank:brg")
async def cb_rank_bonus_rentang(cb: CallbackQuery, state: FSMContext) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await state.clear()
    await state.set_state(AdminStates.rank_bonus_rentang_mulai)
    await _render(cb, _teks_minta_rank_bonus_mulai(), kb_input("admin:ranking"))


@router.message(AdminStates.rank_bonus_rentang_mulai)
async def st_rank_bonus_rentang_mulai(msg: Message, state: FSMContext) -> None:
    emp = await _get_emp_or_notify(msg)
    if not emp:
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer(
            "Format tanggal salah. Ketik 8 digit, contoh "
            "<code>01102026</code> (1 Oktober 2026).",
            parse_mode="HTML", reply_markup=kb_input("admin:ranking"))
        return
    await state.update_data(bonus_mulai=tgl)
    await state.set_state(AdminStates.rank_bonus_rentang_selesai)
    await msg.answer(_teks_minta_rank_bonus_selesai(tgl), parse_mode="HTML",
                     reply_markup=kb_input("admin:ranking"))


@router.message(AdminStates.rank_bonus_rentang_selesai)
async def st_rank_bonus_rentang_selesai(msg: Message, state: FSMContext) -> None:
    emp = await _get_emp_or_notify(msg)
    if not emp:
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer(
            "Format tanggal salah. Ketik 8 digit, contoh "
            "<code>10102026</code> (10 Oktober 2026).",
            parse_mode="HTML", reply_markup=kb_input("admin:ranking"))
        return
    data = await state.get_data()
    mulai = data.get("bonus_mulai")
    if not mulai:
        await state.set_state(AdminStates.rank_bonus_rentang_mulai)
        await msg.answer(_teks_minta_rank_bonus_mulai(), parse_mode="HTML",
                         reply_markup=kb_input("admin:ranking"))
        return
    if mulai > tgl:
        await msg.answer(
            f"Tanggal akhir tidak boleh sebelum tanggal mulai "
            f"(<code>{_label_tgl(mulai)}</code>). Ketik ulang tanggal akhir:",
            parse_mode="HTML", reply_markup=kb_input("admin:ranking"))
        return
    hari_ini = db.now_wib().strftime("%Y-%m-%d")
    if tgl > hari_ini:
        await msg.answer(
            f"Tanggal akhir tidak boleh melewati hari ini "
            f"(<code>{_label_tgl(hari_ini)}</code>). Ketik ulang tanggal akhir:",
            parse_mode="HTML", reply_markup=kb_input("admin:ranking"))
        return
    a = datetime.strptime(mulai, "%Y-%m-%d").date()
    b = datetime.strptime(tgl, "%Y-%m-%d").date()
    if (b - a).days + 1 > 366:
        await msg.answer(
            "Rentang terlalu panjang (maksimal 366 hari). "
            "Ketik ulang tanggal akhir:",
            reply_markup=kb_input("admin:ranking"))
        return
    await state.clear()
    await msg.answer(
        _teks_rank_bonus_rentang(mulai, tgl),
        parse_mode="HTML", reply_markup=_kb_rank_bonus_rentang())


PERIODE_RANK: list[tuple[str, str, str]] = [
    ("7", "1 Minggu", "minggu ini"),
    ("30", "1 Bulan", "bulan ini"),
]


def _sesi_rank(cb) -> dict:
    uid = cb.from_user.id if cb.from_user else 0
    return SESI_RANK.setdefault(uid, {"periode": "7"})


def _rentang_rank(hari: str) -> tuple[str, str]:
    from datetime import timedelta as _td
    n = max(1, int(hari))
    selesai = db.now_wib().date()
    mulai = selesai - _td(days=n - 1)
    return mulai.isoformat(), selesai.isoformat()


def _teks_rank_awal(s: dict) -> str:
    mulai, selesai = _rentang_rank(s["periode"])
    rows = db.get_gercep_akumulasi(mulai, selesai)
    label = dict((k, lbl) for k, lbl, _ in PERIODE_RANK).get(s["periode"], "1 Minggu")
    total = sum(r["metric"] for r in rows)
    baris = []
    for idx, r in enumerate(rows, start=1):
        baris.append(f"{idx}. <b>{r['full_name']}</b> — {r['metric']} kali")
    if not baris:
        baris.append("<i>Belum ada karyawan aktif.</i>")
    return (
        f"<b>🥇 Datang Paling Awal</b>\n"
        f"{GARIS}\n"
        f"Akumulasi GerCep · <b>{label}</b>\n"
        f"<code>{mulai}</code> s/d <code>{selesai}</code>\n\n"
        + "\n".join(baris)
        + f"\n\n<i>Total GerCep periode ini: {total} kali.\n"
        "GerCep = 3 urutan terpagi yang absen sebelum jam cutoff.</i>"
    )


def _kb_rank_awal(s: dict) -> InlineKeyboardMarkup:
    tombol = [
        InlineKeyboardButton(
            text=("▸ " if k == s["periode"] else "") + lbl,
            callback_data=f"rank:p:{k}")
        for k, lbl, _ in PERIODE_RANK
    ]
    return InlineKeyboardMarkup(inline_keyboard=[
        tombol,
        [InlineKeyboardButton(text="↩️ Peringkat", callback_data="admin:ranking")],
    ])


# ---------------- PERINGKAT: per-juara + histori tanggal ----------------
SESI_RANK: dict[int, dict] = {}


def _sesi_rank(cb) -> dict:
    uid = cb.from_user.id if cb.from_user else 0
    return SESI_RANK.setdefault(uid, {"tanggal": ""})


def _tgl_rank(cb) -> str:
    """Tanggal aktif untuk tampilan per-juara; default hari ini."""
    s = _sesi_rank(cb)
    if not s.get("tanggal"):
        s["tanggal"] = db.now_wib().strftime("%Y-%m-%d")
    return s["tanggal"]


def _geser_tanggal(tanggal: str, langkah: int) -> str:
    from datetime import timedelta as _td
    try:
        awal = datetime.strptime(tanggal, "%Y-%m-%d").date()
    except ValueError:
        awal = db.now_wib().date()
    baru = awal + _td(days=langkah)
    hari_ini = db.now_wib().date()
    if baru > hari_ini:
        baru = hari_ini
    return baru.isoformat()


def _hari_rank(tanggal: str) -> str:
    _HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
    try:
        d = datetime.strptime(tanggal, "%Y-%m-%d").date()
    except ValueError:
        return ""
    kemarin = db.now_wib().date() - timedelta(days=1)
    if d == db.now_wib().date():
        ket = "hari ini"
    elif d == kemarin:
        ket = "kemarin"
    else:
        ket = "hari lalu"
    return f"{_HARI[d.weekday()]}, {tanggal} ({ket})"


def _teks_rank_tanggal(tanggal: str) -> str:
    info = db.urutan_per_tanggal(tanggal)
    medali = {1: "🥇", 2: "🥈", 3: "🥉"}
    baris = [
        "<b>🥇 Urutan Absen</b>", GARIS,
        f"<code>{_hari_rank(tanggal)}</code>",
        f"Hadir <b>{info['jml_hadir']}</b>/{info['jml_total']}"
        f" · libur <b>{info.get('jml_libur', 0)}</b>"
        f" · sebelum {info['cutoff'][:5]}: {info['jml_early']} orang",
        "",
    ]

    if info["jml_total"] == 0:
        baris.append("<i>Belum ada karyawan aktif.</i>")
        return "\n".join(baris)

    if info["ahadir"]:
        for idx, r in enumerate(info["ahadir"], start=1):
            tanda = medali.get(r["posisi"], "")
            tag = f" {tanda}" if tanda else ""
            baris.append(f"{idx}. <b>{r['full_name']}</b> — "
                         f"<code>{r['check_in_time'][:5]}</code>{tag}")
    else:
        baris.append("<i>Belum ada yang absen pada tanggal ini.</i>")

    if info["belum"]:
        baris.append("")
        baris.append(f"<b>Belum absen ({info['jml_belum']})</b>")
        for r in info["belum"]:
            baris.append(f"• {r['full_name']}")

    if info.get("libur"):
        baris.append("")
        baris.append(f"<b>Libur ({info['jml_libur']})</b>")
        for r in info["libur"]:
            baris.append(f"• {r['full_name']} : libur")

    baris.append("")
    baris.append("<i>🥇🥈🥉 = juara GerCep (absen sebelum cutoff). "
                 "Hanya juara " + str(info["batas"]) + " teratas yang dapat bonus.</i>")
    return "\n".join(baris)


def _kb_rank_tanggal(tanggal: str) -> InlineKeyboardMarkup:
    hari_ini = db.now_wib().strftime("%Y-%m-%d")
    kiri = _geser_tanggal(tanggal, -1)
    kanan = _geser_tanggal(tanggal, +1)
    tombol = [
        InlineKeyboardButton(text="◀", callback_data=f"rank:t:{kiri}"),
        InlineKeyboardButton(text=f"{tanggal}", callback_data="rank:t:noop"),
        InlineKeyboardButton(text="▶" if tanggal != hari_ini else "🔒",
                             callback_data=(f"rank:t:{kanan}" if tanggal != hari_ini
                                            else "rank:t:noop")),
    ]
    return InlineKeyboardMarkup(inline_keyboard=[
        tombol,
        [InlineKeyboardButton(text="📊 Rentang", callback_data="rank:rg"),
         InlineKeyboardButton(text="📊 1 Bulan", callback_data=f"rank:bl:{tanggal[:7]}")],
        [InlineKeyboardButton(text="↩️ Peringkat", callback_data="admin:ranking")],
    ])


def _teks_rank_akumulasi_rentang(mulai: str, selesai: str, judul: str) -> str:
    """Isi tampilan akumulasi GerCep untuk sembarang rentang tanggal."""
    data = db.gercep_akumulasi_per_juara(mulai, selesai)
    baris = [f"<b>🥇 Akumulasi GerCep · {judul}</b>", GARIS,
             f"<code>{mulai}</code> s/d <code>{selesai}</code>",
             f"{data['jml_hari']} hari ada absen", ""]
    if not data["per_juara"]:
        baris.append("<i>Tidak ada juara yang diatur.</i>")
    for posisi in sorted(data["per_juara"]):
        label = data["label"].get(posisi, f"Juara {posisi}")
        daftar = [r for r in data["per_juara"][posisi] if r["metric"] > 0]
        baris.append(f"<b>{label}</b>")
        if daftar:
            for r in daftar:
                baris.append(f"  • {r['full_name']} ({r['metric']}x)")
        else:
            baris.append("  <i>belum ada</i>")
        baris.append("")
    baris.append("<i>Dihitung dari jam absen sebelum cutoff. "
                 "Satu orang bisa menang di beberapa hari.</i>")
    return "\n".join(baris)


def _teks_rank_akumulasi(s: dict) -> str:
    mulai, selesai = _rentang_rank(s["periode"])
    label_periode = dict((k, lbl) for k, lbl, _ in PERIODE_RANK).get(s["periode"], "1 Minggu")
    return _teks_rank_akumulasi_rentang(mulai, selesai, label_periode)


def _teks_rank_bulan(bulan: str) -> str:
    """Akumulasi GerCep satu bulan kalender ('YYYY-MM')."""
    mulai, selesai = _rentang_bulan(bulan)
    return _teks_rank_akumulasi_rentang(mulai, selesai, _label_bulan_rank(bulan))


def _kb_rank_akumulasi(s: dict) -> InlineKeyboardMarkup:
    tombol = [
        InlineKeyboardButton(
            text=("▸ " if k == s["periode"] else "") + lbl,
            callback_data=f"rank:p:{k}")
        for k, lbl, _ in PERIODE_RANK
    ]
    return InlineKeyboardMarkup(inline_keyboard=[
        tombol,
        [InlineKeyboardButton(text="📅 Per Tanggal", callback_data="rank:earliest")],
        [InlineKeyboardButton(text="↩️ Peringkat", callback_data="admin:ranking")],
    ])


PERIODE_RANK: list[tuple[str, str, str]] = [
    ("7", "1 Minggu", "minggu ini"),
    ("30", "1 Bulan", "bulan ini"),
]


def _rentang_rank(hari: str) -> tuple[str, str]:
    from datetime import timedelta as _td
    n = max(1, int(hari))
    selesai = db.now_wib().date()
    mulai = selesai - _td(days=n - 1)
    return mulai.isoformat(), selesai.isoformat()


@router.callback_query(F.data == "admin:ranking")
async def cb_admin_ranking(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    is_admin = emp.get("role") == "admin"
    rows = [
        [InlineKeyboardButton(text="🥇 Datang Paling Awal", callback_data="rank:earliest")],
        [InlineKeyboardButton(text="🎁 Bonus Terbanyak", callback_data="rank:bonus")],
        [InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:home" if is_admin else "back:home")],
    ]
    await _render(cb, "<b>🏆 Peringkat Karyawan</b>\n\nPilih kategori peringkat:",
                  InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("rank:p:"))
async def cb_rank_periode(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    s = _sesi_rank(cb)
    s["periode"] = cb.data.split(":")[2]
    await _render(cb, _teks_rank_akumulasi(s), _kb_rank_akumulasi(s))


@router.callback_query(F.data.startswith("rank:t:"))
async def cb_rank_tanggal(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    bagian = cb.data.split(":")
    nilai = bagian[2] if len(bagian) > 2 else "noop"
    if nilai == "noop":
        await cb.answer()
        return
    s = _sesi_rank(cb)
    s["tanggal"] = nilai
    await _render(cb, _teks_rank_tanggal(nilai), _kb_rank_tanggal(nilai))


def _kb_rank_bulan(bulan: str) -> InlineKeyboardMarkup:
    """Navigasi bulan akumulasi GerCep; panah kanan terkunci di bulan berjalan."""
    kini = db.now_wib().strftime("%Y-%m")
    kiri = _geser_bulan_rank(bulan, -1)
    kanan = _geser_bulan_rank(bulan, +1)
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="◀", callback_data=f"rank:bl:{kiri}"),
            InlineKeyboardButton(text=_label_bulan_rank(bulan),
                                 callback_data="rank:bl:noop"),
            InlineKeyboardButton(text="▶" if bulan != kini else "🔒",
                                 callback_data=(f"rank:bl:{kanan}" if bulan != kini
                                                else "rank:bl:noop")),
        ],
        [InlineKeyboardButton(text="📅 Per Tanggal", callback_data="rank:earliest")],
        [InlineKeyboardButton(text="↩️ Peringkat", callback_data="admin:ranking")],
    ])


def _kb_rank_rentang() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Ubah Rentang", callback_data="rank:rg")],
        [InlineKeyboardButton(text="📅 Per Tanggal", callback_data="rank:earliest")],
        [InlineKeyboardButton(text="↩️ Peringkat", callback_data="admin:ranking")],
    ])


def _teks_minta_rank_mulai() -> str:
    return (
        f"<b>📊 Rentang GerCep</b>\n"
        f"{GARIS}\n"
        "Ketik <b>tanggal mulai</b> dengan format <b>8 digit</b>\n"
        "<code>ttblththth</code> — tgl(2) bulan(2) tahun(4)\n"
        "Contoh 1 Oktober 2026: <code>01102026</code>"
    )


def _teks_minta_rank_selesai(mulai: str) -> str:
    return (
        f"Mulai: <code>{_label_tgl(mulai)}</code>\n"
        "Sekarang ketik <b>tanggal akhir</b> (8 digit):\n"
        "<code>ttblththth</code> — contoh <code>10102026</code>"
    )


@router.callback_query(F.data == "rank:rg")
async def cb_rank_rentang(cb: CallbackQuery, state: FSMContext) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await state.clear()
    await state.set_state(AdminStates.rank_rentang_mulai)
    await _render(cb, _teks_minta_rank_mulai(), kb_input("admin:ranking"))


@router.message(AdminStates.rank_rentang_mulai)
async def st_rank_rentang_mulai(msg: Message, state: FSMContext) -> None:
    emp = await _get_emp_or_notify(msg)
    if not emp:
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer(
            "Format tanggal salah. Ketik 8 digit, contoh "
            "<code>01102026</code> (1 Oktober 2026).",
            parse_mode="HTML", reply_markup=kb_input("admin:ranking"))
        return
    await state.update_data(rank_mulai=tgl)
    await state.set_state(AdminStates.rank_rentang_selesai)
    await msg.answer(_teks_minta_rank_selesai(tgl), parse_mode="HTML",
                     reply_markup=kb_input("admin:ranking"))


@router.message(AdminStates.rank_rentang_selesai)
async def st_rank_rentang_selesai(msg: Message, state: FSMContext) -> None:
    emp = await _get_emp_or_notify(msg)
    if not emp:
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer(
            "Format tanggal salah. Ketik 8 digit, contoh "
            "<code>10102026</code> (10 Oktober 2026).",
            parse_mode="HTML", reply_markup=kb_input("admin:ranking"))
        return
    data = await state.get_data()
    mulai = data.get("rank_mulai")
    if not mulai:
        await state.set_state(AdminStates.rank_rentang_mulai)
        await msg.answer(_teks_minta_rank_mulai(), parse_mode="HTML",
                         reply_markup=kb_input("admin:ranking"))
        return
    if mulai > tgl:
        await msg.answer(
            f"Tanggal akhir tidak boleh sebelum tanggal mulai "
            f"(<code>{_label_tgl(mulai)}</code>). Ketik ulang tanggal akhir:",
            parse_mode="HTML", reply_markup=kb_input("admin:ranking"))
        return
    hari_ini = db.now_wib().strftime("%Y-%m-%d")
    if tgl > hari_ini:
        await msg.answer(
            f"Tanggal akhir tidak boleh melewati hari ini "
            f"(<code>{_label_tgl(hari_ini)}</code>). Ketik ulang tanggal akhir:",
            parse_mode="HTML", reply_markup=kb_input("admin:ranking"))
        return
    a = datetime.strptime(mulai, "%Y-%m-%d").date()
    b = datetime.strptime(tgl, "%Y-%m-%d").date()
    if (b - a).days + 1 > 366:
        await msg.answer(
            "Rentang terlalu panjang (maksimal 366 hari). "
            "Ketik ulang tanggal akhir:",
            reply_markup=kb_input("admin:ranking"))
        return
    await state.clear()
    await msg.answer(
        _teks_rank_akumulasi_rentang(mulai, tgl, "Rentang Custom"),
        parse_mode="HTML", reply_markup=_kb_rank_rentang())


@router.callback_query(F.data.startswith("rank:bl:"))
async def cb_rank_bulan(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    bagian = cb.data.split(":")
    nilai = bagian[2] if len(bagian) > 2 else "noop"
    if nilai == "noop":
        await cb.answer()
        return
    s = _sesi_rank(cb)
    s["bulan_rank"] = nilai
    await _render(cb, _teks_rank_bulan(nilai), _kb_rank_bulan(nilai))


@router.callback_query(F.data.startswith("rank:"))
async def cb_rank_show(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    jenis = cb.data.split(":")[1]

    # Datang Paling Awal -> tampilan per tanggal (default hari ini) + histori
    if jenis == "earliest":
        tanggal = _tgl_rank(cb)
        await _render(cb, _teks_rank_tanggal(tanggal), _kb_rank_tanggal(tanggal))
        return

    if jenis == "latest":
        await cb.answer("Menu ini sudah tidak tersedia.", show_alert=True)
        return

    if jenis == "kasbon" and emp.get("role") != "admin":
        await cb.answer("Data kasbon bersifat privat.", show_alert=True)
        return

    if jenis == "bonus":
        await _render(cb, _teks_rank_bonus_menu(), _kb_rank_bonus_menu())
        return


# ---------------- LIBUR (ADMIN) ----------------
async def _render_libur_admin(cb: CallbackQuery) -> None:
    hari = db.now_wib().strftime("%Y-%m-%d")
    besok = (db.now_wib().date() + timedelta(days=1)).strftime("%Y-%m-%d")
    ini = db.libur_hari(hari)
    esok = db.libur_hari(besok)
    bulan = db.libur_bulan(db.now_wib().strftime("%Y-%m"))

    def baris(tgl, data_list):
        if not data_list:
            return f"• <code>{tgl}</code> — <i>belum ada</i>"
        nama = ", ".join(f"<b>{d['full_name'] or d['emp_id']}</b> ({d['emp_id']})"
                         for d in data_list)
        return f"• <code>{tgl}</code> — {nama}"

    teks = ("<b>🏖️ Libur Karyawan</b>\n"
            f"{GARIS}\n"
            f"{baris(hari, ini)}\n"
            f"{baris(besok, esok)}\n\n"
            f"<i>Aturan: maksimal {db.libur_maks_per_hari()} karyawan libur per hari.</i>\n"
            f"Libur bulan ini: <b>{len(bulan)}</b> hari terisi")

    rows = [[InlineKeyboardButton(text="➕ Input Libur", callback_data="admin:libur_baru")]]
    # koreksi cepat: hapus libur hari ini/besok (bisa lebih dari satu orang)
    for data_list, label in ((ini, "hari ini"), (esok, "besok")):
        for data in data_list:
            rows.append([InlineKeyboardButton(
                text=f"🗑️ Hapus libur {label} ({data['emp_id']})",
                callback_data=f"admin:libur_hapus:{data['id']}")])
    rows.append([InlineKeyboardButton(text="📜 Riwayat Bulan Ini",
                                      callback_data="admin:libur_riwayat")])
    rows.append([InlineKeyboardButton(text="↩️ Input Manual", callback_data="admin:input_manual")])
    await _render(cb, teks, InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data == "admin:libur")
async def cb_admin_libur(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render_libur_admin(cb)


@router.callback_query(F.data == "admin:libur_baru")
async def cb_libur_baru(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    emps = db.list_employees(include_inactive=False)
    hari = db.now_wib().strftime("%Y-%m-%d")
    terpakai = {r["emp_id"] for r in db.libur_hari(hari)}
    rows = []
    for e in emps:
        tanda = ""
        if e["emp_id"] in terpakai:
            tanda = " (sudah libur)"
        rows.append([InlineKeyboardButton(
            text=f"{e['emp_id']} · {e['full_name']}"[:32] + tanda,
            callback_data=f"admin:libur_emp:{e['emp_id']}")])
    rows.append([InlineKeyboardButton(text="↩️ Libur", callback_data="admin:libur")])
    await _render(
        cb,
        "<b>➕ Input Libur</b>\n"
        f"{GARIS}\n"
        "Pilih karyawan yang libur:",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("admin:libur_emp:"))
async def cb_libur_pilih_emp(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    await state.update_data(libur_emp=emp_id)
    await state.set_state(AdminStates.waiting_libur_tanggal)
    hari = db.now_wib().strftime("%Y-%m-%d")
    besok = (db.now_wib().date() + timedelta(days=1)).strftime("%Y-%m-%d")
    await _render(
        cb,
        f"<b>➕ Input Libur — {emp['full_name']}</b>\n"
        f"{GARIS}\n"
        f"Ketik <b>tanggal libur</b> (YYYY-MM-DD), atau tekan tombol cepat:\n"
        f"• hari ini: <code>{hari}</code>\n"
        f"• besok: <code>{besok}</code>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📅 Hari Ini", callback_data=f"admin:libur_tgl:{hari}"),
             InlineKeyboardButton(text="📅 Besok", callback_data=f"admin:libur_tgl:{besok}")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
             InlineKeyboardButton(text="↩️ Libur", callback_data="admin:libur")],
        ]),
    )


async def _simpan_libur(target, state: FSMContext, tanggal: str) -> None:
    data = await state.get_data()
    emp_id = data.get("libur_emp")
    await state.clear()
    if not emp_id:
        teks = "Sesi input libur sudah berakhir, ulangi dari menu Libur."
        if isinstance(target, CallbackQuery):
            await target.answer(teks, show_alert=True)
        else:
            await target.answer(teks)
        return
    ok, pesan = db.catat_libur(emp_id, tanggal, "other")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Input Libur Lagi", callback_data="admin:libur_baru")],
        [InlineKeyboardButton(text="↩️ Libur", callback_data="admin:libur")],
    ])
    if isinstance(target, CallbackQuery):
        await _render(target, pesan, kb)
    else:
        await target.answer(pesan, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("admin:libur_tgl:"))
async def cb_libur_tgl_cepat(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _simpan_libur(cb, state, cb.data.split(":", 2)[2])


@router.message(AdminStates.waiting_libur_tanggal)
async def msg_libur_tanggal(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    isi = (message.text or "").strip()
    from datetime import datetime as _dt
    normal = isi.replace("/", "-").replace(".", "-")
    for pola in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            tgl = _dt.strptime(normal, pola).strftime("%Y-%m-%d")
            break
        except ValueError:
            tgl = None
    if not tgl:
        await message.answer(
            "Tanggal tidak valid. Gunakan format <code>YYYY-MM-DD</code> "
            "(contoh <code>2026-11-27</code>):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
                 InlineKeyboardButton(text="↩️ Libur", callback_data="admin:libur")],
            ]), parse_mode="HTML")
        return
    await _simpan_libur(message, state, tgl)


@router.callback_query(F.data.startswith("admin:libur_hapus:"))
async def cb_libur_hapus(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    lid = int(cb.data.split(":")[2])
    ok, pesan = db.hapus_libur(lid)
    await cb.answer("Dihapus" if ok else pesan[:180], show_alert=not ok)
    await _render_libur_admin(cb)


@router.callback_query(F.data == "admin:libur_riwayat")
async def cb_libur_riwayat_admin(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    bulan = db.now_wib().strftime("%Y-%m")
    rows = db.libur_bulan(bulan)
    if not rows:
        teks = (f"<b>📜 Libur {bulan}</b>\n{GARIS}\n"
                "<i>Belum ada libur bulan ini.</i>")
    else:
        nama_jenis = {"today": "hari ini", "tomorrow": "besok", "other": "terjadwal"}
        baris = [f"• <code>{r['leave_date']}</code> <b>{r['full_name'] or r['emp_id']}</b>"
                 f" ({nama_jenis.get(r['leave_type'], r['leave_type'])})"
                 for r in rows]
        teks = (f"<b>📜 Libur {bulan}</b>\n{GARIS}\n"
                f"{len(rows)} hari terisi\n\n" + "\n".join(baris))
    await _render(cb, teks, kb_back("admin:libur"))


# ---------------- MENU LAPORAN ----------------
# Sesi pilihan laporan per admin (disimpan di memori proses).
SESI_LAP: dict[int, dict] = {}


def _sesi_lap(cb: CallbackQuery | Message) -> dict:
    """Ambil/atur kategori laporan aktif untuk admin ini."""
    uid = cb.from_user.id if cb.from_user else 0
    return SESI_LAP.setdefault(uid, {"jenis": "gaji", "rentang": "bulan_ini"})


NAMA_BULAN = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
              "Agustus", "September", "Oktober", "November", "Desember")


def _bulan_lap(s: dict) -> str:
    """Bulan laporan aktif (YYYY-MM). Default: bulan berjalan."""
    b = str(s.get("bulan") or "")
    return b if re.fullmatch(r"\d{4}-\d{2}", b) else db.now_wib().strftime("%Y-%m")


def _label_bulan_lap(s: dict) -> str:
    ym = _bulan_lap(s)
    try:
        return "%s %s" % (NAMA_BULAN[int(ym[5:7]) - 1], ym[:4])
    except (ValueError, IndexError):
        return ym


def _geser_bulan(ym: str, delta: int) -> str:
    """Geser bulan: '2026-12' + 1 -> '2027-01'."""
    n = int(ym[:4]) * 12 + (int(ym[5:7]) - 1) + delta
    return "%04d-%02d" % (n // 12, n % 12 + 1)


def _batas_bulan_lap() -> tuple:
    """(bulan paling awal yang punya data, bulan berjalan)."""
    return (lap.bulan_data_awal() or "", db.now_wib().strftime("%Y-%m"))


def _rentang_lap(s: dict) -> tuple:
    """(mulai, selesai) laporan aktif: rentang custom bila dipilih, kalau tidak satu bulan."""
    a, b = str(s.get("mulai") or ""), str(s.get("selesai") or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", a) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", b):
        return (a, b) if a <= b else (b, a)
    ym = _bulan_lap(s)
    tahun, bulan = int(ym[:4]), int(ym[5:7])
    mulai = date(tahun, bulan, 1)
    akhir = date(tahun + (bulan == 12), (bulan % 12) + 1, 1) - timedelta(days=1)
    hari_ini = db.now_wib().date()
    if akhir > hari_ini:
        akhir = hari_ini
    return mulai.isoformat(), akhir.isoformat()


def _tgl_id(iso: str) -> str:
    """'2026-12-27' -> '27-12-2026' (tanggal-bulan-tahun)."""
    t = str(iso or "")[:10]
    try:
        return datetime.strptime(t, "%Y-%m-%d").strftime("%d-%m-%Y")
    except ValueError:
        return t


def _judul_periode_lap(s: dict) -> str:
    mulai, selesai = _rentang_lap(s)
    if s.get("mulai"):
        return "%s s/d %s" % (_tgl_id(mulai), _tgl_id(selesai))
    return "%s · %s s/d %s" % (_label_bulan_lap(s), _tgl_id(mulai), _tgl_id(selesai))


def _teks_laporan_bonus_hari_ini(tanggal: str | None = None) -> str:
    """Laporan bonus HARI INI, dua kolom: Absen OnTime (pagi) & Absen GerCep."""
    hari = tanggal or db.now_wib().strftime("%Y-%m-%d")
    rules = db.get_bonus_rules()
    at = db.aturan_hari(rules, hari)
    pagi = int(at["bonus_pagi"])
    j1 = int(rules.get("first_bonus") or 0)
    j2 = int(rules.get("second_bonus") or 0)
    j3 = int(rules.get("third_bonus") or 0)

    with db.get_conn() as c:
        rows = [dict(r) for r in c.execute(
            """SELECT a.emp_id, a.check_in_time, a.is_early, a.is_first_arrival,
                      a.bonus_awarded, e.full_name
               FROM attendances a JOIN employees e ON e.emp_id = a.emp_id
               WHERE a.work_date = ? ORDER BY a.check_in_time""", (hari,)).fetchall()]

    # Kolom 1: Absen OnTime (yang absen sebelum cutoff)
    kol_reg = [r for r in rows if int(r["is_early"] or 0)]
    # Kolom 2: Absen GerCep (juara 1/2/3 berdasarkan urutan jam)
    urut = sorted([r for r in rows if int(r["is_early"] or 0)],
                  key=lambda x: str(x["check_in_time"]))[:3]
    hadiah = {1: j1, 2: j2, 3: j3}

    total_reg = len(kol_reg) * pagi
    total_urut = sum(hadiah.get(i, 0) for i in range(1, len(urut) + 1))

    teks = (f"<b>🎁 Laporan Bonus — {hari}</b>\n"
            f"{GARIS}\n"
            f"Cutoff: sebelum <b>{at['cutoff'][:5]}</b>"
            + (" (Minggu)" if at["minggu"] else " (Sen–Sab)") + "\n\n")

    # --- Kolom 1: Absen OnTime ---
    teks += (f"<b>1️⃣ Absen OnTime</b> — {fmt_rp(pagi)}/orang\n"
             f"<i>Absen sebelum {at['cutoff'][:5]}</i>\n"
             f"{len(kol_reg)} orang · total <b>{fmt_rp(total_reg).lstrip('+')}</b>\n")
    if kol_reg:
        for r in kol_reg:
            teks += f"  • {r['check_in_time'][:5]} {r['full_name']}\n"
    else:
        teks += "  <i>belum ada</i>\n"

    # --- Kolom 2: Absen GerCep ---
    teks += (f"\n<b>2️⃣ Absen GerCep</b>\n"
             f"<i>3 teratas, urut jam absen</i>\n"
             f"total <b>{fmt_rp(total_urut).lstrip('+')}</b>\n")
    if urut:
        for i, r in enumerate(urut, 1):
            medali = {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, "•")
            teks += (f"  {medali} {r['check_in_time'][:5]} {r['full_name']}"
                     f" — {fmt_rp(hadiah.get(i, 0)).lstrip('+')}\n")
    else:
        teks += "  <i>belum ada</i>\n"

    teks += (f"\n{GARIS}\n"
             f"Total bonus hari ini: <b>{fmt_rp(total_reg + total_urut).lstrip('+')}</b>")
    if not rows:
        teks += "\n\n<i>Belum ada absen hari ini.</i>"
    return teks


def _teks_laporan(s: dict) -> str:
    jenis = s["jenis"]
    mulai, selesai = _rentang_lap(s)
    d = lap.ambil_laporan(jenis, "custom", "tanggal", batas=12,
                          mulai_custom=mulai, selesai_custom=selesai)
    rk = lap.ringkasan_keuangan(mulai, selesai)
    conf = lap.JENIS[jenis]
    teks = ("<b>📈 Laporan</b>\n"
            f"{GARIS}\n"
            f"<b>{lap.JENIS_LABEL[jenis]}</b> · {_judul_periode_lap(s)}\n")

    # Ringkasan disesuaikan dengan jenis laporan yang sedang dibuka.
    if jenis == "gaji":
        teks += ("\n<b>Ringkasan</b>\n"
                 f"Gaji pokok   : <b>{fmt_rp(rk['gaji']).lstrip('+')}</b>"
                 f" ({rk['gajian']} periode gajian)\n"
                 f"Bonus        : <b>{fmt_rp(rk['bonus_gaji']).lstrip('+')}</b>\n"
                 f"Potongan kasbon: <b>{fmt_rp(rk['kasbon_gaji']).lstrip('+')}</b>\n"
                 f"Total bersih : <b>{fmt_rp(rk['bersih']).lstrip('+')}</b>\n")
    elif jenis == "bonus":
        # Laporan bonus default: HARI INI, dipisah 2 kolom (OnTime & GerCep).
        return _teks_laporan_bonus_hari_ini()
    elif jenis == "absen":
        teks += ("\n<b>Ringkasan</b>\n"
                 f"Hadir periode : <b>{rk['hadir']}</b> hari\n"
                 f"Libur periode : <b>{rk['libur']}</b> hari\n"
                 f"Bonus absen   : <b>{fmt_rp(rk['bonus_periode']).lstrip('+')}</b>\n")
    elif jenis == "libur":
        teks += ("\n<b>Ringkasan</b>\n"
                 f"Libur periode : <b>{rk['libur']}</b> hari\n"
                 f"Hadir periode : <b>{rk['hadir']}</b> hari\n")
    elif jenis == "lembur":
        sal_lem = db.ringkasan_saldo_lembur()
        teks += ("\n<b>Ringkasan</b>\n"
                 f"Hari lembur   : <b>{d['jumlah']}</b> hari\n"
                 f"Total periode : <b>{fmt_rp(d['total'].get('nominal', 0)).lstrip('+')}</b>\n"
                 f"Saldo belum dibayar: <b>{fmt_rp(sal_lem['total']).lstrip('+')}</b>"
                 f" ({sal_lem['orang']} karyawan)\n")
    else:
        teks += ("\n<b>Ringkasan</b>\n"
                 f"Kasbon aktif  : <b>{fmt_rp(rk['kasbon_aktif']).lstrip('+')}</b>\n"
                 f"Kasbon periode: <b>{fmt_rp(rk['kasbon_periode']).lstrip('+')}</b>\n")

    teks += f"\n<b>{conf['judul']}</b> — {d['jumlah']} baris\n"
    if not d["data"]:
        teks += "<i>Tidak ada data pada rentang ini.</i>\n"
    else:
        for row in d["data"]:
            if jenis == "gaji":
                teks += (f"• <code>{_tgl_id(row['tanggal'])}</code> <b>{row['nama'] or row['emp_id']}</b>"
                         f" — {fmt_rp(row['net_salary']).lstrip('+')}"
                         f" ({row['periode']})\n")
            elif jenis == "bonus":
                teks += (f"• <code>{_tgl_id(row['tanggal'])}</code> <b>{row['nama'] or row['emp_id']}</b>"
                         f" — {fmt_rp_tanda(row['amount'])}"
                         + (f" <i>{row['notes']}</i>" if row["notes"] else "") + "\n")
            elif jenis == "absen":
                teks += (f"• <code>{_tgl_id(row['tanggal'])}</code> {row['check_in_time']} "
                         f"<b>{row['nama'] or row['emp_id']}</b>"
                         + (f" · +{fmt_rp(row['bonus_awarded']).lstrip('+')}"
                            if row["bonus_awarded"] else "") + "\n")
            elif jenis == "libur":
                teks += (f"• <code>{_tgl_id(row['tanggal'])}</code> "
                         f"<b>{row['nama'] or row['emp_id']}</b> ({row['leave_type']})\n")
            elif jenis == "lembur":
                teks += (f"• <code>{_tgl_id(row['tanggal'])}</code> <b>{row['nama'] or row['emp_id']}</b>"
                         f" — {fmt_rp(row['nominal']).lstrip('+')} [{row['status']}]\n")
            else:
                teks += (f"• <code>{_tgl_id(row['tanggal'])}</code> <b>{row['nama'] or row['emp_id']}</b>"
                         f" — {fmt_rp(row['amount']).lstrip('+')} [{row['status']}]\n")
        if d["jumlah"] > d["tampil"]:
            teks += (f"\n<i>Menampilkan {d['tampil']} dari {d['jumlah']} baris — "
                     "ekspor PDF untuk daftar lengkap.</i>")

    if d["total"]:
        bagian = []
        for k, v in d["total"].items():
            judul = dict((k2[0], k2[1]) for k2 in conf["kolom"]).get(k, k)
            bagian.append(f"{judul}: <b>{fmt_rp(v).lstrip('+')}</b>")
        teks += "\n" + " · ".join(bagian)

    # Status hari ini (real-time) untuk laporan Absen -- menggantikan menu Histori Absen.
    if jenis == "absen":
        today = db.now_wib().strftime("%Y-%m-%d")
        hadir_today, info_today = _rekap_absen_harian(today)
        aktif_all = db.list_employees(include_inactive=False)
        libur_ids = set(info_today["libur"])
        libur_today = [e for e in aktif_all if e["emp_id"] in libur_ids]
        belum_today = [e for e in info_today["belum"] if e["emp_id"] not in libur_ids]
        teks += (f"\n\n<b>Status hari ini</b> (<code>{today}</code>)\n"
                 f"Hadir <b>{len(hadir_today)}</b>/{len(aktif_all)}"
                 f" · Libur <b>{len(libur_today)}</b>"
                 f" · Belum <b>{len(belum_today)}</b>\n")
        if libur_today:
            nama_libur = ", ".join(e["full_name"] for e in libur_today)[:400]
            teks += f"Libur: {nama_libur}\n"
        if belum_today:
            teks += "\n<b>Belum absen hari ini</b>\n"
            teks += "\n".join(f"• {e['full_name']} ({e['emp_id']})" for e in belum_today)[:900]
            teks += "\n"
    return teks


# Ikon tombol kategori laporan (teks laporan tetap memakai label polos).
IKON_LAPORAN = {
    "gaji": "💵", "bonus": "🎁", "kasbon": "💳",
    "absen": "📅", "libur": "🏖️", "lembur": "🌙",
}


def _kb_laporan(s: dict) -> InlineKeyboardMarkup:
    """Tombol laporan: 5 kategori + export PDF."""
    jenis = [
        InlineKeyboardButton(
            text=("▸ " if k == s["jenis"] else "") + IKON_LAPORAN.get(k, "") + " " + lap.JENIS_LABEL[k],
            callback_data=f"lap:jenis:{k}")
        for k in ("gaji", "bonus", "kasbon", "absen", "libur", "lembur")
    ]
    # Pola kanan-kiri: 2 kolom per baris (6 kategori -> 3 baris).
    rows = [jenis[i:i + 2] for i in range(0, len(jenis), 2)]
    # Baris 1 = navigasi bulan + rentang custom (bukan menu kategori).
    ym = _bulan_lap(s)
    awal, ini = _batas_bulan_lap()
    kiri_lock = bool(awal) and ym <= awal
    kanan_lock = ym >= ini
    judul = _label_bulan_lap(s)
    if s.get("mulai"):
        judul = "%s (%s-%s)" % (_label_bulan_lap(s), str(s["mulai"])[8:10],
                                str(s["selesai"])[8:10])
    rows.insert(0, [
        InlineKeyboardButton(
            text=("🔒" if kiri_lock else "◀"),
            callback_data=("lap:bln:lock" if kiri_lock else "lap:bln:-1")),
        InlineKeyboardButton(text=judul, callback_data="lap:bln:now"),
        InlineKeyboardButton(
            text=("🔒" if kanan_lock else "▶"),
            callback_data=("lap:bln:lock" if kanan_lock else "lap:bln:+1")),
        InlineKeyboardButton(text="📅 Range", callback_data="lap:rng"),
    ])
    rows.append([
        InlineKeyboardButton(text="📄 Export PDF", callback_data="lap:pdf"),
        InlineKeyboardButton(text="💰 Laporan Keuangan", callback_data="admin:keuangan"),
    ])
    rows.append([InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "admin:laporan")
async def cb_admin_laporan(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    s = _sesi_lap(cb)
    await _render(cb, _teks_laporan(s), _kb_laporan(s))


# alias: tombol/pesan lama menuju menu laporan
@router.callback_query(F.data == "admin:pengeluaran")
async def cb_admin_pengeluaran_alias(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    s = _sesi_lap(cb)
    s["jenis"] = "gaji"
    await _render(cb, _teks_laporan(s), _kb_laporan(s))


@router.callback_query(F.data.startswith("lap:jenis:"))
async def cb_lap_jenis(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    s = _sesi_lap(cb)
    s["jenis"] = cb.data.split(":")[2]
    await _render(cb, _teks_laporan(s), _kb_laporan(s))


def _teks_minta_tgl_lap(a: str, b: str) -> str:
    return (
        "<b>🗓️ Rentang Custom Laporan</b>\n"
        f"{GARIS}\n"
        f"Rentang sekarang: <code>{a} s/d {b}</code>\n\n"
        "Ketik <b>tanggal mulai</b> dalam 8 digit\n"
        "<code>ttblththth</code> — tgl(2) bulan(2) tahun(4)\n"
        "Contoh 1 Desember 2026: <code>01122026</code>"
    )


@router.callback_query(F.data.startswith("lap:bln:"))
async def cb_lap_bulan(cb: CallbackQuery, state: FSMContext) -> None:
    """Panah kiri/kanan = geser bulan; gembok = sudah di bulan paling ujung."""
    if not await _get_admin_or_notify(cb):
        return
    aksi = cb.data.split(":", 2)[2]
    s = _sesi_lap(cb)
    if aksi == "lock":
        await cb.answer("Sudah di bulan paling ujung, tidak bisa digeser lagi.",
                        show_alert=False)
        return
    await state.clear()
    s.pop("mulai", None)
    s.pop("selesai", None)
    awal, ini = _batas_bulan_lap()
    if aksi == "now":
        s["bulan"] = ini
    else:
        try:
            delta = int(aksi)
        except ValueError:
            delta = 0
        ym = _geser_bulan(_bulan_lap(s), delta)
        if (awal and ym < awal) or ym > ini:
            await cb.answer("Batas bulan tercapai.", show_alert=False)
            return
        s["bulan"] = ym
    await _render(cb, _teks_laporan(s), _kb_laporan(s))


@router.callback_query(F.data == "lap:rng")
async def cb_lap_range(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    s = _sesi_lap(cb)
    await state.clear()
    await state.set_state(AdminStates.lap_tgl_mulai)
    a, b = _rentang_lap(s)
    await _render(cb, _teks_minta_tgl_lap(a, b), kb_input("admin:laporan"))


@router.message(AdminStates.lap_tgl_mulai)
async def st_lap_tgl_mulai(msg: Message, state: FSMContext) -> None:
    emp = await _get_admin_or_notify(msg)
    if not emp:
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer("Format tanggal salah. Ketik 8 digit, contoh "
                         "<code>01122026</code> (1 Des 2026).",
                         parse_mode="HTML", reply_markup=kb_input("admin:laporan"))
        return
    await state.update_data(lap_mulai=tgl)
    await state.set_state(AdminStates.lap_tgl_selesai)
    await msg.answer(
        f"Mulai: <code>{tgl}</code>\n"
        "Sekarang ketik <b>tanggal akhir</b> (8 digit), contoh <code>27122026</code>",
        parse_mode="HTML", reply_markup=kb_input("admin:laporan"))


@router.message(AdminStates.lap_tgl_selesai)
async def st_lap_tgl_selesai(msg: Message, state: FSMContext) -> None:
    emp = await _get_admin_or_notify(msg)
    if not emp:
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer("Format tanggal salah. Ketik 8 digit, contoh "
                         "<code>27122026</code> (27 Des 2026).",
                         parse_mode="HTML", reply_markup=kb_input("admin:laporan"))
        return
    data = await state.get_data()
    a, b = sorted([str(data.get("lap_mulai") or tgl), tgl])
    s = _sesi_lap(msg)
    s["mulai"], s["selesai"] = a, b
    s["bulan"] = a[:7]
    await state.clear()
    await msg.answer(_teks_laporan(s), reply_markup=_kb_laporan(s), parse_mode="HTML")


@router.callback_query(F.data == "lap:pdf")
async def cb_lap_pdf(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    s = _sesi_lap(cb)
    mulai, selesai = _rentang_lap(s)
    d = lap.ambil_laporan(s["jenis"], "custom", "tanggal",
                          mulai_custom=mulai, selesai_custom=selesai)
    if not d["data"]:
        await cb.answer("Tidak ada data untuk diekspor.", show_alert=True)
        return
    rk = lap.ringkasan_keuangan(mulai, selesai)
    path = lap.buat_pdf(s["jenis"], d, rk)
    await cb.answer("PDF dibuat")
    await cb.message.answer_document(
        FSInputFile(path),
        caption=(f"<b>{lap.JENIS[s['jenis']]['judul']}</b>\n"
                 f"Periode: <code>{_judul_periode_lap(s)}</code>\n"
                 f"{d['jumlah']} baris"),
        parse_mode="HTML",
    )


def _teks_name_list() -> str:
    rows = db.list_name_requests("pending")
    if not rows:
        return "<b>Permintaan Ubah Nama</b>\n\nTidak ada permintaan yang menunggu."
    lines = ["<b>Permintaan Ubah Nama</b>\n"]
    for r in rows:
        lines.append(f"• <b>#{r['id']}</b> (<code>{r['emp_id']}</code>)\n  {r['old_name']} → <b>{r['new_name']}</b>")
    return "\n".join(lines)


def _kb_name_list() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text=f"✅ #{r['id']}", callback_data=f"name:acc:{r['id']}"),
            InlineKeyboardButton(text=f"❌ #{r['id']}", callback_data=f"name:rej:{r['id']}"),
        ]
        for r in db.list_name_requests("pending")
    ]
    rows.append([InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "admin:name_list")
async def cb_admin_name_list(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_persetujuan(), _kb_persetujuan())


@router.callback_query(F.data.startswith("name:acc:"))
async def cb_name_approve(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    rid = int(cb.data.split(":")[2])
    ok, pesan = db.approve_name_request(rid)
    await cb.answer("Disetujui" if ok else pesan[:190], show_alert=not ok)
    await _render(cb, f"{pesan}\n\n" + _teks_persetujuan(), _kb_persetujuan())


@router.callback_query(F.data.startswith("name:rej:"))
async def cb_name_reject(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    rid = int(cb.data.split(":")[2])
    ok, pesan = db.reject_name_request(rid)
    await cb.answer("Ditolak" if ok else pesan[:190], show_alert=not ok)
    await _render(cb, f"{pesan}\n\n" + _teks_persetujuan(), _kb_persetujuan())


def _teks_toko() -> str:
    toko = db.list_shops(aktif_saja=False)
    if not toko:
        return "<b>🔗 Link Absen</b>\n\n<i>Belum ada link absen terdaftar.</i>"
    lines = ["<b>🔗 Link Absen</b>\n"]
    for t in toko:
        status = "" if t.get("is_active") else " <i>(nonaktif)</i>"
        ip_info = t.get("ip_ranges") or "-"
        lines.append(
            f"• <b>{t['shop_name']}</b> (<code>{t['shop_code']}</code>){status}\n"
            f"  URL: <code>{t['agent_url']}</code>\n"
            f"  IP : <code>{ip_info}</code>"
        )
    return "\n".join(lines)


def _sinkron_nama_toko(kode: str, nama: str, lama: str = "") -> None:
    """Sebarkan nama toko ke semua tempat yang menampilkannya.

    Nama toko hidup di empat tempat berbeda; bila hanya tabel shops yang
    diperbarui, menu Sistem dan pantau cabang masih memakai nama lama.
    Kode toko (TOKO1/TOKO2) TIDAK diubah karena sudah tercetak di riwayat
    absen dan di config box.
    """
    kode = str(kode or "").upper()
    nama = str(nama or "").strip()
    if not kode or not nama:
        return
    # a) .sistem.json — pusat bila kode ini server, dan selalu cabang[kode]
    try:
        if kode == str(sistem.kode_pusat() or "").upper():
            sistem.set_pusat(nama=nama)
        sistem.set_cabang(kode, nama=nama)
    except Exception as exc:  # noqa: BLE001
        print(f"[toko] sinkron .sistem.json gagal: {exc}", flush=True)
    # b) server_daftar di app_state: label mesin = nama toko + keterangan mesin
    try:
        daftar = _srv_tambahan()
        berubah = False
        for d in daftar:
            teks = str(d.get("nama") or "")
            cocok = str(d.get("kode") or "").upper() == kode
            if not cocok and lama and teks.startswith(str(lama)):
                cocok = True
            if not cocok:
                continue
            # pertahankan keterangan mesin dalam tanda kurung, ganti bagian depan
            ket = ""
            if "(" in teks:
                ket = " " + teks[teks.index("("):].strip()
            d["nama"] = (nama + ket).strip()
            d["kode"] = kode
            berubah = True
        if berubah:
            _srv_simpan(daftar)
    except Exception as exc:  # noqa: BLE001
        print(f"[toko] sinkron server_daftar gagal: {exc}", flush=True)


def _kb_toko() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="➕ Tambah Toko", callback_data="toko:tambah")]]
    for t in db.list_shops(aktif_saja=False):
        rows.append([InlineKeyboardButton(text=f"✏️ Ubah {t['shop_name']}", callback_data=f"toko:edit:{t['shop_code']}")])
    rows.append([InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "admin:toko")
async def cb_admin_toko(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_toko(), _kb_toko())


@router.callback_query(F.data == "toko:tambah")
async def cb_toko_tambah(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.set_state(AdminStates.waiting_shop_code)
    await _render(cb, "<b>Langkah 1/4 · Tambah Toko</b>\n\nMasukkan <b>Kode Toko</b> (contoh: <code>TOKO3</code>):", kb_input("admin:toko"))


@router.message(AdminStates.waiting_shop_code)
async def msg_shop_code(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    kode = (message.text or "").strip().upper().replace(" ", "")
    if not kode.isalnum():
        await message.answer("Kode toko hanya boleh huruf dan angka. Coba lagi:", reply_markup=kb_input("admin:toko"))
        return
    await state.update_data(shop_code=kode)
    await state.set_state(AdminStates.waiting_shop_name)
    await message.answer("<b>Langkah 2/4 · Tambah Toko</b>\n\nMasukkan <b>Nama Toko</b>:", reply_markup=kb_input("admin:toko"), parse_mode="HTML")


@router.message(AdminStates.waiting_shop_name)
async def msg_shop_name(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    nama = (message.text or "").strip()
    if len(nama) < 2:
        await message.answer("Nama toko terlalu pendek. Coba lagi:", reply_markup=kb_input("admin:toko"))
        return
    await state.update_data(shop_name=nama)
    await state.set_state(AdminStates.waiting_shop_url)
    await message.answer(
        "<b>Langkah 3/4 · Tambah Toko</b>\n\nMasukkan <b>URL Server/Agen Toko</b> (contoh: <code>http://192.168.1.36:8000</code>):",
        reply_markup=kb_input("admin:toko"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("toko:edit:"))
async def cb_toko_edit(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    kode = cb.data.split(":", 2)[2]
    t = db.get_shop(kode)
    if not t:
        await cb.answer("Data toko tidak ditemukan.", show_alert=True)
        return
    await state.update_data(shop_code=kode, shop_name=t["shop_name"], agent_url=t["agent_url"])
    await state.set_state(AdminStates.waiting_edit_shop_name)
    await _render(
        cb,
        f"<b>Ubah Toko</b> (<code>{kode}</code>)\n\n"
        f"Nama sekarang: <b>{t['shop_name']}</b>\n"
        "Masukkan <b>nama toko baru</b>, atau ketik <code>-</code> untuk mempertahankan nama lama:\n\n"
        "<i>Nama inilah yang dilihat karyawan di menu absen dan di channel.</i>",
        kb_input("admin:toko"),
    )


@router.message(AdminStates.waiting_edit_shop_name)
async def msg_edit_shop_name(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    isi = (message.text or "").strip()
    data = await state.get_data()
    if isi and isi != "-":
        if len(isi) < 2:
            await message.answer("Nama toko terlalu pendek. Coba lagi:",
                                 reply_markup=kb_input("admin:toko"))
            return
        await state.update_data(shop_name=isi)
    await state.set_state(AdminStates.waiting_shop_url)
    nama = (await state.get_data()).get("shop_name") or data.get("shop_name") or ""
    url = (await state.get_data()).get("agent_url") or ""
    await message.answer(
        f"<b>Ubah Toko — {nama}</b>\n\n"
        f"URL saat ini: <code>{url}</code>\n"
        "Masukkan <b>URL baru</b>, atau ketik <code>-</code> untuk mempertahankan URL lama:",
        reply_markup=kb_input("admin:toko"),
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_shop_url)
async def msg_shop_url(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    isi = (message.text or "").strip().rstrip("/")
    data = await state.get_data()
    if isi == "-" and data.get("agent_url"):
        url = data["agent_url"]
    else:
        url = isi
        if not (url.startswith("http://") or url.startswith("https://")):
            await message.answer("URL harus diawali http:// atau https://. Coba lagi:", reply_markup=kb_input("admin:toko"))
            return
    await state.update_data(agent_url=url)
    await state.set_state(AdminStates.waiting_shop_ip)
    await message.answer(
        "<b>Langkah 4/4 · Subnet / IP Toko</b>\n\n"
        "Masukkan <b>Subnet / IP Toko</b> (pisahkan dengan koma, contoh: <code>192.168.1.0/24</code>), "
        "atau ketik <code>-</code> untuk mempertahankan nilai lama:",
        reply_markup=kb_input("admin:toko"),
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_shop_ip)
async def msg_shop_ip(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    isi = (message.text or "").strip()
    data = await state.get_data()
    if isi == "-":
        lama = db.get_shop(data["shop_code"]) or {}
        ip_ranges = lama.get("ip_ranges") or ""
    else:
        ip_ranges = isi.replace(" ", "")
    nama = data.get("shop_name") or data["shop_code"]
    lama = (db.get_shop(data["shop_code"]) or {}).get("shop_name") or ""
    db.save_shop(data["shop_code"], nama, data["agent_url"], ip_ranges=ip_ranges)
    _sinkron_nama_toko(data["shop_code"], nama, lama)
    await state.clear()
    await message.answer("Data toko berhasil disimpan.\n\n" + _teks_toko(), reply_markup=_kb_toko(), parse_mode="HTML")


@router.callback_query(F.data.startswith("admin:ingat:"))
async def cb_ingat_gaji(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    p = db.gaji_menunggu(emp_id)
    emp = db.get_employee_by_id(emp_id)
    if not p or not emp or not emp.get("telegram_id"):
        await cb.answer("Tidak ada gaji tertunda atau akun Telegram belum terhubung.", show_alert=True)
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="✅ Terima Gaji", callback_data=f"gaji:terima:{p['id']}")]]
    )
    try:
        await cb.bot.send_message(
            emp["telegram_id"],
            f"<b>Pengingat Penerimaan Gaji</b>\n\nGaji periode <b>{p['period_label']}</b> menunggu konfirmasi Anda.",
            reply_markup=kb,
            parse_mode="HTML",
        )
    except Exception as exc:
        await cb.answer(f"Gagal mengirim pengingat: {exc}"[:190], show_alert=True)
        return
    await cb.answer("Pengingat terkirim")
    await _render(cb, f"Pengingat telah dikirim ke <b>{emp['full_name']}</b>.", kb_back("admin:slip_list"))


# ---------------- KASBON (ADMIN): INPUT MANUAL & RIWAYAT ----------------
@router.callback_query(F.data == "admin:kasbon")
async def cb_admin_kasbon(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    r = db.ringkasan_kasbon()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Input Kasbon", callback_data="admin:kasbon_baru")],
            [InlineKeyboardButton(text="📜 Riwayat", callback_data="admin:kasbon_riwayat")],
            [InlineKeyboardButton(text="↩️ Input Manual", callback_data="admin:input_manual")],
        ]
    )
    await _render(
        cb,
        "<b>💳 Kasbon Karyawan</b>\n"
        f"{GARIS}\n"
        f"Aktif       : <b>{fmt_rp(r['aktif_total']).lstrip('+')}</b>\n"
        f"Berutang    : <b>{r['orang_berutang']}</b> karyawan "
        f"({r['aktif_jumlah']} transaksi)\n"
        f"Menunggu    : <b>{r['pending_jumlah']}</b>\n"
        f"Sudah lunas : <b>{fmt_rp(r['lunas_total']).lstrip('+')}</b>\n\n"
        "<i>Input admin langsung disetujui & dipotong otomatis saat gaji diserahkan.</i>",
        kb,
    )


@router.callback_query(F.data == "admin:kasbon_baru")
async def cb_kasbon_baru(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emps = db.list_employees(include_inactive=False)
    rows = [
        [InlineKeyboardButton(text=f"{e['emp_id']} • {e['full_name']}",
                              callback_data=f"kasbon:in:{e['emp_id']}")]
        for e in emps
    ]
    rows.append([InlineKeyboardButton(text="↩️ Kasbon", callback_data="admin:kasbon")])
    await _render(
        cb,
        "<b>➕ Input Kasbon</b>\n"
        f"{GARIS}\n"
        "Pilih karyawan yang berutang kasbon:",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("kasbon:in:"))
async def cb_kasbon_pilih_emp(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    await state.update_data(kasbon_emp=emp_id)
    await state.set_state(AdminStates.waiting_kasbon_nominal)
    sisa = db.total_kasbon_aktif(emp_id)
    await _render(
        cb,
        f"<b>Kasbon — {emp['full_name']}</b> (<code>{emp_id}</code>)\n"
        f"Kasbon aktif sekarang: <b>{fmt_rp(sisa)}</b>\n\n"
        "Masukkan <b>nominal kasbon baru</b> (angka saja, contoh <code>100000</code>):",
        kb_input("admin:kasbon"),
    )


@router.message(AdminStates.waiting_kasbon_nominal)
async def msg_kasbon_nominal_admin(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    digits = "".join(ch for ch in (message.text or "") if ch.isdigit())
    if not digits or int(digits) <= 0:
        await message.answer("Nominal tidak valid. Masukkan angka lebih dari 0:",
                             reply_markup=kb_input("admin:kasbon"))
        return
    await state.update_data(kasbon_nominal=int(digits))
    await state.set_state(AdminStates.waiting_kasbon_reason)
    await message.answer(
        f"Nominal: <b>{fmt_rp(int(digits))}</b>\n\nKetik <b>keterangan kasbon</b> (boleh dikosongkan) "
        "atau tekan <b>⏭️ Lewati</b>. Kosong pun tidak masalah.",
        reply_markup=kb_kasbon_reason("admin:kasbon"), parse_mode="HTML")


@router.message(AdminStates.waiting_kasbon_reason)
async def msg_kasbon_reason_admin(message: Message, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(message)
    if not adm:
        await state.clear()
        return
    data = await state.get_data()
    emp_id = data.get("kasbon_emp")
    nominal = int(data.get("kasbon_nominal") or 0)
    isi = (message.text or "").strip()
    if isi.lower() in ("-", "/skip", "skip", "kosong", "-", "."):
        isi = ""
    alasan = isi  # keterangan boleh kosong

    ok, pesan, _ = db.tambah_kasbon_manual(emp_id, nominal, alasan, adm["emp_id"])
    await state.clear()
    await message.answer(pesan, reply_markup=kb_back("admin:kasbon"), parse_mode="HTML")


@router.callback_query(F.data == "kasbon:skip_reason")
async def cb_kasbon_skip_reason(cb: CallbackQuery, state: FSMContext) -> None:
    """Lewati langkah keterangan: simpan kasbon dengan keterangan kosong."""
    adm = await _get_admin_or_notify(cb)
    if not adm:
        await state.clear()
        return
    data = await state.get_data()
    emp_id = data.get("kasbon_emp")
    nominal = int(data.get("kasbon_nominal") or 0)
    if not emp_id or nominal <= 0:
        await state.clear()
        await cb.answer("Sesi input kasbon sudah berakhir, ulangi dari menu.", show_alert=True)
        return
    ok, pesan, _ = db.tambah_kasbon_manual(emp_id, nominal, "", adm["emp_id"])
    await state.clear()
    await _render(cb, pesan, kb_back("admin:kasbon"))


def _label_status_kasbon(status: str) -> str:
    return {"approved": "aktif", "pending": "menunggu", "settled": "lunas",
            "rejected": "ditolak"}.get(status, status)


def _baris_kasbon(rows: list) -> list:
    baris = []
    for r in rows:
        tgl = (r["created_at"] or "")[:10]
        sisa = ""
        if r["status"] == "approved":
            try:
                if r.get("sisa") is not None:
                    sisa = f" · sisa {fmt_rp(r['sisa'])}"
            except Exception:
                sisa = ""
        baris.append(
            f"• <code>{tgl}</code> <b>{r['full_name'] or r['emp_id']}</b> "
            f"({r['emp_id']}) — {fmt_rp(r['amount'])}"
            f" [{_label_status_kasbon(r['status'])}]{sisa}"
            + (f"\n   <i>{r['reason']}</i>" if r["reason"] else ""))
    return baris


def _teks_kasbon_berjalan() -> str:
    rows = [r for r in db.riwayat_kasbon_semua(100)
            if r["status"] in ("approved", "pending")]
    r = db.ringkasan_kasbon()
    baris = [
        "<b>\U0001f4dc Riwayat Kasbon \u00b7 Kasbon Aktif</b>",
        GARIS,
        f"Aktif  : <b>{fmt_rp(r['aktif_total']).lstrip('+')}</b> "
        f"({r['aktif_jumlah']} transaksi)",
    ]
    if r["pending_jumlah"]:
        baris.append(f"Menunggu persetujuan : <b>{r['pending_jumlah']}</b>")
    baris.append(f"Orang berutang : <b>{r['orang_berutang']}</b>")
    baris.append("")
    if not rows:
        baris.append("<i>Tidak ada kasbon aktif.</i>")
    else:
        baris += _baris_kasbon(rows)
    return "\n".join(baris)


def _teks_kasbon_rentang(mulai: str, selesai: str) -> str:
    rows = db.riwayat_kasbon_rentang(mulai, selesai)
    r = db.ringkasan_kasbon_rentang(mulai, selesai)
    baris = [
        "<b>\U0001f4dc Riwayat Kasbon \u00b7 Rentang</b>",
        GARIS,
        f"<code>{_label_tgl(mulai)}</code> s/d <code>{_label_tgl(selesai)}</code>",
        f"Total : <b>{fmt_rp(r['total']).lstrip('+')}</b> ({r['jumlah']} transaksi)",
        "",
    ]
    baris += _baris_kasbon(rows) if rows else ["<i>Tidak ada kasbon pada rentang ini.</i>"]
    return "\n".join(baris)


def _teks_kasbon_edit() -> str:
    rows = db.riwayat_kasbon_semua(20)
    r = db.ringkasan_kasbon()
    baris = [
        "<b>\u270f\ufe0f Koreksi Kasbon</b>",
        GARIS,
        f"Aktif {fmt_rp(r['aktif_total']).lstrip('+')} "
        f"\u00b7 Lunas {fmt_rp(r['lunas_total']).lstrip('+')}",
        "",
    ]
    baris += _baris_kasbon(rows) if rows else ["<i>Belum ada kasbon tercatat.</i>"]
    baris += ["", "<i>Tekan tombol \u270f\ufe0f nama untuk mengubah atau menghapus.</i>"]
    return "\n".join(baris)


def _bulan_kasbon_default() -> str:
    return db.now_wib().strftime("%Y-%m")


def _rentang_bulan(bulan: str) -> tuple[str, str]:
    """'2026-12' -> ('2026-12-01', '2026-12-31')."""
    import calendar as _cal
    try:
        th, bl = (int(x) for x in bulan.split("-")[:2])
        akhir = _cal.monthrange(th, bl)[1]
    except ValueError:
        hari = db.now_wib().date()
        th, bl, akhir = hari.year, hari.month, 28
    return f"{th:04d}-{bl:02d}-01", f"{th:04d}-{bl:02d}-{akhir:02d}"


def _kb_kasbon_riwayat(mode: str, baris_koreksi: list | None = None,
                       bulan: str = "") -> InlineKeyboardMarkup:
    bulan = bulan or _bulan_kasbon_default()
    btn_berjalan = InlineKeyboardButton(text="\U0001f4cb Berjalan",
                                        callback_data="admin:kasbon_riwayat")
    btn_rentang = InlineKeyboardButton(text="\U0001f4c5 Rentang",
                                       callback_data="kasbon:riwrentang")
    btn_bulan = InlineKeyboardButton(text="\U0001f4c6 Bulan",
                                     callback_data=f"kasbon:riwbulan:{bulan}")
    btn_edit = InlineKeyboardButton(text="\u270f\ufe0f Edit",
                                    callback_data="kasbon:riwedit")
    rows: list = []
    if mode == "berjalan":
        rows.append([btn_rentang, btn_bulan, btn_edit])
    elif mode == "rentang":
        rows.append([btn_berjalan, btn_bulan, btn_edit])
        rows.append([InlineKeyboardButton(text="\U0001f504 Ubah Rentang",
                                          callback_data="kasbon:riwrentang")])
    elif mode == "bulan":
        kini = _bulan_kasbon_default()
        kiri = _geser_bulan_rank(bulan, -1)
        kanan = _geser_bulan_rank(bulan, +1)
        rows.append([
            InlineKeyboardButton(text="\u25c0", callback_data=f"kasbon:riwbulan:{kiri}"),
            InlineKeyboardButton(text=_label_bulan_rank(bulan),
                                 callback_data="kasbon:riwbulan:noop"),
            InlineKeyboardButton(
                text=("\u25b6" if bulan != kini else "\U0001f512"),
                callback_data=(f"kasbon:riwbulan:{kanan}" if bulan != kini
                               else "kasbon:riwbulan:noop")),
        ])
        rows.append([btn_berjalan, btn_rentang, btn_edit])
    else:  # edit
        rows += (baris_koreksi or [])
        rows.append([btn_berjalan, btn_rentang, btn_bulan])
    rows.append([InlineKeyboardButton(text="\u21a9\ufe0f Kembali",
                                      callback_data="back:admin:kasbon")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _teks_kasbon_bulan(bulan: str) -> str:
    mulai, selesai = _rentang_bulan(bulan)
    rows = db.riwayat_kasbon_rentang(mulai, selesai)
    r = db.ringkasan_kasbon_rentang(mulai, selesai)
    baris = [
        f"<b>\U0001f4dc Riwayat Kasbon \u00b7 {_label_bulan_rank(bulan)}</b>",
        GARIS,
        f"<code>{_label_tgl(mulai)}</code> s/d <code>{_label_tgl(selesai)}</code>",
        f"Total : <b>{fmt_rp(r['total']).lstrip('+')}</b> ({r['jumlah']} transaksi)",
        "",
    ]
    baris += _baris_kasbon(rows) if rows else ["<i>Tidak ada kasbon pada bulan ini.</i>"]
    return "\n".join(baris)


@router.callback_query(F.data.startswith("kasbon:riwbulan"))
async def cb_kasbon_riwayat_bulan(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    bagian = cb.data.split(":")
    nilai = bagian[2] if len(bagian) > 2 else ""
    if nilai == "noop":
        await cb.answer()
        return
    if not nilai:
        nilai = _bulan_kasbon_default()
    if nilai > _bulan_kasbon_default():
        nilai = _bulan_kasbon_default()
    await _render(cb, _teks_kasbon_bulan(nilai), _kb_kasbon_riwayat("bulan", bulan=nilai))


@router.callback_query(F.data == "admin:kasbon_riwayat")
async def cb_kasbon_riwayat_admin(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_kasbon_berjalan(), _kb_kasbon_riwayat("berjalan"))


@router.callback_query(F.data == "kasbon:riwedit")
async def cb_kasbon_riwayat_edit(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    rows = db.riwayat_kasbon_semua(20)
    baris_koreksi = []
    for r in rows:
        if r["status"] in ("approved", "pending"):
            nama = (r["full_name"] or r["emp_id"]).split(" (")[0]
            baris_koreksi.append([InlineKeyboardButton(
                text=(f"\u270f\ufe0f {nama} \u00b7 {fmt_rp(r['amount']).lstrip('+')}"
                      f" \u00b7 {(r['created_at'] or '')[:10]}")[:60],
                callback_data=f"kasbon:rw:{r['id']}")])
    await _render(cb, _teks_kasbon_edit(),
                _kb_kasbon_riwayat("edit", baris_koreksi))


def _teks_minta_kasbon_mulai() -> str:
    return (
        f"<b>\U0001f4c5 Rentang Riwayat Kasbon</b>\n"
        f"{GARIS}\n"
        "Ketik <b>tanggal mulai</b> (8 digit)\n"
        "<code>ttblththth</code> \u2014 tgl(2) bulan(2) tahun(4)\n"
        "Contoh 1 Oktober 2026: <code>01102026</code>\n\n"
        "<i>Filter memakai tanggal input kasbon.</i>"
    )


def _teks_minta_kasbon_selesai(mulai: str) -> str:
    return (
        f"Mulai: <code>{_label_tgl(mulai)}</code>\n"
        "Sekarang ketik <b>tanggal akhir</b> (8 digit):\n"
        "<code>ttblththth</code> \u2014 contoh <code>10102026</code>"
    )


@router.callback_query(F.data == "kasbon:riwrentang")
async def cb_kasbon_riwayat_rentang(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await state.set_state(AdminStates.kasbon_rentang_mulai)
    await _render(cb, _teks_minta_kasbon_mulai(), kb_input("admin:kasbon_riwayat"))


@router.message(AdminStates.kasbon_rentang_mulai)
async def st_kasbon_rentang_mulai(msg: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(msg):
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer("Format tanggal salah. Ketik 8 digit, contoh "
                         "<code>01102026</code>.", parse_mode="HTML",
                         reply_markup=kb_input("admin:kasbon_riwayat"))
        return
    await state.update_data(kasbon_mulai=tgl)
    await state.set_state(AdminStates.kasbon_rentang_selesai)
    await msg.answer(_teks_minta_kasbon_selesai(tgl), parse_mode="HTML",
                     reply_markup=kb_input("admin:kasbon_riwayat"))


@router.message(AdminStates.kasbon_rentang_selesai)
async def st_kasbon_rentang_selesai(msg: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(msg):
        return
    tgl = _parse_tgl_ketik(msg.text or "")
    if not tgl:
        await msg.answer("Format tanggal salah. Ketik 8 digit, contoh "
                         "<code>10102026</code>.", parse_mode="HTML",
                         reply_markup=kb_input("admin:kasbon_riwayat"))
        return
    data = await state.get_data()
    mulai = data.get("kasbon_mulai")
    if not mulai:
        await state.set_state(AdminStates.kasbon_rentang_mulai)
        await msg.answer(_teks_minta_kasbon_mulai(), parse_mode="HTML",
                         reply_markup=kb_input("admin:kasbon_riwayat"))
        return
    if mulai > tgl:
        await msg.answer(
            f"Tanggal akhir tidak boleh sebelum tanggal mulai "
            f"(<code>{_label_tgl(mulai)}</code>). Ketik ulang tanggal akhir:",
            parse_mode="HTML", reply_markup=kb_input("admin:kasbon_riwayat"))
        return
    await state.clear()
    await msg.answer(_teks_kasbon_rentang(mulai, tgl), parse_mode="HTML",
                     reply_markup=_kb_kasbon_riwayat("rentang"))


# ---------------- KOREKSI KASBON (ubah / hapus) ----------------
def _kb_kasbon_detail(kid: int, emp_id: str = "") -> InlineKeyboardMarkup:
    kembali = f"back:admin:kasbon_emp:{emp_id}" if emp_id else "back:admin:kasbon_riwayat"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💵 Ubah nominal", callback_data=f"kasbon:edit_nominal:{kid}"),
         InlineKeyboardButton(text="📝 Ubah keterangan", callback_data=f"kasbon:edit_reason:{kid}")],
        [InlineKeyboardButton(text="🗑️ Hapus kasbon", callback_data=f"kasbon:hapus:{kid}")],
        [InlineKeyboardButton(text="↩️ Kembali", callback_data=kembali)],
    ])


def _teks_kasbon_detail(k: dict) -> str:
    status_lbl = {"approved": "aktif", "pending": "menunggu", "settled": "lunas",
                  "rejected": "ditolak"}
    return (
        f"<b>Kasbon #{k['id']}</b>\n\n"
        f"Karyawan   : <b>{k['full_name'] or k['emp_id']}</b> (<code>{k['emp_id']}</code>)\n"
        f"Nominal    : <b>{fmt_rp(k['amount'])}</b>\n"
        f"Keterangan : {k['reason'] or '(kosong)'}\n"
        f"Tanggal    : {(k['created_at'] or '')[:16].replace('T', ' ')}\n"
        f"Status     : <b>{status_lbl.get(k['status'], k['status'])}</b>"
    )


async def _render_detail_kasbon(cb: CallbackQuery, kid: int) -> None:
    k = db.ambil_kasbon(kid)
    if not k:
        await _render(cb, f"Kasbon #{kid} tidak ditemukan.", kb_back("admin:kasbon_riwayat"))
        return
    kembali = (kb_back(f"admin:kasbon_emp:{k['emp_id']}") if k.get("emp_id")
               else kb_back("admin:kasbon_riwayat"))
    if k["status"] == "settled":
        await _render(cb, _teks_kasbon_detail(k) + "\n\n<i>Sudah dilunasi lewat gaji, "
                      "tidak bisa diubah atau dihapus.</i>", kembali)
        return
    await _render(cb, _teks_kasbon_detail(k) + "\n\nMau diapakan?",
                  _kb_kasbon_detail(kid, k.get("emp_id") or ""))


@router.callback_query(F.data.startswith("kasbon:rw:"))
async def cb_kasbon_detail(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render_detail_kasbon(cb, int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("kasbon:edit_nominal:"))
async def cb_kasbon_edit_nominal(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    kid = int(cb.data.split(":")[2])
    k = db.ambil_kasbon(kid)
    if not k or k["status"] == "settled":
        await cb.answer("Kasbon tidak bisa diubah.", show_alert=True)
        return
    await state.update_data(edit_kasbon_id=kid)
    await state.set_state(AdminStates.waiting_kasbon_edit_nominal)
    await _render(
        cb,
        f"<b>Ubah nominal kasbon #{kid}</b>\n"
        f"Karyawan : <b>{k['full_name'] or k['emp_id']}</b>\n"
        f"Nominal sekarang: <b>{fmt_rp(k['amount'])}</b>\n\n"
        "Ketik <b>nominal baru</b> (angka saja):",
        kb_input("admin:kasbon_riwayat"),
    )


@router.message(AdminStates.waiting_kasbon_edit_nominal)
async def msg_kasbon_edit_nominal(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    digits = "".join(ch for ch in (message.text or "") if ch.isdigit())
    if not digits or int(digits) <= 0:
        await message.answer("Nominal tidak valid. Masukkan angka lebih dari 0:",
                             reply_markup=kb_input("admin:kasbon_riwayat"))
        return
    data = await state.get_data()
    kid = int(data.get("edit_kasbon_id") or 0)
    ok, pesan = db.ubah_kasbon(kid, amount=int(digits))
    await state.clear()
    await message.answer(pesan, reply_markup=_kb_kembali_kasbon(kid), parse_mode="HTML")


@router.callback_query(F.data.startswith("kasbon:edit_reason:"))
async def cb_kasbon_edit_reason(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    kid = int(cb.data.split(":")[2])
    k = db.ambil_kasbon(kid)
    if not k or k["status"] == "settled":
        await cb.answer("Kasbon tidak bisa diubah.", show_alert=True)
        return
    await state.update_data(edit_kasbon_id=kid)
    await state.set_state(AdminStates.waiting_kasbon_edit_reason)
    await _render(
        cb,
        f"<b>Ubah keterangan kasbon #{kid}</b>\n"
        f"Keterangan sekarang: <i>{k['reason'] or '(kosong)'}</i>\n\n"
        "Ketik <b>keterangan baru</b>, atau tekan <b>⏭️ Lewati</b> untuk mengosongkan.",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⏭️ Kosongkan",
                                  callback_data="kasbon:skip_edit_reason")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
             InlineKeyboardButton(text="↩️ Kembali",
                                  callback_data="back:admin:kasbon_riwayat")],
        ]),
    )


@router.message(AdminStates.waiting_kasbon_edit_reason)
async def msg_kasbon_edit_reason(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    isi = (message.text or "").strip()
    if isi.lower() in ("-", "/skip", "skip", "kosong", "."):
        isi = ""
    data = await state.get_data()
    kid = int(data.get("edit_kasbon_id") or 0)
    ok, pesan = db.ubah_kasbon(kid, reason=isi)
    await state.clear()
    await message.answer(pesan, reply_markup=_kb_kembali_kasbon(kid), parse_mode="HTML")


@router.callback_query(F.data == "kasbon:skip_edit_reason")
async def cb_kasbon_skip_edit_reason(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        await state.clear()
        return
    data = await state.get_data()
    kid = int(data.get("edit_kasbon_id") or 0)
    await state.clear()
    if not kid:
        await cb.answer("Sesi koreksi sudah berakhir, buka ulang dari riwayat.", show_alert=True)
        return
    ok, pesan = db.ubah_kasbon(kid, reason="")
    await _render(cb, pesan, _kb_kembali_kasbon(kid))


@router.callback_query(F.data.startswith("kasbon:hapus:"))
async def cb_kasbon_konfirmasi_hapus(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    kid = int(cb.data.split(":")[2])
    k = db.ambil_kasbon(kid)
    if not k:
        await _render(cb, f"Kasbon #{kid} tidak ditemukan.", kb_back("admin:kasbon_riwayat"))
        return
    if k["status"] == "settled":
        await cb.answer("Kasbon sudah dilunasi, tidak bisa dihapus.", show_alert=True)
        return
    await _render(
        cb,
        f"<b>🗑️ Hapus kasbon #{kid}?</b>\n\n"
        f"Karyawan : <b>{k['full_name'] or k['emp_id']}</b>\n"
        f"Nominal  : <b>{fmt_rp(k['amount'])}</b>\n"
        f"Keterangan: {k['reason'] or '(kosong)'}\n\n"
        "Data yang dihapus tidak bisa dikembalikan.",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Ya, hapus", callback_data=f"kasbon:hapus_ya:{kid}")],
            [InlineKeyboardButton(text="↩️ Tidak, kembali", callback_data=f"kasbon:rw:{kid}")],
        ]),
    )


@router.callback_query(F.data.startswith("kasbon:hapus_ya:"))
async def cb_kasbon_hapus_ya(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    kid = int(cb.data.split(":")[2])
    k = db.ambil_kasbon(kid)
    eid = (k or {}).get("emp_id") or ""
    ok, pesan = db.hapus_kasbon(kid)
    await _render(cb, pesan, kb_back(f"admin:kasbon_emp:{eid}") if eid
                  else kb_back("admin:kasbon_riwayat"))


# ---------------- ABSEN MANUAL (ADMIN) ----------------
# Cadangan bila absen normal gagal: HP tertinggal, listrik mati, WiFi gangguan.
# Admin boleh mengetik jam sebenarnya, jadi telat input tidak membuat jam meleset.

def _parse_jam_admin(isi: str) -> Optional[str]:
    """'7', '730', '7:30', '07.30', '07:30:00' -> 'HH:MM:SS' (None bila invalid)."""
    teks = (isi or "").strip().replace(".", ":").replace(",", ":").replace(" ", "")
    if not teks:
        return None
    if ":" not in teks:
        if teks.isdigit() and len(teks) in (3, 4):
            teks = teks[:-2] + ":" + teks[-2:]
        elif teks.isdigit() and len(teks) <= 2:
            teks = teks + ":00"
        else:
            return None
    bagian = teks.split(":")
    if len(bagian) == 2:
        teks += ":00"
    try:
        j = time.fromisoformat(teks)
    except ValueError:
        return None
    return j.strftime("%H:%M:%S")


def _parse_tanggal_admin(isi: str) -> Optional[str]:
    from datetime import datetime as _dt
    teks = (isi or "").strip().replace("/", "-").replace(".", "-")
    for pola in ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y"):
        try:
            return _dt.strptime(teks, pola).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


async def _render_absen_manual(cb: CallbackQuery) -> None:
    hari = db.now_wib().strftime("%Y-%m-%d")
    baris = db.absen_satu_hari(hari)
    emps = db.list_employees(include_inactive=False)
    sudah = {r["emp_id"] for r in baris}
    libur_ids = {r["emp_id"] for r in db.libur_hari(hari)}
    if baris:
        daftar = "\n".join(
            f"• <code>{r['check_in_time'][:5]}</code> <b>{r['full_name']}</b>"
            + (" <i>(manual)</i>" if "KOREKSI ADMIN" in (r["mac_address_used"] or "") else "")
            for r in baris)
    else:
        daftar = "<i>Belum ada absen hari ini.</i>"
    await _render(
        cb,
        "<b>📝 Absen Manual</b>\n"
        f"{GARIS}\n"
        f"Tanggal : <b>{hari}</b> ({len(baris)}/{len(emps)} karyawan hadir)\n\n"
        f"{daftar}\n\n"
        "<i>Pakai bila karyawan lupa bawa HP, listrik/WiFi bermasalah, atau absen "
        "terlewat. Jam bisa diketik sesuai waktu sebenarnya; bonus "
        "GerCep/di bawah cutoff dihitung ulang otomatis.</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➕ Input Absen Manual", callback_data="admin:absen_manual_baru")],
            [InlineKeyboardButton(text="✏️ Koreksi / Hapus Absen Hari Ini",
                                  callback_data="admin:absen_manual_hari")],
            [InlineKeyboardButton(text="↩️ Input Manual", callback_data="admin:input_manual")],
        ]),
    )


# ---------------- INPUT MANUAL (absen, libur, lembur, kasbon) ----------------
# Satu pintu untuk semua input yang dikerjakan admin; tiap sub-menu tetap
# memakai handler lamanya (alur & validasi tidak diubah).
SUB_INPUT_MANUAL = {
    "absen": "📝 Input Absen",
    "libur": "🏖️ Input Libur",
    "lembur": "🌙 Input Lembur",
    "kasbon": "💳 Input Kasbon",
}


def _teks_input_manual() -> str:
    try:
        kas = db.ringkasan_kasbon()
        aktif = f"{fmt_rp(kas['aktif_total']).lstrip('+')} ({kas['orang_berutang']} karyawan)"
        kasbon_gagal = False
    except Exception:  # noqa: BLE001
        aktif = "-"
        kasbon_gagal = True
    try:
        lem = db.ringkasan_saldo_lembur()
    except Exception:  # noqa: BLE001
        lem = {"total": 0, "orang": 0}
    return (
        f"<b>📝 Input Manual</b>\n"
        f"{GARIS}\n"
        f"Kasbon aktif : <b>{aktif}</b>\n"
        f"Saldo lembur : <b>{fmt_rp(lem['total']).lstrip('+')}</b> ({lem['orang']} karyawan)\n\n"
        "Pilih jenis data yang mau diinput. Semua input di sini dicatat atas "
        "nama admin (ada jejak audit)."
    )


def _kb_input_manual() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=SUB_INPUT_MANUAL["absen"], callback_data="admin:absen_manual"),
            InlineKeyboardButton(text=SUB_INPUT_MANUAL["libur"], callback_data="admin:libur"),
        ],
        [
            InlineKeyboardButton(text=SUB_INPUT_MANUAL["lembur"], callback_data="admin:lembur"),
            InlineKeyboardButton(text=SUB_INPUT_MANUAL["kasbon"], callback_data="admin:kasbon"),
        ],
        [
            InlineKeyboardButton(text="✅ Persetujuan", callback_data="admin:persetujuan"),
        ],
        [
            InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home"),
        ],
    ])


@router.callback_query(F.data == "admin:input_manual")
async def cb_input_manual(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _teks_input_manual(), _kb_input_manual())


@router.callback_query(F.data == "admin:absen_manual")
async def cb_absen_manual(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render_absen_manual(cb)


@router.callback_query(F.data == "admin:absen_manual_baru")
async def cb_absen_manual_baru(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    await state.clear()
    hari = db.now_wib().strftime("%Y-%m-%d")
    sudah = {r["emp_id"] for r in db.absen_satu_hari(hari)}
    libur_ids = {r["emp_id"] for r in db.libur_hari(hari)}
    rows = []
    for e in db.list_employees(include_inactive=False):
        tanda = ""
        if e["emp_id"] in sudah:
            tanda = " • sudah absen"
        elif e["emp_id"] in libur_ids:
            tanda = " • libur"
        rows.append([InlineKeyboardButton(
            text=f"{e['emp_id']} · {e['full_name']}"[:38] + tanda,
            callback_data=f"admin:absen_manual_emp:{e['emp_id']}")])
    rows.append([InlineKeyboardButton(text="↩️ Absen Manual", callback_data="admin:absen_manual")])
    await _render(
        cb,
        "<b>➕ Input Absen Manual</b>\n"
        f"{GARIS}\n"
        "Pilih karyawan yang absennya dicatat/dikoreksi:",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("admin:absen_manual_emp:"))
async def cb_absen_manual_emp(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id)
    if not emp:
        await cb.answer("Karyawan tidak ditemukan.", show_alert=True)
        return
    await state.clear()
    await state.update_data(am_emp=emp_id, am_admin=adm["emp_id"])
    await state.set_state(AdminStates.waiting_absen_manual_tanggal)
    hari = db.now_wib().strftime("%Y-%m-%d")
    kemarin = (db.now_wib().date() - timedelta(days=1)).strftime("%Y-%m-%d")
    existing = {r["work_date"]: r for r in db.absen_satu_hari(hari)}
    ada = existing.get(hari)
    catatan = (f"Sudah ada absen hari ini pukul <b>{ada['check_in_time'][:5]}</b> "
               "— data akan <b>dikoreksi</b>.\n\n" if ada else "")
    await _render(
        cb,
        f"<b>Absen Manual — {emp['full_name']}</b> (<code>{emp_id}</code>)\n"
        f"{GARIS}\n"
        f"{catatan}"
        "Pilih <b>tanggal</b> absen:",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"📅 Hari ini ({hari})",
                                  callback_data=f"admin:am_tgl:{hari}"),
             InlineKeyboardButton(text=f"📅 Kemarin ({kemarin})",
                                  callback_data=f"admin:am_tgl:{kemarin}")],
            [InlineKeyboardButton(text="✍️ Tanggal lain (ketik)", callback_data="admin:am_tgl:manual")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
             InlineKeyboardButton(text="↩️ Absen Manual", callback_data="admin:absen_manual")],
        ]),
    )


@router.callback_query(F.data == "admin:am_tgl:manual")
async def cb_am_tgl_manual(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.set_state(AdminStates.waiting_absen_manual_tanggal)
    await _render(
        cb,
        "<b>Tanggal Absen</b>\n"
        f"{GARIS}\n"
        "Ketik tanggal dengan format <code>YYYY-MM-DD</code> (contoh <code>2026-11-26</code>).\n"
        "<i>Maksimal 31 hari ke belakang.</i>",
        kb_input("admin:absen_manual"),
    )


@router.message(AdminStates.waiting_absen_manual_tanggal)
async def msg_am_tanggal(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    tgl = _parse_tanggal_admin(message.text or "")
    if not tgl:
        await message.answer("Tanggal tidak valid. Contoh: <code>2026-11-26</code>",
                             reply_markup=kb_input("admin:absen_manual"), parse_mode="HTML")
        return
    await _lanjut_jam_admin(message, state, tgl)


@router.callback_query(F.data.startswith("admin:am_tgl:"))
async def cb_am_tgl(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    tgl = cb.data.split(":", 2)[2]
    if tgl != "manual":
        await _lanjut_jam_admin(cb, state, tgl)


async def _lanjut_jam_admin(target, state: FSMContext, tanggal: str) -> None:
    data = await state.get_data()
    cek_ok, cek_pesan = db.validasi_tanggal_absen_manual(data.get("am_emp") or "", tanggal)
    if not cek_ok:
        if isinstance(target, CallbackQuery):
            await target.answer(cek_pesan[:180], show_alert=True)
        else:
            await target.answer(cek_pesan)
    emp_id = data.get("am_emp")
    if not emp_id:
        teks = "Sesi input berakhir. Ulangi dari menu Absen Manual."
        if isinstance(target, CallbackQuery):
            await target.answer(teks, show_alert=True)
        else:
            await target.answer(teks)
        return
    await state.update_data(am_tgl=tanggal)
    await state.set_state(AdminStates.waiting_absen_manual_jam)
    emp = db.get_employee_by_id(emp_id) or {}
    sekarang = db.now_wib().strftime("%H:%M")
    saran = []
    for label, jam in (("07:50", "07:50"), ("08:00", "08:00"), (f"{sekarang}", sekarang)):
        saran.append(InlineKeyboardButton(text=f"🕐 {label}",
                                          callback_data=f"admin:am_jam:{jam}"))
    teks = (
        f"<b>Jam Absen — {emp.get('full_name', emp_id)}</b>\n"
        f"{GARIS}\n"
        f"Tanggal: <b>{tanggal}</b>\n\n"
        "Ketik <b>jam masuk sebenarnya</b> (WIB), contoh <code>07:55</code>, "
        "<code>0755</code>, atau <code>7.55</code>.\n"
        "<i>Bonus dihitung dari jam ini, bukan jam sekarang.</i>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        saran,
        [InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
         InlineKeyboardButton(text="↩️ Absen Manual", callback_data="admin:absen_manual")],
    ])
    await _render(target, teks, kb)


@router.callback_query(F.data.startswith("admin:am_jam:"))
async def cb_am_jam(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _lanjut_alasan_admin(cb, state, cb.data.split(":", 2)[2])


@router.message(AdminStates.waiting_absen_manual_jam)
async def msg_am_jam(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    jam = _parse_jam_admin(message.text or "")
    if not jam:
        await message.answer(
            "Jam tidak valid. Contoh: <code>07:55</code> atau <code>0755</code>",
            reply_markup=kb_input("admin:absen_manual"), parse_mode="HTML")
        return
    await _lanjut_alasan_admin(message, state, jam)


async def _lanjut_alasan_admin(target, state: FSMContext, jam: str) -> None:
    data = await state.get_data()
    emp_id = data.get("am_emp")
    tanggal = data.get("am_tgl")
    if not emp_id or not tanggal:
        teks = "Sesi input berakhir. Ulangi dari menu Absen Manual."
        if isinstance(target, CallbackQuery):
            await target.answer(teks, show_alert=True)
        else:
            await target.answer(teks)
        return
    await state.update_data(am_jam=jam)
    await state.set_state(AdminStates.waiting_absen_manual_alasan)
    emp = db.get_employee_by_id(emp_id) or {}
    await _render(
        target,
        f"<b>Keterangan Absen Manual</b>\n"
        f"{GARIS}\n"
        f"{emp.get('full_name', emp_id)} — {tanggal} pukul <b>{jam[:5]}</b> WIB\n\n"
        "Ketik <b>alasan</b> singkat (contoh: <code>HP tertinggal</code>, "
        "<code>listrik mati</code>).\n"
        "<i>Alasan tersimpan di riwayat audit.</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⏭️ Kosongkan", callback_data="admin:am_skip_alasan")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="input:batal"),
             InlineKeyboardButton(text="↩️ Absen Manual", callback_data="admin:absen_manual")],
        ]),
    )


@router.callback_query(F.data == "admin:am_skip_alasan")
async def cb_am_skip_alasan(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _simpan_absen_manual(cb, state, "")


@router.message(AdminStates.waiting_absen_manual_alasan)
async def msg_am_alasan(message: Message, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(message)
    if not adm:
        await state.clear()
        return
    await _simpan_absen_manual(message, state, (message.text or "").strip())


async def _simpan_absen_manual(target, state: FSMContext, alasan: str) -> None:
    data = await state.get_data()
    admin_emp = data.get("am_admin") or ""
    emp_id = data.get("am_emp")
    tanggal = data.get("am_tgl")
    jam = data.get("am_jam")
    await state.clear()
    if not (emp_id and tanggal and jam):
        teks = "Sesi input berakhir. Ulangi dari menu Absen Manual."
        if isinstance(target, CallbackQuery):
            await target.answer(teks, show_alert=True)
        else:
            await target.answer(teks)
        return
    ok, pesan, detail = db.catat_absen_manual(emp_id, tanggal, jam, admin_emp, alasan)
    if not ok:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔁 Ulangi", callback_data="admin:absen_manual_baru")],
            [InlineKeyboardButton(text="↩️ Absen Manual", callback_data="admin:absen_manual")],
        ])
    else:
        tanda = []
        if detail["bonus_awarded"]:
            tanda.append(f"bonus {fmt_rp(detail['bonus_awarded']).lstrip('+')}")
        if detail["is_first_arrival"]:
            tanda.append("terpagi")
        if detail["koreksi"]:
            tanda.append(f"sebelumnya {fmt_rp(detail['bonus_lama']).lstrip('+')}")
        pesan = (f"✅ <b>{pesan}</b>\n"
                 + (f"<i>{' · '.join(tanda)}</i>\n" if tanda else "")
                 + (f"Keterangan: {alasan}\n" if alasan else "")
                 + "\n<i>Data langsung tampil di rekap & channel.</i>")
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➕ Absen Manual Lagi",
                                  callback_data="admin:absen_manual_baru")],
            [InlineKeyboardButton(text="↩️ Absen Manual", callback_data="admin:absen_manual")],
        ])
    await _render(target, pesan, kb)


async def _render_koreksi_absen(cb: CallbackQuery, tanggal: str) -> None:
    baris = db.absen_satu_hari(tanggal)
    rows = []
    for r in baris:
        rows.append([InlineKeyboardButton(
            text=f"✏️ {r['check_in_time'][:5]} · {r['full_name']}"[:40],
            callback_data=f"admin:am_edit:{r['emp_id']}")])
        rows.append([InlineKeyboardButton(
            text=f"🗑️ Hapus {r['check_in_time'][:5]} · {r['full_name']}"[:40],
            callback_data=f"admin:am_hapus:{r['id']}")])
    rows.append([InlineKeyboardButton(text="↩️ Absen Manual", callback_data="admin:absen_manual")])
    teks = (f"<b>✏️ Koreksi Absen — {tanggal}</b>\n{GARIS}\n"
            + (f"{len(baris)} data absen. Pilih yang ingin dikoreksi/dihapus:"
               if baris else "<i>Belum ada absen pada tanggal ini.</i>"))
    await _render(cb, teks, InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data == "admin:absen_manual_hari")
async def cb_absen_manual_hari(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render_koreksi_absen(cb, db.now_wib().strftime("%Y-%m-%d"))


@router.callback_query(F.data.startswith("admin:am_edit:"))
async def cb_am_edit(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    emp_id = cb.data.split(":")[2]
    emp = db.get_employee_by_id(emp_id) or {}
    await state.clear()
    await state.update_data(am_emp=emp_id, am_tgl=db.now_wib().strftime("%Y-%m-%d"))
    await state.set_state(AdminStates.waiting_absen_manual_jam)
    await _render(
        cb,
        f"<b>Koreksi Absen — {emp.get('full_name', emp_id)}</b>\n{GARIS}\n"
        "Ketik <b>jam yang benar</b> (contoh <code>07:55</code>):",
        kb_input("admin:absen_manual"),
    )


@router.callback_query(F.data.startswith("admin:am_hapus:"))
async def cb_am_hapus(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    att_id = int(cb.data.split(":")[2])
    ok, pesan = db.hapus_absen_manual(att_id, adm["emp_id"], "hapus dari bot admin")
    await cb.answer(pesan[:180], show_alert=not ok)
    await _render_absen_manual(cb)


# ---------------- LEMBUR (HARIAN) ----------------
# Lembur = tambahan 1 hari kerja malam, bukan per jam. Nominal dari lembur_rules.
# Alur mirip libur: karyawan pilih "lembur hari ini"/"lembur besok", admin & channel
# dapat notifikasi, dan pukul 21:00 admin ditanya tunai atau masuk saldo lembur.

async def ganti_pesan_lembur(bot: Bot, teks: str):
    """Ganti satu pesan status lembur di channel (supaya channel tidak penuh)."""
    lama = db.get_channel_libur(kunci="lembur")
    if lama and lama.get("channel_msg_id"):
        try:
            await bot.delete_message(CHANNEL_ID, int(lama["channel_msg_id"]))
        except Exception:  # noqa: BLE001
            pass
        db.clear_channel_libur(kunci="lembur")
    pesan = await kirim_channel(bot, teks)
    return getattr(pesan, "message_id", None)


def _teks_status_lembur(tanggal: str) -> str:
    rows = db.lembur_hari(tanggal)
    if not rows:
        return ""
    nama = ", ".join(r["full_name"] for r in rows)
    hari = nama_hari_id(datetime.strptime(tanggal, "%Y-%m-%d").date())
    return f"🌙 Lembur {hari} {tanggal}: {nama}"


def _kb_lembur(emp: Dict[str, Any]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🌙 Lembur Hari Ini", callback_data="lembur:klik:today"),
                InlineKeyboardButton(text="🌙 Lembur Besok", callback_data="lembur:klik:tomorrow"),
            ],
            [
                InlineKeyboardButton(text="🔁 Libur → Lembur", callback_data="lembur:ganti"),
                InlineKeyboardButton(text="📜 Riwayat Lembur", callback_data="lembur:riwayat"),
            ],
            [InlineKeyboardButton(text="↩️ Kembali", callback_data="back:home")],
        ]
    )


@router.callback_query(F.data == "menu:lembur")
async def cb_menu_lembur(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    now = db.now_wib()
    hari, besok = now.strftime("%Y-%m-%d"), (now.date() + timedelta(days=1)).strftime("%Y-%m-%d")
    saya_hari = db.lembur_pada(emp["emp_id"], hari)
    saya_besok = db.lembur_pada(emp["emp_id"], besok)
    saldo = db.saldo_lembur_emp(emp["emp_id"])
    rules = db.get_lembur_rules()

    def status(r, kata):
        if not r or r.get("status") != "AKTIF":
            return f"{kata}: <i>belum lembur</i>"
        bayar = {"BELUM": "menunggu keputusan", "TUNAI": "dibayar tunai",
                 "SALDO": "masuk saldo lembur"}.get(r["dibayar"], r["dibayar"])
        return f"{kata}: <b>lembur</b> <i>({bayar})</i>"

    libur_saya = db.emp_libur_pada(emp["emp_id"], hari)
    boleh_ganti = (bool(libur_saya)
                   and now.time() < time.fromisoformat(rules.get("batas_ganti") or "10:00:00"))
    await _render(
        cb,
        "<b>🌙 Lembur</b>\n"
        f"{GARIS}\n"
        f"{status(saya_hari, 'Hari ini')}\n"
        f"{status(saya_besok, f'Besok ({nama_hari_id(now.date() + timedelta(days=1))})')}\n\n"
        f"Nominal lembur : <b>{fmt_rp(rules.get('nominal') or 0)}</b> / hari\n"
        f"Saldo lembur   : <b>{fmt_rp(saldo)}</b>\n\n"
        "<i>Lembur dihitung per hari (bukan per jam). Bonus Absen OnTime/GerCep tetap "
        "berjalan seperti biasa.</i>"
        + (f"\n\n<i>Anda tercatat libur hari ini — masih bisa diubah menjadi lembur "
           f"sampai pukul {(rules.get('batas_ganti') or '10:00')[:5]} WIB.</i>"
           if boleh_ganti else ""),
        _kb_lembur(emp),
    )


@router.callback_query(F.data.startswith("lembur:klik:"))
async def cb_lembur_klik(cb: CallbackQuery) -> None:
    """Langkah 1: konfirmasi dulu, belum menyimpan."""
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    mode = cb.data.split(":")[2]
    now = db.now_wib()
    target = now.date() if mode == "today" else now.date() + timedelta(days=1)
    d_str = target.strftime("%Y-%m-%d")
    rules = db.get_lembur_rules()

    ada = db.lembur_pada(emp["emp_id"], d_str)
    if ada and ada["status"] == "AKTIF":
        await _render(cb, (f"Anda sudah tercatat <b>lembur</b> pada <b>{d_str}</b> "
                           f"({nama_hari_id(target)})."), kb_back("menu:lembur"))
        return
    libur = db.emp_libur_pada(emp["emp_id"], d_str)
    if libur:
        await _render(cb, (f"Anda tercatat <b>libur</b> pada {d_str}. "
                           "Gunakan tombol <b>🔁 Libur → Lembur</b> (khusus hari ini, "
                           f"sebelum {(rules.get('batas_ganti') or '10:00')[:5]} WIB)."),
                      kb_back("menu:lembur"))
        return

    judul = "🌙 Lembur Hari Ini" if mode == "today" else "🌙 Lembur Besok"
    rinci = (f"Tanggal : <code>{d_str}</code> ({nama_hari_id(target)})\n"
             f"Nominal : <b>{fmt_rp(rules.get('nominal') or 0)}</b> / hari")
    await _render(
        cb,
        f"<b>{judul}</b>\n"
        f"{GARIS}\n"
        f"Nama    : <b>{emp['full_name']}</b>\n"
        f"{rinci}\n\n"
        "<b>Yakin ingin mengajukan lembur?</b>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Iya, Ajukan Lembur",
                                  callback_data=f"lembur:ya:{mode}")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="lembur:batal")],
        ]),
    )


@router.callback_query(F.data == "lembur:batal")
async def cb_lembur_batal(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    await _render(cb, "Pengajuan lembur dibatalkan.", kb_back("menu:lembur"))


@router.callback_query(F.data.startswith("lembur:ya:"))
async def cb_lembur_ya(cb: CallbackQuery) -> None:
    """Langkah 2: simpan lembur + notifikasi ke channel dan ke admin."""
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    mode = cb.data.split(":")[2]
    now = db.now_wib()
    target = now.date() if mode == "today" else now.date() + timedelta(days=1)
    d_str = target.strftime("%Y-%m-%d")
    ok, pesan = db.catat_lembur(emp["emp_id"], d_str,
                                "lembur hari ini" if mode == "today" else "lembur besok")
    if not ok:
        await _render(cb, pesan, kb_back("menu:lembur"))
        return

    nama = emp["full_name"]
    nominal = db.get_lembur_rules().get("nominal") or 0
    kata = "Hari ini" if mode == "today" else "Besok " + nama_hari_id(target)
    teks_ch = _teks_status_lembur(d_str) or f"🌙 Lembur {d_str}: {nama}"
    msg_id = await ganti_pesan_lembur(cb.bot, teks_ch)
    db.set_channel_libur(emp["emp_id"], d_str, "LEMBUR", msg_id, kunci="lembur")

    await kirim_ke_admin(
        cb.bot,
        "<b>🌙 Pengajuan Lembur</b>\n"
        f"{GARIS}\n"
        f"Karyawan : <b>{nama}</b> ({emp['emp_id']})\n"
        f"Tanggal  : <b>{d_str}</b> ({nama_hari_id(target)})\n"
        f"Nominal  : <b>{fmt_rp(nominal)}</b> (lembur harian)\n\n"
        "<i>Pukul 21:00 bot akan menanyakan: tunai atau masuk saldo lembur.</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🌙 Menu Lembur", callback_data="admin:lembur")]]),
    )
    pesan += ("\n\n<i>Notifikasi sudah dikirim ke channel dan admin.</i>"
              + ("" if mode == "today" else
                 "\n<i>Lembur besok otomatis diumumkan pukul 00:00.</i>"))
    await _render(cb, pesan, kb_back("menu:lembur"))


@router.callback_query(F.data == "lembur:ganti")
async def cb_lembur_ganti(cb: CallbackQuery) -> None:
    """Karyawan mengubah libur hari ini menjadi lembur (maks pukul 10:00 WIB)."""
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    now = db.now_wib()
    hari = now.strftime("%Y-%m-%d")
    rules = db.get_lembur_rules()
    batas = (rules.get("batas_ganti") or "10:00")[:5]
    libur = db.emp_libur_pada(emp["emp_id"], hari)
    if not libur:
        await _render(cb, f"Anda tidak tercatat libur hari ini ({hari}).",
                      kb_back("menu:lembur"))
        return
    if now.time() >= time.fromisoformat(rules.get("batas_ganti") or "10:00:00"):
        await _render(cb, (f"Batas ubah libur menjadi lembur sudah lewat "
                           f"(pukul {batas} WIB)."), kb_back("menu:lembur"))
        return
    await _render(
        cb,
        "<b>🔁 Ubah Libur Menjadi Lembur</b>\n"
        f"{GARIS}\n"
        f"Nama    : <b>{emp['full_name']}</b>\n"
        f"Tanggal : <code>{hari}</code> ({nama_hari_id(now.date())})\n"
        f"Nominal : <b>{fmt_rp(rules.get('nominal') or 0)}</b> / hari\n\n"
        f"Status libur Anda hari ini akan <b>dibatalkan</b> dan berubah menjadi "
        f"lembur. Perubahan hanya bisa sampai pukul <b>{batas} WIB</b>.\n\n"
        "<b>Lanjutkan?</b>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Ya, Ubah Jadi Lembur",
                                  callback_data="lembur:ganti_ya:today")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="back:home")],
        ]),
    )


@router.callback_query(F.data.startswith("lembur:ganti_ya:"))
async def cb_lembur_ganti_ya(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    hari = db.now_wib().strftime("%Y-%m-%d")
    ok, pesan = db.ubah_libur_jadi_lembur(emp["emp_id"], hari)
    if not ok:
        await _render(cb, pesan, kb_back("menu:lembur"))
        return
    teks_ch = _teks_status_lembur(hari) or f"🌙 Lembur {hari}: {emp['full_name']}"
    msg_id = await ganti_pesan_lembur(cb.bot, teks_ch)
    db.set_channel_libur(emp["emp_id"], hari, "LEMBUR", msg_id, kunci="lembur")
    await kirim_ke_admin(
        cb.bot,
        "<b>🔁 Libur diganti Lembur</b>\n"
        f"{GARIS}\n"
        f"Karyawan : <b>{emp['full_name']}</b> ({emp['emp_id']})\n"
        f"Tanggal  : <b>{hari}</b>\n\n"
        "<i>Status libur dibatalkan, karyawan masuk lembur hari ini.</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🌙 Menu Lembur", callback_data="admin:lembur")]]),
    )
    await _render(cb, pesan + "\n\n<i>Channel dan admin sudah diberi tahu.</i>",
                  kb_back("menu:lembur"))


@router.callback_query(F.data == "lembur:riwayat")
async def cb_lembur_riwayat(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    rows = db.riwayat_lembur_emp(emp["emp_id"], 30)
    saldo = db.saldo_lembur_emp(emp["emp_id"])
    if not rows:
        teks = (f"<b>📜 Riwayat Lembur</b>\n{GARIS}\n"
                "<i>Belum ada riwayat lembur.</i>")
    else:
        bayar_lbl = {"BELUM": "menunggu", "TUNAI": "tunai", "SALDO": "saldo"}
        baris = [f"• <code>{r['lembur_date']}</code> — {fmt_rp(r['nominal'])} "
                 f"[{bayar_lbl.get(r['dibayar'], r['dibayar'])}]" for r in rows]
        teks = (f"<b>📜 Riwayat Lembur</b>\n{GARIS}\n"
                f"Total: <b>{len(rows)}</b> hari\n"
                f"Saldo lembur belum dibayar: <b>{fmt_rp(saldo)}</b>\n\n"
                + "\n".join(baris))
    await _render(cb, teks, kb_back("menu:lembur"))


@router.callback_query(F.data == "lembur:hari_ini_siapa")
async def cb_lembur_siapa(cb: CallbackQuery) -> None:
    emp = await _get_emp_or_notify(cb)
    if not emp:
        return
    hari = db.now_wib().strftime("%Y-%m-%d")
    rows = db.lembur_hari(hari)
    kepala = f"<b>🌙 Siapa Lembur Hari Ini?</b>\n{GARIS}\n<code>{hari}</code>\n\n"
    teks = kepala + ("\n".join(f"• <b>{r['full_name']}</b> ({r['emp_id']})"
                                for r in rows) if rows
                     else "<i>Tidak ada karyawan lembur hari ini.</i>")
    await _render(cb, teks, kb_back("menu:lembur"))


# ---------- Sisi ADMIN ----------
async def _render_lembur_admin(cb: CallbackQuery) -> None:
    hari = db.now_wib().strftime("%Y-%m-%d")
    besok = (db.now_wib().date() + timedelta(days=1)).strftime("%Y-%m-%d")
    rows_h = db.lembur_hari(hari)
    rows_b = db.lembur_hari(besok)
    dial = db.lembur_dibayar_hari(hari)
    saldo = db.ringkasan_saldo_lembur()
    belum = db.lembur_menunggu_keputusan(hari)
    rules = db.get_lembur_rules()

    def daftar(rows, kosong):
        if not rows:
            return f"<i>{kosong}</i>"
        lbl = {"BELUM": "belum diputuskan", "TUNAI": "tunai", "SALDO": "saldo"}
        return "\n".join(f"• <b>{r['full_name']}</b> — {fmt_rp(r['nominal'])} "
                         f"<i>({lbl.get(r['dibayar'], r['dibayar'])})</i>" for r in rows)

    kb_rows = [
        [InlineKeyboardButton(text="➕ Input Lembur", callback_data="admin:lembur_baru")],
    ]
    if belum:
        kb_rows.append([InlineKeyboardButton(
            text=f"💬 Putuskan Pembayaran ({len(belum)})",
            callback_data="admin:lembur_putuskan")])
    kb_rows.append([InlineKeyboardButton(text="💵 Saldo Lembur", callback_data="admin:lembur_saldo")])
    kb_rows.append([InlineKeyboardButton(text="⚙️ Nominal & Batas Jam",
                                         callback_data="admin:lembur_aturan")])
    kb_rows.append([InlineKeyboardButton(text="↩️ Input Manual", callback_data="admin:input_manual")])
    await _render(
        cb,
        "<b>🌙 Lembur Harian</b>\n"
        f"{GARIS}\n"
        f"Nominal      : <b>{fmt_rp(rules.get('nominal') or 0)}</b> / hari\n"
        f"Saldo lembur : <b>{fmt_rp(saldo['total'])}</b> ({saldo['orang']} karyawan)\n\n"
        f"<b>Lembur hari ini ({hari})</b>\n{daftar(rows_h, 'belum ada')}\n\n"
        f"<b>Lembur besok ({besok})</b>\n{daftar(rows_b, 'belum ada')}\n"
        + (f"\n<b>Dibayar tunai hari ini:</b> {len(dial)} × {fmt_rp(rules.get('nominal') or 0)}"
           if dial else ""),
        InlineKeyboardMarkup(inline_keyboard=kb_rows),
    )


@router.callback_query(F.data == "admin:lembur")
async def cb_admin_lembur(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render_lembur_admin(cb)


@router.callback_query(F.data == "admin:lembur_baru")
async def cb_lembur_admin_baru(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    emp_ids = [e["emp_id"] for e in db.list_employees(include_inactive=False)]
    await state.update_data(lembur_ids=emp_ids, lembur_pilih="")
    await _render_pilih_lembur(cb, state)


async def _render_pilih_lembur(target, state: FSMContext) -> None:
    data = await state.get_data()
    ids = data.get("lembur_ids") or []
    pilih = set(data.get("lembur_pilih") or "")
    hari = db.now_wib().strftime("%Y-%m-%d")
    sudah = {r["emp_id"] for r in db.lembur_hari(hari)}
    tombol = []
    for eid in ids:
        emp = db.get_employee_by_id(eid) or {}
        tanda = "✓ " if eid in pilih else ""
        if eid in sudah:
            tanda += "• sudah lembur "
        tombol.append(InlineKeyboardButton(
            text=f"{tanda}{eid} · {emp.get('full_name', '')}"[:40],
            callback_data=f"admin:lembur_pilih:{eid}"))
    # dua kolom supaya ringkas
    kb_rows = [tombol[i:i + 2] for i in range(0, len(tombol), 2)]
    kb_rows.append([InlineKeyboardButton(text="✅ Simpan Terpilih",
                                         callback_data="admin:lembur_simpan")])
    kb_rows.append([InlineKeyboardButton(text="↩️ Lembur", callback_data="admin:lembur")])
    teks = ("<b>➕ Input Lembur — Hari Ini</b>\n"
            f"{GARIS}\n"
            f"Tanggal: <code>{hari}</code>\n\n"
            "Tekan nama untuk memilih (bisa lebih dari satu orang), lalu "
            "<b>✅ Simpan Terpilih</b>.")
    await _render(target, teks, InlineKeyboardMarkup(inline_keyboard=kb_rows))


@router.callback_query(F.data.startswith("admin:lembur_pilih:"))
async def cb_lembur_admin_pilih(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    eid = cb.data.split(":")[2]
    data = await state.get_data()
    pilih = set(data.get("lembur_pilih") or "")
    if eid in pilih:
        pilih.discard(eid)
    else:
        pilih.add(eid)
    await state.update_data(lembur_pilih=sorted(pilih))
    await _render_pilih_lembur(cb, state)


@router.callback_query(F.data == "admin:lembur_simpan")
async def cb_lembur_admin_simpan(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    data = await state.get_data()
    pilih = data.get("lembur_pilih") or []
    await state.clear()
    if not pilih:
        await cb.answer("Belum ada nama yang dipilih.", show_alert=True)
        await _render_lembur_admin(cb)
        return
    hari = db.now_wib().strftime("%Y-%m-%d")
    hasil, gagal = [], []
    for eid in pilih:
        ok, pesan = db.catat_lembur(eid, hari, "input admin")
        (hasil if ok else gagal).append(pesan if ok else f"{eid}: {pesan}")
    teks_ch = _teks_status_lembur(hari)
    if hasil and teks_ch:
        msg_id = await ganti_pesan_lembur(cb.bot, teks_ch)
        db.set_channel_libur(pilih[0], hari, "LEMBUR", msg_id, kunci="lembur")
    await _render(
        cb,
        f"<b>✅ Input Lembur Selesai</b>\n{GARIS}\n"
        + (f"Tercatat: <b>{len(hasil)}</b> karyawan\n" if hasil else "")
        + ("\n".join(gagal) if gagal else "")
        + "\n\n<i>Pukul 21:00 bot menanyakan tunai atau masuk saldo.</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ Lembur", callback_data="admin:lembur")]]),
    )


async def _render_putuskan(cb: CallbackQuery, lembur_id: Optional[int] = None) -> None:
    hari = db.now_wib().strftime("%Y-%m-%d")
    if not lembur_id:
        rows = db.lembur_menunggu_keputusan(hari)
        kb = InlineKeyboardMarkup(inline_keyboard=(
            [[InlineKeyboardButton(text=f"{r['full_name']} — {fmt_rp(r['nominal'])}",
                                   callback_data=f"admin:lembur_putuskan:{r['id']}")]
             for r in rows]
            + [[InlineKeyboardButton(text="↩️ Lembur", callback_data="admin:lembur")]]))
        teks = (f"<b>💬 Putuskan Pembayaran Lembur</b>\n{GARIS}\n"
                f"Tanggal: <code>{hari}</code>\n\n"
                + ("Pilih karyawan:" if rows else "<i>Tidak ada lembur yang menunggu.</i>"))
        await _render(cb, teks, kb)
        return
    l = db.lembur_pada_id(lembur_id) if hasattr(db, "lembur_pada_id") else None
    if not l:
        with db.get_conn() as conn:
            r = conn.execute(
                "SELECT l.*, e.full_name FROM lembur l JOIN employees e ON e.emp_id=l.emp_id "
                "WHERE l.id = ?", (lembur_id,)).fetchone()
            l = dict(r) if r else None
    if not l:
        await cb.answer("Data lembur tidak ditemukan.", show_alert=True)
        return
    await _render(
        cb,
        "<b>💬 Uang Lembur</b>\n"
        f"{GARIS}\n"
        f"Karyawan : <b>{l['full_name']}</b> ({l['emp_id']})\n"
        f"Tanggal  : <b>{l['lembur_date']}</b>\n"
        f"Nominal  : <b>{fmt_rp(l['nominal'])}</b>\n\n"
        f"Uang Lembur \"{l['full_name']}\" di kasih sekarang atau masuk saldo lembur?",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💵 Sekarang (Tunai)",
                                  callback_data=f"lembur:bayar:TUNAI:{l['id']}")],
            [InlineKeyboardButton(text="🏦 Masuk Saldo Lembur",
                                  callback_data=f"lembur:bayar:SALDO:{l['id']}")],
            [InlineKeyboardButton(text="↩️ Lembur", callback_data="admin:lembur")],
        ]),
    )


@router.callback_query(F.data == "admin:lembur_putuskan")
async def cb_lembur_putuskan(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render_putuskan(cb)


@router.callback_query(F.data.startswith("admin:lembur_putuskan:"))
async def cb_lembur_putuskan_satu(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render_putuskan(cb, int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("lembur:bayar:"))
async def cb_lembur_bayar(cb: CallbackQuery) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    _, _, mode, lid = cb.data.split(":")
    ok, pesan, data = db.putuskan_pembayaran_lembur(int(lid), mode, adm["emp_id"])
    if not ok:
        await cb.answer(pesan[:180], show_alert=True)
        await _render_lembur_admin(cb)
        return
    # Kabari karyawan bila punya Telegram.
    emp = db.get_employee_by_id(data["emp_id"]) or {}
    if emp.get("telegram_id"):
        try:
            await cb.bot.send_message(
                int(emp["telegram_id"]),
                ("💵 <b>Lembur dibayar tunai</b>\n" if mode == "TUNAI"
                 else "🏦 <b>Lembur masuk saldo</b>\n")
                + f"{GARIS}\nTanggal : <b>{data['lembur_date']}</b>\n"
                f"Nominal : <b>{fmt_rp(data['nominal'])}</b>\n\n"
                + ("<i>Uang lembur sudah diterima.</i>" if mode == "TUNAI"
                   else "<i>Akan dibayar bersama gajian.</i>"),
                parse_mode="HTML",
            )
        except Exception:  # noqa: BLE001
            pass
    await cb.answer("Tersimpan")
    await _render_lembur_admin(cb)


@router.callback_query(F.data == "admin:lembur_saldo")
async def cb_lembur_saldo(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    rows = db.rincian_saldo_lembur()
    total = db.ringkasan_saldo_lembur()
    if rows:
        baris = "\n".join(f"• <b>{r['full_name']}</b> ({r['emp_id']}) — "
                          f"{fmt_rp(r['total'])} ({r['hari']} hari)" for r in rows)
    else:
        baris = "<i>Belum ada saldo lembur.</i>"
    await _render(
        cb,
        "<b>💵 Saldo Lembur</b>\n"
        f"{GARIS}\n"
        f"Total : <b>{fmt_rp(total['total'])}</b>\n"
        f"Orang : <b>{total['orang']}</b>\n\n"
        f"{baris}\n\n"
        "<i>Saldo lembur ikut dibayar saat gaji diserahkan, lalu otomatis "
        "dikembalikan ke nol.</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📈 Laporan Lembur", callback_data="lap:jenis:lembur")],
            [InlineKeyboardButton(text="↩️ Lembur", callback_data="admin:lembur")]]),
    )


@router.callback_query(F.data == "admin:lembur_aturan")
async def cb_lembur_aturan(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    r = db.get_lembur_rules()
    await _render(
        cb,
        "<b>⚙️ Aturan Lembur</b>\n"
        f"{GARIS}\n"
        f"Nominal per hari      : <b>{fmt_rp(r.get('nominal') or 0)}</b>\n"
        f"Batas libur→lembur    : <b>{(r.get('batas_ganti') or '10:00:00')[:5]} WIB</b>\n"
        f"Jam tanya admin       : <b>{(r.get('jam_tanya') or '21:00:00')[:5]} WIB</b>\n\n"
        "<i>Lembur dihitung per hari, bukan per jam.</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💵 Ubah Nominal", callback_data="admin:lembur_nominal")],
            [InlineKeyboardButton(text="⏰ Ubah Batas Libur→Lembur", callback_data="admin:lembur_batas")],
            [InlineKeyboardButton(text="↩️ Lembur", callback_data="admin:lembur")]]),
    )


@router.callback_query(F.data == "admin:lembur_nominal")
async def cb_lembur_nominal(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.set_state(AdminStates.waiting_lembur_nominal)
    r = db.get_lembur_rules()
    await _render(
        cb,
        f"<b>Nominal Lembur Sekarang</b>: {fmt_rp(r.get('nominal') or 0)}\n\n"
        "Ketik <b>nominal baru per hari</b> (angka saja, contoh <code>50000</code>):",
        kb_input("admin:lembur_aturan"),
    )


@router.message(AdminStates.waiting_lembur_nominal)
async def msg_lembur_nominal(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    digits = "".join(ch for ch in (message.text or "") if ch.isdigit())
    if not digits:
        await message.answer("Nominal tidak valid. Masukkan angka:",
                             reply_markup=kb_input("admin:lembur_aturan"))
        return
    db.simpan_lembur_rules(nominal=int(digits))
    await state.clear()
    await message.answer(f"Nominal lembur diubah menjadi <b>{fmt_rp(int(digits))}</b> / hari.",
                         reply_markup=kb_back("admin:lembur_aturan"), parse_mode="HTML")


@router.callback_query(F.data == "admin:lembur_batas")
async def cb_lembur_batas(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.set_state(AdminStates.waiting_lembur_batas)
    r = db.get_lembur_rules()
    await _render(
        cb,
        f"<b>Batas Ubah Libur → Lembur</b>\n{GARIS}\n"
        f"Sekarang: <b>{(r.get('batas_ganti') or '10:00:00')[:5]} WIB</b>\n\n"
        "Ketik jam batas baru (contoh <code>10:00</code>):",
        kb_input("admin:lembur_aturan"),
    )


@router.message(AdminStates.waiting_lembur_batas)
async def msg_lembur_batas(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    jam = _parse_jam_admin(message.text or "")
    if not jam:
        await message.answer("Jam tidak valid. Contoh <code>10:00</code>:",
                             reply_markup=kb_input("admin:lembur_aturan"), parse_mode="HTML")
        return
    db.simpan_lembur_rules(batas_ganti=jam)
    await state.clear()
    await message.answer(f"Batas ubah libur→lembur sekarang <b>{jam[:5]} WIB</b>.",
                         reply_markup=kb_back("admin:lembur_aturan"), parse_mode="HTML")


# ---------- Pengingat otomatis 21:00 ----------
async def lembur_pengumuman_loop(bot: Bot) -> None:
    """00:00 WIB: umumkan lembur besok. Pukul jam_tanya (21:00): tanya admin tunai/saldo."""
    last_umum = ""
    last_tanya = ""
    while True:
        await asyncio.sleep(20)
        try:
            now = db.now_wib()
            hari = now.strftime("%Y-%m-%d")
            rules = db.get_lembur_rules()
            jam_tanya = rules.get("jam_tanya") or "21:00:00"

            # 1) Rollover pengumuman lembur untuk hari ini (catch-up, bukan hanya 00:00)
            #    Penanda disimpan di database supaya restart siang hari tidak
            #    mengumumkan ulang hal yang sama.
            penanda_umum = f"lembur_umum_done:{hari}"
            if last_umum != hari:
                last_umum = hari
                try:
                    sudah_umum = bool(db.get_app_state(penanda_umum))
                except Exception:  # noqa: BLE001
                    sudah_umum = False
                rows = [] if sudah_umum else db.lembur_hari(hari)
                if rows and channel_aktif():
                    teks = _teks_status_lembur(hari)
                    msg_id = await ganti_pesan_lembur(bot, teks,
                                                      senyap=now.hour >= 2)
                    db.set_channel_libur(rows[0]["emp_id"], hari, "LEMBUR", msg_id,
                                         kunci="lembur")
                    print(f"[lembur] umum {hari} pukul {now.strftime('%H:%M')}: "
                          f"{len(rows)} orang", flush=True)
                    try:
                        db.set_app_state(penanda_umum, db.now_str())
                    except Exception:  # noqa: BLE001
                        pass

            # 2) Pertanyaan pembayaran pukul jam_tanya (21:00)
            #    Dulu syaratnya harus PERSIS jam:21:00. Kalau box mati lampu
            #    antara 21:00 dan 21:01, pertanyaan hilang selamanya dan admin
            #    tidak pernah ditanya tunai/saldo. Sekarang: begitu jam lewat,
            #    kirim (sekali saja per lemburnya, ditandai lewat asked_at).
            hm = jam_tanya[:5]
            kunci = f"{hari}:{hm}"
            if last_tanya != kunci and now.strftime("%H:%M") >= hm:
                last_tanya = kunci
                # hanya yang belum pernah ditanya -> tidak dobel saat restart
                rows = [r for r in db.lembur_menunggu_keputusan(hari)
                        if not r.get("asked_at")]
                if rows:
                    print(f"[lembur] tanya pembayaran {hari} pukul "
                          f"{now.strftime('%H:%M')}: {len(rows)} orang", flush=True)
                for r in rows:
                    db.tandai_lembur_ditanya(r["id"])
                    await kirim_ke_admin(
                        bot,
                        f"<b>💬 Uang Lembur</b>\n{GARIS}\n"
                        f"Karyawan : <b>{r['full_name']}</b> ({r['emp_id']})\n"
                        f"Tanggal  : <b>{r['lembur_date']}</b>\n"
                        f"Nominal  : <b>{fmt_rp(r['nominal'])}</b>\n\n"
                        f"Uang Lembur \"{r['full_name']}\" di kasih sekarang atau "
                        "masuk saldo lembur?",
                        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                            [InlineKeyboardButton(text="💵 Sekarang",
                                                  callback_data=f"lembur:bayar:TUNAI:{r['id']}"),
                             InlineKeyboardButton(text="🏦 Masuk Saldo",
                                                  callback_data=f"lembur:bayar:SALDO:{r['id']}")],
                        ]),
                    )
                if rows and now.strftime("%H:%M") > hm:
                    print(f"[lembur] susulan: pertanyaan 21:00 baru dikirim "
                          f"pukul {now.strftime('%H:%M')}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[lembur] loop gagal: {exc}", flush=True)


# ---------------- POTONGAN KASBON SAAT PRINT SLIP ----------------
# Sederhana: input kasbon seperti biasa. Saat admin mau cetak slip, kalau karyawan
# punya kasbon aktif, bot bertanya: full dipotong atau sebagian?
# Tidak ada persetujuan karyawan; admin yang memutuskan.

def _teks_aturan_bonus() -> str:
    r = db.get_bonus_rules()
    return (
        "<b>⚙️ Aturan Bonus Absen</b>\n"
        f"{GARIS}\n"
        "<b>1. Absen OnTime (datang pagi)</b>\n"
        f"• Senin–Sabtu : sebelum <b>{r['cutoff_wd'][:5]}</b> → "
        f"<b>{fmt_rp(r['early_bonus'])}</b>\n"
        f"• Minggu      : sebelum <b>{r['cutoff_sun'][:5]}</b> → "
        f"<b>{fmt_rp(r['early_bonus_sun'])}</b>\n\n"
        "<b>2. Absen GerCep (urutan terpagi)</b>\n"
        f"• Ke-1 : <b>{fmt_rp(r['first_bonus'])}</b>\n"
        f"• Ke-2 : <b>{fmt_rp(r['second_bonus'] or 0)}</b>\n"
        f"• Ke-3 : <b>{fmt_rp(r['third_bonus'] or 0)}</b>\n"
        "<i>Urutan dari jam absen. Wajib sebelum jam cutoff.</i>\n\n"
        "<b>3. Jam Absen Sah</b>\n"
        f"• Senin–Sabtu : {r['window_start_wd'][:5]} – {r['window_end_wd'][:5]}\n"
        f"• Minggu      : {r['window_start_sun'][:5]} – {r['window_end_sun'][:5]}\n\n"
        "<i>Maksimal bonus/hari = OnTime + GerCep urutan ke-1.</i>"
    )


def _kb_aturan() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="── Absen OnTime ──", callback_data="noop")],
            [InlineKeyboardButton(text="⏰ Cutoff Sen–Sab", callback_data="rules:jam"),
             InlineKeyboardButton(text="⏰ Cutoff Minggu", callback_data="rules:jamsun")],
            [InlineKeyboardButton(text="💰 Pagi Sen–Sab", callback_data="rules:pagi"),
             InlineKeyboardButton(text="💰 Pagi Minggu", callback_data="rules:pagisun")],
            [InlineKeyboardButton(text="── Absen GerCep ──", callback_data="noop")],
            [InlineKeyboardButton(text="🥇 Juara 1", callback_data="rules:tercepat"),
             InlineKeyboardButton(text="🥈 Juara 2", callback_data="rules:juara2")],
            [InlineKeyboardButton(text="🥉 Juara 3", callback_data="rules:juara3")],
            [InlineKeyboardButton(text="── Jam Absen ──", callback_data="noop")],
            [InlineKeyboardButton(text="🕒 Sen–Sab", callback_data="rules:jendela_wd"),
             InlineKeyboardButton(text="🕒 Minggu", callback_data="rules:jendela_sun")],
            [InlineKeyboardButton(text="↩️ Kembali", callback_data="admin:home")],
        ]
    )


@router.callback_query(F.data == "admin:setting")
async def cb_admin_setting(cb: CallbackQuery) -> None:
    """Menu Setting: aturan bonus, fitur opsional, link absen, dan website."""
    if not await _get_admin_or_notify(cb):
        return
    import fitur as _fitur
    sedang_jalan = ""
    if not _fitur.aktif("bonus"):
        sedang_jalan = ("\n⚠️ <i>Menu Bonus sedang dimatikan di Fitur Opsional; "
                        "aturan bonus tidak berpengaruh.</i>")
    await _render(
        cb,
        "<b>⚙️ Setting</b>\n"
        f"{GARIS}\n"
        "Pengaturan yang mengubah perilaku aplikasi ada di WEB. Di bot hanya untuk pemakaian harian.\n"
        f"{sedang_jalan}\n\n"
        "Pilih:",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⚙️ Aturan Bonus", callback_data="admin:bonus_rules")],
            [InlineKeyboardButton(text="🧩 Fitur Opsional (web)", url=URL_FITUR)],
            [InlineKeyboardButton(text="🔗 Link Absen (Toko)", callback_data="admin:toko")],
            [InlineKeyboardButton(text="🌐 Masuk Website", url=DASHBOARD_URL)],
            [InlineKeyboardButton(text="↩️ Panel Admin", callback_data="admin:home")],
        ]),
    )

@router.callback_query(F.data == "admin:bonus_rules")
async def cb_admin_bonus_rules(cb: CallbackQuery) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await _render(cb, _teks_aturan_bonus(), _kb_aturan())


@router.callback_query(F.data.startswith("rules:"))
async def cb_rules_pilih(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    jenis = cb.data.split(":")[1]
    petunjuk = {
        "jam": "Cutoff bonus <b>Senin–Sabtu</b> — format <code>HH:MM</code> (contoh <code>08:00</code>):",
        "jamsun": "Cutoff bonus <b>Minggu</b> — format <code>HH:MM</code> (contoh <code>09:00</code>):",
        "pagi": "Nominal bonus pagi <b>Senin–Sabtu</b> (contoh <code>6000</code>):",
        "pagisun": "Nominal bonus pagi <b>Minggu</b> (contoh <code>6000</code>):",
        "tercepat": "Nominal bonus <b>urutan ke-1</b> (contoh <code>5000</code>):",
        "juara2": "Nominal bonus <b>urutan ke-2</b> (contoh <code>4000</code>):",
        "juara3": "Nominal bonus <b>urutan ke-3</b> (contoh <code>3000</code>):",
        "jendela_wd": "Masukkan rentang jam absen Senin–Sabtu format <code>HH:MM-HH:MM</code> (contoh: <code>07:31-17:00</code>):",
        "jendela_sun": "Masukkan rentang jam absen Minggu format <code>HH:MM-HH:MM</code> (contoh: <code>08:30-17:00</code>):",
    }
    if jenis not in petunjuk:
        await cb.answer("Jenis pengaturan tidak dikenal.", show_alert=True)
        return
    await state.update_data(rules_jenis=jenis)
    await state.set_state(AdminStates.waiting_rule_value)
    await _render(cb, f"<b>Ubah Aturan Bonus</b>\n\n{petunjuk[jenis]}", kb_input("admin:bonus_rules"))


@router.message(AdminStates.waiting_rule_value)
async def msg_rule_value(message: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(message):
        await state.clear()
        return
    jenis = (await state.get_data()).get("rules_jenis")
    isi = (message.text or "").strip()

    def jam_valid(t: str) -> bool:
        try:
            h, m = t.split(":")
            return 0 <= int(h) <= 23 and 0 <= int(m) <= 59
        except (ValueError, AttributeError):
            return False

    if jenis in ("jam", "jamsun"):
        if not jam_valid(isi):
            await message.answer("Format waktu tidak valid. Contoh: <code>08:00</code>",
                                 reply_markup=kb_input("admin:bonus_rules"), parse_mode="HTML")
            return
        nilai_jam = isi if len(isi) == 8 else f"{isi}:00"
        if jenis == "jam":
            # Simpan juga ke cutoff_time agar kode lama tetap konsisten
            db.simpan_aturan_bonus(cutoff_wd=nilai_jam, cutoff_time=nilai_jam)
        else:
            db.simpan_aturan_bonus(cutoff_sun=nilai_jam)
    elif jenis in ("pagi", "pagisun", "tercepat", "juara2", "juara3"):
        digits = "".join(ch for ch in isi if ch.isdigit())
        if not digits:
            await message.answer("Masukkan nominal berupa angka:",
                                 reply_markup=kb_input("admin:bonus_rules"))
            return
        peta = {"pagi": "early_bonus", "pagisun": "early_bonus_sun",
                "tercepat": "first_bonus", "juara2": "second_bonus",
                "juara3": "third_bonus"}
        db.simpan_aturan_bonus(**{peta[jenis]: int(digits)})
    elif jenis in ("jendela_wd", "jendela_sun"):
        bagian = isi.replace(" ", "").split("-")
        if len(bagian) != 2 or not all(jam_valid(x) for x in bagian):
            await message.answer("Format rentang jam tidak valid. Contoh: <code>07:30-08:30</code>", reply_markup=kb_input("admin:bonus_rules"), parse_mode="HTML")
            return
        awal, selesai = f"{bagian[0]}:00", f"{bagian[1]}:00"
        if awal >= selesai:
            await message.answer("Jam mulai harus lebih awal dari jam selesai:", reply_markup=kb_input("admin:bonus_rules"))
            return
        if jenis == "jendela_wd":
            db.simpan_aturan_bonus(window_start_wd=awal, window_end_wd=selesai)
        else:
            db.simpan_aturan_bonus(window_start_sun=awal, window_end_sun=selesai)
    else:
        await state.clear()
        return

    await state.clear()
    await message.answer("✅ Aturan diperbarui.\n\n" + _teks_aturan_bonus(),
                         reply_markup=_kb_aturan(), parse_mode="HTML")


_EMOJI_GAJI = ["💸", "💰", "🧾", "🤑", "💵", "🎉", "📣"]

_PENUTUP_GAJIAN = [
    "Segera siapkan uangnya ya, Bos! 🏃‍♂️💨",
    "Jangan lupa print amplopnya juga ya 📄✨",
    "Siapkan sebelum karyawan nanya 😄",
    "Uangnya disiapkan, senyumnya juga 😁",
    "Cek dulu pecahan kecilnya biar gampang bagi-bagi 💵",
    "Sisa pecahan seribu jangan sampai kehabisan ya 💰",
    "Tukar pecahan besar di awal biar repotnya berkurang 🏦",
    "Lebih baik kelebihan pecahan daripada kekurangan 💸",
    "Uang tunai ditaruh dulu di tempat yang aman 🔒",
    "Kas toko malam ini diprioritaskan buat gaji dulu 🧾",
    "Hitung kas sebelum tutup toko biar pasti cukup 🧮",
    "Pisahkan uang gaji dari kas harian biar nggak campur 🗃️",
    "Siapkan amplop satu per satu sesuai daftar ini ✉️",
    "Print slip gajinya sekalian biar rapi buat arsip 🖨️",
    "Cocokkan nominal slip sama isi amplopnya ya ✅",
    "Sebelum ditutup, cek lagi jumlah per orangnya 👀",
    "Daftar ini dipakai buat cek satu-satu saat bayar 📋",
    "Jangan lupa tanda tangan di slip sebelum uang diserahkan ✍️",
    "Jangan sampai ada nama yang kelewat di malam ini 🔍",
    "Susun amplop sesuai urutan nama biar nggak tertukar 🗂️",
    "Nama di amplop ditulis jelas supaya nggak keliru 🖊️",
    "Kalau ada perubahan nominal, langsung koreksi slipnya 🔧",
    "Cek tanggal periodenya biar nggak salah bayar 📅",
    "Simpan satu salinan slip buat berjaga-jaga 📁",
    "Hitungan gaji dicek ulang sebelum amplop ditutup 🧾",
    "Cek ulang tanggal masuknya sebelum hitung gaji 📆",
    "Pastikan potongan dan tunjangan sudah masuk hitungan ✅",
    "Cocokkan total gaji dengan angka di daftar ini 🧮",
    "Kalau angka masih ragu, cek lagi sebelum bayar 🔢",
    "Hitungan beres baru serahkan ke masing-masing orang 👍",
    "Cek dulu siapa yang sudah lunas biar nggak bayar dua kali 🚫",
    "Selisih kecil pun sebaiknya dicek sampai jelas 🔎",
    "Malam ini bayar santai, Bos, nggak perlu buru-buru 🌙",
    "Bagi gajinya pelan-pelan, sambil ngobrol santai 😊",
    "Amplop sudah siap, tinggal tunggu pulang kerja 🌆",
    "Pecahan pas bikin mereka makin senang menerimanya 😄",
    "Malam gajian begini paling seru kalau rapi ✨",
    "Sapa mereka satu-satu saat serahkan gajinya 🤝",
    "Uang sudah disiapkan, tinggal serahkan malam ini ⏳",
    "Biar semua pulang senang, cek nama satu-satu ya 🙌",
    "Tunggu sampai mereka selesai kerja baru mulai bagi 🕘",
    "Senyum mereka biasanya mulai saat amplop dibuka 😁",
    "Cek lagi daftar ini sebelum uang mulai keluar, Bos 👌",
    "Jangan sampai ada yang terlewat dari daftar malam ini 📝",
    "Satu nama satu amplop, hitung sampai habis daftar ✔️",
    "Sebelum pulang, pastikan semua sudah menerima gaji 🏠",
    "Kalau ada yang cuti, tanyakan dulu cara serahnya 💬",
    "Tandai yang sudah dibayar supaya nggak bayar dua kali ✏️",
    "Cek satu per satu, jangan hanya mengandalkan ingatan 🧠",
    "Kalau ada yang belum lunas, tandai dulu di buku 📒",
    "Selesai bagi gaji, tutup kas dan hitung sisa uangnya 🔐",
    "Daftar ini dibaca pelan-pelan sebelum amplop dibagikan 📖",
    "Bos, siapkan dompet kas sebelum jam pulang tiba ⏰",
    "Malam ini semua beres, tinggal senyum santai 😌",
    "Gaji tepat waktu bikin suasana toko makin nyaman 🪴",
    "Nggak perlu panik, masih ada waktu buat siap-siap 🕰️",
    "Siapkan semuanya sekarang, besok pagi lega rasanya 🌤️",
    "Kalau ada yang nanya nominal, tunjukkan slipnya saja 🧾",
    "Rapi dari hitungan sampai serah terima, Bos 👏",
    "Terakhir dicek lagi, baru deh kas ditutup pelan-pelan ✅",
]


def _siapa_gajian_tanggal(hari_tempo: str) -> list:
    """Karyawan yang jatuh tempo gajiannya pada tanggal itu (belum lunas)."""
    hasil = []
    try:
        emps = db.list_employees(include_inactive=False)
    except Exception:  # noqa: BLE001
        return hasil
    for e in emps:
        if e.get("role") == "admin":
            continue
        try:
            per = db.periode_gaji(e)
        except Exception:  # noqa: BLE001
            continue
        if per.get("jatuh_tempo") != hari_tempo:
            continue
        if db.slip_lunas(e["emp_id"], per["label"]):
            continue
        slip = db.slip_aktif(e["emp_id"], per["label"])
        hasil.append({
            "emp_id": e["emp_id"], "nama": e.get("full_name") or e["emp_id"],
            "label": per["label"], "tempo": per["jatuh_tempo"],
            "gaji": int(e.get("base_salary") or 0),
            "status": (slip or {}).get("accept_status") or "belum ada slip",
            "net": int((slip or {}).get("net_salary") or 0),
        })
    return hasil


def _teks_pengingat_gajian(daftar: list, hari: str) -> str:
    if not daftar:
        return ""
    d, m = hari[8:10], hari[5:7]
    kepala = random.choice([
        "🔔 <b>HARI INI GAJIAN</b> 🔔",
        "💸 <b>Siap-siap Gajian Malam Ini!</b> 💸",
        "📣 <b>Hari Ini Hari Gajian!</b> 📣",
    ])
    baris = []
    for x in daftar:
        nilai = x["net"] or x["gaji"]
        baris.append(
            f"{random.choice(_EMOJI_GAJI)} <b>{x['nama']}</b> — hari ini gajian\n"
            f"    Periode {x['label']} · <b>{fmt_rp(nilai)}</b>\n"
            f"    Status slip: {x['status']}"
        )
    ekor = random.choice(_PENUTUP_GAJIAN)
    return (f"{kepala}\n{GARIS}\n"
            f"Tanggal : <code>{d}/{m}</code>\n"
            f"Jumlah  : <b>{len(daftar)}</b> karyawan\n{GARIS}\n"
            + "\n".join(baris)
            + f"\n{GARIS}\n{ekor}")


async def pengingat_gajian_loop(bot: Bot) -> None:
    """Setiap hari 18:00 WIB: ingatkan admin siapa yang GAJIAN HARI INI.

    Gaji diserahkan malam setelah pulang kerja (~21:00), jadi pengingatnya
    untuk hari ini, bukan besok.
    """
    last_run = ""
    while True:
        await asyncio.sleep(20)
        try:
            now = db.now_wib()
            hari_ini = now.strftime("%Y-%m-%d")
            if last_run == hari_ini:
                continue
            # Catch-up: kirim begitu pukul 18:00 lewat, walau box baru nyala jam 20:00.
            # Pengingat gajian malam masih berguna sampai tengah malam; setelah
            # lewat hari itu sudah tidak relevan.
            if (now.hour, now.minute) < (18, 0):
                continue
            last_run = hari_ini
            # Penanda di database: restart service di hari yang sama tidak
            # mengirim pengingat yang sama dua kali.
            penanda = f"gajian_ingat_done:{hari_ini}"
            try:
                if db.get_app_state(penanda):
                    continue
            except Exception:  # noqa: BLE001
                pass
            daftar = _siapa_gajian_tanggal(hari_ini)
            if not daftar:
                print(f"[gajian] {hari_ini} — tidak ada gajian hari ini", flush=True)
                try:
                    db.set_app_state(penanda, db.now_str())
                except Exception:  # noqa: BLE001
                    pass
                continue
            teks = _teks_pengingat_gajian(daftar, hari_ini)
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="💰 Buka Menu GAJI", callback_data="admin:slip_list")
            ]])
            n = await kirim_ke_admin(bot, teks, kb)
            try:
                db.set_app_state(penanda, db.now_str())
            except Exception:  # noqa: BLE001
                pass
            print(f"[gajian] pengingat {hari_ini} pukul {now.strftime('%H:%M')}: "
                  f"{len(daftar)} karyawan, terkirim ke {n} admin", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[gajian] loop error: {exc}", flush=True)


# ---------------- CEK ABSEN OTOMATIS (07.00 + susulan sampai pulih) ----------------
def _absen_get_urllib(url: str) -> tuple[int, str]:
    """GET url dengan urllib (cadangan bila aiohttp tidak ada). Kembalikan (status, html)."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "absensi-cek"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return int(getattr(r, "status", 200) or 200), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:  # noqa: BLE001
        return int(exc.code or 0), exc.read().decode("utf-8", "replace")


async def _absen_get(url: str) -> tuple[int, str]:
    """GET url ke agen toko. Kembalikan (status_http, isi_html)."""
    try:
        import aiohttp
    except ImportError:  # noqa: BLE001
        return await asyncio.to_thread(_absen_get_urllib, url)
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as sesi:
        async with sesi.get(url) as resp:
            return int(resp.status), await resp.text()


def _emp_id_untuk_uji() -> str:
    """emp_id karyawan aktif, untuk memanggil /api/absen-tes.

    Rute --tes tidak pernah mencatat absen, jadi memakai karyawan asli aman.
    Tanpa emp_id yang terdaftar, server menjawab 400 dan kegagalan jaringan
    jadi tidak bisa dibedakan dari kesalahan data.
    """
    try:
        for emp in db.list_employees(include_inactive=False):
            eid = str(emp.get("emp_id") or "").strip()
            if eid:
                return eid
    except Exception:  # noqa: BLE001
        pass
    return "UJI"


async def _cek_absen_toko(shop: Dict[str, Any]) -> Dict[str, Any]:
    """Coba /api/absen-tes ke satu toko. Kembalikan {ok, kode, detik, pesan, url}.

    Rute /api/absen-tes hanya memeriksa koneksi; TIDAK mencatat absen.
    """
    kode_toko = str(shop.get("shop_code") or "").strip()
    url = f"{(shop.get('agent_url') or '').rstrip('/')}/api/absen-tes"
    # Uji butuh emp_id yang BENAR-BENAR terdaftar, kalau tidak server menjawab 400
    # "Karyawan tidak dikenali" dan kegagalan koneksi tidak bisa dibedakan dari
    # kesalahan data. Rute --tes TIDAK mencatat absen, jadi aman memakai karyawan asli.
    emp_uji = _emp_id_untuk_uji()
    url = f"{url}?emp_id={emp_uji}&toko={kode_toko}"
    hasil: Dict[str, Any] = {"ok": False, "kode": 0, "detik": 0.0,
                             "pesan": "", "url": url}
    if kode_toko == "TEMPAT_LAIN":
        hasil["pesan"] = "dilewati"
        return hasil
    t0 = _jam_sistem.perf_counter()
    try:
        kode, isi = await _absen_get(url)
        hasil["kode"] = kode
        hasil["ok"] = (kode == 200 and "Uji Absen" in isi)
        if not hasil["ok"]:
            hasil["pesan"] = f"HTTP {kode}"
    except Exception as exc:  # noqa: BLE001
        hasil["pesan"] = f"{type(exc).__name__}: {exc}"
    finally:
        hasil["detik"] = round(_jam_sistem.perf_counter() - t0, 1)
    return hasil


def _saran_absen(hasil: Dict[str, Any]) -> str:
    """Saran periksa sesuai jenis galat cek absen."""
    pesan = str(hasil.get("pesan") or "").lower()
    kode = int(hasil.get("kode") or 0)
    if kode == 404 or "404" in pesan:
        return "rute agen tidak ada"
    if "refused" in pesan or "connect call failed" in pesan:
        return "agen tidak jalan atau port salah"
    if "timeout" in pesan or "timed out" in pesan:
        return "box tidak menjawab / jaringan"
    return str(hasil.get("pesan") or "tidak diketahui")


def _admin_absen_ids() -> list[int]:
    """ID admin untuk DM: ADMIN_TG_ID dari env + admin tersimpan, unik."""
    ids: set[int] = set()
    try:
        a = int(os.getenv("ADMIN_TG_ID") or "0")
        if a:
            ids.add(a)
    except (TypeError, ValueError):
        pass
    try:
        for adm in db.list_employees():
            if adm.get("role") == "admin" and adm.get("telegram_id"):
                try:
                    ids.add(int(adm["telegram_id"]))
                except (TypeError, ValueError):
                    pass
    except Exception:  # noqa: BLE001
        pass
    return sorted(ids)


async def _dm_admin_absen(bot: Bot, teks: str) -> int:
    """Kirim satu pesan per admin. Return jumlah terkirim."""
    terkirim = 0
    for tid in _admin_absen_ids():
        try:
            await bot.send_message(tid, teks, parse_mode="HTML")
            terkirim += 1
        except Exception:  # noqa: BLE001 - admin mungkin memblokir bot
            pass
    return terkirim


async def _lapor_absen(bot: Bot, *, judul: str) -> bool:
    """Cek semua toko aktif, kirim DM ke admin. True bila semua OK."""
    now = db.now_wib()
    toko = [t for t in db.list_shops(aktif_saja=True)
            if str(t.get("shop_code") or "").upper() != "TEMPAT_LAIN"
            and (t.get("agent_url") or "").strip()]
    hasil = await asyncio.gather(*[_cek_absen_toko(t) for t in toko])
    semua_ok = all(h.get("ok") for h in hasil)
    baris = [f"🌅 <b>{judul}</b> · {now.strftime('%d-%m %H:%M')}", GARIS, ""]
    for shop, h in zip(toko, hasil):
        nama = shop.get("shop_name") or shop.get("shop_code") or "-"
        if h.get("ok"):
            detik = str(h.get("detik")).replace(".", ",")
            baris.append(f"✅ <b>{nama}</b> — bisa absen ({detik} dtk)")
        else:
            baris.append(f"❌ <b>{nama}</b> — GAGAL: {h.get('pesan') or 'gagal'}")
            baris.append(f"   <code>{shop.get('agent_url') or '-'}</code>")
            baris.append(f"   Periksa: {_saran_absen(h)}")
    teks = "\n".join(baris)
    await _dm_admin_absen(bot, teks)
    _simpan_status_server_daftar(toko, hasil, now)
    return semua_ok


def _simpan_status_server_daftar(toko: list[dict], hasil: list[dict], now) -> None:
    """Perbarui status_terakhir (dan ip/port) di app_state server_daftar."""
    try:
        import urllib.parse
        daftar = _srv_tambahan()
        jam = now.strftime("%d-%m %H:%M")
        for shop, h in zip(toko, hasil):
            kode = str(shop.get("shop_code") or "").upper()
            agent = (shop.get("agent_url") or "").rstrip("/")
            p = urllib.parse.urlparse(agent)
            ip = p.hostname or ""
            port = p.port or (443 if p.scheme == "https" else 80)
            status = (f"✅ normal · dicek {jam}" if h.get("ok")
                      else f"⚠️ terganggu · dicek {jam}")
            cocok = None
            for d in daftar:
                if str(d.get("kode") or "").upper() == kode:
                    cocok = d
                    break
            if cocok is None:
                for d in daftar:
                    if ip and str(d.get("ip")) == ip:
                        cocok = d
                        break
            if cocok is None:
                cocok = {"nama": shop.get("shop_name") or kode,
                         "jenis": "Tailscale" if ip.startswith("100.") else "LAN"}
                daftar.append(cocok)
            cocok["kode"] = kode
            cocok["ip"] = ip
            cocok["port"] = int(port)
            cocok["status_terakhir"] = status
            cocok.setdefault("nama", shop.get("shop_name") or kode)
            cocok.setdefault("jenis", "Tailscale" if ip.startswith("100.") else "LAN")
        _srv_simpan(daftar)
    except Exception as exc:  # noqa: BLE001
        print(f"[cek-absen] simpan server_daftar gagal: {exc}", flush=True)


async def cek_absen_loop(bot: Bot) -> None:
    """Tiap hari 07:00 cek absen semua toko; susulan tiap 15 menit sampai pulih.

    Laporan pertama 07.00 via DM admin. Bila ada yang gagal, cek ulang tiap
    15 menit dan beri tahu sekali saat semua pulih. Berhenti setelah 09.00.
    """
    last_run = ""
    terakhir_gagal = False
    sudah_lapor_pulih = False
    cek_berikut = None
    while True:
        await asyncio.sleep(20)
        try:
            now = db.now_wib()
            hari_ini = now.strftime("%Y-%m-%d")
            if last_run != hari_ini:
                terakhir_gagal = False
                sudah_lapor_pulih = False
                cek_berikut = None
            # Sebelum 07.00 atau sesudah 09.00: tidak ada yang perlu dicek.
            if (now.hour, now.minute) < (7, 0):
                continue
            if now.hour >= 9:
                continue
            kunci = f"cek_absen_done:{hari_ini}"
            if last_run != hari_ini:
                try:
                    sudah = db.get_app_state(kunci)
                except Exception:  # noqa: BLE001
                    sudah = None
                if sudah:
                    last_run = hari_ini
                    continue
                semua_ok = await _lapor_absen(bot, judul="Cek absen pagi")
                last_run = hari_ini
                terakhir_gagal = not semua_ok
                sudah_lapor_pulih = False
                if terakhir_gagal:
                    cek_berikut = now + timedelta(minutes=15)
                try:
                    db.set_app_state(kunci, db.now_str())
                except Exception:  # noqa: BLE001
                    pass
                print(f"[cek-absen] laporan pagi {now.strftime('%H:%M')}: "
                      f"{'semua OK' if semua_ok else 'ada gangguan'}", flush=True)
                continue
            # Susulan: hanya bila sebelumnya gagal dan sudah waktunya.
            if terakhir_gagal and cek_berikut and now >= cek_berikut:
                semua_ok = await _lapor_absen(bot, judul="Cek absen susulan")
                cek_berikut = now + timedelta(minutes=15)
                terakhir_gagal = not semua_ok
                if semua_ok and not sudah_lapor_pulih:
                    await _dm_admin_absen(
                        bot, "✅ <b>Semua toko sudah bisa absen lagi</b>")
                    sudah_lapor_pulih = True
                print(f"[cek-absen] susulan {now.strftime('%H:%M')}: "
                      f"{'semua OK' if semua_ok else 'masih gangguan'}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[cek-absen] loop error: {exc}", flush=True)

async def libur_rollover_loop(bot: Bot) -> None:
    """Ubah libur TERJADWAL_BESOK menjadi AKTIF_HARI_INI + umumkan di channel.

    Catch-up: jalan begitu jam 00:00 lewat, BUKAN hanya pada menit 00:00-01:59.
    Jadi kalau box mati lampu semalaman dan baru hidup pukul 03:00 (atau 23:00),
    pengumuman tetap dikirim malam itu juga (senyap, tanpa bunyi notifikasi),
    bukan hilang selamanya. `last_run` in-memory hanya mencegah dobel dalam satu
    proses; setelah restart, libur hari itu sudah AKTIF_HARI_INI sehingga
    libur_terjadwal_semua() kosong dan tidak ada kiriman ulang.
    """
    last_run = ""
    while True:
        await asyncio.sleep(20)
        try:
            now = db.now_wib()
            hari_ini = now.strftime("%Y-%m-%d")
            if last_run == hari_ini:
                continue
            if not channel_aktif():
                continue
            last_run = hari_ini
            jadwal = db.libur_terjadwal_semua(hari_ini)
            if not jadwal:
                continue
            for satu in jadwal:
                db.set_status_libur(satu["emp_id"], hari_ini, "AKTIF_HARI_INI")
            # Pagi/malam: kirim biasa. Lewat tengah malam jauh (mis. baru nyala
            # 03:00) tetap dikirim, tapi senyap supaya tidak membangunkan toko.
            senyap = now.hour >= 2
            teks = _teks_libur_tanggal(hari_ini)
            msg_id = await ganti_pesan_libur(bot, teks, senyap=senyap)
            db.set_channel_libur(jadwal[0]["emp_id"], hari_ini, "AKTIF_HARI_INI", msg_id)
            nama_roll = ", ".join(j["emp_id"] for j in jadwal)
            print(f"[libur] rollover {hari_ini} pukul {now.strftime('%H:%M')}: "
                  f"{nama_roll} diumumkan (senyap={senyap})", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[libur] rollover gagal: {exc}", flush=True)


async def _hapus_pesan_channel_lama_hari_ini(bot: Bot, today_str: str) -> bool:
    """Hapus pesan_channel tercatat sebelum today_str. Return True jika ada delete dicoba."""
    deleted_any = False
    try:
        lama = db.pesan_channel_lama(today_str)
        ok_ids: list[int] = []
        for mid in lama:
            deleted_any = True
            res = await hapus_pesan_channel(bot, mid, konteks="rekap-pesan-lama")
            if res in ("deleted", "gone"):
                ok_ids.append(int(mid))
        if ok_ids:
            db.hapus_catatan_pesan_channel(ok_ids)
    except Exception as exc:  # noqa: BLE001
        print(f"[channel] hapus pesan_channel lama error: {exc}", flush=True)
    return deleted_any


async def _hapus_attendance_channel_lama(bot: Bot, today_str: str) -> bool:
    """Hapus notifikasi absen hari-hari sebelum today_str. Return True jika ada delete dicoba."""
    deleted_any = False
    try:
        for row in db.attendance_channel_lama(today_str):
            deleted_any = True
            res = await hapus_pesan_channel(
                bot, row["channel_msg_id"],
                konteks=f"backlog-absen:{row['work_date']}",
            )
            if res in ("deleted", "gone"):
                db.tandai_attendance_channel_deleted(int(row["id"]))
    except Exception as exc:  # noqa: BLE001
        print(f"[channel] hapus attendance lama error: {exc}", flush=True)
    return deleted_any


async def _hapus_greeting_channel_lama(bot: Bot, today_str: str) -> bool:
    """Hapus greeting/apresiasi channel tanggal < today_str. Return True jika ada delete dicoba."""
    deleted_any = False
    try:
        for g in db.greeting_msg_lama(today_str):
            deleted_any = True
            res = await hapus_pesan_channel(
                bot, g["msg_id"], konteks=f"backlog-greeting:{g['tanggal']}")
            if res in ("deleted", "gone"):
                db.hapus_app_state(g["kunci"])
    except Exception as exc:  # noqa: BLE001
        print(f"[channel] hapus greeting lama error: {exc}", flush=True)
    return deleted_any


async def bersihkan_backlog_channel(bot: Bot, today_str: str) -> bool:
    """Pembersihan backlog terpisah dari blok 08:31, aman dijalankan periodik."""
    if not channel_aktif():
        return False
    a = await _hapus_pesan_channel_lama_hari_ini(bot, today_str)
    b = await _hapus_attendance_channel_lama(bot, today_str)
    c = await _hapus_greeting_channel_lama(bot, today_str)
    return a or b or c


async def _hapus_notifikasi_absen_hari_ini(bot: Bot, today_str: str) -> bool:
    """Hapus notifikasi absen per-orang hari ini sebelum rekap dikirim."""
    deleted_any = False
    try:
        with db.get_conn() as conn:
            atts = [
                dict(r) for r in conn.execute(
                    "SELECT id, channel_msg_id, channel_deleted "
                    "FROM attendances WHERE work_date = ?", (today_str,)
                ).fetchall()
            ]
        for row in atts:
            if row.get("channel_msg_id") and not row.get("channel_deleted"):
                deleted_any = True
                res = await hapus_pesan_channel(
                    bot, row["channel_msg_id"], konteks=f"rekap-absen:{today_str}")
                if res in ("deleted", "gone"):
                    db.tandai_attendance_channel_deleted(int(row["id"]))
    except Exception as exc:  # noqa: BLE001
        print(f"[channel] hapus notifikasi absen hari ini error: {exc}", flush=True)
    return deleted_any


async def channel_rekap_loop(bot: Bot) -> None:
    while True:
        await asyncio.sleep(15)
        if not channel_aktif():
            continue

        now = db.now_wib()
        today_str = now.strftime("%Y-%m-%d")
        is_sunday = now.weekday() == 6
        table_hm = (9, 31) if is_sunday else (8, 31)

        # 1) Pembersihan backlog terpisah dari blok 08:31 - jalan setiap iterasi.
        try:
            await bersihkan_backlog_channel(bot, today_str)
        except Exception as exc:  # noqa: BLE001
            print(f"[channel] backlog cleanup error: {exc}", flush=True)

        # 2) Trigger rekap idempotent & catch-up: >= jadwal hari ini, sekali per hari.
        marker = f"rekap_channel_done:{today_str}"
        try:
            sudah = db.get_app_state(marker)
        except Exception as exc:  # noqa: BLE001
            print(f"[channel] baca marker rekap error: {exc}", flush=True)
            continue

        jadwal_dt = now.replace(hour=table_hm[0], minute=table_hm[1], second=0, microsecond=0)
        if now < jadwal_dt or sudah:
            continue

        try:
            teks_tabel = _teks_rekap_channel(today_str)

            # Hapus pesan lama dulu (backlog + notifikasi absen hari ini), beri jeda,
            # baru kirim rekap baru untuk menghindari tabrakan hapus/kirim.
            deleted1 = await _hapus_pesan_channel_lama_hari_ini(bot, today_str)
            deleted2 = await _hapus_attendance_channel_lama(bot, today_str)
            deleted3 = await _hapus_greeting_channel_lama(bot, today_str)
            deleted4 = await _hapus_notifikasi_absen_hari_ini(bot, today_str)
            if deleted1 or deleted2 or deleted3 or deleted4:
                await asyncio.sleep(2)

            msg_tabel = await kirim_channel(
                bot, teks_tabel,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="💰 Lihat Bonus Saya", url=LINK_BONUS)
                ]]),
            )
            if msg_tabel and getattr(msg_tabel, "message_id", None):
                msg_id = int(msg_tabel.message_id)
                db.simpan_pesan_channel(today_str, "tabel", msg_id)
                # dicatat juga sebagai apresiasi supaya tidak dihapus loop lain
                db.set_greeting_msg_id(today_str, msg_id)
                db.set_app_state(marker, db.now_str())
                print(f"[channel] rekap {today_str} terkirim msg={msg_id}", flush=True)
            else:
                print(f"[channel] rekap {today_str} gagal dikirim/tidak ada msg_id", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[channel] rekap loop error {today_str}: {exc}", flush=True)

def _teks_rekap_channel(work_date: str) -> str:
    """Satu pesan ringkas: tabel OnTime + tabel GerCep terpisah + 1 kalimat."""
    d = db.rekap_channel_harian(work_date)
    _HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
    try:
        nama_hari = _HARI[datetime.strptime(work_date, "%Y-%m-%d").weekday()]
    except Exception:  # noqa: BLE001
        nama_hari = ""
    try:
        tgl_id = datetime.strptime(work_date, "%Y-%m-%d").strftime("%d/%m/%Y")
    except Exception:  # noqa: BLE001
        tgl_id = work_date

    def rp(n: int) -> str:
        return f"{int(n):,}".replace(",", ".")

    L = [f"📊 <b>REKAP ABSEN — {nama_hari} {tgl_id}</b>",
         f"Hadir {d['jml_hadir']}/{d['jml_total']} · cutoff {d['cutoff'][:5]}",
         ""]

    # ---- TABEL 1: ONTIME ----
    L.append("<b>⏰ OnTime</b>")
    if d["ontime"]:
        for o in d["ontime"]:
            bonus = f"+{rp(o['bonus'])}" if o["bonus"] else "-"
            L.append(f"<code>{o['jam'][:8]}</code> <b>{o['full_name']}</b> — {bonus}")
    else:
        L.append("<i>Belum ada yang absen hari ini.</i>")
    L.append("")

    # ---- TABEL 2: GERCep ----
    L.append("<b>🏆 GerCep</b>")
    if d["gercep"]:
        for g in d["gercep"]:
            L.append(f"<code>{g['pos']}.</code> <code>{g['jam'][:8]}</code> "
                     f"<b>{g['full_name']}</b> — +{rp(g['bonus'])}")
    else:
        L.append("<i>Belum ada juara GerCep hari ini.</i>")
    L.append("")

    if d["libur"]:
        L.append("🏖️ Libur: " + ", ".join(l["full_name"] for l in d["libur"]))
    if d["belum"]:
        L.append(f"⏳ Belum absen: {len(d['belum'])} orang")
    L.append("")
    L.append(f"<i>OnTime</i> = absen sebelum jam {d['cutoff'][:5]}; "
             "<i>GerCep</i> = bonus 3 yang paling pagi 🏁")
    return "\n".join(L)


# ================== MONITORING SERVER & JARINGAN (prefix mon:) ==================
# Prefix mon: sengaja dipisah dari sys: yang sudah dipakai menu Sistem lama.
_MON_RESTART: dict[int, tuple[str, float]] = {}
_MON_BACKUP_MENUNGGU: dict[int, float] = {}
_MON_BACKUP_SIBUK: dict[int, float] = {}


def _mon_ambang() -> dict:
    try:
        return sistem.ambang()
    except Exception:  # noqa: BLE001
        return {"suhu": 70, "ram": 85, "disk": 85, "mati_menit": 10}


def _mon_nama_pusat(p: dict | None = None) -> str:
    p = p if p is not None else sistem.baca_pusat()
    return str((p or {}).get("nama") or "Toko")


def _mon_label_pusat(p: dict | None = None) -> str:
    """Label mesin server ini: nama toko + penanda peran mesin (Pusat)."""
    nama = _mon_nama_pusat(p)
    return nama if "pusat" in nama.lower() else f"{nama} (Pusat)"


def _mon_status(m: dict | None, a: dict) -> tuple[str, str, str]:
    """(emoji, status, keterangan ringkas) untuk satu metrik box."""
    if not m:
        return "🔴", "Koneksi Terputus!", ""
    suhu = m.get("suhu")
    cpu = m.get("cpu")
    ram = (m.get("ram") or {}).get("persen") or 0.0
    disk = (m.get("disk") or {}).get("persen") or 0.0
    batas_suhu = float(a.get("suhu") or 70)
    batas_ram = float(a.get("ram") or 85)
    batas_disk = float(a.get("disk") or 85)
    warning = ((suhu is not None and float(suhu) > batas_suhu)
               or float(ram) > batas_ram or float(disk) > batas_disk)
    emoji, status = ("🟡", "Perlu Dicek") if warning else ("🟢", "Normal")
    if cpu is None and suhu is None:
        ket = "CPU n/a | suhu n/a"
    elif cpu is None:
        ket = f"suhu {float(suhu):.0f}°C"
    elif suhu is None:
        ket = f"CPU {float(cpu):.0f}% | suhu n/a"
    else:
        ket = f"CPU {float(cpu):.0f}% | {float(suhu):.0f}°C"
    return emoji, status, ket


def _mon_baris_backup() -> str:
    arsip = sistem.riwayat_backup(1)
    log = sistem.hasil_backup_terakhir()
    if log and not log.get("ok"):
        waktu_arsip = arsip[0]["waktu"] if arsip else None
        if not waktu_arsip or log.get("waktu_dt") >= waktu_arsip:
            return "🔄 Backup Terakhir: 🔴 Gagal"
    if not arsip:
        return "🔄 Backup Terakhir: 🔴 Belum Ada"
    waktu = arsip[0]["waktu"]
    umur = (db.now_wib().replace(tzinfo=None) - waktu).total_seconds()
    jam = waktu.strftime("%H:%M")
    if umur < 86400:
        return f"🔄 Backup Terakhir: 🟢 Sukses ({jam} WIB)"
    return f"🔄 Backup Terakhir: 🟡 Terlambat ({jam} WIB)"


def _mon_ringkasan() -> str:
    a = _mon_ambang()
    baris = ["📊 MONITORING SERVER & JARINGAN",
             f"Update: {db.now_wib().strftime('%H:%M')} WIB", ""]
    try:
        m_pusat = status_json()
    except Exception:  # noqa: BLE001
        m_pusat = None
    emoji, status, ket = _mon_status(m_pusat, a)
    label = _mon_label_pusat()
    baris.append(f"{emoji} {label}: {status}" + (f" ({ket})" if ket else ""))
    try:
        cabang = sistem.baca_cabang()
    except Exception:  # noqa: BLE001
        cabang = {}
    for kode, cfg in sorted(sistem.cabang_saja().items()):
        nama = str(cfg.get("nama") or kode)
        try:
            uji = sistem.uji_box(cfg)
        except Exception:  # noqa: BLE001
            uji = {"ok": False, "data": None}
        emoji, status, ket = _mon_status(uji.get("data") if uji.get("ok") else None, a)
        if not uji.get("ok"):
            baris.append(f"🔴 {nama}: Koneksi Terputus!")
        else:
            baris.append(f"{emoji} {nama}: {status}" + (f" ({ket})" if ket else ""))
    baris.append(_mon_baris_backup())
    return "\n".join(baris)


def _kb_mon_utama() -> InlineKeyboardMarkup:
    label = _pendek(_mon_nama_pusat(), 18)
    kb = kb_dua_kolom([
        (f"🖥 Server {label}", "mon:pusat", "🏪 Server Cabang", "mon:cabang"),
        ("🌐 Konektivitas", "mon:net", "💾 Backup & DB", "mon:backup"),
        ("⚙️ Pengaturan Alert", "mon:alert", "🔄 Refresh", "mon:refresh"),
    ])
    kb.inline_keyboard.append([
        InlineKeyboardButton(text="🛡️ Panel Admin", callback_data="admin:home"),
        InlineKeyboardButton(text="🏠 Menu Absensi", callback_data="mon:menu_karyawan"),
    ])
    return kb


def _kb_mon_detail(target: str) -> InlineKeyboardMarkup:
    kembali = "mon:refresh" if target == "pusat" else "mon:cabang"
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔄 Refresh Data", callback_data=f"mon:{'pusat' if target == 'pusat' else 'srv:' + target}"),
            InlineKeyboardButton(text="📜 Cek Log Error", callback_data=f"mon:log:{target}"),
        ],
        [InlineKeyboardButton(text="🔁 Restart Service", callback_data=f"mon:restart:{target}")],
        [InlineKeyboardButton(text="🔙 Kembali", callback_data=kembali)],
    ])


def _mon_kartu_ip(m: dict) -> str:
    rows = ""
    for x in (m.get("ip") or []):
        rows += (f"  {str(x.get('jenis') or '-'):<10} <code>{x.get('ip')}</code>"
                 f" {'🟢' if x.get('aktif') else '⚪'}\n")
    return rows or "  <i>tidak terdeteksi</i>\n"


def _mon_detail_teks(nama: str, m: dict | None, alamat: str,
                     tambahan: str = "") -> str:
    if not m:
        return (f"<b>{nama}</b>\n{GARIS}\n"
                f"Alamat : <code>{alamat}</code>\n"
                "Status : 🔴 koneksi terputus\n\n"
                "<i>Box tidak menjawab. Cek listrik, WiFi, dan Tailscale.</i>")
    ram, disk = m.get("ram") or {}, m.get("disk") or {}
    suhu = m.get("suhu")
    cpu = m.get("cpu")
    suhu_teks = f"{float(suhu):.1f}°C" if suhu is not None else "n/a"
    cpu_teks = f"{float(cpu):.0f}%" if cpu is not None else "n/a"
    return (
        f"<b>🖥️ {_pendek(nama, 40)}</b>\n"
        f"{GARIS}\n"
        f"Alamat   : <code>{alamat}</code>\n"
        f"Perangkat: {_pendek(str(m.get('model') or '-'), 34)} · "
        f"{m.get('n_cpu', '-')} core\n"
        f"Uptime   : <b>{m.get('uptime', '-')}</b>\n"
        f"Suhu     : <b>{suhu_teks}</b>\n"
        f"CPU      : <b>{cpu_teks}</b> {_bar(float(cpu or 0), 8)}\n"
        f"RAM      : <b>{(ram.get('persen') or 0):.0f}%</b>\n"
        f"Disk     : <b>{(disk.get('persen') or 0):.0f}%</b>\n"
        f"IP       :\n{_mon_kartu_ip(m)}"
        + (f"\n{tambahan}\n" if tambahan else "")
        + f"\n<i>Dibaca {db.now_wib().strftime('%H:%M:%S')} WIB · data tidak diubah</i>"
    )


def _mon_metrik_branch(kode: str) -> tuple[dict | None, dict | None, str]:
    cfg = sistem.baca_cabang().get(str(kode or "").upper())
    if not cfg:
        return None, None, ""
    uji = sistem.uji_box(cfg)
    return cfg, (uji.get("data") if uji.get("ok") else None), str(uji.get("pesan") or "")


@router.callback_query(F.data == "mon:refresh")
async def cb_mon_refresh(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _jawab(cb, "Memuat data…")
    await _render(cb, _mon_ringkasan(), _kb_mon_utama())


@router.callback_query(F.data == "mon:menu_karyawan")
async def cb_mon_menu_karyawan(cb: CallbackQuery, state: FSMContext) -> None:
    """Menu harian (absen/bonus/libur) — admin tetap bisa absen seperti karyawan."""
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    emp = db.get_employee_by_tg(cb.from_user.id)
    if not emp:
        await _render(cb, teks_sambutan(), kb_back("home"))
        return
    teks = (
        "<b>🏠 Absensi Samudra</b>\n"
        f"{GARIS}\n"
        f"Nama  : <b>{emp['full_name']}</b>\n"
        f"ID    : <code>{emp['emp_id']}</code>\n"
        f"Bonus : <b>{fmt_rp(emp['bonus_balance']).lstrip('+')}</b>\n\n"
        "<b>Cara absen</b>\n"
        "1. Tekan <b>📍 Absen</b>.\n"
        "2. Pilih toko tempat Anda berada.\n"
        "3. Absen sah hanya dari <b>WiFi toko</b> itu.\n\n"
        "Pilih menu:"
    )
    await _render(cb, teks, kb_main(emp))


@router.callback_query(F.data == "mon:menu")
async def cb_mon_menu(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    emp = db.get_employee_by_tg(cb.from_user.id) or {}
    text = (
        "<b>🏠 Absensi Samudra</b>\n"
        f"{GARIS}\n"
        f"Nama  : <b>{emp.get('full_name', '-')}</b>\n"
        f"ID    : <code>{emp.get('emp_id', '-')}</code>\n"
        f"Bonus : <b>{fmt_rp(emp.get('bonus_balance')).lstrip('+')}</b>\n\n"
        "Pilih menu:"
    )
    await _render(cb, text, kb_main(emp))


@router.callback_query(F.data == "mon:pusat")
async def cb_mon_pusat(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    try:
        m = status_json()
    except Exception:  # noqa: BLE001
        m = None
    i = _info_layanan()
    layanan = (f"Layanan : {'🟢 aktif' if i.get('aktif') else '🔴 mati'} · "
               f"uptime {i.get('uptime', '-')} · memori {i.get('memori', '-')} · "
               f"versi {i.get('versi', '-')}")
    p = sistem.baca_pusat()
    alamat = f"{sistem.ip_efektif(p) or 'lokal'}:{p.get('port') or 8000}"
    await _render(cb, _mon_detail_teks(_mon_label_pusat(p), m, alamat, layanan),
                  _kb_mon_detail("pusat"))


@router.callback_query(F.data == "mon:cabang")
async def cb_mon_cabang(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    daftar = sistem.cabang_saja()
    if not daftar:
        await _render(cb, "<b>🏪 Server Cabang</b>\n\n"
                          "<i>Belum ada cabang. Tambahkan lewat panel web "
                          "/panel/sistem.</i>", _kb_mon_utama())
        return
    rows = [[InlineKeyboardButton(
        text=f"🏪 {d.get('nama') or kode} ({kode})"[:60],
        callback_data=f"mon:srv:{kode}")] for kode, d in sorted(daftar.items())]
    rows.append([InlineKeyboardButton(text="🔙 Kembali", callback_data="mon:refresh")])
    await _render(cb, f"<b>🏪 Server Cabang</b>\n{GARIS}\n"
                      "Pilih box cabang yang ingin dilihat:",
                  InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("mon:srv:"))
async def cb_mon_srv(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    kode = cb.data.split(":", 2)[2].upper()
    cfg, m, pesan = _mon_metrik_branch(kode)
    if not cfg:
        await _jawab(cb, "Cabang tidak ditemukan.", True)
        return
    await _jawab(cb, "Membaca box cabang…")
    alamat = f"{sistem.ip_efektif(cfg)}:{cfg.get('port') or 8000}"
    tambahan = f"Kode   : {kode}"
    if pesan:
        tambahan += f"\nCatatan: {pesan}"
    await _render(cb, _mon_detail_teks(str(cfg.get("nama") or kode), m, alamat,
                                       tambahan), _kb_mon_detail(kode))


def _mon_target_cfg(target: str) -> tuple[dict | None, str]:
    target = (target or "").strip()
    if target.lower() == "pusat":
        return sistem.baca_pusat(), "pusat"
    cfg = sistem.baca_cabang().get(target.upper())
    return cfg, target.upper()


@router.callback_query(F.data.startswith("mon:log:"))
async def cb_mon_log(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    target = cb.data.split(":", 2)[2]
    cfg, kode = _mon_target_cfg(target)
    if not cfg:
        await _jawab(cb, "Box tidak ditemukan.", True)
        return
    await _jawab(cb, "Membaca log…")
    perintah = "journalctl -u absensi-v2 -p err -n 15 --no-pager"
    if kode == "pusat":
        try:
            p = subprocess.run(perintah.split(), capture_output=True, text=True,
                               timeout=10)
            keluaran = ((p.stdout or "") + (p.stderr or "")).strip()
        except Exception as exc:  # noqa: BLE001
            keluaran = f"{type(exc).__name__}: {exc}"
    else:
        ok, out, err = await asyncio.to_thread(
            sistem.ssh_eksekusi, sistem.ip_efektif(cfg),
            cfg.get("ssh_user") or "root", cfg.get("ssh_pass") or "",
            perintah + " 2>&1", 10)
        keluaran = (out if ok else (err or out)).strip()
    isi = _html.escape(keluaran or "(tidak ada baris error)")
    asal = "pusat" if kode == "pusat" else f"cabang {kode}"
    kembali = "mon:pusat" if kode == "pusat" else f"mon:srv:{kode}"
    await _render(
        cb,
        f"<b>📜 Log Error — {asal}</b>\n{GARIS}\n"
        f"<pre>{isi}</pre>\n"
        f"<i>15 baris terakhir · hanya baca</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Muat Ulang", callback_data=f"mon:log:{kode}")],
            [InlineKeyboardButton(text="🔙 Kembali", callback_data=kembali)],
        ]))


@router.callback_query(F.data.startswith("mon:restart_ok:"))
async def cb_mon_restart_ok(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    target = cb.data.split(":", 2)[2]
    tiket = _MON_RESTART.pop(cb.from_user.id, None)
    if not tiket or tiket[0] != target or _mono() - tiket[1] > 60:
        await _render(cb, "⏱️ Konfirmasi kedaluwarsa. Silakan ulangi.\n\n"
                          + _mon_ringkasan(), _kb_mon_utama())
        return
    cfg, kode = _mon_target_cfg(target)
    if not cfg:
        await _jawab(cb, "Box tidak ditemukan.", True)
        return
    nama = _mon_nama_pusat(cfg) if kode == "pusat" else (cfg.get("nama") or kode)
    await _render(cb, f"<b>🔁 Merestart layanan di {nama}…</b>\n\n"
                      "Bot akan menyala kembali dalam ±10 detik.",
                  _kb_mon_utama())
    if kode == "pusat":
        subprocess.Popen(["systemctl", "restart", SERVICE_NAME],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    else:
        await asyncio.to_thread(
            sistem.ssh_eksekusi, sistem.ip_efektif(cfg),
            cfg.get("ssh_user") or "root", cfg.get("ssh_pass") or "",
            "systemctl restart absensi-v2 || systemctl restart shop-agent", 20)


@router.callback_query(F.data.startswith("mon:restart_batal:"))
async def cb_mon_restart_batal(cb: CallbackQuery, state: FSMContext) -> None:
    _MON_RESTART.pop(cb.from_user.id, None)
    target = cb.data.split(":", 2)[2]
    if target.lower() == "pusat":
        await cb_mon_pusat(cb, state)
    else:
        await cb_mon_srv(cb, state)


@router.callback_query(F.data.startswith("mon:restart:"))
async def cb_mon_restart(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    await state.clear()
    target = cb.data.split(":", 2)[2]
    cfg, kode = _mon_target_cfg(target)
    if not cfg:
        await _jawab(cb, "Box tidak ditemukan.", True)
        return
    nama = _mon_nama_pusat(cfg) if kode == "pusat" else (cfg.get("nama") or kode)
    _MON_RESTART[cb.from_user.id] = (target, _mono())
    await _render(
        cb,
        f"<b>🔁 Restart Service — {nama}</b>\n{GARIS}\n"
        "Layanan absensi akan dimuat ulang:\n"
        "• Bot berhenti ±5-10 detik\n"
        "• Absen & dashboard tidak tersedia sementara\n"
        "• Data tidak terpengaruh\n\nLanjutkan?",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Ya, restart sekarang",
                                  callback_data=f"mon:restart_ok:{target}")],
            [InlineKeyboardButton(text="❌ Batal",
                                  callback_data=f"mon:restart_batal:{target}")],
        ]))


def _mon_tailscale_status(ringkas: bool = True) -> str:
    try:
        p = subprocess.run(["tailscale", "status"] + (["--peers=false"] if ringkas else []),
                           capture_output=True, text=True, timeout=6)
        keluaran = ((p.stdout or "") + (p.stderr or "")).strip()
        if p.returncode != 0:
            return f"🔴 {keluaran or 'tailscale tidak menjawab'}"
        baris = keluaran.splitlines()
        return "\n".join(baris[:8]) if baris else "🟡 belum terhubung"
    except FileNotFoundError:
        return "🔴 tailscale belum terpasang"
    except Exception as exc:  # noqa: BLE001
        return f"🔴 {type(exc).__name__}: {exc}"


def _mon_ip_publik() -> str:
    try:
        import urllib.request
        with urllib.request.urlopen("https://api.ipify.org", timeout=4) as r:
            return r.read().decode("utf-8", "replace").strip() or "-"
    except Exception:  # noqa: BLE001
        return "tidak terbaca"


@router.callback_query(F.data == "mon:net")
async def cb_mon_net(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _jawab(cb, "Mengecek jaringan…")
    ip_rows = "".join(f"  {d.get('jenis', '-'):<10} <code>{d.get('ip')}</code>"
                      f" {'🟢' if d.get('aktif') else '⚪'}\n" for d in _ip_lokal())
    cabang_rows = ""
    for kode, cfg in sorted(sistem.cabang_saja().items()):
        ip = sistem.ip_efektif(cfg)
        hidup, ms = _ping(ip) if ip else (False, None)
        cabang_rows += (f"• {cfg.get('nama') or kode}: "
                        + (f"🟢 {ms or '?'} ms" if hidup else "🔴 tidak menjawab") + "\n")
    await _render(
        cb,
        f"<b>🌐 Konektivitas</b>\n{GARIS}\n"
        f"<b>Tailscale</b>\n<pre>{_html.escape(_mon_tailscale_status())}</pre>\n"
        f"<b>IP pusat</b>\n{ip_rows or '  <i>tidak terdeteksi</i>'}\n"
        f"  Publik : <code>{_html.escape(_mon_ip_publik())}</code>\n\n"
        f"<b>Ping cabang</b>\n{cabang_rows or '<i>belum ada cabang</i>'}\n"
        "<i>Read-only: tidak ada data yang diubah.</i>",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔐 Detail VPN", callback_data="mon:vpn")],
            [InlineKeyboardButton(text="🔄 Refresh", callback_data="mon:net")],
            [InlineKeyboardButton(text="🔙 Kembali", callback_data="mon:refresh")],
        ]))


@router.callback_query(F.data == "mon:vpn")
async def cb_mon_vpn(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _jawab(cb, "Mengecek Tailscale…")
    status_n = _mon_tailscale_status(ringkas=False)
    rows = ""
    for kode, cfg in sorted(sistem.cabang_saja().items()):
        ip = str(cfg.get("tailscale_ip") or "").strip()
        nama = cfg.get("nama") or kode
        if not ip:
            rows += f"• {nama}: <i>IP Tailscale kosong</i>\n"
            continue
        try:
            p = subprocess.run(["tailscale", "ping", "-c", "1", ip],
                               capture_output=True, text=True, timeout=6)
            keluaran = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()
            ok = p.returncode == 0
            ket = keluaran[-1] if keluaran else "tanpa jawaban"
            rows += f"• {nama} <code>{ip}</code>: {'🟢' if ok else '🔴'} {_html.escape(ket[:90])}\n"
        except FileNotFoundError:
            rows += f"• {nama}: 🔴 tailscale belum terpasang\n"
        except Exception as exc:  # noqa: BLE001
            rows += f"• {nama}: 🔴 {type(exc).__name__}\n"
    await _render(
        cb,
        f"<b>🔐 VPN / Tailscale</b>\n{GARIS}\n"
        f"<pre>{_html.escape(status_n)}</pre>\n"
        f"<b>Tailscale ping</b>\n{rows or '<i>belum ada cabang</i>'}",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Refresh", callback_data="mon:vpn")],
            [InlineKeyboardButton(text="🔙 Kembali", callback_data="mon:net")],
        ]))


def _mon_backup_teks(pesan: str = "") -> str:
    b = sistem.muat().get("backup") or {}
    arsip = sistem.riwayat_backup(1)
    log = sistem.hasil_backup_terakhir()
    disk = sistem.info_disk(str(b.get("tujuan") or ""))
    gagal_terakhir = bool(log and not log.get("ok")
                          and (not arsip or log.get("waktu_dt") >= arsip[0]["waktu"]))
    if gagal_terakhir:
        terakhir = (f"🔴 gagal · {log.get('waktu')} · "
                    f"{_html.escape(str(log.get('pesan') or 'tanpa keterangan'))}")
    elif arsip:
        a = arsip[0]
        umur = (db.now_wib().replace(tzinfo=None) - a["waktu"]).total_seconds()
        status = "🟢 sukses" if umur < 86400 else "🟡 lebih dari 24 jam"
        terakhir = (f"{status} · {a['waktu_teks']} WIB · "
                    f"{a['ukuran_teks']}")
    else:
        terakhir = "🔴 belum ada arsip"
    return (
        f"<b>💾 Backup &amp; DB</b>\n{GARIS}\n"
        f"Tujuan  : <code>{_html.escape(str(b.get('tujuan') or '-'))}</code>\n"
        f"Remote  : {'ya · ' + _html.escape(str(b.get('host') or '-')) if b.get('remote') else 'tidak'}\n"
        f"Jadwal  : {b.get('jam') or '02:00'} WIB · simpan {b.get('simpan') or 30} arsip\n"
        f"Terakhir: {terakhir}\n"
        f"Sisa disk: <b>{disk.get('teks_bebas')}</b> dari {disk.get('teks_total')} "
        f"({disk.get('persen')}% terpakai)\n"
        + (f"\n{pesan}\n" if pesan else "")
        + "<i>Arsip berisi database + kode program.</i>"
    )


def _kb_mon_backup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💾 Backup Sekarang", callback_data="mon:backup_now")],
        [InlineKeyboardButton(text="📜 Riwayat Backup", callback_data="mon:backup_hist")],
        [InlineKeyboardButton(text="🔙 Kembali", callback_data="mon:refresh")],
    ])


@router.callback_query(F.data == "mon:backup")
async def cb_mon_backup(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _mon_backup_teks(), _kb_mon_backup())


@router.callback_query(F.data == "mon:backup_hist")
async def cb_mon_backup_hist(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    arsip = sistem.riwayat_backup(5)
    if not arsip:
        await _render(cb, "<b>📜 Riwayat Backup</b>\n\n"
                          "<i>Belum ada arsip backup.</i>", _kb_mon_backup())
        return
    baris = "\n".join(f"✅ <code>{a['waktu_teks']}</code> · {a['ukuran_teks']} · "
                      f"{_html.escape(a['nama'])}" for a in arsip)
    await _render(cb, f"<b>📜 Riwayat Backup</b>\n{GARIS}\n{baris}",
                  _kb_mon_backup())


@router.callback_query(F.data == "mon:backup_now")
async def cb_mon_backup_now(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    await state.clear()
    _MON_BACKUP_MENUNGGU[cb.from_user.id] = _mono()
    await _render(
        cb,
        "<b>💾 Backup Sekarang</b>\n\n"
        "Backup database + kode akan dibuat sekarang, lalu dikirim ke tujuan "
        "remote bila diaktifkan.\n\nLanjutkan?",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Ya, jalankan",
                                  callback_data="mon:backup_now_ok")],
            [InlineKeyboardButton(text="❌ Batal", callback_data="mon:backup")],
        ]))


@router.callback_query(F.data == "mon:backup_now_ok")
async def cb_mon_backup_now_ok(cb: CallbackQuery, state: FSMContext) -> None:
    adm = await _get_admin_or_notify(cb)
    if not adm:
        return
    mulai = _MON_BACKUP_MENUNGGU.pop(cb.from_user.id, None)
    if not mulai or _mono() - mulai > 60:
        await _render(cb, "⏱️ Konfirmasi kedaluwarsa. Silakan ulangi.\n\n"
                          + _mon_backup_teks(), _kb_mon_backup())
        return
    uid = cb.from_user.id
    if uid in _MON_BACKUP_SIBUK and _mono() - _MON_BACKUP_SIBUK[uid] < 180:
        await _jawab(cb, "Backup masih berjalan, tunggu…", True)
        return
    _MON_BACKUP_SIBUK[uid] = _mono()
    await _render(cb, "<b>💾 Backup sedang berjalan…</b>\n\n"
                      "Menyiapkan database dan arsip. Mohon tunggu.", _kb_mon_backup())
    try:
        import panel_admin as _panel
        ok, pesan = await asyncio.to_thread(sistem.jalankan_backup, _panel)
        teks = ("✅ " if ok else "❌ ") + _html.escape(pesan)
    except Exception as exc:  # noqa: BLE001
        teks = f"❌ {type(exc).__name__}: {exc}"
    finally:
        _MON_BACKUP_SIBUK.pop(uid, None)
    await _render(cb, _mon_backup_teks(teks), _kb_mon_backup())


def _mon_alert_teks() -> str:
    a = _mon_ambang()
    return (
        f"<b>⚙️ Pengaturan Alert</b>\n{GARIS}\n"
        f"Suhu      : <b>{a.get('suhu', 70)}°C</b>\n"
        f"RAM       : <b>{a.get('ram', 85)}%</b>\n"
        f"Disk      : <b>{a.get('disk', 85)}%</b>\n"
        f"Mati      : <b>{a.get('mati_menit', 10)} menit</b>\n\n"
        "Warna indikator: 🟢 normal · 🟡 melewati ambang · 🔴 mati/timeout.\n\n"
        "<i>Ubah lewat pesan, contoh: <code>suhu=70, ram=85, disk=85</code></i>"
    )


@router.callback_query(F.data == "mon:alert")
async def cb_mon_alert(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.clear()
    await _render(cb, _mon_alert_teks(), InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Ubah Ambang", callback_data="mon:alert_ubah")],
        [InlineKeyboardButton(text="🔄 Refresh", callback_data="mon:alert")],
        [InlineKeyboardButton(text="🔙 Kembali", callback_data="mon:refresh")],
    ]))


@router.callback_query(F.data == "mon:alert_ubah")
async def cb_mon_alert_ubah(cb: CallbackQuery, state: FSMContext) -> None:
    if not await _get_admin_or_notify(cb):
        return
    await state.set_state(AdminStates.waiting_alert)
    await _render(
        cb,
        "<b>✏️ Ubah Ambang Alert</b>\n\n"
        "Ketik nilai baru dalam satu pesan, contoh:\n"
        "<code>suhu=70, ram=85, disk=85</code>\n\n"
        "Boleh sebagian saja, mis. <code>suhu=65</code>. "
        "Tambahkan <code>mati_menit=10</code> bila perlu.",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Batal", callback_data="mon:alert")],
        ]))


@router.message(AdminStates.waiting_alert)
async def st_mon_alert(msg: Message, state: FSMContext) -> None:
    if not await _get_admin_or_notify(msg):
        return
    teks = (msg.text or "").strip()
    nilai: dict[str, int] = {}
    for kunci, angka in re.findall(r"([a-zA-Z_]+)\s*=\s*(\d+)", teks):
        kunci = kunci.lower()
        if kunci in ("suhu", "ram", "disk", "mati_menit"):
            nilai[kunci] = int(angka)
    if not nilai:
        await msg.answer("Format belum benar. Contoh: <code>suhu=70, ram=85, disk=85</code>",
                         parse_mode="HTML")
        return
    sistem.set_alert(**nilai)
    await state.clear()
    await msg.answer("✅ Ambang alert disimpan.\n\n" + _mon_alert_teks(),
                     reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                         [InlineKeyboardButton(text="🔄 Refresh", callback_data="mon:alert")],
                         [InlineKeyboardButton(text="🔙 Kembali", callback_data="mon:refresh")],
                     ]), parse_mode="HTML")


# ======== BAGIAN YANG DIPERTAHANKAN DARI VERSI BERJALAN ========

# ---------------- NAVIGASI KEMBALI ----------------
@router.callback_query(F.data.startswith("back:"))
async def cb_generic_back(cb: CallbackQuery, state: FSMContext) -> None:
    target = cb.data.split(":", 1)[1]
    handlers = {
        "absen": lambda: cb_menu_absen(cb),
        "bonus": lambda: cb_menu_bonus(cb),
        "libur": lambda: cb_menu_libur(cb),
        "kasbon": lambda: cb_menu_kasbon(cb),
        "menu:lembur": lambda: cb_menu_lembur(cb),
        "ubah_data": lambda: cb_menu_ubah_data(cb),
        "admin:home": lambda: cb_admin_home(cb, state),
        "admin:karyawan": lambda: cb_admin_karyawan(cb),
        "admin:nonaktif_list": lambda: cb_admin_nonaktif_list(cb),
        "admin:slip_list": lambda: cb_slip_list(cb),
        
        "admin:ranking": lambda: cb_admin_ranking(cb),
        "admin:toko": lambda: cb_admin_toko(cb),
        "admin:reg_list": lambda: cb_admin_reg_list(cb),
        "admin:name_list": lambda: cb_admin_name_list(cb),
        "admin:laporan": lambda: cb_admin_laporan(cb, state),
        "admin:keuangan": lambda: cb_admin_keuangan(cb, state),
        "admin:sistem": lambda: cb_admin_sistem(cb, state),
        "sys:pusat": lambda: cb_sys_pusat(cb, state),
        "admin:input_manual": lambda: cb_input_manual(cb, state),
        "admin:pengeluaran": lambda: cb_admin_pengeluaran_alias(cb, state),
        "admin:bonus_rules": lambda: cb_admin_bonus_rules(cb),
        "admin:absen_manual": lambda: cb_absen_manual(cb, state),
        "admin:jadwal": lambda: __import__("bot_jadwal").cb_jadwal(cb, state),
        "admin:lembur": lambda: cb_admin_lembur(cb, state),
        "admin:lembur_aturan": lambda: cb_lembur_aturan(cb),
        "admin:kasbon": lambda: cb_admin_kasbon(cb),
        "admin:kasbon_riwayat": lambda: cb_kasbon_riwayat_admin(cb),
    }
    if target.startswith("admin:emp:"):
        await cb_admin_emp_detail(cb, target.split(":")[-1])
        return
    if target.startswith("admin:kasbon_emp:"):
        await _render_kasbon_emp(cb, target.split(":")[-1])
        return
    if target.startswith("admin:emp_bonus:"):
        await _render_bonus_emp(cb, target.split(":")[-1])
        return
    if target.startswith("bonus:riwayat:"):
        await cb_bonus_riwayat_emp(cb)
        return
    fn = handlers.get(target)
    if fn:
        # Tinggalkan alur input apa pun supaya teks berikutnya tidak tersimpan
        # sebagai data (mis. keterangan kasbon yang sedang ditunggu).
        await state.clear()
        await fn()
    else:
        await show_home(cb, state)
