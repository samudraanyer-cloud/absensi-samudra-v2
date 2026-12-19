"""Checklist tutup toko harian — versi ringkas, tetap di channel.

Bentuk pesan (satu per toko, dikirim 20.59 WIB):

    🔒 TOKO PUSAT

    [⬜ Laminating]  [✅]  [dipakai]
    [⬜ Fotokopi]    [✅]  [dipakai]
    ...

Tiap alat tiga bagian: nama + tanda keadaan (⬜ belum, ✅ sudah, ❗ dipakai),
tombol ✅ untuk "sudah mati", dan tombol "dipakai" untuk "masih dipakai".

Setelah keenam terisi, SEMUA tombol hilang dan pesan menjadi tabel pendek:

    ✅ TOKO PUSAT TUTUP — 21.06

    Laminating — ✅
    Fotokopi — ✅
    Komputer — masih dipakai
    Kipas — ✅
    Lampu — ✅
    Gembok — ✅

    Di centang oleh: ANGGI

Modul ini tidak diimpor bot.py (mencegah impor sirkular); run.py mendaftarkan
router + loop-nya.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.filters import StateFilter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

import database as db
import pindah_jaga
from bot import CHANNEL_ID, TEST_LOG, TEST_MODE, kirim_channel

router = Router()

JAM_KIRIM = (20, 59)          # cadangan bila baris aturan tidak ada
LABEL_JADWAL = "21.00"
KEY_ATURAN = "tutup_toko"

# Sisa materai yang wajib ditulis tiap tutup toko. Di bawah ambang ini,
# laporan mengingatkan menyisakan uang untuk beli materai besok pagi.
AMBANG_MATERAI = 15
UANG_SIMPAN_MATERAI = "300rb"


def jam_kirim() -> Optional[Tuple[int, int]]:
    """Jam kirim dari tabel aturan; None = dinonaktifkan dari panel.

    - baris aturan tidak ada  -> pakai JAM_KIRIM (fitur tidak boleh mati diam-diam)
    - baris ada & aktif = 0   -> None, benar-benar berhenti mengirim
    - baris ada & aktif = 1   -> jam dari baris itu
    """
    try:
        init_db()
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT jam, aktif FROM jadwal_tugas_aturan WHERE key = ?",
                (KEY_ATURAN,)).fetchone()
        if row is not None:
            if not int(row["aktif"]):
                return None
            j, m = str(row["jam"] or "").split(":")[:2]
            return (int(j), int(m))
    except Exception as exc:  # noqa: BLE001
        print(f"[tutup-toko] baca jam aturan gagal: {exc}", flush=True)
    return JAM_KIRIM

def label_jadwal() -> str:
    """Label "HH.MM" dari jam kirim aktif; fallback LABEL_JADWAL bila None."""
    jadwal = jam_kirim()
    if not jadwal:
        return LABEL_JADWAL
    jam, menit = jadwal
    return f"{jam:02d}.{menit:02d}"

# label pendek supaya tombol tidak melebar
ITEMS_DEFAULT: List[Tuple[str, str]] = [
    ("laminating", "Laminating"),
    ("fotokopi", "Fotokopi"),
    ("komputer", "Komputer"),
    ("kipas", "Kipas"),
    ("lampu", "Lampu"),
    ("gembok", "Gembok"),
]
# Alias agar impor lama (`from tutup_toko import ITEMS`) tetap jalan.
ITEMS = ITEMS_DEFAULT
PILIHAN = ("sudah", "dipakai")
TANDA = {"sudah": "✅", "dipakai": "dipakai"}
STATUS_LAMA = {"teknisi": "dipakai"}

KUNCI_KOMPONEN = "tutup_komponen"
KUNCI_AMBANG = "tutup_ambang_materai"
KUNCI_UANG = "tutup_uang_materai"

_POLA_KUNCI = re.compile(r"^[a-z0-9_]{2,24}$")


def _kunci_dari_label(label: str) -> str:
    """Bentuk kunci dari label: huruf kecil, non-alnum -> '_', maks 24."""
    k = re.sub(r"[^a-z0-9]+", "_", str(label or "").strip().lower())
    k = k.strip("_")[:24].strip("_")
    return k


def komponen() -> List[Tuple[str, str]]:
    """Daftar (kunci, label) aktif. app_state JSON; default ITEMS_DEFAULT."""
    try:
        mentah = db.get_app_state(KUNCI_KOMPONEN)
        if not mentah:
            return list(ITEMS_DEFAULT)
        data = json.loads(mentah)
        if not isinstance(data, list) or not data:
            return list(ITEMS_DEFAULT)
        hasil: List[Tuple[str, str]] = []
        terlihat: set[str] = set()
        for entri in data:
            if not isinstance(entri, dict):
                return list(ITEMS_DEFAULT)
            k = entri.get("k")
            label = entri.get("label")
            if not isinstance(k, str) or not isinstance(label, str):
                return list(ITEMS_DEFAULT)
            if not k or not label.strip():
                return list(ITEMS_DEFAULT)
            if not _POLA_KUNCI.match(k):
                return list(ITEMS_DEFAULT)
            if k in terlihat:
                return list(ITEMS_DEFAULT)
            terlihat.add(k)
            hasil.append((k, label.strip()))
        return hasil or list(ITEMS_DEFAULT)
    except Exception:  # noqa: BLE001
        return list(ITEMS_DEFAULT)


def simpan_komponen(daftar: List[Dict[str, str]]) -> str:
    """Validasi & simpan. Kembalikan pesan galat, atau '' bila sukses."""
    if not isinstance(daftar, list):
        return "Daftar komponen tidak valid."
    if len(daftar) < 1:
        return "Minimal satu komponen."
    if len(daftar) > 12:
        return "Maksimal 12 komponen."
    bersih: List[Dict[str, str]] = []
    terlihat: set[str] = set()
    for entri in daftar:
        if not isinstance(entri, dict):
            return "Data komponen tidak valid."
        label = str(entri.get("label") or "").strip()
        if not (2 <= len(label) <= 40):
            return f"Label '{label}' harus 2–40 karakter."
        k = str(entri.get("k") or "").strip() or _kunci_dari_label(label)
        if not _POLA_KUNCI.match(k):
            return f"Label '{label}' tidak bisa dijadikan kunci yang valid."
        if k in terlihat:
            return f"Komponen '{label}' duplikat."
        terlihat.add(k)
        bersih.append({"k": k, "label": label})
    try:
        db.set_app_state(KUNCI_KOMPONEN, json.dumps(bersih))
    except Exception as exc:  # noqa: BLE001
        return f"Gagal menyimpan: {exc}"
    return ""


def label_dari(kunci: str) -> str:
    """Label komponen; fallback ke kunci itu sendiri."""
    for k, label in komponen():
        if k == kunci:
            return label
    return str(kunci or "")


def ambang_materai() -> int:
    """Ambang materai dari app_state; fallback AMBANG_MATERAI."""
    try:
        nilai = db.get_app_state(KUNCI_AMBANG)
        if nilai is not None and str(nilai).strip() != "":
            n = int(str(nilai).strip())
            if 0 < n <= 100000:
                return n
    except Exception:  # noqa: BLE001
        pass
    return AMBANG_MATERAI


def uang_materai() -> str:
    """Uang yang disisakan untuk materai; fallback UANG_SIMPAN_MATERAI."""
    try:
        nilai = db.get_app_state(KUNCI_UANG)
        if nilai is not None:
            teks = str(nilai).strip()
            if 1 <= len(teks) <= 20:
                return teks
    except Exception:  # noqa: BLE001
        pass
    return UANG_SIMPAN_MATERAI


def _normal(status: Any) -> str:
    """Terima status lama 'teknisi' sebagai 'dipakai'."""
    s = str(status or "")
    return STATUS_LAMA.get(s, s)


HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
BULAN = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")

SKEMA = """
CREATE TABLE IF NOT EXISTS tutup_toko (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tanggal    TEXT NOT NULL,
    shop_code  TEXT NOT NULL,
    shop_name  TEXT NOT NULL,
    msg_id     INTEGER,
    chat_id    INTEGER,
    created_at TEXT NOT NULL,
    UNIQUE(tanggal, shop_code)
);
CREATE TABLE IF NOT EXISTS tutup_toko_item (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    tutup_id  INTEGER NOT NULL,
    item      TEXT NOT NULL,
    status    TEXT NOT NULL,
    oleh_emp  TEXT,
    oleh_nama TEXT,
    oleh_tg   BIGINT,
    at        TEXT NOT NULL,
    UNIQUE(tutup_id, item)
);
"""


# ------------------------------------------------------------------ DB
def init_db() -> None:
    with db.get_conn() as conn:
        conn.executescript(SKEMA)
        # kolom materai ditambahkan pada DB lama (tanpa migrasi destruktif)
        kol = {r["name"] for r in conn.execute("PRAGMA table_info(tutup_toko)")}
        if "materai" not in kol:
            conn.execute("ALTER TABLE tutup_toko ADD COLUMN materai INTEGER")
            conn.commit()
        if "chat_id" not in kol:
            conn.execute("ALTER TABLE tutup_toko ADD COLUMN chat_id INTEGER")
            conn.commit()


def sudah_kirim(tanggal: str, shop_code: str) -> bool:
    init_db()
    with db.get_conn() as conn:
        return bool(
            conn.execute(
                "SELECT id FROM tutup_toko WHERE tanggal = ? AND shop_code = ?",
                (tanggal, shop_code),
            ).fetchone()
        )


def simpan_pesan(tanggal: str, shop_code: str, shop_name: str, msg_id: int,
                 chat_id=None) -> int:
    init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM tutup_toko WHERE tanggal = ? AND shop_code = ?",
            (tanggal, shop_code),
        ).fetchone()
        if row:
            if chat_id is None:
                conn.execute(
                    "UPDATE tutup_toko SET msg_id = ? WHERE id = ?",
                    (msg_id, row["id"]))
            else:
                conn.execute(
                    "UPDATE tutup_toko SET msg_id = ?, chat_id = ? WHERE id = ?",
                    (msg_id, int(chat_id), row["id"]))
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO tutup_toko (tanggal, shop_code, shop_name, msg_id, chat_id,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (tanggal, shop_code, shop_name, msg_id,
             int(chat_id) if chat_id is not None else None, db.now_str()),
        )
        return int(cur.lastrowid)


def chat_laporan(pesan: Dict[str, Any]) -> int:
    """Chat tempat pesan laporan berada: kolom chat_id, atau channel bila kosong."""
    try:
        cid = int(pesan.get("chat_id") or 0)
    except (TypeError, ValueError):
        cid = 0
    return cid or int(CHANNEL_ID)


def ambil(tutup_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM tutup_toko WHERE id = ?", (tutup_id,)).fetchone()
        return dict(row) if row else None


def ambil_item(tutup_id: int) -> Dict[str, Dict[str, Any]]:
    init_db()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM tutup_toko_item WHERE tutup_id = ?", (tutup_id,)
        ).fetchall()
        return {r["item"]: dict(r) for r in rows}


def tandai(tutup_id: int, item: str, status: str, emp: Dict[str, Any]) -> None:
    init_db()
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO tutup_toko_item (tutup_id, item, status, oleh_emp, oleh_nama,
                                         oleh_tg, at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tutup_id, item) DO UPDATE SET
                status    = excluded.status,
                oleh_emp  = excluded.oleh_emp,
                oleh_nama = excluded.oleh_nama,
                oleh_tg   = excluded.oleh_tg,
                at        = excluded.at
            """,
            (
                tutup_id,
                item,
                status,
                emp.get("emp_id"),
                emp.get("full_name"),
                emp.get("telegram_id"),
                db.now_wib().strftime("%H:%M"),
            ),
        )


