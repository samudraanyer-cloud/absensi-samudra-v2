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
import html
import json
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

import database as db
import pindah_jaga
from bot import CHANNEL_ID, TEST_MODE, kirim_channel

router = Router()

# Senin=0 .. Minggu=6
HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
BULAN = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")

# batas kirim awal: lewat dari jam ini, tugas hari itu dianggap kedaluwarsa
JENDELA_MENIT = 360

# Tugas yang dikirim oleh modulnya sendiri (bukan loop ini). Baris aturannya
# tetap ada supaya jamnya bisa diatur dari panel/bot, tapi pengirimnya modul itu.
TUGAS_MESIN_SENDIRI = {"tutup_toko", "bonus_rekap", "bersih_toko"}

# Langkah yang menunggu KETIKAN (bukan tombol) — diisi angka oleh karyawan.
MASUKAN_LANGKAH = {"tanya", "jumlah", "jumlah_aman", "jumlah_beli"}
# Batas pengingat ulang: setelah jam ini, tugas hari itu berhenti ditanya.
BATAS_ULANG = "23:59"

# Saran jumlah materai yang dibeli saat stok kurang (kebiasaan toko 30-50 pcs).
SARAN_BELI_MIN = 30
SARAN_BELI_MAX = 50

# Pesan pembuka (kirim sekali per key per hari, sebelum pertanyaan per toko).
PEMBUKA = {
    "stok_opname": "Harapkan semua toko melakukan stok opname, secara bertahap.",
}


def _kunci_pembuka_msg(key: str, tanggal: str) -> str:
    return f"jadwal_pembuka_msg:{key}:{tanggal}"

# Belanja materai di kantor pos makan 30-120 menit. Jangan ditanya ulang
# terlalu cepat, karyawan malah merasa dikejar saat masih di jalan.
BELI_MIN_MENIT = 30
BELI_TUNGGU_MENIT = 120

# Jeda tanya ulang khusus per langkah (menit). Langkah lain pakai ulang_menit.
TUNGGU_MENIT = {"beli": BELI_TUNGGU_MENIT}


def _tanya(teks: str, opsi: List[Tuple[str, str]], lanjut: Dict[str, Tuple[str, ...]]):
    return {"tanya": teks, "opsi": opsi, "lanjut": lanjut}


def langkah_untuk(alur: str, pertanyaan: str, teks_selesai: str) -> Dict[str, Any]:
    """Bangun alur langkah dari jenis alur yang dipilih di panel.

    Menambah jenis alur baru = menambah satu cabang di sini, bukan mengubah
    loop atau callback.
    """
    selesai = teks_selesai or "{toko} sudah selesai"
    std_opsi = [("sudah", "✅ Sudah"), ("belum", "⛔ Belum")]
    if alur == "materai":
        # Karyawan WAJIB mengetik angka pasti; tombol hanya jalan pintas yang
        # tetap harus dikonfirmasi angkanya.
        return {
            "tanya": _tanya(
                pertanyaan or ("Besok Minggu POS tutup. Cek materai, pastikan cukup "
                               "sampai Minggu malam."),
                [("cukup", "✅ Cukup, 30 ke atas"), ("kurang", "🛒 Kurang dari 30")],
                {"cukup": ("langkah", "jumlah_aman"), "kurang": ("langkah", "jumlah")}),
            # --- stok aman: cukup konfirmasi angkanya
            "jumlah_aman": _tanya(
                "Ketik <b>jumlah materai</b> sekarang (angka saja, contoh <code>32</code>):",
                [("batal", "↩️ Salah, kurang dari 30")],
                {"batal": ("langkah", "jumlah")}),
            # --- stok kurang: isi angka -> wajib beli
            "jumlah": _tanya(
                "Ketik <b>jumlah materai</b> sekarang (angka saja, contoh <code>24</code>):",
                [], {}),
            "beli": _tanya(
                f"🛒 <b>Wajib beli materai</b> — stok di bawah ambang, jangan tunggu "
                f"Minggu. Saran {SARAN_BELI_MIN}–{SARAN_BELI_MAX} pcs.",
                [("beli", "✅ Sudah beli"),
                 ("tunda", "⏳ Belum, masih di jalan")],
                {"beli": ("langkah", "jumlah_beli"),
                 "tunda": ("ulang", "beli")}),
            "jumlah_beli": _tanya(
                f"Berapa materai yang dibeli? Ketik <b>angka</b> "
                f"(contoh <code>{SARAN_BELI_MAX}</code>):",
                [], {}),
            "foto": _tanya(
                "📷 Kirim <b>1 foto bukti</b> (struk belanja atau foto materainya) "
                "ke chat bot ini.\n<i>Fotonya nanti tampil di channel menggantikan "
                "pesan ini.</i>",
                [], {}),
        }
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
    if alur == "stok_opname":
        return {
            "tanya": _tanya(
                pertanyaan or "{toko} sudah melakukan Stok Opname?",
                [("sudah", "✅ Sudah"), ("belum", "⛔ Belum")],
                {"sudah": ("langkah", "konfirmasi"), "belum": ("ulang", "tanya")}),
            "konfirmasi": _tanya(
                "Yakin sudah?",
                [("yakin", "✅ Ya, yakin"), ("batal", "↩️ Batal")],
                {"yakin": ("selesai", selesai), "batal": ("ulang", "tanya")}),
        }
    return {
        "tanya": _tanya(pertanyaan or "Sudah dikerjakan?", std_opsi,
                        {"sudah": ("selesai", selesai), "belum": ("ulang", "tanya")}),
    }


