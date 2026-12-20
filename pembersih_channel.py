"""Pembersih channel harian (23.58 WIB) + arsip riwayat.

Semua pesan tugas/jadwal yang di-broadcast hari itu ke channel dihapus dari
channel, tetapi datanya TIDAK dihapus dari database: isi pesan disalin ke tabel
`riwayat_channel` agar bisa dilihat lagi lewat panel web.

Modul ini murni loop + helper; tidak ada router/callback baru. run.py yang
mendaftarkan loop-nya.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot

import database as db
from bot import CHANNEL_ID, TEST_MODE

KUNCI_JAM = "bersih_channel_jam"
JAM_DEFAULT = (23, 58)
RETENSI_HARI = 365

SKEMA = """
CREATE TABLE IF NOT EXISTS riwayat_channel (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tanggal    TEXT NOT NULL,
    jenis      TEXT NOT NULL,
    ref        TEXT NOT NULL,
    judul      TEXT NOT NULL,
    toko       TEXT NOT NULL DEFAULT '',
    teks       TEXT NOT NULL DEFAULT '',
    msg_id     INTEGER,
    hapus_at   TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(tanggal, jenis, ref)
);
CREATE INDEX IF NOT EXISTS idx_riwayat_tgl ON riwayat_channel(tanggal);
CREATE INDEX IF NOT EXISTS idx_riwayat_jenis ON riwayat_channel(jenis);
"""

_RE_JAM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


# ------------------------------------------------------------------ DB
def init_tabel() -> None:
    with db.get_conn() as conn:
        conn.executescript(SKEMA)


def jam_bersih() -> Tuple[int, int]:
    """Jam pembersihan dari app_state; default (23, 58) bila kosong/tidak valid."""
    try:
        nilai = db.get_app_state(KUNCI_JAM)
        if nilai:
            m = _RE_JAM.match(str(nilai).strip())
            if m:
                return (int(m.group(1)), int(m.group(2)))
    except Exception as exc:  # noqa: BLE001 - jangan crash
        print(f"[pembersih] baca jam gagal: {exc}", flush=True)
    return JAM_DEFAULT


def set_jam(teks: str) -> bool:
    """Validasi HH:MM 24 jam (dua digit), simpan. Return True/False."""
    m = _RE_JAM.match(str(teks or "").strip())
    if not m:
        return False
    try:
        db.set_app_state(KUNCI_JAM, f"{int(m.group(1)):02d}:{m.group(2)}")
    except Exception as exc:  # noqa: BLE001
        print(f"[pembersih] simpan jam gagal: {exc}", flush=True)
        return False
    return True


def _sudah_arsip(conn: Any, tanggal: str, jenis: str, ref: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM riwayat_channel WHERE tanggal=? AND jenis=? AND ref=?",
        (tanggal, jenis, ref)).fetchone()
    return bool(row)


def _tulis_arsip(conn: Any, tanggal: str, jenis: str, ref: str, judul: str,
                 toko: str, teks: str, msg_id: Optional[int]) -> None:
    sekarang = db.now_str()
    conn.execute(
        """INSERT INTO riwayat_channel
           (tanggal, jenis, ref, judul, toko, teks, msg_id, hapus_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(tanggal, jenis, ref) DO NOTHING""",
        (tanggal, jenis, str(ref), judul or "", toko or "", teks or "",
         msg_id, sekarang, sekarang))


def pangkas(retensi_hari: int = RETENSI_HARI) -> int:
    """Hapus riwayat yang lebih tua dari retensi; return jumlah terhapus."""
    init_tabel()
    try:
        batas = (db.now_wib() - timedelta(days=int(retensi_hari))).strftime("%Y-%m-%d")
        with db.get_conn() as conn:
            cur = conn.execute(
                "DELETE FROM riwayat_channel WHERE tanggal < ?", (batas,))
            return int(cur.rowcount or 0)
    except Exception as exc:  # noqa: BLE001
        print(f"[pembersih] pangkas gagal: {exc}", flush=True)
        return 0


def ringkas(tanggal_awal: str, tanggal_akhir: str) -> List[Dict[str, Any]]:
    init_tabel()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM riwayat_channel WHERE tanggal BETWEEN ? AND ?"
            " ORDER BY tanggal DESC, id DESC",
            (tanggal_awal, tanggal_akhir)).fetchall()
    return [dict(r) for r in rows]


def daftar_tanggal(limit: int = 60) -> List[Tuple[str, int]]:
    init_tabel()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT tanggal, COUNT(*) AS jumlah FROM riwayat_channel"
            " GROUP BY tanggal ORDER BY tanggal DESC LIMIT ?",
            (int(limit),)).fetchall()
    return [(r["tanggal"], int(r["jumlah"])) for r in rows]


# -------------------------------------------------------------- penghapusan
async def _hapus(bot: Bot, msg_id: Any) -> bool:
    """Hapus satu pesan. True = sukses/sudah tidak ada; False = galat lain."""
    try:
        await bot.delete_message(CHANNEL_ID, int(msg_id))
        return True
    except Exception as exc:  # noqa: BLE001
        pesan = str(exc).lower()
        if ("message to delete not found" in pesan
                or "message can't be deleted" in pesan):
            return True
        print(f"[pembersih] hapus msg={msg_id} gagal: {exc}", flush=True)
        return False


async def _bersih_jadwal(bot: Bot, tanggal: str) -> Tuple[int, int]:
    import jadwal_tugas as jt

    sukses = 0
    gagal = 0
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM jadwal_tugas WHERE tanggal=? AND msg_id IS NOT NULL",
            (tanggal,)).fetchall()
    for r in rows:
        row = dict(r)
        if row.get("status") == "selesai" and row.get("teks_selesai"):
            teks = row.get("teks_selesai") or ""
        else:
            teks = jt.render_tanya(row)
        task = jt.task_dari(row) or {}
        judul = task.get("nama") or row.get("task_key") or "Jadwal"
        toko = row.get("shop_name") or row.get("shop_code") or ""
        if not await _hapus(bot, row.get("msg_id")):
            gagal += 1
            continue
        with db.get_conn() as conn:
            _tulis_arsip(conn, tanggal, "jadwal", row["id"], judul, toko, teks,
                         row.get("msg_id"))
            conn.execute("UPDATE jadwal_tugas SET msg_id=NULL WHERE id=?", (row["id"],))
        sukses += 1
        await asyncio.sleep(0.35)

    # Bersihkan pesan pembuka (disimpan di app_state, bukan baris jadwal_tugas).
    try:
        with db.get_conn() as conn:
            pembuka_rows = conn.execute(
                "SELECT kunci, nilai FROM app_state"
                " WHERE kunci LIKE 'jadwal_pembuka_msg:%'").fetchall()
    except Exception as exc:  # noqa: BLE001
        print(f"[pembersih] baca pembuka gagal: {exc}", flush=True)
        pembuka_rows = []
    nama_tugas = {}
    try:
        nama_tugas = {t["key"]: t.get("nama") or t["key"]
                      for t in jt.aturan_aktif()}
    except Exception:  # noqa: BLE001 - fallback ke key
        nama_tugas = {}
    prefix = "jadwal_pembuka_msg:"
    akhir = f":{tanggal}"
    gagal_pembuka = 0
    for r in pembuka_rows:
        kunci = str(r["kunci"] or "")
        if not kunci.startswith(prefix) or not kunci.endswith(akhir):
            continue
        key = kunci[len(prefix):-len(akhir)]
        if not key:
            continue
        try:
            msg_id = int(r["nilai"])
        except (TypeError, ValueError):
            continue
        judul = nama_tugas.get(key) or key
        teks = jt.PEMBUKA.get(key) or ""
        if not await _hapus(bot, msg_id):
            gagal_pembuka += 1
            continue
        with db.get_conn() as conn:
            _tulis_arsip(conn, tanggal, "jadwal_pembuka", key, judul, "",
                         teks, msg_id)
        db.hapus_app_state(kunci)
        sukses += 1
        await asyncio.sleep(0.35)
    if gagal_pembuka:
        gagal += gagal_pembuka
        print(f"[pembersih] {tanggal} pembuka gagal={gagal_pembuka}",
              flush=True)
    return sukses, gagal


def _rincian_tutup(row: Dict[str, Any]) -> str:
    """Baris rincian centangan untuk arsip teks; "" bila belum ada item."""
    import tutup_toko as tt

    try:
        items = tt.ambil_item(int(row["id"]))
    except Exception:  # noqa: BLE001 - arsip tidak boleh gagal
        return ""
    if not items:
        return ""

    status_peta = {"sudah": "sudah", "dipakai": "dipakai"}
    baris: List[str] = []
    belum: List[str] = []
    for k, label in tt.komponen():
        ada = items.get(k)
        if not ada:
            belum.append(tt.label_dari(k))
            continue
        status = status_peta.get(str(ada.get("status") or ""),
                                 str(ada.get("status") or ""))
        nama = str(ada.get("oleh_nama") or "").strip()
        jam = str(ada.get("at") or "").replace(":", ".")
        ekor = ""
        if nama and jam:
            ekor = f" · {nama} {jam}"
        elif nama:
            ekor = f" · {nama}"
        elif jam:
            ekor = f" · {jam}"
        baris.append(f"• {label} — {status}{ekor}")

    if belum:
        baris.append("")
        baris.append(f"Belum dicentang: {', '.join(belum)}")
    return "Rincian centangan:\n" + "\n".join(baris)


async def _bersih_tutup(bot: Bot, tanggal: str) -> Tuple[int, int]:
    import tutup_toko as tt

    sukses = 0
    gagal = 0
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM tutup_toko WHERE tanggal=? AND msg_id IS NOT NULL",
            (tanggal,)).fetchall()
    for r in rows:
        row = dict(r)
        teks = tt.render(row, tt.ambil_item(int(row["id"])))
        rincian = _rincian_tutup(row)
        if rincian:
            teks += "\n\n" + rincian
        judul = "Checklist tutup toko"
        toko = row.get("shop_name") or row.get("shop_code") or ""
        if not await _hapus(bot, row.get("msg_id")):
            gagal += 1
            continue
        with db.get_conn() as conn:
            _tulis_arsip(conn, tanggal, "tutup_toko", row["id"], judul, toko,
                         teks, row.get("msg_id"))
            conn.execute("UPDATE tutup_toko SET msg_id=NULL WHERE id=?", (row["id"],))
        sukses += 1
        await asyncio.sleep(0.35)
    return sukses, gagal


def _rincian_bersih(row: Dict[str, Any]) -> str:
    """Rincian siapa/jam per bagian untuk arsip teks; "" bila belum ada."""
    import bersih_toko as bt

    try:
        items = bt.ambil_item(int(row["id"]))
    except Exception:  # noqa: BLE001 - arsip tidak boleh gagal
        return ""
    if not items:
        return ""

    baris: List[str] = []
    belum: List[str] = []
    for k in bt.KUNCI:
        label = bt.LABEL.get(k, k)
        ada = items.get(k)
        if not ada:
            belum.append(label)
            continue
        nama = str(ada.get("oleh_nama") or "").strip() or "-"
        jam = str(ada.get("at") or "").replace(":", ".")
        baris.append(f"- {label}: {nama} {jam}".rstrip())

    if belum:
        baris.append("")
        baris.append(f"Belum dicentang: {', '.join(belum)}")
    return "\n".join(baris)


async def _bersih_bersih(bot: Bot, tanggal: str) -> Tuple[int, int]:
    import bersih_toko as bt

    sukses = 0
    gagal = 0
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM bersih_toko WHERE tanggal=?"
            " AND (msg_id IS NOT NULL OR laporan_msg_id IS NOT NULL)",
            (tanggal,)).fetchall()
    for r in rows:
        row = dict(r)
        items = bt.ambil_item(int(row["id"]))
        teks = bt.render(row, items)
        rincian = _rincian_bersih(row)
        if rincian:
            teks += "\n\n" + rincian
        judul = "Bersih toko"
        toko = row.get("shop_name") or row.get("shop_code") or ""

        # 1) hapus pesan checklist
        if row.get("msg_id") and not await _hapus(bot, row.get("msg_id")):
            gagal += 1
            continue
        # 2) hapus laporan final (besok ikut dibersihkan)
        if row.get("laporan_msg_id") and not await _hapus(
                bot, row.get("laporan_msg_id")):
            gagal += 1
            continue

        with db.get_conn() as conn:
            _tulis_arsip(conn, tanggal, "bersih_toko", row["id"], judul, toko,
                         teks, row.get("msg_id"))
            conn.execute(
                "UPDATE bersih_toko SET msg_id=NULL, laporan_msg_id=NULL"
                " WHERE id=?", (row["id"],))
        sukses += 1
        await asyncio.sleep(0.35)
    return sukses, gagal


async def _bersih_notice(bot: Bot, tanggal: str) -> Tuple[int, int]:
    import notice as nt

    sukses = 0
    gagal = 0
    try:
        items = dict((nt._baca().get("items") or {}))
    except Exception as exc:  # noqa: BLE001
        print(f"[pembersih] baca notice gagal: {exc}", flush=True)
        return 0, 0
    for token, it in items.items():
        if not isinstance(it, dict):
            continue
        if str(it.get("tanggal") or "") != tanggal:
            continue
        msg_id = it.get("msg_id")
        if not msg_id:
            continue
        if int(it.get("chat_id") or 0) != int(CHANNEL_ID):
            continue          # DM karyawan: jangan dihapus
        job = nt._job(it.get("job") or "") or {}
        judul = it.get("judul") or job.get("judul") or "Notice"
        toko = it.get("shop_name") or it.get("shop_code") or ""
        try:
            teks = nt.render_item(it)
        except Exception:  # noqa: BLE001
            teks = f"{judul} — {it.get('status') or ''}"
        if not await _hapus(bot, msg_id):
            gagal += 1
            continue
        with db.get_conn() as conn:
            _tulis_arsip(conn, tanggal, "notice", token, judul, toko, teks, msg_id)
        nt._ubah_item(token, msg_id=None, terkirim_at="", next_at="")
        sukses += 1
        await asyncio.sleep(0.35)
    return sukses, gagal


async def bersihkan(bot: Bot, tanggal: str) -> Dict[str, int]:
    """Hapus semua pesan tugas tanggal itu dari channel + arsipkan."""
    init_tabel()
    hasil = {"jadwal": 0, "tutup_toko": 0, "bersih_toko": 0, "notice": 0,
             "gagal": 0}
    for nama, fungsi in (("jadwal", _bersih_jadwal),
                         ("tutup_toko", _bersih_tutup),
                         ("bersih_toko", _bersih_bersih),
                         ("notice", _bersih_notice)):
        try:
            sukses, gagal = await fungsi(bot, tanggal)
            hasil[nama] += sukses
            hasil["gagal"] += gagal
        except Exception as exc:  # noqa: BLE001 - sumber lain tetap jalan
            print(f"[pembersih] bersih {nama} error: {exc}", flush=True)
            hasil["gagal"] += 1
    print(f"[pembersih] {tanggal} jadwal={hasil['jadwal']} "
          f"tutup={hasil['tutup_toko']} bersih={hasil['bersih_toko']} "
          f"notice={hasil['notice']} gagal={hasil['gagal']}", flush=True)
    return hasil


# --------------------------------------------------------------------- loop
async def bersih_loop(bot: Bot) -> None:
    """Tiap 20 detik: jalankan pembersihan sekali per tanggal setelah jamnya."""
    while True:
        await asyncio.sleep(20)
        try:
            if TEST_MODE or not CHANNEL_ID:
                continue
            now = db.now_wib()
            tanggal = now.strftime("%Y-%m-%d")
            marker = f"bersih_channel_done:{tanggal}"
            if db.get_app_state(marker):
                continue
            if (now.hour, now.minute) < jam_bersih():
                continue
            await bersihkan(bot, tanggal)
            db.set_app_state(marker, db.now_str())
            try:
                marker_pangkas = f"pangkas_riwayat_done:{tanggal}"
                if not db.get_app_state(marker_pangkas):
                    n = pangkas(RETENSI_HARI)
                    db.set_app_state(marker_pangkas, db.now_str())
                    print(f"[pembersih] pangkas {n} baris riwayat", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[pembersih] pangkas error: {exc}", flush=True)
        except Exception as exc:  # noqa: BLE001 - loop tidak boleh mati
            print(f"[pembersih] loop error: {exc}", flush=True)