def hapus(tutup_id: int, item: str) -> None:
    init_db()
    with db.get_conn() as conn:
        conn.execute(
            "DELETE FROM tutup_toko_item WHERE tutup_id = ? AND item = ?",
            (tutup_id, item),
        )


def lengkap(items: Dict[str, Dict[str, Any]]) -> bool:
    return all(k in items for k, _l in komponen())


def siap_lapor(pesan: Dict[str, Any], items: Dict[str, Dict[str, Any]]) -> bool:
    """Semua alat sudah dicentang DAN angka materai sudah diisi."""
    return lengkap(items) and pesan.get("materai") is not None


def simpan_materai(tutup_id: int, jumlah: int) -> None:
    init_db()
    with db.get_conn() as conn:
        conn.execute("UPDATE tutup_toko SET materai = ? WHERE id = ?",
                     (int(jumlah), tutup_id))


# --- penanda "sedang menunggu angka materai" per karyawan (di app_state)
def kunci_tunggu(tg_id: int) -> str:
    return f"tutup_materai:{int(tg_id)}"


def tunggu_materai(tg_id: int, tutup_id: int) -> None:
    db.set_app_state(kunci_tunggu(tg_id), str(int(tutup_id)))


def ambil_tunggu(tg_id: int) -> Optional[int]:
    nilai = db.get_app_state(kunci_tunggu(tg_id))
    try:
        return int(nilai) if nilai else None
    except (TypeError, ValueError):
        return None


