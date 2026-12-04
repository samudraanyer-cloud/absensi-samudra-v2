"""Jadwal tugas berkala di channel — mesin alur bertahap (satu modul generik).

Tiga tugas sesuai keputusan pemilik:

1. buka14  — Jumat 11.31: "Sudah tempel info buka kembali pukul 14.00?"
             sudah -> selesai ; belum -> tanya lagi tiap 10 menit sampai "sudah".
2. tinta   — Senin 09.00: "Udah cek tinta semua printer?"
             sudah -> tanya level: penuh (selesai) / habis -> tanya "sudah diisi?"
                 sudah diisi -> selesai ; belum diisi -> tanya lagi tiap 60 menit
             belum -> tanya lagi tiap 60 menit
3. barang  — Minggu 13.00: "Udah tulis barang kosong?"
             sudah -> selesai ; belum -> tanya lagi tiap 60 menit

Setiap tugas dikirim SATU pesan per toko ke channel. Setelah selesai, pesan
pertanyaan DIHAPUS dan diganti pesan status, contoh:

    ✅ Toko 2 sudah isi tinta
    Dicentang MAYA · 09.42

Modul ini tidak diimpor bot.py (mencegah impor sirkular); run.py mendaftarkan
router + loop-nya.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

import database as db
from bot import CHANNEL_ID, TEST_MODE, kirim_channel

router = Router()

# Senin=0 .. Minggu=6
HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
BULAN = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")

# batas kirim awal: lewat dari jam ini, tugas hari itu dianggap kedaluwarsa
JENDELA_MENIT = 360

# Tugas yang dikirim oleh modulnya sendiri (bukan loop ini). Baris aturannya
# tetap ada supaya jamnya bisa diatur dari panel/bot, tapi pengirimnya modul itu.
TUGAS_MESIN_SENDIRI = {"tutup_toko"}


def _tanya(teks: str, opsi: List[Tuple[str, str]], lanjut: Dict[str, Tuple[str, ...]]):
    return {"tanya": teks, "opsi": opsi, "lanjut": lanjut}


def langkah_untuk(alur: str, pertanyaan: str, teks_selesai: str) -> Dict[str, Any]:
    """Bangun alur langkah dari jenis alur yang dipilih di panel.

    Menambah jenis alur baru = menambah satu cabang di sini, bukan mengubah
    loop atau callback.
    """
    selesai = teks_selesai or "{toko} sudah selesai"
    std_opsi = [("sudah", "✅ Sudah"), ("belum", "⛔ Belum")]
    if alur == "tinta":
        return {
            "tanya": _tanya(pertanyaan or "Udah cek tinta semua printer?", std_opsi,
                            {"sudah": ("langkah", "level"), "belum": ("ulang", "tanya")}),
            "level": _tanya("Tinta printer masih <b>penuh</b> atau <b>habis</b>?",
                            [("penuh", "✅ Penuh"), ("habis", "⛔ Habis")],
                            {"penuh": ("selesai", selesai), "habis": ("langkah", "isi")}),
            "isi": _tanya("Sudah diisi tintanya?",
                          [("diisi", "✅ Sudah diisi"), ("belum", "⛔ Belum diisi")],
                          {"diisi": ("selesai", selesai), "belum": ("ulang", "isi")}),
        }
    return {
        "tanya": _tanya(pertanyaan or "Sudah dikerjakan?", std_opsi,
                        {"sudah": ("selesai", selesai), "belum": ("ulang", "tanya")}),
    }


def aturan_aktif() -> List[Dict[str, Any]]:
    """Aturan dari panel (tabel jadwal_tugas_aturan); kosong -> pakai TASKS bawaan."""
    init_db()
    try:
        with db.get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM jadwal_tugas_aturan WHERE aktif = 1").fetchall()
    except Exception:  # noqa: BLE001
        rows = []
    hasil = []
    for r in rows:
        d = dict(r)
        try:
            jam, menit = (int(x) for x in str(d.get("jam") or "09:00").split(":")[:2])
        except ValueError:
            continue
        hasil.append({
            "key": d["key"],
            "nama": d.get("nama") or d["key"],
            "jadwal": (int(d["hari"]), jam, menit),
            "tiap_hari": bool(d.get("tiap_hari")),
            "ulang_menit": int(d.get("ulang_menit") or 60),
            "awal": "tanya",
            "langkah": langkah_untuk(d.get("alur") or "ya_tidak",
                                     d.get("pertanyaan") or "",
                                     d.get("teks_selesai") or ""),
        })
    return hasil or [dict(key=k, **v) for k, v in TASKS.items()]


def task_dari(row: Dict[str, Any]) -> Dict[str, Any]:
    """Ambil definisi tugas untuk satu baris jadwal_tugas (key bisa dari panel)."""
    for t in aturan_aktif():
        if t["key"] == row.get("task_key"):
            return t
    return TASKS.get(row.get("task_key") or "", {})


class _TaskAkses(dict):
    """Dict TASKS yang tetap bisa diakses per key lewat aturan panel."""

    def get(self, key, default=None):
        for t in aturan_aktif():
            if t["key"] == key:
                return t
        return super().get(key, default)

    def __getitem__(self, key):
        got = self.get(key)
        if got is None:
            raise KeyError(key)
        return got


# Struktur alur:
#   ("selesai", "<teks status>")        -> tugas rampung
#   ("langkah", "<kunci langkah>")      -> lanjut ke pertanyaan berikut
#   ("ulang", "<kunci langkah>")        -> tanya lagi langkah itu setelah N menit
TASKS: Dict[str, Dict[str, Any]] = {
    "buka14": {
        "nama": "Info buka pukul 14.00",
        "jadwal": (4, 11, 31),          # Jumat
        "ulang_menit": 10,
        "awal": "tanya",
        "langkah": {
            "tanya": _tanya(
                "Sudah tempel info <b>buka kembali pukul 14.00</b>?",
                [("sudah", "✅ Sudah"), ("belum", "⛔ Belum")],
                {
                    "sudah": ("selesai", "{toko} sudah tempel info buka pukul 14.00"),
                    "belum": ("ulang", "tanya"),
                },
            ),
        },
    },
    "tinta": {
        "nama": "Cek tinta printer",
        "jadwal": (0, 9, 0),            # Senin
        "ulang_menit": 60,
        "awal": "cek",
        "langkah": {
            "cek": _tanya(
                "Udah cek tinta semua printer?",
                [("sudah", "✅ Sudah"), ("belum", "⛔ Belum")],
                {
                    "sudah": ("langkah", "level"),
                    "belum": ("ulang", "cek"),
                },
            ),
            "level": _tanya(
                "Tinta printer masih <b>penuh</b> atau <b>habis</b>?",
                [("penuh", "✅ Penuh"), ("habis", "⛔ Habis")],
                {
                    "penuh": ("selesai", "{toko} sudah cek tinta, masih penuh"),
                    "habis": ("langkah", "isi"),
                },
            ),
            "isi": _tanya(
                "Sudah diisi tintanya?",
                [("diisi", "✅ Sudah diisi"), ("belum", "⛔ Belum diisi")],
                {
                    "diisi": ("selesai", "{toko} sudah isi tinta"),
                    "belum": ("ulang", "isi"),
                },
            ),
        },
    },
    "barang": {
        "nama": "Tulis barang kosong",
        "jadwal": (6, 13, 0),           # Minggu
        "ulang_menit": 60,
        "awal": "tanya",
        "langkah": {
            "tanya": _tanya(
                "Udah tulis barang kosong?",
                [("sudah", "✅ Sudah"), ("belum", "⛔ Belum")],
                {
                    "sudah": ("selesai", "{toko} sudah tulis barang kosong"),
                    "belum": ("ulang", "tanya"),
                },
            ),
        },
    },
}

SKEMA = """
CREATE TABLE IF NOT EXISTS jadwal_tugas (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tanggal      TEXT NOT NULL,
    task_key     TEXT NOT NULL,
    shop_code    TEXT NOT NULL,
    shop_name    TEXT NOT NULL,
    langkah      TEXT NOT NULL,
    msg_id       INTEGER,
    status       TEXT NOT NULL DEFAULT 'aktif',
    teks_selesai TEXT,
    oleh         TEXT,
    next_at      TEXT,
    riwayat      TEXT NOT NULL DEFAULT '[]',
    created_at   TEXT NOT NULL,
    UNIQUE(tanggal, task_key, shop_code)
);
"""


# ------------------------------------------------------------------ DB
def init_db() -> None:
    with db.get_conn() as conn:
        conn.executescript(SKEMA)


def ambil(row_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with db.get_conn() as conn:
        r = conn.execute("SELECT * FROM jadwal_tugas WHERE id = ?", (row_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    try:
        d["riwayat_data"] = json.loads(d.get("riwayat") or "[]")
    except Exception:  # noqa: BLE001
        d["riwayat_data"] = []
    return d


def ada_hari_ini(tanggal: str, task_key: str, shop_code: str) -> bool:
    init_db()
    with db.get_conn() as conn:
        return bool(conn.execute(
            "SELECT id FROM jadwal_tugas WHERE tanggal=? AND task_key=? AND shop_code=?",
            (tanggal, task_key, shop_code)).fetchone())


def buat(tanggal: str, task_key: str, shop_code: str, shop_name: str,
         langkah: str) -> int:
    init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO jadwal_tugas (tanggal, task_key, shop_code, shop_name,"
            " langkah, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (tanggal, task_key, shop_code, shop_name, langkah, db.now_str()))
        return int(cur.lastrowid)


def simpan(row_id: int, **kw: Any) -> None:
    if not kw:
        return
    init_db()
    kol = ", ".join(f"{k} = ?" for k in kw)
    with db.get_conn() as conn:
        conn.execute(f"UPDATE jadwal_tugas SET {kol} WHERE id = ?",
                     (*kw.values(), row_id))


def belum_ditanya_ulang(tanggal: str) -> List[Dict[str, Any]]:
    """Baris aktif hari ini yang waktu tanyanya sudah lewat (perlu ditanya ulang).

    Dibatasi tanggal yang sama supaya pengingat tidak berjalan terus setelah
    hari berganti — tugas kemarin yang tidak pernah dijawab berhenti sendiri.
    """
    init_db()
    sekarang = db.now_str()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM jadwal_tugas WHERE status='aktif' AND tanggal = ?"
            " AND next_at IS NOT NULL AND next_at <= ?",
            (tanggal, sekarang)).fetchall()
    return [dict(r) for r in rows]


# -------------------------------------------------------------- render
def _tanggal_id(tanggal: str) -> str:
    try:
        y, m, d = (int(x) for x in str(tanggal).split("-"))
        dt = date(y, m, d)
    except (ValueError, TypeError):
        return str(tanggal or "")
    return f"{HARI[dt.weekday()]}, {d:02d} {BULAN[m - 1]} {y}"


def _langkah_dari(row: Dict[str, Any]) -> Dict[str, Any]:
    """Langkah aktif untuk satu baris; aman kalau aturannya sudah dihapus."""
    task = task_dari(row) or {}
    langkah = (task.get("langkah") or {}).get(row.get("langkah") or "")
    return langkah or {"tanya": "(tugas ini sudah tidak aktif)", "opsi": [], "lanjut": {}}


def render_tanya(row: Dict[str, Any]) -> str:
    task = task_dari(row) or {}
    langkah = _langkah_dari(row)
    toko = row.get("shop_name") or row.get("shop_code")
    kepala = f"📋 <b>{toko}</b> — {task.get('nama') or row.get('task_key')}"
    body = f"{kepala}\n\n{langkah['tanya']}"
    if row.get("next_at"):
        body += "\n\n<i>Ditunggu ya, ini pengingat ulang.</i>"
    return body


def keyboard_tanya(row: Dict[str, Any]) -> InlineKeyboardMarkup:
    langkah = _langkah_dari(row)
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=label, callback_data=f"jd:{row['id']}:{kode}")
        for kode, label in langkah.get("opsi") or []
    ]])


def render_selesai(row: Dict[str, Any]) -> str:
    teks = row.get("teks_selesai") or ""
    oleh = row.get("oleh") or "-"
    try:
        jam = (row.get("next_at") or "").split(" ")[1][:5].replace(":", ".")
    except Exception:  # noqa: BLE001
        jam = ""
    baris = [f"✅ <b>{teks}</b>", f"Dicentang {oleh}" + (f" · {jam}" if jam else "")]
    return "\n".join(baris)


# ---------------------------------------------------------------- loop
def _tugas_hari_ini(now: datetime) -> List[Tuple[str, Dict[str, Any]]]:
    hasil = []
    for task in aturan_aktif():
        key = task["key"]
        if key in TUGAS_MESIN_SENDIRI:
            continue          # ditangani modulnya sendiri, bukan loop ini
        hari, jam, menit = task["jadwal"]
        if not task.get("tiap_hari") and now.weekday() != hari:
            continue
        jadwal = now.replace(hour=jam, minute=menit, second=0, microsecond=0)
        if now < jadwal:
            continue
        if now > jadwal + timedelta(minutes=JENDELA_MENIT):
            continue
        hasil.append((key, task))
    return hasil


async def kirim_tanya(bot: Bot, row_id: int) -> Optional[int]:
    row = ambil(row_id)
    if not row:
        return None
    kirim = await kirim_channel(bot, render_tanya(row), reply_markup=keyboard_tanya(row))
    if not kirim:
        return None
    simpan(row_id, msg_id=int(kirim.message_id))
    return int(kirim.message_id)


async def jadwal_loop(bot: Bot) -> None:
    while True:
        await asyncio.sleep(20)
        try:
            if TEST_MODE or not CHANNEL_ID:
                continue
            now = db.now_wib()
            tanggal = now.strftime("%Y-%m-%d")

            # 1) kirim tugas baru sesuai jadwal
            jam_bersih = None
            try:
                from pembersih_channel import jam_bersih as _jam_bersih
                jam_bersih = _jam_bersih()
            except Exception:  # noqa: BLE001 - guard gagal, loop tetap jalan
                jam_bersih = None
            for key, task in _tugas_hari_ini(now):
                if jam_bersih and (now.hour, now.minute) >= jam_bersih:
                    continue          # jangan kirim yang akan lolos pembersihan
                for toko in db.list_shops():
                    kode = toko.get("shop_code") or ""
                    if not kode or kode == "TEMPAT_LAIN":
                        continue
                    if ada_hari_ini(tanggal, key, kode):
                        continue
                    rid = buat(tanggal, key, kode,
                               toko.get("shop_name") or kode, task["awal"])
                    await kirim_tanya(bot, rid)
                    print(f"[jadwal] kirim {tanggal} {key} {kode} id={rid}", flush=True)

            # 2) tanya ulang yang jatuh tempo: pesan lama dihapus, kirim baru
            for row in belum_ditanya_ulang(tanggal):
                lama = row.get("msg_id")
                if lama:
                    try:
                        await bot.delete_message(CHANNEL_ID, int(lama))
                    except Exception:  # noqa: BLE001
                        pass
                simpan(row["id"], msg_id=None, next_at=None)
                await kirim_tanya(bot, int(row["id"]))
                print(f"[jadwal] ulang id={row['id']} {row['task_key']} {row['shop_code']}",
                      flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[jadwal] loop error: {exc}", flush=True)


# ------------------------------------------------------------ callback
@router.callback_query(F.data.startswith("jd:"))
async def cb_jawab(cb: CallbackQuery) -> None:
    bagian = (cb.data or "").split(":")
    if len(bagian) != 3:
        await cb.answer("Tombol tidak dikenal.")
        return
    _, id_raw, kode = bagian
    try:
        row_id = int(id_raw)
    except ValueError:
        await cb.answer("Tombol tidak dikenal.")
        return

    row = ambil(row_id)
    if not row:
        await cb.answer("Data tugas tidak ditemukan.")
        return
    if row.get("status") != "aktif":
        await cb.answer("Tugas ini sudah selesai.")
        return

    task = task_dari(row)
    langkah = (task or {}).get("langkah", {}).get(row["langkah"])
    if not langkah or kode not in dict(langkah["opsi"]):
        await cb.answer("Pilihan tidak dikenal.")
        return

    emp = db.get_employee_by_tg(cb.from_user.id)
    if not emp or not emp.get("is_active"):
        await cb.answer(
            "Akun Telegram Anda belum terdaftar sebagai karyawan. Tekan /start di bot dulu.",
            show_alert=True)
        return

    aksi: Tuple[str, ...] = langkah["lanjut"].get(kode) or ("selesai", "")
    label = dict(langkah["opsi"]).get(kode, kode)
    riwayat = row.get("riwayat_data") or []
    riwayat.append({"langkah": row["langkah"], "jawab": kode,
                    "oleh": emp.get("full_name"),
                    "at": db.now_wib().strftime("%H:%M")})

    chat_id = getattr(getattr(cb.message, "chat", None), "id", None) or CHANNEL_ID
    msg_id = getattr(cb.message, "message_id", None) or row.get("msg_id")

    if aksi[0] == "selesai":
        status = str(aksi[1] or "").replace(
            "{toko}", row.get("shop_name") or row.get("shop_code") or "")
        simpan(row_id, langkah=row["langkah"], status="selesai", teks_selesai=status,
               oleh=emp.get("full_name") or "-", next_at=db.now_str(),
               riwayat=json.dumps(riwayat, ensure_ascii=False))
        baru = ambil(row_id) or row
        try:
            await cb.bot.edit_message_text(
                chat_id=chat_id, message_id=int(msg_id),
                text=render_selesai(baru), parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[jadwal] edit status gagal: {exc}", flush=True)
        await cb.answer(f"{label} — tugas selesai ✅")
        return

    if aksi[0] == "langkah":
        simpan(row_id, langkah=aksi[1], next_at=None,
               riwayat=json.dumps(riwayat, ensure_ascii=False))
        baru = ambil(row_id) or row
        try:
            await cb.bot.edit_message_text(
                chat_id=chat_id, message_id=int(msg_id),
                text=render_tanya(baru), reply_markup=keyboard_tanya(baru),
                parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[jadwal] edit lanjut gagal: {exc}", flush=True)
        await cb.answer(f"{label}")
        return

    # ("ulang", langkah) -> tanya lagi setelah N menit
    menit = int(task.get("ulang_menit") or 60)
    target = (db.now_wib() + timedelta(minutes=menit)).strftime("%Y-%m-%d %H:%M:%S")
    simpan(row_id, langkah=aksi[1], next_at=target,
           riwayat=json.dumps(riwayat, ensure_ascii=False))
    baru = ambil(row_id) or row
    try:
        await cb.bot.edit_message_text(
            chat_id=chat_id, message_id=int(msg_id),
            text=render_tanya(baru) + f"\n\n<i>Ditanya lagi {menit} menit lagi kalau belum.</i>",
            reply_markup=keyboard_tanya(baru), parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc).lower():
            print(f"[jadwal] edit ulang gagal: {exc}", flush=True)
    await cb.answer(f"{label} — ditanya lagi {menit} menit lagi")
