#!/usr/bin/env python3
"""Setup Wizard + panel konfigurasi web untuk Absensi Samudra v2.

Modul mandiri (tanpa bot.py / aiogram). Dipasang di api_server.py:

    import setup_wizard as wizard
    app.include_router(wizard.router)

Dua mode:
  * pemasangan  -> BOT_TOKEN masih kosong/placeholder; wajib kode pemasangan
                   dan hanya bisa dibuka dari jaringan lokal/loopback.
  * panel       -> sudah terpasang; wajib sesi dashboard atau ADMIN_PASS.

Semua nilai disimpan ke .env, tabel shops, dan tabel bonus_rules.
"""
from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

import database as db
import fitur
import web_ui

try:  # dashboard boleh tidak ada saat uji modul terpisah
    import dashboard_web as dashboard
except Exception:  # noqa: BLE001
    dashboard = None

try:  # pembaca metrik cabang lewat SSH (opsional)
    import pantau_cabang
except Exception:  # noqa: BLE001
    pantau_cabang = None

APP_DIR = Path(os.getenv("APP_DIR") or Path(__file__).resolve().parent)
ENV_FILE = APP_DIR / ".env"
COOKIE = "setup_sesi"
COOKIE_UMUR = 2 * 3600
SESI: dict[str, float] = {}
DRAFT: dict[str, dict[str, Any]] = {}
HASIL: dict[str, dict[str, Any]] = {}

router = APIRouter()

JARINGAN_LOKAL = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
)
JARINGAN_TS = ipaddress.ip_network("100.64.0.0/10")
POLA_TOKEN = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")
POLA_KODE_TOKO = re.compile(r"^[A-Z0-9_-]{2,20}$")
POLA_JAM = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")
BATAS_UANG = 10_000_000


# =====================================================================
# Util umum
# =====================================================================
def e(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def sensor(nilai: str, depan: int = 3, belakang: int = 3,
           tengah: int | None = None) -> str:
    """Samarkan nilai sensitif untuk ditampilkan di HTML.

    Nilai pendek tidak diberi petunjuk apa pun (selalu ``•••``). Untuk token
    dipakai ``depan=0`` sehingga muncul enam titik sebelum empat karakter akhir.
    """
    teks = str(nilai or "")
    try:
        depan = max(0, int(depan))
        belakang = max(0, int(belakang))
    except (TypeError, ValueError):
        depan, belakang = 3, 3
    if len(teks) < depan + belakang + 2:
        return "•••"
    if tengah is None:
        tengah = 6 if depan == 0 else 4
    try:
        jumlah_tengah = max(1, int(tengah))
    except (TypeError, ValueError):
        jumlah_tengah = 4
    awal = teks[:depan]
    akhir = teks[-belakang:] if belakang else ""
    return awal + ("•" * jumlah_tengah) + akhir


def _sensor_id(nilai: str) -> str:
    """Sensor ID Telegram dengan tiga titik di tengah (mis. 1898•••502)."""
    teks = str(nilai or "").strip()
    if not teks:
        return "-"
    depan = 5 if teks.startswith("-100") else 4
    return sensor(teks, depan, 3, tengah=3)


def _jam_ringkas(nilai: Any) -> str:
    teks = str(nilai or "").strip()
    return teks[:5] if len(teks) >= 5 else (teks or "-")


def _uang_ringkas(nilai: Any) -> str:
    try:
        angka = int(nilai or 0)
    except (TypeError, ValueError):
        return "-"
    return "Rp " + f"{angka:,}".replace(",", ".")


def _pesan(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def _jalankan(cmd: list[str], timeout: int = 5) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return 1, _pesan(exc)


def _env_file_values() -> dict[str, str]:
    """Baca .env tanpa mengubah os.environ (komentar tetap diabaikan)."""
    hasil: dict[str, str] = {}
    try:
        for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            if k:
                hasil[k] = v
    except OSError:
        pass
    return hasil


def _env_get(kunci: str, default: str = "") -> str:
    v = os.getenv(kunci)
    if v is not None and v != "":
        return v
    return _env_file_values().get(kunci, default)


def _service() -> str:
    return os.getenv("SERVICE") or "absensi-v2"


def belum_terpasang() -> bool:
    tok = (_env_get("BOT_TOKEN") or "").strip()
    return (not tok) or tok == "ISI_BOT_TOKEN_ANDA" or ":" not in tok


def _mode() -> str:
    return "pasang" if belum_terpasang() else "panel"


def _kode_pemasangan() -> str:
    v = (os.getenv("SETUP_KODE") or "").strip()
    if v:
        return v
    try:
        return (APP_DIR / ".setup-kode").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _kode_benar(kode: str) -> bool:
    asli = _kode_pemasangan()
    if not asli or not kode:
        return False
    return secrets.compare_digest(str(kode), asli)


def _sandi_benar(sandi: str) -> bool:
    asli = _env_get("ADMIN_PASS") or _env_get("ADMIN_TOKEN") or ""
    return bool(asli and sandi and secrets.compare_digest(str(sandi), asli))


def _ip_privat(ip: str) -> bool:
    ip = (ip or "").strip().strip("[]")
    if not ip:
        return False
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    ip = ip.split("%", 1)[0]
    try:
        alamat = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if alamat.is_loopback:
        return True
    if alamat.version == 4:
        return any(alamat in jaringan for jaringan in JARINGAN_LOKAL)
    return False


def _ip_klien(request: Request) -> str:
    return (request.client.host if request.client else "") or ""


def _akses_ip_ok(request: Request) -> bool:
    # Mode panel tidak dibatasi jaringan (sudah dilindungi sandi).
    return _mode() != "pasang" or _ip_privat(_ip_klien(request))


# =====================================================================
# IP / alamat
# =====================================================================
def _ip_dari_interfaces() -> tuple[list[str], list[str]]:
    lan: list[str] = []
    ts: list[str] = []
    rc, out = _jalankan(["ip", "-4", "-o", "addr", "show"], timeout=4)
    if rc == 0:
        for baris in out.splitlines():
            m = re.search(r"inet (\d{1,3}(?:\.\d{1,3}){3})/", baris)
            if not m:
                continue
            ip = m.group(1)
            try:
                alamat = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if alamat.is_loopback:
                continue
            if alamat in JARINGAN_TS:
                ts.append(ip)
            elif any(alamat in j for j in JARINGAN_LOKAL[:3]):
                lan.append(ip)
    return lan, ts


def _ip_tailscale() -> list[str]:
    daftar: list[str] = []
    rc, out = _jalankan(["tailscale", "ip", "-4"], timeout=4)
    if rc == 0:
        for baris in out.splitlines():
            ip = baris.strip()
            try:
                alamat = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if alamat.version == 4 and not alamat.is_loopback:
                daftar.append(ip)
    return daftar


def _ip_fallback() -> str:
    # Fallback stdlib: alamat lokal dengan trik koneksi UDP (tanpa kirim data).
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return ""


def daftar_ip() -> dict[str, list[str]]:
    lan, ts = _ip_dari_interfaces()
    for ip in _ip_tailscale():
        if ip not in ts:
            ts.append(ip)
    if not lan and not ts:
        ip = _ip_fallback()
        if ip:
            try:
                if ipaddress.ip_address(ip) in JARINGAN_TS:
                    ts.append(ip)
                else:
                    lan.append(ip)
            except ValueError:
                lan.append(ip)
    return {"lan": sorted(set(lan)), "tailscale": sorted(set(ts))}


def _ip_akses_bawaan(lan: str, port: str) -> str:
    """IP yang dipakai HP karyawan: dari .env bila masih ada di host ini,
    selain itu IP LAN utama hasil deteksi."""
    semua = set(daftar_ip()["lan"]) | set(daftar_ip()["tailscale"])
    for kunci in ("LOCAL_API_BASE_URL", "DASHBOARD_URL"):
        nilai = (os.getenv(kunci) or _env_file_values().get(kunci) or "").strip()
        m = re.match(r"^https?://([^/:]+)", nilai)
        if m and m.group(1) in semua:
            return m.group(1)
    return lan


def _ip_lan_utama() -> str:
    d = daftar_ip()
    if d["lan"]:
        return d["lan"][0]
    if d["tailscale"]:
        return d["tailscale"][0]
    return "127.0.0.1"


def _ip_ts_utama() -> str:
    d = daftar_ip()
    return d["tailscale"][0] if d["tailscale"] else _ip_lan_utama()


def _saran_cidr(ip: str) -> str:
    try:
        if ipaddress.ip_address(ip).version == 4:
            return ip.rsplit(".", 1)[0] + ".0/24"
    except ValueError:
        pass
    return ""


def _port_draft(d: dict[str, Any] | None = None) -> int:
    try:
        return int((d or {}).get("port") or _env_get("PORT", "8000") or 8000)
    except (TypeError, ValueError):
        return 8000


# =====================================================================
# Sesi & auth
# =====================================================================
def _bersihkan_sesi() -> None:
    sekarang = time.time()
    for tok, exp in list(SESI.items()):
        if exp < sekarang:
            SESI.pop(tok, None)


def _buat_sesi() -> str:
    _bersihkan_sesi()
    tok = secrets.token_urlsafe(24)
    SESI[tok] = time.time() + COOKIE_UMUR
    return tok


def _sesi_setup_ok(request: Request) -> bool:
    tok = request.cookies.get(COOKIE)
    if not tok:
        return False
    exp = SESI.get(tok)
    if not exp or exp < time.time():
        SESI.pop(tok, None)
        return False
    return True


def _sesi_dashboard_ok(request: Request) -> bool:
    if dashboard is None:
        return False
    try:
        return bool(dashboard._cek_sesi(request))
    except Exception:  # noqa: BLE001
        return False


def _punya_akses(request: Request) -> bool:
    return _sesi_setup_ok(request) or _sesi_dashboard_ok(request)


def _kunci(request: Request) -> str:
    tok = request.cookies.get(COOKIE)
    if tok and SESI.get(tok, 0) > time.time():
        return "s:" + tok
    if dashboard is not None:
        dtok = request.cookies.get(getattr(dashboard, "COOKIE", "absensi_sesi"))
        if dtok and _sesi_dashboard_ok(request):
            return "d:" + dtok
    return "tamu"


def _cookie_set(resp: Response, tok: str) -> None:
    resp.set_cookie(COOKIE, tok, httponly=True, samesite="lax",
                    max_age=COOKIE_UMUR, path="/")


# =====================================================================
# Draft isian
# =====================================================================
def _bentuk_cabang_dari_db(shops: list[dict[str, Any]]) -> list[dict[str, str]]:
    hasil: list[dict[str, str]] = []
    for s in shops:
        if str(s.get("shop_code") or "").upper() in ("TEMPAT_LAIN",):
            continue          # penanda "dari tempat lain", bukan cabang
        ip_ts, cidr = "", ""
        for bagian in str(s.get("ip_ranges") or "").split(","):
            bagian = bagian.strip()
            if not bagian:
                continue
            if "/" in bagian:
                cidr = cidr or bagian
            else:
                ip_ts = ip_ts or bagian
        host = ""
        m = re.match(r"^https?://([^/:]+)", str(s.get("agent_url") or ""))
        if m:
            host = m.group(1)
        hasil.append({
            "kode": str(s.get("shop_code") or ""),
            "nama": str(s.get("shop_name") or ""),
            "ip_lan": host,
            "ip_ts": ip_ts,
            "cidr": cidr,
        })
    return hasil


def _draft_baru() -> dict[str, Any]:
    env = _env_file_values()
    ambil = lambda k, d="": os.getenv(k) or env.get(k) or d  # noqa: E731
    lan = _ip_lan_utama()
    port = ambil("PORT", "8000") or "8000"
    try:
        shops = db.list_shops(aktif_saja=False)
    except Exception:  # noqa: BLE001
        shops = []
    try:
        aturan = db.get_bonus_rules() or {}
    except Exception:  # noqa: BLE001
        aturan = {}

    def jam(kunci: str, bawaan: str) -> str:
        v = str(aturan.get(kunci) or bawaan)
        return v[:5] if len(v) >= 5 else bawaan

    def uang(kunci: str, bawaan: int) -> str:
        try:
            return str(int(aturan.get(kunci) if aturan.get(kunci) is not None else bawaan))
        except (TypeError, ValueError):
            return str(bawaan)

    cabang = _bentuk_cabang_dari_db(shops)
    if not cabang:
        cabang = [{"kode": "TOKO1", "nama": "", "ip_lan": "", "ip_ts": "", "cidr": ""}]
    topologi = "2" if len(cabang) > 1 else "1"
    pertama = cabang[0]
    return {
        "nama_usaha": ambil("NAMA_USAHA", "Samudra Fotokopi & Percetakan"),
        "bot_url": ambil("BOT_URL", ""),
        "host": ambil("HOST", "0.0.0.0"),
        "port": port,
        "ip_akses": _ip_akses_bawaan(lan, port),
        "bot_token": "",
        "admin_tg_id": ambil("ADMIN_TG_ID", ""),
        "channel_id": ambil("CHANNEL_ID", ""),
        "test_mode": "1" if (ambil("TEST_MODE", "0").strip().lower() in
                             ("1", "true", "yes", "on")) else "0",
        "topologi": topologi,
        "kode_toko": pertama.get("kode") or "TOKO1",
        "nama_toko": pertama.get("nama") or "",
        "ip_jaringan": pertama.get("ip_ts") or _saran_cidr(lan),
        "url_absen": (shops[0].get("agent_url") if shops else f"http://{lan}:{port}"),
        "cabang": cabang,
        "bonus": {
            "cutoff_wd": jam("cutoff_wd", jam("cutoff_time", "08:00")),
            "cutoff_sun": jam("cutoff_sun", "09:00"),
            "early_bonus": uang("early_bonus", 5000),
            "early_bonus_sun": uang("early_bonus_sun", 6000),
            "first_bonus": uang("first_bonus", 5000),
            "second_bonus": uang("second_bonus", 4000),
            "third_bonus": uang("third_bonus", 3000),
            "window_start_wd": jam("window_start_wd", "07:30"),
            "window_end_wd": jam("window_end_wd", "08:30"),
            "window_start_sun": jam("window_start_sun", "07:30"),
            "window_end_sun": jam("window_end_sun", "09:30"),
        },
        "admin_token": "",
        "panel_token": "",
    }


def _draft(request: Request) -> dict[str, Any]:
    kunci = _kunci(request)
    if kunci not in DRAFT:
        DRAFT[kunci] = _draft_baru()
    return DRAFT[kunci]


# =====================================================================
# Telegram (read-only, urllib)
# =====================================================================
def _telegram(method: str, params: dict[str, Any] | None = None,
              token: str | None = None, timeout: int = 8) -> dict[str, Any]:
    tok = (token if token is not None else _env_get("BOT_TOKEN")).strip()
    if not tok or tok == "ISI_BOT_TOKEN_ANDA":
        raise RuntimeError("token bot belum diisi")
    data = urllib.parse.urlencode(params or {}).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{tok}/{method}", data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            raise RuntimeError(f"Telegram HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"jaringan Telegram: {exc.reason}") from exc
    except (TimeoutError, ValueError, OSError) as exc:
        raise RuntimeError(f"jaringan Telegram: {exc}") from exc


def _tg_gagal(j: dict[str, Any]) -> str:
    desc = str(j.get("description") or "permintaan ditolak Telegram")
    return f"gagal: {desc}"


def _token_draft(d: dict[str, Any] | None = None) -> str:
    tok = ((d or {}).get("bot_token") or "").strip()
    return tok or (_env_get("BOT_TOKEN") or "").strip()


def uji_token(token: str) -> dict[str, Any]:
    token = (token or "").strip()
    if not token:
        return {"ok": False, "pesan": "Token bot belum diisi."}
    if not POLA_TOKEN.match(token):
        return {"ok": False,
                "pesan": "Format token tidak valid. Contoh: 123456789:AA… (angka, titik dua, 30+ karakter)."}
    try:
        j = _telegram("getMe", token=token)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "pesan": f"gagal: {exc}"}
    if not j.get("ok"):
        return {"ok": False, "pesan": _tg_gagal(j)}
    r = j.get("result") or {}
    return {
        "ok": True,
        "id": r.get("id"),
        "username": r.get("username") or "",
        "nama": " ".join(x for x in (r.get("first_name"), r.get("last_name")) if x),
    }


def uji_channel(chat_id: str, token: str, bot_id: int | None = None) -> dict[str, Any]:
    chat_id = (chat_id or "").strip()
    if not chat_id:
        return {"ok": False, "pesan": "Channel ID belum diisi."}
    if not re.fullmatch(r"-?\d+", chat_id):
        return {"ok": False, "pesan": "Channel ID harus berupa angka (contoh: -1001234567890)."}
    try:
        j = _telegram("getChat", {"chat_id": chat_id}, token=token)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "pesan": f"gagal: {exc}"}
    if not j.get("ok"):
        return {"ok": False, "pesan": _tg_gagal(j)}
    r = j.get("result") or {}
    jenis = str(r.get("type") or "?")
    judul = r.get("title") or r.get("username") or "?"
    keluaran: dict[str, Any] = {
        "ok": True, "id": r.get("id"), "judul": judul, "jenis": jenis,
        "peringatan": "", "saran": "",
    }
    if bot_id:
        try:
            m = _telegram("getChatMember",
                          {"chat_id": chat_id, "user_id": bot_id}, token=token)
            if m.get("ok"):
                status = str((m.get("result") or {}).get("status") or "")
                if status not in ("administrator", "creator"):
                    keluaran["peringatan"] = (
                        f"Bot bukan admin channel (status: {status or '?'}). "
                        "Jadikan bot administrator agar bisa mengirim rekap.")
            else:
                keluaran["peringatan"] = "Status admin bot tidak bisa diperiksa: " + _tg_gagal(m)
        except Exception as exc:  # noqa: BLE001
            keluaran["peringatan"] = f"Status admin bot tidak bisa diperiksa: gagal: {exc}"
    if jenis in ("channel", "supergroup"):
        id_teks = str(r.get("id") or "")
        if not id_teks.startswith("-100"):
            keluaran["saran"] = "-100" + id_teks.lstrip("-")
    return keluaran


def deteksi_admin(token: str) -> dict[str, Any]:
    try:
        j = _telegram("getUpdates",
                      {"limit": "100", "timeout": "0",
                       "allowed_updates": '["message"]'}, token=token, timeout=10)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "pesan": f"gagal: {exc}"}
    if not j.get("ok"):
        kode = j.get("error_code")
        if kode == 409:
            return {"ok": False,
                    "pesan": "Bot sedang polling (409). Hentikan layanan dulu, "
                             "kirim ulang pesan ke bot, lalu coba lagi."}
        return {"ok": False, "pesan": _tg_gagal(j)}
    for upd in reversed(j.get("result") or []):
        pesan = upd.get("message") or {}
        chat = pesan.get("chat") or {}
        dari = pesan.get("from") or {}
        if chat.get("type") == "private" and dari.get("id") and not dari.get("is_bot"):
            nama = " ".join(x for x in (dari.get("first_name"), dari.get("last_name")) if x)
            return {"ok": True, "id": dari.get("id"), "nama": nama or "?",
                    "username": dari.get("username") or ""}
    return {"ok": False,
            "pesan": "Belum ada pesan privat. Kirim /start ke bot dari akun Telegram Anda, lalu coba lagi."}


# =====================================================================
# Validasi & simpan
# =====================================================================
def _ambil(form: Any, kunci: str, bawaan: str = "") -> str:
    v = form.get(kunci)
    if isinstance(v, list):
        v = v[0] if v else ""
    return str(v if v is not None else bawaan).strip()


def _parse_port(nilai: str) -> int | None:
    try:
        port = int(str(nilai).strip())
    except (TypeError, ValueError):
        return None
    return port if 1024 <= port <= 65535 else None


