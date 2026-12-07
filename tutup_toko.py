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
import re
import time
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

import database as db
from bot import CHANNEL_ID, TEST_MODE, kirim_channel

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
ITEMS: List[Tuple[str, str]] = [
    ("laminating", "Laminating"),
    ("fotokopi", "Fotokopi"),
    ("komputer", "Komputer"),
    ("kipas", "Kipas"),
    ("lampu", "Lampu"),
    ("gembok", "Gembok"),
]
PILIHAN = ("sudah", "dipakai")
LABEL_ITEM = {k: l for k, l in ITEMS}
TANDA = {"sudah": "✅", "dipakai": "dipakai"}
STATUS_LAMA = {"teknisi": "dipakai"}


def _normal(status: Any) -> str:
    """Terima status lama 'teknisi' sebagai 'dipakai'."""
    s = str(status or "")
    return STATUS_LAMA.get(s, s)


# ------------------------------------------------ konfirmasi ketuk dua kali
_KONFIRMASI: dict[tuple, float] = {}   # (tutup_id, item, status, user_id) -> waktu
KONFIRMASI_DETIK = 30


def _bersihkan_konfirmasi(sekarang: float) -> None:
    """Buang entri kedaluwarsa; sisakan paling banyak 200 entri terbaru."""
    for kunci, waktu in list(_KONFIRMASI.items()):
        if sekarang - waktu > KONFIRMASI_DETIK:
            _KONFIRMASI.pop(kunci, None)
    if len(_KONFIRMASI) > 200:
        urut = sorted(_KONFIRMASI.items(), key=lambda x: x[1])
        for kunci, _waktu in urut[: len(_KONFIRMASI) - 200]:
            _KONFIRMASI.pop(kunci, None)


def _perlu_konfirmasi(tutup_id: int, item: str, status: str, user_id: Any) -> bool:
    """True = minta konfirmasi dulu; False = boleh langsung dicatat.

    Ketukan pertama menyimpan waktu; ketukan kedua pada kunci yang sama dalam
    KONFIRMASI_DETIK mengembalikan False dan menghapus kunci.
    """
    sekarang = time.monotonic()
    _bersihkan_konfirmasi(sekarang)
    kunci = (tutup_id, item, status, user_id)
    waktu = _KONFIRMASI.get(kunci)
    if waktu is None or sekarang - waktu > KONFIRMASI_DETIK:
        _KONFIRMASI[kunci] = sekarang
        _bersihkan_konfirmasi(sekarang)
        return True
    _KONFIRMASI.pop(kunci, None)
    return False


def _teks_konfirmasi(item: str, status: str) -> str:
    label = LABEL_ITEM.get(item, item)
    if status == "sudah":
        return f"Yakin {label} sudah DIMATIKAN?\nKetuk sekali lagi untuk mencatat."
    return f"Yakin {label} masih DIPAKAI?\nKetuk sekali lagi untuk mencatat."

HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
BULAN = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")