def pastikan_aturan_bawaan() -> None:
    """Pastikan tugas bawaan (termasuk 'materai') ada di tabel aturan.

    Dipanggil dari loop, bukan hanya dari halaman panel: kalau panel tidak
    pernah dibuka setelah update, tugas baru tidak akan pernah muncul.
    """
    try:
        import panel_jadwal as pj
    except Exception as exc:  # noqa: BLE001
        print(f"[jadwal] seed aturan gagal impor panel: {exc}", flush=True)
        return
    try:
        pj.pastikan_materai()
    except Exception as exc:  # noqa: BLE001
        print(f"[jadwal] seed materi gagal: {exc}", flush=True)
    try:
        pj.pastikan_bonus_rekap()
    except Exception as exc:  # noqa: BLE001
        print(f"[jadwal] seed bonus rekap gagal: {exc}", flush=True)
    try:
        pj.pastikan_bersih_toko()
    except Exception as exc:  # noqa: BLE001
        print(f"[jadwal] seed bersih toko gagal: {exc}", flush=True)
    try:
        pj.pastikan_stok_opname()
    except Exception as exc:  # noqa: BLE001
        print(f"[jadwal] seed stok opname gagal: {exc}", flush=True)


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
            "alur": d.get("alur") or "ya_tidak",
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
    chat_id      INTEGER,
    status       TEXT NOT NULL DEFAULT 'aktif',
    teks_selesai TEXT,
    oleh         TEXT,
    next_at      TEXT,
    riwayat      TEXT NOT NULL DEFAULT '[]',
    jumlah       INTEGER,
    jumlah_beli  INTEGER,
    file_id      TEXT,
    created_at   TEXT NOT NULL,
    UNIQUE(tanggal, task_key, shop_code)
);
"""

# Kolom yang ditambahkan setelah tabel terlanjur ada di produksi.
KOLOM_TAMBAHAN = {
    "chat_id": "INTEGER",
    "jumlah": "INTEGER",
    "jumlah_beli": "INTEGER",
    "file_id": "TEXT",
}


# ------------------------------------------------------------------ DB
def init_db() -> None:
    with db.get_conn() as conn:
        conn.executescript(SKEMA)
        ada = {r["name"] for r in conn.execute("PRAGMA table_info(jadwal_tugas)")}
        for kol, tipe in KOLOM_TAMBAHAN.items():
            if kol in ada:
                continue
            try:
                conn.execute(f"ALTER TABLE jadwal_tugas ADD COLUMN {kol} {tipe}")
                conn.commit()
                ada.add(kol)
            except Exception as exc:  # noqa: BLE001
                print(f"[jadwal] tambah kolom {kol} gagal: {exc}", flush=True)
        # PRAGMA tidak melihat kolom yang belum ter-commit -> pastikan sekali lagi.
        ada = {r["name"] for r in conn.execute("PRAGMA table_info(jadwal_tugas)")}
        hilang = [k for k in KOLOM_TAMBAHAN if k not in ada]
        if hilang:
            print(f"[jadwal] PERINGATAN kolom belum ada: {hilang}", flush=True)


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


def _tujuan(row: Dict[str, Any]) -> int:
    """Chat tempat pesan tugas ini tinggal: DM (uji coba) atau channel (asli)."""
    return int(row.get("chat_id") or CHANNEL_ID or 0)


def buat(tanggal: str, task_key: str, shop_code: str, shop_name: str,
         langkah: str, boleh_ulang: bool = True,
         chat_id: Optional[int] = None) -> int:
    """Buat baris tugas. `boleh_ulang=False` -> status 'lewat', tidak pernah ditanya.

    `chat_id` diisi hanya untuk uji coba di DM; tugas asli membiarkannya kosong
    supaya tetap dikirim ke channel.
    """
    init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO jadwal_tugas (tanggal, task_key, shop_code, shop_name,"
            " langkah, status, created_at, chat_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tanggal, task_key, shop_code, shop_name, langkah,
             "aktif" if boleh_ulang else "lewat", db.now_str(), chat_id))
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


AMBANG_MATERAI = 30


def ambang_materai() -> int:
    """Batas stok materai dianggap kurang (bisa diubah dari pengaturan)."""
    try:
        n = int(db.get_app_state("materai_ambang") or AMBANG_MATERAI)
    except (TypeError, ValueError):
        n = AMBANG_MATERAI
    return max(1, n)


# ---------------------------------------------------- materai satu pesan
# Alur materai memakai SATU pesan channel untuk semua toko. Baris tugas tetap
# satu per toko (state per toko tidak berubah), tetapi semua baris dalam satu
# kiriman berbagi msg_id yang sama. Penanda di app_state membedakan pesan
# gabungan baru dari baris materai lama (satu pesan per toko).
def _kunci_gabung(row: Dict[str, Any], msg_id: Any = None) -> str:
    mid = row.get("msg_id") if msg_id is None else msg_id
    return f"jadwal_gabung:{row.get('tanggal')}:{row.get('task_key')}:{int(mid or 0)}"


def _kunci_ingat(row_id: Any) -> str:
    return f"jadwal_ingat:{int(row_id)}"


def _kunci_dm(row_id: Any) -> str:
    return f"materai_dm:{int(row_id)}"


def karyawan_toko(shop_code: str, tanggal: str) -> List[Dict[str, Any]]:
    """Karyawan aktif yang absen di toko itu pada tanggal tugas."""
    if not shop_code:
        return []
    try:
        with db.get_conn() as conn:
            rows = conn.execute(
                "SELECT e.emp_id, e.full_name, e.telegram_id, e.role"
                " FROM attendances a JOIN employees e ON e.emp_id = a.emp_id"
                " WHERE a.work_date = ? AND a.mac_address_used LIKE ?"
                "   AND e.is_active = 1",
                (str(tanggal or ""), f"LOKASI:{shop_code}%")).fetchall()
    except Exception as exc:  # noqa: BLE001
        print(f"[jadwal] baca karyawan toko gagal: {exc}", flush=True)
        return []
    return [dict(r) for r in rows]


def _kode_toko_dari_mac(mac: str) -> str:
    s = str(mac or "").strip()
    if s.upper().startswith("LOKASI:"):
        s = s.split(":", 1)[1].strip()
    return s.split()[0] if s else ""


def _nama_toko(kode: str) -> str:
    kode = str(kode or "").strip()
    if not kode:
        return ""
    try:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT shop_name FROM shops WHERE shop_code = ?", (kode,)).fetchone()
    except Exception:  # noqa: BLE001
        row = None
    return str(row["shop_name"]) if row and row["shop_name"] else kode


def _toko_absen_hari_ini(tg_id: int, tanggal: str) -> Optional[str]:
    """Nama toko tempat karyawan absen pada tanggal tugas, bila ada."""
    try:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT a.mac_address_used FROM attendances a"
                " JOIN employees e ON e.emp_id = a.emp_id"
                " WHERE a.work_date = ? AND e.telegram_id = ? LIMIT 1",
                (str(tanggal or ""), int(tg_id))).fetchone()
    except Exception as exc:  # noqa: BLE001
        print(f"[jadwal] cek absen karyawan gagal: {exc}", flush=True)
        return None
    if not row:
        return None
    kode = _kode_toko_dari_mac(row["mac_address_used"])
    return _nama_toko(kode) if kode else None


def _boleh_isi_toko(row: Dict[str, Any], tg_id: int,
                    emp: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
    """Cek hak mengisi tugas toko: status jaga hari ini = toko tugas (admin bebas)."""
    return pindah_jaga.cek_boleh_kerja(
        tg_id, row.get("shop_code"), row.get("tanggal"))


def _is_gabungan(row: Dict[str, Any]) -> bool:
    """True bila baris ini bagian dari pesan materai gabungan (bukan baris lama)."""
    mid = row.get("msg_id")
    if not mid:
        return False
    try:
        if db.get_app_state(_kunci_gabung(row, mid)) == "1":
            return True
    except Exception:  # noqa: BLE001
        pass
    # Cadangan: baris baru buatan versi ini selalu berbagi msg_id. Baris lama
    # (satu pesan per toko) tidak punya baris lain dengan msg_id yang sama.
    try:
        init_db()
        with db.get_conn() as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM jadwal_tugas"
                " WHERE tanggal=? AND task_key=? AND msg_id=?",
                (row.get("tanggal"), row.get("task_key"), int(mid))).fetchone()[0]
        return int(n) > 1
    except Exception:  # noqa: BLE001
        return False


def grup_materai(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Semua baris yang berbagi satu pesan gabungan; baris lama -> dirinya sendiri."""
    if not _is_gabungan(row):
        return [row]
    init_db()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM jadwal_tugas WHERE tanggal=? AND task_key=? AND msg_id=?"
            " ORDER BY id",
            (row.get("tanggal"), row.get("task_key"), int(row["msg_id"]))).fetchall()
    return [dict(r) for r in rows] or [row]