def hapus_tunggu(tg_id: int) -> None:
    db.hapus_app_state(kunci_tunggu(tg_id))


def angka_materai(teks: str) -> Optional[int]:
    """Ambil angka materai dari ketikan bebas: '10', 'sisa 10 pcs'."""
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


def pencatat(items: Dict[str, Dict[str, Any]]) -> str:
    nama: List[str] = []
    for k, _l in komponen():
        n = ((items.get(k) or {}).get("oleh_nama") or "").strip()
        if n and n not in nama:
            nama.append(n)
    return ", ".join(nama) if nama else "-"


# -------------------------------------------------------------- render
def _judul_tanggal(tanggal: str) -> str:
    try:
        y, m, d = (int(x) for x in str(tanggal).split("-"))
        dt = date(y, m, d)
    except (ValueError, TypeError):
        return str(tanggal or "")
    return f"{HARI[dt.weekday()]}, {d:02d} {BULAN[m - 1]} {y}"


def _komponen_laporan(items: Dict[str, Dict[str, Any]]) -> List[Tuple[str, str]]:
    """Komponen aktif + item tersimpan lama yang sudah dihapus dari pengaturan.

    Laporan lama tetap menampilkan alat yang pernah dicentang walau kini
    dihapus, sehingga laporan tidak tampak rusak setelah pengaturan berubah.
    """
    daftar = komponen()
    aktif = {k for k, _l in daftar}
    for k in items:
        if k not in aktif:
            daftar.append((k, label_dari(k)))
    return daftar

