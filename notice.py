"""Notice / tugas sekali jalan — pesan ke channel atau DM karyawan.

Lima pilihan yang bisa disetel admin (bot /tugas atau panel web):

  1. sasaran : "toko"      -> satu pesan per toko, perwakilan cukup
               "karyawan"  -> satu pesan per karyawan, masing-masing menjawab
  2. tujuan  : "channel"   -> pesan masuk channel
               "dm"        -> pesan DM langsung ke karyawan
  3. ulang   : "ulang30"   -> pesan lama dihapus, dikirim ulang 30 menit kemudian
               "abaikan"   -> tidak diulang
  4. bukti   : 1           -> setelah Sudah wajib kirim foto; pesan pertanyaan
                              diganti satu pesan foto berisi status + pengirim
               0           -> setelah Sudah langsung jadi status, tanpa foto
  5. waktu   : "sekarang"  -> kirim begitu dibuat
               "YYYY-MM-DD" + "HH:MM" -> dikirim otomatis saat jatuh tempo

Alur:
  job dibuat -> item per sasaran. Tombol dijawab dari channel/DM:
  [Sudah] [Belum]. "Sudah" menutup item (dan semua item job yang sama bila
  sasarannya "toko"); kalau bukti wajib, pesan pertanyaan diganti status
  menunggu foto, dan foto dikirim lewat DM pengirim.

State hidup di notice_state.json, BUKAN di SQLite. Foto bukti tidak disimpan
ke database, hanya file_id diteruskan ke Telegram.

PENTING: tombol dijawab DARI channel, sedangkan foto dikirim lewat DM. FSM
aiogram berkunci (chat_id, user_id), jadi state "tunggu foto" TIDAK bisa
disimpan lewat FSM — kalau disimpan dari channel, foto di DM tidak akan cocok.
Karena itu token tertunda disimpan di state_file per telegram_id.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

import database as db
from bot import CHANNEL_ID, TEST_MODE, kirim_channel

router = Router()

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notice_state.json")
ULANG_MENIT = 30          # kirim ulang kalau tidak direspons (opsi ulang30)
INGAT_FOTO_MENIT = 30     # ingatkan pengirim kalau fotonya belum dikirim
TOKOH_TUNGGU = 180        # token tunggu-foto kedaluwarsa (menit)
LOOP_DETIK = 30           # notice_loop berdenyut tiap 30 detik
PERTANYAAN = "Sudah siapkan <b>Sticky Note</b> sesuai instruksi semalam?"
TEKS_STATUS = "Udah siapkan sticky note sesuai instruksi."

HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
BULAN = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")

SASARAN = {"toko": "Per toko", "karyawan": "Per karyawan"}
TUJUAN = {"channel": "Channel", "dm": "DM karyawan"}
ULANG = {"ulang30": "Kirim ulang 30 menit", "abaikan": "Abaikan"}

# status item
ST_AKTIF = "aktif"
ST_TUNGGU_FOTO = "tunggu_foto"
ST_SELESAI = "selesai"


def _kosong() -> Dict[str, Any]:
    return {"items": {}, "tunggu": {}, "jobs": {}, "wizard": {}}


# ------------------------------------------------------------------- state
def _baca() -> Dict[str, Any]:
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        if isinstance(d, dict):
            d.setdefault("items", {})
            d.setdefault("tunggu", {})
            d.setdefault("jobs", {})
            d.setdefault("wizard", {})
            return d
    except (OSError, ValueError):
        pass
    return _kosong()


def _tulis(d: Dict[str, Any]) -> None:
    tmp = STATE_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE_FILE)
    except OSError as exc:  # noqa: BLE001
        print(f"[notice] gagal simpan state: {exc}", flush=True)


def _item(token: str) -> Optional[Dict[str, Any]]:
    it = _baca()["items"].get(token)
    return dict(it) if isinstance(it, dict) else None


def _item_kw(token: str, **kw: Any) -> None:
    """Perbarui field item (nama internal; publik: _ubah_item)."""
    d = _baca()
    if token in d["items"]:
        d["items"][token].update(kw)
        _tulis(d)


def _ubah_item(token: str, **kw: Any) -> None:
    _item_kw(token, **kw)


def _set_tunggu(tg_id: int, token: str) -> None:
    d = _baca()
    d["tunggu"][str(tg_id)] = {"token": token, "at": db.now_str()}
    _tulis(d)


def _ambil_tunggu(tg_id: int) -> Optional[str]:
    d = _baca()
    rec = d["tunggu"].get(str(tg_id))
    if not isinstance(rec, dict):
        return None
    # kedaluwarsa
    try:
        umur = datetime.strptime(db.now_str(), "%Y-%m-%d %H:%M:%S") - \
            datetime.strptime(rec.get("at") or "", "%Y-%m-%d %H:%M:%S")
        if umur > timedelta(minutes=TOKOH_TUNGGU):
            d["tunggu"].pop(str(tg_id), None)
            _tulis(d)
            return None
    except (ValueError, TypeError):
        return None
    return rec.get("token")


def _hapus_tunggu(tg_id: int) -> None:
    d = _baca()
    if d["tunggu"].pop(str(tg_id), None) is not None:
        _tulis(d)


def _buang_lama() -> None:
    """Buang item yang tanggalnya sudah lewat (lewat hari -> berhenti)."""
    d = _baca()
    hari_ini = db.now_wib().strftime("%Y-%m-%d")
    sisa = {k: v for k, v in d["items"].items()
            if str(v.get("tanggal") or "") >= hari_ini}
    if len(sisa) != len(d["items"]):
        d["items"] = sisa
        _tulis(d)


# ------------------------------------------------------------------- data
def daftar_toko() -> List[Dict[str, Any]]:
    return [t for t in db.list_shops()
            if (t.get("shop_code") or "") not in ("", "TEMPAT_LAIN")]


def karyawan_aktif() -> List[Dict[str, Any]]:
    """Karyawan aktif yang punya akun Telegram (calon penerima DM)."""
    return [e for e in db.list_employees()
            if e.get("is_active") and e.get("telegram_id")]


def _karyawan_di_toko(shop_code: str, tanggal: str = "") -> List[Dict[str, Any]]:
    """Karyawan yang absen di toko ini pada tanggal tertentu (default hari ini)."""
    tanggal = tanggal or db.now_wib().strftime("%Y-%m-%d")
    pola = f"LOKASI:{shop_code}%"
    try:
        with db.get_conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT e.* FROM attendances a"
                " JOIN employees e ON e.emp_id = a.emp_id"
                " WHERE a.work_date = ? AND a.mac_address_used LIKE ?"
                " ORDER BY e.full_name", (tanggal, pola)).fetchall()
        return [dict(r) for r in rows if r.get("is_active") and r.get("telegram_id")]
    except Exception as exc:  # noqa: BLE001 - DB bermasalah jangan matikan loop
        print(f"[notice] baca absen toko gagal: {exc}", flush=True)
        return []


def _tanggal_id(tgl: str) -> str:
    try:
        y, m, d = (int(x) for x in str(tgl).split("-"))
        dt = date(y, m, d)
        return f"{HARI[dt.weekday()]}, {d:02d} {BULAN[m - 1]} {y}"
    except (ValueError, TypeError):
        return str(tgl or "")


def _jam(w: str) -> str:
    try:
        return str(w).split(" ")[1][:5].replace(":", ".")
    except Exception:  # noqa: BLE001
        return "--.--"


def _tambah_menit(dari: str, menit: int) -> str:
    try:
        dt = datetime.strptime(dari, "%Y-%m-%d %H:%M:%S") + timedelta(minutes=menit)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return ""


# ------------------------------------------------------------------- rujukan
def _job(token: str) -> Optional[Dict[str, Any]]:
    j = _baca()["jobs"].get(token)
    return dict(j) if isinstance(j, dict) else None


def _ubah_job(token: str, **kw: Any) -> None:
    d = _baca()
    if token in d["jobs"]:
        d["jobs"][token].update(kw)
        _tulis(d)


def _label(it: Dict[str, Any]) -> str:
    """Nama penerima item: toko (sasaran toko) atau karyawan (sasaran karyawan)."""
    if it.get("sasaran") == "karyawan":
        return it.get("shop_name") or it.get("emp_id") or "-"
    return it.get("shop_name") or it.get("shop_code") or "-"


# ----------------------------------------------------------------- render
def render_item(it: Dict[str, Any]) -> str:
    status = it.get("status") or ST_AKTIF
    label = _label(it)
    pertanyaan = it.get("pertanyaan") or PERTANYAAN

    if status == ST_TUNGGU_FOTO:
        return (f"📌 <b>{label}</b>\n\n"
                f"⏳ Menunggu foto bukti dari <b>{it.get('oleh') or '-'}</b> · "
                f"{_jam(it.get('selesai_at') or '')}")

    if status == ST_SELESAI and not it.get("file_id"):
        return (f"📌 <b>{label}</b>\n\n"
                f"✅ {it.get('teks_selesai') or TEKS_STATUS}\n\n"
                f"🙋 Dikirim oleh <b>{it.get('oleh') or '-'}</b> · "
                f"{_jam(it.get('selesai_at') or '')}")

    teks = f"📌 <b>{label}</b>\n\n{pertanyaan}"
    catatan = it.get("catatan") or ""
    if catatan:
        teks += catatan
    teks += f"\n\n<i>{_tanggal_id(it.get('tanggal') or '')}</i>"
    return teks


def caption_selesai(it: Dict[str, Any]) -> str:
    """Caption pesan foto pengganti pertanyaan."""
    label = _label(it)
    return (f"📌 <b>{label}</b>\n\n"
            f"✅ {it.get('teks_selesai') or TEKS_STATUS}\n\n"
            f"📷 Foto bukti: terlampir\n"
            f"Dikirim oleh <b>{it.get('oleh') or '-'}</b> · "
            f"{_jam(it.get('selesai_at') or '')}")


def keyboard_item(token: str, it: Dict[str, Any]) -> InlineKeyboardMarkup:
    if (it.get("status") or ST_AKTIF) != ST_AKTIF:
        return InlineKeyboardMarkup(inline_keyboard=[])
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Sudah", callback_data=f"nt:{token}:ya"),
        InlineKeyboardButton(text="⛔ Belum", callback_data=f"nt:{token}:belum"),
    ]])


# ------------------------------------------------------------------ job
def job_baru(judul: str, pertanyaan: str, teks_selesai: str = "",
             sasaran: str = "toko", tujuan: str = "channel", ulang: str = "ulang30",
             bukti: int = 1, tanggal: str = "", jam: str = "",
             dibuat_oleh: str = "") -> str:
    """Buat job baru (belum dikirim). Return token job."""
    token = secrets.token_hex(4)
    sekarang = db.now_wib()
    target = tanggal or sekarang.strftime("%Y-%m-%d")
    jam = jam or sekarang.strftime("%H:%M")
    jadwal = f"{target} {jam}:00" if re.match(r"^\d{2}:\d{2}$", jam) else f"{target} {jam}"
    d = _baca()
    d["jobs"][token] = {
        "token": token,
        "judul": (judul or "").strip() or "Tugas",
        "pertanyaan": (pertanyaan or "").strip() or PERTANYAAN,
        "teks_selesai": (teks_selesai or "").strip() or TEKS_STATUS,
        "sasaran": sasaran if sasaran in SASARAN else "toko",
        "tujuan": tujuan if tujuan in TUJUAN else "channel",
        "ulang": ulang if ulang in ULANG else "ulang30",
        "bukti": 1 if int(bukti or 0) else 0,
        "tanggal": target,
        "jam": jam,
        "jadwal": jadwal,
        "dikirim": 0,
        "created_at": db.now_str(),
        "dibuat_oleh": dibuat_oleh,
    }
    _tulis(d)
    return token


def job_ubah(token: str, **kw: Any) -> None:
    _ubah_job(token, **kw)


def job_hapus(token: str) -> None:
    d = _baca()
    if d["jobs"].pop(token, None) is not None:
        # bersihkan item + tunggu yang menunjuk job ini
        d["items"] = {k: v for k, v in d["items"].items() if v.get("job") != token}
        d["tunggu"] = {k: v for k, v in d["tunggu"].items()
                       if (d["items"].get(v.get("token") or "") or {}).get("job") == token
                       or v.get("token") in d["items"]}
        _tulis(d)


def daftar_job() -> List[Dict[str, Any]]:
    jobs = [dict(j) for j in _baca()["jobs"].values() if isinstance(j, dict)]
    jobs.sort(key=lambda j: (j.get("dikirim") or 0, j.get("jadwal") or ""), reverse=False)
    return jobs


def status_job(j: Dict[str, Any]) -> str:
    """Teks status ringkas untuk tabel web."""
    if j.get("dikirim"):
        return "sudah dikirim"
    return "belum dikirim"


def tandai_sekarang(token: str) -> bool:
    """Panel: set job dikirim=0 + jadwal = sekarang, biar loop bot yang kirim.

    Panel web tidak punya instance Bot, jadi jangan bikin jalur kirim kedua.
    Return True kalau job ada.
    """
    job = _job(token)
    if not job:
        return False
    sekarang = db.now_wib()
    _ubah_job(token, dikirim=0, tanggal=sekarang.strftime("%Y-%m-%d"),
              jam=sekarang.strftime("%H:%M"),
              jadwal=sekarang.strftime("%Y-%m-%d %H:%M:00"))
    return True


def _ringkas_job(j: Dict[str, Any]) -> str:
    isi = [
        "📣 <b>Tugas Baru</b>", "",
        f"Judul      : {j.get('judul') or '-'}",
        f"Pertanyaan : {j.get('pertanyaan') or '-'}",
        f"Sasaran    : {SASARAN.get(j.get('sasaran'), '-')}"
        + (" (perwakilan cukup)" if j.get("sasaran") == "toko" else ""),
        f"Tujuan     : {TUJUAN.get(j.get('tujuan'), '-')}",
        f"Tak dijawab: {ULANG.get(j.get('ulang'), '-')}",
        f"Bukti foto : {'Wajib foto' if j.get('bukti') else 'Tanpa foto'}",
        f"Waktu      : {j.get('jadwal') or '-'}",
    ]
    return "\n".join(isi)


def ringkas_job(j: Any) -> str:
    """Ringkasan job (terima token atau dict). Kalau token, ambil dari state."""
    if isinstance(j, str):
        j = _job(j) or {}
    return _ringkas_job(dict(j or {}))


# ------------------------------------------------------------------ kirim
def _token_item(job: Dict[str, Any], tanggal: str, chat_id: int,
                shop_code: str = "", shop_name: str = "", emp_id: str = "",
                emp_tg: int = 0) -> str:
    token = secrets.token_hex(4)
    d = _baca()
    d["items"][token] = {
        "token": token,
        "job": job["token"],
        "tanggal": tanggal,
        "created_at": db.now_str(),
        "chat_id": chat_id,
        "msg_id": None,
        "status": ST_AKTIF,
        "sasaran": job.get("sasaran") or "toko",
        "tujuan": job.get("tujuan") or "channel",
        "ulang": job.get("ulang") or "ulang30",
        "bukti": int(job.get("bukti") or 0),
        "pertanyaan": job.get("pertanyaan") or PERTANYAAN,
        "teks_selesai": job.get("teks_selesai") or TEKS_STATUS,
        "judul": job.get("judul") or "",
        "shop_code": shop_code,
        "shop_name": shop_name,
        "emp_id": emp_id,
        "emp_tg": emp_tg,
        "file_id": "",
        "catatan": "",
        "oleh": "",
        "oleh_tg": 0,
        "selesai_at": "",
        "next_at": "",
        "diingatkan": 0,
        "terkirim_at": "",
    }
    d["items"][token] = d["items"][token]
    _tulis(d)
    return token


async def _ambil_jpeg(bot: Bot, foto: Any, batas: int = 900 * 1024) -> Any:
    """Ambil foto terkecil yang ukurannya <= batas. Return bytes atau None."""
    if not bot:
        return None
    ukuran = None
    try:
        ukuran = await bot.download(foto)
        if ukuran and len(ukuran) <= batas:
            return ukuran
    except Exception as exc:  # noqa: BLE001
        print(f"[notice] unduh foto gagal: {exc}", flush=True)
    return None


async def _kirim(bot: Bot, token: str) -> Optional[int]:
    """Kirim satu item ke chat_id-nya. Return message_id atau None."""
    it = _item(token)
    if not it:
        return None
    chat_id = it.get("chat_id")
    if not chat_id:
        return None
    try:
        pesan = await bot.send_message(int(chat_id), render_item(it),
                                       parse_mode="HTML",
                                       reply_markup=keyboard_item(token, it))
    except Exception as exc:  # noqa: BLE001 - chat tidak bisa dihubungi
        print(f"[notice] kirim ke {chat_id} gagal: {exc}", flush=True)
        return None
    if not pesan:
        return None
    _ubah_item(token, msg_id=int(pesan.message_id),
               terkirim_at=db.now_str(),
               next_at=_tambah_menit(db.now_str(), ULANG_MENIT)
               if it.get("ulang") == "ulang30" else "")
    return int(pesan.message_id)


async def _kirim_job(bot: Bot, job: Dict[str, Any]) -> int:
    """Sebar satu job sesuai sasaran/tujuan. Return jumlah item terkirim."""
    tanggal = db.now_wib().strftime("%Y-%m-%d")
    dibuat = []
    if job.get("sasaran") == "toko":
        for toko in daftar_toko():
            kode = toko["shop_code"]
            nama = toko.get("shop_name") or kode
            if job.get("tujuan") == "channel":
                dibuat.append(_token_item(job, tanggal, CHANNEL_ID,
                                          shop_code=kode, shop_name=nama))
            else:
                for emp in _karyawan_di_toko(kode, tanggal):
                    dibuat.append(_token_item(
                        job, tanggal, int(emp["telegram_id"]),
                        shop_code=kode, shop_name=nama,
                        emp_id=emp.get("emp_id") or "",
                        emp_tg=int(emp["telegram_id"])))
    else:
        for emp in karyawan_aktif():
            tg = int(emp["telegram_id"])
            chat = CHANNEL_ID if job.get("tujuan") == "channel" else tg
            dibuat.append(_token_item(
                job, tanggal, chat,
                shop_code="",
                shop_name=emp.get("full_name") or emp.get("emp_id") or "-",
                emp_id=emp.get("emp_id") or "", emp_tg=tg))

    terkirim = 0
    for token in dibuat:
        it = _item(token)
        if not it:
            continue
        chat_id = int(it.get("chat_id") or 0)
        if not chat_id:
            continue
        if chat_id == CHANNEL_ID and TEST_MODE:
            # Mode uji: jangan tembak channel asli.
            try:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       "notice_uji.log"), "a", encoding="utf-8") as fh:
                    fh.write(f"[{db.now_str()}] TERTAHAN: {render_item(it)[:200]}\n")
            except OSError:
                pass
            continue
        if await _kirim(bot, token):
            terkirim += 1
            print(f"[notice] {job.get('judul')} -> {chat_id} token={token}", flush=True)
        else:
            d = _baca()
            d["items"].pop(token, None)
            _tulis(d)
    _ubah_job(job["token"], dikirim=1, kirim_at=db.now_str())
    return terkirim


async def jalankan_job(bot: Bot, token: str) -> int:
    """Kirim job sekarang (dipakai wizard, panel, dan loop). Return jumlah terkirim."""
    job = _job(token)
    if not job:
        return 0
    if job.get("dikirim"):
        # sudah pernah dikirim -> kirim ulang = sebarkan lagi sebagai putaran baru
        _ubah_job(token, dikirim=0)
        job = _job(token) or job
    return await _kirim_job(bot, job)


async def _tutup_grup(bot: Bot, it: Dict[str, Any]) -> None:
    """Sasaran toko: pesan toko lain untuk job yang sama ikut ditutup."""
    job = it.get("job") or ""
    if not job:
        return
    for token, lain in list(_baca()["items"].items()):
        if token == it.get("token"):
            continue
        if lain.get("job") != job:
            continue
        if lain.get("sasaran") != "toko":
            continue
        if (lain.get("status") or ST_AKTIF) not in (ST_AKTIF, ST_TUNGGU_FOTO):
            continue
        _ubah_item(token, status=ST_SELESAI, next_at="", catatan="",
                   oleh=it.get("oleh") or "", oleh_tg=it.get("oleh_tg") or 0,
                   selesai_at=it.get("selesai_at") or db.now_str())
        chat = lain.get("chat_id")
        msg = lain.get("msg_id")
        if not chat or not msg:
            continue
        baru = _item(token) or lain
        try:
            await bot.edit_message_text(
                chat_id=int(chat), message_id=int(msg),
                text=render_item(baru), parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[notice] tutup grup gagal: {exc}", flush=True)


# ------------------------------------------------------------------- loop
async def notice_loop(bot: Bot) -> None:
    """Tiap 30 detik: (1) kirim job jatuh tempo, (2) ulang item ulang30,
    (3) ingatkan pengirim yang fotonya belum masuk."""
    while True:
        await asyncio.sleep(LOOP_DETIK)
        try:
            _buang_lama()
            sekarang = db.now_str()
            hari_ini = db.now_wib().strftime("%Y-%m-%d")

            # (1) job jatuh tempo dan belum dikirim
            for jt, job in list(_baca()["jobs"].items()):
                if job.get("dikirim"):
                    continue
                jadwal = job.get("jadwal") or ""
                if job.get("tanggal") != hari_ini and jadwal <= sekarang and \
                        (job.get("tanggal") or "") < hari_ini:
                    # jadwal hari yang sudah lewat -> jangan kirim terlambat
                    _ubah_job(jt, dikirim=1, gagal="lewat hari")
                    continue
                if jadwal and jadwal <= sekarang:
                    try:
                        n = await _kirim_job(bot, dict(job))
                        print(f"[notice] jadwal {jt} terkirim {n}", flush=True)
                    except Exception as exc:  # noqa: BLE001
                        print(f"[notice] kirim jadwal gagal: {exc}", flush=True)

            # (2) + (3) item
            for token, it in list(_baca()["items"].items()):
                if it.get("tanggal") != hari_ini:
                    continue          # lewat hari -> berhenti sendiri
                status = it.get("status") or ST_AKTIF

                if status == ST_TUNGGU_FOTO:
                    batas = it.get("next_at") or ""
                    if batas and sekarang >= batas and not it.get("diingatkan"):
                        tg = int(it.get("oleh_tg") or 0)
                        if tg:
                            try:
                                await bot.send_message(
                                    tg,
                                    f"📷 Foto bukti untuk <b>{_label(it)}</b> "
                                    "belum masuk. Kirim fotonya ke chat ini ya.",
                                    parse_mode="HTML")
                            except Exception as exc:  # noqa: BLE001
                                print(f"[notice] ingat foto gagal: {exc}", flush=True)
                        _ubah_item(token, diingatkan=1)
                    continue

                if status != ST_AKTIF:
                    continue

                if it.get("ulang") != "ulang30":
                    continue          # abaikan -> tidak diulang

                batas = it.get("next_at") or _tambah_menit(
                    it.get("terkirim_at") or it.get("created_at") or "", ULANG_MENIT)
                if not batas or sekarang < batas:
                    continue
                chat = it.get("chat_id")
                msg = it.get("msg_id")
                if chat and msg:
                    try:
                        await bot.delete_message(int(chat), int(msg))
                    except Exception:  # noqa: BLE001
                        pass
                _ubah_item(token, msg_id=None, catatan="")
                await _kirim(bot, token)
                print(f"[notice] ulang {token} {_label(it)}", flush=True)
        except Exception as exc:  # noqa: BLE001 - loop tidak boleh mati
            print(f"[notice] loop error: {exc}", flush=True)


# ======================================================= jawaban tombol
@router.callback_query(F.data.startswith("nt:"))
async def cb_jawab(cb: CallbackQuery) -> None:
    bagian = (cb.data or "").split(":")
    if len(bagian) != 3:
        await cb.answer("Tombol tidak dikenal.")
        return
    _, token, aksi = bagian
    it = _item(token)
    if not it:
        await cb.answer("Tugas ini sudah tidak berlaku.", show_alert=True)
        return
    if (it.get("status") or ST_AKTIF) != ST_AKTIF:
        await cb.answer("Tugas ini sudah dijawab.", show_alert=True)
        return

    emp = db.get_employee_by_tg(cb.from_user.id)
    if not emp or not emp.get("is_active"):
        await cb.answer("Akun Telegram Anda belum terdaftar sebagai karyawan. "
                        "Tekan /start di bot dulu.", show_alert=True)
        return

    nama = emp.get("full_name") or emp.get("emp_id") or "-"
    chat_id = getattr(getattr(cb.message, "chat", None), "id", None) or it.get("chat_id")
    msg_id = getattr(cb.message, "message_id", None) or it.get("msg_id")

    if aksi == "ya":
        bukti = int(it.get("bukti") or 0)
        if bukti:
            _ubah_item(token, status=ST_TUNGGU_FOTO, oleh=nama,
                       oleh_tg=cb.from_user.id, selesai_at=db.now_str(),
                       next_at=_tambah_menit(db.now_str(), INGAT_FOTO_MENIT),
                       catatan="")
            _set_tunggu(cb.from_user.id, token)
            baru = _item(token) or it
            try:
                await cb.bot.edit_message_text(
                    chat_id=int(chat_id), message_id=int(msg_id),
                    text=render_item(baru), parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
            except Exception as exc:  # noqa: BLE001
                if "not modified" not in str(exc).lower():
                    print(f"[notice] edit tunggu-foto gagal: {exc}", flush=True)
            try:
                await cb.bot.send_message(
                    cb.from_user.id,
                    f"✅ Oke, tugas <b>{_label(baru)}</b> dicatat.\n\n"
                    "Sekarang kirim <b>foto buktinya</b> ke chat ini ya (1 foto cukup). "
                    "Fotonya nanti muncul di channel menggantikan pesan pertanyaan.",
                    parse_mode="HTML")
            except Exception as exc:  # noqa: BLE001
                print(f"[notice] DM minta foto gagal: {exc}", flush=True)
            await cb.answer("Sip — kirim foto buktinya ke bot")
            return

        # tanpa foto
        _ubah_item(token, status=ST_SELESAI, oleh=nama,
                   oleh_tg=cb.from_user.id, selesai_at=db.now_str(),
                   next_at="", catatan="")
        baru = _item(token) or it
        try:
            await cb.bot.edit_message_text(
                chat_id=int(chat_id), message_id=int(msg_id),
                text=render_item(baru), parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                print(f"[notice] edit selesai gagal: {exc}", flush=True)
        if baru.get("sasaran") == "toko":
            await _tutup_grup(cb.bot, baru)
        await cb.answer("Sip, sudah dicatat. Terima kasih!")
        return

    # belum
    if it.get("ulang") == "ulang30":
        target = _tambah_menit(db.now_str(), ULANG_MENIT)
        _ubah_item(token, next_at=target,
                   catatan=(f"\n\n⛔ <b>Belum</b> — dijawab {nama} · {_jam(db.now_str())}"
                            f"\n<i>Dikirim ulang pukul {_jam(target)}</i>"))
    else:
        target = ""
        _ubah_item(token,
                   catatan=(f"\n\n⛔ <b>Belum</b> — dijawab {nama} · {_jam(db.now_str())}"))
    baru = _item(token) or it
    try:
        await cb.bot.edit_message_text(chat_id=int(chat_id), message_id=int(msg_id),
                                       text=render_item(baru), parse_mode="HTML",
                                       reply_markup=keyboard_item(token, baru))
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc).lower():
            print(f"[notice] edit belum gagal: {exc}", flush=True)
    await cb.answer(f"Belum — dikirim ulang pukul {_jam(target)}" if target
                    else "Belum — dicatat.")


# ------------------------------------------------------------- bukti foto
async def _proses_foto(message: Message, bot: Bot) -> bool:
    """Teruskan foto bukti ke chat item. Return True kalau ditangani."""
    token = _ambil_tunggu(message.from_user.id)
    if not token:
        return False
    it = _item(token)
    if not it:
        _hapus_tunggu(message.from_user.id)
        return False

    emp = db.get_employee_by_tg(message.from_user.id)
    nama = (emp or {}).get("full_name") or message.from_user.full_name or "-"
    _ubah_item(token, status=ST_SELESAI, oleh=nama, selesai_at=db.now_str(),
               next_at="", catatan="", file_id=message.photo[-1].file_id)
    baru = _item(token) or it

    chat = int(baru.get("chat_id") or CHANNEL_ID)
    lama = baru.get("msg_id")

    # 1) Pesan pertanyaan dihapus.
    if lama:
        try:
            await bot.delete_message(chat, int(lama))
        except Exception as exc:  # noqa: BLE001
            print(f"[notice] hapus pertanyaan gagal: {exc}", flush=True)

    # 2) Satu pesan foto sebagai pengganti.
    kirim = None
    try:
        kirim = await bot.send_photo(chat, message.photo[-1].file_id,
                                     caption=caption_selesai(baru), parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001
        print(f"[notice] kirim foto gagal: {exc}", flush=True)
        # Fallback: kirim sebagai dokumen (foto besar ditolak Telegram).
        try:
            data = await _ambil_jpeg(None, message.photo[-1])
            if data:
                from aiogram.types import BufferedInputFile
                kirim = await bot.send_document(
                    chat, BufferedInputFile(data, filename="bukti.jpg"),
                    caption=caption_selesai(baru), parse_mode="HTML")
        except Exception as exc2:  # noqa: BLE001
            print(f"[notice] kirim dokumen gagal: {exc2}", flush=True)

    if kirim:
        _ubah_item(token, msg_id=int(kirim.message_id))
    _hapus_tunggu(message.from_user.id)
    if baru.get("sasaran") == "toko":
        await _tutup_grup(bot, baru)
    print(f"[notice] foto bukti {token} msg={getattr(kirim, 'message_id', None)}", flush=True)
    await message.answer("📸 Bukti sudah dikirim. Makasih ya!")
    return True


# Handler WAJIB didaftarkan sebelum handler foto lain (run.py: include terakhir).
@router.message(F.photo)
async def foto_masuk(message: Message) -> None:
    if not _ambil_tunggu(message.from_user.id):
        return                    # bukan untuk fitur ini -> biarkan handler lain
    ok = await _proses_foto(message, message.bot)
    if not ok:
        await message.answer("Tugas ini sudah tidak berlaku. Tidak ada yang dikirim.")


# ============================================================ wizard /tugas
LANGKAH = {1: "judul", 2: "pertanyaan", 3: "sasaran", 4: "tujuan",
           5: "ulang", 6: "bukti", 7: "waktu", 8: "ringkas"}


def _wiz_ambil(tg_id: int) -> Optional[Dict[str, Any]]:
    w = _baca()["wizard"].get(str(tg_id))
    return dict(w) if isinstance(w, dict) else None


def _wiz_simpan(tg_id: int, w: Dict[str, Any]) -> None:
    d = _baca()
    d["wizard"][str(tg_id)] = w
    _tulis(d)


def _wiz_hapus(tg_id: int) -> None:
    d = _baca()
    if d["wizard"].pop(str(tg_id), None) is not None:
        _tulis(d)


def _wiz_data(w: Dict[str, Any]) -> Dict[str, Any]:
    d = w.setdefault("data", {})
    d.setdefault("judul", "")
    d.setdefault("pertanyaan", "")
    d.setdefault("teks_selesai", TEKS_STATUS)
    d.setdefault("sasaran", "toko")
    d.setdefault("tujuan", "channel")
    d.setdefault("ulang", "ulang30")
    d.setdefault("bukti", 1)
    d.setdefault("waktu", "sekarang")
    d.setdefault("tanggal", "")
    d.setdefault("jam", "")
    return d


def _kb2(*baris: List[tuple]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=c) for t, c in b] for b in baris])


async def _wiz_tanya(target: Message, w: Dict[str, Any]) -> None:
    langkah = int(w.get("langkah") or 1)
    d = w.get("data") or {}
    if langkah == 1:
        await target.answer("📝 <b>Langkah 1/8</b>\nJudul tugasnya apa?\n"
                            "<i>Contoh: Sticky Note instruksi semalam</i>", parse_mode="HTML")
    elif langkah == 2:
        await target.answer("❓ <b>Langkah 2/8</b>\nPertanyaan yang nanti muncul di pesan?\n"
                            "<i>Contoh: Sudah siapkan Sticky Note sesuai instruksi?</i>",
                            parse_mode="HTML")
    elif langkah == 3:
        await target.answer("🎯 <b>Langkah 3/8</b>\nSasarannya ke siapa?",
                            parse_mode="HTML",
                            reply_markup=_kb2([("🏪 Per toko", "nt2:3:toko"),
                                               ("👤 Per karyawan", "nt2:3:karyawan")]))
    elif langkah == 4:
        await target.answer("📮 <b>Langkah 4/8</b>\nPesan dikirim ke mana?",
                            parse_mode="HTML",
                            reply_markup=_kb2([("📢 Channel", "nt2:4:channel"),
                                               ("💬 DM karyawan", "nt2:4:dm")]))
    elif langkah == 5:
        await target.answer("⏰ <b>Langkah 5/8</b>\nKalau tidak direspons?",
                            parse_mode="HTML",
                            reply_markup=_kb2([("🔁 Ulang 30 menit", "nt2:5:ulang30"),
                                               ("🚫 Abaikan", "nt2:5:abaikan")]))
    elif langkah == 6:
        await target.answer("📷 <b>Langkah 6/8</b>\nPerlu bukti gambar?",
                            parse_mode="HTML",
                            reply_markup=_kb2([("📷 Wajib foto", "nt2:6:1"),
                                               ("👍 Tanpa foto", "nt2:6:0")]))
    elif langkah == 7:
        await target.answer("🕘 <b>Langkah 7/8</b>\nKapan dikirim?",
                            parse_mode="HTML",
                            reply_markup=_kb2([("⚡ Sekarang", "nt2:7:sekarang"),
                                               ("🕘 Nanti / besok", "nt2:7:nanti")]))
    elif langkah == 8:
        await target.answer(_ringkas_job(_ringkas_dari_wizard(d)), parse_mode="HTML",
                            reply_markup=_kb2([("📤 Kirim", "nt2:kirim"),
                                               ("✖ Batal", "nt2:batal")]))


def _ringkas_dari_wizard(d: Dict[str, Any]) -> Dict[str, Any]:
    if d.get("waktu") == "sekarang":
        jadwal = db.now_wib().strftime("%Y-%m-%d %H:%M")
        tanggal = db.now_wib().strftime("%Y-%m-%d")
        jam = db.now_wib().strftime("%H:%M")
    else:
        tanggal = d.get("tanggal") or ""
        jam = d.get("jam") or ""
        jadwal = f"{tanggal} {jam}" if tanggal else "(belum diisi)"
    return {
        "judul": d.get("judul") or "-",
        "pertanyaan": d.get("pertanyaan") or "-",
        "sasaran": d.get("sasaran"),
        "tujuan": d.get("tujuan"),
        "ulang": d.get("ulang"),
        "bukti": d.get("bukti"),
        "jadwal": jadwal,
        "tanggal": tanggal,
        "jam": jam,
    }


def _norm_tanggal(teks: str) -> Optional[str]:
    teks = (teks or "").strip().lower()
    hari_ini = db.now_wib().date()
    if teks in ("besok", "tomorrow"):
        return (hari_ini + timedelta(days=1)).strftime("%Y-%m-%d")
    if teks in ("hari ini", "sekarang", "hariini"):
        return hari_ini.strftime("%Y-%m-%d")
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", teks)
    if m:
        try:
            date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return teks
        except ValueError:
            return None
    return None


def _norm_jam(teks: str) -> Optional[str]:
    teks = (teks or "").strip()
    m = re.match(r"^(\d{1,2})[:.](\d{2})$", teks)
    if not m:
        return None
    jam, menit = int(m.group(1)), int(m.group(2))
    if 0 <= jam <= 23 and 0 <= menit <= 59:
        return f"{jam:02d}:{menit:02d}"
    return None


def _admin(tg_id: int) -> Optional[Dict[str, Any]]:
    emp = db.get_employee_by_tg(tg_id)
    if not emp or emp.get("role") != "admin":
        return None
    return emp


@router.message(Command("tugas", "notice"))
async def cmd_tugas(message: Message) -> None:
    emp = _admin(message.from_user.id)
    if not emp:
        await message.answer("Perintah ini khusus Admin.")
        return
    _wiz_simpan(message.from_user.id,
                {"user": message.from_user.id, "langkah": 1,
                 "data": {}, "at": db.now_str()})
    w = _wiz_ambil(message.from_user.id)
    await _wiz_tanya(message, w or {"langkah": 1, "data": {}})


@router.callback_query(F.data == "admin:notice")
async def cb_admin_notice(cb: CallbackQuery, state: FSMContext) -> None:
    if not _admin(cb.from_user.id):
        await cb.answer("Khusus Admin.", show_alert=True)
        return
    _wiz_simpan(cb.from_user.id,
                {"user": cb.from_user.id, "langkah": 1,
                 "data": {}, "at": db.now_str()})
    w = _wiz_ambil(cb.from_user.id)
    await _wiz_tanya(cb.message, w or {"langkah": 1, "data": {}})
    await cb.answer()


@router.message()
async def wizard_teks(message: Message) -> None:
    """Tangkap teks HANYA untuk admin yang sedang menjalankan wizard."""
    w = _wiz_ambil(message.from_user.id)
    if not w:
        return
    if not message.text:
        return
    if (message.text or "").startswith("/"):
        return
    langkah = int(w.get("langkah") or 0)
    d = _wiz_data(w)
    teks = (message.text or "").strip()

    if langkah == 1:
        d["judul"] = teks
        w["langkah"] = 2
    elif langkah == 2:
        d["pertanyaan"] = teks
        w["langkah"] = 3
    elif langkah == 7 and d.get("waktu") == "nanti":
        if not d.get("tanggal"):
            tgl = _norm_tanggal(teks)
            if not tgl:
                await message.answer("Tanggalnya harus <code>YYYY-MM-DD</code> "
                                     "atau tulis <b>besok</b>.", parse_mode="HTML")
                return
            d["tanggal"] = tgl
            _wiz_simpan(message.from_user.id, w)
            await message.answer("Jam berapa? Tulis <code>HH:MM</code>, mis. "
                                 "<code>09:00</code>.", parse_mode="HTML")
            return
        jam = _norm_jam(teks)
        if not jam:
            await message.answer("Jamnya harus bentuk <code>HH:MM</code>, mis. "
                                 "<code>09:00</code>.", parse_mode="HTML")
            return
        d["jam"] = jam
        d["waktu"] = "nanti"
        w["langkah"] = 8
    else:
        return
    w["data"] = d
    _wiz_simpan(message.from_user.id, w)
    await _wiz_tanya(message, w)


@router.callback_query(F.data.startswith("nt2:"))
async def cb_wizard(cb: CallbackQuery) -> None:
    if not _admin(cb.from_user.id):
        await cb.answer("Khusus Admin.", show_alert=True)
        return
    bagian = (cb.data or "").split(":")
    aksi = bagian[1] if len(bagian) > 1 else ""

    if aksi == "batal":
        _wiz_hapus(cb.from_user.id)
        try:
            await cb.message.edit_text("✖ Dibatalkan — tidak ada yang dikirim.")
        except Exception:  # noqa: BLE001
            pass
        await cb.answer("Dibatalkan")
        return

    w = _wiz_ambil(cb.from_user.id)
    if not w:
        await cb.answer("Wizard sudah tidak aktif. Ketik /tugas lagi.", show_alert=True)
        return
    d = _wiz_data(w)

    if aksi == "kirim":
        if int(w.get("langkah") or 0) != 8:
            await cb.answer("Ringkasan belum siap.", show_alert=True)
            return
        r = _ringkas_dari_wizard(d)
        bukti = 1 if int(d.get("bukti") or 0) else 0
        token = job_baru(r["judul"], r["pertanyaan"], d.get("teks_selesai") or TEKS_STATUS,
                         sasaran=d.get("sasaran") or "toko",
                         tujuan=d.get("tujuan") or "channel",
                         ulang=d.get("ulang") or "ulang30",
                         bukti=bukti, tanggal=r["tanggal"], jam=r["jam"],
                         dibuat_oleh=(db.get_employee_by_tg(cb.from_user.id) or {})
                         .get("full_name") or "")
        _wiz_hapus(cb.from_user.id)
        if r["jadwal"] <= db.now_str():
            jumlah = await jalankan_job(cb.bot, token)
            teks = (f"📤 <b>Sudah dikirim</b> ke {jumlah} penerima.\n"
                    f"<i>Judul: {r['judul']}</i>")
        else:
            teks = (f"🕘 <b>Dijadwalkan</b> pukul {r['jadwal']}.\n"
                    f"<i>Judul: {r['judul']}</i>\n"
                    "Tidak perlu buka bot lagi — nanti terkirim sendiri.")
        try:
            await cb.message.edit_text(teks, parse_mode="HTML")
        except Exception:  # noqa: BLE001
            pass
        await cb.answer("Tersimpan")
        return

    if len(bagian) < 3:
        await cb.answer("Pilihan tidak dikenal.")
        return
    try:
        langkah = int(bagian[1])
    except ValueError:
        await cb.answer("Pilihan tidak dikenal.")
        return
    nilai = bagian[2]

    if langkah == 3:
        d["sasaran"] = nilai if nilai in SASARAN else "toko"
        w["langkah"] = 4
    elif langkah == 4:
        d["tujuan"] = nilai if nilai in TUJUAN else "channel"
        w["langkah"] = 5
    elif langkah == 5:
        d["ulang"] = nilai if nilai in ULANG else "ulang30"
        w["langkah"] = 6
    elif langkah == 6:
        d["bukti"] = 1 if str(nilai) in ("1", "ya", "foto") else 0
        w["langkah"] = 7
    elif langkah == 7:
        if nilai == "sekarang":
            d["waktu"] = "sekarang"
            d["tanggal"] = db.now_wib().strftime("%Y-%m-%d")
            d["jam"] = db.now_wib().strftime("%H:%M")
            w["langkah"] = 8
        else:
            d["waktu"] = "nanti"
            d["tanggal"] = ""
            d["jam"] = ""
            w["langkah"] = 7
            w["data"] = d
            _wiz_simpan(cb.from_user.id, w)
            await cb.answer()
            try:
                await cb.message.edit_text(
                    "📅 <b>Tanggal berapa?</b>\nTulis <code>YYYY-MM-DD</code> "
                    "(boleh tulis <b>besok</b>).", parse_mode="HTML")
            except Exception:  # noqa: BLE001
                pass
            return
    else:
        await cb.answer("Pilihan tidak dikenal.")
        return

    w["data"] = d
    _wiz_simpan(cb.from_user.id, w)
    await cb.answer()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await _wiz_tanya(cb.message, w)