def _label_toko(row: Dict[str, Any]) -> str:
    return str(row.get("shop_name") or row.get("shop_code") or "Toko")


def _jam_ringkas(nilai: Any) -> str:
    try:
        return str(nilai or "").split(" ")[1][:5]
    except (IndexError, AttributeError):
        return ""


def _baris_toko_gabungan(row: Dict[str, Any], final: bool = False) -> str:
    toko = html.escape(_label_toko(row))
    stok = row.get("jumlah")
    oleh = html.escape(str(row.get("oleh") or "-"))
    langkah = row.get("langkah") or ""
    if row.get("status") == "selesai":
        if langkah == "beli" and stok is not None:
            jam = _jam_ringkas(row.get("next_at"))
            ekor = f", {jam}" if jam else ""
            return f"{toko}: {stok} → sudah beli ({oleh}{ekor}) ✅"
        if stok is not None:
            jam = _jam_ringkas(row.get("next_at")) if final else ""
            ekor = f", {jam}" if jam else ""
            return f"{toko}: {stok} ✅ aman ({oleh}{ekor})"
        return f"{toko}: ✅ selesai ({oleh})"
    if langkah == "isi":
        return f"{toko}: ⏳ menunggu angka ({oleh})"
    if langkah == "beli" and stok is not None:
        return f"{toko}: {stok} ⚠️ silahkan membeli materai"
    return f"{toko}: —"


def pengingat_grup(rows: List[Dict[str, Any]]) -> Dict[int, str]:
    """Jam pengingat terakhir per baris yang belum selesai (dari app_state)."""
    hasil: Dict[int, str] = {}
    for r in rows:
        if r.get("status") == "selesai":
            continue
        try:
            jam = db.get_app_state(_kunci_ingat(r["id"]))
        except Exception:  # noqa: BLE001
            jam = None
        if jam:
            hasil[int(r["id"])] = str(jam)
    return hasil


def keyboard_gabungan(rows: List[Dict[str, Any]]) -> Optional[InlineKeyboardMarkup]:
    aktif = [r for r in rows if r.get("status") != "selesai"]
    if not aktif:
        return None
    tombol = [InlineKeyboardButton(text=_label_toko(r),
                                   callback_data=f"jd:{r['id']}:isi")
              for r in aktif if (r.get("langkah") or "") in ("tanya", "isi")]
    baris = [tombol[i:i + 4] for i in range(0, len(tombol), 4)]
    beli = [InlineKeyboardButton(text="✅ Sudah beli",
                                 callback_data=f"jd:{r['id']}:beli")
            for r in aktif if (r.get("langkah") or "") == "beli"]
    if beli:
        baris.append(beli)
    if not baris:
        return None
    return InlineKeyboardMarkup(inline_keyboard=baris)


def render_gabungan(rows: List[Dict[str, Any]],
                    pengingat: Optional[Dict[int, str]] = None
                    ) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    """Teks + keyboard satu pesan materai untuk semua toko.

    `rows` boleh baris palsu (tanpa DB) untuk pengujian; hanya nama tugas dan
    ambang yang dibaca dari DB dengan fallback aman.
    """
    if not rows:
        return "", None
    task = task_dari(rows[0]) or {}
    nama = html.escape(str(task.get("nama") or "Stok materai"))
    semua = all(r.get("status") == "selesai" for r in rows)
    if semua:
        baris = [f"✅ <b>{nama} — beres</b>"]
        baris += [_baris_toko_gabungan(r, final=True) for r in rows]
        return "\n".join(baris), None

    baris = [f"📋 <b>{nama}</b> — cukup sampai Senin pagi", ""]
    baris += [_baris_toko_gabungan(r) for r in rows]
    ingat = pengingat or {}
    tambahan = [
        f"⏳ {html.escape(_label_toko(r))} belum mengisi · diingatkan {ingat[int(r['id'])]}"
        for r in rows
        if r.get("status") != "selesai" and ingat.get(int(r["id"]))
    ]
    if tambahan:
        baris.append("")
        baris += tambahan
    baris += ["", "<i>Tekan tombol toko Anda, lalu ketik jumlahnya di chat bot.</i>"]
    return "\n".join(baris), keyboard_gabungan(rows)


def _target_ulang(task: Dict[str, Any], now: Optional[datetime] = None) -> str:
    try:
        menit = int(task.get("ulang_menit") or 60)
    except (TypeError, ValueError):
        menit = 60
    now = now or db.now_wib()
    return (now + timedelta(minutes=menit)).strftime("%Y-%m-%d %H:%M:%S")


async def kirim_gabungan(bot: Bot, row_ids: List[int]) -> Optional[int]:
    """Kirim satu pesan materai untuk semua baris; simpan msg_id yang sama."""
    rows = [ambil(int(rid)) for rid in row_ids]
    rows = [r for r in rows if r]
    if not rows:
        return None
    teks, keyboard = render_gabungan(rows)
    tujuan = _tujuan(rows[0])
    if tujuan and tujuan != CHANNEL_ID:
        kirim = await bot.send_message(tujuan, teks, parse_mode="HTML",
                                       reply_markup=keyboard)
    else:
        kirim = await kirim_channel(bot, teks, reply_markup=keyboard)
    if not kirim:
        return None
    msg_id = int(kirim.message_id)
    task = task_dari(rows[0]) or {}
    target = _target_ulang(task)
    for row in rows:
        kw: Dict[str, Any] = {"msg_id": msg_id, "next_at": target}
        if tujuan and tujuan != CHANNEL_ID:
            kw["chat_id"] = tujuan      # uji DM: semua baris berbagi chat yang sama
        simpan(int(row["id"]), **kw)
    db.set_app_state(_kunci_gabung(rows[0], msg_id), "1")
    return msg_id