def _rincian(items: Dict[str, Dict[str, Any]], tebal: bool = False,
             dipakai_kata: str = "dipakai") -> str:
    """Blok rincian per alat, urut komponen, dengan tanda + pencatat + jam."""
    baris: List[str] = []
    for k, label in _komponen_laporan(items):
        ada = items.get(k) or {}
        status = _normal(ada.get("status"))
        at = str(ada.get("at") or "").replace(":", ".")
        nama = (ada.get("oleh_nama") or "").strip()
        if status == "sudah":
            tanda = "✅"
        elif status == "dipakai":
            tanda = "🔧"
        else:
            tanda = "⬜"
        teks = f"{tanda} <b>{label}</b>" if tebal else f"{tanda} {label}"
        if status == "dipakai":
            teks += f" — {dipakai_kata}"
            if nama:
                teks += f" · {nama}"
            if at:
                teks += f" · {at}"
        elif status == "sudah":
            teks += " —"
            if nama:
                teks += f" {nama}"
            if at:
                teks += f" · {at}" if nama else f" {at}"
        baris.append(teks)
    return "\n".join(baris)

def render(pesan: Dict[str, Any], items: Dict[str, Dict[str, Any]]) -> str:
    nama_toko = pesan.get("shop_name") or pesan.get("shop_code") or "-"
    materai = pesan.get("materai")
    daftar = komponen()

    if materai is not None:
        jam = max((v.get("at") or "") for v in items.values()) or "--:--"
        jam = jam.replace(":", ".")
        sudah: List[str] = []
        dipakai: List[str] = []
        for k, label in _komponen_laporan(items):
            ada = items.get(k) or {}
            if _normal(ada.get("status")) == "dipakai":
                dipakai.append(label)
            else:
                sudah.append(label)
        baris = [f"✅ <b>{nama_toko} sudah tutup</b> · {jam}", ""]
        if dipakai:
            baris.append(f"Sudah mati: {', '.join(sudah)}")
            baris.append(f"Masih dipakai: {', '.join(dipakai)}")
        else:
            baris.append("Semua alat sudah mati")
        baris.append("")
        baris.append(_rincian(items))
        ambang = ambang_materai()
        if int(materai) < ambang:
            baris.append(f"Sisa materai : {int(materai)}pcs, sisakan uang "
                         f"{uang_materai()} beli materai besok pagi ✅")
        else:
            baris.append(f"Sisa materai : {int(materai)}pcs ✅")
        baris.append("")
        baris.append(f"Dicentang {pencatat(items)}")
        return "\n".join(baris)

    if lengkap(items):
        # semua alat beres, tinggal angka materai (wajib diketik)
        jam = max((v.get("at") or "") for v in items.values()) or "--:--"
        jam = jam.replace(":", ".")
        baris = [f"✅ <b>{nama_toko}</b> — semua alat beres · {jam}", ""]
        baris.append("Sudah mati: " + ", ".join(
            l for (k, l) in daftar if _normal((items.get(k) or {}).get("status")) != "dipakai"))
        sisa_dipakai = [l for (k, l) in daftar
                        if _normal((items.get(k) or {}).get("status")) == "dipakai"]
        if sisa_dipakai:
            baris.append("Masih dipakai: " + ", ".join(sisa_dipakai))
        baris += ["", _rincian(items), "",
                  "Tekan 🧮 Lanjut hitung materai kalau siap mengisi sisa materai.",
                  "📄 <b>Materai</b> — diisi setelah menekan tombol di bawah."]
        if int(materai or 0) and materai is not None:
            baris.append(f"Tercatat: {int(materai)}pcs")
        return "\n".join(baris)

    # belum lengkap: judul + status per alat
    jam = max((v.get("at") or "") for v in items.values()) if items else ""
    total = len(daftar)
    n = len([k for k, _l in daftar if k in items])
    if items:
        progres = f"Progress <b>{n}/{total}</b> · terakhir {jam.replace(':', '.')}"
    else:
        progres = f"Progress <b>0/{total}</b> · belum ada yang dicentang"
    tanggal = _judul_tanggal(pesan.get("tanggal") or "")
    baris = [f"🔒 <b>Tutup {nama_toko}</b>"]
    if tanggal:
        baris.append(tanggal)
    baris += ["", progres, "", _rincian(items, tebal=True), "",
              'Tekan ✅ kalau sudah mati, "dipakai" kalau masih dipakai.',
              "Sekali ketuk langsung tercatat. Salah tekan? Pakai ↩️ batal.",
              "📄 <b>Materai : sisa berapa?</b> — wajib ditulis angkanya "
              "setelah semua alat dicentang."]
    return "\n".join(baris)



