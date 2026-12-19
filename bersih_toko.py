"""Tugas berulang "Bersih toko" — checklist centang di channel.

Setiap hari pukul 08.50 bot mengirim satu pesan checklist per toko ke channel.
Pesan berisi tujuh item (PC 1..4, Mesin FC 1..2, Printer). Ketukan pertama atas
item menyunting pesan checklist itu sendiri menjadi pertanyaan konfirmasi
(callback `bsk:`) tanpa membuat pesan baru, sehingga pertanyaan tiap
toko selalu berada di pesan tokonya — ketukan itu TIDAK menulis apa pun ke DB, jadi
kalau konfirmasi diabaikan tidak ada yang tersimpan; item baru tercatat setelah
karyawan menekan ✅ Iya sudah pada pesan konfirmasi. Setelah ketujuh item ✅,
keyboard checklist dikosongkan, laporan final dikirim sebagai PESAN BARU ke
channel, lalu pesan checklist dihapus dan msg_id di-NULL-kan. Pengingat berupa
suntingan pesan checklist tiap 30 menit selama belum lengkap.

Bukti foto TIDAK dipakai sama sekali: tidak ada tabel foto, tidak ada handler
berkas, tidak ada instruksi kirim foto. Modul ini hanya berisi checklist tombol.

Modul ini tidak diimpor bot.py (mencegah impor sirkular); run.py mendaftarkan
router + loop-nya.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import database as db
import pindah_jaga
from bot import CHANNEL_ID, TEST_LOG, TEST_MODE, kirim_channel

router = Router()

KEY_ATURAN = "bersih_toko"
JAM_DEFAULT = "08:35"
KUNCI_JAM_MINGGU = "bersih_jam_minggu"
JEDA_INGAT_MENIT = 30
BATAS_INGAT = (23, 59)

KUNCI = ["pc1", "pc2", "pc3", "pc4", "fc1", "fc2", "printer",
         "produk1", "produk2"]
LABEL = {"pc1": "PC 1", "pc2": "PC 2", "pc3": "PC 3", "pc4": "PC 4",
         "fc1": "Mesin FC 1", "fc2": "Mesin FC 2", "printer": "Printer",
         "produk1": "Bersihkan Produk item",
         "produk2": "Merapikan Produk item"}
TANYA = "Yakin sudah dibersihkan debu pakai kanebo?"
# Pertanyaan konfirmasi khusus per bagian; yang tidak terdaftar pakai TANYA.
TANYA_PER = {"produk1": "Yakin produk item sudah dibersihkan?",
             "produk2": "Yakin produk item sudah dirapikan?"}


def tanya_bagian(k: str) -> str:
    return TANYA_PER.get(k) or TANYA
_TOTAL = len(KUNCI)

HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
BULAN = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")

SKEMA = """
CREATE TABLE IF NOT EXISTS bersih_toko (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tanggal        TEXT NOT NULL,
    shop_code      TEXT NOT NULL,
    shop_name      TEXT NOT NULL,
    msg_id         INTEGER,
    chat_id        INTEGER,
    laporan_msg_id INTEGER,
    created_at     TEXT NOT NULL,
    UNIQUE(tanggal, shop_code)
);
CREATE TABLE IF NOT EXISTS bersih_toko_item (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    bersih_id   INTEGER NOT NULL,
    bagian      TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'sudah',
    oleh_emp    TEXT,
    oleh_nama   TEXT,
    oleh_tg     INTEGER,
    at          TEXT,
    UNIQUE(bersih_id, bagian)
);
"""


# ------------------------------------------------------------------ DB
def init_db() -> None:
    with db.get_conn() as conn:
        conn.executescript(SKEMA)
        kolom = {r["name"] for r in conn.execute("PRAGMA table_info(bersih_toko)")}
        if "laporan_msg_id" not in kolom:
            conn.execute("ALTER TABLE bersih_toko ADD COLUMN laporan_msg_id INTEGER")
        # DB lama memakai kolom `area` (foto). Tabel lama diarsipkan, lalu tabel
        # berskema `bagian` dibuat ulang — tanpa menyentuh bersih_toko/foto.
        kolom_item = {r["name"] for r in
                      conn.execute("PRAGMA table_info(bersih_toko_item)")}
        if kolom_item and "bagian" not in kolom_item:
            conn.execute(
                "ALTER TABLE bersih_toko_item RENAME TO bersih_toko_item_lama")
            conn.execute(
                """CREATE TABLE bersih_toko_item (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    bersih_id   INTEGER NOT NULL,
                    bagian      TEXT NOT NULL,
                    status      TEXT NOT NULL DEFAULT 'sudah',
                    oleh_emp    TEXT,
                    oleh_nama   TEXT,
                    oleh_tg     INTEGER,
                    at          TEXT,
                    UNIQUE(bersih_id, bagian)
                )""")
        kolom_item = {r["name"] for r in
                      conn.execute("PRAGMA table_info(bersih_toko_item)")}
        if "status" not in kolom_item:
            conn.execute(
                "ALTER TABLE bersih_toko_item ADD COLUMN status TEXT NOT NULL"
                " DEFAULT 'sudah'")
        conn.commit()


def sudah_kirim(tanggal: str, shop_code: str) -> bool:
    init_db()
    with db.get_conn() as conn:
        return bool(conn.execute(
            "SELECT id FROM bersih_toko WHERE tanggal = ? AND shop_code = ?",
            (tanggal, shop_code)).fetchone())


def simpan_pesan(tanggal: str, shop_code: str, shop_name: str, msg_id: int,
                 chat_id=None) -> int:
    init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM bersih_toko WHERE tanggal = ? AND shop_code = ?",
            (tanggal, shop_code)).fetchone()
        if row:
            if chat_id is None:
                conn.execute("UPDATE bersih_toko SET msg_id = ? WHERE id = ?",
                             (msg_id, row["id"]))
            else:
                conn.execute(
                    "UPDATE bersih_toko SET msg_id = ?, chat_id = ? WHERE id = ?",
                    (msg_id, int(chat_id), row["id"]))
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO bersih_toko (tanggal, shop_code, shop_name, msg_id,"
            " chat_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (tanggal, shop_code, shop_name, msg_id,
             int(chat_id) if chat_id is not None else None, db.now_str()))
        return int(cur.lastrowid)


def ambil(bersih_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM bersih_toko WHERE id = ?",
                           (bersih_id,)).fetchone()
        return dict(row) if row else None


def ambil_item(bersih_id: int) -> Dict[str, Dict[str, Any]]:
    """Kunci bagian (`pc`, `printer`, `fotokopi`) -> baris item."""
    init_db()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM bersih_toko_item WHERE bersih_id = ?",
            (bersih_id,)).fetchall()
    return {r["bagian"]: dict(r) for r in rows if r["bagian"]}


def tandai(bersih_id: int, bagian: str, emp: Dict[str, Any],
           status: str = "sudah") -> None:
    init_db()
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO bersih_toko_item (bersih_id, bagian, status, oleh_emp,
                                          oleh_nama, oleh_tg, at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(bersih_id, bagian) DO UPDATE SET
                status    = excluded.status,
                oleh_emp  = excluded.oleh_emp,
                oleh_nama = excluded.oleh_nama,
                oleh_tg   = excluded.oleh_tg,
                at        = excluded.at
            """,
            (bersih_id, bagian, status, emp.get("emp_id"), emp.get("full_name"),
             emp.get("telegram_id"), db.now_wib().strftime("%H:%M")))
        conn.commit()