async def edit_gabungan(bot: Bot, row: Dict[str, Any]) -> bool:
    """Edit pesan gabungan (bukan hapus/kirim ulang)."""
    if not _is_gabungan(row):
        return False
    grup = grup_materai(row)
    mid = row.get("msg_id") or grup[0].get("msg_id")
    if not mid:
        return False
    teks, keyboard = render_gabungan(grup, pengingat_grup(grup))
    try:
        await bot.edit_message_text(
            chat_id=_tujuan(row), message_id=int(mid), text=teks,
            reply_markup=keyboard, parse_mode="HTML")
        return True
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc).lower():
            print(f"[jadwal] edit gabungan materai gagal: {exc}", flush=True)
        return False


async def _dm_belum_isi(bot: Bot, row: Dict[str, Any]) -> int:
    """DM semua karyawan toko yang belum mengisi stok materai."""
    toko = html.escape(_label_toko(row))
    teks = (f"⏰ {toko} belum isi stok materai.\n"
            f"Tekan tombol {toko} di channel, lalu ketik jumlahnya ke bot ini.")
    terkirim = 0
    for emp in karyawan_toko(str(row.get("shop_code") or ""),
                             str(row.get("tanggal") or "")):
        tg_id = emp.get("telegram_id")
        if not tg_id:
            continue
        try:
            await bot.send_message(int(tg_id), teks, parse_mode="HTML")
            terkirim += 1
        except Exception as exc:  # noqa: BLE001
            print(f"[jadwal] DM pengingat materai ke {tg_id} gagal: {exc}",
                  flush=True)
    return terkirim


async def ulang_gabungan(bot: Bot, row: Dict[str, Any]) -> bool:
    """Pengingat ulang: edit pesan gabungan, jangan hapus lalu kirim baru."""
    if not _is_gabungan(row):
        return False
    grup = grup_materai(row)
    task = task_dari(row) or {}
    sekarang = db.now_str()
    jam = db.now_wib().strftime("%H:%M")
    target = _target_ulang(task)
    berubah = False
    for r in grup:
        if r.get("status") != "aktif" or (r.get("langkah") or "") == "selesai":
            continue
        if not r.get("next_at") or str(r.get("next_at")) > sekarang:
            continue
        row_id = int(r["id"])
        lama_next = str(r.get("next_at"))
        kunci_dm = _kunci_dm(row_id)
        try:
            sudah_dm = db.get_app_state(kunci_dm) == lama_next
        except Exception:  # noqa: BLE001
            sudah_dm = False
        if not sudah_dm:
            await _dm_belum_isi(bot, r)
            db.set_app_state(kunci_dm, lama_next)
        simpan(row_id, next_at=target)
        db.set_app_state(_kunci_ingat(row_id), jam)
        berubah = True
    if not berubah:
        return False
    await edit_gabungan(bot, ambil(int(row["id"])) or row)
    return True


def _materai_tanya(row: Dict[str, Any], langkah: Dict[str, Any]) -> str:
    """Pertanyaan materai dengan angka & tata bahasa yang benar.

    Tiap langkah punya kalimatnya sendiri; ini yang membuat pesan tidak
    terasa generik saat berubah tahap.
    """
    toko = row.get("shop_name") or row.get("shop_code") or ""
    nama = task_dari(row).get("nama") or "Stok materai"
    stok = row.get("jumlah")
    ambang = ambang_materai()

    if (row.get("langkah") or "") == "tanya":
        return (f"📋 <b>{toko}</b> — {nama}\n\n"
                "Besok Minggu POS tutup. Cek materai sekarang ya, pastikan cukup "
                "sampai Minggu malam.\n\n"
                f"<b>Ada berapa materai di kotak sekarang?</b> "
                f"(ambang aman: {ambang} pcs)\n\n"
                "<i>Tekan salah satu tombol di bawah, lalu kirim <b>angkanya</b> "
                "ke chat bot ini.</i>")

    if (row.get("langkah") or "") == "beli":
        return (f"📋 <b>{toko}</b> — {nama}\n\n"
                f"🛒 Stok <b>{stok} pcs</b>, di bawah {ambang} — <b>wajib beli</b>, "
                "jangan tunggu Minggu.\n"
                f"Saran beli: <b>{SARAN_BELI_MIN}–{SARAN_BELI_MAX} pcs</b> "
                "cukup sampai Minggu malam.\n\n"
                f"<i>Di kantor pos biasanya {BELI_MIN_MENIT}–{BELI_TUNGGU_MENIT} "
                "menit. Santai, gue tungguin.</i>\n\n"
                "<b>Sudah dapat materainya?</b>")

    if (row.get("langkah") or "") == "jumlah_beli":
        return (f"📋 <b>{toko}</b> — {nama}\n\n"
                f"Stok tadi <b>{stok} pcs</b>. Sekarang berapa yang <b>dibeli</b>?\n\n"
                f"Ketik angka materai yang dibeli (contoh <code>{SARAN_BELI_MAX}</code>):")

    if (row.get("langkah") or "") in ("jumlah", "jumlah_aman"):
        return (f"📋 <b>{toko}</b> — {nama}\n\n"
                f"{langkah.get('tanya') or ''}")

    return (f"📋 <b>{toko}</b> — {nama}\n\n"
            f"{langkah.get('tanya') or ''}")


def render_tanya(row: Dict[str, Any]) -> str:
    task = task_dari(row) or {}
    langkah = _langkah_dari(row)
    if (task.get("alur") or "") == "materai":
        body = _materai_tanya(row, langkah)
        if row.get("next_at"):
            if (row.get("langkah") or "") == "beli":
                body += ("\n\n<i>Masih di kantor pos? Kalau sudah dapat, "
                         "tekan ✅ Sudah beli.</i>")
            else:
                body += "\n\n<i>Ditunggu ya, ini pengingat ulang.</i>"
        return body
    toko = row.get("shop_name") or row.get("shop_code") or ""
    pertanyaan = str(langkah.get("tanya") or "").replace("{toko}", str(toko))
    kepala = f"📋 <b>{toko}</b> — {task.get('nama') or row.get('task_key')}"
    body = f"{kepala}\n\n{pertanyaan}"
    if row.get("next_at"):
        body += "\n\n<i>Ditunggu ya, ini pengingat ulang.</i>"
    return body


