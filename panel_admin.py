#!/usr/bin/env python3
"""Panel Admin Absensi (ringan) — explorer /opt/absensi-v2.

Port 8010. Read-mostly: menulis hanya saat: simpan berkas, edit menu bot,
buat backup, pulihkan backup, restart layanan.

Setiap aksi tulis otomatis membuat berkas .bak berstempel waktu, dan berkas
Python diperiksa dengan py_compile dulu — kalau gagal, perubahan dibatalkan.
"""
import asyncio
import contextlib
import html
import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, FastAPI, Form, Request

import sistem
import web_ui
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

BASE = Path(__file__).resolve().parent


def _load_env(path: Path, override: bool = False) -> None:
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if override or k not in os.environ:
                os.environ[k] = v
    except OSError:
        pass


# Modul ini kini dijalankan DI DALAM aplikasi 8000 (absensi-v2), jadi
# konfigurasi diambil dari .env aplikasi. .env panel lama (PANEL_TOKEN) tetap
# dibaca opsional supaya token & preferensi baca-saja tidak hilang.
_load_env(Path("/opt/absensi-v2/.env"))
_load_env(BASE / ".env")

APP_DIR = Path(os.getenv("APP_DIR", "/opt/absensi-v2"))
DB_PATH = Path(os.getenv("DB_PATH", str(APP_DIR / "absensi.db")))
SERVICE = os.getenv("SERVICE", "absensi-v2")
BACKUP_DIR = Path(os.getenv("BACKUP_DIR", "/root/backup-absensi"))
LOG_FILE = Path(os.getenv("LOG_FILE", "/var/log/absensi-v2.log"))
PY = Path(os.getenv("PY", "/opt/absensi-v2/venv/bin/python"))
PORT = int(os.getenv("PANEL_PORT", "8010"))   # hanya dipakai bila dijalankan mandiri
# Token: kalau PANEL_TOKEN kosong, pakai ADMIN_TOKEN dashboard absensi.
PANEL_TOKEN = (os.getenv("PANEL_TOKEN") or os.getenv("ADMIN_PASS")
               or os.getenv("ADMIN_TOKEN") or "")
KEEP_BACKUPS = int(os.getenv("KEEP_BACKUPS", "30"))
READ_ONLY = (os.getenv("READ_ONLY", "1").strip().lower() in ("1", "true", "yes", "on"))


COOKIE = "panel_sesi"
SESI: dict[str, float] = {}
ROOTS = [APP_DIR.resolve(), BASE.resolve()]

TEXT_EXT = {
    ".py", ".txt", ".md", ".json", ".sql", ".env", ".conf", ".service",
    ".sh", ".log", ".ini", ".yaml", ".yml", ".html", ".css", ".js", ".csv",
}

app = FastAPI(title="Panel Admin Absensi", docs_url=None, redoc_url=None)
# Sub-router dipasang di dashboard 8000 pada prefix /panel (satu pintu).
router = APIRouter()