def _parse_jam(nilai: str) -> str | None:
    m = POLA_JAM.match((nilai or "").strip())
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh > 23 or mm > 59:
        return None
    return f"{hh:02d}:{mm:02d}:00"


def _parse_uang(nilai: str) -> int | None:
    teks = str(nilai or "").strip()
    if not teks:
        return 0
    digit = "".join(ch for ch in teks if ch.isdigit())
    if not digit:
        return None
    n = int(digit)
    return n if 0 <= n <= BATAS_UANG else None


def _ip_sah(nilai: str) -> bool:
    teks = (nilai or "").strip()
    if not teks:
        return False
    try:
        if "/" in teks:
            ipaddress.ip_network(teks, strict=False)
        else:
            ipaddress.ip_address(teks)
        return True
    except ValueError:
        return False


def _pastikan_db() -> None:
    """Pastikan skema inti + kolom bonus baru ada (aman dipanggil berulang)."""
    try:
        db.init_db(0)
    except Exception:  # noqa: BLE001
        pass
    for nama in ("init_cutoff_terpisah", "init_bonus_kedua", "init_shops"):
        fungsi = getattr(db, nama, None)
        if callable(fungsi):
            try:
                fungsi()
            except Exception:  # noqa: BLE001
                pass


def _simpan_bonus(d: dict[str, Any]) -> None:
    b = d["bonus"]
    _pastikan_db()
    db.simpan_aturan_bonus(
        cutoff_time=b["cutoff_wd"],
        cutoff_wd=b["cutoff_wd"],
        cutoff_sun=b["cutoff_sun"],
        early_bonus=int(b["early_bonus"]),
        early_bonus_sun=int(b["early_bonus_sun"]),
        first_bonus=int(b["first_bonus"]),
        second_bonus=int(b["second_bonus"]),
        third_bonus=int(b["third_bonus"]),
        window_start_wd=b["window_start_wd"],
        window_end_wd=b["window_end_wd"],
        window_start_sun=b["window_start_sun"],
        window_end_sun=b["window_end_sun"],
    )


def _url_dari_ip(ip: str, port: int) -> str:
    ip = (ip or "").strip()
    if ip.startswith(("http://", "https://")):
        return ip.rstrip("/")
    return f"http://{ip}:{port}"


def _simpan_shops(d: dict[str, Any]) -> list[str]:
    """Simpan toko dari wizard; toko aktif lain yang tidak lagi terdaftar
    dinonaktifkan (bukan dihapus) supaya riwayat absennya tetap utuh."""
    _pastikan_db()
    port = _port_draft(d)
    if d["topologi"] == "1":
        db.save_shop(d["kode_toko"], d["nama_toko"], d["url_absen"],
                     is_active=1, ip_ranges=d["ip_jaringan"])
        dipakai = {d["kode_toko"]} | {"TEMPAT_LAIN"}
    else:
        pusat = (d.get("ip_akses") or "").strip() or _ip_lan_utama()
        for row in d["cabang"]:
            if d["topologi"] == "2":
                url = _url_dari_ip(row.get("ip_lan") or "", port)
            else:
                url = f"http://{pusat}:{port}"
            penanda = ",".join(x for x in (row.get("ip_ts"), row.get("cidr")) if x)
            db.save_shop(row["kode"], row["nama"], url, is_active=1, ip_ranges=penanda)
        dipakai = {row["kode"] for row in d["cabang"]} | {"TEMPAT_LAIN"}

    nonaktif: list[str] = []
    for s in db.list_shops(aktif_saja=True):
        kode = str(s.get("shop_code") or "")
        if kode and kode not in dipakai:
            db.save_shop(kode, s.get("shop_name") or kode,
                         s.get("agent_url") or "", is_active=0,
                         ip_ranges=s.get("ip_ranges") or "")
            nonaktif.append(kode)
    return nonaktif


def _validasi_lengkap(d: dict[str, Any]) -> list[str]:
    galat: list[str] = []
    if not (d.get("nama_usaha") or "").strip():
        galat.append("Nama usaha belum diisi.")
    if _parse_port(str(d.get("port") or "")) is None:
        galat.append("Port harus angka 1024–65535.")
    token = _token_draft(d)
    if not token or not POLA_TOKEN.match(token):
        galat.append("Token bot belum valid (format 123456789:AA…).")
    channel = str(d.get("channel_id") or "").strip()
    if channel and not re.fullmatch(r"-?\d+", channel):
        galat.append("Channel ID harus angka.")
    if d.get("topologi") == "1":
        if not POLA_KODE_TOKO.match(d.get("kode_toko") or ""):
            galat.append("Kode toko tidak valid.")
        if not (d.get("nama_toko") or "").strip():
            galat.append("Nama toko belum diisi.")
        if not _ip_sah(d.get("ip_jaringan") or ""):
            galat.append("Jaringan IP toko tidak valid (contoh 192.168.1.0/24).")
    else:
        rows = d.get("cabang") or []
        if not rows:
            galat.append("Minimal satu cabang harus diisi.")
        kode: list[str] = []
        for i, row in enumerate(rows, 1):
            if not POLA_KODE_TOKO.match(row.get("kode") or ""):
                galat.append(f"Cabang {i}: kode toko tidak valid.")
            if not (row.get("nama") or "").strip():
                galat.append(f"Cabang {i}: nama toko belum diisi.")
            if d.get("topologi") == "2" and not _ip_sah(row.get("ip_lan") or ""):
                galat.append(f"Cabang {i}: IP LAN box tidak valid.")
            if not _ip_sah(row.get("ip_ts") or ""):
                galat.append(f"Cabang {i}: IP Tailscale box tidak valid.")
            if row.get("cidr") and not _ip_sah(row.get("cidr")):
                galat.append(f"Cabang {i}: CIDR WiFi tidak valid.")
            kode.append(str(row.get("kode") or "").upper())
        if len(kode) != len(set(kode)):
            galat.append("Ada kode toko yang ganda.")
    b = d.get("bonus") or {}
    for kunci, label in (("cutoff_wd", "Cutoff Sen–Sab"), ("cutoff_sun", "Cutoff Minggu"),
                         ("window_start_wd", "Jam buka Sen–Sab"),
                         ("window_end_wd", "Jam tutup Sen–Sab"),
                         ("window_start_sun", "Jam buka Minggu"),
                         ("window_end_sun", "Jam tutup Minggu")):
        if not _parse_jam(str(b.get(kunci) or "")):
            galat.append(f"{label} tidak valid (HH:MM).")
    for kunci in ("early_bonus", "early_bonus_sun", "first_bonus",
                  "second_bonus", "third_bonus"):
        if _parse_uang(str(b.get(kunci) or "")) is None:
            galat.append(f"Nominal {kunci} harus angka 0–10.000.000.")
    return galat


# =====================================================================
# Penulisan .env
# =====================================================================
def _format_env(kunci: str, nilai: Any) -> str:
    teks = str(nilai if nilai is not None else "")
    teks = teks.replace("\r", "").replace("\n", "").strip()
    if teks == "":
        return f"{kunci}="
    if any(ch in teks for ch in ' "#\'') or teks != teks.strip():
        aman = teks.replace("\\", "\\\\").replace('"', '\\"')
        return f'{kunci}="{aman}"'
    return f"{kunci}={teks}"


def _tulis_env(perubahan: dict[str, str]) -> str | None:
    """Perbarui .env sambil mempertahankan baris/komentar/kunci lain.

    Kembalikan nama berkas backup (atau None bila .env belum ada).
    """
    baris_lama: list[str] = []
    if ENV_FILE.exists():
        baris_lama = ENV_FILE.read_text(encoding="utf-8").splitlines()
        stempel = time.strftime("%Y%m%d-%H%M%S")
        cadangan = ENV_FILE.with_name(f".env.bak-{stempel}")
        shutil.copy2(ENV_FILE, cadangan)
    else:
        cadangan = None

    tersisa = dict(perubahan)
    keluaran: list[str] = []
    for raw in baris_lama:
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            kunci = line.split("=", 1)[0].strip()
            if kunci in perubahan:
                if kunci in tersisa:
                    keluaran.append(_format_env(kunci, tersisa.pop(kunci)))
                # duplikat kunci yang sudah diganti: buang
                continue
        keluaran.append(raw)

    while keluaran and keluaran[-1].strip() == "":
        keluaran.pop()
    if tersisa:
        if keluaran:
            keluaran.append("")
        for k, v in tersisa.items():
            keluaran.append(_format_env(k, v))
    isi = "\n".join(keluaran).rstrip() + "\n"

    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".env.tmp.", dir=str(ENV_FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(isi)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, ENV_FILE)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    for k, v in perubahan.items():
        os.environ[k] = str(v)
    return str(cadangan) if cadangan else None


def _perubahan_env(d: dict[str, Any]) -> dict[str, str]:
    port = _port_draft(d)
    lan = (d.get("ip_akses") or "").strip() or _ip_lan_utama()
    publik = _ip_ts_utama() or lan
    # Jangan menimpa nilai lama dengan string kosong.
    bot_url = d.get("bot_url") or _env_get("BOT_URL", "")
    admin_tg = d.get("admin_tg_id") or _env_get("ADMIN_TG_ID", "")
    channel = d.get("channel_id") or _env_get("CHANNEL_ID", "")
    perubahan: dict[str, str] = {
        "NAMA_USAHA": d.get("nama_usaha") or "",
        "BOT_URL": bot_url,
        "ADMIN_TG_ID": admin_tg,
        "CHANNEL_ID": channel,
        "HOST": d.get("host") or "0.0.0.0",
        "PORT": str(port),
        "LOCAL_API_BASE_URL": f"http://{lan}:{port}",
        "SERVER_PUBLIC_URL": f"http://{publik}:{port}",
        "DASHBOARD_URL": f"http://{lan}:{port}/dashboard",
        "TEST_MODE": "1" if str(d.get("test_mode")) == "1" else "0",
    }
    token = (d.get("bot_token") or "").strip()
    lama = (_env_get("BOT_TOKEN") or "").strip()
    if token:
        perubahan["BOT_TOKEN"] = token
    elif not lama or lama == "ISI_BOT_TOKEN_ANDA":
        perubahan["BOT_TOKEN"] = token
    if (d.get("admin_token") or "").strip():
        perubahan["ADMIN_PASS"] = d["admin_token"].strip()
        perubahan["ADMIN_TOKEN"] = ""   # kunci lama dibuang
    if (d.get("panel_token") or "").strip():
        perubahan["PANEL_TOKEN"] = d["panel_token"].strip()
    return perubahan


# =====================================================================
# Status
# =====================================================================
def _port_listen(port: int) -> bool:
    for berkas in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(berkas, encoding="utf-8") as fh:
                next(fh, None)
                for raw in fh:
                    bagian = raw.split()
                    if len(bagian) < 4:
                        continue
                    lokal = bagian[1]
                    if ":" not in lokal:
                        continue
                    try:
                        if int(lokal.rsplit(":", 1)[1], 16) != port:
                            continue
                    except ValueError:
                        continue
                    if bagian[3] == "0A":  # LISTEN
                        return True
        except (OSError, StopIteration):
            continue
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _status_db() -> dict[str, Any]:
    jalur = Path(getattr(db, "DB_PATH", str(APP_DIR / "absensi.db")))
    data: dict[str, Any] = {"ok": False, "path": str(jalur), "ukuran": 0,
                            "karyawan": 0, "toko": 0, "pesan": ""}
    if not jalur.exists():
        data["pesan"] = "gagal: berkas database belum ada"
        return data
    try:
        data["ukuran"] = jalur.stat().st_size
        with sqlite3.connect(f"file:{jalur}?mode=ro", uri=True, timeout=5) as conn:
            try:
                data["karyawan"] = conn.execute(
                    "SELECT COUNT(*) FROM employees").fetchone()[0]
            except sqlite3.Error:
                data["karyawan"] = 0
            try:
                data["toko"] = conn.execute(
                    "SELECT COUNT(*) FROM shops").fetchone()[0]
            except sqlite3.Error:
                data["toko"] = 0
        data["ok"] = True
    except Exception as exc:  # noqa: BLE001
        data["pesan"] = f"gagal: {exc}"
    return data


def _ukuran_manusia(n: int) -> str:
    v = float(n or 0)
    for satuan in ("B", "KB", "MB", "GB"):
        if v < 1024 or satuan == "GB":
            return f"{v:.0f} {satuan}" if satuan == "B" else f"{v:.1f} {satuan}"
        v /= 1024
    return f"{v:.1f} GB"