def keyboard_tanya(row: Dict[str, Any]) -> InlineKeyboardMarkup:
    langkah = _langkah_dari(row)
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=label, callback_data=f"jd:{row['id']}:{kode}")
        for kode, label in langkah.get("opsi") or []
    ]])


def _angka_dari(teks: str) -> Optional[int]:
    """Ambil bilangan bulat dari ketikan bebas: '32', '32 pcs', 'ada 32'."""
    if not teks:
        return None
    m = re.search(r"\d+", str(teks).replace(".", "").replace(",", ""))
    if not m:
        return None
    try:
        n = int(m.group(0))
    except ValueError:
        return None
    return n if 0 <= n <= 100000 else None


def render_selesai_materai(row: Dict[str, Any]) -> str:
    """Status akhir tugas materai: angka stok + angka beli + siapa."""
    toko = row.get("shop_name") or row.get("shop_code")
    stok = row.get("jumlah")
    beli = row.get("jumlah_beli")
    oleh = row.get("oleh") or "-"
    try:
        jam = (row.get("next_at") or "").split(" ")[1][:5].replace(":", ".")
    except Exception:  # noqa: BLE001
        jam = ""
    baris = [f"✅ <b>{toko} — materai aman</b>"]
    if stok is not None:
        akhir = f"Stok dilaporkan <b>{stok} pcs</b>"
        if beli:
            akhir += f", beli <b>{beli} pcs</b> → total <b>{int(stok) + int(beli)} pcs</b>"
        baris.append(akhir + f", cukup sampai Minggu malam.")
    else:
        baris.append("Belanja materai beres.")
    if row.get("file_id"):
        baris.append("📷 Foto bukti: terlampir")
    baris.append(f"Dikirim {oleh}" + (f" · {jam}" if jam else ""))
    return "\n".join(b for b in baris if b)


def render_selesai(row: Dict[str, Any]) -> str:
    task = task_dari(row) or {}
    if (task.get("alur") or "") == "materai":
        return render_selesai_materai(row)
    teks = row.get("teks_selesai") or ""
    oleh = row.get("oleh") or "-"
    try:
        jam = (row.get("next_at") or "").split(" ")[1][:5].replace(":", ".")
    except Exception:  # noqa: BLE001
        jam = ""
    if (task.get("alur") or "") == "stok_opname":
        baris = [f"✅ <b>{teks}</b>",
                 f"Dicentang oleh {oleh}" + (f" · {jam}" if jam else "")]
        return "\n".join(baris)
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
        # Tugas harian biasa tidak dikirim kalau jamnya sudah lewat jauh —
        # "cek tinta jam 09:00" yang muncul jam 15:00 tidak berguna. Tapi tugas
        # beralur "materai" diminta tetap hidup sampai 23:59.
        if (now > jadwal + timedelta(minutes=JENDELA_MENIT)
                and (task.get("alur") or "") != "materai"):
            continue
        hasil.append((key, task))
    return hasil


async def kirim_tanya(bot: Bot, row_id: int) -> Optional[int]:
    row = ambil(row_id)
    if not row:
        return None
    tujuan = _tujuan(row)
    if tujuan and tujuan != CHANNEL_ID:
        # Uji coba di DM: kirim langsung ke orangnya, jangan ke channel.
        kirim = await bot.send_message(tujuan, render_tanya(row), parse_mode="HTML",
                                       reply_markup=keyboard_tanya(row))
    else:
        kirim = await kirim_channel(bot, render_tanya(row),
                                    reply_markup=keyboard_tanya(row))
    if not kirim:
        return None
    simpan(row_id, msg_id=int(kirim.message_id))
    return int(kirim.message_id)