# ---------------------------------------------------------------- util
def esc(v) -> str:
    return html.escape("" if v is None else str(v))


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hum(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def sh(cmd: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}"


def app_env() -> dict[str, str]:
    """Baca .env aplikasi absensi (tanpa menyentuh os.environ)."""
    out: dict[str, str] = {}
    try:
        for raw in (APP_DIR / ".env").read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def db_ro() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def q(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    try:
        with contextlib.closing(db_ro()) as c:
            return c.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def hitung(tabel: str) -> int:
    r = q(f'SELECT COUNT(*) AS n FROM "{tabel}"')
    return r[0]["n"] if r else 0


def tabel_db() -> list[str]:
    return [r["name"] for r in q(
        "SELECT name FROM sqlite_master WHERE type='table'"
        " AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def aman(path: Path) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    return any(rp == r or r in rp.parents for r in ROOTS)


def stempel() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


# ---------------------------------------------------------------- auth
def sesi_ok(request: Request) -> bool:
    tok = request.cookies.get(COOKIE)
    if not tok:
        return False
    exp = SESI.get(tok)
    if not exp or exp < time.time():
        SESI.pop(tok, None)
        return False
    return True


def login_page(err: str = "") -> HTMLResponse:
    body = f"""
    <div class="login">
      <h1>🗂️ Panel Admin Absensi</h1>
      <p class="muted">hg680p-absen · {esc(SERVICE)}</p>
      {f'<div class="bad">{esc(err)}</div>' if err else ''}
      <form method="post" action="{U('/masuk')}">
        <input type="password" name="sandi" placeholder="Sandi dashboard" autofocus>
        <button>Masuk</button>
      </form>
      <p class="muted kecil">Token ada di /opt/absensi-admin/.env (PANEL_TOKEN)</p>
    </div>"""
    return HTMLResponse(CSS + body, status_code=200 if not err else 401)


# ---------------------------------------------------------------- shell
CSS = """<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Panel Absensi</title>
<style>
*{box-sizing:border-box}
body{font-family:"Segoe UI",system-ui,-apple-system,Roboto,"Helvetica Neue",Arial,sans-serif;
  margin:0;background:#10151c;color:#e6edf3}
a{color:#7dd3c7;text-decoration:none}a:hover{text-decoration:underline}
header{background:#161d26;border-bottom:1px solid #24303d;padding:10px 18px;display:flex;gap:12px;
 align-items:center;flex-wrap:wrap;position:sticky;top:0;z-index:9}
.brand{font-weight:700;font-size:16px;color:#7dd3c7}
nav{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-left:auto}
nav a{padding:6px 11px;border-radius:8px;background:#1d2731;color:#c7d5e0;font-size:13px;font-weight:600;
  transition:background .14s,color .14s,border-color .14s}
nav a:hover{text-decoration:none;background:#24303d;color:#e6edf3}
nav a.on,nav a[aria-current="page"]{background:#0f766e;color:#fff}
nav .sep{width:1px;background:#31404f;margin:2px 4px}
/* ---- menu bergrup (Operasional / Data / Sistem) ---- */
.nav-grup{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.nav-grup .judul{font-size:10.5px;letter-spacing:.12em;text-transform:uppercase;color:#8b9aa8;
  font-weight:700;padding:0 4px}
.nav-lain{position:relative}
.nav-lain>summary{list-style:none;cursor:pointer;padding:6px 11px;border-radius:8px;background:#1d2731;
  color:#c7d5e0;font-size:13px;font-weight:600;transition:background .14s,color .14s}
.nav-lain>summary::-webkit-details-marker{display:none}
.nav-lain>summary:hover{background:#24303d;color:#e6edf3}
.nav-lain[open]>summary{background:#24303d;color:#fff}
.nav-lain .isi{position:absolute;right:0;top:calc(100% + 6px);z-index:20;display:flex;flex-direction:column;
  gap:4px;min-width:190px;padding:8px;background:#161d26;border:1px solid #24303d;border-radius:10px;
  box-shadow:0 18px 40px -20px #000}
.nav-lain .isi a{display:block;background:transparent;padding:7px 10px}
.nav-lain .isi a:hover{background:#24303d;text-decoration:none}
.nav-exit{color:#fecdd3!important;background:#2a1620!important}
.nav-exit:hover{background:#3b0a17!important;color:#fff!important}
.nav-pintas{display:flex;gap:6px;align-items:center;flex-wrap:wrap;flex:0 0 100%;
  padding-bottom:8px;margin-bottom:2px;border-bottom:1px solid #31404f}
@media(max-width:720px){.nav-pintas{flex-direction:column;align-items:stretch;width:100%;box-sizing:border-box}
  .nav-pintas a{display:flex;justify-content:center;box-sizing:border-box}}
.nav-toggle{display:none;align-items:center;gap:6px;background:#1d2731;color:#e6edf3;
  border:1px solid #2c3a4a;border-radius:8px;padding:7px 12px;font-size:14px;font-weight:700;cursor:pointer}
.nav-toggle::after{content:"☰"}
:focus-visible{outline:2px solid #2dd4bf;outline-offset:2px}
.kecil-tabel{font-size:12px}
.kpi b.rp{font-size:17px}
main{max-width:1150px;margin:auto;padding:18px}
h1{font-size:20px;margin:6px 0 14px}h2{font-size:15px;margin:20px 0 8px;color:#9fb0c0}
.card{background:#161d26;border:1px solid #24303d;border-radius:12px;padding:14px 16px;margin-bottom:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
.kpi{background:#161d26;border:1px solid #24303d;border-radius:12px;padding:13px 15px}
.kpi b{display:block;font-size:20px;margin-top:4px}
.muted{color:#8b9aa8;font-size:13px}.kecil{font-size:12px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 9px;text-align:left;border-bottom:1px solid #223040;vertical-align:top}
th{background:#1b2430;color:#9fb0c0;font-weight:700;position:sticky;top:0}
tr:hover td{background:#1a232e}
input,select,textarea,button{font-family:inherit;font-size:13px}
input[type=text],input[type=password],select,textarea{width:100%;padding:8px 10px;border-radius:8px;
 border:1px solid #2c3a4a;background:#0d1319;color:#e6edf3}
textarea{font-family:ui-monospace,Menlo,monospace;line-height:1.5;min-height:340px;white-space:pre}
button{padding:9px 14px;border:0;border-radius:9px;background:#0f766e;color:#fff;font-weight:700;cursor:pointer}
button.ghost{background:#24303d;color:#c7d5e0}
button.danger{background:#9f1239}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.ok{color:#4ade80}.warn{color:#fbbf24}.bad{color:#f87171}
.pill{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11px;font-weight:700}
.p-ok{background:#052e1a;color:#4ade80}.p-warn{background:#33260a;color:#fbbf24}
.p-bad{background:#3b0a17;color:#f87171}
pre{background:#0d1319;border:1px solid #24303d;border-radius:10px;padding:12px;overflow:auto;
 font-size:12px;line-height:1.5;max-height:60vh}
.login{max-width:360px;margin:14vh auto;background:#161d26;border:1px solid #24303d;border-radius:14px;padding:24px}
.login input{margin:12px 0}.login button{width:100%}
.bread{font-family:ui-monospace,monospace;font-size:13px;margin-bottom:10px}
.tag{font-size:11px;background:#1d2731;color:#9fb0c0;border-radius:6px;padding:1px 6px}
/* ---------- UI ramah awam: chip status, penjelas, kartu ---------- */
.chip{display:inline-flex;align-items:center;gap:9px;padding:10px 14px;border-radius:12px;
  border:1px solid #2c3a4a;background:#1d2731;font-size:13px;font-weight:700;color:#e6edf3;
  line-height:1.35}
.chip .chip-ikon{font-size:16px;line-height:1}
.chip.ok{border-color:rgba(74,222,128,.45);background:rgba(74,222,128,.09);color:#bbf7d0}
.chip.warn{border-color:rgba(251,191,36,.45);background:rgba(251,191,36,.09);color:#fde68a}
.chip.bad{border-color:rgba(248,113,113,.45);background:rgba(248,113,113,.09);color:#fecaca}
.bantu{display:block;font-size:11.5px;color:#8b9aa8;font-weight:400;margin-top:2px}
.tombol-utama{background:linear-gradient(135deg,#0f766e,#0d9488);color:#fff}
.ringkasan-status{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.ringkasan-status .chip{flex:1 1 200px}
.cabang-kartu h3{margin:0;font-size:16px;color:#e6edf3}
.cabang-kepala{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;
  align-items:flex-start;margin-bottom:10px}
.cabang-info{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:6px}
.lipat-ubah{border:0;background:transparent;margin:14px 0 0;padding:0;display:block}
.lipat-ubah>summary{display:inline-flex;padding:8px 12px;border-radius:9px;background:#24303d;
  color:#c7d5e0;font-size:12.5px;font-weight:700;list-style:none;cursor:pointer;padding:8px 12px}
.lipat-ubah>summary::-webkit-details-marker{display:none}
.lipat-ubah>summary:hover{background:#31404f;color:#fff}
.lipat-ubah[open]>summary{background:#0f766e;color:#fff}
.lipat-ubah .isi-ubah{margin-top:12px;padding-top:12px;border-top:1px dashed #2c3a4a}
details>summary{cursor:pointer;font-weight:700;padding:10px 0}
details .isi-details{padding:4px 0 10px}
.arsip-daftar{display:grid;gap:6px;margin:4px 0 2px}
.arsip-baris{display:flex;gap:9px;align-items:center;flex-wrap:wrap;padding:9px 12px;
  border:1px solid #24303d;border-radius:10px;background:#12202f;font-size:12.5px}
.arsip-ikon{flex:0 0 auto}
.arsip-nama{flex:1 1 160px;min-width:0;font-weight:700;color:#e6edf3;word-break:break-all}
.arsip-meta{color:#8b9aa8;white-space:nowrap}
.eyebrow{margin:0 0 4px;font-size:11px;font-weight:700;letter-spacing:.14em;
  text-transform:uppercase;color:#7dd3c7}
@media(max-width:760px){
  header{flex-wrap:nowrap;gap:8px}
  .sub-brand{display:none}
  .brand{flex:1 1 auto}
  header>.pill,.nav-toggle{margin-left:auto}
  .nav-toggle{display:inline-flex}
  header[data-buka="0"] > nav{display:none}
  header[data-buka="1"] > nav{display:flex}
  header > nav{position:fixed;top:56px;left:0;right:0;bottom:0;z-index:30;margin:0;
    width:100%;flex-direction:column;flex-wrap:nowrap;justify-content:flex-start;
    align-items:stretch;gap:8px;padding:14px 16px 30px;
    overflow:auto;background:#10151c;border-top:1px solid #24303d}
  header > nav .nav-grup,header > nav .nav-lain{flex:0 0 auto;width:100%;box-sizing:border-box}
  header > nav .nav-grup{flex-direction:column;align-items:stretch;gap:6px}
  header > nav .nav-grup .judul{padding:6px 2px 2px}
  header > nav a,header > nav .nav-lain>summary{flex:0 0 auto;width:100%;box-sizing:border-box;
    padding:11px 12px;font-size:14px}
  header > nav .nav-lain .isi{position:static;min-width:0;box-shadow:none;border:0;
    padding:2px 0 2px 12px;background:transparent}
  header > nav .nav-exit{flex:0 0 auto;width:100%;box-sizing:border-box;justify-content:center;
    border-top:1px solid #24303d;padding-top:12px;margin-top:8px}
}
@media(prefers-reduced-motion:reduce){
  *{transition:none!important;animation:none!important;scroll-behavior:auto!important}
}
</style>""" + web_ui.TEMA_PI + """</head><body>"""


T1_NAV = [("/", "🏠 Ringkasan", "panelhome"), ("/jadwal", "📋 Jadwal Tugas", "jadwal"),
           ("/notice", "📣 Notice & Tugas", "notice"),
           ("/riwayat", "🗂️ Riwayat Channel", "riwayat"),
           ("/db", "🗄️ Database", "database"),
           ("/berkas", "📁 Berkas", "berkas"), ("/menu", "🤖 Menu Bot", "menubot"),
           ("/log", "📜 Log", "log"), ("/backup", "💾 Backup", "backup"),
           ("/sistem", "🖥️ Sistem", "sistem"),
           ("/diagnosa", "🩺 Diagnosa", "diagnosa"),
           ("/pengaturan", "⚙️ Pengaturan", "pengaturan")]
T2_NAV = [("/karyawan", "👥 Karyawan", "karyawan"), ("/absen", "🕒 Absensi", "absensi"),
          ("/gaji", "💰 Gaji", "gaji"), ("/bonus", "🎁 Bonus", "bonus"),
          ("/kasbon", "💸 Kasbon", "kasbon"), ("/libur", "🏖️ Libur", "libur"),
          ("/peringkat", "🏆 Peringkat", "peringkat")]
# Alamat absolut saat dipasang sebagai sub-menu (/panel), relatif bila mandiri.
BASE_URL = os.getenv("PANEL_BASE_URL", "")   # "/panel" saat jadi sub-menu 8000
if BASE_URL is False:      # pragma: no cover - jaga-jaga
    BASE_URL = ""

KUNCI_HALAMAN = {
    "Ringkasan": "dashboard", "Database": "database", "Berkas": "berkas",
    "Menu Bot": "menubot", "Log": "log", "Backup": "backup",
    "Sistem": "sistem", "Diagnosa": "diagnosa",
    "Karyawan": "karyawan", "Absensi": "absensi", "Gaji": "gaji", "Bonus": "bonus",
    "Kasbon": "kasbon", "Libur": "libur", "Peringkat": "peringkat",
    "Pengaturan": "pengaturan", "Jadwal Tugas": "jadwal",
    "Notice & Tugas": "notice",
}


def U(jalur: str) -> str:
    """Alamat di dalam panel (ikut prefix /panel bila jadi sub-menu).

    Kecuali /dashboard... -- itu halaman dashboard absensi (di luar panel).
    """
    if jalur.startswith("/dashboard"):
        return jalur
    return (BASE_URL + jalur) if BASE_URL else jalur


def _aktif_dari_path_jalur(jalur: str) -> str:
    """Kunci aktif dihitung dari string path (bukan Request)."""
    jalur = jalur or "/"
    if BASE_URL and jalur.startswith(BASE_URL):
        jalur = jalur[len(BASE_URL):] or "/"
    if jalur in ("", "/", "/panel/"):
        return "panelhome"
    cocok = ""
    for u, _t, k in list(T1_NAV) + list(T2_NAV):
        if u != "/" and (jalur == u or jalur.startswith(u + "/")):
            if len(u) > len(cocok):
                cocok = u
    if cocok:
        return next(k for u, _t, k in list(T1_NAV) + list(T2_NAV) if u == cocok)
    return jalur.strip("/").split("/")[0]


def _aktif_dari_path(request: Request) -> str:
    """Wrapper: hitung kunci aktif dari request.url.path."""
    return _aktif_dari_path_jalur(request.url.path)


def _normal_aktif(aktif: str, request: Request) -> str:
    """Normalisasi argumen aktif menjadi kunci halaman kanonik."""
    if not aktif:
        return _aktif_dari_path(request)
    if aktif.startswith("/"):
        return _aktif_dari_path_jalur(aktif)
    return KUNCI_HALAMAN.get(aktif, aktif.lstrip("/"))


# Grup menu: (kunci, judul grup, [(dari T1/T2, kunci), ...]). Maks 6 link utama
# per grup; sisanya masuk sub-menu "Lainnya".
_GRUP_MENU = [
    ("Operasional", ["panelhome", "absensi", "libur", "jadwal", "notice", "riwayat"]),
    ("Data", ["karyawan", "gaji", "bonus", "kasbon", "peringkat"]),
    ("Teknisi", ["sistem", "pengaturan", "diagnosa", "menubot", "log", "backup",
                 "berkas", "database"]),
]
_MAKS_UTAMA = 6
# Isi kunci "panelhome" menaut ke "/" (beranda panel). "Dashboard" (/dashboard,
# halaman absensi di luar panel) adalah entri terpisah, bukan lewat peta ini.
_TAUTAN_KHUSUS = {"panelhome": ("/", "🏠 Ringkasan")}
# Entri tambahan per grup, mis. Dashboard pada grup Sistem. Ditambahkan
# langsung ke daftar grup agar tidak menimpa kunci lain di _TAUTAN_KHUSUS.
_ENTRI_EKSTRA = {"Teknisi": [("/dashboard", "📊 Dashboard", "dashboard")]}


def _tautan_panel(daftar: list, aktif: str, judul_lain: str = "⋯ Lainnya") -> str:
    peta = {k: (u, t) for u, t, k in list(T1_NAV) + list(T2_NAV)}
    peta.update(_TAUTAN_KHUSUS)
    blok = []
    for judul, kunci in _GRUP_MENU:
        item = [(peta[k][0], peta[k][1], k) for k in kunci if k in peta]
        item += list(_ENTRI_EKSTRA.get(judul, []))
        utama, sisa = item[:_MAKS_UTAMA], item[_MAKS_UTAMA:]
        def pa(lu):
            u, t, k = lu
            cur = ' aria-current="page"' if k == aktif else ""
            return f'<a class="{"on" if k == aktif else ""}" href="{U(u)}"{cur}>{esc(t)}</a>'
        isi = "".join(pa(x) for x in utama)
        if sisa:
            isi += (f'<details class="nav-lain"><summary>{judul_lain}</summary>'
                    f'<div class="isi">{"".join(pa(x) for x in sisa)}</div></details>')
        blok.append(f'<div class="nav-grup{" nav-grup-teknisi" if judul == "Teknisi" else ""}">'
                    f'<span class="judul">{judul}</span>{isi}</div>')
    return "".join(blok)


def nav(aktif: str, request: Request) -> str:
    aktif = _normal_aktif(aktif, request)
    mode = ('<span class="pill p-warn" title="READ_ONLY=1 di .env panel">BACA-SAJA</span>'
            if READ_ONLY else "")
    grup = _tautan_panel([], aktif)
    def _pintas(jalur: str, teks: str, kunci: str) -> str:
        """Pintasan LINTAS halaman (di luar panel): path dipakai apa adanya,
        TIDAK diberi prefix /panel seperti U()."""
        cur = ' aria-current="page"' if kunci == aktif else ""
        kelas = ' class="on"' if kunci == aktif else ""
        return f'<a{kelas} href="{jalur}"{cur}>{teks}</a>'
    pintas = ('<div class="nav-pintas">'
              + _pintas("/dashboard", "🏠 Home", "dashboard")
              + _pintas("/setup/pengaturan", "⚙️ Setting", "pengaturan")
              + _pintas("/sistem", "🖥️ Sistem", "sistem")
              + '</div>')
    js = ("var h=document.currentScript.closest('header');"
          "var b=h.querySelector('.nav-toggle');"
          "h.setAttribute('data-buka','0');"
          "b.onclick=function(){var o=h.getAttribute('data-buka')==='1';"
          "h.setAttribute('data-buka',o?'0':'1');b.setAttribute('aria-expanded',o?'false':'true')};"
          "h.querySelector('nav').addEventListener('click',function(e){"
          "if(e.target.closest('a')){h.setAttribute('data-buka','0');"
          "b.setAttribute('aria-expanded','false')}})")
    return (f'<header data-buka="0"><span class="brand">🧰 Panel Absensi</span>{mode}'
            f'<span class="muted kecil sub-brand">{esc(SERVICE)} · {esc(DB_PATH)}</span>'
            f'<button type="button" class="nav-toggle" aria-label="Buka menu" '
            f'aria-expanded="false"><span>Menu</span></button>'
            f'<nav aria-label="Navigasi panel">{pintas}{grup}'
            f'<a class="nav-exit" href="{U("/keluar")}">🚪 Keluar</a></nav>'
            f'<script>{js}</script></header>')


def page(request: Request, aktif: str, judul: str, isi: str) -> HTMLResponse:
    aktif = _normal_aktif(aktif, request)
    # Semua halaman (termasuk /sistem) memakai nav panel yang sama agar konsisten.
    return HTMLResponse(CSS + nav(aktif, request) + f"<main><h1>{esc(judul)}</h1>{isi}</main></body></html>")


def tolak(url: str, pesan: str = "MODE BACA-SAJA aktif: tindakan tulis dinonaktifkan"):
    return RedirectResponse(f"{url}?error=" + urllib.parse.quote(pesan), status_code=303)


def gerbang_tulis(url: str):
    """None = boleh menulis; selain itu = respons penolakan."""
    return tolak(url) if READ_ONLY else None


def butuh_login(request: Request, aktif: str):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    return None


# ---------------------------------------------------------------- login
@app.get("/panel/masuk")
@router.get("/masuk")
async def masuk_get(request: Request):
    return login_page()


GAGAL: dict[str, tuple[int, float]] = {}


@app.post("/panel/masuk")
@router.post("/masuk")
async def masuk_post(request: Request, token: str = Form(""), sandi: str = Form("")):
    sandi = (sandi or token or "").strip()
    ipc = request.client.host if request.client else "?"
    n, sampai = GAGAL.get(ipc, (0, 0.0))
    if n >= 5 and time.time() < sampai:
        return login_page(f"Terlalu banyak percobaan, coba lagi {int(sampai - time.time())} detik lagi")
    if not PANEL_TOKEN:
        return login_page("Sandi dashboard belum diset di .env")
    if not secrets.compare_digest(sandi, PANEL_TOKEN):
        GAGAL[ipc] = (n + 1, time.time() + 60 * min(30, n + 1))
        return login_page("Sandi salah")
    tok = secrets.token_urlsafe(24)
    SESI[tok] = time.time() + 8 * 3600
    r = RedirectResponse(U("/"), status_code=303)  # "/" + prefix /panel = /panel/
    r.set_cookie(COOKIE, tok, httponly=True, samesite="lax", max_age=8 * 3600)
    return r


@app.get("/panel/keluar")
@router.get("/keluar")
async def keluar(request: Request):
    SESI.pop(request.cookies.get(COOKIE, ""), None)
    r = RedirectResponse(U("/masuk"), status_code=303)
    r.delete_cookie(COOKIE)
    return r


# ---------------------------------------------------------------- diagnosa (inti)
def cek_layanan() -> dict:
    rc, out = sh(["systemctl", "is-active", SERVICE])
    aktif = out.strip() == "active"
    rc2, out2 = sh(["systemctl", "show", SERVICE, "-p", "NRestarts", "-p", "ActiveEnterTimestamp"])
    return {"status": "ok" if aktif else "bad", "judul": "Layanan " + SERVICE,
            "detail": f"state={out.strip() or '?'} · {out2.strip().replace(chr(10), ' · ')}"}


def cek_port() -> dict:
    rc, out = sh(["ss", "-tlnp"])
    baris = [l for l in out.splitlines() if ":8000 " in l]
    ok = any("python" in l for l in baris)
    return {"status": "ok" if ok else "bad", "judul": "Port 8000 (API absen)",
            "detail": "terdengar oleh python" if ok else "TIDAK ditemukan proses python di :8000"}


def cek_db() -> dict:
    if not DB_PATH.exists():
        return {"status": "bad", "judul": "Database", "detail": f"{DB_PATH} tidak ada"}
    try:
        with contextlib.closing(db_ro()) as c:
            integ = c.execute("PRAGMA integrity_check").fetchone()[0]
            jm = c.execute("PRAGMA journal_mode").fetchone()[0]
            n_emp = c.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
            n_att = c.execute("SELECT COUNT(*) FROM attendances").fetchone()[0]
        st = "ok" if integ == "ok" else "bad"
        return {"status": st, "judul": "Database SQLite",
                "detail": f"{hum(DB_PATH.stat().st_size)} · integrity={integ} · journal={jm}"
                          f" · karyawan={n_emp} · absensi={n_att}"}
    except sqlite3.Error as exc:
        return {"status": "bad", "judul": "Database SQLite", "detail": f"error: {exc}"}


def cek_backup() -> dict:
    if not BACKUP_DIR.exists():
        return {"status": "bad", "judul": "Backup", "detail": "folder backup belum ada"}
    arsip = sorted(BACKUP_DIR.glob("absensi-*.tar.gz"))
    if not arsip:
        return {"status": "bad", "judul": "Backup", "detail": "belum ada satu pun backup"}
    umur_h = (time.time() - arsip[-1].stat().st_mtime) / 3600
    st = "ok" if umur_h < 30 else ("warn" if umur_h < 96 else "bad")
    return {"status": st, "judul": "Backup",
            "detail": f"{len(arsip)} arsip · terakhir {arsip[-1].name} ({umur_h:.1f} jam lalu)"}


def cek_testmode() -> dict:
    env = app_env()
    tm = (env.get("TEST_MODE") or "1").strip().lower() in ("1", "true", "yes", "on")
    return {"status": "warn" if tm else "ok", "judul": "TEST_MODE",
            "detail": "AKTIF — notifikasi channel tidak dikirim, hanya ditulis ke log"
                      if tm else "nonaktif — notifikasi channel terkirim"}


def cek_konfig_ip() -> dict:
    env = app_env()
    local = env.get("LOCAL_API_BASE_URL", "")
    publik = env.get("SERVER_PUBLIC_URL", "")
    ip_set = set()
    for row in q("SELECT shop_code, ip_ranges FROM shops"):
        for item in (row["ip_ranges"] or "").split(","):
            item = item.strip()
            if item:
                ip_set.add(item)
    m = re.search(r"//([\d.]+)", local)
    local_ip = m.group(1) if m else ""
    ip_ok = False
    try:
        ip_obj = ipaddress.ip_address(local_ip)
        for item in ip_set:
            if "/" in item:
                ip_ok = ip_ok or ip_obj in ipaddress.ip_network(item, strict=False)
            else:
                ip_ok = ip_ok or ("/" not in item and item == local_ip)
    except ValueError:
        ip_ok = False
    ip_box = ""
    rc, out = sh(["bash", "-c", "ip -4 -o addr show | awk '{print $4}' | cut -d/ -f1"])
    if rc == 0:
        ip_box = ",".join(sorted({x for x in out.split() if x.startswith(("192.168.", "10.", "100."))}))
    st = "ok" if ip_ok else "warn"
    detail = (f"LOCAL_API_BASE_URL={local} · SERVER_PUBLIC_URL={publik} · "
              f"IP box={ip_box} · penanda toko={sorted(ip_set)}")
    if not ip_ok:
        detail += " → IP LOCAL_API_BASE_URL tidak cocok dengan penanda IP toko mana pun"
    return {"status": st, "judul": "Konfigurasi IP / URL", "detail": detail}


def cek_shops() -> dict:
    rows = q("SELECT shop_code, agent_url, ip_ranges, is_active FROM shops")
    if not rows:
        return {"status": "bad", "judul": "Data toko", "detail": "tabel shops kosong"}
    rusak = []
    for r in rows:
        for item in (r["ip_ranges"] or "").split(","):
            item = item.strip()
            if not item:
                continue
            if "/" in item:
                continue  # CIDR, diterima
            if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", item):
                rusak.append(f"{r['shop_code']}:{item}")
    langsir = [r["shop_code"] for r in rows
               if r["agent_url"] and r["agent_url"].rstrip("/") == app_env().get("SERVER_PUBLIC_URL", "").rstrip("/")
               and r["shop_code"] != "TEMPAT_LAIN"]
    detail = " · ".join(f"{r['shop_code']}→{r['agent_url']} [{r['ip_ranges'] or '-'}]" for r in rows)
    st = "ok"
    if rusak:
        st = "warn"
        detail += " ⟵ penanda bukan CIDR/IP: " + ", ".join(rusak)
    if langsir:
        st = "warn"
        detail += " ⟵ agent_url menunjuk server publik sendiri: " + ", ".join(langsir)
    return {"status": st, "judul": "Konfigurasi toko", "detail": detail}


def cek_bot() -> dict:
    tok = app_env().get("BOT_TOKEN", "")
    if not tok:
        return {"status": "bad", "judul": "Bot Telegram", "detail": "BOT_TOKEN kosong"}
    try:
        with urllib.request.urlopen(
                f"https://api.telegram.org/bot{tok}/getMe", timeout=12) as resp:
            d = json.load(resp)
        u = d.get("result", {}).get("username", "?")
        with urllib.request.urlopen(
                f"https://api.telegram.org/bot{tok}/getWebhookInfo", timeout=12) as resp:
            w = json.load(resp).get("result", {})
        return {"status": "ok", "judul": "Bot Telegram",
                "detail": f"@{u} · pending={w.get('pending_update_count')}"
                          f" · webhook={w.get('url') or '(polling)'}"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "bad", "judul": "Bot Telegram", "detail": f"gagal: {exc}"}


def cek_disk() -> dict:
    d = shutil.disk_usage("/")
    persen = d.used / d.total * 100
    st = "ok" if persen < 80 else ("warn" if persen < 92 else "bad")
    ram = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            ram[k] = int(v.split()[0])
        ram_txt = f" · RAM bebas {ram.get('MemAvailable', 0) // 1024} MB / {ram.get('MemTotal', 0) // 1024} MB"
    except Exception:  # noqa: BLE001
        ram_txt = ""
    return {"status": st, "judul": "Disk & RAM",
            "detail": f"/ terpakai {hum(d.used)} / {hum(d.total)} ({persen:.0f}%){ram_txt}"}


def cek_log() -> dict:
    if not LOG_FILE.exists():
        return {"status": "warn", "judul": "Log aplikasi", "detail": f"{LOG_FILE} belum ada"}
    ukuran = LOG_FILE.stat().st_size
    rotate = Path("/etc/logrotate.d/absensi-v2").exists() or any(
        "absensi" in p.read_text(errors="ignore")
        for p in Path("/etc/logrotate.d").glob("*") if p.is_file())
    st = "ok" if rotate and ukuran < 5 * 1024 * 1024 else "warn"
    return {"status": st, "judul": "Log aplikasi",
            "detail": f"{hum(ukuran)} · logrotate={'ada' if rotate else 'TIDAK ADA'}"
                      + ("" if rotate else " → risiko log hilang saat reboot (zram)")}


def cek_ssh() -> dict:
    try:
        cfg = Path("/etc/ssh/sshd_config").read_text(encoding="utf-8")
    except OSError:
        return {"status": "warn", "judul": "SSH", "detail": "sshd_config tidak terbaca"}
    root_yes = bool(re.search(r"^\s*PermitRootLogin\s+yes", cfg, re.M))
    pw = not bool(re.search(r"^\s*PasswordAuthentication\s+no", cfg, re.M))
    st = "warn" if root_yes and pw else "ok"
    return {"status": st, "judul": "SSH",
            "detail": f"PermitRootLogin={'yes' if root_yes else 'no'} · password={'boleh' if pw else 'ditolak'}"}


def cek_token() -> dict:
    tok = app_env().get("ADMIN_PASS", "") or app_env().get("ADMIN_TOKEN", "")
    n = len(tok)
    st = "ok" if n >= 20 else ("warn" if n >= 12 else "bad")
    return {"status": st, "judul": "Sandi dashboard",
            "detail": f"panjang {n} karakter" + ("" if n >= 20 else " → disarankan ≥20")}


def ringkas_data() -> str:
    hari_ini = datetime.now().strftime("%Y-%m-%d")
    bulan = bulan_ini()
    n_aktif = (q("SELECT COUNT(*) n FROM employees WHERE is_active=1") or [{"n": 0}])[0]["n"]
    hadir = (q("SELECT COUNT(*) n FROM attendances WHERE work_date=?", (hari_ini,)) or [{"n": 0}])[0]["n"]
    absen_bulan = (q("SELECT COUNT(*) n FROM attendances WHERE substr(work_date,1,7)=?", (bulan,)) or [{"n": 0}])[0]["n"]
    saldo = (q("SELECT COALESCE(SUM(bonus_balance),0) n FROM employees") or [{"n": 0}])[0]["n"]
    gaji = (q("SELECT COALESCE(SUM(net_salary),0) n FROM payrolls WHERE substr(paid_at,1,7)=?",
              (bulan,)) or [{"n": 0}])[0]["n"]
    kasbon = (q("SELECT COALESCE(SUM(amount),0) n FROM cash_advances"
                " WHERE status IN ('pending','approved')") or [{"n": 0}])[0]["n"]
    libur = (q("SELECT COUNT(*) n FROM leaves WHERE leave_date>=?", (hari_ini,)) or [{"n": 0}])[0]["n"]
    return "".join([
        kpi("Karyawan aktif", str(n_aktif), f"absensi bulan ini: {absen_bulan}"),
        kpi("Hadir hari ini", str(hadir), hari_ini),
        kpi("Saldo bonus", rp(saldo), "belum diambil"),
        kpi("Gaji dibayar", rp(gaji), f"bulan {bulan}"),
        kpi("Kasbon aktif", rp(kasbon), "pending + disetujui"),
        kpi("Libur mendatang", str(libur)),
    ])


def kumpulkan_cek() -> list[dict]:
    hasil = []
    for fn in (cek_layanan, cek_port, cek_db, cek_bot, cek_testmode, cek_konfig_ip,
               cek_shops, cek_backup, cek_disk, cek_log, cek_ssh, cek_token):
        try:
            hasil.append(fn())
        except Exception as exc:  # noqa: BLE001
            hasil.append({"status": "bad", "judul": fn.__name__,
                          "detail": f"cek gagal: {type(exc).__name__}: {exc}"})
    return hasil


@router.get("/",response_class=HTMLResponse)
@app.get("/",response_class=HTMLResponse)
async def ringkasan(request: Request):
    r = butuh_login(request, "/")
    if r:
        return r
    cek = kumpulkan_cek()
    n_bad = sum(c["status"] == "bad" for c in cek)
    n_warn = sum(c["status"] == "warn" for c in cek)
    kartu = "".join(
        f'<div class="kpi"><span class="muted kecil">{esc(c["judul"])}</span>'
        f'<span class="pill p-{c["status"]}">{c["status"].upper()}</span>'
        f'<div class="kecil muted" style="margin-top:6px">{esc(c["detail"])}</div></div>'
        for c in cek)
    info = request.query_params.get("pesan")
    ringkas = f"""{f'<div class="card ok">{esc(info)}</div>' if info else ''}
    <div class="grid">
      <div class="kpi"><span class="muted kecil">Status</span>
        <b class="{'bad' if n_bad else ('warn' if n_warn else 'ok')}">
          {n_bad} kritis · {n_warn} peringatan</b></div>
      <div class="kpi"><span class="muted kecil">Layanan</span><b>{esc(SERVICE)}</b></div>
      <div class="kpi"><span class="muted kecil">Database</span><b>{hum(DB_PATH.stat().st_size) if DB_PATH.exists() else '-'}</b></div>
      <div class="kpi"><span class="muted kecil">Waktu box</span><b>{esc(now())}</b></div>
    </div>
    <div class="row" style="margin:14px 0">
      <a href="{U("/diagnosa")}"><button>🔍 Diagnosa lengkap</button></a>
      <a href="{U("/backup")}"><button class="ghost">💾 Buat backup</button></a>
      <a href="{U("/diagnosa/laporan")}"><button class="ghost">📋 Laporan untuk AI</button></a>
      {'' if READ_ONLY else f'<form method="post" action="{U('/layanan/restart')}" style="display:inline"><button class="danger">♻️ Restart {esc(SERVICE)}</button></form>'}
    </div>
    <h2>Ringkasan cek cepat</h2>
    <div class="grid">{kartu}</div>
    <h2>Ringkasan data (baca-saja)</h2>
    <div class="grid">{ringkas_data()}</div>"""
    return page(request, "/", "Ringkasan", ringkas)


# ---------------------------------------------------------------- berkas
def daftar(path: Path) -> list[dict]:
    out = []
    try:
        for p in sorted(path.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
            if p.name in ("venv", "__pycache__", ".git"):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            out.append({"nama": p.name, "dir": p.is_dir(), "ukuran": st.st_size,
                        "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%d-%m %H:%M"),
                        "teks": p.is_file() and p.suffix.lower() in TEXT_EXT})
    except OSError as exc:
        out.append({"nama": f"error: {exc}", "dir": False, "ukuran": 0, "mtime": "-", "teks": False})
    return out


async def health():
    """Tanpa login: dipakai monitor/watchdog."""
    rc, out = sh(["systemctl", "is-active", SERVICE])
    aktif = out.strip()
    db_ok = False
    try:
        with contextlib.closing(db_ro()) as c:
            db_ok = c.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.Error:
        pass
    sehat = aktif == "active" and db_ok
    return {"sehat": sehat, "layanan": aktif, "db": db_ok, "waktu": now()}


@router.get("/berkas",response_class=HTMLResponse)
@app.get("/berkas",response_class=HTMLResponse)
async def berkas(request: Request, p: str = ""):
    r = butuh_login(request, "/berkas")
    if r:
        return r
    target = (Path(p) if p else APP_DIR)
    if not target.is_absolute():
        target = APP_DIR / target
    if not aman(target) or not target.is_dir():
        return page(request, "/berkas", "Berkas", '<div class="card bad">Folder tidak diizinkan.</div>')
    target = target.resolve()
    bag = []
    cur = target
    akar = APP_DIR.resolve()
    while True:
        bag.insert(0, f'<a href="/berkas?p={esc(cur)}">{esc(cur.name or str(cur))}</a>')
        if cur == akar or cur.parent == cur:
            break
        cur = cur.parent
    bread = ' / '.join(bag)
    baris = ""
    if target != akar:
        baris += ('<tr><td>📁 <a href="{U("/berkas?p=%s")}">..</a></td><td></td><td></td><td></td></tr>'
                  % esc(target.parent))
    for f in daftar(target):
        nama = esc(f["nama"])
        if f["dir"]:
            sel = f'<td>📁 <a href="/berkas?p={esc(target / f["nama"])}">{nama}</a></td>'
            aksi = ""
        else:
            sel = (f'<td>📄 <a href="/berkas/lihat?p={esc(target / f["nama"])}">{nama}</a></td>'
                   if f["teks"] else f'<td>📄 {nama}</td>')
            aksi = (f'<a href="/berkas/unduh?p={esc(target / f["nama"])}">unduh</a>'
                    + (f' · <a href="/berkas/lihat?p={esc(target / f["nama"])}">lihat</a>' if f["teks"] else ""))
        baris += (f'<tr>{sel}<td>{esc(hum(f["ukuran"])) if not f["dir"] else "-"}</td>'
                  f'<td class="muted kecil">{esc(f["mtime"])}</td><td class="kecil">{aksi}</td></tr>')
    entri = daftar(target)
    isi = f"""<div class="bread">{bread}</div>
    <div class="card">
      <div class="row" style="justify-content:space-between">
        <span class="muted kecil">{len(entri)} entri · hanya folder aplikasi & panel</span>
        <a href="/berkas/lihat?p={esc(target)}"><button class="ghost">＋ Berkas baru</button></a>
      </div>
    </div>
    <table><thead><tr><th>Nama</th><th>Ukuran</th><th>Diubah</th><th></th></tr></thead>
    <tbody>{baris}</tbody></table>"""
    return page(request, "/berkas", "Berkas", isi)


@router.get("/berkas/lihat",response_class=HTMLResponse)
@app.get("/berkas/lihat",response_class=HTMLResponse)
async def berkas_lihat(request: Request, p: str, baru: int = 0):
    r = butuh_login(request, "/berkas")
    if r:
        return r
    path = Path(p)
    if not path.is_absolute():
        path = APP_DIR / path
    if not aman(path):
        return page(request, "/berkas", "Berkas", '<div class="card bad">Path tidak diizinkan.</div>')
    isi_teks = ""
    if path.exists() and path.is_file() and not baru:
        if path.suffix.lower() not in TEXT_EXT and path.stat().st_size > 2_000_000:
            return page(request, "/berkas", "Berkas", '<div class="card bad">Bukan berkas teks.</div>')
        isi_teks = path.read_text(encoding="utf-8", errors="replace")
    pesan = ""
    if request.query_params.get("simpan") == "1":
        pesan = '<div class="card ok">Tersimpan.</div>'
    if request.query_params.get("error"):
        pesan = f'<div class="card bad">{esc(request.query_params["error"])}</div>'
    isi = f"""{pesan}
    <div class="card">
      <div class="row" style="justify-content:space-between">
        <span class="bread" style="margin:0">{esc(path)}</span>
        <span class="muted kecil">{hum(path.stat().st_size) if path.exists() else 'baru'}</span>
      </div>
      <form method="post" action="{U('/berkas/simpan')}">
        <input type="hidden" name="p" value="{esc(path)}">
        <textarea name="isi" spellcheck="false"{' readonly' if READ_ONLY else ''}>{esc(isi_teks)}</textarea>
        <div class="row" style="margin-top:10px">
          {'' if READ_ONLY else '<button>💾 Simpan</button>'}
          <a href="/berkas?p={esc(path.parent)}"><button type="button" class="ghost">{'Kembali' if READ_ONLY else 'Batal'}</button></a>
          <span class="muted kecil">{'mode baca-saja (READ_ONLY=1) — isi tidak bisa diubah dari sini' if READ_ONLY else '.py diperiksa py_compile dulu · .bak dibuat otomatis'}</span>
        </div>
      </form>
    </div>"""
    return page(request, "/berkas", "Editor berkas", isi)


@router.post("/berkas/simpan")
@app.post("/berkas/simpan")
async def berkas_simpan(request: Request, p: str = Form(...), isi: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    blok = gerbang_tulis(U("/berkas"))
    if blok:
        return blok
    path = Path(p)
    if not aman(path) or not path.parent.exists():
        return RedirectResponse(U("/berkas?p=/opt/absensi-v2&error=Path%20tidak%20diizinkan"),
                                status_code=303)
    lama = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    if path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + f".bak-{stempel()}"))
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(isi, encoding="utf-8")
    if path.suffix == ".py":
        rc, out = sh([str(PY), "-m", "py_compile", str(tmp)])
        if rc != 0:
            tmp.unlink(missing_ok=True)
            msg = urllib.parse.quote(f"py_compile gagal, tidak disimpan: {out[-400:]}")
            return RedirectResponse(f"/berkas/lihat?p={urllib.parse.quote(str(path))}&error={msg}",
                                    status_code=303)
    os.replace(tmp, path)
    if path.suffix in (".py",) and lama != isi:
        pass
    return RedirectResponse(
        f"/berkas/lihat?p={urllib.parse.quote(str(path))}&simpan=1", status_code=303)


@router.get("/berkas/unduh")
@app.get("/berkas/unduh")
async def berkas_unduh(request: Request, p: str):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    path = Path(p)
    if not aman(path) or not path.is_file():
        return PlainTextResponse("tidak diizinkan", status_code=403)
    return FileResponse(path, filename=path.name)


# ---------------------------------------------------------------- database
@router.get("/db",response_class=HTMLResponse)
@app.get("/db",response_class=HTMLResponse)
async def db_index(request: Request, pesan: str = "", error: str = ""):
    r = butuh_login(request, "/db")
    if r:
        return r
    tabel = tabel_db()
    baris = ""
    for t in tabel:
        n = hitung(t)
        baris += (f'<tr><td><a href="/db/tabel/{esc(t)}">{esc(t)}</a></td>'
                  f'<td>{n}</td></tr>')
    isi = f"""{f'<div class="card ok">{esc(pesan)}</div>' if pesan else ''}
    {f'<div class="card bad">{esc(error)}</div>' if error else ''}
    <div class="grid">
      <div class="kpi"><span class="muted kecil">Berkas</span><b class="kecil">{esc(DB_PATH)}</b></div>
      <div class="kpi"><span class="muted kecil">Ukuran</span><b>{hum(DB_PATH.stat().st_size) if DB_PATH.exists() else '-'}</b></div>
      <div class="kpi"><span class="muted kecil">Tabel</span><b>{len(tabel)}</b></div>
    </div>
    <h2>Tabel</h2>
    <table><thead><tr><th>Tabel</th><th>Baris</th></tr></thead><tbody>{baris}</tbody></table>
    <h2>SQL baca-saja</h2>
    <div class="card">
      <form method="post" action="{U('/db/sql')}">
        <textarea name="sql" style="min-height:110px">SELECT shop_code, shop_name, agent_url, ip_ranges FROM shops;</textarea>
        <div class="row" style="margin-top:10px"><button>Jalankan</button>
        <span class="muted kecil">hanya SELECT / WITH / PRAGMA · maks 200 baris</span></div>
      </form>
    </div>"""
    return page(request, "/db", "Database", isi)


@router.get("/db/tabel/{tabel}",response_class=HTMLResponse)
@app.get("/db/tabel/{tabel}",response_class=HTMLResponse)
async def db_tabel(request: Request, tabel: str, hal: int = 1, urut: str = "", arah: str = "asc"):
    r = butuh_login(request, "/db")
    if r:
        return r
    if tabel not in tabel_db():
        return page(request, "/db", "Database", '<div class="card bad">Tabel tidak ada.</div>')
    per = 50
    offset = max(0, (hal - 1) * per)
    kolom = [c["name"] for c in q(f'PRAGMA table_info("{tabel}")')]
    order = ""
    if urut in kolom:
        order = f' ORDER BY "{urut}" {"desc" if arah == "desc" else "asc"}'
    rows = q(f'SELECT * FROM "{tabel}"{order} LIMIT {per} OFFSET {offset}')
    total = hitung(tabel)
    skema = q("SELECT sql FROM sqlite_master WHERE name=?", (tabel,))
    head = "".join(f"<th>{esc(c)}</th>" for c in kolom)
    body = ""
    for row in rows:
        tds = ""
        for c in kolom:
            v = row[c]
            tds += f'<td class="kecil">{esc(v) if v is not None else "<span class=muted>NULL</span>"}</td>'
        body += f"<tr>{tds}</tr>"
    hal_max = max(1, (total + per - 1) // per)
    navi = (f'<div class="row" style="margin-top:10px">'
            f'<a href="/db/tabel/{esc(tabel)}?hal={max(1, hal - 1)}"><button class="ghost">‹ Sebelumnya</button></a>'
            f'<span class="muted kecil">hal {hal} / {hal_max} · {total} baris</span>'
            f'<a href="/db/tabel/{esc(tabel)}?hal={min(hal_max, hal + 1)}"><button class="ghost">Berikutnya ›</button></a></div>')
    isi = f"""<div class="card">
      <div class="row" style="justify-content:space-between">
        <b>{esc(tabel)}</b><a href="{U("/db")}">‹ semua tabel</a>
      </div>
      <pre>{esc(skema[0]["sql"] if skema else "")}</pre>
    </div>
    <div style="overflow:auto"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>
    {navi}"""
    return page(request, "/db", f"Tabel {tabel}", isi)


@router.post("/db/sql",response_class=HTMLResponse)
@app.post("/db/sql",response_class=HTMLResponse)
async def db_sql(request: Request, sql: str = Form("")):
    r = butuh_login(request, "/db")
    if r:
        return r
    bersih = sql.strip().rstrip(";")
    if not re.match(r"(?is)^(select|with|pragma)\b", bersih):
        return page(request, "/db", "SQL", '<div class="card bad">Hanya SELECT/WITH/PRAGMA.</div>')
    if ";" in bersih:
        return page(request, "/db", "SQL", '<div class="card bad">Satu pernyataan saja.</div>')
    try:
        with contextlib.closing(db_ro()) as c:
            cur = c.execute(bersih)
            kolom = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(200)
        head = "".join(f"<th>{esc(k)}</th>" for k in kolom)
        body = "".join("<tr>" + "".join(f'<td class="kecil">{esc(v)}</td>' for v in tuple(r_)) + "</tr>"
                       for r_ in rows)
        isi = f"""<div class="card kecil muted">{len(rows)} baris (maks 200)</div>
        <div style="overflow:auto"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>
        <p style="margin-top:14px"><a href="{U("/db")}">‹ kembali</a></p>"""
        return page(request, "/db", "Hasil SQL", isi)
    except sqlite3.Error as exc:
        return page(request, "/db", "SQL", f'<div class="card bad">{esc(exc)}</div><p><a href="{U("/db")}">‹ kembali</a></p>')


# ---------------------------------------------------------------- data (baca-saja)
def rp(v) -> str:
    try:
        return "Rp " + f"{int(v or 0):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "Rp 0"


def bulan_ini() -> str:
    return datetime.now().strftime("%Y-%m")


def tabel_sql(sql: str, params: tuple = ()) -> list[tuple]:
    return [tuple(r) for r in q(sql, params)]


def tampil_tabel(kolom: list[str], baris: list[tuple], kosong: str = "tidak ada data") -> str:
    if not baris:
        return f'<div class="card muted kecil">{esc(kosong)}</div>'
    head = "".join(f"<th>{esc(k)}</th>" for k in kolom)
    body = ""
    for r in baris:
        tds = ""
        for x in r:
            if x is None or x == "":
                tds += '<td class="kecil"><span class="muted">–</span></td>'
            else:
                tds += f'<td class="kecil">{esc(x)}</td>'
        body += f"<tr>{tds}</tr>"
    return (f'<div style="overflow:auto"><table><thead><tr>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


def kpi(judul: str, nilai: str, ket: str = "") -> str:
    return (f'<div class="kpi"><span class="muted kecil">{esc(judul)}</span>'
            f'<b>{esc(nilai)}</b>'
            + (f'<span class="muted kecil">{esc(ket)}</span>' if ket else "") + "</div>")


def staf(bulan: str = "") -> list[dict]:
    bulan = bulan or bulan_ini()
    rows = q("""
        SELECT e.emp_id, e.full_name, e.telegram_id, e.role, e.salary_type,
               e.salary_schedule, e.base_salary, e.bonus_balance, e.is_active,
               (SELECT COUNT(*) FROM employee_devices d
                 WHERE d.emp_id = e.emp_id AND d.status = 'approved') AS n_dev,
               (SELECT COUNT(*) FROM attendances a
                 WHERE a.emp_id = e.emp_id AND substr(a.work_date,1,7) = ?) AS n_bulan,
               (SELECT MAX(a.work_date) FROM attendances a WHERE a.emp_id = e.emp_id) AS terakhir,
               (SELECT COALESCE(SUM(c.amount),0) FROM cash_advances c
                 WHERE c.emp_id = e.emp_id AND c.status IN ('pending','approved')) AS kasbon_aktif
        FROM employees e ORDER BY e.is_active DESC, e.emp_id""", (bulan,))
    return [dict(r) for r in rows]


@router.get("/karyawan",response_class=HTMLResponse)
@app.get("/karyawan",response_class=HTMLResponse)
async def karyawan(request: Request, bulan: str = ""):
    r = butuh_login(request, "/karyawan")
    if r:
        return r
    bulan = bulan or bulan_ini()
    data = staf(bulan)
    aktif = [s for s in data if s["is_active"]]
    total_bonus = sum(s["bonus_balance"] or 0 for s in data)
    total_pokok = sum(s["base_salary"] or 0 for s in aktif)
    total_kasbon = sum(s["kasbon_aktif"] or 0 for s in data)
    kartu = "".join([
        kpi("Karyawan aktif", str(len(aktif)), f"{len(data)} total"),
        kpi("Gaji pokok / periode", rp(total_pokok), "jumlah semua karyawan aktif"),
        kpi("Saldo bonus", rp(total_bonus), "belum diambil"),
        kpi("Kasbon aktif", rp(total_kasbon), "pending + disetujui"),
    ])
    baris = "".join(
        f"<tr><td class='kecil'><b>{esc(s['emp_id'])}</b></td>"
        f"<td class='kecil'>{esc(s['full_name'])}</td>"
        f"<td class='kecil'><span class='tag'>{esc(s['role'])}</span></td>"
        f"<td class='kecil'>{esc(s['salary_type'])}<span class='muted'> / {esc(s['salary_schedule'])}</span></td>"
        f"<td class='kecil'>{esc(rp(s['base_salary']))}</td>"
        f"<td class='kecil'>{esc(rp(s['bonus_balance']))}</td>"
        f"<td class='kecil'>{esc(s['n_bulan'])}</td>"
        f"<td class='kecil muted'>{esc(s['terakhir'] or '–')}</td>"
        f"<td class='kecil'>{esc(s['n_dev'])}</td>"
        f"<td class='kecil muted'>{esc(s['telegram_id'] or '–')}</td>"
        f"<td class='kecil'>{'<span class=pill p-ok>aktif</span>' if s['is_active'] else '<span class=pill p-bad>nonaktif</span>'}</td></tr>"
        for s in data)
    isi = f"""<div class="grid">{kartu}</div>
    <div class="card"><form method="get" class="row">
      <label class="muted kecil">Absensi dihitung untuk bulan</label>
      <input type="month" name="bulan" value="{esc(bulan)}" style="max-width:170px">
      <button class="ghost">Tampilkan</button></form></div>
    <h2>Daftar karyawan</h2>
    <div style="overflow:auto"><table><thead><tr><th>ID</th><th>Nama</th><th>Peran</th>
      <th>Gaji</th><th>Pokok</th><th>Saldo bonus</th><th>Absen {esc(bulan)}</th>
      <th>Absen terakhir</th><th>HP</th><th>Telegram</th><th>Status</th></tr></thead>
      <tbody>{baris}</tbody></table></div>"""
    return page(request, "/karyawan", "Karyawan", isi)


@router.get("/absen",response_class=HTMLResponse)
@app.get("/absen",response_class=HTMLResponse)
async def absen(request: Request, bulan: str = "", emp: str = "", cari: str = ""):
    r = butuh_login(request, "/absen")
    if r:
        return r
    bulan = bulan or bulan_ini()
    where, par = ["substr(a.work_date,1,7) = ?"], [bulan]
    if emp:
        where.append("a.emp_id = ?")
        par.append(emp)
    if cari:
        where.append("(a.mac_address_used LIKE ? OR e.full_name LIKE ?)")
        par += [f"%{cari}%", f"%{cari}%"]
    sql = ("SELECT a.work_date, a.emp_id, e.full_name, a.check_in_time, a.mac_address_used,"
           " a.is_early, a.is_first_arrival, a.bonus_awarded, a.created_at"
           " FROM attendances a LEFT JOIN employees e ON e.emp_id = a.emp_id"
           f" WHERE {' AND '.join(where)} ORDER BY a.work_date DESC, a.check_in_time DESC LIMIT 500")
    rows = tabel_sql(sql, tuple(par))
    hari_ini = datetime.now().strftime("%Y-%m-%d")
    hadir_hari_ini = sum(1 for x in rows if x[0] == hari_ini)
    unik = len({x[1] for x in rows})
    mac = sum(1 for x in rows if str(x[4]).startswith("LOKASI:TEMPAT_LAIN"))
    kartu = "".join([
        kpi("Baris absensi", str(len(rows)), f"bulan {bulan}"),
        kpi("Hadir hari ini", str(hadir_hari_ini), hari_ini),
        kpi("Karyawan unik", str(unik), "yang tercatat bulan ini"),
        kpi("Absen 'tempat lain'", str(mac), "di luar jaringan toko"),
    ])
    baris = "".join(
        f"<tr><td class='kecil'>{esc(x[0])}</td><td class='kecil'><b>{esc(x[2] or x[1])}</b>"
        f"<span class='muted'> {esc(x[1])}</span></td>"
        f"<td class='kecil'>{esc(x[3])}</td>"
        f"<td class='kecil'>{esc(x[4])}</td>"
        f"<td class='kecil'>{'✅' if x[5] else ''}{' 🥇' if x[6] else ''}</td>"
        f"<td class='kecil'>{esc(rp(x[7])) if x[7] else ''}</td>"
        f"<td class='kecil muted'>{esc(x[8])}</td></tr>" for x in rows)
    opsi = "".join(f'<option value="{esc(s["emp_id"])}" {"selected" if s["emp_id"] == emp else ""}>'
                   f'{esc(s["emp_id"])} · {esc(s["full_name"])}</option>'
                   for s in staf())
    isi = f"""<div class="grid">{kartu}</div>
    <div class="card"><form method="get" class="row">
      <input type="month" name="bulan" value="{esc(bulan)}" style="max-width:160px">
      <select name="emp" style="max-width:240px"><option value="">semua karyawan</option>{opsi}</select>
      <input type="text" name="cari" value="{esc(cari)}" placeholder="cari nama / lokasi" style="max-width:200px">
      <button class="ghost">Terapkan</button>
      <span class="muted kecil">maks 500 baris terbaru</span>
    </form></div>
    <div style="overflow:auto"><table><thead><tr><th>Tanggal</th><th>Karyawan</th><th>Jam masuk</th>
      <th>Lokasi / MAC</th><th>Tanda</th><th>Bonus</th><th>Dicatat</th></tr></thead>
      <tbody>{baris or '<tr><td colspan=7 class=muted>belum ada absensi pada bulan ini</td></tr>'}</tbody></table></div>"""
    return page(request, "/absen", "Absensi", isi)


@router.get("/gaji",response_class=HTMLResponse)
@app.get("/gaji",response_class=HTMLResponse)
async def gaji(request: Request, emp: str = "", bulan: str = ""):
    r = butuh_login(request, "/gaji")
    if r:
        return r
    bulan = bulan or bulan_ini()
    where, par = ["substr(p.paid_at,1,7) = ?"], [bulan]
    if emp:
        where.append("p.emp_id = ?")
        par.append(emp)
    rows = tabel_sql(
        "SELECT p.id, p.emp_id, e.full_name, p.period_label, p.salary_type, p.base_salary,"
        " p.total_bonus, p.total_kasbon, p.total_gaji_muka, p.net_salary, p.paid_by,"
        " p.paid_at, p.accept_status"
        " FROM payrolls p LEFT JOIN employees e ON e.emp_id = p.emp_id"
        f" WHERE {' AND '.join(where)} ORDER BY p.paid_at DESC LIMIT 300", tuple(par))
    total = sum(int(x[9] or 0) for x in rows)
    bonus = sum(int(x[6] or 0) for x in rows)
    kasbon = sum(int(x[7] or 0) for x in rows)
    nunggu = sum(1 for x in rows if (x[12] or "") == "pending")
    kartu = "".join([
        kpi("Slip gaji", str(len(rows)), f"bulan {bulan}"),
        kpi("Total dibayar", rp(total), "net semua slip"),
        kpi("Bonus dibayar", rp(bonus)),
        kpi("Kasbon dipotong", rp(kasbon)),
        kpi("Menunggu konfirmasi", str(nunggu), "belum diterima karyawan"),
    ])
    baris = "".join(
        f"<tr><td class='kecil muted'>#{esc(x[0])}</td><td class='kecil'><b>{esc(x[2] or x[1])}</b></td>"
        f"<td class='kecil'>{esc(x[3])}</td><td class='kecil'>{esc(x[4])}</td>"
        f"<td class='kecil'>{esc(rp(x[5]))}</td><td class='kecil'>{esc(rp(x[6]))}</td>"
        f"<td class='kecil'>{esc(rp(x[7]))}</td><td class='kecil'>{esc(rp(x[8]))}</td>"
        f"<td class='kecil'><b>{esc(rp(x[9]))}</b></td>"
        f"<td class='kecil muted'>{esc(x[10] or '–')}</td><td class='kecil muted'>{esc(x[11])}</td>"
        f"<td class='kecil'><span class='pill {'p-ok' if (x[12] or '') == 'accepted' else 'p-warn'}'>"
        f"{esc(x[12] or '–')}</span></td></tr>" for x in rows)
    opsi = "".join(f'<option value="{esc(s["emp_id"])}" {"selected" if s["emp_id"] == emp else ""}>'
                   f'{esc(s["emp_id"])} · {esc(s["full_name"])}</option>' for s in staf())
    isi = f"""<div class="grid">{kartu}</div>
    <div class="card"><form method="get" class="row">
      <input type="month" name="bulan" value="{esc(bulan)}" style="max-width:160px">
      <select name="emp" style="max-width:240px"><option value="">semua karyawan</option>{opsi}</select>
      <button class="ghost">Terapkan</button>
      <span class="muted kecil">difilter dari tanggal dibayar (paid_at)</span>
    </form></div>
    <div style="overflow:auto"><table><thead><tr><th>#</th><th>Karyawan</th><th>Periode</th>
      <th>Tipe</th><th>Gaji pokok</th><th>Bonus</th><th>Kasbon</th><th>Uang muka</th><th>Net</th>
      <th>Dibayar oleh</th><th>Tanggal</th><th>Konfirmasi</th></tr></thead>
      <tbody>{baris or '<tr><td colspan=12 class=muted>belum ada penggajian pada bulan ini</td></tr>'}</tbody></table></div>"""
    return page(request, "/gaji", "Gaji", isi)


@router.get("/bonus",response_class=HTMLResponse)
@app.get("/bonus",response_class=HTMLResponse)
async def bonus(request: Request, emp: str = "", bulan: str = ""):
    r = butuh_login(request, "/bonus")
    if r:
        return r
    bulan = bulan or bulan_ini()
    rules = q("SELECT * FROM bonus_rules WHERE id=1")
    where, par = ["substr(b.ref_date,1,7) = ?"], [bulan]
    if emp:
        where.append("b.emp_id = ?")
        par.append(emp)
    rows = tabel_sql(
        "SELECT b.created_at, b.emp_id, e.full_name, b.entry_type, b.amount, b.balance_after,"
        " b.ref_date, b.notes FROM bonus_ledger b LEFT JOIN employees e ON e.emp_id = b.emp_id"
        f" WHERE {' AND '.join(where)} ORDER BY b.id DESC LIMIT 300", tuple(par))
    masuk = sum(int(x[4] or 0) for x in rows if x[3] != "payroll_reset")
    reset = sum(int(x[4] or 0) for x in rows if x[3] == "payroll_reset")
    saldo = sum(int(s["bonus_balance"] or 0) for s in staf())
    kartu = "".join([
        kpi("Saldo bonus semua", rp(saldo), "belum diambil"),
        kpi("Bonus masuk", rp(masuk), f"bulan {bulan}"),
        kpi("Direset saat gajian", rp(reset), "dipotong/diambil"),
        kpi("Entri ledger", str(len(rows)), "maks 300"),
    ])
    aturan = ""
    if rules:
        x = rules[0]
        aturan = (f'<div class="card"><h2 style="margin-top:0">Aturan bonus</h2>'
                  f'<div class="row kecil">'
                  f'<span class="tag">cutoff {esc(x["cutoff_time"])}</span>'
                  f'<span class="tag">bonus pagi {esc(rp(x["early_bonus"]))}</span>'
                  f'<span class="tag">bonus pertama {esc(rp(x["first_bonus"]))}</span>'
                  f'<span class="tag">Senin–Sabtu {esc(x["window_start_wd"])}–{esc(x["window_end_wd"])}</span>'
                  f'<span class="tag">Minggu {esc(x["window_start_sun"])}–{esc(x["window_end_sun"])}</span>'
                  f'<span class="tag">diubah {esc(x["updated_at"])}</span></div></div>')
    baris = "".join(
        f"<tr><td class='kecil'>{esc(x[0])}</td><td class='kecil'><b>{esc(x[2] or x[1])}</b></td>"
        f"<td class='kecil'><span class='tag'>{esc(x[3])}</span></td>"
        f"<td class='kecil'>{esc(rp(x[4]))}</td><td class='kecil'>{esc(rp(x[5]))}</td>"
        f"<td class='kecil muted'>{esc(x[6])}</td><td class='kecil muted'>{esc(x[7] or '')}</td></tr>"
        for x in rows)
    saldo_rows = tabel_sql("SELECT emp_id, full_name, bonus_balance FROM employees"
                           " ORDER BY bonus_balance DESC")
    opsi = "".join(f'<option value="{esc(s["emp_id"])}" {"selected" if s["emp_id"] == emp else ""}>'
                   f'{esc(s["emp_id"])} · {esc(s["full_name"])}</option>' for s in staf())
    isi = f"""<div class="grid">{kartu}</div>
    {aturan}
    <h2>Saldo per karyawan</h2>
    {tampil_tabel(["ID", "Nama", "Saldo bonus"],
                  [(x[0], x[1], rp(x[2])) for x in saldo_rows])}
    <h2>Riwayat bonus</h2>
    <div class="card"><form method="get" class="row">
      <input type="month" name="bulan" value="{esc(bulan)}" style="max-width:160px">
      <select name="emp" style="max-width:240px"><option value="">semua karyawan</option>{opsi}</select>
      <button class="ghost">Terapkan</button></form></div>
    <div style="overflow:auto"><table><thead><tr><th>Dicatat</th><th>Karyawan</th><th>Jenis</th>
      <th>Nominal</th><th>Saldo setelah</th><th>Tanggal acuan</th><th>Catatan</th></tr></thead>
      <tbody>{baris or '<tr><td colspan=7 class=muted>belum ada entri bonus bulan ini</td></tr>'}</tbody></table></div>"""
    return page(request, "/bonus", "Bonus", isi)


@router.get("/kasbon",response_class=HTMLResponse)
@app.get("/kasbon",response_class=HTMLResponse)
async def kasbon(request: Request, emp: str = ""):
    r = butuh_login(request, "/kasbon")
    if r:
        return r
    where, par = "1=1", []
    if emp:
        where, par = "c.emp_id = ?", [emp]
    rows = tabel_sql(
        "SELECT c.id, c.emp_id, e.full_name, c.amount, c.reason, c.status, c.approved_by,"
        " c.approved_at, c.settled_at, c.created_at"
        " FROM cash_advances c LEFT JOIN employees e ON e.emp_id = c.emp_id"
        f" WHERE {where} ORDER BY c.id DESC LIMIT 300", tuple(par))
    agg = {s: 0 for s in ("pending", "approved", "settled", "rejected")}
    for x in rows:
        agg[x[5]] = agg.get(x[5], 0) + int(x[3] or 0)
    kartu = "".join([
        kpi("Menunggu", rp(agg["pending"]), f"{sum(1 for x in rows if x[5] == 'pending')} pengajuan"),
        kpi("Disetujui", rp(agg["approved"]), f"{sum(1 for x in rows if x[5] == 'approved')} pengajuan"),
        kpi("Sudah lunas", rp(agg["settled"]), f"{sum(1 for x in rows if x[5] == 'settled')} pengajuan"),
        kpi("Ditolak", rp(agg["rejected"]), f"{sum(1 for x in rows if x[5] == 'rejected')} pengajuan"),
    ])
    warna = {"pending": "p-warn", "approved": "p-warn", "settled": "p-ok", "rejected": "p-bad"}
    baris = "".join(
        f"<tr><td class='kecil muted'>#{esc(x[0])}</td><td class='kecil'><b>{esc(x[2] or x[1])}</b></td>"
        f"<td class='kecil'>{esc(rp(x[3]))}</td><td class='kecil'>{esc(x[4] or '–')}</td>"
        f"<td class='kecil'><span class='pill {warna.get(x[5], '')}'>{esc(x[5])}</span></td>"
        f"<td class='kecil muted'>{esc(x[6] or '–')}</td><td class='kecil muted'>{esc(x[7] or '–')}</td>"
        f"<td class='kecil muted'>{esc(x[9])}</td></tr>" for x in rows)
    opsi = "".join(f'<option value="{esc(s["emp_id"])}" {"selected" if s["emp_id"] == emp else ""}>'
                   f'{esc(s["emp_id"])} · {esc(s["full_name"])}</option>' for s in staf())
    isi = f"""<div class="grid">{kartu}</div>
    <div class="card"><form method="get" class="row">
      <select name="emp" style="max-width:240px"><option value="">semua karyawan</option>{opsi}</select>
      <button class="ghost">Terapkan</button></form></div>
    <div style="overflow:auto"><table><thead><tr><th>#</th><th>Karyawan</th><th>Nominal</th>
      <th>Alasan</th><th>Status</th><th>Disetujui oleh</th><th>Tanggal setuju</th>
      <th>Diajukan</th></tr></thead>
      <tbody>{baris or '<tr><td colspan=8 class=muted>belum ada pengajuan kasbon</td></tr>'}</tbody></table></div>"""
    return page(request, "/kasbon", "Kasbon", isi)


@router.get("/libur",response_class=HTMLResponse)
@app.get("/libur",response_class=HTMLResponse)
async def libur(request: Request):
    r = butuh_login(request, "/libur")
    if r:
        return r
    hari_ini = datetime.now().strftime("%Y-%m-%d")
    mendatang = tabel_sql(
        "SELECT l.leave_date, l.emp_id, e.full_name, l.leave_type, l.created_at"
        " FROM leaves l LEFT JOIN employees e ON e.emp_id = l.emp_id"
        " WHERE l.leave_date >= ? ORDER BY l.leave_date LIMIT 100", (hari_ini,))
    semua = tabel_sql(
        "SELECT l.leave_date, l.emp_id, e.full_name, l.leave_type, l.created_at"
        " FROM leaves l LEFT JOIN employees e ON e.emp_id = l.emp_id"
        " ORDER BY l.leave_date DESC LIMIT 100")
    kartu = "".join([
        kpi("Libur mendatang", str(len(mendatang)), "hari ini & setelahnya"),
        kpi("Total catatan libur", str(len(semua))),
    ])
    isi = f"""<div class="grid">{kartu}</div>
    <h2>Libur mendatang</h2>
    {tampil_tabel(["Tanggal", "ID", "Nama", "Jenis", "Dicatat"],
                  [(x[0], x[1], x[2], x[3], x[4]) for x in mendatang], "tidak ada libur mendatang")}
    <h2>Riwayat libur</h2>
    {tampil_tabel(["Tanggal", "ID", "Nama", "Jenis", "Dicatat"],
                  [(x[0], x[1], x[2], x[3], x[4]) for x in semua], "belum ada catatan libur")}"""
    return page(request, "/libur", "Libur", isi)


@router.get("/peringkat",response_class=HTMLResponse)
@app.get("/peringkat",response_class=HTMLResponse)
async def peringkat(request: Request, bulan: str = ""):
    r = butuh_login(request, "/peringkat")
    if r:
        return r
    bulan = bulan or bulan_ini()
    rajin = tabel_sql(
        "SELECT e.full_name, a.emp_id, COUNT(*) AS n, MIN(a.check_in_time) AS paling_awal,"
        " AVG(CAST(substr(a.check_in_time,1,2) AS INTEGER)*60 + CAST(substr(a.check_in_time,4,2) AS INTEGER)) AS mnt"
        " FROM attendances a LEFT JOIN employees e ON e.emp_id = a.emp_id"
        " WHERE substr(a.work_date,1,7) = ? GROUP BY a.emp_id ORDER BY n DESC, mnt ASC LIMIT 20", (bulan,))
    bonus = tabel_sql(
        "SELECT e.full_name, b.emp_id, SUM(b.amount) AS total"
        " FROM bonus_ledger b LEFT JOIN employees e ON e.emp_id = b.emp_id"
        " WHERE substr(b.ref_date,1,7) = ? AND b.entry_type != 'payroll_reset'"
        " GROUP BY b.emp_id ORDER BY total DESC LIMIT 20", (bulan,))
    kasbon_rows = tabel_sql(
        "SELECT e.full_name, c.emp_id, SUM(c.amount) AS total, COUNT(*) AS n"
        " FROM cash_advances c LEFT JOIN employees e ON e.emp_id = c.emp_id"
        " WHERE c.status IN ('pending','approved') GROUP BY c.emp_id ORDER BY total DESC LIMIT 20")
    telat = tabel_sql(
        "SELECT e.full_name, a.emp_id, COUNT(*) AS n,"
        " AVG(CAST(substr(a.check_in_time,1,2) AS INTEGER)*60 + CAST(substr(a.check_in_time,4,2) AS INTEGER)) AS mnt"
        " FROM attendances a LEFT JOIN employees e ON e.emp_id = a.emp_id"
        " WHERE substr(a.work_date,1,7) = ? GROUP BY a.emp_id ORDER BY mnt DESC LIMIT 20", (bulan,))

    def jam(mnt) -> str:
        try:
            m = int(round(float(mnt)))
            return f"{m // 60:02d}:{m % 60:02d}"
        except (TypeError, ValueError):
            return "–"

    isi = f"""<div class="card"><form method="get" class="row">
      <label class="muted kecil">Bulan</label>
      <input type="month" name="bulan" value="{esc(bulan)}" style="max-width:160px">
      <button class="ghost">Tampilkan</button>
      <span class="muted kecil">panel ini hanya untuk admin — nama karyawan ditampilkan penuh</span>
    </form></div>
    <h2>🥇 Paling rajin (jumlah hadir)</h2>
    {tampil_tabel(["Nama", "ID", "Hadir", "Paling awal", "Rata-rata masuk"],
                  [(x[0], x[1], x[2], x[3], jam(x[4])) for x in rajin], "belum ada data bulan ini")}
    <h2>🐢 Paling ngaret (rata-rata jam masuk)</h2>
    {tampil_tabel(["Nama", "ID", "Hadir", "Rata-rata masuk"],
                  [(x[0], x[1], x[2], jam(x[3])) for x in telat], "belum ada data bulan ini")}
    <h2>🎁 Bonus terbanyak</h2>
    {tampil_tabel(["Nama", "ID", "Total bonus"],
                  [(x[0], x[1], rp(x[2])) for x in bonus], "belum ada bonus bulan ini")}
    <h2>💸 Kasbon aktif</h2>
    {tampil_tabel(["Nama", "ID", "Total kasbon", "Jumlah pengajuan"],
                  [(x[0], x[1], rp(x[2]), x[3]) for x in kasbon_rows], "tidak ada kasbon aktif")}"""
    return page(request, "/peringkat", "Peringkat", isi)


# ---------------------------------------------------------------- menu bot
BTN_RE = re.compile(
    r'(?P<indent>\s*)\[InlineKeyboardButton\(text="(?P<text>(?:[^"\\]|\\.)*)",\s*'
    r'(?P<field>callback_data|url)="(?P<val>(?:[^"\\]|\\.)*)"\)\]')


def baca_menu() -> list[dict]:
    src = (APP_DIR / "bot.py").read_text(encoding="utf-8", errors="replace")
    hasil = []
    for i, line in enumerate(src.splitlines(), start=1):
        for m in BTN_RE.finditer(line):
            hasil.append({"baris": i, "teks": m.group("text"), "field": m.group("field"),
                          "nilai": m.group("val")})
    return hasil


@router.get("/menu",response_class=HTMLResponse)
@app.get("/menu",response_class=HTMLResponse)
async def menu_get(request: Request, pesan: str = "", error: str = ""):
    r = butuh_login(request, "/menu")
    if r:
        return r
    tombol = baca_menu()
    baris = ""
    for i, b in enumerate(tombol):
        baris += f"""<tr>
          <td class="kecil muted">{b['baris']}</td>
          <td><input type="text" name="t{i}" value="{esc(b['teks'])}"{' readonly' if READ_ONLY else ''}></td>
          <td class="kecil muted">{esc(b['field'])}</td>
          <td><input type="text" name="v{i}" value="{esc(b['nilai'])}"{' readonly' if READ_ONLY else ''}></td></tr>"""
    isi = f"""{f'<div class="card ok">{esc(pesan)}</div>' if pesan else ''}
    {f'<div class="card bad">{esc(error)}</div>' if error else ''}
    <div class="card">
      <div class="row" style="justify-content:space-between">
        <span class="muted kecil">{len(tombol)} tombol literal terdeteksi di bot.py
        (tombol dengan variabel seperti url=absen_url tidak diedit di sini)</span>
        <a href="{U("/berkas/lihat?p=/opt/absensi-v2/bot.py")}"><button class="ghost">Buka bot.py</button></a>
      </div>
    </div>
    <form method="post" action="{U('/menu/simpan')}">
      <div style="overflow:auto"><table>
        <thead><tr><th>Baris</th><th>Teks tombol</th><th>Jenis</th><th>Callback / URL</th></tr></thead>
        <tbody>{baris}</tbody></table></div>
      <div class="row" style="margin-top:14px">
        {'' if READ_ONLY else '''<label class="muted kecil"><input type="checkbox" name="restart" value="1"> restart layanan setelah simpan</label>
        <button>💾 Simpan menu</button>
        <span class="muted kecil">py_compile diperiksa · bot.py.bak-… dibuat otomatis</span>'''}
        <span class="muted kecil">{'mode baca-saja (READ_ONLY=1) — menu hanya bisa dilihat' if READ_ONLY else ''}</span>
      </div>
    </form>"""
    return page(request, "/menu", "Menu Bot", isi)


@router.post("/menu/simpan",response_class=HTMLResponse)
@app.post("/menu/simpan",response_class=HTMLResponse)
async def menu_simpan(request: Request):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    blok = gerbang_tulis(U("/menu"))
    if blok:
        return blok
    form = await request.form()
    bot_py = APP_DIR / "bot.py"
    src = bot_py.read_text(encoding="utf-8")
    tombol = baca_menu()
    baru: list[tuple[int, str, str, str]] = []
    for i, b in enumerate(tombol):
        t = str(form.get(f"t{i}", b["teks"]))
        v = str(form.get(f"v{i}", b["nilai"]))
        if t != b["teks"] or v != b["nilai"]:
            baru.append((b["baris"], b["teks"], t, v))
    if not baru:
        return RedirectResponse(U("/menu?pesan=tidak%20ada%20perubahan"), status_code=303)

    lines = src.splitlines(keepends=True)
    for baris_no, teks_lama, teks_baru, nilai_baru in baru:
        idx = baris_no - 1
        line = lines[idx]
        def _repl(m: re.Match) -> str:
            if m.group("text") != teks_lama:
                return m.group(0)
            return (f'{m.group("indent")}[InlineKeyboardButton(text="{teks_baru}", '
                    f'{m.group("field")}="{nilai_baru}")]')
        lines[idx] = BTN_RE.sub(_repl, line)
    hasil = "".join(lines)

    shutil.copy2(bot_py, bot_py.with_suffix(f".py.bak-{stempel()}"))
    tmp = bot_py.with_suffix(".py.tmp")
    tmp.write_text(hasil, encoding="utf-8")
    py = str(PY)
    rc, out = sh([py, "-m", "py_compile", str(tmp)])
    tmp.unlink(missing_ok=True)
    if rc != 0:
        return RedirectResponse(
            "/menu?error=" + urllib.parse.quote("py_compile gagal, tidak disimpan: " + out[-400:]),
            status_code=303)
    bot_py.write_text(hasil, encoding="utf-8")

    if str(form.get("restart", "")) == "1":
        sh(["systemctl", "restart", SERVICE], timeout=60)
        time.sleep(2)
        rc, out = sh(["systemctl", "is-active", SERVICE])
        return RedirectResponse(
            f"/menu?pesan=" + urllib.parse.quote(
                f"{len(baru)} tombol disimpan, layanan: {out.strip()}"), status_code=303)
    return RedirectResponse(
        f"/menu?pesan=" + urllib.parse.quote(
            f"{len(baru)} tombol disimpan (layanan belum di-restart)"), status_code=303)


# ---------------------------------------------------------------- log
@router.get("/log",response_class=HTMLResponse)
@app.get("/log",response_class=HTMLResponse)
async def log_page(request: Request, n: int = 250, cari: str = "", sumber: str = "file"):
    r = butuh_login(request, "/log")
    if r:
        return r
    if sumber == "journal":
        rc, out = sh(["journalctl", "-u", SERVICE, "--no-pager", "-n", "400"], timeout=25)
    else:
        if LOG_FILE.exists():
            with LOG_FILE.open("r", encoding="utf-8", errors="replace") as fh:
                baris = fh.readlines()[-400:]
            out = "".join(baris)
        else:
            out = f"(berkas {LOG_FILE} belum ada)"
    if cari:
        pola = cari.lower()
        out = "\n".join(l for l in out.splitlines() if pola in l.lower())
    baris_akhir = out.splitlines()[-n:]
    isi = f"""<div class="card">
        <form method="get" class="row" style="margin-bottom:10px">
          <select name="sumber" style="max-width:190px">
            <option value="file" {"selected" if sumber == "file" else ""}>absensi-v2.log</option>
            <option value="journal" {"selected" if sumber == "journal" else ""}>journalctl</option>
          </select>
          <input type="text" name="cari" value="{esc(cari)}" placeholder="filter teks (mis. error)" style="max-width:260px">
          <button class="ghost">Muat</button>
        </form>
        <pre>{"".join(esc(l) + chr(10) for l in baris_akhir) or "(kosong)"}</pre>
        <div class="muted kecil">{len(baris_akhir)} baris ditampilkan</div>
      </div>"""
    return page(request, "/log", "Log", isi)


# ---------------------------------------------------------------- backup
def buat_backup(catatan: str = "") -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    st = stempel()
    tmpdir = BACKUP_DIR / f".tmp-{st}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    try:
        if DB_PATH.exists():
            src = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
            dst = sqlite3.connect(tmpdir / "absensi.db")
            with dst:
                src.backup(dst)
            dst.close()
            src.close()
        for p in APP_DIR.iterdir():
            if p.name in ("venv", "__pycache__") or p.name.startswith("absensi.db"):
                continue
            if p.is_file() and ".bak-" not in p.name and p.suffix != ".tmp":
                shutil.copy2(p, tmpdir / p.name)
        env_panel = BASE / ".env"
        if env_panel.exists():
            shutil.copy2(env_panel, tmpdir / "panel.env")
        meta = [f"catatan: {catatan}", f"waktu: {now()}",
                f"host: {os.uname().nodename}", f"service: {SERVICE}"]
        for t in tabel_db():
            meta.append(f"baris {t}: {hitung(t)}")
        rc, ts = sh(["tailscale", "status", "--peers=false"])
        meta.append("tailscale:\n" + ts.strip())
        (tmpdir / "MANIFEST.txt").write_text("\n".join(meta) + "\n", encoding="utf-8")
        tar = BACKUP_DIR / f"absensi-{st}.tar.gz"
        with tarfile.open(tar, "w:gz") as tf:
            for p in sorted(tmpdir.iterdir()):
                tf.add(p, arcname=f"absensi-{st}/{p.name}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    arsip = sorted(BACKUP_DIR.glob("absensi-*.tar.gz"))
    for lama in arsip[:-KEEP_BACKUPS] if len(arsip) > KEEP_BACKUPS else []:
        lama.unlink(missing_ok=True)
    return tar


@router.get("/backup",response_class=HTMLResponse)
@app.get("/backup",response_class=HTMLResponse)
async def backup_page(request: Request, pesan: str = "", error: str = ""):
    r = butuh_login(request, "/backup")
    if r:
        return r
    arsip = sorted(BACKUP_DIR.glob("absensi-*.tar.gz"), reverse=True) if BACKUP_DIR.exists() else []
    baris = ""
    for a in arsip[:40]:
        st = a.stat()
        baris += f"""<tr><td class="kecil">{esc(a.name)}</td>
          <td class="kecil">{hum(st.st_size)}</td>
          <td class="kecil muted">{datetime.fromtimestamp(st.st_mtime).strftime('%d-%m-%Y %H:%M')}</td>
          <td class="kecil"><a href="/backup/unduh/{esc(a.name)}">unduh</a></td></tr>"""
    isi = f"""{f'<div class="card ok">{esc(pesan)}</div>' if pesan else ''}
    {f'<div class="card bad">{esc(error)}</div>' if error else ''}
    <div class="card">
      <form method="post" action="{U('/backup/buat')}" class="row">
        <input type="text" name="catatan" placeholder="catatan (opsional)" style="max-width:320px">
        <button>💾 Buat backup sekarang</button>
        <span class="muted kecil">DB via sqlite backup API (aman saat aplikasi jalan) + kode + .env + MANIFEST</span>
      </form>
    </div>
    <h2>Arsip ({len(arsip)}) · simpan {KEEP_BACKUPS} terakhir · {esc(str(BACKUP_DIR))}</h2>
    <table><thead><tr><th>Nama</th><th>Ukuran</th><th>Waktu</th><th></th></tr></thead>
    <tbody>{baris or '<tr><td colspan=4 class="muted">belum ada backup</td></tr>'}</tbody></table>
    <h2>Backup harian ke PC1</h2>
    <div class="card">
      <p class="muted kecil" style="margin-top:0">
        Tujuan: <b>{esc(BACKUP_TUJUAN_PC1)}</b> (folder per hari) · otomatis {esc(BACKUP_JADWAL_PC1)}, WLAN dinyalakan on-demand.
      </p>
      <form method="post" action="{U('/backup/pc1')}" class="row" style="margin-bottom:10px">
        <button>💾 Backup ke PC1 sekarang</button>
        <span class="muted kecil">proses ±20-40 detik (maks 5 menit bila PC1 lambat/mati)</span>
      </form>
      <table>
        <thead><tr><th>Waktu</th><th>Status</th><th>Berkas / Alasan</th><th>Ukuran</th></tr></thead>
        <tbody>{''.join(
          f"<tr><td class='kecil'>{esc(_waktu_rapi_pc1(r['waktu']))}</td>"
          f"<td class='kecil'>{'✅ OK' if r['status'] == 'ok' else '❌ Gagal'}</td>"
          f"<td class='kecil'>{esc(r['ket'])}</td>"
          f"<td class='kecil'>{hum(int(r['ukuran'] or 0)) if r['status'] == 'ok' else '-'}</td></tr>"
          for r in _baca_riwayat_pc1(5)
        ) or '<tr><td colspan=4 class="muted">belum ada backup</td></tr>'}</tbody>
      </table>
      <div class="muted kecil" style="margin-top:8px">Jadwal cron PC1:</div>
      <pre>{esc(baca_cron_pc1() or '(belum ada jadwal cron PC1)')}</pre>
    </div>
    <h2>Pulihkan</h2>
    <div class="card" style="display:{'none' if READ_ONLY else 'block'}">
      <form method="post" action="{U('/backup/pulihkan')}" class="row">
        <select name="nama" style="max-width:340px">
          {''.join(f'<option value="{esc(a.name)}">{esc(a.name)}</option>' for a in arsip[:40])}
        </select>
        <label class="muted kecil"><input type="checkbox" name="yakin" value="1"> saya yakin</label>
        <label class="muted kecil"><input type="checkbox" name="restart" value="1" checked> restart layanan</label>
        <button class="danger">⏪ Pulihkan DB</button>
      </form>
      <p class="muted kecil">Sebelum memulihkan, DB yang sekarang disalin dulu ke
      absensi.db.sebelum-pulih-… jadi masih bisa dikembalikan.</p>
    </div>
    <p class="muted kecil" style="display:{'block' if READ_ONLY else 'none'}">Pemulihan dinonaktifkan
    karena panel berjalan mode baca-saja (READ_ONLY=1 di /opt/absensi-admin/.env).</p>
    <h2>Backup otomatis (cron)</h2>
    <div class="card">
      <pre>{esc(baca_cron() or '(belum ada jadwal backup)')}</pre>
      <form method="post" action="{U('/backup/jadwal')}" class="row" style="display:{'none' if READ_ONLY else 'flex'}">
        <input type="text" name="jam" value="23:30" style="max-width:110px" placeholder="23:30">
        <button class="ghost">⏰ Pasang jadwal harian</button>
        <span class="muted kecil">memakai cron jam WIB di box ini</span>
      </form>
    </div>"""
    return page(request, "/backup", "Backup", isi)


CRON_TAG = "# panel-absensi-backup"

BACKUP_SKRIP_PC1 = "/root/bin/absensi-backup-pc1.sh"
BACKUP_RIWAYAT_PC1 = Path("/opt/absensi-v2/backup_riwayat_pc1.txt")
BACKUP_TUJUAN_PC1 = r"D:\BACKUP ABSENSI\<tanggal>"
BACKUP_JADWAL_PC1 = "tiap hari 11:00 WIB"


def baca_cron() -> str:
    rc, out = sh(["crontab", "-l"])
    if rc != 0:
        return ""
    return "\n".join(l for l in out.splitlines() if CRON_TAG in l)


def baca_cron_pc1() -> str:
    rc, out = sh(["crontab", "-l"])
    if rc != 0:
        return ""
    return "\n".join(l for l in out.splitlines() if "absensi-backup-pc1" in l)


def _baca_riwayat_pc1(batas: int = 10) -> list[dict]:
    """Baris riwayat PC1: waktu|status|file/ket|ukuran|host (terbaru di atas)."""
    hasil = []
    try:
        baris = [b.rstrip("\n") for b in BACKUP_RIWAYAT_PC1.read_text(
            encoding="utf-8", errors="replace").splitlines() if b.strip()]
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


def _waktu_rapi_pc1(stempel: str) -> str:
    """20261128-002420 -> 28/11/2026 00:24"""
    try:
        return (stempel[6:8] + "/" + stempel[4:6] + "/" + stempel[0:4] + " "
                + stempel[9:11] + ":" + stempel[11:13])
    except Exception:  # noqa: BLE001
        return stempel


@router.post("/backup/buat")
@app.post("/backup/buat")
async def backup_buat(request: Request, catatan: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    try:
        arsip = buat_backup(catatan)
        return RedirectResponse(f"/backup?pesan=" + urllib.parse.quote(f"backup: {arsip.name}"),
                                status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(f"/backup?error=" + urllib.parse.quote(str(exc)), status_code=303)


@router.post("/backup/pc1")
@app.post("/backup/pc1")
async def backup_pc1(request: Request):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    try:
        proses = subprocess.run(
            ["/bin/bash", BACKUP_SKRIP_PC1],
            env={**os.environ, "ABSENSI_BACKUP_JSON": "1"},
            capture_output=True, text=True, timeout=300,
        )
        teks_out = ((proses.stdout or "") + "\n" + (proses.stderr or "")).strip()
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
            return RedirectResponse(
                "/backup?error=" + urllib.parse.quote(
                    f"Backup PC1 gagal: {teks_out[-250:] or 'tanpa keluaran'}"),
                status_code=303)
        if data.get("status") == "ok":
            ukuran = hum(int(data.get("ukuran") or 0))
            pesan = (f"Backup PC1 berhasil: {data.get('file', '-')} ({ukuran}) "
                     f"ke {data.get('host', '-')}")
            return RedirectResponse("/backup?pesan=" + urllib.parse.quote(pesan), status_code=303)
        alasan = str(data.get("pesan") or "tidak diketahui")
        return RedirectResponse("/backup?error=" + urllib.parse.quote(f"Backup PC1 gagal: {alasan}"),
                                status_code=303)
    except subprocess.TimeoutExpired:
        return RedirectResponse(
            "/backup?error=" + urllib.parse.quote("Backup PC1 gagal: proses melebihi 300 detik"),
            status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse("/backup?error=" + urllib.parse.quote(f"Backup PC1 gagal: {exc}"),
                                status_code=303)


@router.post("/backup/jadwal")
@app.post("/backup/jadwal")
async def backup_jadwal(request: Request, jam: str = Form("23:30")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    blok = gerbang_tulis(U("/backup"))
    if blok:
        return blok
    if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", jam.strip()):
        return RedirectResponse(f"/backup?error=" + urllib.parse.quote("format jam harus HH:MM"),
                                status_code=303)
    hh, mm = jam.strip().split(":")
    rc, out = sh(["crontab", "-l"])
    bari = [l for l in (out.splitlines() if rc == 0 else []) if CRON_TAG not in l]
    bari.append(f"{int(mm)} {int(hh)} * * * curl -s -X POST "
                f"-d 'catatan=otomatis' http://127.0.0.1:{PORT}/backup/cron {CRON_TAG}")
    p = subprocess.run(["crontab", "-"], input="\n".join(bari) + "\n", text=True,
                       capture_output=True)
    if p.returncode != 0:
        return RedirectResponse(f"/backup?error=" + urllib.parse.quote(p.stderr[:200]),
                                status_code=303)
    return RedirectResponse(f"/backup?pesan=" + urllib.parse.quote(f"jadwal harian {jam} dipasang"),
                            status_code=303)


@router.post("/backup/cron")
@app.post("/backup/cron")
async def backup_cron(request: Request, catatan: str = Form("otomatis")):
    """Dipanggil cron di localhost (tanpa login, hanya 127.0.0.1)."""
    ipc = request.client.host if request.client else ""
    if ipc not in ("127.0.0.1", "::1"):
        return PlainTextResponse("hanya dari localhost", status_code=403)
    try:
        arsip = buat_backup(catatan)
        return PlainTextResponse(f"ok {arsip.name}")
    except Exception as exc:  # noqa: BLE001
        return PlainTextResponse(f"gagal {exc}", status_code=500)


@router.get("/backup/unduh/{nama}")
@app.get("/backup/unduh/{nama}")
async def backup_unduh(request: Request, nama: str):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    if not re.fullmatch(r"absensi-[\d-]+\.tar\.gz", nama):
        return PlainTextResponse("nama tidak sah", status_code=400)
    p = BACKUP_DIR / nama
    if not p.is_file():
        return PlainTextResponse("tidak ada", status_code=404)
    return FileResponse(p, filename=nama)


@router.post("/backup/pulihkan")
@app.post("/backup/pulihkan")
async def backup_pulihkan(request: Request, nama: str = Form(...), yakin: str = Form(""),
                          restart: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    blok = gerbang_tulis(U("/backup"))
    if blok:
        return blok
    if yakin != "1":
        return RedirectResponse(f"/backup?error=" + urllib.parse.quote("centang 'saya yakin' dulu"),
                                status_code=303)
    if not re.fullmatch(r"absensi-[\d-]+\.tar\.gz", nama):
        return RedirectResponse(f"/backup?error=" + urllib.parse.quote("nama tidak sah"), status_code=303)
    arsip = BACKUP_DIR / nama
    if not arsip.is_file():
        return RedirectResponse(f"/backup?error=" + urllib.parse.quote("arsip tidak ada"), status_code=303)
    kerja = BACKUP_DIR / f".pulih-{stempel()}"
    kerja.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(arsip, "r:gz") as tf:
            tf.extractall(kerja)
        kandidat = list(kerja.glob("*/absensi.db"))
        if not kandidat:
            return RedirectResponse(f"/backup?error=" + urllib.parse.quote("absensi.db tidak ada di arsip"),
                                    status_code=303)
        if DB_PATH.exists():
            shutil.copy2(DB_PATH, DB_PATH.with_suffix(f".db.sebelum-pulih-{stempel()}"))
        dst = sqlite3.connect(DB_PATH)
        src = sqlite3.connect(kandidat[0])
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        if restart == "1":
            sh(["systemctl", "restart", SERVICE], timeout=60)
        return RedirectResponse(f"/backup?pesan=" + urllib.parse.quote(
            f"dipulihkan dari {nama}" + (" + layanan restart" if restart == "1" else "")),
            status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(f"/backup?error=" + urllib.parse.quote(str(exc)), status_code=303)
    finally:
        shutil.rmtree(kerja, ignore_errors=True)


# ---------------------------------------------------------------- diagnosa
@router.get("/diagnosa",response_class=HTMLResponse)
@app.get("/diagnosa",response_class=HTMLResponse)
async def diagnosa(request: Request):
    r = butuh_login(request, "/diagnosa")
    if r:
        return r
    cek = kumpulkan_cek()
    baris = "".join(
        f'<tr><td><span class="pill p-{c["status"]}">{c["status"].upper()}</span></td>'
        f'<td><b>{esc(c["judul"])}</b></td><td class="kecil">{esc(c["detail"])}</td></tr>'
        for c in cek)
    isi = f"""<div class="card">
      <div class="row" style="justify-content:space-between">
        <span class="muted kecil">Diperiksa {esc(now())} WIB · {len(cek)} pemeriksaan</span>
        <span class="row">
          <a href="{U("/diagnosa")}"><button class="ghost">ulangi</button></a>
          <a href="{U("/diagnosa/laporan")}"><button>📋 Laporan untuk AI agent</button></a>
        </span>
      </div>
    </div>
    <table><thead><tr><th>Status</th><th>Pemeriksaan</th><th>Detail</th></tr></thead>
    <tbody>{baris}</tbody></table>"""
    return page(request, "/diagnosa", "Diagnosa", isi)


@router.get("/diagnosa/laporan",response_class=HTMLResponse)
@app.get("/diagnosa/laporan",response_class=HTMLResponse)
async def laporan(request: Request, teks: int = 0):
    r = butuh_login(request, "/diagnosa")
    if r:
        return r
    cek = kumpulkan_cek()
    menit = "".join(f"- [{c['status'].upper()}] {c['judul']}: {c['detail']}\n" for c in cek)
    env = app_env()
    aman_env = {k: ("<disembunyikan>" if any(s in k for s in ("TOKEN", "SECRET", "KEY")) else v)
                for k, v in env.items()}
    hari_ini = datetime.now().strftime("%Y-%m-%d")
    bulan = bulan_ini()
    ang = lambda sql, par=(): (q(sql, par) or [{"n": 0}])[0]["n"]  # noqa: E731
    n_aktif = ang("SELECT COUNT(*) n FROM employees WHERE is_active=1")
    n_total = ang("SELECT COUNT(*) n FROM employees")
    n_absen = ang("SELECT COUNT(*) n FROM attendances WHERE substr(work_date,1,7)=?", (bulan,))
    n_hadir = ang("SELECT COUNT(*) n FROM attendances WHERE work_date=?", (hari_ini,))
    saldo = ang("SELECT COALESCE(SUM(bonus_balance),0) n FROM employees")
    bonus_masuk = ang("SELECT COALESCE(SUM(amount),0) n FROM bonus_ledger"
                      " WHERE substr(ref_date,1,7)=? AND entry_type!='payroll_reset'", (bulan,))
    gaji_bulan = ang("SELECT COALESCE(SUM(net_salary),0) n FROM payrolls WHERE substr(paid_at,1,7)=?",
                     (bulan,))
    n_slip = ang("SELECT COUNT(*) n FROM payrolls WHERE substr(paid_at,1,7)=?", (bulan,))
    kasbon_aktif = ang("SELECT COALESCE(SUM(amount),0) n FROM cash_advances"
                       " WHERE status IN ('pending','approved')")
    n_libur = ang("SELECT COUNT(*) n FROM leaves WHERE leave_date>=?", (hari_ini,))
    tabel_karyawan = chr(10).join(
        f"- {s['emp_id']} | {s['full_name']} | {s['role']} | {s['salary_type']}"
        f" | pokok {rp(s['base_salary'])} | bonus {rp(s['bonus_balance'])}"
        f" | {'aktif' if s['is_active'] else 'nonaktif'}" for s in staf(bulan))

    doc = f"""# Laporan Sistem Absensi — minta perbaikan

Box: {os.uname().nodename} · waktu {now()} WIB
Aplikasi: /opt/absensi-v2 (service {SERVICE}, port 8000)
Database: {DB_PATH} ({hum(DB_PATH.stat().st_size) if DB_PATH.exists() else '-'})

## Hasil pemeriksaan
{menit}
## Konfigurasi (.env aplikasi, rahasia disembunyikan)
{chr(10).join(f"- {k}={v}" for k, v in aman_env.items())}

## Tabel database & jumlah baris
{chr(10).join(f"- {t}: {hitung(t)}" for t in tabel_db())}

## Tabel shops
{chr(10).join(f"- {r['shop_code']}: {r['shop_name']} | {r['agent_url']} | ip_ranges={r['ip_ranges']}" for r in q('SELECT * FROM shops'))}

## Ringkasan data
- karyawan aktif: {n_aktif} dari {n_total}
- absensi bulan ini ({bulan}): {n_absen} · hadir hari ini: {n_hadir}
- total saldo bonus: {rp(saldo)} · bonus masuk bulan ini: {rp(bonus_masuk)}
- gaji dibayar bulan ini: {rp(gaji_bulan)} ({n_slip} slip)
- kasbon aktif: {rp(kasbon_aktif)} · libur mendatang: {n_libur}

### Karyawan
{tabel_karyawan}

## Struktur berkas
{chr(10).join(f"- {p.name} ({hum(p.stat().st_size)})" for p in sorted(APP_DIR.iterdir()) if p.is_file())}

## Log terakhir (40 baris)
```
{(LOG_FILE.read_text(encoding='utf-8', errors='replace').splitlines()[-40:] if LOG_FILE.exists() else [])}
```

## Tugas untuk AI agent
1. Baca laporan di atas, tentukan mana yang benar-benar bug vs sekadar peringatan.
2. Perbaiki HANYA item berstatus BAD, satu per satu, tanpa mengubah logika absensi yang sudah lulus uji.
3. Setelah tiap perubahan: jalankan py_compile, lalu systemctl restart {SERVICE}, lalu cek
   /api/absen-lokasi dan dashboard /dashboard/masuk harus tetap 200.
4. Laporkan perubahan sebagai daftar berkas:baris + alasan.
"""
    if teks:
        return PlainTextResponse(doc, media_type="text/markdown; charset=utf-8")
    isi = f"""<div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <span class="muted kecil">Salin seluruh isi di bawah, tempel ke AI agent.</span>
        <a href="{U("/diagnosa/laporan?teks=1")}"><button class="ghost">buka teks polos</button></a>
      </div>
      <pre>{esc(doc)}</pre>
    </div>"""
    return page(request, "/diagnosa", "Laporan untuk AI agent", isi)


# ---------------------------------------------------------------- pengaturan
def samarkan(v: str, awal: int = 4) -> str:
    """Tampilkan sebagian nilai sensitif (awal + …)."""
    v = (v or "").strip()
    if not v:
        return "(kosong)"
    return (v[:awal] + "…") if len(v) > awal else "…"


def _env_pertama(env: dict[str, str], *kunci: str) -> str:
    for k in kunci:
        v = (env.get(k) or "").strip()
        if v:
            return v
    return ""


def _ip_tailscale_dari_shops() -> list[str]:
    out: list[str] = []
    for r in q("SELECT ip_ranges FROM shops"):
        for item in (r["ip_ranges"] or "").split(","):
            item = item.strip()
            if item.startswith("100."):
                out.append(item.split("/")[0])
    return out


@router.get("/pengaturan", response_class=HTMLResponse)
@app.get("/pengaturan", response_class=HTMLResponse)
async def pengaturan(request: Request):
    r = butuh_login(request, "/pengaturan")
    if r:
        return r
    env = app_env()
    shops = q("SELECT COUNT(*) AS n FROM shops")
    n_toko = shops[0]["n"] if shops else 0
    ip_shops = _ip_tailscale_dari_shops()
    ip_pusat = (_env_pertama(env, "TAILSCALE_PUSAT_IP", "TS_PUSAT_IP",
                             "PUSAT_TAILSCALE_IP", "SERVER_TAILSCALE_IP")
                or (ip_shops[0] if ip_shops else ""))
    ip_cabang = (_env_pertama(env, "TAILSCALE_CABANG_IP", "TS_CABANG_IP",
                              "CABANG_TAILSCALE_IP")
                 or ", ".join(ip_shops[1:]))
    pw_pusat = _env_pertama(env, "TAILSCALE_PUSAT_PASSWORD", "TS_PUSAT_PASSWORD",
                            "PUSAT_PASSWORD", "ROOT_PASSWORD", "SSH_PASSWORD")
    pw_cabang = _env_pertama(env, "TAILSCALE_CABANG_PASSWORD", "TS_CABANG_PASSWORD",
                             "CABANG_PASSWORD", "ROOT_PASSWORD", "SSH_PASSWORD")
    model = _env_pertama(env, "AI_MODEL", "LLM_MODEL", "MODEL")

    kolom = [
        ("Nama Perusahaan", env.get("COMPANY_NAME", "")),
        ("Token Bot", samarkan(env.get("BOT_TOKEN", ""))),
        ("ID Channel Bot", env.get("CHANNEL_ID", "")),
        ("ID Admin Telegram", env.get("ADMIN_TG_ID", "")),
        ("Jumlah Toko", f"{n_toko} toko (dari tabel shops)"),
        ("IP Tailscale Toko Pusat", ip_pusat),
        ("Password Toko Pusat", samarkan(pw_pusat)),
        ("IP Tailscale Toko Cabang", ip_cabang),
        ("Password Toko Cabang", samarkan(pw_cabang)),
        ("Model (LLM/AI model)", model),
        ("SERVER_PUBLIC_URL", env.get("SERVER_PUBLIC_URL", "")),
        ("PORT", env.get("PORT", "8000")),
        ("TEST_MODE", env.get("TEST_MODE", "")),
        ("READ_ONLY", env.get("READ_ONLY") or ("1" if READ_ONLY else "0")),
        ("SERVICE", env.get("SERVICE") or SERVICE),
        ("DB_PATH", env.get("DB_PATH") or str(DB_PATH)),
    ]
    isian = "".join(
        f'<div><label class="muted kecil" for="cfg{i}">{esc(nama)}</label>'
        f'<input type="text" id="cfg{i}" value="{esc(nilai) if nilai else ""}" readonly>'
        f'</div>'
        for i, (nama, nilai) in enumerate(kolom))

    daftar_env = [
        "BOT_TOKEN", "CHANNEL_ID", "ADMIN_TG_ID", "ADMIN_PASS", "ADMIN_TOKEN",
        "COMPANY_NAME", "SERVER_PUBLIC_URL", "PORT", "TEST_MODE", "READ_ONLY",
        "SERVICE", "DB_PATH", "AI_MODEL",
    ]
    status = ""
    for nama in daftar_env:
        ada = nama in env and (env.get(nama) or "").strip() != ""
        nilai = (env.get(nama) or "").strip()
        sensitif = any(s in nama for s in ("TOKEN", "PASSWORD", "SECRET", "KEY"))
        tampil = samarkan(nilai) if (sensitif and nilai) else (nilai or "–")
        status += (
            f'<tr><td class="kecil"><b>{esc(nama)}</b></td>'
            f'<td class="kecil">{"<span class=ok>✓ ada</span>" if ada else "<span class=bad>✗ tidak ada</span>"}</td>'
            f'<td class="kecil muted">{esc(tampil)}</td></tr>')

    isi = f"""<div class="card">
      <h2 style="margin-top:0">📖 Tutorial Singkat</h2>
      <ol class="kecil" style="line-height:1.7;margin:6px 0 0 18px;padding:0">
        <li><b>Login dashboard</b> — buka <code>http://&lt;ip-box&gt;:8000/dashboard</code>,
            lalu masuk memakai <b>sandi dashboard</b> yang Anda buat di wizard <code>/setup</code>.</li>
        <li><b>Absen via bot Telegram</b> — buka bot, ketik <code>/start</code>, pilih
            <b>Absen Sekarang</b>, izinkan akses lokasi. Absensi tercatat hanya bila HP
            berada di jaringan toko yang terdaftar.</li>
        <li><b>Cek gaji, kasbon, &amp; lembur</b> — gunakan menu 💰 Gaji, 💸 Kasbon, dan
            🎁 Bonus di bot; slip gaji bisa dikonfirmasi langsung dari pesan bot.</li>
        <li><b>Backup</b> — buka halaman 💾 Backup di panel ini, klik "Buat backup sekarang",
            dan pasang jadwal harian agar data aman. Arsip tersimpan di folder backup.</li>
      </ol>
    </div>
    <div class="card">
      <h2 style="margin-top:0">🧾 Template Konfigurasi</h2>
      <p class="muted kecil">Nilai dibaca dari <code>.env</code> aplikasi dan database.
      Semua kolom hanya tampilan (read-only).</p>
      <div class="grid">{isian}</div>
      <p class="muted kecil" style="margin-bottom:0">Kolom di atas adalah template pengisian.
      Untuk mengubah nilai, edit <code>.env</code> lalu restart layanan.</p>
    </div>
    <div class="card">
      <h2 style="margin-top:0">📊 Status Konfigurasi</h2>
      <div style="overflow:auto"><table>
        <thead><tr><th>Nama env</th><th>Status</th><th>Nilai</th></tr></thead>
        <tbody>{status}</tbody></table></div>
      <p class="muted kecil" style="margin-bottom:0">Token/password ditampilkan tersamar.
      Nilai lengkap hanya ada di berkas <code>.env</code>.</p>
    </div>"""
    return page(request, "/pengaturan", "Pengaturan", isi)


@router.post("/layanan/restart")
@app.post("/layanan/restart")
async def layanan_restart(request: Request):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    blok = gerbang_tulis(U("/"))
    if blok:
        return blok
    sh(["systemctl", "restart", SERVICE], timeout=90)
    time.sleep(2)
    rc, out = sh(["systemctl", "is-active", SERVICE])
    return RedirectResponse(U("/?pesan=") + urllib.parse.quote(f"{SERVICE}: {out.strip()}"),
                            status_code=303)


# ---------------------------------------------------------------- sistem
def _sistem_redirect(ok: str = "", error: str = "", uji: str = ""):
    kueri = {}
    if ok:
        kueri["ok"] = ok
    if error:
        kueri["error"] = error
    if uji:
        kueri["uji"] = uji
    url = U("/sistem")
    if kueri:
        url += "?" + urllib.parse.urlencode(kueri)
    return RedirectResponse(url, status_code=303)


def _sandi_html(nama_field: str, sudah_ada: bool, label: str = "Sandi SSH") -> str:
    """Input sandi tanpa pernah menulis nilai sandi lama ke HTML."""
    if sudah_ada:
        return (
            f'<div><label class="muted kecil">{esc(label)}</label>'
            f'<div class="kecil" style="padding:8px 0">•••• '
            f'<span class="pill p-ok">tersimpan</span></div>'
            f'<details><summary style="cursor:pointer;color:#7dd3c7">🔑 Ganti</summary>'
            f'<input type="password" name="{nama_field}" autocomplete="new-password" '
            f'placeholder="sandi baru (kosongkan = tetap)">'
            f'<label class="muted kecil" style="display:block;margin-top:6px">'
            f'<input type="checkbox" name="hapus_sandi" value="1"> Hapus sandi '
            f'(pakai kunci SSH)</label></details></div>'
        )
    return (
        f'<div><label class="muted kecil">{esc(label)}</label>'
        f'<input type="password" name="{nama_field}" autocomplete="new-password" '
        f'placeholder="(kosong = pakai kunci SSH)"></div>'
    )


def _kartu_pusat(p: dict) -> str:
    punya_sandi = bool(str(p.get("ssh_pass") or ""))
    return f"""<div class="card">
      <h2 style="margin-top:0">🖥️ Identitas server pusat</h2>
      <p class="bantu" style="margin-bottom:12px">Data ini dipakai aplikasi untuk
      mengenali dan memeriksa server utama.</p>
      <form method="post" action="{U('/sistem/pusat')}">
        <div class="grid">
          <div><label class="muted kecil">Nama server</label>
            <span class="bantu">Nama untuk mengenali server ini.</span>
            <input type="text" name="nama" value="{esc(p.get('nama'))}"></div>
          <div><label class="muted kecil">Alamat server (khusus teknisi)</label>
            <span class="bantu">Alamat khusus antar-server, biasanya 100.x.x.x.</span>
            <input type="text" name="tailscale_ip" value="{esc(p.get('tailscale_ip'))}"></div>
          <div><label class="muted kecil">Alamat jaringan lokal (khusus teknisi)</label>
            <span class="bantu">Alamat di jaringan toko, mis. 192.168.x.x.</span>
            <input type="text" name="lan_ip" value="{esc(p.get('lan_ip'))}"></div>
          <div><label class="muted kecil">Port</label>
            <span class="bantu">Nomor pintu layanan. Biasanya 8000.</span>
            <input type="text" name="port" value="{esc(p.get('port') or 8000)}"></div>
          <div><label class="muted kecil">User SSH (khusus teknisi)</label>
            <span class="bantu">Nama akun untuk masuk ke server. Biasanya root.</span>
            <input type="text" name="ssh_user" value="{esc(p.get('ssh_user') or 'root')}"></div>
          {_sandi_html('ssh_pass', punya_sandi)}
        </div>
        <div class="row" style="margin-top:12px">
          <button class="tombol-utama">💾 Simpan</button>
        </div>
      </form>
      <form method="post" action="{U('/sistem/uji')}" class="row" style="margin-top:8px">
        <input type="hidden" name="kode" value="pusat">
        <button class="ghost">🔍 Uji koneksi server</button>
        <span class="bantu" style="margin:0">Membaca suhu/CPU/RAM tanpa mengubah data.</span>
      </form>
    </div>"""


def _kartu_cabang(kode: str, c: dict, lain: bool = False) -> str:
    punya_sandi = bool(str(c.get("ssh_pass") or ""))
    aktif = bool(c.get("aktif", True))
    kelas_status = "ok" if aktif else "bad"
    teks_status = "Online" if aktif else "Offline"
    lencana_lain = ('<span class="pill p-warn" title="Bukan cabang fisik">'
                    'bukan cabang</span>' if lain else "")
    asal = ('<span class="pill p-warn">dari DB</span>'
            if c.get("_sumber") == "db" else '<span class="pill p-ok">dari JSON</span>')
    ip = (c.get("tailscale_ip") or c.get("lan_ip")
          or (sistem.ip_efektif(c) if hasattr(sistem, "ip_efektif") else "") or "—")
    return f"""<div class="card cabang-kartu">
      <div class="cabang-kepala">
        <div>
          <h3>{esc(kode)} · {esc(c.get('nama') or kode)} {lencana_lain}</h3>
          <div class="cabang-info">
            <span class="chip {kelas_status}"><span class="chip-ikon">●</span>
              <span>{teks_status}<span class="bantu">Status pantau cabang.</span></span></span>
            <span class="chip"><span class="chip-ikon">🌐</span>
              <span>{esc(ip)}<span class="bantu">Alamat cabang.</span></span></span>
            {asal}
          </div>
        </div>
        <div class="row">
          <form method="post" action="{U('/sistem/cabang/hapus')}"
                onsubmit="return confirm('Hapus cabang {esc(kode)} dari daftar pantau?')">
            <input type="hidden" name="kode" value="{esc(kode)}">
            <input type="hidden" name="tahap" value="tanya">
            <button class="danger">🗑️ Hapus</button>
          </form>
        </div>
      </div>
      <details class="lipat-ubah">
        <summary>✏️ Ubah cabang</summary>
        <div class="isi-ubah">
          <form method="post" action="{U('/sistem/cabang')}">
            <input type="hidden" name="kode" value="{esc(kode)}">
            <div class="grid">
              <div><label class="muted kecil">Nama cabang</label>
                <input type="text" name="nama" value="{esc(c.get('nama'))}"></div>
              <div><label class="muted kecil">Alamat server (khusus teknisi)</label>
                <span class="bantu">Alamat khusus antar-server, biasanya 100.x.x.x.</span>
                <input type="text" name="tailscale_ip" value="{esc(c.get('tailscale_ip'))}"></div>
              <div><label class="muted kecil">Alamat jaringan lokal (khusus teknisi)</label>
                <span class="bantu">Alamat di jaringan toko, mis. 192.168.x.x.</span>
                <input type="text" name="lan_ip" value="{esc(c.get('lan_ip'))}"></div>
              <div><label class="muted kecil">Port</label>
                <span class="bantu">Nomor pintu layanan. Biasanya 8000.</span>
                <input type="text" name="port" value="{esc(c.get('port') or 8000)}"></div>
              <div><label class="muted kecil">User SSH (khusus teknisi)</label>
                <span class="bantu">Nama akun untuk masuk ke cabang. Biasanya root.</span>
                <input type="text" name="ssh_user" value="{esc(c.get('ssh_user') or 'root')}"></div>
              {_sandi_html('ssh_pass', punya_sandi)}
            </div>
            <div class="row" style="margin-top:12px"><button class="tombol-utama">💾 Simpan</button></div>
          </form>
          <div class="row" style="margin-top:8px">
            <form method="post" action="{U('/sistem/uji')}">
              <input type="hidden" name="kode" value="{esc(kode)}">
              <button class="ghost">🔍 Uji koneksi</button>
            </form>
            <span class="bantu" style="margin:0">Hapus hanya dari konfigurasi, bukan dari tabel toko.</span>
          </div>
        </div>
      </details>
    </div>"""


def _kartu_tambah_cabang(tersedia: list[str]) -> str:
    if not tersedia:
        return ('<details><summary>➕ Tambah cabang</summary>'
                '<div class="isi-details"><p class="muted kecil" '
                'style="margin-bottom:0">Semua toko di tabel <code>shops</code> sudah '
                'terdaftar di konfigurasi.</p></div></details>')
    opsi = "".join(f'<option value="{esc(k)}">{esc(k)}</option>' for k in tersedia)
    return f"""<details>
      <summary>➕ Tambah cabang</summary>
      <div class="isi-details">
        <p class="bantu" style="margin:0 0 10px">Hubungkan toko baru yang sudah ada
        di daftar toko. Isi alamatnya bila diminta teknisi.</p>
        <form method="post" action="{U('/sistem/cabang')}">
          <div class="grid">
            <div><label class="muted kecil">Kode toko (dari tabel shops)</label>
              <select name="kode">{opsi}</select></div>
            <div><label class="muted kecil">Nama cabang</label>
              <input type="text" name="nama" placeholder="Cabang ..."></div>
            <div><label class="muted kecil">Alamat server (khusus teknisi)</label>
              <span class="bantu">Alamat khusus antar-server, biasanya 100.x.y.z.</span>
              <input type="text" name="tailscale_ip" placeholder="100.x.y.z"></div>
            <div><label class="muted kecil">Alamat jaringan lokal (khusus teknisi)</label>
              <span class="bantu">Alamat di jaringan toko, mis. 192.168.x.y.</span>
              <input type="text" name="lan_ip" placeholder="192.168.x.y"></div>
            <div><label class="muted kecil">Port</label>
              <span class="bantu">Nomor pintu layanan. Biasanya 8000.</span>
              <input type="text" name="port" value="8000"></div>
            <div><label class="muted kecil">User SSH (khusus teknisi)</label>
              <span class="bantu">Nama akun untuk masuk ke cabang. Biasanya root.</span>
              <input type="text" name="ssh_user" value="root"></div>
            {_sandi_html('ssh_pass', False)}
          </div>
          <div class="row" style="margin-top:12px">
            <button class="tombol-utama">➕ Tambah</button>
          </div>
        </form>
      </div>
    </details>"""


def _kartu_backup(b: dict, arsip: list[dict], disk: dict) -> str:
    punya_sandi = bool(str(b.get("pass") or ""))
    baris = ""
    for a in arsip:
        baris += (f'<div class="arsip-baris"><span class="arsip-ikon">🗄️</span>'
                  f'<span class="arsip-nama">{esc(a["nama"])}</span>'
                  f'<span class="arsip-meta">{esc(a["ukuran_teks"])} · '
                  f'{esc(a["waktu_teks"])}</span></div>')
    if not baris:
        baris = '<p class="bantu" style="margin:4px 0">Belum ada arsip backup.</p>'
    hari = 0.0
    if arsip:
        try:
            hari = (time.time() - float(arsip[0].get("waktu").timestamp())) / 86400.0
        except (AttributeError, ValueError, OSError):
            hari = 0.0
    if not arsip:
        kelas_umur, teks_umur = "bad", "belum pernah backup"
    elif hari > 7:
        kelas_umur, teks_umur = "bad", f"terakhir {hari:.0f} hari lalu"
    else:
        kelas_umur = "ok"
        teks_umur = "terakhir hari ini" if hari < 1 else f"terakhir {hari:.0f} hari lalu"
    remote_cek = "checked" if b.get("remote") else ""
    return f"""<div class="card">
      <h2 style="margin-top:0">💾 Backup data</h2>
      <p class="bantu" style="margin:0 0 12px">Salinan cadangan otomatis agar data absen
      dan gaji tidak hilang bila terjadi masalah.</p>
      <div class="ringkasan-status">
        <div class="chip {kelas_umur}"><span class="chip-ikon">🗓️</span>
          <span>Backup {teks_umur}
          <span class="bantu">{esc(arsip[0]['waktu_teks']) if arsip else 'belum ada arsip'}</span></span></div>
        <div class="chip"><span class="chip-ikon">💽</span>
          <span>Sisa disk {esc(disk.get('teks_bebas'))}
          <span class="bantu">{esc(disk.get('teks_total'))} total ·
            {esc(disk.get('persen'))}% terpakai</span></span></div>
      </div>
      <div class="row" style="margin:4px 0 14px">
        <form method="post" action="{U('/sistem/backup/sekarang')}"
              onsubmit="return confirm('Jalankan backup sekarang? Proses beberapa detik.')">
          <button class="tombol-utama">💾 Backup sekarang</button>
        </form>
        <form method="post" action="{U('/sistem/backup/uji-tulis')}"
              onsubmit="return confirm('Buat, tulis, lalu hapus satu berkas uji di folder tujuan?')">
          <button class="ghost">📝 Uji tulis</button>
        </form>
      </div>
      <h2>5 backup terakhir</h2>
      <div class="arsip-daftar">{baris}</div>
      <details class="lipat-ubah">
        <summary>⚙️ Ubah tujuan backup (untuk teknisi)</summary>
        <div class="isi-ubah">
          <form method="post" action="{U('/sistem/backup')}">
            <div class="grid">
              <div><label class="muted kecil">Folder penyimpanan backup</label>
                <span class="bantu">Tempat berkas cadangan disimpan di server.</span>
                <input type="text" name="tujuan" value="{esc(b.get('tujuan'))}"></div>
              <div><label class="muted kecil">Jam backup otomatis (HH:MM)</label>
                <span class="bantu">Waktu backup berjalan sendiri setiap hari.</span>
                <input type="time" name="jam" value="{esc(b.get('jam') or '02:00')}"></div>
              <div><label class="muted kecil">Jumlah backup disimpan</label>
                <span class="bantu">Backup lama dibuang bila melebihi jumlah ini.</span>
                <input type="number" name="simpan" min="1" max="999"
                       value="{esc(b.get('simpan') or 30)}"></div>
            </div>
            <div class="row" style="margin-top:10px">
              <label class="muted kecil"><input type="checkbox" name="remote" value="1"
                {remote_cek}> Kirim juga ke tempat lain (remote)</label>
            </div>
            <div class="grid">
              <div><label class="muted kecil">Alamat tujuan remote (khusus teknisi)</label>
                <span class="bantu">Server atau NAS lain untuk salinan tambahan.</span>
                <input type="text" name="host" value="{esc(b.get('host'))}"></div>
              <div><label class="muted kecil">User remote (khusus teknisi)</label>
                <span class="bantu">Kosongkan bila memakai akses SMB tamu.</span>
                <input type="text" name="user" value="{esc(b.get('user'))}"
                       placeholder="kosong = SMB guest"></div>
              {_sandi_html('sandi', punya_sandi, 'Sandi remote')}
              <div><label class="muted kecil">Folder remote (khusus teknisi)</label>
                <span class="bantu">Contoh: BACKUP/Absensi.</span>
                <input type="text" name="dir" value="{esc(b.get('dir'))}"
                       placeholder="mis. BACKUP/Absensi"></div>
            </div>
            <div class="row" style="margin-top:12px"><button class="tombol-utama">💾 Simpan tujuan</button></div>
          </form>
        </div>
      </details>
    </div>"""


def _kartu_alert(a: dict) -> str:
    return f"""<div class="card">
      <h2 style="margin-top:0">⚙️ Ambang peringatan</h2>
      <p class="bantu" style="margin:0 0 10px">Batas kapan teknisi perlu diberi tahu
      bahwa server mulai bermasalah.</p>
      <form method="post" action="{U('/sistem/alert')}">
        <div class="grid">
          <div><label class="muted kecil">Suhu maksimal (°C)</label>
            <span class="bantu">Peringatan bila server lebih panas dari ini.</span>
            <input type="number" name="suhu" min="1" max="150"
                   value="{esc(a.get('suhu') or 70)}"></div>
          <div><label class="muted kecil">Pemakaian RAM maksimal (%)</label>
            <span class="bantu">Peringatan bila memori hampir penuh.</span>
            <input type="number" name="ram" min="1" max="100"
                   value="{esc(a.get('ram') or 85)}"></div>
          <div><label class="muted kecil">Pemakaian disk maksimal (%)</label>
            <span class="bantu">Peringatan bila penyimpanan hampir penuh.</span>
            <input type="number" name="disk" min="1" max="100"
                   value="{esc(a.get('disk') or 85)}"></div>
          <div><label class="muted kecil">Dianggap mati setelah (menit)</label>
            <span class="bantu">Lama tidak menjawab sebelum dianggap mati.</span>
            <input type="number" name="mati_menit" min="1" max="1440"
                   value="{esc(a.get('mati_menit') or 10)}"></div>
        </div>
        <div class="row" style="margin-top:12px"><button class="tombol-utama">💾 Simpan ambang</button></div>
      </form>
    </div>"""


@router.get("/sistem", response_class=HTMLResponse)
@app.get("/sistem", response_class=HTMLResponse)
async def sistem_page(request: Request):
    r = butuh_login(request, "/sistem")
    if r:
        return r
    ok = request.query_params.get("ok", "")
    error = request.query_params.get("error", "")
    uji = request.query_params.get("uji", "")
    data = sistem.muat()
    pusat = sistem.baca_pusat()
    cabang = sistem.baca_cabang()
    backup = data.get("backup") or {}
    alert = data.get("alert") or {}
    arsip = sistem.riwayat_backup(5)
    disk = sistem.info_disk(str(backup.get("tujuan") or ""))
    try:
        semua_toko = [str(s.get("shop_code") or "").upper()
                      for s in db_shops()]
    except Exception:  # noqa: BLE001
        semua_toko = []
    # Pisahkan: pusat (server ini) dan cabang sungguhan. TEMPAT_LAIN bukan cabang.
    kode_pusat = ""
    try:
        kode_pusat = str(sistem.kode_pusat() or "")
    except Exception:  # noqa: BLE001
        kode_pusat = ""
    bukan = {"TEMPAT_LAIN"}
    cabang_asli = {k: v for k, v in cabang.items()
                   if str(k).upper() not in bukan and str(k).upper() != kode_pusat.upper()}
    lain_lain = {k: v for k, v in cabang.items() if str(k).upper() in bukan}
    tersedia = [k for k in semua_toko if k and k not in cabang and k not in bukan]
    kartu = "".join(_kartu_cabang(k, c) for k, c in sorted(cabang_asli.items()))
    kartu_lain = "".join(_kartu_cabang(k, c, lain=True) for k, c in sorted(lain_lain.items()))
    pesan = ""
    if ok:
        pesan += f'<div class="card ok">✅ {esc(ok)}</div>'
    if error:
        pesan += f'<div class="card bad">❌ {esc(error)}</div>'
    if uji:
        pesan += f'<div class="card"><b>Hasil uji:</b> {esc(uji)}</div>'
    try:
        cek_server = sistem.uji_box(pusat)
        server_hidup = bool(cek_server.get("ok"))
        pesan_server = str(cek_server.get("pesan") or "")
    except Exception:  # noqa: BLE001
        server_hidup = False
        pesan_server = ""
    backup_terakhir = arsip[0]["waktu"] if arsip else None
    if backup_terakhir is None:
        umur_backup = None
    else:
        umur_backup = max(0, (datetime.now() - backup_terakhir).days)
    if server_hidup:
        kelas_server, teks_server = "ok", "hidup"
        saran_server = "Server menjawab dengan normal."
    else:
        kelas_server, teks_server = "bad", "mati"
        saran_server = (f"Server tidak menjawab ({pesan_server}). Hubungi teknisi."
                        if pesan_server else "Server tidak menjawab. Hubungi teknisi.")
    if backup_terakhir is None:
        kelas_backup, teks_backup = "bad", "belum ada"
        saran_backup = "Belum ada backup. Jalankan backup sekarang."
    elif umur_backup > 7:
        kelas_backup = "bad"
        teks_backup = backup_terakhir.strftime("%d-%m-%Y")
        saran_backup = f"Backup terakhir {umur_backup} hari lalu. Segera backup lagi."
    else:
        kelas_backup = "ok"
        teks_backup = backup_terakhir.strftime("%d-%m-%Y")
        saran_backup = f"Backup terakhir {umur_backup} hari lalu."
    kelas_cabang = "ok" if cabang_asli else "warn"
    saran_cabang = (f"{len(cabang_asli)} cabang dipantau (pusat tidak dihitung)."
                    if cabang_asli
                    else "Belum ada cabang. Tambahkan bila toko sudah siap.")
    isi = f"""{pesan}
    <div class="kepala"><p class="eyebrow">Sistem</p>
      <h1 style="margin:0">Kesehatan aplikasi</h1>
      <p class="bantu" style="margin:4px 0 0">Ringkasan cepat. Bagian untuk teknisi
      bisa dilipat di bawah.</p></div>
    <div class="ringkasan-status" aria-label="Ringkasan status sistem">
      <div class="chip {kelas_server}"><span class="chip-ikon">🖥️</span>
        <span>Server: <b>{teks_server}</b><span class="bantu">{esc(saran_server)}</span></span></div>
      <div class="chip {kelas_backup}"><span class="chip-ikon">💾</span>
        <span>Backup terakhir: <b>{teks_backup}</b><span class="bantu">{esc(saran_backup)}</span></span></div>
      <div class="chip {kelas_cabang}"><span class="chip-ikon">🏪</span>
        <span>Cabang terpantau: <b>{len(cabang_asli)}</b><span class="bantu">{esc(saran_cabang)}</span></span></div>
    </div>
    <h2>🏪 Cabang &amp; toko</h2>
    <p class="bantu">Pusat: <b>{esc(cabang.get(kode_pusat, {}).get('nama') or kode_pusat or '—')}</b>
      (server ini) · {len(cabang_asli)} cabang dipantau</p>
    <p class="bantu" style="margin:-4px 0 10px">Daftar toko yang dipantau. Klik
    "Ubah cabang" bila alamat toko berubah.</p>
    {kartu or '<div class="card muted">Belum ada cabang terdaftar.</div>'}
    {(('<h2>🚪 Akses luar</h2><p class="bantu">Penanda absen dari jaringan '
        'yang tidak dikenali. Bukan cabang fisik, hanya pencatat.</p>' + kartu_lain)
      if kartu_lain else '')}
    {_kartu_tambah_cabang(tersedia)}
    {_kartu_backup(backup, arsip, disk)}
    <details>
      <summary>⚙️ Pengaturan teknis (untuk teknisi)</summary>
      <div class="isi-details">
        <p class="bantu">Bagian ini hanya untuk teknisi. Sebagian besar pemilik
        tidak perlu mengubah apa pun di sini.</p>
        {_kartu_pusat(pusat)}
        {_kartu_alert(alert)}
      </div>
    </details>"""
    return page(request, "/sistem", "Sistem", isi)


def db_shops() -> list[dict]:
    """Daftar toko untuk pilihan 'tambah cabang' (tanpa mengubah apa pun)."""
    hasil = []
    try:
        with contextlib.closing(db_ro()) as conn:
            hasil = [dict(r) for r in conn.execute(
                "SELECT shop_code, shop_name, agent_url, is_active FROM shops "
                "ORDER BY shop_code").fetchall()]
    except Exception:  # noqa: BLE001
        return []
    return hasil


@router.post("/sistem/pusat")
@app.post("/sistem/pusat")
async def sistem_pusat_simpan(request: Request, nama: str = Form(""),
                              tailscale_ip: str = Form(""), lan_ip: str = Form(""),
                              port: str = Form("8000"), ssh_user: str = Form("root"),
                              ssh_pass: str = Form(""), hapus_sandi: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman /sistem adalah konfigurasi server (setara wizard /setup), jadi
    # tetap boleh menyimpan walau panel berjalan dalam mode baca-saja.
    blok = None
    if blok:
        return blok
    try:
        lama = sistem.baca_pusat()
        sandi = str(lama.get("ssh_pass") or "")
        if hapus_sandi == "1":
            sandi = ""
        elif ssh_pass.strip():
            sandi = ssh_pass.strip()
        sistem.set_pusat(nama=nama.strip() or "Toko Pusat",
                         tailscale_ip=tailscale_ip.strip(),
                         lan_ip=lan_ip.strip(),
                         port=int(port or 8000),
                         ssh_user=ssh_user.strip() or "root",
                         ssh_pass=sandi)
    except Exception as exc:  # noqa: BLE001
        return _sistem_redirect(error=f"Gagal menyimpan box pusat: {exc}")
    return _sistem_redirect(ok="Pengaturan box pusat disimpan")


@router.post("/sistem/cabang")
@app.post("/sistem/cabang")
async def sistem_cabang_simpan(request: Request, kode: str = Form(""),
                               nama: str = Form(""), tailscale_ip: str = Form(""),
                               lan_ip: str = Form(""), port: str = Form("8000"),
                               ssh_user: str = Form("root"), ssh_pass: str = Form(""),
                               hapus_sandi: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman /sistem adalah konfigurasi server (setara wizard /setup), jadi
    # tetap boleh menyimpan walau panel berjalan dalam mode baca-saja.
    blok = None
    if blok:
        return blok
    kode = (kode or "").strip().upper()
    if not kode:
        return _sistem_redirect(error="Kode cabang wajib diisi")
    try:
        lama = sistem.baca_cabang().get(kode) or {}
        sandi = str(lama.get("ssh_pass") or "")
        if hapus_sandi == "1":
            sandi = ""
        elif ssh_pass.strip():
            sandi = ssh_pass.strip()
        sistem.set_cabang(kode, nama=nama.strip() or lama.get("nama") or kode,
                          tailscale_ip=tailscale_ip.strip(),
                          lan_ip=lan_ip.strip(), port=int(port or 8000),
                          ssh_user=ssh_user.strip() or "root", ssh_pass=sandi)
    except Exception as exc:  # noqa: BLE001
        return _sistem_redirect(error=f"Gagal menyimpan cabang: {exc}")
    return _sistem_redirect(ok=f"Cabang {kode} disimpan")


def _konfirmasi_hapus_cabang(request: Request, kode: str):
    """Halaman konfirmasi sebelum cabang dihapus dari konfigurasi pantau."""
    data = sistem.baca_cabang() or {}
    # baca_cabang() bisa mengembalikan {kode: {...}} atau {"cabang": {...}}
    cab = data.get("cabang") if isinstance(data, dict) and "cabang" in data else data
    isi_cabang = (cab or {}).get(kode) or {}
    if not isinstance(isi_cabang, dict):
        isi_cabang = {}
    nama = esc(isi_cabang.get("nama") or kode)
    body = f"""
    <div class="card" style="max-width:640px">
      <h2 style="margin-top:0">Hapus cabang {esc(kode)}?</h2>
      <p>Cabang <b>{nama}</b> akan dihapus dari <b>.sistem.json</b>
      (daftar pantau di halaman ini dan di bot).</p>
      <ul>
        <li>Tabel <code>shops</code> <b>tidak</b> diubah — absen karyawan cabang
            tetap sah.</li>
        <li>Data absen, bonus, dan kasbon tidak disentuh.</li>
        <li>Riwayat tidak bisa dipulihkan otomatis dari halaman ini, tetapi
            nilai IP bisa diisi ulang kapan saja.</li>
      </ul>
      <form method="post" action="{U('/sistem/cabang/hapus')}">
        <input type="hidden" name="kode" value="{esc(kode)}">
        <input type="hidden" name="tahap" value="hapus">
        <p style="margin-bottom:6px">Untuk memastikan, ketik
          <b>{esc(kode)}</b> di kotak ini:</p>
        <input name="konfirmasi" placeholder="{esc(kode)}" autocomplete="off"
               style="max-width:220px">
        <div style="margin-top:10px">
          <button class="danger">🗑️ Hapus dari daftar</button>
          <a href="{U('/sistem')}" style="margin-left:10px">Batal</a>
        </div>
      </form>
    </div>"""
    return page(request, "sistem", "Konfirmasi hapus cabang", body)


@router.post("/sistem/cabang/hapus")
@app.post("/sistem/cabang/hapus")
async def sistem_cabang_hapus(request: Request, kode: str = Form(""),
                              tahap: str = Form(""), konfirmasi: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Konfirmasi dua langkah: permintaan pertama hanya menampilkan halaman
    # "yakin hapus?", baru tombol "Ya, hapus" mengirim tahap=hapus.
    if (tahap or "").strip().lower() != "hapus":
        return _konfirmasi_hapus_cabang(request, (kode or "").strip().upper())
    # Halaman /sistem adalah konfigurasi server (setara wizard /setup), jadi
    # tetap boleh menyimpan walau panel berjalan dalam mode baca-saja.
    blok = None
    if blok:
        return blok
    kode = (kode or "").strip().upper()
    if not kode:
        return _sistem_redirect(error="Kode cabang kosong")
    if kode == (sistem.kode_pusat() or "").upper():
        return _sistem_redirect(error="Toko pusat (server ini) tidak boleh dihapus.")
    if (konfirmasi or "").strip().upper() != kode:
        return _sistem_redirect(
            error="Penghapusan dibatalkan: ketikan konfirmasi tidak sama dengan kode cabang.")
    try:
        sistem.hapus_cabang(kode)
    except Exception as exc:  # noqa: BLE001
        return _sistem_redirect(error=f"Gagal menghapus: {exc}")
    return _sistem_redirect(ok=f"Cabang {kode} dihapus dari .sistem.json "
                               f"(tabel shops tidak diubah)")


@router.post("/sistem/backup")
@app.post("/sistem/backup")
async def sistem_backup_simpan(request: Request, tujuan: str = Form(""),
                               remote: str = Form(""), host: str = Form(""),
                               user: str = Form(""), sandi: str = Form(""),
                               dir: str = Form(""), jam: str = Form("02:00"),
                               simpan: str = Form("30"), hapus_sandi: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman /sistem adalah konfigurasi server (setara wizard /setup), jadi
    # tetap boleh menyimpan walau panel berjalan dalam mode baca-saja.
    blok = None
    if blok:
        return blok
    jam = (jam or "02:00").strip()
    if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", jam):
        return _sistem_redirect(error="Format jam harus HH:MM")
    try:
        lama = (sistem.muat().get("backup") or {})
        pw = str(lama.get("pass") or "")
        if hapus_sandi == "1":
            pw = ""
        elif sandi.strip():
            pw = sandi.strip()
        sistem.set_backup(tujuan=tujuan.strip() or "/root/backup-absensi",
                          remote=(remote == "1"), host=host.strip(),
                          user=user.strip(), **{"pass": pw},
                          dir=dir.strip(), jam=jam,
                          simpan=max(1, int(simpan or 30)))
    except Exception as exc:  # noqa: BLE001
        return _sistem_redirect(error=f"Gagal menyimpan tujuan backup: {exc}")
    return _sistem_redirect(ok="Pengaturan backup disimpan")


@router.post("/sistem/alert")
@app.post("/sistem/alert")
async def sistem_alert_simpan(request: Request, suhu: str = Form("70"),
                              ram: str = Form("85"), disk: str = Form("85"),
                              mati_menit: str = Form("10")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman /sistem adalah konfigurasi server (setara wizard /setup), jadi
    # tetap boleh menyimpan walau panel berjalan dalam mode baca-saja.
    blok = None
    if blok:
        return blok
    try:
        sistem.set_alert(suhu=int(suhu), ram=int(ram), disk=int(disk),
                         mati_menit=int(mati_menit))
    except Exception as exc:  # noqa: BLE001
        return _sistem_redirect(error=f"Gagal menyimpan ambang: {exc}")
    return _sistem_redirect(ok="Ambang alert disimpan")


@router.post("/sistem/uji")
@app.post("/sistem/uji")
async def sistem_uji(request: Request, kode: str = Form("pusat")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman /sistem adalah konfigurasi server (setara wizard /setup), jadi
    # tetap boleh menyimpan walau panel berjalan dalam mode baca-saja.
    blok = None
    if blok:
        return blok
    kode = (kode or "pusat").strip()
    if kode.lower() == "pusat":
        cfg = sistem.baca_pusat()
        label = "Box pusat"
    else:
        cfg = sistem.baca_cabang().get(kode.upper())
        label = f"Cabang {kode.upper()}"
        if not cfg:
            return _sistem_redirect(error=f"{label} tidak ditemukan")
    hasil = sistem.uji_box(cfg)
    if not hasil.get("ok") or not hasil.get("data"):
        return _sistem_redirect(error=f"Uji {label} gagal: "
                                       f"{hasil.get('pesan') or 'tidak menjawab'}")
    m = hasil["data"]
    ram = (m.get("ram") or {}).get("persen") or 0
    disk = (m.get("disk") or {}).get("persen") or 0
    suhu = m.get("suhu")
    cpu = m.get("cpu")
    teks = (f"{label} ✅ · suhu {suhu if suhu is not None else 'n/a'}°C · "
            f"CPU {cpu if cpu is not None else 'n/a'}% · RAM {ram:.0f}% · "
            f"disk {disk:.0f}% · via {hasil.get('sumber') or '-'}")
    return _sistem_redirect(ok=teks)


@router.post("/sistem/backup/uji-tulis")
@app.post("/sistem/backup/uji-tulis")
async def sistem_backup_uji_tulis(request: Request):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman /sistem adalah konfigurasi server (setara wizard /setup), jadi
    # tetap boleh menyimpan walau panel berjalan dalam mode baca-saja.
    blok = None
    if blok:
        return blok
    tujuan = (sistem.muat().get("backup") or {}).get("tujuan")
    ok, pesan = sistem.uji_tulis(tujuan)
    return _sistem_redirect(ok=pesan) if ok else _sistem_redirect(error=pesan)


@router.post("/sistem/backup/sekarang")
@app.post("/sistem/backup/sekarang")
async def sistem_backup_sekarang(request: Request):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman /sistem adalah konfigurasi server (setara wizard /setup), jadi
    # tetap boleh menyimpan walau panel berjalan dalam mode baca-saja.
    blok = None
    if blok:
        return blok
    try:
        ok, pesan = await asyncio.to_thread(sistem.jalankan_backup, sys.modules[__name__])
    except Exception as exc:  # noqa: BLE001
        return _sistem_redirect(error=f"Backup gagal: {type(exc).__name__}: {exc}")
    return _sistem_redirect(ok=pesan) if ok else _sistem_redirect(error=pesan)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")

# ---------------------------------------------------------------- jadwal tugas
@app.get("/panel/jadwal", response_class=HTMLResponse)
@router.get("/jadwal", response_class=HTMLResponse)
async def jadwal_get(request: Request, key: str = "", pesan: str = "", error: str = ""):
    r = butuh_login(request, "/jadwal")
    if r:
        return r
    import panel_jadwal as pj
    daftar = pj.daftar()
    satu = pj.aturan(key) if key else None
    isi = (pj._form(satu, pesan, error) + pj._tabel(daftar))
    return page(request, "/jadwal", "Jadwal Tugas", isi)


@app.post("/panel/jadwal/simpan", response_class=HTMLResponse)
@router.post("/jadwal/simpan", response_class=HTMLResponse)
async def jadwal_simpan(request: Request,
                        key: str = Form(""), nama: str = Form(""),
                        pertanyaan: str = Form(""), hari: int = Form(0),
                        jam: str = Form("09:00"), ulang_menit: int = Form(60),
                        alur: str = Form("ya_tidak"), teks_selesai: str = Form(""),
                        aktif: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman Jadwal Tugas sengaja TIDAK terkena READ_ONLY: pemilik perlu bisa
    # menambah/mengurangi tugas dari web. Gerbang MENULIS tetap berlaku untuk
    # Database SQL, Berkas, Backup, Restart, dan Menu Bot.
    import panel_jadwal as pj
    nama = (nama or "").strip()
    pertanyaan = (pertanyaan or "").strip()
    jam = (jam or "").strip()
    if not nama or not pertanyaan:
        return RedirectResponse(U("/jadwal") + "?error=" + urllib.parse.quote(
            "Nama tugas dan pertanyaan wajib diisi"), status_code=303)
    if not re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", jam):
        return RedirectResponse(U("/jadwal") + "?error=" + urllib.parse.quote(
            "Jam harus bentuk HH:MM, mis. 09:00"), status_code=303)
    # -1 = setiap hari (nilai 0 tetap berarti Senin)
    tiap_hari = 1 if int(hari) == -1 else 0
    if not tiap_hari and not (0 <= int(hari) <= 6):
        return RedirectResponse(U("/jadwal") + "?error=" + urllib.parse.quote(
            "Hari tidak valid"), status_code=303)
    hari_simpan = 0 if tiap_hari else int(hari)
    # _migrasi (bukan cuma init_tabel): pastikan semua kolom ada di tabel lama
    # sebelum UPDATE/INSERT, supaya simpanan dari web tidak gagal di kolom
    # yang belum termigrasi.
    pj._migrasi()
    k = (key or "").strip() or pj._kunci_aman(nama)
    import database as _db
    # Baris kunci seperti 'bersih_toko' harus benar-benar ada sebagai baris
    # itu sendiri; pastikan_bersih_toko() memakai INSERT OR IGNORE sehingga
    # jam/aktif/teks yang sudah tersimpan tidak tertimpa nilai bawaan 08:50.
    if k == "bersih_toko":
        pj.pastikan_bersih_toko()
    with _db.get_conn() as conn:
        ada = conn.execute("SELECT key FROM jadwal_tugas_aturan WHERE key=?", (k,)).fetchone()
        if ada:
            conn.execute(
                "UPDATE jadwal_tugas_aturan SET nama=?, pertanyaan=?, hari=?, jam=?,"
                " ulang_menit=?, alur=?, teks_selesai=?, aktif=?, tiap_hari=?,"
                " updated_at=? WHERE key=?",
                (nama, pertanyaan, hari_simpan, jam,
                 max(1, min(1440, int(ulang_menit))), alur, teks_selesai,
                 1 if aktif else 0, tiap_hari, _db.now_str(), k))
        else:
            conn.execute(
                "INSERT OR IGNORE INTO jadwal_tugas_aturan (key, nama, pertanyaan, hari, jam,"
                " ulang_menit, alur, teks_selesai, aktif, tiap_hari, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (k, nama, pertanyaan, hari_simpan, jam,
                 max(1, min(1440, int(ulang_menit))), alur, teks_selesai,
                 1 if aktif else 0, tiap_hari, _db.now_str(), _db.now_str()))
        conn.commit()
    return RedirectResponse(U("/jadwal") + "?pesan=" + urllib.parse.quote(
        f"Tugas \"{nama}\" disimpan"), status_code=303)


@app.post("/panel/jadwal/hapus", response_class=HTMLResponse)
@router.post("/jadwal/hapus", response_class=HTMLResponse)
async def jadwal_hapus(request: Request, key: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    # Halaman Jadwal Tugas sengaja TIDAK terkena READ_ONLY: pemilik perlu bisa
    # menambah/mengurangi tugas dari web. Gerbang MENULIS tetap berlaku untuk
    # Database SQL, Berkas, Backup, Restart, dan Menu Bot.
    import panel_jadwal as pj
    if key in pj.TAK_BISA_HAPUS:
        return RedirectResponse(U("/jadwal") + "?error=" + urllib.parse.quote(
            f"Tugas \"{key}\" adalah fitur inti dan tidak bisa dihapus "
            "(bisa dinonaktifkan)"), status_code=303)
    pj.init_tabel()
    import database as _db
    with _db.get_conn() as conn:
        conn.execute("DELETE FROM jadwal_tugas_aturan WHERE key=?", (key,))
    return RedirectResponse(U("/jadwal") + "?pesan=" + urllib.parse.quote(
        "Tugas dihapus"), status_code=303)


# ---------------------------------------------------------------- notice tugas
@app.get("/panel/notice", response_class=HTMLResponse)
@router.get("/notice", response_class=HTMLResponse)
async def notice_get(request: Request, pesan: str = "", error: str = ""):
    r = butuh_login(request, "/notice")
    if r:
        return r
    import panel_notice as pn
    import notice as nt
    isi = pn._form(pesan, error) + pn._tabel(nt.daftar_job())
    return page(request, "/notice", "Notice & Tugas", isi)


@app.post("/panel/notice/simpan", response_class=HTMLResponse)
@router.post("/notice/simpan", response_class=HTMLResponse)
async def notice_simpan(request: Request,
                        judul: str = Form(""), pertanyaan: str = Form(""),
                        teks_selesai: str = Form(""), sasaran: str = Form("toko"),
                        tujuan: str = Form("channel"), ulang: str = Form("ulang30"),
                        bukti: str = Form(""), waktu: str = Form("sekarang"),
                        jadwal: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    import notice as nt
    judul = (judul or "").strip()
    pertanyaan = (pertanyaan or "").strip()
    if not judul or not pertanyaan:
        return RedirectResponse(U("/notice") + "?error=" + urllib.parse.quote(
            "Judul dan pertanyaan wajib diisi"), status_code=303)
    tanggal = ""
    jam = ""
    if waktu == "nanti":
        jadwal = (jadwal or "").strip().replace("T", " ")
        m = re.match(r"^(\d{4}-\d{2}-\d{2})[ ]([01]?\d|2[0-3]):([0-5]\d)$", jadwal)
        if not m:
            return RedirectResponse(U("/notice") + "?error=" + urllib.parse.quote(
                "Tanggal & jam harus diisi (YYYY-MM-DD HH:MM)"), status_code=303)
        tanggal = m.group(1)
        jam = f"{int(m.group(2)):02d}:{m.group(3)}"
    token = nt.job_baru(judul, pertanyaan, teks_selesai.strip() or nt.TEKS_STATUS,
                        sasaran=sasaran, tujuan=tujuan, ulang=ulang,
                        bukti=1 if bukti else 0, tanggal=tanggal, jam=jam)
    ket = "dijadwalkan " + (f"{tanggal} {jam}" if tanggal else "sekarang")
    return RedirectResponse(U("/notice") + "?pesan=" + urllib.parse.quote(
        f"Tugas \"{judul}\" disimpan ({ket})"), status_code=303)


@app.post("/panel/notice/kirim", response_class=HTMLResponse)
@router.post("/notice/kirim", response_class=HTMLResponse)
async def notice_kirim(request: Request, token: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    import notice as nt
    # Panel tidak memegang Bot: turunkan jadwal ke sekarang, loop bot mengirim.
    if not nt.tandai_sekarang((token or "").strip()):
        return RedirectResponse(U("/notice") + "?error=" + urllib.parse.quote(
            "Tugas tidak ditemukan"), status_code=303)
    return RedirectResponse(U("/notice") + "?pesan=" + urllib.parse.quote(
        "Tugas dijadwalkan kirim sekarang — dikirim oleh bot dalam ±30 detik"),
        status_code=303)


@app.post("/panel/notice/hapus", response_class=HTMLResponse)
@router.post("/notice/hapus", response_class=HTMLResponse)
async def notice_hapus(request: Request, token: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    import notice as nt
    nt.job_hapus((token or "").strip())
    return RedirectResponse(U("/notice") + "?pesan=" + urllib.parse.quote(
        "Tugas dihapus"), status_code=303)


# ---------------------------------------------------------------- riwayat channel
@app.get("/panel/riwayat", response_class=HTMLResponse)
@router.get("/riwayat", response_class=HTMLResponse)
async def riwayat_get(request: Request, dari: str = "", sampai: str = "",
                      pesan: str = "", error: str = ""):
    r = butuh_login(request, "/riwayat")
    if r:
        return r
    import pembersih_channel as pc
    import panel_riwayat as pr
    import database as _db
    from datetime import timedelta as _timedelta
    hari_ini = _db.now_wib().strftime("%Y-%m-%d")
    dari = (dari or "").strip() or (
        _db.now_wib() - _timedelta(days=6)).strftime("%Y-%m-%d")
    sampai = (sampai or "").strip() or hari_ini
    try:
        rows = pc.ringkas(dari, sampai)
    except Exception as exc:  # noqa: BLE001
        rows = []
        error = error or f"Gagal membaca riwayat: {exc}"
    jam = f"{pc.jam_bersih()[0]:02d}:{pc.jam_bersih()[1]:02d}"
    isi = pr._isi(rows, dari, sampai, pesan, error, jam)
    return page(request, "/riwayat", "Riwayat Channel", isi)


@app.post("/panel/riwayat/jam", response_class=HTMLResponse)
@router.post("/riwayat/jam", response_class=HTMLResponse)
async def riwayat_jam(request: Request, jam: str = Form("")):
    if not sesi_ok(request):
        return RedirectResponse(U("/masuk"), status_code=303)
    import pembersih_channel as pc
    if not pc.set_jam((jam or "").strip()):
        return RedirectResponse(U("/riwayat") + "?error=" + urllib.parse.quote(
            "Jam harus bentuk HH:MM (24 jam), mis. 23:58"), status_code=303)
    return RedirectResponse(U("/riwayat") + "?pesan=" + urllib.parse.quote(
        f"Jam pembersihan disimpan: {jam.strip()}"), status_code=303)