def hapus_bagian(bersih_id: int, bagian: str) -> None:
    init_db()
    with db.get_conn() as conn:
        conn.execute(
            "DELETE FROM bersih_toko_item WHERE bersih_id = ? AND bagian = ?",
            (bersih_id, bagian))
        conn.commit()


def jumlah_bagian(items: Dict[str, Dict[str, Any]]) -> int:
    return sum(1 for k in KUNCI
               if k in items and str(items[k].get("status") or "") == "sudah")


def lengkap(items: Dict[str, Dict[str, Any]]) -> bool:
    return all(k in items and str(items[k].get("status") or "") == "sudah"
               for k in KUNCI)


def simpan_laporan_msg(bersih_id: int, msg_id: int) -> None:
    with db.get_conn() as conn:
        conn.execute("UPDATE bersih_toko SET laporan_msg_id = ? WHERE id = ?",
                     (int(msg_id), bersih_id))
        conn.commit()


def chat_laporan(pesan: Dict[str, Any]) -> int:
    try:
        cid = int(pesan.get("chat_id") or 0)
    except (TypeError, ValueError):
        cid = 0
    return cid or int(CHANNEL_ID)


# -------------------------------------------------------------- render
def _judul_tanggal(tanggal: str) -> str:
    try:
        y, m, d = (int(x) for x in str(tanggal).split("-"))
        dt = date(y, m, d)
    except (ValueError, TypeError):
        return str(tanggal or "")
    return f"{HARI[dt.weekday()]}, {d:02d} {BULAN[m - 1]} {y}"