def keyboard(tutup_id: int, items: Dict[str, Dict[str, Any]]) -> InlineKeyboardMarkup:
    """Tiga tombol per item: label+tanda | batal/lawan-status. Lengkap = kosong."""
    if lengkap(items):
        return InlineKeyboardMarkup(inline_keyboard=[])
    rows: List[List[InlineKeyboardButton]] = []
    for k, label in komponen():
        ada = items.get(k) or {}
        status = _normal(ada.get("status"))
        tanda = {"sudah": "✅", "dipakai": "🔧"}.get(status, "⬜")
        baris = [InlineKeyboardButton(text=f"{tanda} {label}",
                                      callback_data="tt:noop")]
        if status in ("sudah", "dipakai"):
            lawan = "dipakai" if status == "sudah" else "sudah"
            lawan_teks = "dipakai" if lawan == "dipakai" else "✅"
            baris.append(InlineKeyboardButton(
                text="↩️ batal", callback_data=f"tt:{tutup_id}:{k}:batal"))
            baris.append(InlineKeyboardButton(
                text=lawan_teks, callback_data=f"tt:{tutup_id}:{k}:{lawan}"))
        else:
            baris.append(InlineKeyboardButton(
                text="✅", callback_data=f"tt:{tutup_id}:{k}:sudah"))
            baris.append(InlineKeyboardButton(
                text="dipakai", callback_data=f"tt:{tutup_id}:{k}:dipakai"))
        rows.append(baris)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _teks_dm_materai(nama_toko: str) -> str:
    return (
        f"📄 <b>{nama_toko}</b> — semua alat sudah beres ✅\n"
        f"Sisa materai berapa pcs?\n"
        f"Ketik angkanya di chat ini (contoh: <code>10</code>).\n"
        f"Begitu diisi, laporan langsung muncul di channel.")