SKEMA = """
CREATE TABLE IF NOT EXISTS tutup_toko (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tanggal    TEXT NOT NULL,
    shop_code  TEXT NOT NULL,
    shop_name  TEXT NOT NULL,
    msg_id     INTEGER,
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


def sudah_kirim(tanggal: str, shop_code: str) -> bool:
    init_db()
    with db.get_conn() as conn:
        return bool(
            conn.execute(
                "SELECT id FROM tutup_toko WHERE tanggal = ? AND shop_code = ?",
                (tanggal, shop_code),
            ).fetchone()
        )


def simpan_pesan(tanggal: str, shop_code: str, shop_name: str, msg_id: int) -> int:
    init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM tutup_toko WHERE tanggal = ? AND shop_code = ?",
            (tanggal, shop_code),
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE tutup_toko SET msg_id = ? WHERE id = ?", (msg_id, row["id"])
            )
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO tutup_toko (tanggal, shop_code, shop_name, msg_id, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (tanggal, shop_code, shop_name, msg_id, db.now_str()),
        )
        return int(cur.lastrowid)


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
    return all(k in items for k, _l in ITEMS)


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
    for k, _l in ITEMS:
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


def render(pesan: Dict[str, Any], items: Dict[str, Dict[str, Any]]) -> str:
    nama_toko = pesan.get("shop_name") or pesan.get("shop_code") or "-"
    materai = pesan.get("materai")

    if lengkap(items) and materai is not None:
        jam = max((v.get("at") or "") for v in items.values()) or "--:--"
        jam = jam.replace(":", ".")
        sudah: List[str] = []
        dipakai: List[str] = []
        for k, label in ITEMS:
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
        if int(materai) < AMBANG_MATERAI:
            baris.append(f"Sisa materai : {int(materai)}pcs, sisakan uang "
                         f"{UANG_SIMPAN_MATERAI} beli materai besok pagi ✅")
        else:
            baris.append(f"Sisa materai : {int(materai)}pcs ✅")
        baris.append("")
        baris.append(f"Dicentang {pencatat(items)}")
        return "\n".join(baris)

    if lengkap(items):
        # semua alat beres, tinggal angka materai (wajib diketik)
        jam = max((v.get("at") or "") for v in items.values()) or "--:--"
        jam = jam.replace(":", ".")
        dipakai = [_normal((items.get(k) or {}).get("status")) == "dipakai"
                   for k, _l in ITEMS]
        baris = [f"✅ <b>{nama_toko}</b> — semua alat beres · {jam}", ""]
        baris.append("Sudah mati: " + ", ".join(
            l for (k, l) in ITEMS if _normal((items.get(k) or {}).get("status")) != "dipakai"))
        sisa_dipakai = [l for (k, l) in ITEMS
                        if _normal((items.get(k) or {}).get("status")) == "dipakai"]
        if sisa_dipakai:
            baris.append("Masih dipakai: " + ", ".join(sisa_dipakai))
        baris += ["", f"📄 <b>Materai : sisa berapa pcs?</b>",
                  f"<i>Ketik angkanya di chat ini — wajib diisi.</i>"]
        if int(materai or 0) and materai is not None:
            baris.append(f"Tercatat: {int(materai)}pcs")
        return "\n".join(baris)

    # belum lengkap: judul + ajakan singkat; daftar item ada di tombol
    return (
        f"🔒 <b>Tutup {nama_toko}</b>\n"
        f"Semua alat sudah dimatikan?\n\n"
        f'Tekan ✅ kalau sudah mati, tekan "dipakai" kalau masih dipakai.\n\n'
        f"📄 <b>Materai : sisa berapa?</b> — wajib ditulis angkanya setelah "
        f"semua alat dicentang."
    )



def keyboard(tutup_id: int, items: Dict[str, Dict[str, Any]]) -> InlineKeyboardMarkup:
    """Tiga tombol per item: nama | ✅ | dipakai. Lengkap = keyboard dikosongkan."""
    if lengkap(items):
        return InlineKeyboardMarkup(inline_keyboard=[])
    rows: List[List[InlineKeyboardButton]] = []
    for k, label in ITEMS:
        rows.append([
            # Nama alat = label saja (tanpa penanda keadaan): kolom kanannya
            # sudah mengurus status lewat tombol ✅ / dipakai.
            InlineKeyboardButton(text=label, callback_data="tt:noop"),
            InlineKeyboardButton(text="✅", callback_data=f"tt:{tutup_id}:{k}:sudah"),
            InlineKeyboardButton(text="dipakai", callback_data=f"tt:{tutup_id}:{k}:dipakai"),
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def kirim_tanya_materai(bot: Bot, chat_id: int, pesan: Dict[str, Any],
                              items: Dict[str, Dict[str, Any]]) -> None:
    """Setelah semua alat dicentang: sunting pesan jadi ajakan tulis materai.

    Tombol checklist dihapus (semua sudah beres) dan karyawan diminta
    mengetik sisa materai di chat. Penanda tunggu disimpan per karyawan yang
    terakhir mencentang.
    """
    msg_id = pesan.get("msg_id")
    try:
        await bot.edit_message_text(
            chat_id=chat_id, message_id=int(msg_id),
            text=render(pesan, items),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
            parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc).lower():
            print(f"[tutup-toko] edit tanya materai gagal: {exc}", flush=True)
    await bot.send_message(
        chat_id,
        "📄 Sekarang ketik <b>sisa materai</b> (angka saja, contoh <code>10</code>). "
        "Wajib diisi sebelum laporan ditutup.",
        parse_mode="HTML")


@router.message(F.text)
async def ketikan_materai(message: Message) -> None:
    """Angka sisa materai yang diketik setelah semua alat dicentang."""
    tutup_id = ambil_tunggu(message.from_user.id)
    if not tutup_id:
        return                # bukan untuk fitur ini -> biarkan handler lain
    pesan = ambil(tutup_id)
    if not pesan:
        hapus_tunggu(message.from_user.id)
        return
    items = ambil_item(tutup_id)
    if not lengkap(items):
        hapus_tunggu(message.from_user.id)
        return
    angka = angka_materai(message.text or "")
    if angka is None:
        await message.answer("Isinya harus <b>angka</b> ya, contoh <code>10</code>. "
                             "Coba ketik lagi.", parse_mode="HTML")
        return

    emp = db.get_employee_by_tg(message.from_user.id)
    nama = (emp or {}).get("full_name") or message.from_user.full_name or "-"
    simpan_materai(tutup_id, angka)
    hapus_tunggu(message.from_user.id)
    baru = ambil(tutup_id) or pesan

    chat_id = getattr(getattr(message, "chat", None), "id", None) or CHANNEL_ID
    msg_id = baru.get("msg_id") or getattr(message, "message_id", None)
    try:
        await message.bot.edit_message_text(
            chat_id=chat_id, message_id=int(msg_id),
            text=render(baru, ambil_item(tutup_id)),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
            parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc).lower():
            print(f"[tutup-toko] edit laporan gagal: {exc}", flush=True)
    if angka < AMBANG_MATERAI:
        await message.answer(
            f"✅ Tercatat: sisa <b>{angka}pcs</b> — di bawah {AMBANG_MATERAI}. "
            f"Sisakan uang {UANG_SIMPAN_MATERAI} untuk beli materai besok pagi.",
            parse_mode="HTML")
    else:
        await message.answer(f"✅ Tercatat: sisa <b>{angka}pcs</b> — masih aman.",
                             parse_mode="HTML")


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

    if item not in LABEL_ITEM or (status not in PILIHAN and status != "putar"):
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

    hapus_baris = False
    if status in ("sudah", "dipakai"):
        if _perlu_konfirmasi(tutup_id, item, status, cb.from_user.id):
            await cb.answer(_teks_konfirmasi(item, status), show_alert=True)
            return

    if status == "putar":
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

    if lengkap(items):
        await cb.answer("Semua alat tercatat — sekarang isi sisa materai")
    elif hapus_baris:
        await cb.answer(f"{LABEL_ITEM[item]}: belum dicek")
    else:
        kata = {"sudah": "sudah mati ✅", "dipakai": "dipakai"}
        await cb.answer(f"{LABEL_ITEM[item]}: {kata[status]}")

    # semua alat beres & angka materai belum ada -> minta ketik angkanya
    if lengkap(items) and pesan.get("materai") is None:
        tunggu_materai(cb.from_user.id, tutup_id)
        await kirim_tanya_materai(cb.bot, chat_id, pesan, items)