def _jam_at(entri: Dict[str, Any]) -> str:
    return str(entri.get("at") or "").replace(":", ".")


def _baris_item(items: Dict[str, Dict[str, Any]]) -> List[str]:
    baris: List[str] = []
    for k in KUNCI:
        ada = items.get(k) or {}
        label = LABEL[k]
        # Hanya status "sudah" yang tercentang. Baris "tanya" warisan alur lama
        # (ketukan yang langsung tersimpan dulu) dianggap belum selesai, sama
        # seperti item yang belum disentuh sama sekali.
        if str(ada.get("status") or "") != "sudah":
            baris.append(f"⬜ {label}")
            continue
        nama = str(ada.get("oleh_nama") or "").strip()
        jam = _jam_at(ada)
        ekor = ""
        if nama:
            ekor += f" — {nama}"
        if jam:
            ekor += f" · {jam}"
        baris.append(f"✅ {label}{ekor}")
    return baris


def render(pesan: Dict[str, Any], items: Dict[str, Dict[str, Any]],
           ingat_jam: Optional[str] = None) -> str:
    nama_toko = pesan.get("shop_name") or pesan.get("shop_code") or "-"
    leng = lengkap(items)
    n = jumlah_bagian(items)

    baris = [f"🧽 Bersih toko — <b>{nama_toko}</b>"]
    tanggal = _judul_tanggal(pesan.get("tanggal") or "")
    if tanggal:
        baris.append(tanggal)
    baris.append("")
    baris.append("Ketuk bagian yang sudah dibersihkan. "
                 "Laporan dikirim begitu semuanya selesai.")
    baris.append("")
    baris.extend(_baris_item(items))
    baris.append("")
    baris.append(f"Progress {n}/{_TOTAL} bagian")

    if leng:
        baris.append("")
        baris.append("Selesai dikerjakan. Terima kasih!")
    elif ingat_jam:
        baris.append("")
        baris.append(f"⏰ Belum lengkap ({n}/{_TOTAL}) — jam {ingat_jam}.")

    return "\n".join(baris)


def render_laporan(pesan: Dict[str, Any], items: Dict[str, Dict[str, Any]]) -> str:
    nama_toko = pesan.get("shop_name") or pesan.get("shop_code") or "-"
    tanggal = _judul_tanggal(pesan.get("tanggal") or "")
    jam = db.now_wib().strftime("%H:%M").replace(":", ".")
    judul = f"✅ Bersih toko selesai — <b>{nama_toko}</b>"
    if tanggal:
        judul += f"\n{tanggal} · {jam}"
    baris = [judul, ""]
    for k in KUNCI:
        ada = items.get(k) or {}
        nama = str(ada.get("oleh_nama") or "").strip() or "-"
        baris.append(f"✅ {LABEL[k]} — {nama} · {_jam_at(ada)}")
    return "\n".join(baris)