async def jadwal_loop(bot: Bot) -> None:
    pastikan_aturan_bawaan()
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
                pembuka_teks = PEMBUKA.get(key)
                pembuka_key = f"jadwal_pembuka:{key}:{tanggal}"
                pembuka_terkirim = bool(db.get_app_state(pembuka_key))
                alur = task.get("alur") or ""

                # Materai: baris tetap satu per toko, tetapi kirim SATU pesan
                # gabungan setelah semua baris hari ini dibuat.
                if alur == "materai":
                    ids: List[int] = []
                    for toko in db.list_shops():
                        kode = toko.get("shop_code") or ""
                        if not kode or kode == "TEMPAT_LAIN":
                            continue
                        if ada_hari_ini(tanggal, key, kode):
                            continue
                        if pembuka_teks and not pembuka_terkirim:
                            kirim = await kirim_channel(bot, pembuka_teks)
                            if kirim:
                                db.set_app_state(
                                    _kunci_pembuka_msg(key, tanggal),
                                    str(int(kirim.message_id)))
                            db.set_app_state(pembuka_key, "1")
                            pembuka_terkirim = True
                            print(f"[jadwal] pembuka {tanggal} {key}", flush=True)
                        ids.append(buat(tanggal, key, kode,
                                        toko.get("shop_name") or kode, task["awal"]))
                    if ids:
                        await kirim_gabungan(bot, ids)
                        print(f"[jadwal] kirim gabungan {tanggal} {key} ids={ids}",
                              flush=True)
                    continue

                for toko in db.list_shops():
                    kode = toko.get("shop_code") or ""
                    if not kode or kode == "TEMPAT_LAIN":
                        continue
                    if ada_hari_ini(tanggal, key, kode):
                        continue
                    # Tugas berjendela (bukan materai) yang jamnya sudah lewat
                    # tetap DICATAT tapi tidak dikirim — supaya kalau box baru
                    # hidup jam 23:00, channel tidak dibanjiri tugas basi.
                    telat = bool(jam_bersih) and (now.hour, now.minute) >= jam_bersih
                    if telat:
                        buat(tanggal, key, kode, toko.get("shop_name") or kode,
                             task["awal"], boleh_ulang=False)
                        print(f"[jadwal] lewat {tanggal} {key} {kode} "
                              f"(jam kirim sudah lewat)", flush=True)
                        continue
                    # Kirim pembuka sekali per (key, tanggal) sebelum baris pertama
                    # yang benar-benar dikirim. Tidak dikirim kalau tidak ada baris
                    # yang dikirim (semua lewat) — kondisi itu ditangani di atas.
                    if pembuka_teks and not pembuka_terkirim:
                        kirim = await kirim_channel(bot, pembuka_teks)
                        if kirim:
                            db.set_app_state(
                                _kunci_pembuka_msg(key, tanggal),
                                str(int(kirim.message_id)))
                        db.set_app_state(pembuka_key, "1")
                        pembuka_terkirim = True
                        print(f"[jadwal] pembuka {tanggal} {key}", flush=True)
                    rid = buat(tanggal, key, kode,
                               toko.get("shop_name") or kode, task["awal"])
                    await kirim_tanya(bot, rid)
                    print(f"[jadwal] kirim {tanggal} {key} {kode} id={rid}", flush=True)

            # 2) tanya ulang yang jatuh tempo. Materai: edit pesan gabungan.
            #    Alur lain tetap hapus pesan lama lalu kirim baru.
            #    Pengingat berhenti sendiri setelah BATAS_ULANG (23:59) supaya
            #    tidak ada tugas kemarin yang terus ditanya setelah hari berganti.
            batas_ulang_lewat = (now.hour, now.minute) >= (23, 59)
            sudah_ulang: set = set()
            for row in ([] if batas_ulang_lewat else belum_ditanya_ulang(tanggal)):
                if _is_gabungan(row):
                    kunci = (row.get("tanggal"), row.get("task_key"),
                             row.get("msg_id"))
                    if kunci in sudah_ulang:
                        continue
                    sudah_ulang.add(kunci)
                    if await ulang_gabungan(bot, row):
                        print(f"[jadwal] ulang gabungan id={row['id']} "
                              f"{row['task_key']}", flush=True)
                    continue
                lama = row.get("msg_id")
                if lama:
                    try:
                        await bot.delete_message(_tujuan(row), int(lama))
                    except Exception:  # noqa: BLE001
                        pass
                simpan(row["id"], msg_id=None, next_at=None)
                await kirim_tanya(bot, int(row["id"]))
                print(f"[jadwal] ulang id={row['id']} {row['task_key']} {row['shop_code']}",
                      flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[jadwal] loop error: {exc}", flush=True)


# ------------------------------------------------- masukan ketikan (materai)
# Menunggu angka disimpan di app_state per (karyawan, baris tugas), karena
# tidak semua karyawan punya telegram_id terdaftar saat menjawab.
def _kunci_masuk(tg_id: int) -> str:
    return f"jadwal_masuk:{int(tg_id)}"


def set_masuk(tg_id: int, row_id: int) -> None:
    db.set_app_state(_kunci_masuk(tg_id), str(int(row_id)))


def ambil_masuk(tg_id: int) -> Optional[int]:
    nilai = db.get_app_state(_kunci_masuk(tg_id))
    try:
        return int(nilai) if nilai else None
    except (TypeError, ValueError):
        return None


def hapus_masuk(tg_id: int) -> None:
    db.hapus_app_state(_kunci_masuk(tg_id))


@router.message(F.photo)
async def foto_bukti(message: Message) -> None:
    """Foto bukti untuk tugas jadwal masuk lewat sini.

    WAJIB didaftarkan SEBELUM handler foto lain (notice), karena run.py
    mendaftarkan router ini lebih dulu.
    """
    row_id = ambil_masuk(message.from_user.id)
    if not row_id:
        return                    # bukan untuk fitur ini -> biarkan handler lain
    row = ambil(row_id)
    if not row or row.get("status") != "aktif":
        hapus_masuk(message.from_user.id)
        await message.answer("Tugas ini sudah tidak berlaku. Tidak ada yang dikirim.")
        return
    task = task_dari(row) or {}
    if (task.get("alur") or "") != "materai" or (row.get("langkah") or "") != "foto":
        return                    # sedang tidak menunggu foto

    emp = db.get_employee_by_tg(message.from_user.id)
    nama = (emp or {}).get("full_name") or message.from_user.full_name or "-"
    riwayat = row.get("riwayat_data") or []
    riwayat.append({"langkah": "foto", "jawab": "foto",
                    "oleh": nama, "at": db.now_wib().strftime("%H:%M")})
    simpan(row_id, langkah="foto", status="selesai", oleh=nama, next_at=db.now_str(),
           file_id=message.photo[-1].file_id,
           riwayat=json.dumps(riwayat, ensure_ascii=False))
    hapus_masuk(message.from_user.id)
    baru = ambil(row_id) or row

    # Pesan pertanyaan dihapus, diganti satu pesan foto (pola sama dengan notice).
    tujuan = _tujuan(baru) or message.chat.id
    lama = baru.get("msg_id")
    if lama:
        try:
            await message.bot.delete_message(tujuan, int(lama))
        except Exception as exc:  # noqa: BLE001
            print(f"[jadwal] hapus pertanyaan foto gagal: {exc}", flush=True)
    try:
        await message.bot.send_photo(tujuan, message.photo[-1].file_id,
                                     caption=render_selesai(baru), parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001
        print(f"[jadwal] kirim foto bukti gagal: {exc}", flush=True)
        await message.bot.send_message(tujuan, render_selesai(baru),
                                       parse_mode="HTML")
    await message.answer("✅ Foto bukti terkirim. Terima kasih!")


# ------------------------------------------------------------ perintah /jam
# Ubah jam kirim tugas dari chat bot (selain dari panel web). Aturan selalu
# dibaca ulang dari DB di sini, dan loop pengirim juga membaca DB tiap
# putaran (panel_jadwal.aturan), jadi perubahan langsung berlaku, tanpa cache.
# Handler ini WAJIB terdaftar sebelum ketikan_angka (F.text) di bawah, supaya
# "/jam ..." tidak tertelan sebagai ketikan angka.
def _jam_valid(teks: str) -> Optional[str]:
    """'HH:MM' 24 jam yang ketat -> teks ternormalisasi, atau None."""
    m = re.fullmatch(r"(\d{2}):(\d{2})", (teks or "").strip())
    if not m:
        return None
    jam, menit = int(m.group(1)), int(m.group(2))
    if not (0 <= jam <= 23 and 0 <= menit <= 59):
        return None
    return f"{jam:02d}:{menit:02d}"


def _jam_minggu_kini() -> Optional[str]:
    try:
        nilai = db.get_app_state("bersih_jam_minggu")
    except Exception:  # noqa: BLE001
        return None
    return str(nilai).strip() if nilai else None


def _simpan_jam_minggu(jam_baru: str) -> None:
    db.set_app_state("bersih_jam_minggu", jam_baru)


def _baris_daftar(atur: Dict[str, Any]) -> str:
    aktif = "aktif" if int(atur.get("aktif") or 0) else "nonaktif"
    return (f"<code>{html.escape(str(atur.get('key') or ''))}</code> · "
            f"{html.escape(str(atur.get('nama') or atur.get('key') or ''))} · "
            f"{html.escape(str(atur.get('jam') or ''))} · {aktif}")


@router.message(Command("jam"))
async def cmd_jam(message: Message, command: CommandObject) -> None:
    """Lihat/ubah jam kirim tugas: /jam, /jam <key>, /jam <key> <HH:MM>."""
    emp = db.get_employee_by_tg(message.from_user.id)
    if not emp or emp.get("role") != "admin":
        await message.answer("Perintah ini khusus Admin.")
        return
    import panel_jadwal as pj
    daftar = pj.daftar()
    bagian = (command.args or "").split()
    if not bagian:
        baris = "\n".join(_baris_daftar(a) for a in daftar)
        await message.answer(
            "🕐 <b>Jam kirim tugas</b>\n" + baris +
            "\n\n<i>Ubah: /jam &lt;key&gt; HH:MM, mis. /jam bersih_toko 07:30</i>",
            parse_mode="HTML")
        return
    key = bagian[0]
    aturan = next((a for a in daftar if a.get("key") == key), None)
    if aturan is None:
        kunci = ", ".join(str(a.get("key") or "") for a in daftar)
        await message.answer(
            f"⚠️ Tugas <code>{html.escape(key)}</code> tidak dikenal.\n"
            f"Key yang ada: {html.escape(kunci)}", parse_mode="HTML")
        return
    if len(bagian) == 1:
        await message.answer(
            f"🕐 {_baris_daftar(aturan)}\n"
            f"<i>Ubah: /jam {html.escape(key)} HH:MM</i>", parse_mode="HTML")
        return
    # Jam khusus Minggu: /jam <key> minggu HH:MM (hanya untuk bersih_toko)
    if len(bagian) >= 2 and bagian[1].lower() == "minggu":
        if key != "bersih_toko":
            await message.answer(
                "Jam khusus Minggu hanya berlaku untuk <code>bersih_toko</code>.",
                parse_mode="HTML")
            return
        if len(bagian) == 2:
            kini = _jam_minggu_kini() or "(belum diatur — pakai jam harian)"
            await message.answer(
                f"🕐 Minggu: <b>{html.escape(str(kini))}</b>", parse_mode="HTML")
            return
        jam_minggu = _jam_valid(bagian[2]) if len(bagian) == 3 else None
        if jam_minggu is None:
            await message.answer("Format jam harus HH:MM 24 jam, mis. 09:35",
                                 parse_mode="HTML")
            return
        _simpan_jam_minggu(jam_minggu)
        await message.answer(f"✅ Bersih toko jam Minggu → {jam_minggu}",
                             parse_mode="HTML")
        return

    jam_baru = _jam_valid(bagian[1]) if len(bagian) == 2 else None
    if jam_baru is None:
        await message.answer("Format jam harus HH:MM 24 jam, mis. 07:30",
                             parse_mode="HTML")
        return
    pj._migrasi()
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE jadwal_tugas_aturan SET jam = ?, updated_at = ? WHERE key = ?",
            (jam_baru, db.now_str(), key))
    nama = aturan.get("nama") or key
    await message.answer(f"✅ {html.escape(str(nama))} jam kirim → {jam_baru}",
                         parse_mode="HTML")


async def _angka_gabungan(message: Message, row: Dict[str, Any],
                          task: Dict[str, Any]) -> None:
    """Angka untuk satu toko pada pesan materai gabungan."""
    row_id = int(row["id"])
    langkah = row.get("langkah") or "tanya"
    if langkah not in ("tanya", "isi"):
        return
    emp = db.get_employee_by_tg(message.from_user.id)
    boleh, pesan_tolak = pindah_jaga.cek_boleh_kerja(
        message.from_user.id, row.get("shop_code"), row.get("tanggal"))
    if not boleh:
        hapus_masuk(message.from_user.id)
        await message.answer(pesan_tolak)
        return

    angka = _angka_dari(message.text or "")
    if angka is None:
        await message.answer("Isinya harus <b>angka</b> ya, contoh <code>32</code>. "
                             "Coba ketik lagi.", parse_mode="HTML")
        return

    nama = (emp or {}).get("full_name") or message.from_user.full_name or "-"
    riwayat = row.get("riwayat_data") or []
    riwayat.append({"langkah": langkah, "jawab": str(angka),
                    "oleh": nama, "at": db.now_wib().strftime("%H:%M")})
    riwayat_json = json.dumps(riwayat, ensure_ascii=False)
    hapus_masuk(message.from_user.id)
    db.hapus_app_state(_kunci_ingat(row_id))

    if angka >= ambang_materai():
        simpan(row_id, langkah="selesai", jumlah=angka, status="selesai",
               oleh=nama, next_at=db.now_str(), riwayat=riwayat_json)
        await edit_gabungan(message.bot, ambil(row_id) or row)
        await message.answer(f"✅ Tercatat {angka} pcs — aman.")
        return

    simpan(row_id, langkah="beli", jumlah=angka, oleh=nama,
           next_at=_target_ulang(task), riwayat=riwayat_json)
    await edit_gabungan(message.bot, ambil(row_id) or row)
    await message.answer(f"✅ Tercatat {angka} pcs.")


@router.message(F.text, StateFilter(None))
async def ketikan_angka(message: Message) -> None:
    """Angka materai yang diketik karyawan (bukan tombol)."""
    row_id = ambil_masuk(message.from_user.id)
    if not row_id:
        return                    # bukan untuk fitur ini -> biarkan handler lain
    row = ambil(row_id)
    if not row or row.get("status") != "aktif":
        hapus_masuk(message.from_user.id)
        return
    task = task_dari(row) or {}
    if (task.get("alur") or "") != "materai":
        hapus_masuk(message.from_user.id)
        return
    if _is_gabungan(row):
        await _angka_gabungan(message, row, task)
        return
    langkah = row.get("langkah") or ""
    if langkah not in MASUKAN_LANGKAH:
        return
    if langkah == "tanya":
        langkah = "jumlah_aman"   # angka langsung = dinilai ke ambang

    boleh, pesan_tolak = pindah_jaga.cek_boleh_kerja(
        message.from_user.id, row.get("shop_code"), row.get("tanggal"))
    if not boleh:
        hapus_masuk(message.from_user.id)
        await message.answer(pesan_tolak)
        return

    angka = _angka_dari(message.text or "")
    if angka is None:
        await message.answer("Isinya harus <b>angka</b> ya, contoh <code>32</code>. "
                             "Coba ketik lagi.", parse_mode="HTML")
        return

    emp = db.get_employee_by_tg(message.from_user.id)
    nama = (emp or {}).get("full_name") or message.from_user.full_name or "-"
    riwayat = row.get("riwayat_data") or []
    riwayat.append({"langkah": langkah, "jawab": str(angka),
                    "oleh": nama, "at": db.now_wib().strftime("%H:%M")})

    ambang = ambang_materai()
    if langkah == "jumlah_aman":
        if angka < ambang:
            # ternyata di bawah ambang -> jalankan alur wajib beli
            simpan(row_id, langkah="beli", jumlah=angka, next_at=None,
                   riwayat=json.dumps(riwayat, ensure_ascii=False))
        else:
            simpan(row_id, langkah="tanya", jumlah=angka, status="selesai",
                   teks_selesai=f"{{toko}} — stok {angka} pcs, cukup sampai Minggu malam",
                   oleh=nama, next_at=db.now_str(),
                   riwayat=json.dumps(riwayat, ensure_ascii=False))
            hapus_masuk(message.from_user.id)
    elif langkah == "jumlah":
        # Sudah lewat tombol "Kurang dari 30" — wajib beli apa pun angkanya.
        simpan(row_id, langkah="beli", jumlah=angka, next_at=None,
               riwayat=json.dumps(riwayat, ensure_ascii=False))
    elif langkah == "jumlah_beli":
        simpan(row_id, langkah="foto", jumlah_beli=angka, next_at=None,
               riwayat=json.dumps(riwayat, ensure_ascii=False))

    baru = ambil(row_id) or row
    tujuan_edit = _tujuan(baru) or message.chat.id
    lama = baru.get("msg_id")
    if baru.get("status") == "selesai":
        if lama:
            try:
                await message.bot.edit_message_text(
                    chat_id=tujuan_edit, message_id=int(lama),
                    text=render_selesai(baru), parse_mode="HTML")
            except Exception as exc:  # noqa: BLE001
                if "not modified" not in str(exc).lower():
                    print(f"[jadwal] edit selesai materai gagal: {exc}", flush=True)
        await message.answer(f"✅ Tercatat <b>{angka} pcs</b> — stok aman. "
                             "Tugas selesai, terima kasih!", parse_mode="HTML")
        return

    if lama:
        try:
            await message.bot.edit_message_text(
                chat_id=tujuan_edit, message_id=int(lama),
                text=render_tanya(baru), parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[jadwal] edit lanjut materai gagal: {exc}", flush=True)
    if (baru.get("langkah") or "") == "foto":
        await message.answer("✅ Tercatat. Sekarang kirim <b>foto buktinya</b> "
                             "ke chat ini.", parse_mode="HTML")


# ------------------------------------------------------------ callback
async def _cb_materai_gabungan(cb: CallbackQuery, row: Dict[str, Any],
                               kode: str) -> None:
    """Tombol toko / sudah beli pada pesan materai gabungan."""
    emp = db.get_employee_by_tg(cb.from_user.id)
    if not emp or not emp.get("is_active"):
        await cb.answer(
            "Akun Telegram Anda belum terdaftar sebagai karyawan. Tekan /start di bot dulu.",
            show_alert=True)
        return

    if kode in ("isi", "beli"):
        boleh, pesan = _boleh_isi_toko(row, cb.from_user.id, emp)
        if not boleh:
            await cb.answer(pesan, show_alert=True)
            return

    row_id = int(row["id"])
    nama = emp.get("full_name") or "-"
    toko = _label_toko(row)
    task = task_dari(row) or {}
    riwayat = row.get("riwayat_data") or []
    riwayat.append({"langkah": row.get("langkah") or "tanya", "jawab": kode,
                    "oleh": nama, "at": db.now_wib().strftime("%H:%M")})
    riwayat_json = json.dumps(riwayat, ensure_ascii=False)

    if kode == "isi":
        if (row.get("langkah") or "") == "beli":
            stok = row.get("jumlah")
            await cb.answer(
                f"Stok {toko} sudah tercatat {stok} pcs — tekan ✅ Sudah beli.",
                show_alert=True)
            return
        simpan(row_id, langkah="isi", oleh=nama, next_at=_target_ulang(task),
               riwayat=riwayat_json)
        set_masuk(cb.from_user.id, row_id)
        await cb.answer("Silakan ketik angkanya di chat bot")
        try:
            await cb.bot.send_message(
                cb.from_user.id,
                f"<b>{html.escape(toko)}</b> — berapa materai sekarang? "
                "Ketik angkanya.", parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            print(f"[jadwal] DM angka materai gagal: {exc}", flush=True)
        await edit_gabungan(cb.bot, ambil(row_id) or row)
        return

    if kode == "beli":
        if (row.get("langkah") or "") != "beli":
            await cb.answer("Toko ini belum mencatat stok di bawah ambang.")
            return
        simpan(row_id, langkah="beli", status="selesai", oleh=nama,
               next_at=db.now_str(), riwayat=riwayat_json)
        db.hapus_app_state(_kunci_ingat(row_id))
        if ambil_masuk(cb.from_user.id) == row_id:
            hapus_masuk(cb.from_user.id)
        await edit_gabungan(cb.bot, ambil(row_id) or row)
        await cb.answer("Sudah beli — tercatat ✅")
        return

    await cb.answer("Pilihan tidak dikenal.")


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

    if _is_gabungan(row):
        await _cb_materai_gabungan(cb, row, kode)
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

    boleh, pesan_tolak = pindah_jaga.cek_boleh_kerja(
        cb.from_user.id, row.get("shop_code"), row.get("tanggal"))
    if not boleh:
        await cb.answer(pesan_tolak, show_alert=True)
        return

    aksi: Tuple[str, ...] = langkah["lanjut"].get(kode) or ("selesai", "")
    label = dict(langkah["opsi"]).get(kode, kode)
    riwayat = row.get("riwayat_data") or []
    riwayat.append({"langkah": row["langkah"], "jawab": kode,
                    "oleh": emp.get("full_name"),
                    "at": db.now_wib().strftime("%H:%M")})

    chat_id = _tujuan(row) or getattr(getattr(cb.message, "chat", None), "id", None)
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
        # Langkah yang butuh ketikan angka: ingat siapa yang sedang menjawab,
        # supaya pesan berikutnya dari orang itu ditangkap handler teks.
        if aksi[1] in MASUKAN_LANGKAH:
            set_masuk(cb.from_user.id, row_id)
            await cb.answer(f"{label} — sekarang ketik angkanya ya")
        elif aksi[1] == "foto":
            set_masuk(cb.from_user.id, row_id)
            await cb.answer(f"{label} — kirim fotonya ke chat bot")
        else:
            await cb.answer(f"{label}")
        return

    # ("ulang", langkah) -> tanya lagi setelah N menit
    menit = int(TUNGGU_MENIT.get(aksi[1]) or task.get("ulang_menit") or 60)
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