def status_data(token: str | None = None,
                channel_id: str | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {}
    rc, out = _jalankan(["systemctl", "is-active", _service()], timeout=5)
    status_layanan = (out.strip().splitlines() or ["tidak diketahui"])[0]
    d["layanan"] = {"nama": _service(), "status": status_layanan,
                    "ok": status_layanan == "active"}
    port = _port_draft()
    d["port"] = {"nomor": port, "listen": _port_listen(port)}
    d["python"] = f"{os.sys.version.split()[0]}"
    d["database"] = _status_db()
    d["ip"] = daftar_ip()
    tok = (token if token is not None else _env_get("BOT_TOKEN")).strip()
    hasil_bot = uji_token(tok)
    d["bot"] = hasil_bot
    chat_id = (channel_id if channel_id is not None
               else _env_get("CHANNEL_ID", "")).strip()
    if hasil_bot.get("ok") and chat_id:
        d["channel"] = uji_channel(chat_id, tok, hasil_bot.get("id"))
    elif not chat_id:
        d["channel"] = {"ok": False, "pesan": "gagal: channel belum diisi"}
    else:
        d["channel"] = {"ok": False,
                        "pesan": "gagal: token bot belum valid, channel tidak diuji"}
    d["waktu"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return d


def _ringkas_cek(d: dict[str, Any]) -> list[tuple[str, bool, str]]:
    tok = d.get("bot") or {}
    chan = d.get("channel") or {}
    dbd = d.get("database") or {}
    if tok.get("ok"):
        teks_token = f"OK — @{tok.get('username') or '?'} ({tok.get('nama') or '?'}, id {tok.get('id')})"
    else:
        teks_token = str(tok.get("pesan") or "gagal: token belum diuji")
    if chan.get("ok"):
        teks_chan = f"OK — {chan.get('judul')} ({chan.get('jenis')})"
        if chan.get("peringatan"):
            teks_chan += " — " + str(chan["peringatan"])
        if chan.get("saran"):
            teks_chan += f" — saran ID: {chan['saran']}"
    else:
        teks_chan = str(chan.get("pesan") or "gagal: channel belum diuji")
    if dbd.get("ok"):
        teks_db = (f"OK — {_ukuran_manusia(int(dbd.get('ukuran') or 0))}, "
                   f"{dbd.get('karyawan', 0)} karyawan, {dbd.get('toko', 0)} toko")
    else:
        teks_db = str(dbd.get("pesan") or "gagal: database tidak terbaca")
    return [
        ("Token bot", bool(tok.get("ok")), teks_token),
        ("Channel rekap", bool(chan.get("ok")), teks_chan),
        ("Database", bool(dbd.get("ok")), teks_db),
        ("Layanan", bool((d.get("layanan") or {}).get("ok")),
         f"{(d.get('layanan') or {}).get('status', '?')} ({_service()})"),
        ("Port", bool((d.get("port") or {}).get("listen")),
         f"port {d.get('port', {}).get('nomor', '?')} "
         f"{'mendengarkan' if (d.get('port') or {}).get('listen') else 'TIDAK mendengarkan'}"),
    ]


# =====================================================================
# CSS / JS / kerangka halaman
# =====================================================================
CSS = """
:root{color-scheme:dark;--bg:#070e1a;--bg2:#0b1424;--kartu:#0e1a2c;--kartu2:#122239;
--garis:#1d3350;--teks:#e8eff8;--redup:#a4b6ca;--samar:#7b8fa5;--teal:#2dd4bf;
--langit:#38bdf8;--ok:#34d399;--warn:#fbbf24;--bad:#fb7185;--r:16px}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;font-family:"Segoe UI",system-ui,-apple-system,Roboto,
sans-serif;font-size:15px;line-height:1.55;color:var(--teks);
background:radial-gradient(1000px 500px at 10% -10%,rgba(45,212,191,.13),transparent 60%),
radial-gradient(900px 450px at 100% 0%,rgba(56,189,248,.10),transparent 55%),
linear-gradient(180deg,var(--bg2),var(--bg));background-attachment:fixed}
a{color:var(--teal);text-decoration:none}a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:14px;
flex-wrap:wrap;padding:12px clamp(14px,3vw,28px);background:rgba(10,20,35,.86);
border-bottom:1px solid var(--garis);backdrop-filter:blur(14px)}
.brand{display:flex;align-items:center;gap:11px;min-width:0}
.brand-mark{display:grid;place-items:center;width:42px;height:42px;border-radius:12px;
background:linear-gradient(135deg,rgba(45,212,191,.22),rgba(56,189,248,.18));
border:1px solid rgba(45,212,191,.35);font-size:20px;flex:0 0 auto}
.brand-text{min-width:0}
header h1{margin:0;font-size:16px;line-height:1.2;font-weight:700;white-space:nowrap;
overflow:hidden;text-overflow:ellipsis;max-width:52vw}
.brand-text p{margin:2px 0 0;font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;
color:var(--samar);font-weight:700}
nav{display:flex;gap:6px;flex-wrap:wrap;margin-left:auto;align-items:center}
nav a.nav-back{display:none;color:var(--hijau, #5eead4);border-color:var(--garis)}
@media(max-width:900px){nav a.nav-back{display:inline-flex}}
nav a{display:inline-flex;padding:8px 13px;border:1px solid transparent;border-radius:999px;
color:var(--redup);font-size:13px;font-weight:600}
nav a:hover{background:var(--kartu2);color:var(--teks);border-color:var(--garis);
text-decoration:none}
nav a.on{background:var(--teal);color:#052029;border-color:transparent}
nav a.on:hover{background:var(--teal);color:#052029}
nav .nav-sep{width:1px;align-self:stretch;min-height:18px;background:var(--garis);margin:2px 4px}
main{width:100%;max-width:940px;margin:0 auto;padding:clamp(16px,3.5vw,30px)}
h2{margin:22px 0 10px;font-size:13px;letter-spacing:.1em;text-transform:uppercase;
color:var(--redup)}
h3{margin:0 0 8px;font-size:18px}
.kartu{background:linear-gradient(180deg,var(--kartu),var(--bg2));border:1px solid var(--garis);
border-radius:var(--r);padding:clamp(16px,3vw,26px);box-shadow:0 18px 44px -24px #000;
margin-bottom:18px}
.kepala{margin:0 0 18px}
.eyebrow{margin:0 0 5px;font-size:11px;font-weight:700;letter-spacing:.16em;
text-transform:uppercase;color:var(--teal)}
.judul{margin:0;font-size:clamp(21px,4vw,27px);letter-spacing:-.02em}
.sub{margin:6px 0 0;color:var(--samar);font-size:13.5px}
.stepper{display:flex;gap:0;margin:0 0 22px;overflow-x:auto;padding:2px 0}
.step{display:flex;align-items:center;gap:7px;flex:1 1 0;min-width:62px;color:var(--samar);
font-size:11.5px;font-weight:700;white-space:nowrap}
.step .n{display:grid;place-items:center;width:28px;height:28px;border-radius:50%;
border:1px solid var(--garis);background:var(--kartu);flex:0 0 auto;font-size:12px}
.step::after{content:"";height:1px;flex:1 1 auto;background:var(--garis);margin:0 5px}
.step:last-child::after{display:none}
.step.on .n{background:linear-gradient(135deg,var(--teal),var(--langit));color:#052029;
border-color:transparent}
.step.on{color:var(--teks)}
.step.lewat .n{border-color:rgba(45,212,191,.55);color:var(--teal)}
.step.lewat{color:var(--redup)}
.step a{color:inherit}
fieldset{border:0;padding:0;margin:0 0 16px}
legend{font-weight:700;margin-bottom:10px}
label{display:block;margin:0 0 6px;font-size:12.5px;font-weight:700;color:var(--redup);
letter-spacing:.02em}
input,select,textarea{width:100%;padding:11px 13px;border-radius:10px;border:1px solid var(--garis);
background:#0a1524;color:var(--teks);font:inherit;font-size:14.5px}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--teal);
box-shadow:0 0 0 3px rgba(45,212,191,.18)}
input[type=checkbox]{width:auto;accent-color:var(--teal)}
input[readonly]{color:var(--redup)}
.baris{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px}
.baris3{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-bottom:14px}
@media(max-width:640px){.baris,.baris3{grid-template-columns:1fr}header h1{max-width:60vw}
main{padding:14px}.kartu{padding:15px}.step span.lbl{display:none}}
.petunjuk{font-size:12.5px;color:var(--samar);margin:-2px 0 10px}
button,.tombol{display:inline-flex;align-items:center;justify-content:center;gap:7px;
padding:11px 17px;border-radius:10px;border:1px solid var(--garis);background:var(--kartu2);
color:var(--teks);font:inherit;font-size:13.5px;font-weight:700;cursor:pointer;
text-decoration:none;transition:.15s}
button:hover,.tombol:hover{border-color:var(--teal);background:#14304a;text-decoration:none}
button.utama,.tombol.utama{background:linear-gradient(135deg,var(--teal),var(--langit));
border-color:transparent;color:#052029}
button.utama:hover{filter:brightness(1.08)}
button.bahaya{border-color:rgba(251,113,133,.45);color:#fecdd3;background:rgba(251,113,133,.08)}
button.mini{padding:8px 11px;font-size:12.5px}
.aksi{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:18px}
.catatan{font-size:12.5px;color:var(--samar);margin-top:9px}
.flash{padding:11px 14px;border-radius:10px;margin:0 0 16px;font-size:13.5px;
border:1px solid var(--garis);background:var(--kartu2)}
.flash.ok{border-color:rgba(52,211,153,.45);background:rgba(52,211,153,.09);color:#bbf7d0}
.flash.err{border-color:rgba(251,113,133,.45);background:rgba(251,113,133,.09);color:#fecdd3}
.kode{background:#08111e;border:1px solid var(--garis);border-radius:10px;padding:11px 13px;
font-family:ui-monospace,Consolas,monospace;font-size:12.5px;overflow-x:auto;color:#d7fff9;
white-space:pre-wrap;word-break:break-all}
.info{display:grid;gap:8px;margin:10px 0 14px}
.info div{display:flex;gap:9px;flex-wrap:wrap;align-items:center;padding:8px 10px;
border:1px solid var(--garis);border-radius:9px;background:var(--kartu2);font-size:13px}
.info b{font-family:ui-monospace,Consolas,monospace;color:#d7fff9}
.pil{display:inline-flex;padding:3px 9px;border-radius:999px;font-size:11px;font-weight:700;
border:1px solid var(--garis);background:var(--kartu2);color:var(--redup)}
.pil.ok{border-color:rgba(52,211,153,.45);color:#bbf7d0;background:rgba(52,211,153,.1)}
.pil.bad{border-color:rgba(251,113,133,.45);color:#fecdd3;background:rgba(251,113,133,.1)}
.tabel{width:100%;border-collapse:collapse;font-size:13px}
.tabel th,.tabel td{padding:9px 8px;border-bottom:1px solid var(--garis);text-align:left;
vertical-align:middle}
.tabel th{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--samar)}
.tabel input{min-width:90px}
@media(max-width:640px){
.tabel-wrap{border:0;overflow:visible}
.tabel thead{display:none}
.tabel tr{display:grid;gap:9px;padding:12px;margin:0 0 10px;
border:1px solid var(--garis);border-radius:12px;background:var(--kartu2)}
.tabel td{display:block;border:0;padding:0}
.tabel td[data-label]::before{content:attr(data-label);display:block;font-size:11px;
letter-spacing:.07em;text-transform:uppercase;color:var(--samar);margin-bottom:4px}
.tabel td.kolom-hapus{text-align:right}
.tabel input{min-width:0}
}
.tabel-wrap{overflow-x:auto;margin:10px 0 12px;
border:1px solid var(--garis);border-radius:12px}
.radio{display:grid;gap:9px;margin:4px 0 16px}
.radio label{display:flex;gap:10px;align-items:flex-start;padding:12px 13px;border:1px solid var(--garis);
border-radius:11px;background:var(--kartu2);color:var(--teks);font-weight:600;margin:0;cursor:pointer}
.radio input{width:auto;margin-top:3px;accent-color:var(--teal)}
.radio small{display:block;color:var(--samar);font-weight:400;font-size:12px;margin-top:3px}
.hasil{font-size:13px;margin-top:10px;min-height:20px;color:var(--redup)}
.hasil.ok{color:#bbf7d0}.hasil.bad{color:#fecdd3}
.login-wrap{max-width:430px;margin:6vh auto}
.login-card{text-align:center}
.login-mark{font-size:42px;margin-bottom:8px}
.login-card h2{font-size:22px;text-transform:none;letter-spacing:-.01em;color:var(--teks);
margin:0 0 6px}
.login-card form{margin-top:18px;text-align:left}
.login-card button{width:100%;margin-top:12px}
.login-hint{font-size:12px;color:var(--samar);margin-top:14px}
.daftar-cek{list-style:none;padding:0;margin:10px 0}
.daftar-cek li{display:flex;gap:10px;align-items:flex-start;padding:9px 0;border-bottom:1px solid var(--garis);
font-size:13.5px}
.daftar-cek li:last-child{border-bottom:0}
.daftar-cek .ikon{flex:0 0 auto}
.foot{padding:18px;text-align:center;color:var(--samar);font-size:11.5px}
.kecil{font-size:12px;color:var(--samar)}
.ringkas{display:grid;gap:7px;margin:10px 0}
.ringkas div{display:flex;justify-content:space-between;gap:14px;padding:7px 0;
border-bottom:1px dashed var(--garis);font-size:13px}
.ringkas span:first-child{color:var(--samar)}
.ringkas span:last-child{text-align:right;word-break:break-word}
/* ---------- Status chip & kartu pengaturan (UI ramah awam) ---------- */
.chip{display:inline-flex;align-items:center;gap:9px;padding:10px 14px;border-radius:12px;
 border:1px solid var(--garis);background:var(--kartu2);font-size:13px;font-weight:700;
 color:var(--teks);line-height:1.35}
.chip .chip-ikon{font-size:16px;line-height:1}
.chip .bantu{display:block;font-size:11.5px;font-weight:400;color:var(--samar);margin-top:2px}
.chip.ok{border-color:rgba(52,211,153,.45);background:rgba(52,211,153,.09);color:#bbf7d0}
.chip.warn{border-color:rgba(251,191,36,.45);background:rgba(251,191,36,.09);color:#fde68a}
.chip.bad{border-color:rgba(251,113,133,.45);background:rgba(251,113,133,.09);color:#fecdd3}
.bantu{display:block;font-size:11.5px;color:var(--samar);font-weight:400;margin-top:2px}
.kartu-atur{padding:0;margin-bottom:0}
.kartu-atur+.kartu-atur{margin-top:0;border-radius:0;border-top:0}
.daftar-atur{display:flex;flex-direction:column;margin:0 0 20px}
.daftar-atur .kartu-atur:first-child{border-radius:var(--r) var(--r) 0 0}
.daftar-atur .kartu-atur:last-child{border-radius:0 0 var(--r) var(--r)}
.daftar-atur .kartu-atur+.kartu-atur{border-top:1px dashed var(--garis)}
.daftar-atur .kartu-atur .kaki{background:rgba(45,212,191,.03)}
.kartu-atur .dalam{display:flex;gap:14px;align-items:flex-start;padding:18px clamp(16px,3vw,22px)}
.kartu-atur .nomor{display:grid;place-items:center;flex:0 0 auto;width:30px;height:30px;
 border-radius:50%;background:rgba(45,212,191,.12);border:1px solid rgba(45,212,191,.35);
 color:var(--teal);font-size:13px;font-weight:700}
.kartu-atur .ikon-besar{font-size:28px;line-height:1;flex:0 0 auto}
.kartu-atur .isi-kartu{flex:1;min-width:0}
.kartu-atur .isi-kartu h3{margin:0 0 5px}
.kartu-atur .kaki{border-top:1px solid var(--garis);padding:12px clamp(16px,3vw,22px);
 display:flex;justify-content:flex-end}
.tombol-utama{background:linear-gradient(135deg,var(--teal),var(--langit));border-color:transparent;
 color:#052029;font-weight:700}
.tombol-utama:hover{filter:brightness(1.08);text-decoration:none}
details{border:1px solid var(--garis);border-radius:var(--r);background:var(--kartu2);
 margin-bottom:18px;overflow:hidden}
details>summary{cursor:pointer;font-weight:700;padding:12px 16px;background:var(--kartu)}
details>summary:hover{color:var(--teal)}
details .isi-details{padding:4px 16px 16px}
/* ---------- Kartu status 3 chip ---------- */
.baris-chip{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 18px}
.baris-chip .chip{flex:1 1 180px}
/* ---------- Toggle fitur opsional ---------- */
.grup-fitur{margin:0 0 18px}
.baris-fitur{display:flex;align-items:flex-start;gap:14px;padding:12px 14px;
 border:1px solid var(--garis);border-radius:12px;background:var(--kartu2);margin-bottom:9px}
.baris-fitur .ket{flex:1;min-width:0}
.baris-fitur .ket b{display:block;font-size:14px}
.baris-fitur .ket span{display:block;font-size:12.5px;color:var(--samar);margin-top:2px}
.baris-fitur.mati{opacity:.55}
.baris-fitur.anak{margin-left:18px}
.baris-komponen{display:flex;gap:10px;align-items:center;margin-bottom:10px}
.baris-komponen input{flex:1;min-width:0}
.baris-komponen .hapus-komponen{flex:0 0 auto}
.baris-fitur .selalu{font-size:11px;font-weight:700;padding:3px 9px;border-radius:999px;
 border:1px solid rgba(45,212,191,.45);color:var(--teal);background:rgba(45,212,191,.09);
 white-space:nowrap;align-self:center}
.switch{position:relative;display:inline-flex;flex:0 0 auto;align-items:center;
 cursor:pointer;margin:0}
.switch input{appearance:none;-webkit-appearance:none;width:42px;height:24px;margin:0;
 border-radius:999px;border:1px solid var(--garis);background:#0a1524;cursor:pointer;
 transition:.15s}
.switch input::before{content:"";position:absolute;top:3px;left:3px;width:18px;height:18px;
 border-radius:50%;background:var(--samar);transition:.15s}
.switch input:checked{background:var(--teal);border-color:transparent}
.switch input:checked::before{left:21px;background:#052029}
.switch input:focus-visible{outline:2px solid var(--langit);outline-offset:2px}
.switch input:disabled{cursor:not-allowed;opacity:.7}
"""

JS = r"""
(function(){
  function esc(s){return String(s==null?'':s);}
  function $(id){return document.getElementById(id);}
  function set(id,teks,ok){var el=$(id);if(!el)return;el.textContent=teks;el.className='hasil '+(ok?'ok':'bad');}
  function fd(obj){return Object.keys(obj).map(function(k){return encodeURIComponent(k)+'='+encodeURIComponent(obj[k]);}).join('&');}
  async function kirim(url,data){var r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:fd(data),credentials:'same-origin'});return await r.json();}
  function nilai(id){var el=$(id);return el?el.value:'';}
  function rupiah(n){n=String(n||'0').replace(/[^0-9]/g,'');if(!n)n='0';
    return 'Rp '+n.replace(/\B(?=(\d{3})+(?!\d))/g,'.');}
  window.WIZ={
    ujiToken:async function(){
      var t=nilai('bot_token');set('hasil-token','Menguji token…',true);
      try{var j=await kirim('/setup/uji/token',{token:t});
        if(j.ok){set('hasil-token','✅ @'+(j.username||'?')+' — '+(j.nama||'?')+' (id '+j.id+')',true);}
        else{set('hasil-token','❌ '+j.pesan,false);}
      }catch(e){set('hasil-token','❌ gagal: '+e,false);}
    },
    ambilBotUrl:async function(){
      var t=nilai('bot_token');set('hasil-token','Mengambil dari token…',true);
      try{var j=await kirim('/setup/uji/token',{token:t});
        if(j.ok&&j.username){var b=$('bot_url');if(b)b.value='https://t.me/'+j.username;
          set('hasil-token','✅ URL bot diisi: https://t.me/'+j.username,true);}
        else{set('hasil-token','❌ '+(j.pesan||'username tidak ada'),false);}
      }catch(e){set('hasil-token','❌ gagal: '+e,false);}
    },
    deteksiAdmin:async function(){
      var t=nilai('bot_token');set('hasil-admin','Mencari pesan terakhir…',true);
      try{var j=await kirim('/setup/uji/admin-id',{token:t});
        if(j.ok){var a=$('admin_tg_id');if(a)a.value=j.id;
          set('hasil-admin','✅ '+j.id+' — '+(j.nama||'?')+(j.username?' (@'+j.username+')':''),true);}
        else{set('hasil-admin','❌ '+j.pesan,false);}
      }catch(e){set('hasil-admin','❌ gagal: '+e,false);}
    },
    ujiChannel:async function(){
      var t=nilai('bot_token'),c=nilai('channel_id');
      set('hasil-channel','Menguji channel…',true);
      try{var j=await kirim('/setup/uji/channel',{token:t,channel_id:c});
        if(j.ok){var s='✅ '+j.judul+' ('+j.jenis+')';if(j.peringatan)s+='\\n⚠️ '+j.peringatan;
          if(j.saran)s+='\\nSaran ID yang benar: '+j.saran;
          set('hasil-channel',s,true);if(j.saran&&$('saran-channel')){$('saran-channel').textContent='Saran Channel ID: '+j.saran;}}
        else{set('hasil-channel','❌ '+j.pesan,false);}
      }catch(e){set('hasil-channel','❌ gagal: '+e,false);}
    },
    ujiBaris:async function(btn){
      var tr=btn.closest('tr'), kotak=tr?tr.querySelector('.hasil'):null;
      var ip=(btn.dataset.ssh||'').trim()||(btn.dataset.alt||'').trim();
      function tulis(t,ok){if(kotak){kotak.textContent=t;kotak.className='hasil kecil '+(ok?'ok':'bad');}}
      if(!ip){tulis('Isi IP Tailscale atau IP LAN dulu.',false);return;}
      tulis('Menguji SSH ke '+ip+'…',true);
      try{var j=await kirim('/setup/uji/ssh',{ip:ip});
        if(j.ok){tulis('✅ '+j.pesan,true);}else{tulis('❌ '+(j.pesan||'gagal'),false);}
      }catch(e){tulis('❌ gagal: '+e,false);}
    },
    perintahCabang:function(btn){
      var tr=btn.closest('tr'), kotak=tr?tr.querySelector('.hasil'):null;
      var inp=tr?tr.querySelector('[name=cabang_kode]'):null;
      var kode=(inp&&inp.value||'').trim().toUpperCase();
      if(!kode){if(kotak){kotak.textContent='Isi Kode cabang dulu.';kotak.className='hasil kecil bad';}return;}
      var cmd='curl -fsSL '+location.origin+'/setup/skrip-cabang -o pemasangan-cabang.sh && bash pemasangan-cabang.sh '+kode+' '+location.hostname;
      if(kotak){kotak.textContent=cmd;kotak.className='hasil kecil'}
      if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(cmd).then(function(){
        if(kotak){kotak.textContent=cmd+'  (tersalin)';}},function(){});}
    },
    ujiAbsen:async function(btn){
      var tr=btn.closest('tr'), kotak=tr?tr.querySelector('.hasil'):null;
      var ip=(btn.dataset.ip||'').trim();
      function tulis(t,ok){if(kotak){kotak.textContent=t;kotak.className='hasil kecil '+(ok?'ok':'bad');}}
      if(!ip){tulis('Isi IP LAN box dulu.',false);return;}
      tulis('Menguji http://'+ip+':8000/api/status …',true);
      try{var j=await kirim('/setup/uji/absen',{ip:ip});
        if(j.ok){tulis('✅ '+j.pesan,true);}else{tulis('❌ '+(j.pesan||'gagal'),false);}
      }catch(e){tulis('❌ gagal: '+e,false);}
    },
    ujiSsh:async function(){
      var ip=nilai('uji_ip');
      if(!ip){set('hasil-ssh','❌ Isi IP cabang dulu.',false);return;}
      set('hasil-ssh','Menguji SSH ke '+ip+'… (maks 12 detik)',true);
      try{var j=await kirim('/setup/uji/ssh',{ip:ip});
        if(j.ok){set('hasil-ssh','✅ '+j.pesan,true);}
        else{set('hasil-ssh','❌ '+(j.pesan||'gagal'),false);}
      }catch(e){set('hasil-ssh','❌ gagal: '+e,false);}
    },
    gantiToken:function(){var f=$('bot_token');if(!f)return;f.type='text';f.value='';f.focus();
      var c=$('ganti_token');if(c)c.value='1';var b=$('btn-ganti');if(b)b.style.display='none';},
    sandiAcak:function(){var f=$('admin_token');if(!f)return;var s='ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789';
      var a=new Uint8Array(32);if(window.crypto&&crypto.getRandomValues){crypto.getRandomValues(a);}
      else{for(var i=0;i<32;i++)a[i]=Math.floor(Math.random()*256);}
      var out='';for(var i=0;i<32;i++)out+=s[a[i]%s.length];f.value=out;f.type='text';f.focus();f.select();}
  };
  document.addEventListener('click',function(ev){
    var b=ev.target.closest('[data-copy]');
    if(b){var teks=b.getAttribute('data-copy')||'';var akhir=function(ok){var lama=b.textContent;
      b.textContent=ok?'✅ Tersalin':'❌ Gagal';setTimeout(function(){b.textContent=lama;},1400);};
      if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(teks).then(function(){akhir(true);},function(){akhir(false);});}
      else{try{var t=document.createElement('textarea');t.value=teks;document.body.appendChild(t);t.select();document.execCommand('copy');document.body.removeChild(t);akhir(true);}catch(e){akhir(false);}}
    }
    var hapus=ev.target.closest('.hapus-baris');
    if(hapus){
      var tr=hapus.closest('tr');var tb=tr&&tr.parentNode;
      var kode=tr?((tr.querySelector('[name=cabang_kode]')||{}).value||''):'';
      if(!confirm('Hapus baris '+(kode||'cabang')+' dari daftar?\n\n'+
        'Setelah tombol Simpan ditekan, toko itu akan DINONAKTIFKAN di server.\n'+
        'Data absen/bonus/kasbon tidak dihapus.'))return;
      if(tb&&tb.querySelectorAll('tr').length>1)tb.removeChild(tr);
    }
  });
  window.tambahBaris=function(){
    var tb=$('tubuh-cabang');if(!tb)return;
    var contoh=tb.querySelector('tr');if(!contoh)return;
    var baru=contoh.cloneNode(true);baru.querySelectorAll('input').forEach(function(i){i.value='';});tb.appendChild(baru);
  };
  window.toggleTopologi=function(){
    var p=document.querySelector('input[name=topologi]:checked');var v=p?p.value:'1';
    var satu=$('bagian-satu'),banyak=$('bagian-banyak'),tabel=$('tabel-cabang');
    if(satu)satu.style.display=v==='1'?'block':'none';
    if(banyak)banyak.style.display=v==='1'?'none':'block';
    if(tabel)tabel.className='tabel-wrap'+(v==='3'?' mode3':'');
    document.querySelectorAll('.kolom-lan').forEach(function(el){el.style.display=v==='2'?'':'none';});
  };
  function ringkasBonus(){
    var out=$('pratinjau-bonus');if(!out)return;
    var cw=nilai('cutoff_wd')||'08:00', cs=nilai('cutoff_sun')||'09:00';
    var ew=nilai('early_bonus')||'0', es=nilai('early_bonus_sun')||'0';
    var fb=nilai('first_bonus')||'0', sb=nilai('second_bonus')||'0',
        tb=nilai('third_bonus')||'0';
    var baris1='Sen–Sab: datang sebelum '+cw+' dapat '+rupiah(ew)+'.';
    var baris2='Minggu: datang sebelum '+cs+' dapat '+rupiah(es)+'.';
    var baris3='Peringkat: juara 1 '+rupiah(fb)+', juara 2 '+rupiah(sb)+
      ', juara 3 '+rupiah(tb)+'.';
    var teks=[baris1,baris2,baris3].join(String.fromCharCode(10));
    out.textContent=teks;
  }
  document.addEventListener('input',function(ev){
    if(ev.target&&/^(cutoff_wd|cutoff_sun|early_bonus|early_bonus_sun|first_bonus)$/.test(ev.target.id))ringkasBonus();
  });
  document.addEventListener('DOMContentLoaded',function(){toggleTopologi();ringkasBonus();
    var h=document.currentScript&&document.currentScript.closest('header');
    if(!h)h=document.querySelector('header');
    if(h){h.setAttribute('data-buka','0');
      var b=h.querySelector('.nav-toggle');
      if(b){b.addEventListener('click',function(){
        var o=h.getAttribute('data-buka')==='1';
        h.setAttribute('data-buka',o?'0':'1');
        b.setAttribute('aria-expanded',o?'false':'true');
      });}}
  });
})();
"""


def _kerangka(judul: str, isi: str, *, refresh: int | None = None,
              nav: bool = True) -> str:
    nama = _env_get("NAMA_USAHA", "Samudra Fotokopi & Percetakan")
    mode = _mode()
    tautan = _nav_setup(judul) if nav else ""
    meta = f'<meta http-equiv="refresh" content="{int(refresh)}">' if refresh else ""
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0b0f14">{meta}
<title>{e(judul)} — {e(nama)}</title><style>{CSS}{web_ui.TEMA_PI}</style></head><body>
<header><div class="brand"><span class="brand-mark">🧭</span>
<div class="brand-text"><h1>{e(nama)}</h1>
<p>{'Pemasangan awal' if mode == 'pasang' else 'Panel konfigurasi'}</p></div>
<button type="button" class="nav-toggle" aria-label="Buka menu"
 aria-expanded="false"><span>Menu</span></button></div>
{tautan}</header><main>{isi}</main>
<footer class="foot"><span>Absensi Samudra v2</span>
<span>{'Mode pemasangan' if mode == 'pasang' else 'Mode panel'} · setup wizard</span>
</footer><script>{JS}</script></body></html>"""


def _nav_setup(judul: str) -> str:
    """Navigasi TEKNISI vertikal berkelompok (ala Pi-hole Settings)."""
    def tautan(jalur: str, teks: str, aktif: bool) -> str:
        kelas = ' class="on"' if aktif else ""
        cur = ' aria-current="page"' if aktif else ""
        return f'<a{kelas} href="{jalur}"{cur}>{teks}</a>'

    langkah = "".join(
        tautan(f"/setup/langkah/{i}", f"{i}. {nama}", judul.startswith(f"Langkah {i}"))
        for i, nama in enumerate(
            ["Identitas", "Telegram", "Cabang", "Jam & Bonus"], 1)
    )
    grup_umum = (
        '<div class="nav-grup"><span class="judul">Umum</span>'
        + tautan("/dashboard", "🏠 Ringkasan", False)
        + tautan("/setup/pengaturan", "⚙️ Pengaturan Aplikasi",
                 judul.startswith("Pengaturan"))
        + tautan("/setup/terpasang", "📋 Ringkasan terpasang",
                 judul.startswith("Ringkasan"))
        + tautan("/setup/status", "🩺 Status sistem",
                 judul.startswith("Status"))
        + "</div>"
    )
    grup_langkah = (
        '<div class="nav-grup"><span class="judul">Checklist &amp; Tugas</span>'
        + langkah
        + tautan("/setup/komponen", "📋 Checklist tutup toko",
                 judul.startswith("Checklist"))
        + tautan("/setup/fitur", "🧩 Fitur opsional",
                 judul.startswith("Fitur"))
        + "</div>"
    )
    grup_aman = (
        '<div class="nav-grup"><span class="judul">Keamanan</span>'
        + tautan("/setup/langkah/5", "5. Keamanan",
                 judul.startswith("Langkah 5"))
        + "</div>"
    )
    grup_teknis = (
        '<div class="nav-grup nav-grup-teknisi"><span class="judul">Sistem</span>'
        + '<a href="/panel/sistem">🖥️ Sistem server</a>'
        + '<a href="/panel/log">📜 Log</a>'
        + '<a href="/panel/backup">💾 Backup</a>'
        + '<a href="/panel/db">🗄️ Database</a>'
        + '<a href="/panel/diagnosa">🩺 Diagnosa</a>'
        + '<a class="nav-exit" href="/setup/keluar">🚪 Keluar</a>'
        + "</div>"
    )
    return ('<nav aria-label="Navigasi teknisi">'
            + '<a class="nav-back" href="/dashboard">‹ Kembali ke dashboard</a>'
            + grup_umum + grup_langkah + grup_aman + grup_teknis + "</nav>")


def _flash(request: Request) -> str:
    ok = request.query_params.get("ok")
    err = request.query_params.get("err")
    if ok:
        return f'<div class="flash ok" role="status">✅ {e(ok)}</div>'
    if err:
        return f'<div class="flash err" role="alert">⚠️ {e(err)}</div>'
    return ""


def _stepper(aktif: int) -> str:
    """Penanda bagian; bisa diklik supaya admin bebas pindah bagian."""
    label = ["Identitas", "Telegram", "Cabang", "Jam & Bonus", "Keamanan"]
    bagian = []
    for i, nama in enumerate(label, 1):
        kelas = "step"
        if i == aktif:
            kelas += " on"
        elif i < aktif:
            kelas += " lewat"
        isi_n = str(i) if i >= aktif else "✓"
        bagian.append(f'<a class="{kelas}" href="/setup/langkah/{i}" '
                      f'title="Buka pengaturan {e(nama)}">'
                      f'<span class="n">{isi_n}</span>'
                      f'<span class="lbl">{e(nama)}</span></a>')
    return '<div class="stepper">' + "".join(bagian) + "</div>"


def _awal() -> str:
    """Halaman pertama setelah masuk: hub pengaturan bila sudah terpasang."""
    return "/setup/langkah/1" if _mode() == "pasang" else "/setup/pengaturan"


def _eyebrow(nomor: int) -> str:
    """Label kecil di atas judul: 'Langkah' saat memasang, 'Pengaturan' saat mengelola."""
    kata = "Langkah" if _mode() == "pasang" else "Pengaturan"
    return f'<p class="eyebrow">{kata} {nomor} dari 5</p>' 


def _hlm_login(pesan: str = "") -> str:
    mode = _mode()
    nama = _env_get("NAMA_USAHA", "Samudra Fotokopi & Percetakan")
    if mode == "pasang":
        judul = "Kode Pemasangan"
        sub = ("Masukkan kode pemasangan 8 karakter yang ditampilkan installer. "
               "Kode juga tersimpan di berkas <code>.setup-kode</code> pada server.")
        nama_input = "kode"
        label = "Kode pemasangan"
        tombol = "Buka wizard"
    else:
        judul = "Masuk Panel Konfigurasi"
        sub = "Masukkan sandi dashboard."
        nama_input = "sandi"
        label = "Sandi admin"
        tombol = "Masuk"
    flash = f'<div class="flash err" role="alert">⚠️ {e(pesan)}</div>' if pesan else ""
    isi = f"""<div class="login-wrap"><section class="kartu login-card">
<div class="login-mark">🧭</div><p class="eyebrow">Akses terbatas</p>
<h2>{e(judul)}</h2><p class="sub">{sub}</p>{flash}
<form method="post" action="/setup" class="login-form">
<label for="kunci">{e(label)}</label>
<input id="kunci" type="password" name="{nama_input}" autocomplete="current-password"
placeholder="{e(label)}" required autofocus>
<button class="utama" type="submit">{e(tombol)}</button></form>
{('<p class="flash ok">Konfigurasi baru saja diterapkan. Masuk dengan sandi admin '
  'yang Anda buat di langkah 5.</p>') if _selesai_segar() else ''}
<p class="login-hint">{e(nama)} · halaman ini hanya untuk pemilik/admin.</p>
</section></div>"""
    return _kerangka(judul, isi, nav=False)


def _ringkas_shops(d: dict[str, Any]) -> str:
    if d["topologi"] == "1":
        return (f"<div><span>Toko</span><span>{e(d['kode_toko'])} — "
                f"{e(d['nama_toko'])}</span></div>"
                f"<div><span>Jaringan IP</span><span>{e(d['ip_jaringan'])}</span></div>"
                f"<div><span>URL absen</span><span>{e(d['url_absen'])}</span></div>")
    baris = []
    for row in d.get("cabang") or []:
        detail = f"{e(row.get('kode'))} — {e(row.get('nama'))}"
        if row.get("ip_lan"):
            detail += f" · LAN {e(row.get('ip_lan'))}"
        if row.get("ip_ts"):
            detail += f" · TS {e(row.get('ip_ts'))}"
        if row.get("cidr"):
            detail += f" · {e(row.get('cidr'))}"
        baris.append(f"<div><span>Cabang</span><span>{detail}</span></div>")
    return "".join(baris)


def _form_step1(request: Request, d: dict[str, Any]) -> str:
    port = _port_draft(d)
    ips = daftar_ip()
    info = []
    for ip in ips["lan"]:
        info.append(f'<div><span class="pil">LAN</span><b>{e(ip)}</b>'
                    f'<span>{e(f"http://{ip}:{port}")}</span>'
                    f'<button type="button" class="mini" data-copy="{e(f"http://{ip}:{port}")}">Salin</button></div>')
    for ip in ips["tailscale"]:
        info.append(f'<div><span class="pil">Tailscale</span><b>{e(ip)}</b>'
                    f'<span>{e(f"http://{ip}:{port}")}</span>'
                    f'<button type="button" class="mini" data-copy="{e(f"http://{ip}:{port}")}">Salin</button></div>')
    if not info:
        info.append('<div><span class="pil bad">-</span> IP host tidak terdeteksi. '
                    'Isi alamat manual di bawah.</div>')
    bot_masked = ""
    lama = _env_get("BOT_TOKEN")
    if lama and lama != "ISI_BOT_TOKEN_ANDA" and ":" in lama:
        bot_masked = f'<p class="petunjuk">Token tersimpan: ••••••{e(lama[-6:])} (tidak ditampilkan penuh)</p>'
    isi = f"""<div class="kepala">{_eyebrow(1)}
<h1 class="judul">Identitas &amp; Alamat</h1>
<p class="sub">Nama usaha untuk judul dashboard dan alamat yang dipakai HP karyawan.</p></div>
{_stepper(1)}{_flash(request)}
<form method="post" action="/setup/langkah/1"><section class="kartu">
<div class="baris"><div><label for="nama_usaha">Nama usaha</label>
<input id="nama_usaha" name="nama_usaha" value="{e(d['nama_usaha'])}" required></div>
<div><label for="bot_url">URL bot Telegram</label>
<input id="bot_url" name="bot_url" value="{e(d['bot_url'])}"
placeholder="https://t.me/namabot"></div></div>
{bot_masked}
<h2>Alamat server</h2>
<div class="baris"><div><label for="host">Host listen</label>
<input id="host" name="host" value="{e(d['host'])}" placeholder="0.0.0.0"></div>
<div><label for="port">Port</label>
<input id="port" name="port" value="{e(d['port'])}" inputmode="numeric"
placeholder="8000" required></div></div>
<div><label for="ip_akses">IP untuk alamat absen/dashboard (dipakai HP karyawan)</label>
<input id="ip_akses" name="ip_akses" value="{e(d['ip_akses'])}" list="daftar-ip"
placeholder="192.168.1.10" required>
<datalist id="daftar-ip">{''.join(f'<option value="{e(x)}">' for x in ips["lan"] + ips["tailscale"])}</datalist>
<p class="petunjuk">Pilih IP yang satu jaringan dengan HP karyawan. Bila box punya
beberapa kabel jaringan, jangan pilih IP yang tidak bisa dijangkau HP.</p></div>
<p class="petunjuk">Port harus 1024–65535. Default 8000.</p>
<h2>IP host terdeteksi</h2>
<div class="info">{''.join(info)}</div>
<p class="petunjuk">Tailscale dipakai untuk menghubungkan box cabang ke server pusat.
HP karyawan memakai alamat LAN.</p>
</section><div class="aksi"><button class="utama" type="submit">Simpan &amp; Lanjut →</button>
<a class="tombol" href="/setup/terpasang">📋 Ringkasan terpasang</a>
<a class="tombol" href="/setup/pengaturan">✖ Batal</a></div></form>"""
    return _kerangka("Langkah 1 — Identitas", isi)


def _form_step2(request: Request, d: dict[str, Any]) -> str:
    lama = _env_get("BOT_TOKEN")
    tersimpan = ""
    if lama and lama != "ISI_BOT_TOKEN_ANDA" and ":" in lama:
        tersimpan = (f'<p class="petunjuk">Token tersimpan: <b>••••••{e(lama[-6:])}</b> — '
                     f'biarkan kosong bila tidak diganti.</p>')
    isi = f"""<div class="kepala">{_eyebrow(2)}
<h1 class="judul">Telegram</h1>
<p class="sub">Token bot, admin utama, dan channel rekap. Uji dulu sebelum lanjut.</p></div>
{_stepper(2)}{_flash(request)}
<form method="post" action="/setup/langkah/2"><section class="kartu">
<label for="bot_token">Token bot (dari @BotFather)</label>
<input id="bot_token" name="bot_token" type="password" autocomplete="new-password"
placeholder="123456789:AA…">{tersimpan}
<input type="hidden" id="ganti_token" name="ganti_token" value="">
<div class="aksi" style="margin-top:9px">
<button class="mini" type="button" id="btn-ganti" onclick="WIZ.gantiToken()">Ganti token</button>
<button class="mini" type="button" onclick="WIZ.ujiToken()">Uji Token</button>
<button class="mini" type="button" onclick="WIZ.ambilBotUrl()">Ambil dari token</button>
</div><div id="hasil-token" class="hasil"></div>
<h2>Admin utama</h2>
<div class="baris"><div><label for="admin_tg_id">Telegram ID admin</label>
<input id="admin_tg_id" name="admin_tg_id" value="{e(d['admin_tg_id'])}"
inputmode="numeric" placeholder="123456789"></div>
<div><label for="channel_id">Channel rekap</label>
<input id="channel_id" name="channel_id" value="{e(d['channel_id'])}"
placeholder="-1001234567890"></div></div>
<div class="aksi" style="margin-top:0">
<button class="mini" type="button" onclick="WIZ.deteksiAdmin()">Deteksi ID Otomatis</button>
<button class="mini" type="button" onclick="WIZ.ujiChannel()">Uji Channel</button>
</div>
<div id="hasil-admin" class="hasil"></div>
<div id="hasil-channel" class="hasil"></div>
<p id="saran-channel" class="petunjuk"></p>
<p class="petunjuk">Deteksi ID otomatis memakai getUpdates. Bila layanan sedang berjalan
dan muncul pesan 409, hentikan layanan dulu, kirim /start ke bot, lalu coba lagi.</p>
<h2>Mode uji</h2>
<label style="display:flex;gap:9px;align-items:flex-start;font-weight:400;color:var(--teks)">
<input type="checkbox" name="test_mode" value="1" style="margin-top:3px" {'checked' if d['test_mode'] == '1' else ''}>
<span>Tahan pesan channel ke <code>channel-tertahan.log</code> (tidak dikirim sungguhan)</span></label>
</section><div class="aksi"><button class="utama" type="submit">Simpan &amp; Lanjut →</button>
<a class="tombol" href="/setup/pengaturan">✖ Batal</a></div></form>"""
    return _kerangka("Langkah 2 — Telegram", isi)


def _kode_pusat(shops: list[dict[str, Any]]) -> str:
    """Kode toko yang box-nya server ini (agent_url menunjuk IP host ini)."""
    lokal = set(daftar_ip()["lan"]) | set(daftar_ip()["tailscale"]) | {"127.0.0.1"}
    for t in shops:
        # dua bentuk: baris DB (shop_code/agent_url) atau baris formulir (kode/ip_lan/ip_ts)
        kode = str(t.get("shop_code") or t.get("kode") or "").upper()
        if kode in ("", "TEMPAT_LAIN"):
            continue
        kandidat = [str(t.get("ip_lan") or ""), str(t.get("ip_ts") or "")]
        m = re.match(r"^https?://([^/:]+)", str(t.get("agent_url") or ""))
        if m:
            kandidat.append(m.group(1))
        if any(k and k in lokal for k in kandidat):
            return kode
    for t in shops:
        kode = str(t.get("shop_code") or "").upper()
        if kode.startswith("TOKO1"):
            return kode
    return ""


def _baris_cabang(row: dict[str, str], i: int, pusat: str = "") -> str:
    badge = ('<span class="pil ok" title="Server ini">PUSAT · server ini</span>'
             if pusat and str(row.get("kode") or "").upper() == pusat else "")
    return f"""<tr>
<td data-label="Kode"><input name="cabang_kode" value="{e(row.get('kode'))}" placeholder="TOKO{i}"></td>
<td data-label="Nama"><input name="cabang_nama" value="{e(row.get('nama'))}" placeholder="Nama cabang">{badge}</td>
<td class="kolom-lan" data-label="IP LAN box"><input name="cabang_ip_lan" value="{e(row.get('ip_lan'))}"
placeholder="192.168.1.10" inputmode="decimal"></td>
<td data-label="IP Tailscale box"><input name="cabang_ip_ts" value="{e(row.get('ip_ts'))}"
placeholder="100.64.1.10" inputmode="decimal"></td>
<td data-label="CIDR WiFi (opsional)"><input name="cabang_cidr" value="{e(row.get('cidr'))}"
placeholder="192.168.1.0/24"></td>
<td class="kolom-hapus" data-label="Aksi">
{'' if pusat and str(row.get("kode") or "").upper() == pusat else ""}<button type="button" class="mini uji-ssh" data-ssh="{e(row.get('ip_ts') or '')}"
 data-alt="{e(row.get('ip_lan') or '')}" onclick="WIZ.ujiBaris(this)">🔌 Uji SSH</button>
<button type="button" class="mini uji-absen" data-ip="{e(row.get('ip_lan') or row.get('ip_ts') or '')}"
 onclick="WIZ.ujiAbsen(this)">🌐 Uji absen</button>
<button type="button" class="mini" onclick="WIZ.perintahCabang(this)">📋 Perintah</button>
{'' if pusat and str(row.get("kode") or "").upper() == pusat else """<button type="button" class="mini bahaya hapus-baris" title="Hapus baris">✕ Hapus</button>"""}
<div class="hasil kecil" style="margin-top:6px"></div></td>
</tr>"""


def _form_step3(request: Request, d: dict[str, Any]) -> str:
    port = _port_draft(d)
    pusat = _ip_ts_utama() or (d.get("ip_akses") or "").strip() or _ip_lan_utama()
    contoh_kode = (d.get("cabang") or [{}])[0].get("kode") or "TOKO2"
    _, pubkey = kunci_pantau()
    cmd_pantau = (f"curl -fsSL http://{pusat}:{port}/setup/skrip-pantau "
                  f"-o pantau.sh && bash pantau.sh")
    # Tanpa argumen kode: skrip menanyakan sendiri ke pusat berdasarkan IP box.
    cmd = (f"curl -fsSL http://{pusat}:{port}/setup/skrip-cabang "
           f"-o pemasangan-cabang.sh && bash pemasangan-cabang.sh")
    pusat_kode = _kode_pusat(d.get("cabang") or [])
    baris = "".join(_baris_cabang(r, i, pusat_kode)
                    for i, r in enumerate(d.get("cabang") or [], 1))
    pilih = lambda v: "checked" if str(d.get("topologi")) == str(v) else ""  # noqa: E731
    isi = f"""<div class="kepala">{_eyebrow(3)}
<h1 class="judul">Cabang &amp; Topologi</h1>
<p class="sub">Tentukan di mana server ini dipasang dan bagaimana HP karyawan terhubung.</p></div>
{_stepper(3)}{_flash(request)}
<form method="post" action="/setup/langkah/3"><section class="kartu">
<div class="radio">
<label><input type="radio" name="topologi" value="1" {pilih('1')} onchange="toggleTopologi()">
<div><b>Server ini ada di toko (1 cabang)</b><small>Absensi langsung dari WiFi toko,
tanpa box tambahan.</small></div></label>
<label><input type="radio" name="topologi" value="2" {pilih('2')} onchange="toggleTopologi()">
<div><b>Server pusat + box agen di tiap cabang</b><small>Box cabang meneruskan absen
ke pusat lewat Tailscale. Paling umum untuk banyak cabang.</small></div></label>
<label><input type="radio" name="topologi" value="3" {pilih('3')} onchange="toggleTopologi()">
<div><b>Server pusat tanpa box agen</b><small>Semua jaringan cabang bisa dijangkau
langsung dari pusat.</small></div></label>
</div>

<div id="bagian-satu">
<h2>Toko tunggal</h2>
<div class="baris"><div><label for="kode_toko">Kode toko</label>
<input id="kode_toko" name="kode_toko" value="{e(d['kode_toko'])}" placeholder="TOKO1"></div>
<div><label for="nama_toko">Nama toko</label>
<input id="nama_toko" name="nama_toko" value="{e(d['nama_toko'])}"
placeholder="Samudra Cabang Utama"></div></div>
<div class="baris"><div><label for="ip_jaringan">Jaringan IP HP karyawan</label>
<input id="ip_jaringan" name="ip_jaringan" value="{e(d['ip_jaringan'])}"
placeholder="192.168.1.0/24"></div>
<div><label for="url_absen">URL absen</label>
<input id="url_absen" name="url_absen" value="{e(d['url_absen'])}"
placeholder="http://192.168.1.36:8000"></div></div>
<p class="petunjuk">Cukup isi CIDR jaringan WiFi toko. HP di jaringan itu dianggap
berada di toko.</p>
</div>

<div id="bagian-banyak" style="display:none">
<h2>Daftar cabang ({len(d.get("cabang") or [])} terdaftar)</h2>
<p class="petunjuk">Baris bertanda <b>PUSAT · server ini</b> adalah box tempat aplikasi
ini berjalan (toko pusat). Baris lain adalah cabang. Setiap cabang butuh IP LAN
box (dibuka HP karyawan) dan IP Tailscale box (dipakai pusat mengenali lokasi).</p>
<div class="tabel-wrap" id="tabel-cabang"><table class="tabel">
<thead><tr><th>Kode</th><th>Nama</th><th class="kolom-lan">IP LAN box</th>
<th>IP Tailscale box</th><th>CIDR WiFi tambahan</th><th></th></tr></thead>
<tbody id="tubuh-cabang">{baris}</tbody></table></div>
<div class="aksi" style="margin-top:0">
<button type="button" class="mini" onclick="tambahBaris()">+ Tambah cabang</button>
<button type="submit" class="mini utama" formaction="/setup/langkah/3">💾 Simpan daftar cabang</button></div>
<p class="petunjuk">Semua kolom bisa langsung diubah (termasuk cabang yang sudah
terdaftar), lalu tekan <b>Simpan daftar cabang</b>. <b>Uji SSH</b> menguji akses
pusat ke box cabang (butuh kunci dari <code>pantau.sh</code>), <b>Uji absen</b>
menguji halaman absen/agen cabang lewat HTTP.</p>
<p class="petunjuk"><b>IP LAN box</b>: alamat box cabang yang dibuka HP karyawan
(harus satu jaringan dengan WiFi cabang). <b>IP Tailscale box</b>: alamat box cabang
di Tailscale, dipakai pusat untuk mengenali bahwa permintaan datang dari cabang itu.
Kolom CIDR hanya perlu bila HP cabang memakai jaringan lain yang juga harus dianggap
sah. Contoh: kode <code>TOKO2</code>, LAN <code>192.168.10.5</code>,
Tailscale <code>100.64.1.10</code>.</p>
<h2>Perintah pasang box cabang</h2>
<p class="sub">Jalankan di box cabang yang baru (sebagai root), setelah Tailscale login.</p>
<div class="kode" id="perintah-cabang">{e(cmd)}</div>
<div class="aksi"><button type="button" class="mini" data-copy="{e(cmd)}">Salin perintah</button>
<a class="tombol mini" href="/setup/skrip-cabang">Unduh skrip</a></div>
<p class="catatan">Cara kerja: HP karyawan membuka alamat LAN box cabang. Box cabang
meneruskan permintaan ke server pusat, dan pusat mencatat bahwa absen datang dari
cabang tersebut lewat IP Tailscale box.</p>

<h2>Pantau box cabang (CPU, RAM, suhu)</h2>
<p class="sub">Setelah Tailscale tersambung di kedua sisi, jalankan satu perintah ini
di <b>tiap box cabang</b>. Skripnya hanya menambah satu kunci publik (dibatasi hanya
dari jaringan Tailscale) supaya pusat bisa membaca kondisi box — tanpa mengubah
password atau konfigurasi SSH.</p>
<div class="kode" id="perintah-pantau">{e(cmd_pantau)}</div>
<div class="aksi"><button type="button" class="mini" data-copy="{e(cmd_pantau)}">Salin perintah</button>
<a class="tombol mini" href="/setup/skrip-pantau">Unduh skrip</a></div>
<details style="margin:10px 0 4px"><summary class="petunjuk" style="cursor:pointer">
Lihat kunci publik pusat (untuk dipasang manual)</summary>
<div class="kode" style="margin-top:8px">{e(pubkey or "(kunci belum bisa dibuat — ssh-keygen tidak tersedia)")}</div>
</details>
<h3 style="margin-top:18px">Uji baca kondisi cabang</h3>
<div class="baris"><div><label for="uji_ip">IP Tailscale / IP LAN box cabang</label>
<input id="uji_ip" placeholder="100.64.1.10" inputmode="decimal"></div>
<div style="display:flex;align-items:flex-end"><button type="button" class="mini" onclick="WIZ.ujiSsh()">Uji SSH</button></div></div>
<div id="hasil-ssh" class="hasil"></div>
<p class="petunjuk">Bila tombol ini berhasil, bot juga bisa menampilkan kondisi cabang:
🛡️ Panel Admin → 🏬 Cabang → Pantau.</p>
</div>
</section><div class="aksi"><button class="utama" type="submit">Simpan &amp; Lanjut →</button>
<a class="tombol" href="/setup/pengaturan">✖ Batal</a></div></form>"""
    return _kerangka("Langkah 3 — Cabang", isi)


def _form_step4(request: Request, d: dict[str, Any]) -> str:
    b = d["bonus"]
    isi = f"""<div class="kepala">{_eyebrow(4)}
<h1 class="judul">Jam Kerja &amp; Bonus</h1>
<p class="sub">Aturan cutoff, jendela absen, dan nominal bonus. Semua bisa diubah lagi
kapan saja dari panel ini.</p></div>
{_stepper(4)}{_flash(request)}
<form method="post" action="/setup/langkah/4"><section class="kartu">
<h2>Hari Senin–Sabtu</h2>
<div class="baris3">
<div><label for="cutoff_wd">Cutoff bonus pagi</label>
<input id="cutoff_wd" name="cutoff_wd" value="{e(b['cutoff_wd'])}" placeholder="08:00"></div>
<div><label for="window_start_wd">Jam buka absen</label>
<input id="window_start_wd" name="window_start_wd" value="{e(b['window_start_wd'])}"
placeholder="07:30"></div>
<div><label for="window_end_wd">Jam tutup absen</label>
<input id="window_end_wd" name="window_end_wd" value="{e(b['window_end_wd'])}"
placeholder="08:30"></div></div>
<div class="baris3">
<div><label for="early_bonus">Bonus datang sebelum cutoff (Rp)</label>
<input id="early_bonus" name="early_bonus" value="{e(b['early_bonus'])}" inputmode="numeric"></div>
<div></div><div></div></div>
<h2>Hari Minggu</h2>
<div class="baris3">
<div><label for="cutoff_sun">Cutoff bonus pagi</label>
<input id="cutoff_sun" name="cutoff_sun" value="{e(b['cutoff_sun'])}" placeholder="09:00"></div>
<div><label for="window_start_sun">Jam buka absen</label>
<input id="window_start_sun" name="window_start_sun" value="{e(b['window_start_sun'])}"
placeholder="07:30"></div>
<div><label for="window_end_sun">Jam tutup absen</label>
<input id="window_end_sun" name="window_end_sun" value="{e(b['window_end_sun'])}"
placeholder="09:30"></div></div>
<div class="baris3">
<div><label for="early_bonus_sun">Bonus datang sebelum cutoff (Rp)</label>
<input id="early_bonus_sun" name="early_bonus_sun" value="{e(b['early_bonus_sun'])}" inputmode="numeric"></div>
<div></div><div></div></div>
<h2>Bonus peringkat (berlaku setiap hari)</h2>
<div class="baris3">
<div><label for="first_bonus">Juara 1 — paling pagi (Rp)</label>
<input id="first_bonus" name="first_bonus" value="{e(b['first_bonus'])}" inputmode="numeric"></div>
<div><label for="second_bonus">Juara 2 (Rp)</label>
<input id="second_bonus" name="second_bonus" value="{e(b['second_bonus'])}" inputmode="numeric"></div>
<div><label for="third_bonus">Juara 3 (Rp)</label>
<input id="third_bonus" name="third_bonus" value="{e(b['third_bonus'])}" inputmode="numeric"></div></div>
<p class="petunjuk">Bonus peringkat hanya diberikan kepada karyawan yang datang sebelum
cutoff hari itu. Juara ditentukan dari jam absen tersimpan (tanpa jendela detik).
Isi 0 bila bonus peringkat tidak dipakai.</p>
<h2>Pratinjau kalimat aturan</h2>
<div class="kode" id="pratinjau-bonus" style="white-space:pre-wrap"></div>
<p class="catatan">Format jam HH:MM. Nominal uang angka rupiah 0–10.000.000.
Pratinjau berubah otomatis saat Anda mengetik.</p>
</section><div class="aksi"><button class="utama" type="submit">Simpan &amp; Lanjut →</button>
<a class="tombol" href="/setup/pengaturan">✖ Batal</a></div></form>"""
    return _kerangka("Langkah 4 — Jam & Bonus", isi)


def _form_step5(request: Request, d: dict[str, Any]) -> str:
    lama_admin = _env_get("ADMIN_PASS") or _env_get("ADMIN_TOKEN")
    status_admin = ("Sandi saat ini tersimpan (tidak ditampilkan penuh)."
                    if lama_admin else "Belum ada sandi admin — isi sekarang.")
    b = d["bonus"]
    isi = f"""<div class="kepala">{_eyebrow(5)}
<h1 class="judul">Keamanan &amp; Terapkan</h1>
<p class="sub">Periksa ringkasan, lalu simpan konfigurasi dan jalankan layanan.</p></div>
{_stepper(5)}{_flash(request)}
<section class="kartu"><h2>Ringkasan</h2><div class="ringkas">
<div><span>Nama usaha</span><span>{e(d['nama_usaha'])}</span></div>
<div><span>URL bot</span><span>{e(d['bot_url'] or '-')}</span></div>
<div><span>Host / port</span><span>{e(d['host'])} : {e(d['port'])}</span></div>
<div><span>Admin Telegram ID</span><span>{e(d['admin_tg_id'] or '-')}</span></div>
<div><span>Channel</span><span>{e(d['channel_id'] or '-')}</span></div>
<div><span>Mode uji</span><span>{'AKTIF' if d['test_mode'] == '1' else 'nonaktif'}</span></div>
{_ringkas_shops(d)}
<div><span>Cutoff Sen–Sab</span><span>{e(b['cutoff_wd'][:5])}</span></div>
<div><span>Cutoff Minggu</span><span>{e(b['cutoff_sun'][:5])}</span></div>
<div><span>Bonus awal / terpagi</span><span>Rp {int(b['early_bonus']):,} / Rp {int(b['first_bonus']):,}</span></div>
</div><p class="catatan">Nilai di atas tersimpan pada formulir. Ringkasan ini
memakai isian terakhir yang berhasil disimpan per langkah.</p></section>
<form method="post" action="/setup/langkah/5"><section class="kartu">
<h2>Sandi akses</h2>
<div class="baris"><div><label for="admin_token">Sandi dashboard (ADMIN_TOKEN)</label>
<input id="admin_token" name="admin_token" type="text" autocomplete="new-password"
placeholder="Kosongkan bila tidak diganti">{'<p class="petunjuk">'+e(status_admin)+'</p>' if status_admin else ''}
</div><div style="align-self:end"><button type="button" class="mini" onclick="WIZ.sandiAcak()">
Buat sandi acak (32 karakter)</button></div></div>
<div><label for="panel_token">Token panel teknis (PANEL_TOKEN, opsional)</label>
<input id="panel_token" name="panel_token" type="text" autocomplete="new-password"
placeholder="Kosongkan bila tidak diganti"></div>
<p class="petunjuk">Nilai lama tidak pernah ditampilkan penuh. Sandi baru hanya
ditulis bila kolom diisi.</p>
</section><div class="aksi">
<button class="utama" type="submit" formaction="/setup/terapkan">💾 Simpan &amp; Jalankan</button>
<button type="submit">Simpan saja</button>
<a class="tombol" href="/setup/pengaturan">✖ Batal</a>
</div></form>"""
    return _kerangka("Langkah 5 — Terapkan", isi)


# =====================================================================
# Halaman status / selesai
# =====================================================================
def _tabel_cek(d: dict[str, Any]) -> str:
    baris = []
    for judul, ok, teks in _ringkas_cek(d):
        kelas = "pil ok" if ok else "pil bad"
        ikon = "✅" if ok else "❌"
        baris.append(f'<li><span class="ikon">{ikon}</span><div><b>{e(judul)}</b> '
                     f'<span class="{kelas}">{"OK" if ok else "gagal"}</span><br>'
                     f'<span class="kecil">{e(teks)}</span></div></li>')
    return '<ul class="daftar-cek">' + "".join(baris) + "</ul>"


def _halaman_status(request: Request, refresh: int | None = None) -> HTMLResponse:
    draft = _draft(request)
    d = status_data(_token_draft(draft), str(draft.get("channel_id") or ""))
    ips = d.get("ip") or {}
    daftar_ip_html = "".join(
        f'<div><span class="pil">LAN</span><b>{e(ip)}</b>'
        f'<span>{e(f"http://{ip}:{_port_draft()}")}</span></div>'
        for ip in ips.get("lan", [])
    ) + "".join(
        f'<div><span class="pil">Tailscale</span><b>{e(ip)}</b>'
        f'<span>{e(f"http://{ip}:{_port_draft()}")}</span></div>'
        for ip in ips.get("tailscale", [])
    )
    dash = _env_get("DASHBOARD_URL", "") or f"http://{_ip_lan_utama()}:{_port_draft()}/dashboard"
    bot = _env_get("BOT_URL", "")
    isi = f"""<div class="kepala"><p class="eyebrow">Diagnosa</p>
<h1 class="judul">Status Sistem</h1>
<p class="sub">Diperbarui {e(d.get('waktu'))} WIB. Halaman ini menyegarkan sendiri.</p></div>
{_flash(request)}
<section class="kartu"><h2>Checklist</h2>{_tabel_cek(d)}
<div class="ringkas" style="margin-top:14px">
<div><span>Python</span><span>{e(d.get('python'))}</span></div>
<div><span>Database</span><span>{e((d.get('database') or {}).get('path'))}</span></div>
<div><span>Ukuran DB</span><span>{e(_ukuran_manusia(int((d.get('database') or {}).get('ukuran') or 0)))}</span></div>
<div><span>Karyawan</span><span>{e((d.get('database') or {}).get('karyawan', 0))}</span></div>
<div><span>Toko</span><span>{e((d.get('database') or {}).get('toko', 0))}</span></div>
</div></section>
<section class="kartu"><h2>Alamat akses</h2><div class="info">{daftar_ip_html or '<div>IP tidak terdeteksi.</div>'}</div>
<div class="aksi"><a class="tombol" href="{e(dash)}">Buka dashboard</a>
{('<a class="tombol" href="'+e(bot)+'">Buka bot</a>') if bot else ''}
<a class="tombol" href="/setup/terpasang">📋 Ringkasan terpasang</a>
<a class="tombol" href="/setup/langkah/1">Kembali ke wizard</a></div></section>"""
    return HTMLResponse(_kerangka("Status Sistem", isi, refresh=refresh))


def _halaman_selesai(request: Request) -> HTMLResponse:
    draft = _draft(request)
    d = status_data(_token_draft(draft), str(draft.get("channel_id") or ""))
    nama = _env_get("NAMA_USAHA", "Samudra Fotokopi & Percetakan")
    dash = _env_get("DASHBOARD_URL", "") or f"http://{_ip_lan_utama()}:{_port_draft()}/dashboard"
    bot = _env_get("BOT_URL", "")
    siap = bool((d.get("layanan") or {}).get("ok")) and bool((d.get("port") or {}).get("listen"))
    isi = f"""<div class="kepala"><p class="eyebrow">Selesai</p>
<h1 class="judul">Konfigurasi Tersimpan</h1>
<p class="sub">Layanan dijalankan ulang dengan pengaturan baru
(butuh 15–30 detik). Halaman ini menyegarkan sendiri.</p></div>
<section class="kartu"><h2>Checklist hidup</h2>{_tabel_cek(d)}
<p class="catatan">Bila muncul pesan <i>halaman tidak dapat dibuka</i>, layanan masih
restart — tunggu ±20 detik lalu muat ulang halaman ini. Bila token/channel gagal,
buka kembali langkah 2 dan tekan Uji.</p>
<div class="aksi"><a class="tombol utama" href="/setup">Masuk panel konfigurasi</a>
<a class="tombol" href="{e(dash)}">Buka dashboard</a>
{('<a class="tombol" href="'+e(bot)+'">Buka bot</a>') if bot else ''}</div>
<p class="catatan">Panel konfigurasi memakai sandi admin (ADMIN_TOKEN) yang Anda buat
di langkah 5. Dashboard memakai sandi yang sama.</p></section>
<section class="kartu"><h2>Langkah berikutnya</h2>
<ol><li>Buka dashboard, tambahkan karyawan dan periksa data toko.</li>
<li>Uji absen dari HP yang terhubung WiFi toko.</li>
<li>Untuk cabang baru, unduh skrip dari langkah 3 dan jalankan di box cabang.</li>
<li>Simpan sandi admin di tempat aman. Berkas <code>.env</code> berisi rahasia.</li></ol>
<p class="catatan">Nama usaha: <b>{e(nama)}</b></p></section>"""
    return HTMLResponse(_kerangka("Selesai", isi, refresh=8))


# =====================================================================
# Ringkasan terpasang (baca saja)
# =====================================================================
def _ringkas_db(jumlah_toko: int | None = None) -> dict[str, Any]:
    """Baca berkas DB sekali untuk kartu Karyawan & database."""
    jalur = Path(getattr(db, "DB_PATH", str(APP_DIR / "absensi.db")))
    hasil: dict[str, Any] = {
        "ok": False, "path": str(jalur), "ukuran": 0,
        "karyawan_aktif": 0, "absen_hari_ini": 0, "toko": 0, "pesan": "",
    }
    if not jalur.exists():
        hasil["pesan"] = "tidak terbaca: berkas database belum ada"
        return hasil
    hari_ini = datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")
    try:
        hasil["ukuran"] = jalur.stat().st_size
        with sqlite3.connect(f"file:{jalur}?mode=ro", uri=True, timeout=5) as conn:
            hasil["karyawan_aktif"] = conn.execute(
                "SELECT COUNT(*) FROM employees WHERE is_active = 1").fetchone()[0]
            hasil["absen_hari_ini"] = conn.execute(
                "SELECT COUNT(*) FROM attendances WHERE work_date = ?",
                (hari_ini,)).fetchone()[0]
            hasil["toko"] = conn.execute(
                "SELECT COUNT(*) FROM shops").fetchone()[0]
        if jumlah_toko is not None:
            hasil["toko"] = int(jumlah_toko)
        hasil["ok"] = True
    except Exception as exc:  # noqa: BLE001
        hasil["pesan"] = "tidak terbaca: " + _pesan(exc)
    return hasil


def _data_terpasang() -> dict[str, Any]:
    """Kumpulkan semua data halaman ringkasan (panggilan berat maksimal 1x)."""
    token = (_env_get("BOT_TOKEN") or "").strip()
    token_ada = bool(token and token != "ISI_BOT_TOKEN_ANDA")
    channel_id = (_env_get("CHANNEL_ID") or "").strip()
    data: dict[str, Any] = {
        "token": token, "token_ada": token_ada,
        "channel_id": channel_id,
        "bot": {"ok": False, "pesan": ""},
        "channel": {"ok": False, "pesan": ""},
        "shops": [], "shops_ok": False, "shops_pesan": "",
        "bonus": {}, "bonus_ok": False, "bonus_pesan": "",
        "waktu": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    if token_ada:
        try:
            data["bot"] = uji_token(token)
        except Exception as exc:  # noqa: BLE001
            data["bot"] = {"ok": False, "pesan": f"gagal: {exc}"}
        if data["bot"].get("ok") and channel_id:
            try:
                data["channel"] = uji_channel(
                    channel_id, token, data["bot"].get("id"))
            except Exception as exc:  # noqa: BLE001
                data["channel"] = {"ok": False, "pesan": f"gagal: {exc}"}

    try:
        data["shops"] = db.list_shops(aktif_saja=False)
        data["shops_ok"] = True
    except Exception as exc:  # noqa: BLE001
        data["shops_pesan"] = _pesan(exc)

    try:
        data["bonus"] = db.get_bonus_rules()
        data["bonus_ok"] = True
    except Exception as exc:  # noqa: BLE001
        data["bonus_pesan"] = _pesan(exc)

    jumlah_toko = len(data["shops"]) if data["shops_ok"] else None
    data["database"] = _ringkas_db(jumlah_toko)

    rc, out = _jalankan(["systemctl", "is-active", _service()], timeout=5)
    status_layanan = ((out or "").strip().splitlines() or ["tidak diketahui"])[0]
    data["layanan"] = {"nama": _service(), "status": status_layanan,
                       "ok": status_layanan == "active"}
    port = _port_draft()
    data["port"] = {"nomor": port, "listen": _port_listen(port)}
    data["python"] = os.sys.version.split()[0]
    data["hostname"] = socket.gethostname()
    data["ip"] = daftar_ip()
    return data


def _halaman_terpasang(request: Request) -> HTMLResponse:
    d = _data_terpasang()
    token = d["token"]
    if d["token_ada"]:
        token_tampil = sensor(token, depan=0, belakang=4)
    else:
        token_tampil = "belum diisi"

    bot = d["bot"]
    if bot.get("ok"):
        bot_teks = (f"@{e(bot.get('username') or '?')} — "
                    f"{e(bot.get('nama') or '?')}")
    elif not d["token_ada"]:
        bot_teks = "belum diisi"
    else:
        bot_teks = "tidak bisa dihubungi"
        if bot.get("pesan"):
            bot_teks += f' <span class="kecil">({e(bot.get("pesan"))})</span>'

    admin_id = (_env_get("ADMIN_TG_ID") or "").strip()
    if admin_id:
        digit = len(re.sub(r"\D", "", admin_id))
        admin_teks = f"{e(_sensor_id(admin_id))} · {digit} digit"
    else:
        admin_teks = "belum diisi"

    if d["channel_id"]:
        channel_teks = e(_sensor_id(d["channel_id"]))
        chan = d["channel"]
        if chan.get("ok") and chan.get("judul"):
            channel_teks += f" · {e(chan.get('judul'))}"
        elif d["token_ada"] and not chan.get("ok") and chan.get("pesan"):
            channel_teks += f' <span class="kecil">({e(chan.get("pesan"))})</span>'
    else:
        channel_teks = "belum diisi"

    test_mode = "AKTIF" if str(_env_get("TEST_MODE", "0")).strip().lower() in (
        "1", "true", "yes", "on") else "nonaktif"
    test_kelas = "pil ok" if test_mode == "AKTIF" else "pil"

    nama_usaha = _env_get("NAMA_USAHA", "Samudra Fotokopi & Percetakan")
    bot_url = _env_get("BOT_URL", "") or "-"
    host_env = _env_get("HOST", "0.0.0.0") or "0.0.0.0"
    port_env = _env_get("PORT", "8000") or "8000"
    local_api = _env_get("LOCAL_API_BASE_URL", "") or "-"
    dash = (_env_get("DASHBOARD_URL", "")
            or f"http://{_ip_lan_utama()}:{_port_draft()}/dashboard")

    # Toko & cabang
    if d["shops_ok"]:
        # TEMPAT_LAIN hanya penanda "dari tempat lain", bukan cabang sungguhan.
        shops = [s for s in d["shops"]
                 if str(s.get("shop_code") or "").upper() != "TEMPAT_LAIN"]
        aktif = 0
        baris_toko = []
        for s in shops:
            try:
                aktif += 1 if int(s.get("is_active") or 0) == 1 else 0
            except (TypeError, ValueError):
                pass
            status_toko = "aktif" if str(s.get("is_active") or "0") == "1" else "nonaktif"
            kelas_toko = "pil ok" if status_toko == "aktif" else "pil"
            baris_toko.append(
                f'<tr><td data-label="Kode">{e(s.get("shop_code") or "-")}</td>'
                f'<td data-label="Nama">{e(s.get("shop_name") or "-")}'
                + (' <span class="pil ok">PUSAT</span>'
                   if str(s.get("shop_code") or "").upper() == _kode_pusat(shops)
                   else '') + '</td>'
                f'<td data-label="Status"><span class="{kelas_toko}">{status_toko}</span></td>'
                f'<td data-label="IP ranges">{e(s.get("ip_ranges") or "-")}</td>'
                f'<td data-label="Agent URL">{e(s.get("agent_url") or "-")}</td></tr>')
        if baris_toko:
            tabel_toko = (
                '<div class="tabel-wrap"><table class="tabel"><thead><tr>'
                '<th>Kode</th><th>Nama</th><th>Status</th><th>IP ranges</th>'
                '<th>Agent URL</th></tr></thead><tbody>'
                + "".join(baris_toko) + "</tbody></table></div>")
        else:
            tabel_toko = '<p class="petunjuk">Belum ada cabang tersimpan.</p>'
        toko_isi = (f'<p class="sub">{aktif} cabang aktif dari {len(shops)} tersimpan.</p>'
                    + tabel_toko)
    else:
        toko_isi = (f'<p class="petunjuk">Data cabang tidak terbaca: '
                    f'{e(d["shops_pesan"])}</p>')

    # Aturan jam & bonus
    b = d["bonus"] if d["bonus_ok"] else {}
    if d["bonus_ok"]:
        bonus_isi = f"""<div class="ringkas">
<div><span>Cutoff Sen–Sab</span><span>{e(_jam_ringkas(b.get("cutoff_wd")))}</span></div>
<div><span>Cutoff Minggu</span><span>{e(_jam_ringkas(b.get("cutoff_sun")))}</span></div>
<div><span>Jam buka Sen–Sab</span><span>{e(_jam_ringkas(b.get("window_start_wd")))}</span></div>
<div><span>Jam tutup Sen–Sab</span><span>{e(_jam_ringkas(b.get("window_end_wd")))}</span></div>
<div><span>Jam buka Minggu</span><span>{e(_jam_ringkas(b.get("window_start_sun")))}</span></div>
<div><span>Jam tutup Minggu</span><span>{e(_jam_ringkas(b.get("window_end_sun")))}</span></div>
<div><span>Bonus datang awal Sen–Sab</span><span>{e(_uang_ringkas(b.get("early_bonus")))}</span></div>
<div><span>Bonus datang awal Minggu</span><span>{e(_uang_ringkas(b.get("early_bonus_sun")))}</span></div>
<div><span>Bonus juara 1</span><span>{e(_uang_ringkas(b.get("first_bonus")))}</span></div>
<div><span>Bonus juara 2</span><span>{e(_uang_ringkas(b.get("second_bonus")))}</span></div>
<div><span>Bonus juara 3</span><span>{e(_uang_ringkas(b.get("third_bonus")))}</span></div>
</div>"""
    else:
        bonus_isi = (f'<p class="petunjuk">Aturan bonus tidak terbaca: '
                     f'{e(d["bonus_pesan"])}</p>')

    # Karyawan & database
    dbd = d["database"]
    if dbd.get("ok"):
        db_isi = f"""<div class="ringkas">
<div><span>Berkas DB</span><span>{e(dbd.get("path"))}</span></div>
<div><span>Ukuran</span><span>{e(_ukuran_manusia(int(dbd.get("ukuran") or 0)))}</span></div>
<div><span>Karyawan aktif</span><span>{e(dbd.get("karyawan_aktif", 0))}</span></div>
<div><span>Absen hari ini (WIB)</span><span>{e(dbd.get("absen_hari_ini", 0))}</span></div>
<div><span>Jumlah toko</span><span>{e(dbd.get("toko", 0))}</span></div>
</div>"""
    else:
        db_isi = (f'<p class="petunjuk">Database tidak terbaca: '
                  f'{e(dbd.get("pesan") or "tidak terbaca")}</p>')

    # Server
    layanan = d["layanan"]
    kelas_layanan = "pil ok" if layanan.get("ok") else "pil bad"
    ips = d["ip"]
    ip_html = "".join(
        f'<div><span class="pil">LAN</span><b>{e(ip)}</b></div>'
        for ip in ips.get("lan", [])) + "".join(
        f'<div><span class="pil">Tailscale</span><b>{e(ip)}</b></div>'
        for ip in ips.get("tailscale", []))
    if not ip_html:
        ip_html = '<div><span class="pil bad">-</span> IP tidak terdeteksi</div>'
    port = d["port"]
    port_kelas = "pil ok" if port.get("listen") else "pil bad"
    port_teks = "mendengarkan" if port.get("listen") else "TIDAK mendengarkan"
    server_isi = f"""<div class="ringkas">
<div><span>Nama layanan</span><span>{e(layanan.get("nama"))}</span></div>
<div><span>Status layanan</span><span><span class="{kelas_layanan}">{e(layanan.get("status"))}</span></span></div>
<div><span>Versi Python</span><span>{e(d.get("python"))}</span></div>
<div><span>Nama host</span><span>{e(d.get("hostname"))}</span></div>
<div><span>Port</span><span><span class="{port_kelas}">port {e(port.get("nomor"))} {e(port_teks)}</span></span></div>
</div>
<h2>Daftar IP</h2><div class="info">{ip_html}</div>"""

    isi = f"""<div class="kepala"><p class="eyebrow">Konfigurasi tersimpan</p>
<h1 class="judul">Ringkasan Terpasang</h1>
<p class="sub">Nilai sensitif disamarkan. Diperbarui {e(d.get("waktu"))} WIB.</p></div>
{_flash(request)}

<section class="kartu"><h2>Identitas &amp; akses</h2><div class="ringkas">
<div><span>Nama usaha</span><span>{e(nama_usaha)}</span></div>
<div><span>URL bot</span><span>{e(bot_url)}</span></div>
<div><span>Host : port</span><span>{e(host_env)} : {e(port_env)}</span></div>
<div><span>Alamat LAN / API</span><span>{e(local_api)}</span></div>
<div><span>Dashboard</span><span>{e(dash)}</span></div>
</div><div class="aksi"><a class="tombol" href="{e(dash)}">Buka dashboard</a>
<a class="tombol" href="/setup/status">Status layanan</a></div></section>

<section class="kartu"><h2>Telegram</h2><div class="ringkas">
<div><span>Token bot</span><span><span class="kode">{e(token_tampil)}</span></span></div>
<div><span>Bot</span><span>{bot_teks}</span></div>
<div><span>Admin ID</span><span>{admin_teks}</span></div>
<div><span>Channel ID</span><span>{channel_teks}</span></div>
<div><span>Mode uji</span><span><span class="{test_kelas}">{test_mode}</span></span></div>
</div><p class="petunjuk">Token dan ID tidak pernah ditampilkan utuh di halaman ini.</p></section>

<section class="kartu"><h2>Toko &amp; cabang</h2>{toko_isi}
<div class="aksi"><a class="tombol" href="/setup/langkah/3">Kelola cabang (Langkah 3)</a></div></section>

<section class="kartu"><h2>Aturan jam &amp; bonus</h2>{bonus_isi}
<div class="aksi"><a class="tombol" href="/setup/langkah/4">Ubah (Langkah 4)</a></div></section>

<section class="kartu"><h2>Karyawan &amp; database</h2>{db_isi}</section>

<section class="kartu"><h2>Server</h2>{server_isi}</section>

<div class="aksi"><a class="tombol" href="/setup/langkah/1">Kembali ke wizard</a>
<a class="tombol" href="/setup/status">Status layanan</a></div>"""
    return HTMLResponse(_kerangka("Ringkasan Terpasang", isi))


# =====================================================================
# Route: login
# =====================================================================
@router.get("/setup", response_class=HTMLResponse)
async def setup_awal(request: Request, kode: str | None = None):
    if not _akses_ip_ok(request):
        return HTMLResponse(_kerangka(
            "Akses ditolak",
            '<section class="kartu"><h1 class="judul">Akses ditolak</h1>'
            '<p class="sub">Halaman pemasangan hanya bisa dibuka dari jaringan lokal '
            '(10.x, 172.16–31.x, 192.168.x, 100.64–127.x) atau dari server itu sendiri. '
            'Buka lewat alamat LAN/Tailscale, bukan IP publik.</p></section>',
            nav=False), status_code=403)
    if kode is not None:
        if _mode() != "pasang":
            return RedirectResponse("/setup", status_code=303)
        if not _kode_benar(kode):
            return HTMLResponse(_hlm_login("Kode pemasangan salah."), status_code=401)
        tok = _buat_sesi()
        resp = RedirectResponse(_awal(), status_code=303)
        _cookie_set(resp, tok)
        return resp
    if _punya_akses(request):
        return RedirectResponse(_awal(), status_code=303)
    return HTMLResponse(_hlm_login())


@router.post("/setup")
async def setup_masuk(request: Request):
    if not _akses_ip_ok(request):
        return HTMLResponse(_hlm_login("Akses hanya dari jaringan lokal."),
                            status_code=403)
    form = await request.form()
    if _mode() == "pasang":
        kode = _ambil(form, "kode")
        if not _kode_benar(kode):
            return HTMLResponse(_hlm_login("Kode pemasangan salah."), status_code=401)
        tok = _buat_sesi()
        resp = RedirectResponse(_awal(), status_code=303)
        _cookie_set(resp, tok)
        return resp
    sandi = _ambil(form, "sandi")
    if not _sandi_benar(sandi):
        return HTMLResponse(_hlm_login("Sandi admin salah."), status_code=401)
    tok = _buat_sesi()
    resp = RedirectResponse(_awal(), status_code=303)
    _cookie_set(resp, tok)
    return resp


@router.get("/setup/keluar")
async def setup_keluar(request: Request):
    tok = request.cookies.get(COOKIE)
    if tok:
        SESI.pop(tok, None)
    resp = RedirectResponse("/setup", status_code=303)
    resp.delete_cookie(COOKIE, path="/")
    return resp


# =====================================================================
# Route: langkah
# =====================================================================
def _tolak_akses(request: Request, *, selesai: bool = False) -> Response | None:
    if not _akses_ip_ok(request):
        return HTMLResponse(_kerangka(
            "Akses ditolak",
            '<section class="kartu"><h1 class="judul">Akses ditolak</h1>'
            '<p class="sub">Halaman pemasangan hanya bisa dibuka dari jaringan lokal.</p>'
            '</section>', nav=False), status_code=403)
    if not _punya_akses(request) and not (selesai and _selesai_segar()):
        return RedirectResponse("/setup", status_code=303)
    return None


@router.get("/setup/langkah/{nomor}", response_class=HTMLResponse)
async def setup_langkah(request: Request, nomor: int):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    if nomor < 1 or nomor > 5:
        return RedirectResponse(_awal(), status_code=303)
    d = _draft(request)
    halaman = {1: _form_step1, 2: _form_step2, 3: _form_step3,
               4: _form_step4, 5: _form_step5}[nomor]
    try:
        return HTMLResponse(halaman(request, d))
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(_kerangka(
            "Galat halaman",
            f'<section class="kartu"><h1 class="judul">Halaman gagal dimuat</h1>'
            f'<p class="sub">gagal: {e(exc)}</p>'
            f'<div class="aksi"><a class="tombol" href="/setup/langkah/1">Kembali</a></div>'
            f'</section>'), status_code=200)


@router.post("/setup/langkah/{nomor}")
async def setup_simpan_langkah(request: Request, nomor: int):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    if nomor < 1 or nomor > 5:
        return RedirectResponse(_awal(), status_code=303)
    d = _draft(request)
    form = await request.form()
    try:
        if nomor == 1:
            _simpan_langkah1(d, form)
        elif nomor == 2:
            _simpan_langkah2(d, form)
        elif nomor == 3:
            _simpan_langkah3(d, form)
        elif nomor == 4:
            _simpan_langkah4(d, form)
        else:
            _simpan_langkah5(d, form)
    except _GalatForm as exc:
        return RedirectResponse(
            f"/setup/langkah/{nomor}?err=" + urllib.parse.quote(str(exc)),
            status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(
            f"/setup/langkah/{nomor}?err=" + urllib.parse.quote(f"gagal: {exc}"),
            status_code=303)
    pesan = {1: "Identitas tersimpan.", 2: "Pengaturan Telegram tersimpan.",
             3: "Data cabang tersimpan.", 4: "Aturan jam & bonus tersimpan.",
             5: "Keamanan tersimpan. Tekan Simpan & Jalankan untuk menerapkan."}[nomor]
    if nomor == 3 and d.get("nonaktif"):
        pesan += " Toko dinonaktifkan (tidak ada di daftar): " + ", ".join(d["nonaktif"]) + "." 
    # Saat mengelola (sudah terpasang), jangan memaksa pindah ke bagian
    # berikutnya — admin biasanya hanya mengubah satu pengaturan.
    tujuan = nomor if _mode() != "pasang" else (nomor + 1 if nomor < 5 else 5)
    return RedirectResponse(
        f"/setup/langkah/{tujuan}?ok=" + urllib.parse.quote(pesan), status_code=303)


class _GalatForm(Exception):
    """Kesalahan isian yang ditampilkan kembali ke pengguna."""


def _simpan_langkah1(d: dict[str, Any], form: Any) -> None:
    nama = _ambil(form, "nama_usaha")
    if not nama:
        raise _GalatForm("Nama usaha wajib diisi.")
    port = _parse_port(_ambil(form, "port"))
    if port is None:
        raise _GalatForm("Port tidak valid — gunakan angka 1024 sampai 65535.")
    host = _ambil(form, "host") or "0.0.0.0"
    ip_akses = _ambil(form, "ip_akses") or _ip_lan_utama()
    if not _ip_sah(ip_akses):
        raise _GalatForm("IP akses tidak valid. Pilih salah satu IP yang terdeteksi "
                         "atau isi manual, contoh 192.168.1.10.")
    bot_url = _ambil(form, "bot_url")
    if bot_url and not bot_url.startswith(("http://", "https://")):
        if bot_url.startswith("@"):
            bot_url = "https://t.me/" + bot_url[1:]
        elif not bot_url.startswith("t.me/"):
            bot_url = "https://t.me/" + bot_url
        else:
            bot_url = "https://" + bot_url
    d.update({"nama_usaha": nama, "port": str(port), "host": host,
              "ip_akses": ip_akses, "bot_url": bot_url})


def _simpan_langkah2(d: dict[str, Any], form: Any) -> None:
    ganti = _ambil(form, "ganti_token") in ("1", "on", "true", "ya")
    token = _ambil(form, "bot_token")
    lama = _env_get("BOT_TOKEN")
    ada_lama = bool(lama and lama != "ISI_BOT_TOKEN_ANDA" and ":" in lama)
    if token:
        if not POLA_TOKEN.match(token):
            raise _GalatForm("Format token tidak valid. Token bot berbentuk "
                             "angka: titik dua : lalu 30+ karakter.")
        d["bot_token"] = token
    elif ganti:
        raise _GalatForm("Anda menekan Ganti token, tetapi kolom token masih kosong.")
    elif not ada_lama:
        raise _GalatForm("Token bot wajib diisi pada pemasangan pertama.")
    admin = "".join(ch for ch in _ambil(form, "admin_tg_id") if ch.isdigit())
    channel = _ambil(form, "channel_id")
    if channel and not re.fullmatch(r"-?\d+", channel):
        raise _GalatForm("Channel ID harus angka, contoh -1001234567890.")
    d["admin_tg_id"] = admin
    d["channel_id"] = channel
    d["test_mode"] = "1" if form.get("test_mode") else "0"


def _simpan_langkah3(d: dict[str, Any], form: Any) -> None:
    topologi = _ambil(form, "topologi") or "1"
    if topologi not in ("1", "2", "3"):
        raise _GalatForm("Pilihan topologi tidak dikenal.")
    d["topologi"] = topologi
    if topologi == "1":
        kode = _ambil(form, "kode_toko").upper()
        nama = _ambil(form, "nama_toko")
        jaringan = _ambil(form, "ip_jaringan")
        url = _ambil(form, "url_absen")
        if not POLA_KODE_TOKO.match(kode):
            raise _GalatForm("Kode toko tidak valid: 2–20 karakter A–Z, 0–9, - atau _.")
        if not nama:
            raise _GalatForm("Nama toko wajib diisi.")
        if not _ip_sah(jaringan):
            raise _GalatForm("Jaringan IP tidak valid. Contoh: 192.168.1.0/24")
        if not url:
            url = f"http://{_ip_lan_utama()}:{_port_draft(d)}"
        d.update({"kode_toko": kode, "nama_toko": nama,
                  "ip_jaringan": jaringan, "url_absen": url,
                  "cabang": [{"kode": kode, "nama": nama, "ip_lan": "", "ip_ts": jaringan,
                              "cidr": jaringan if "/" in jaringan else ""}]})
        d["nonaktif"] = _simpan_shops(d)
        return

    kode_list = form.getlist("cabang_kode")
    nama_list = form.getlist("cabang_nama")
    lan_list = form.getlist("cabang_ip_lan")
    ts_list = form.getlist("cabang_ip_ts")
    cidr_list = form.getlist("cabang_cidr")
    jumlah = max(len(kode_list), len(nama_list), len(lan_list),
                 len(ts_list), len(cidr_list))
    rows: list[dict[str, str]] = []
    for i in range(jumlah):
        row = {
            "kode": (kode_list[i] if i < len(kode_list) else "").strip().upper(),
            "nama": (nama_list[i] if i < len(nama_list) else "").strip(),
            "ip_lan": (lan_list[i] if i < len(lan_list) else "").strip(),
            "ip_ts": (ts_list[i] if i < len(ts_list) else "").strip(),
            "cidr": (cidr_list[i] if i < len(cidr_list) else "").strip(),
        }
        if not any(row.values()):
            continue
        if not POLA_KODE_TOKO.match(row["kode"]):
            raise _GalatForm(f"Cabang {i + 1}: kode toko tidak valid "
                             "(2–20 karakter A–Z, 0–9, - atau _).")
        if not row["nama"]:
            raise _GalatForm(f"Cabang {i + 1}: nama toko wajib diisi.")
        if topologi == "2" and not _ip_sah(row["ip_lan"]):
            raise _GalatForm(f"Cabang {i + 1}: IP LAN box tidak valid.")
        if not _ip_sah(row["ip_ts"]):
            raise _GalatForm(f"Cabang {i + 1}: IP Tailscale box tidak valid.")
        if row["cidr"] and not _ip_sah(row["cidr"]):
            raise _GalatForm(f"Cabang {i + 1}: CIDR WiFi tambahan tidak valid.")
        rows.append(row)
    if not rows:
        raise _GalatForm("Minimal satu cabang harus diisi.")
    kode_semua = [r["kode"] for r in rows]
    if len(kode_semua) != len(set(kode_semua)):
        ganda = sorted({k for k in kode_semua if kode_semua.count(k) > 1})
        raise _GalatForm("Kode toko ganda: " + ", ".join(ganda))
    d["cabang"] = rows
    d["nonaktif"] = _simpan_shops(d)


def _simpan_langkah4(d: dict[str, Any], form: Any) -> None:
    b: dict[str, Any] = {}
    for kunci, label in (("cutoff_wd", "Cutoff Sen–Sab"), ("cutoff_sun", "Cutoff Minggu"),
                         ("window_start_wd", "Jam buka Sen–Sab"),
                         ("window_end_wd", "Jam tutup Sen–Sab"),
                         ("window_start_sun", "Jam buka Minggu"),
                         ("window_end_sun", "Jam tutup Minggu")):
        nilai = _parse_jam(_ambil(form, kunci))
        if not nilai:
            raise _GalatForm(f"{label} tidak valid. Gunakan format HH:MM, contoh 08:00.")
        b[kunci] = nilai
    for kunci, label in (("early_bonus", "Bonus datang awal"),
                         ("early_bonus_sun", "Bonus datang awal Minggu"),
                         ("first_bonus", "Bonus paling pagi"),
                         ("second_bonus", "Bonus juara 2"),
                         ("third_bonus", "Bonus juara 3")):
        nilai = _parse_uang(_ambil(form, kunci))
        if nilai is None:
            raise _GalatForm(f"{label} harus angka 0 sampai 10.000.000.")
        b[kunci] = nilai
    d["bonus"] = b
    _simpan_bonus(d)


def _simpan_langkah5(d: dict[str, Any], form: Any) -> None:
    admin = _ambil(form, "admin_token")
    panel = _ambil(form, "panel_token")
    if admin:
        if len(admin) < 4:
            raise _GalatForm("Sandi admin terlalu pendek (minimal 4 karakter).")
        d["admin_token"] = admin
    if panel:
        d["panel_token"] = panel


# =====================================================================
# Route: uji JSON
# =====================================================================
def _api_tolak(request: Request) -> JSONResponse | None:
    if not _akses_ip_ok(request):
        return JSONResponse({"ok": False, "pesan": "Akses hanya dari jaringan lokal."},
                            status_code=403)
    if not _punya_akses(request):
        return JSONResponse({"ok": False, "pesan": "Sesi tidak valid. Muat ulang /setup."},
                            status_code=401)
    return None


@router.post("/setup/uji/token")
async def setup_uji_token(request: Request):
    tolak = _api_tolak(request)
    if tolak:
        return tolak
    form = await request.form()
    token = _ambil(form, "token") or _token_draft(_draft(request))
    return JSONResponse(uji_token(token))


@router.post("/setup/uji/channel")
async def setup_uji_channel(request: Request):
    tolak = _api_tolak(request)
    if tolak:
        return tolak
    form = await request.form()
    d = _draft(request)
    token = _ambil(form, "token") or _token_draft(d)
    chat_id = _ambil(form, "channel_id") or str(d.get("channel_id") or "")
    if chat_id and not re.fullmatch(r"-?\d+", chat_id):
        return JSONResponse({"ok": False,
                             "pesan": "Channel ID harus angka (contoh: -1001234567890)."})
    info = uji_token(token)
    bot_id = info.get("id") if info.get("ok") else None
    if not info.get("ok"):
        return JSONResponse({"ok": False,
                             "pesan": "Token bot belum valid: " + str(info.get("pesan"))})
    return JSONResponse(uji_channel(chat_id, token, int(bot_id) if bot_id else None))


@router.post("/setup/uji/admin-id")
async def setup_uji_admin(request: Request):
    tolak = _api_tolak(request)
    if tolak:
        return tolak
    form = await request.form()
    token = _ambil(form, "token") or _token_draft(_draft(request))
    info = uji_token(token)
    if not info.get("ok"):
        return JSONResponse({"ok": False,
                             "pesan": "Token bot belum valid: " + str(info.get("pesan"))})
    return JSONResponse(deteksi_admin(token))


# =====================================================================
# Route: status, skrip, terapkan
# =====================================================================
@router.get("/setup/status", response_class=HTMLResponse)
async def setup_status(request: Request):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    try:
        return _halaman_status(request, refresh=15)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(_kerangka(
            "Status gagal",
            f'<section class="kartu"><h1 class="judul">Status gagal dibaca</h1>'
            f'<p class="sub">gagal: {e(exc)}</p></section>'),
            status_code=200)


@router.get("/setup/status.json")
async def setup_status_json(request: Request):
    tolak = _api_tolak(request)
    if tolak:
        return tolak
    try:
        draft = _draft(request)
        return JSONResponse(status_data(_token_draft(draft),
                                        str(draft.get("channel_id") or "")))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"gagal": f"gagal: {exc}"}, status_code=200)


@router.get("/setup/skrip-pantau")
async def setup_skrip_pantau(request: Request):
    """Skrip untuk box cabang, dengan kunci publik pusat sudah disisipkan.

    Sengaja TIDAK memerlukan sesi: box cabang baru menjalankannya lewat curl
    sebelum punya login apa pun. Isinya hanya skrip + kunci PUBLIK pusat, jadi
    aman dibagikan; kunci privat tidak pernah keluar dari server.
    """
    berkas = APP_DIR / "pemasangan-pantau.sh"
    if not berkas.exists():
        return Response("pemasangan-pantau.sh tidak ditemukan di folder aplikasi.\n",
                        media_type="text/plain; charset=utf-8", status_code=404)
    _, pub = kunci_pantau()
    if not pub:
        return Response("Kunci publik pusat belum bisa dibuat. Jalankan ssh-keygen "
                        "di server lalu buka ulang halaman ini.\n",
                        media_type="text/plain; charset=utf-8", status_code=200)
    try:
        isi = berkas.read_text(encoding="utf-8").replace("__PUBKEY__", pub)
    except OSError as exc:
        return Response(f"gagal membaca skrip: {exc}\n",
                        media_type="text/plain; charset=utf-8", status_code=200)
    return Response(isi, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="pantau.sh"'})


@router.post("/setup/uji/absen")
async def setup_uji_absen(request: Request):
    """Cek halaman absen/agen cabang lewat HTTP (tanpa SSH)."""
    tolak = _api_tolak(request)
    if tolak:
        return tolak
    form = await request.form()
    ip = _ambil(form, "ip")
    if not ip:
        return JSONResponse({"ok": False, "pesan": "IP cabang belum diisi."})
    d = _draft(request)
    port = _port_draft(d)

    def _baca(url: str) -> tuple[bool, str]:
        """Blocking; dijalankan di thread agar tidak membekukan event loop.

        Penting: bila IP yang diuji adalah server ini sendiri, memanggil HTTP
        secara blocking dari handler async akan deadlock (server tidak bisa
        menjawab permintaannya sendiri).
        """
        mulai = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "absensi-wizard"})
            with urllib.request.urlopen(req, timeout=5) as r:
                isi = r.read().decode("utf-8", "replace")
            ms = int((time.time() - mulai) * 1000)
            try:
                j = json.loads(isi)
            except ValueError:
                j = {}
            host = str((j or {}).get("host") or "-")
            app = str((j or {}).get("app") or "-")
            return True, f"{host} · {app} · {ms} ms"
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"[:120]

    galat = "tidak ada port yang dicoba"
    for p in dict.fromkeys((port, 8000)):
        ok, pesan = await asyncio.to_thread(_baca, f"http://{ip}:{p}/api/status")
        if ok:
            return JSONResponse({"ok": True, "pesan": f"{pesan} (port {p})"})
        galat = pesan
    return JSONResponse({"ok": False, "pesan": f"tidak menjawab ({galat})"})


@router.post("/setup/uji/ssh")
async def setup_uji_ssh(request: Request):
    """Uji baca metrik cabang lewat SSH dari wizard."""
    tolak = _api_tolak(request)
    if tolak:
        return tolak
    form = await request.form()
    ip = _ambil(form, "ip")
    if not ip:
        return JSONResponse({"ok": False, "pesan": "IP cabang belum diisi."})
    if pantau_cabang is None:
        return JSONResponse({"ok": False, "pesan": "Modul pantau_cabang.py tidak ada."})
    _, pub = kunci_pantau()
    if not pub:
        return JSONResponse({"ok": False,
                             "pesan": "Kunci pantau belum dibuat (ssh-keygen gagal)."})
    hasil = pantau_cabang.baca(ip)
    if not hasil.get("ok"):
        pesan = str(hasil.get("pesan") or "gagal")
        if "Permission denied" in pesan or "publickey" in pesan:
            pesan += (" — kunci pusat belum terpasang di box itu. Jalankan "
                      "perintah pantau.sh dari bagian 'Pantau box cabang' di halaman ini.")
        return JSONResponse({"ok": False, "pesan": pesan})
    d = hasil["data"] or {}
    ram, disk = d.get("ram") or {}, d.get("disk") or {}
    suhu = d.get("suhu")
    return JSONResponse({
        "ok": True,
        "pesan": (f"{d.get('host')} · suhu {suhu if suhu is not None else 'n/a'}°C · "
                  f"CPU {(d.get('cpu') or 0):.0f}% · RAM {(ram.get('persen') or 0):.0f}% · "
                  f"disk {(disk.get('persen') or 0):.0f}%"),
        "data": d,
    })


@router.get("/setup/kode-cabang")
async def setup_kode_cabang(request: Request, ip: str = ""):
    """Tentukan kode cabang dari IP box (dipakai skrip pemasangan otomatis).

    Tanpa sesi: box cabang baru memanggil ini sebelum punya login. Tidak
    membocorkan data karyawan — hanya kode & nama toko yang cocok.
    """
    kandidat: list[str] = []
    for bagian in re.split(r"[,\s]+", (ip or "").strip()):
        if bagian:
            kandidat.append(bagian)
    klien = _ip_klien(request)
    if klien and klien not in kandidat:
        kandidat.append(klien)
    try:
        shops = db.list_shops(aktif_saja=True)
    except Exception:  # noqa: BLE001
        shops = []
    for alamat in kandidat:
        for t in shops:
            kode = str(t.get("shop_code") or "").upper()
            if kode in ("", "TEMPAT_LAIN"):
                continue
            try:
                if db.ip_di_lokasi(alamat, t):
                    return JSONResponse({"ok": True, "kode": kode,
                                         "nama": t.get("shop_name") or kode,
                                         "ip": alamat})
            except Exception:  # noqa: BLE001
                continue
    return JSONResponse(
        {"ok": False,
         "pesan": ("Box ini belum terdaftar sebagai cabang. Tambahkan dulu di "
                   "wizard pusat: Langkah 3 -> + Tambah cabang (isi IP LAN box "
                   "dan IP Tailscale box), lalu jalankan ulang skrip."),
         "ip": ", ".join(kandidat)},
        status_code=200)


@router.get("/setup/skrip-cabang")
async def setup_skrip_cabang(request: Request):
    """Skrip pemasangan box cabang (tanpa sesi, untuk dijalankan via curl).

    Isinya perintah pemasangan agen; tidak memuat token atau sandi.
    """
    berkas = APP_DIR / "pemasangan-cabang.sh"
    if not berkas.exists():
        return Response("Skrip pemasangan-cabang.sh tidak ditemukan di folder aplikasi.\n",
                        media_type="text/plain; charset=utf-8", status_code=404)
    try:
        isi = berkas.read_text(encoding="utf-8")
    except OSError as exc:
        return Response(f"gagal membaca skrip: {exc}\n",
                        media_type="text/plain; charset=utf-8", status_code=200)
    return Response(
        isi, media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="pemasangan-cabang.sh"'})


PANTAU_DIR = APP_DIR / ".pantau"
PANTAU_KEY = PANTAU_DIR / "id_ed25519"


def kunci_pantau() -> tuple[str, str]:
    """Pastikan kunci SSH pusat ada; kembalikan (path_privat, isi_publik)."""
    try:
        PANTAU_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(PANTAU_DIR, 0o700)
        if not PANTAU_KEY.exists():
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                            "-C", f"pantau@{socket.gethostname()}",
                            "-f", str(PANTAU_KEY)],
                           check=True, capture_output=True, timeout=30)
            os.chmod(PANTAU_KEY, 0o600)
        pub = PANTAU_KEY.with_suffix(".pub")
        return str(PANTAU_KEY), pub.read_text(encoding="utf-8").strip()
    except Exception as exc:  # noqa: BLE001
        print(f"[setup] kunci pantau gagal: {exc}", flush=True)
        return "", ""


SELESAI_FILE = APP_DIR / ".setup-selesai"


def _tandai_selesai() -> None:
    """Tinggalkan penanda supaya halaman 'Selesai' tetap bisa dibuka setelah
    layanan restart (sesi di memori ikut hilang)."""
    try:
        SELESAI_FILE.write_text(str(int(time.time())), encoding="utf-8")
        os.chmod(SELESAI_FILE, 0o600)
    except OSError:
        pass


def _selesai_segar(menit: int = 30) -> bool:
    try:
        ts = int(SELESAI_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return (time.time() - ts) < menit * 60


def _restart_layanan() -> None:
    try:
        time.sleep(1.2)
        subprocess.Popen(["systemctl", "restart", _service()],
                         start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:  # noqa: BLE001
        print(f"[setup] gagal restart layanan: {exc}", flush=True)


@router.post("/setup/terapkan")
async def setup_terapkan(request: Request):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    d = _draft(request)
    form = await request.form()
    try:
        # Isian langkah 5 bisa ikut terkirim lewat formaction.
        if "admin_token" in form or "panel_token" in form:
            _simpan_langkah5(d, form)
        galat = _validasi_lengkap(d)
        if galat:
            raise _GalatForm(" ".join(galat))
        _tulis_env(_perubahan_env(d))
        _simpan_shops(d)
        _simpan_bonus(d)
        admin_id = 0
        try:
            admin_id = int(str(d.get("admin_tg_id") or "0").strip() or 0)
        except (TypeError, ValueError):
            admin_id = 0
        try:
            db.init_db(admin_id)
        except Exception:  # noqa: BLE001
            pass
        HASIL[_kunci(request)] = {"waktu": time.strftime("%Y-%m-%d %H:%M:%S")}
        _tandai_selesai()
        threading.Thread(target=_restart_layanan, daemon=True).start()
    except _GalatForm as exc:
        return RedirectResponse(
            "/setup/langkah/5?err=" + urllib.parse.quote(str(exc)), status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(
            "/setup/langkah/5?err=" + urllib.parse.quote(f"gagal menerapkan: {exc}"),
            status_code=303)
    return RedirectResponse("/setup/selesai", status_code=303)


def _kartu_atur(n: int, ikon: str, judul: str, ringkas: str,
                href: str | None = None) -> str:
    tujuan = href or f"/setup/langkah/{n}"
    return (f'<section class="kartu kartu-atur">'
            f'<div class="dalam">'
            f'<div class="ikon-besar">{ikon}</div>'
            f'<div class="isi-kartu">'
            f'<h3><span class="nomor">{n}</span> {e(judul)}</h3>'
            f'<div class="petunjuk" style="margin:0">{ringkas}</div></div></div>'
            f'<div class="kaki">'
            f'<a class="tombol mini tombol-utama" href="{e(tujuan)}">'
            f'Periksa &amp; ubah</a></div></section>')


def _tutup_toko():
    """Impor tutup_toko secara malas agar wizard tetap bisa dimuat sendiri."""
    import tutup_toko
    return tutup_toko


def _baris_komponen(label: str) -> str:
    return (
        '<div class="baris-komponen">'
        f'<input type="text" name="label" value="{e(label)}" '
        'maxlength="40" placeholder="Nama komponen (kosongkan untuk hapus)" '
        'aria-label="Label komponen">'
        '<button type="button" class="mini naik-komponen" title="Naikkan">▲</button>'
        '<button type="button" class="mini turun-komponen" title="Turunkan">▼</button>'
        '<button type="button" class="mini bahaya hapus-komponen" '
        'title="Hapus baris">✕</button></div>'
    )


def _halaman_komponen(request: Request) -> HTMLResponse:
    tt = _tutup_toko()
    komponen = tt.komponen()
    tambah = request.query_params.get("tambah") == "1"
    baris = [_baris_komponen(label) for _k, label in komponen]
    if tambah:
        baris.append(_baris_komponen(""))
    ambang = tt.ambang_materai()
    uang = tt.uang_materai()
    isi = f"""<div class="kepala"><p class="eyebrow">Pusat pengaturan</p>
<h1 class="judul">Checklist Tutup Toko</h1>
<p class="sub">Atur komponen yang dicentang tiap tutup toko dan angka materai.
Urutan di sini menentukan urutan tombol di bot.</p></div>{_flash(request)}
<form method="post" action="/setup/komponen">
<section class="kartu">
<h3>Komponen checklist</h3>
<p class="petunjuk">Kosongkan label untuk menghapus baris. Minimal 1, maksimal 12
komponen.</p>
<div id="daftar-komponen">{''.join(baris)}</div>
<div class="aksi" style="margin-top:12px">
  <button type="button" class="mini" id="tambah-komponen">➕ Tambah komponen</button>
</div>
<div class="catatan">Perubahan berlaku untuk checklist BERIKUTNYA. Laporan yang
sudah ada tidak berubah.</div>
</section>
<section class="kartu">
<h3>Angka materai</h3>
<div class="baris">
  <div><label for="ambang">Ambang peringatan materai (pcs)</label>
  <input id="ambang" name="ambang" type="number" min="1" max="100000"
    value="{e(ambang)}" required></div>
  <div><label for="uang">Uang yang disisakan untuk materai</label>
  <input id="uang" name="uang" type="text" maxlength="20"
    value="{e(uang)}" placeholder="300rb"></div>
</div>
<div class="catatan">Bila sisa materai di bawah ambang, laporan mengingatkan
menyisakan uang sejumlah ini untuk beli materai besok pagi.</div>
</section>
<div class="aksi"><button class="utama" type="submit">💾 Simpan</button>
<a class="tombol" href="/setup/pengaturan">← Pengaturan</a></div>
</form>
<script>
(function(){{
  var daftar=document.getElementById('daftar-komponen');
  var contoh={json.dumps(_baris_komponen(""))};
  var tambah=document.getElementById('tambah-komponen');
  if(tambah){{
    tambah.addEventListener('click',function(){{
      daftar.insertAdjacentHTML('beforeend',contoh);
      var input=daftar.lastElementChild.querySelector('input');
      if(input)input.focus();
    }});
  }}
  daftar.addEventListener('click',function(ev){{
    var tombol=ev.target.closest('.hapus-komponen');
    if(tombol){{var baris=tombol.closest('.baris-komponen');if(baris)baris.remove();return;}}
    var naik=ev.target.closest('.naik-komponen');
    if(naik){{var b=naik.closest('.baris-komponen');if(b&&b.previousElementSibling)
      b.parentNode.insertBefore(b,b.previousElementSibling);return;}}
    var turun=ev.target.closest('.turun-komponen');
    if(turun){{var c=turun.closest('.baris-komponen');if(c&&c.nextElementSibling)
      c.parentNode.insertBefore(c.nextElementSibling,c);return;}}
  }});
}})();
</script>"""
    return HTMLResponse(_kerangka("Checklist Tutup Toko", isi))


def _halaman_pengaturan(request: Request) -> HTMLResponse:
    """Hub pengaturan: semua bagian bisa dibuka & diubah kapan saja."""
    mode = _mode()
    token = _env_get("BOT_TOKEN")
    token_ada = bool(token and token != "ISI_BOT_TOKEN_ANDA" and ":" in token)
    mask_token = sensor(token, 0, 4) if token_ada else "belum diisi"
    admin = _env_get("ADMIN_TG_ID") or ""
    channel = _env_get("CHANNEL_ID") or ""
    sandi = _env_get("ADMIN_PASS") or _env_get("ADMIN_TOKEN") or ""
    try:
        shops = [x for x in db.list_shops(aktif_saja=False)
                 if str(x.get("shop_code") or "").upper() != "TEMPAT_LAIN"]
    except Exception:  # noqa: BLE001
        shops = []
    aktif = [x for x in shops if str(x.get("is_active") or "0") == "1"]
    try:
        b = db.get_bonus_rules() or {}
    except Exception:  # noqa: BLE001
        b = {}

    def jam(k, d="—"):
        v = str(b.get(k) or "")
        return v[:5] if len(v) >= 5 else d

    def rp(k):
        try:
            return f"Rp {int(b.get(k) or 0):,}".replace(",", ".")
        except (TypeError, ValueError):
            return "—"

    chip_bot = "ok" if token_ada else "bad"
    teks_bot = "tersambung" if token_ada else "belum tersambung"
    ikon_bot = "✅" if token_ada else "❌"
    chip_sandi = "ok" if sandi else "bad"
    teks_sandi = "sudah" if sandi else "belum"
    ikon_sandi = "✅" if sandi else "❌"
    chip_toko = "ok" if aktif else "warn"
    ikon_toko = "✅" if aktif else "⚠️"
    isi = f"""<div class="kepala"><p class="eyebrow">Pusat pengaturan</p>
<h1 class="judul">Pengaturan Aplikasi</h1>
<p class="sub">Di sini Anda bisa memperbaiki pengaturan tanpa memasang ulang.
Pilih bagian yang ingin diperiksa, lalu ikuti langkahnya.</p></div>{_flash(request)}
<div class="baris-chip" aria-label="Status aplikasi">
  <div class="chip {chip_bot}"><span class="chip-ikon">{ikon_bot}</span>
    <span>Bot Telegram: <b>{teks_bot}</b>
    <span class="bantu">Penghubung pesan absen dan pengumuman.</span></span></div>
  <div class="chip {chip_sandi}"><span class="chip-ikon">{ikon_sandi}</span>
    <span>Sandi dashboard: <b>{teks_sandi}</b>
    <span class="bantu">Kunci untuk masuk ke panel ini.</span></span></div>
  <div class="chip {chip_toko}"><span class="chip-ikon">{ikon_toko}</span>
    <span>Toko aktif: <b>{len(aktif)}</b>
    <span class="bantu">Toko yang sedang dipantau aplikasi.</span></span></div>
</div>
<div class="ringkas-status" aria-label="Ringkasan status">
  <span class="pil {'ok' if token_ada else 'bad'}">Bot: {'AKTIF' if token_ada else 'NONAKTIF'}</span>
  <span class="pil {'warn' if _env_get('TEST_MODE', '0') in ('1','true','yes','on') else 'neutral'}">Mode uji: {'AKTIF' if _env_get('TEST_MODE', '0') in ('1','true','yes','on') else 'NONAKTIF'}</span>
  <span class="pil {'ok' if sandi else 'bad'}">Sandi: {'SUDAH' if sandi else 'BELUM'}</span>
</div>
<h2>Untuk admin</h2>
<p class="petunjuk">Tujuh bagian utama. Klik "Periksa &amp; ubah" pada bagian yang
ingin diperbaiki. Mematikan fitur opsional menyembunyikan tombolnya di bot
&amp; panel.</p>
<div class="daftar-atur">
{_kartu_atur(1, "🏪", "Identitas",
  f"Nama usaha <b>{e(_env_get('NAMA_USAHA', '-'))}</b> · bot {e(_env_get('BOT_URL', '-'))}<br>"
  f"Host/port {e(_env_get('HOST', '0.0.0.0'))}:{e(_env_get('PORT', '8000'))} · "
  f"alamat absen {e(_env_get('LOCAL_API_BASE_URL', '-'))}")}
{_kartu_atur(2, "🤖", "Telegram",
  f"Token <b>{e(mask_token)}</b> · admin <b>{e(sensor(admin, 3, 3) if admin else 'belum diisi')}</b><br>"
  f"Channel <b>{e(sensor(channel, 4, 3) if channel else 'belum diisi')}</b> · "
  f"mode uji <b>{'AKTIF' if _env_get('TEST_MODE', '0') in ('1','true','yes','on') else 'nonaktif'}</b>")}
{_kartu_atur(3, "🏬", "Toko &amp; cabang",
  (f"Pusat <b>{e(_kode_pusat(shops) or '-')}</b> (server ini) · "
   f"{max(0, len(aktif) - 1)} cabang aktif dari {len(shops)} toko terdaftar"
   + (" — " + ", ".join(e(str(x.get('shop_code'))) for x in aktif) if aktif else ""))
  + "<br>Tambah cabang, atur IP LAN box dan IP Tailscale box.")}
{_kartu_atur(4, "⏰", "Jam kerja &amp; bonus",
  f"Cutoff Sen–Sab <b>{e(jam('cutoff_wd'))}</b> · Minggu <b>{e(jam('cutoff_sun'))}</b><br>"
  f"Bonus datang awal {rp('early_bonus')} (Minggu {rp('early_bonus_sun')}) · "
  f"juara 1/2/3 {rp('first_bonus')}/{rp('second_bonus')}/{rp('third_bonus')}")}
{_kartu_atur(5, "🔐", "Keamanan",
  f"Sandi dashboard <b>{'sudah diatur' if sandi else 'BELUM diatur'}</b> · "
  f"token panel {'ada' if _env_get('PANEL_TOKEN') else 'memakai sandi dashboard'}<br>"
  "Ganti sandi, lalu simpan. Restart layanan hanya perlu bila mengubah port/host.")}
{_kartu_atur(6, "🧩", "Fitur opsional",
  f"<b>{sum(1 for v in fitur.semua().values() if v)}</b> dari "
  f"<b>{len(fitur.DAFTAR)}</b> fitur aktif.<br>"
  "Mematikan fitur menyembunyikan tombolnya di bot &amp; panel.",
  href="/setup/fitur")}
{_kartu_atur(7, "📋", "Checklist tutup toko",
  f"{len(_tutup_toko().komponen())} komponen · ambang materai "
  f"{_tutup_toko().ambang_materai()} pcs · sisakan {_tutup_toko().uang_materai()}",
  href="/setup/komponen")}
{_kartu_atur(8, "💾", "Terapkan",
  "Simpan seluruh perubahan konfigurasi dan jalankan ulang layanan bila perlu.",
  href="/setup/langkah/5")}
</div>
<details>
  <summary>⚙️ Pengaturan teknis (untuk teknisi)</summary>
  <div class="isi-details">
    <p class="petunjuk">Alat bantu pemeriksaan. Aman dibuka kapan saja.</p>
    <div class="info">
      <div><span>📋</span><span><b>Ringkasan terpasang</b> — nilai pengaturan yang sedang
        tersimpan (sandi disamarkan).</span></div>
      <div><span>🩺</span><span><b>Status layanan</b> — apakah aplikasi dan bot berjalan
        normal.</span></div>
      <div><span>📜</span><span><b>Log</b> — catatan kejadian terakhir untuk mencari
        penyebab gangguan.</span></div>
    </div>
    <div class="aksi">
      <a class="tombol mini" href="/setup/terpasang">📋 Ringkasan terpasang</a>
      <a class="tombol mini" href="/setup/status">🩺 Status layanan</a>
      <a class="tombol mini" href="/panel/log">📜 Log</a>
    </div>
  </div>
</details>
<div class="aksi" style="margin-top:4px">
  <a class="tombol tombol-utama" href="/dashboard">📊 Buka Dashboard</a>
</div>"""
    return HTMLResponse(_kerangka("Pengaturan Aplikasi", isi))


@router.get("/setup/komponen", response_class=HTMLResponse)
async def setup_komponen(request: Request):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    try:
        return _halaman_komponen(request)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(_kerangka(
            "Checklist Tutup Toko",
            f'<section class="kartu"><h1 class="judul">Gagal memuat</h1>'
            f'<p class="sub">gagal: {e(exc)}</p></section>'), status_code=200)

@router.post("/setup/komponen")
async def setup_komponen_simpan(request: Request):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    tt = _tutup_toko()
    form = await request.form()
    labels = form.getlist("label") if hasattr(form, "getlist") else []
    daftar = [{"label": str(x).strip()} for x in labels if str(x).strip()]
    galat = tt.simpan_komponen(daftar)
    if galat:
        return RedirectResponse(
            "/setup/komponen?err=" + urllib.parse.quote(galat), status_code=303)
    ambang_raw = _ambil(form, "ambang")
    try:
        ambang = int(ambang_raw)
    except (TypeError, ValueError):
        ambang = 0
    if 0 < ambang <= 100000:
        db.set_app_state(tt.KUNCI_AMBANG, str(ambang))
    uang = _ambil(form, "uang")
    if 1 <= len(uang) <= 20:
        db.set_app_state(tt.KUNCI_UANG, uang)
    return RedirectResponse(
        "/setup/komponen?ok=" + urllib.parse.quote("Pengaturan checklist disimpan."),
        status_code=303)

@router.get("/setup/pengaturan", response_class=HTMLResponse)
async def setup_pengaturan(request: Request):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    try:
        return _halaman_pengaturan(request)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(_kerangka(
            "Pengaturan", f'<section class="kartu"><h1 class="judul">Gagal memuat</h1>'
            f'<p class="sub">gagal: {e(exc)}</p></section>'), status_code=200)


def _halaman_fitur(request: Request) -> HTMLResponse:
    """Halaman toggle fitur opsional, dikelompokkan per grup."""
    semua = fitur.semua()
    total = len(fitur.DAFTAR)
    nyala = sum(1 for v in semua.values() if v)
    kartu = []
    for nama_grup, daftar in fitur.grup().items():
        baris = []
        for f in daftar:
            kunci = f["kunci"]
            anak = bool(f.get("induk"))
            kelas = "baris-fitur" + (" anak" if anak else "")
            if anak and not f["induk_aktif"]:
                kelas += " mati"
            if f["terkunci"]:
                kontrol = '<span class="selalu">selalu aktif</span>'
            else:
                dicentang = " checked" if f["aktif"] else ""
                dimatikan = " disabled" if (anak and not f["induk_aktif"]) else ""
                kontrol = (
                    f'<label class="switch"><input type="checkbox" role="switch"'
                    f' name="f_{e(kunci)}" value="1"{dicentang}{dimatikan}></label>'
                )
            ket = e(f.get("keterangan") or "")
            induk_teks = ""
            if anak and not f["induk_aktif"]:
                induk_teks = (f'<span>Nyalakan {e(f.get("induk_label") or "")} '
                              "dulu.</span>")
            baris.append(
                f'<div class="{kelas}"><div class="ket">'
                f'<b>{e(f["label"])}</b>'
                f'<span>{ket}</span>{induk_teks}'
                f'</div>{kontrol}</div>'
            )
        kartu.append(
            f'<section class="kartu"><h3>{e(nama_grup)}</h3>'
            f'<div class="grup-fitur">{"".join(baris)}</div></section>'
        )
    isi = (
        '<div class="kepala"><p class="eyebrow">Pusat pengaturan</p>'
        '<h1 class="judul">Fitur Opsional</h1>'
        f'<p class="sub">{nyala} dari {total} fitur aktif. Matikan fitur yang '
        "tidak dipakai; tombolnya akan hilang dari bot dan panel admin.</p></div>"
        + _flash(request)
        + "".join(kartu)
        + '<form method="post" action="/setup/fitur">'
        '<div class="aksi"><button class="utama" type="submit">💾 Simpan</button>'
        '<a class="tombol" href="/setup/pengaturan">← Pengaturan</a></div></form>'
    )
    return HTMLResponse(_kerangka("Fitur Opsional", isi))


@router.get("/setup/fitur", response_class=HTMLResponse)
async def setup_fitur(request: Request):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    try:
        return _halaman_fitur(request)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(_kerangka(
            "Fitur Opsional", f'<section class="kartu"><h1 class="judul">Gagal memuat</h1>'
            f'<p class="sub">gagal: {e(exc)}</p></section>'), status_code=200)


@router.post("/setup/fitur")
async def setup_fitur_simpan(request: Request):
    tolak = _tolak_akses(request)
    if tolak:
        return tolak
    form = await request.form()
    diubah = 0
    for kunci, info in fitur.DAFTAR.items():
        if info.get("terkunci"):
            continue
        induk = info.get("induk")
        if induk and not fitur.aktif(induk):
            # Anak dari induk mati tidak bisa diubah dari halaman ini.
            continue
        nyala = _ambil(form, f"f_{kunci}") == "1"
        if nyala != fitur.aktif(kunci):
            fitur.atur(kunci, nyala)
            diubah += 1
    msg = (f"{diubah} fitur diperbarui." if diubah
           else "Tidak ada perubahan fitur.")
    return RedirectResponse(
        "/setup/fitur?ok=" + urllib.parse.quote(msg), status_code=303)


@router.get("/setup/terpasang", response_class=HTMLResponse)
async def setup_terpasang(request: Request):
    # Setelah restart sesi memori hilang; penanda .setup-selesai tetap boleh
    # membuka ringkasan, sama seperti halaman /setup/selesai.
    tolak = _tolak_akses(request, selesai=True)
    if tolak:
        return tolak
    try:
        return _halaman_terpasang(request)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(_kerangka(
            "Ringkasan Terpasang",
            '<section class="kartu"><h1 class="judul">Ringkasan Terpasang</h1>'
            f'<p class="sub">Sebagian data tidak terbaca: {e(exc)}</p>'
            '<div class="aksi"><a class="tombol" href="/setup/status">Status</a>'
            '<a class="tombol" href="/setup/langkah/1">Kembali ke wizard</a>'
            '</div></section>'), status_code=200)


@router.get("/setup/selesai", response_class=HTMLResponse)
async def setup_selesai(request: Request):
    # Setelah "Simpan & Jalankan" layanan restart dan sesi di memori hilang,
    # jadi penanda di berkas dipakai agar halaman ini tetap terbuka.
    if not _akses_ip_ok(request):
        return HTMLResponse(_kerangka(
            "Akses ditolak",
            '<section class="kartu"><h1 class="judul">Akses ditolak</h1>'
            '<p class="sub">Buka halaman ini dari jaringan lokal server.</p></section>',
            nav=False), status_code=403)
    if not _punya_akses(request) and not _selesai_segar():
        return RedirectResponse("/setup", status_code=303)
    try:
        return _halaman_selesai(request)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(_kerangka(
            "Selesai",
            f'<section class="kartu"><h1 class="judul">Konfigurasi tersimpan</h1>'
            f'<p class="sub">Status belum bisa dibaca: gagal: {e(exc)}</p>'
            f'<div class="aksi"><a class="tombol" href="/setup/status">Coba status</a></div>'
            f'</section>', refresh=15), status_code=200)