def keyboard(bersih_id: int, items: Dict[str, Dict[str, Any]]) -> InlineKeyboardMarkup:
    if lengkap(items):
        return InlineKeyboardMarkup(inline_keyboard=[])
    rows: List[List[InlineKeyboardButton]] = []
    for k in KUNCI:
        label = LABEL[k]
        ada = items.get(k)
        if not ada or str(ada.get("status") or "") != "sudah":
            # Belum selesai (termasuk baris "tanya" warisan alur lama): satu
            # tombol saja. Ketukannya hanya memicu pesan konfirmasi baru,
            # tidak menulis DB — lihat cb_tandai aksi "tanya".
            rows.append([
                InlineKeyboardButton(
                    text=f"⬜ {label}",
                    callback_data=f"bs:{bersih_id}:{k}:tanya"),
            ])
        else:
            rows.append([
                InlineKeyboardButton(
                    text=f"✅ {label}",
                    callback_data=f"bs:{bersih_id}:{k}:noop"),
                InlineKeyboardButton(
                    text="↩️ batal",
                    callback_data=f"bs:{bersih_id}:{k}:batal"),
            ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def keyboard_konfirmasi(bersih_id: int, k: str) -> InlineKeyboardMarkup:
    """Tombol pesan konfirmasi kanebo (namespace `bsk:`, terpisah dari `bs:`)."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✅ Iya sudah",
            callback_data=f"bsk:{bersih_id}:{k}:ya"),
        InlineKeyboardButton(
            text="✖ Belum",
            callback_data=f"bsk:{bersih_id}:{k}:batal"),
    ]])


# ------------------------------------------------------------ callback
async def _kirim_laporan(bot: Bot, chat: int, teks: str):
    """Kirim laporan final sebagai pesan baru; None bila mode uji."""
    if TEST_MODE:
        try:
            with open(TEST_LOG, "a", encoding="utf-8") as fh:
                fh.write(f"[bersih-toko] TERTAHAN laporan: {teks[:350]}\n")
        except OSError:
            pass
        return None
    return await bot.send_message(chat, teks, parse_mode="HTML")


async def _hapus_pesan_konfirmasi(cb: CallbackQuery) -> None:
    """Hapus pesan konfirmasi kanebo setelah dijawab.

    Error "message to delete" (pesan sudah hilang/dihapus orang lain) diabaikan.
    """
    pesan_cb = getattr(cb, "message", None)
    if pesan_cb is None:
        return
    chat_id = getattr(getattr(pesan_cb, "chat", None), "id", None)
    msg_id = getattr(pesan_cb, "message_id", None)
    if chat_id is None or msg_id is None:
        return
    try:
        chat_id = int(chat_id)
        msg_id = int(msg_id)
    except (TypeError, ValueError):
        pass
    bot = getattr(cb, "bot", None)
    try:
        if bot is not None and hasattr(bot, "delete_message"):
            await bot.delete_message(chat_id, msg_id)
        elif hasattr(pesan_cb, "delete"):
            await pesan_cb.delete()
    except Exception as exc:  # noqa: BLE001
        if "message to delete" not in str(exc).lower():
            print(f"[bersih-toko] hapus konfirmasi gagal: {exc}", flush=True)


async def _tanya_di_tempat(cb: CallbackQuery, pesan: Dict[str, Any],
                            bersih_id: int, k: str, items: Dict[str, Dict[str, Any]],
                            chat_id, msg_id) -> bool:
    """Sunting pesan checklist menjadi pertanyaan konfirmasi (tanpa pesan baru).

    Return True bila berhasil. Karena tidak ada pesan konfirmasi terpisah,
    pertanyaan toko 1 dan toko 2 tidak mungkin tertukar atau menumpuk.
    """
    if not msg_id:
        return False
    if chat_id is None:
        chat_id = chat_laporan(pesan)
    teks = f"{render(pesan, items)}\n\n❓ <b>{LABEL[k]}</b>\n{tanya_bagian(k)}"
    try:
        await cb.bot.edit_message_text(
            chat_id=chat_id, message_id=int(msg_id),
            text=teks, reply_markup=keyboard_konfirmasi(bersih_id, k),
            parse_mode="HTML")
        return True
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc).lower():
            print(f"[bersih-toko] sunting konfirmasi gagal: {exc}", flush=True)
        return False


async def _perbarui_checklist(cb: CallbackQuery, pesan: Dict[str, Any],
                              bersih_id: int, items: Dict[str, Dict[str, Any]],
                              chat_id, msg_id) -> None:
    """Sunting pesan checklist; bila lengkap kirim laporan final lalu hapus
    pesan checklist dan NULL-kan msg_id (perilaku lama, dipertahankan)."""
    if msg_id:
        try:
            await cb.bot.edit_message_text(
                chat_id=chat_id, message_id=int(msg_id),
                text=render(pesan, items),
                reply_markup=keyboard(bersih_id, items),
                parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[bersih-toko] edit checklist gagal: {exc}", flush=True)

    if lengkap(items) and not pesan.get("laporan_msg_id"):
        lapor = render_laporan(pesan, items)
        try:
            kirim = await _kirim_laporan(cb.bot, chat_laporan(pesan), lapor)
            if kirim is not None:
                simpan_laporan_msg(bersih_id, int(kirim.message_id))
                if msg_id:
                    try:
                        await cb.bot.delete_message(chat_id, int(msg_id))
                    except Exception as exc:  # noqa: BLE001
                        print(f"[bersih-toko] hapus checklist gagal: {exc}",
                              flush=True)
                    with db.get_conn() as conn:
                        conn.execute(
                            "UPDATE bersih_toko SET msg_id = NULL WHERE id = ?",
                            (bersih_id,))
                        conn.commit()
        except Exception as exc:  # noqa: BLE001
            print(f"[bersih-toko] kirim laporan gagal: {exc}", flush=True)


@router.callback_query(F.data.startswith("bs:"))
async def cb_tandai(cb: CallbackQuery) -> None:
    bagian = (cb.data or "").split(":")
    if len(bagian) != 4:
        await cb.answer("Tombol tidak dikenal.")
        return
    _, id_raw, k, aksi = bagian
    try:
        bersih_id = int(id_raw)
    except ValueError:
        await cb.answer("Tombol tidak dikenal.")
        return
    if k not in LABEL or aksi not in ("tanya", "ya", "batal", "noop"):
        await cb.answer("Tombol tidak dikenal.")
        return

    pesan = ambil(bersih_id)
    if not pesan:
        await cb.answer("Data tidak ditemukan.")
        return

    emp = db.get_employee_by_tg(cb.from_user.id)
    if not emp or not emp.get("is_active"):
        await cb.answer(
            "Akun Telegram Anda belum terdaftar sebagai karyawan. "
            "Tekan /start di bot dulu.", show_alert=True)
        return

    boleh, pesan_tolak = pindah_jaga.cek_boleh_kerja(
        cb.from_user.id, pesan.get("shop_code"), pesan.get("tanggal"))
    if not boleh:
        await cb.answer(pesan_tolak, show_alert=True)
        return

    label = LABEL[k]
    if aksi == "noop":
        ada_item = (ambil_item(bersih_id).get(k) or {})
        await cb.answer(f"✅ {label} sudah tercatat sejak {_jam_at(ada_item)}.")
        return

    if aksi == "tanya":
        # PENTING: ketukan ini TIDAK menyentuh DB. Pesan checklist itu sendiri
        # disunting menjadi pertanyaan konfirmasi (tanpa pesan baru) supaya
        # tidak menumpuk / tertukar antar toko.
        chat_id = getattr(getattr(cb.message, "chat", None), "id", None) \
            or pesan.get("chat_id") or chat_laporan(pesan)
        msg_id = getattr(cb.message, "message_id", None) or pesan.get("msg_id")
        ok = await _tanya_di_tempat(cb, pesan, bersih_id, k,
                                    ambil_item(bersih_id), chat_id, msg_id)
        if not ok:
            await cb.answer("Gagal menampilkan konfirmasi, ketuk lagi.",
                            show_alert=True)
            return
        await cb.answer(f"❓ {label} — jawab di pesan ini")
        return

    # Aksi di bawah ini menulis DB: "ya" adalah jalur lama pada pesan
    # checklist yang dibuat sebelum konfirmasi bsk: ada (keyboard() baru
    # tidak lagi membuat tombol itu), "batal" membatalkan item yang sudah ✅.
    if aksi == "ya":
        tandai(bersih_id, k, emp, status="sudah")
    else:
        hapus_bagian(bersih_id, k)

    items = ambil_item(bersih_id)
    n = jumlah_bagian(items)
    chat_id = getattr(getattr(cb.message, "chat", None), "id", None) or CHANNEL_ID
    msg_id = getattr(cb.message, "message_id", None) or pesan.get("msg_id")
    await _perbarui_checklist(cb, pesan, bersih_id, items, chat_id, msg_id)

    if aksi == "ya":
        await cb.answer(f"✅ {label} tercatat · {n}/{_TOTAL} bagian", show_alert=False)
    else:
        await cb.answer(f"✖ {label} dibatalkan · {n}/{_TOTAL} bagian", show_alert=False)


@router.callback_query(F.data.startswith("bsk:"))
async def cb_konfirmasi(cb: CallbackQuery) -> None:
    """Jawaban atas pesan konfirmasi kanebo (✅ Ya sudah / ✖ Belum)."""
    bagian = (cb.data or "").split(":")
    if len(bagian) != 4:
        await cb.answer("Tombol tidak dikenal.")
        return
    _, id_raw, k, aksi = bagian
    try:
        bersih_id = int(id_raw)
    except ValueError:
        await cb.answer("Tombol tidak dikenal.")
        return
    if k not in LABEL or aksi not in ("ya", "batal"):
        await cb.answer("Tombol tidak dikenal.")
        return

    # Konfirmasi hanya berlaku untuk checklist yang masih ada dan hari ini.
    pesan = ambil(bersih_id)
    hari_ini = db.now_wib().strftime("%Y-%m-%d")
    if not pesan or str(pesan.get("tanggal") or "") != hari_ini:
        # Jangan hapus pesan: kembalikan tampilan checklist-nya saja.
        if pesan:
            await _perbarui_checklist(
                cb, pesan, bersih_id, ambil_item(bersih_id), chat_laporan(pesan),
                pesan.get("msg_id") or getattr(cb.message, "message_id", None))
        await cb.answer("Konfirmasi sudah kedaluwarsa, ketuk ulang bagiannya.")
        return

    emp = db.get_employee_by_tg(cb.from_user.id)
    if not emp or not emp.get("is_active"):
        await cb.answer(
            "Akun Telegram Anda belum terdaftar sebagai karyawan. "
            "Tekan /start di bot dulu.", show_alert=True)
        return

    boleh, pesan_tolak = pindah_jaga.cek_boleh_kerja(
        cb.from_user.id, pesan.get("shop_code"), pesan.get("tanggal"))
    if not boleh:
        await cb.answer(pesan_tolak, show_alert=True)
        return

    label = LABEL[k]
    chat_id = chat_laporan(pesan)
    msg_id = pesan.get("msg_id") or getattr(cb.message, "message_id", None)

    if aksi == "batal":
        # Belum dibersihkan: DB tidak berubah, tampilkan checklist lagi.
        await _perbarui_checklist(cb, pesan, bersih_id, ambil_item(bersih_id),
                                  chat_id, msg_id)
        await cb.answer(f"✖ {label} belum dibersihkan")
        return

    # "ya" — baru sekarang item boleh tercatat sebagai sudah.
    tandai(bersih_id, k, emp, status="sudah")
    items = ambil_item(bersih_id)
    n = jumlah_bagian(items)
    # Yang disunting adalah pesan checklist toko ini (msg_id dari DB) —
    # tidak ada lagi pesan konfirmasi terpisah.
    await _perbarui_checklist(cb, pesan, bersih_id, items, chat_id, msg_id)
    await cb.answer(f"✅ {label} tercatat · {n}/{_TOTAL} bagian",
                    show_alert=False)


# ----------------------------------------------------------------- loop
def _jam_minggu() -> Optional[str]:
    """Jam kirim khusus Minggu (app_state); None = pakai jam harian biasa."""
    try:
        nilai = db.get_app_state(KUNCI_JAM_MINGGU)
    except Exception:  # noqa: BLE001
        return None
    return str(nilai).strip() if nilai else None


def _jam_aturan(atur: Optional[Dict[str, Any]],
                now: Optional[Any] = None) -> Optional[tuple]:
    """(jam, menit) dari baris aturan `bersih_toko`; None = jangan kirim.

    Baris yang dinonaktifkan dari web/bot (`aktif=0`) menghentikan pengiriman
    sepenuhnya. Jam disimpan sebagai "HH:MM" — pemisah "." (gaya 08.50) juga
    diterima supaya jam kustom tidak jatuh ke jam bawaan 08:50.

    Hari Minggu memakai jam tersendiri (`KUNCI_JAM_MINGGU` di app_state) bila
    diisi; Senin–Sabtu tetap memakai kolom `jam` pada aturan.
    """
    if not atur:
        return None
    try:
        if not int(atur.get("aktif") or 0):
            return None
    except (TypeError, ValueError):
        return None
    if now is None:
        now = db.now_wib()
    teks = str(atur.get("jam") or JAM_DEFAULT).strip().replace(".", ":")
    if getattr(now, "weekday", lambda: 0)() == 6:      # 6 = Minggu
        khusus = _jam_minggu()
        if khusus:
            teks = khusus.replace(".", ":")
    try:
        j, m = (int(x) for x in teks.split(":")[:2])
        if not (0 <= j <= 23 and 0 <= m <= 59):
            raise ValueError("jam di luar rentang")
    except (TypeError, ValueError):
        j, m = (int(x) for x in JAM_DEFAULT.split(":"))
    return (j, m)


async def _kirim_pengingat(bot: Bot, now, tanggal: str, jadwal: tuple) -> None:
    """Sunting pesan checklist tiap 30 menit selama belum lengkap."""
    if (now.hour, now.minute) >= BATAS_INGAT:
        return
    init_db()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM bersih_toko WHERE tanggal = ?",
            (tanggal,)).fetchall()
    for r in rows:
        row = dict(r)
        items = ambil_item(int(row["id"]))
        if lengkap(items):
            continue
        kunci = f"bersih_ingat:{tanggal}:{row['shop_code']}"
        terakhir = db.get_app_state(kunci)
        if not terakhir:
            awal = now.replace(hour=jadwal[0], minute=jadwal[1],
                               second=0, microsecond=0)
            terakhir = awal.strftime("%Y-%m-%d %H:%M:%S")
            db.set_app_state(kunci, terakhir)
        try:
            from datetime import datetime
            lalu = datetime.strptime(str(terakhir), "%Y-%m-%d %H:%M:%S")
            if now.tzinfo is not None:
                lalu = lalu.replace(tzinfo=now.tzinfo)
        except Exception:  # noqa: BLE001
            lalu = None
        if lalu is None:
            db.set_app_state(kunci, now.strftime("%Y-%m-%d %H:%M:%S"))
            continue
        if (now - lalu).total_seconds() < JEDA_INGAT_MENIT * 60:
            continue
        if not row.get("msg_id"):
            try:
                baru = await bot.send_message(
                    chat_laporan(row), render(row, items,
                                              ingat_jam=now.strftime("%H.%M")),
                    reply_markup=keyboard(int(row["id"]), items),
                    parse_mode="HTML")
                with db.get_conn() as conn:
                    conn.execute("UPDATE bersih_toko SET msg_id = ? WHERE id = ?",
                                 (int(baru.message_id), int(row["id"])))
                    conn.commit()
                db.set_app_state(kunci, now.strftime("%Y-%m-%d %H:%M:%S"))
            except Exception as exc:  # noqa: BLE001
                print(f"[bersih-toko] kirim ulang pengingat gagal: {exc}",
                      flush=True)
            continue
        try:
            await bot.edit_message_text(
                chat_id=chat_laporan(row), message_id=int(row["msg_id"]),
                text=render(row, items, ingat_jam=now.strftime("%H.%M")),
                reply_markup=keyboard(int(row["id"]), items),
                parse_mode="HTML")
            db.set_app_state(kunci, now.strftime("%Y-%m-%d %H:%M:%S"))
        except Exception as exc:  # noqa: BLE001
            pesan_err = str(exc).lower()
            # Pesan checklist sudah dihapus pembersih / tidak ada: kirim ulang sebagai
            # pesan baru lalu pindahkan msg_id, jangan biarkan pengingat mati.
            if "not found" in pesan_err:
                try:
                    baru = await bot.send_message(
                        chat_laporan(row), render(row, items,
                                                  ingat_jam=now.strftime("%H.%M")),
                        reply_markup=keyboard(int(row["id"]), items),
                        parse_mode="HTML")
                    with db.get_conn() as conn:
                        conn.execute("UPDATE bersih_toko SET msg_id = ? WHERE id = ?",
                                     (int(baru.message_id), int(row["id"])))
                        conn.commit()
                    db.set_app_state(kunci, now.strftime("%Y-%m-%d %H:%M:%S"))
                    continue
                except Exception as exc2:  # noqa: BLE001
                    exc = exc2
            print(f"[bersih-toko] sunting pengingat gagal: {exc}", flush=True)


async def bersih_loop(bot: Bot) -> None:
    while True:
        await asyncio.sleep(20)
        try:
            if TEST_MODE or not CHANNEL_ID:
                continue

            # Jam & status aktif dibaca ulang dari DB tiap putaran (tidak
            # di-cache), supaya perubahan lewat web langsung berlaku hari itu.
            import panel_jadwal as pj
            try:
                atur = pj.aturan(KEY_ATURAN)
            except Exception as exc:  # noqa: BLE001
                print(f"[bersih-toko] baca aturan gagal: {exc}", flush=True)
                continue
            jadwal = _jam_aturan(atur, db.now_wib())
            if not jadwal:
                # Aturan tidak ada atau aktif=0: jangan kirim apa pun.
                continue

            now = db.now_wib()
            tanggal = now.strftime("%Y-%m-%d")
            jam, menit = jadwal
            if (now.hour * 60 + now.minute) < (jam * 60 + menit):
                continue

            for toko in db.list_shops():
                kode = toko.get("shop_code") or ""
                if not kode or kode == "TEMPAT_LAIN":
                    continue
                if sudah_kirim(tanggal, kode):
                    continue
                nama = toko.get("shop_name") or kode
                dasar = {"shop_name": nama, "shop_code": kode, "tanggal": tanggal}
                teks = render(dasar, {})
                kirim = await kirim_channel(
                    bot, teks,
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
                if not kirim:
                    if TEST_MODE:
                        simpan_pesan(tanggal, kode, nama, 0)
                    continue
                bersih_id = simpan_pesan(tanggal, kode, nama,
                                         int(kirim.message_id))
                await bot.edit_message_text(
                    chat_id=CHANNEL_ID,
                    message_id=int(kirim.message_id),
                    text=teks,
                    reply_markup=keyboard(bersih_id, {}),
                    parse_mode="HTML",
                )
                print(f"[bersih-toko] kirim {tanggal} {kode} "
                      f"msg={kirim.message_id}", flush=True)

            await _kirim_pengingat(bot, now, tanggal, jadwal)
        except Exception as exc:  # noqa: BLE001 - loop tidak boleh mati
            print(f"[bersih-toko] loop error: {exc}", flush=True)