async def _kirim_dm_materai(bot: Bot, tg_id: int, nama_toko: str) -> None:
    """Kirim ajakan isi materai lewat DM; TEST_MODE hanya mencatat ke TEST_LOG."""
    if TEST_MODE:
        try:
            with open(TEST_LOG, "a", encoding="utf-8") as fh:
                fh.write(f"[tutup-toko] TERTAHAN DM materai ke {tg_id}: {nama_toko}\n")
        except OSError:
            pass
        return
    await bot.send_message(tg_id, _teks_dm_materai(nama_toko), parse_mode="HTML")


async def kirim_tanya_materai(bot: Bot, pesan: Dict[str, Any],
                              items: Dict[str, Dict[str, Any]],
                              tg_terakhir: Optional[int] = None) -> None:
    """Setelah semua alat dicentang: tampilkan tombol peralihan, belum tanya angka.

    Angka materai baru diminta saat tombol "🧮 Lanjut hitung materai" ditekan,
    jadi tidak ada DM yang tiba-tiba. ``tg_terakhir`` tetap diterima agar tanda
    tangan tidak berubah, tetapi tidak diperlukan lagi karena tombol peralihan
    yang menjadi pintu masuk.
    """
    tutup_id = int(pesan.get("id") or 0)
    tombol = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🧮 Lanjut hitung materai",
                             callback_data=f"tt:materai:{tutup_id}")]])

    # Orang belum ditanya, jadi bersihkan penanda tunggu semua peserta.
    # Iterasi semua item tersimpan (bukan komponen aktif) agar peserta yang
    # mencentang komponen yang sudah dihapus tetap dibersihkan.
    for entri in items.values():
        t = (entri or {}).get("oleh_tg")
        if t is None:
            continue
        try:
            t = int(t)
        except (TypeError, ValueError):
            continue
        if t:
            hapus_tunggu(t)

    if TEST_MODE:
        try:
            with open(TEST_LOG, "a", encoding="utf-8") as fh:
                fh.write(f"[tutup-toko] TERTAHAN tanya materai {tutup_id}\n")
        except OSError:
            pass
        return

    msg_id = pesan.get("msg_id")
    if msg_id:
        try:
            await bot.edit_message_text(
                chat_id=chat_laporan(pesan), message_id=int(msg_id),
                text=render(pesan, items),
                reply_markup=tombol,
                parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[tutup-toko] edit tanya materai gagal: {exc}", flush=True)


@router.message(F.text, StateFilter(None))
async def ketikan_materai(message: Message) -> None:
    """Angka sisa materai yang diketik setelah semua alat dicentang."""
    tg = message.from_user.id
    teks = (message.text or "").strip()
    if teks.startswith("/"):
        return UNHANDLED      # perintah bot -> biar handler lain yang menangani
    tutup_id = ambil_tunggu(tg)
    if not tutup_id:
        return                # bukan untuk fitur ini -> biarkan handler lain
    pesan = ambil(tutup_id)
    if not pesan:
        hapus_tunggu(tg)
        return

    boleh, pesan_tolak = pindah_jaga.cek_boleh_kerja(
        message.from_user.id, pesan.get("shop_code"), pesan.get("tanggal"))
    if not boleh:
        hapus_tunggu(tg)
        await message.answer(pesan_tolak, parse_mode="HTML")
        return

    items = ambil_item(tutup_id)
    if pesan.get("materai") is not None:
        hapus_tunggu(tg)
        await message.answer(
            f"Sisa materai sudah tercatat: <b>{int(pesan['materai'])}pcs</b>.",
            parse_mode="HTML")
        return
    if not lengkap(items):
        hapus_tunggu(tg)
        await message.answer(
            "Checklist tutup toko belum lengkap — centang semua alat dulu ya.",
            parse_mode="HTML")
        return
    angka = angka_materai(teks)
    if angka is None:
        await message.answer("Isinya harus <b>angka</b> ya, contoh <code>10</code>. "
                             "Coba ketik lagi.", parse_mode="HTML")
        return

    simpan_materai(tutup_id, angka)

    peserta: List[int] = []
    for entri in items.values():
        t = (entri or {}).get("oleh_tg")
        if t is None:
            continue
        try:
            t = int(t)
        except (TypeError, ValueError):
            continue
        if t and t not in peserta:
            peserta.append(t)
    for t in peserta:
        hapus_tunggu(t)
    hapus_tunggu(tg)

    baru = ambil(tutup_id) or pesan
    msg_id = baru.get("msg_id")
    laporan = render(baru, ambil_item(tutup_id))
    if msg_id and not TEST_MODE:
        try:
            await message.bot.edit_message_text(
                chat_id=chat_laporan(baru), message_id=int(msg_id),
                text=laporan,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
                parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[tutup-toko] edit laporan gagal: {exc}", flush=True)
    elif TEST_MODE:
        try:
            with open(TEST_LOG, "a", encoding="utf-8") as fh:
                fh.write(
                    f"[tutup-toko] TERTAHAN edit laporan materai {tutup_id}: "
                    f"{laporan[:350]}\n")
        except OSError:
            pass

    await message.answer(laporan, parse_mode="HTML")


# ---------------------------------------------------------------- loop
async def tutup_loop(bot: Bot) -> None:
    """Kirim checklist tiap hari mulai 20.59 WIB, sekali per (tanggal, toko)."""
    while True:
        await asyncio.sleep(20)
        try:
            if TEST_MODE or not CHANNEL_ID:
                continue
            now = db.now_wib()
            jadwal = jam_kirim()
            if not jadwal:
                continue                      # dinonaktifkan dari panel
            jam, menit = jadwal
            if (now.hour * 60 + now.minute) < (jam * 60 + menit):
                continue
            tanggal = now.strftime("%Y-%m-%d")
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
                    bot, teks, reply_markup=InlineKeyboardMarkup(inline_keyboard=[])
                )
                if not kirim:
                    continue
                tutup_id = simpan_pesan(tanggal, kode, nama, int(kirim.message_id))
                await bot.edit_message_text(
                    chat_id=CHANNEL_ID,
                    message_id=int(kirim.message_id),
                    text=teks,
                    reply_markup=keyboard(tutup_id, {}),
                    parse_mode="HTML",
                )
                print(f"[tutup-toko] kirim {tanggal} {kode} msg={kirim.message_id}", flush=True)
        except Exception as exc:  # noqa: BLE001 - loop tidak boleh mati
            print(f"[tutup-toko] loop error: {exc}", flush=True)


# ------------------------------------------------------------ callbacks
@router.callback_query(F.data == "tt:noop")
async def cb_noop(cb: CallbackQuery) -> None:
    await cb.answer()


@router.callback_query(F.data.startswith("tt:materai:"))
async def cb_tanya_materai(cb: CallbackQuery) -> None:
    """Tombol "🧮 Lanjut hitung materai": pintu masuk untuk meminta angka materai."""
    bagian = (cb.data or "").split(":")
    try:
        tutup_id = int(bagian[2])
    except (IndexError, ValueError):
        await cb.answer("Tombol tidak dikenal.")
        return
    pesan = ambil(tutup_id)
    if not pesan:
        await cb.answer("Data checklist tidak ditemukan.")
        return

    boleh, pesan_tolak = pindah_jaga.cek_boleh_kerja(
        cb.from_user.id, pesan.get("shop_code"), pesan.get("tanggal"))
    if not boleh:
        await cb.answer(pesan_tolak, show_alert=True)
        return

    if pesan.get("materai") is not None:
        await cb.answer(
            f"Sisa materai sudah diisi: {int(pesan['materai'])}pcs", show_alert=True)
        msg_id = pesan.get("msg_id")
        if msg_id:
            try:
                await cb.bot.edit_message_text(
                    chat_id=chat_laporan(pesan), message_id=int(msg_id),
                    text=render(pesan, ambil_item(tutup_id)),
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
                    parse_mode="HTML")
            except Exception as exc:  # noqa: BLE001
                if "not modified" not in str(exc).lower():
                    print(f"[tutup-toko] edit materai terisi gagal: {exc}",
                          flush=True)
        return
    items = ambil_item(tutup_id)
    if not lengkap(items):
        await cb.answer("Centang semua alat dulu ya", show_alert=True)
        return
    tg = cb.from_user.id
    tunggu_materai(tg, tutup_id)
    nama_toko = pesan.get("shop_name") or pesan.get("shop_code") or "-"
    tombol = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📄 Ketik sisa materai di DM",
                             callback_data=f"tt:materai:{tutup_id}")]])
    msg_id = pesan.get("msg_id")
    if msg_id:
        try:
            await cb.bot.edit_message_text(
                chat_id=chat_laporan(pesan), message_id=int(msg_id),
                text=render(pesan, items),
                reply_markup=tombol,
                parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[tutup-toko] edit lanjut materai gagal: {exc}", flush=True)
    try:
        await _kirim_dm_materai(cb.bot, tg, nama_toko)
    except Exception as exc:  # noqa: BLE001
        print(f"[tutup-toko] DM materai gagal ke {tg}: {exc}", flush=True)
    await cb.answer("Cek DM bot ya")


@router.callback_query(F.data.startswith("tt:"))
async def cb_tandai(cb: CallbackQuery) -> None:
    bagian = (cb.data or "").split(":")
    if len(bagian) != 4:
        await cb.answer("Tombol tidak dikenal.")
        return
    _, id_raw, item, status = bagian
    status = _normal(status)  # pesan lama masih mengirim ":teknisi"
    try:
        tutup_id = int(id_raw)
    except ValueError:
        await cb.answer("Tombol tidak dikenal.")
        return

    daftar = komponen()
    if item not in {k for k, _l in daftar} or (
            status not in PILIHAN and status not in ("putar", "batal")):
        await cb.answer("Pilihan tidak dikenal.")
        return

    pesan = ambil(tutup_id)
    if not pesan:
        await cb.answer("Data checklist tidak ditemukan.")
        return

    emp = db.get_employee_by_tg(cb.from_user.id)
    if not emp or not emp.get("is_active"):
        await cb.answer(
            "Akun Telegram Anda belum terdaftar sebagai karyawan. Tekan /start di bot dulu.",
            show_alert=True,
        )
        return

    boleh, pesan_tolak = pindah_jaga.cek_boleh_kerja(
        cb.from_user.id, pesan.get("shop_code"), pesan.get("tanggal"))
    if not boleh:
        await cb.answer(pesan_tolak, show_alert=True)
        return

    hapus_baris = False
    dibatalkan = False
    if status == "batal":
        hapus_baris = True
        dibatalkan = True
    elif status == "putar":
        kini = _normal((ambil_item(tutup_id).get(item) or {}).get("status"))
        if kini == "sudah":
            status = "dipakai"
        elif kini == "dipakai":
            hapus_baris = True
        else:
            status = "sudah"

    if hapus_baris:
        hapus(tutup_id, item)
    else:
        tandai(tutup_id, item, status, emp)
    items = ambil_item(tutup_id)
    chat_id = getattr(getattr(cb.message, "chat", None), "id", None) or CHANNEL_ID
    msg_id = getattr(cb.message, "message_id", None) or pesan.get("msg_id")
    try:
        await cb.bot.edit_message_text(
            chat_id=chat_id,
            message_id=int(msg_id),
            text=render(pesan, items),
            reply_markup=keyboard(tutup_id, items),
            parse_mode="HTML",
        )
    except Exception as exc:  # noqa: BLE001 - "message is not modified" wajar
        if "not modified" not in str(exc).lower():
            print(f"[tutup-toko] edit gagal: {exc}", flush=True)

    total = len(daftar)
    if lengkap(items):
        await cb.answer("Semua alat tercatat — sekarang isi sisa materai")
    elif dibatalkan:
        await cb.answer(
            f"{label_dari(item)}: penanda dibatalkan · {len(items)}/{total}")
    elif hapus_baris:
        await cb.answer(f"{label_dari(item)}: belum dicek")
    else:
        kata = {"sudah": "sudah mati ✅", "dipakai": "dipakai"}
        await cb.answer(
            f"{label_dari(item)}: {kata[status]} · {len(items)}/{total}")

    # semua alat beres & angka materai belum ada -> minta ketik angkanya
    if lengkap(items) and pesan.get("materai") is None:
        await kirim_tanya_materai(cb.bot, pesan, items,
                                  tg_terakhir=cb.from_user.id)
