"""Dashboard web absensi: pantau + edit data dari browser.

Login: token akses (ADMIN_TOKEN di .env) + sesi cookie.
Akses: http://192.168.5.2:8000/dashboard  atau  http://100.64.43.50:8000/dashboard
"""
import hashlib
import html
import os
import secrets
from datetime import datetime
from typing import Optional

from fastapi import Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import database as db

P = ""            # prefix alamat: "" (standalone) atau "/panel" (sub-menu 8000)
COOKIE = "absensi_sesi"
SESI: dict[str, int] = {}   # token sesi -> waktu kedaluwarsa (epoch)


def _token_admin() -> str:
    return os.getenv("ADMIN_TOKEN") or ""


def _cek_sesi(request: Request) -> bool:
    tok = request.cookies.get(COOKIE)
    if not tok:
        return False
    exp = SESI.get(tok)
    if not exp or exp < datetime.now().timestamp():
        SESI.pop(tok, None)
        return False
    return True


def _U(jalur: str) -> str:
    """Alamat dashboard dengan prefix otomatis (mendukung sub-menu /panel)."""
    return P + jalur


def _rp(n) -> str:
    try:
        return "Rp " + f"{int(n or 0):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "Rp 0"


CSS = """
:root{
  color-scheme:dark;
  --bg:#070e1a;--bg-2:#0b1424;
  --surface:#0e1a2c;--surface-2:#122239;--surface-3:#172b46;
  --line:#1d3350;--line-soft:#172941;
  --text:#e8eff8;--dim:#a4b6ca;--mute:#7b8fa5;
  --teal:#2dd4bf;--sky:#38bdf8;
  --ok:#34d399;--warn:#fbbf24;--bad:#fb7185;
  --r:16px;--r-sm:10px;
  --shadow:0 18px 44px -22px rgba(0,0,0,.85);
  --focus:0 0 0 3px rgba(45,212,191,.25);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0;min-height:100vh;font-family:"Quicksand","Plus Jakarta Sans","Segoe UI",
  system-ui,-apple-system,Roboto,sans-serif;font-size:15px;line-height:1.55;color:var(--text);
  background:
    radial-gradient(1100px 520px at 12% -8%,rgba(45,212,191,.12),transparent 60%),
    radial-gradient(900px 480px at 100% 0%,rgba(56,189,248,.10),transparent 55%),
    linear-gradient(180deg,var(--bg-2),var(--bg));
  background-attachment:fixed;-webkit-font-smoothing:antialiased;
}
a{color:var(--teal);text-decoration:none}
a:hover{text-decoration:underline;text-underline-offset:3px}
:focus-visible{outline:2px solid var(--teal);outline-offset:2px}

/* ---------- Header & navigasi ---------- */
header{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:18px;flex-wrap:wrap;
  padding:12px clamp(14px,3vw,28px);background:rgba(10,20,35,.84);border-bottom:1px solid var(--line);
  backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);box-shadow:0 10px 30px -20px #000}
.brand{display:flex;align-items:center;gap:12px;min-width:0}
.brand-mark{display:grid;place-items:center;width:42px;height:42px;border-radius:12px;
  background:linear-gradient(135deg,rgba(45,212,191,.22),rgba(56,189,248,.18));
  border:1px solid rgba(45,212,191,.35);font-size:20px;box-shadow:inset 0 1px 0 #ffffff14;flex:0 0 auto}
.brand-text{min-width:0}
header h1{margin:0;font-size:16px;line-height:1.2;letter-spacing:-.01em;color:var(--text);font-weight:700}
.brand-text p{margin:2px 0 0;font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;
  color:var(--mute);font-weight:700}
nav{display:flex;gap:6px;flex-wrap:wrap;margin-left:auto;align-items:center}
nav a{display:inline-flex;align-items:center;gap:6px;padding:8px 13px;border:1px solid transparent;
  border-radius:999px;background:transparent;color:var(--dim);font-size:13px;font-weight:600;
  text-decoration:none;transition:background .16s,color .16s,border-color .16s,transform .16s}
nav a:hover{background:var(--surface-2);color:var(--text);border-color:var(--line);text-decoration:none}
nav a.on{background:linear-gradient(135deg,rgba(45,212,191,.20),rgba(56,189,248,.16));
  color:#d7fff9;border-color:rgba(45,212,191,.45);box-shadow:0 8px 20px -14px #2dd4bf}
nav a.nav-exit{margin-left:6px;color:#fecdd3;border-color:rgba(251,113,133,.25);
  background:rgba(251,113,133,.07)}
nav a.nav-exit:hover{background:rgba(251,113,133,.15);border-color:rgba(251,113,133,.45);color:#fff}

/* ---------- Kerangka halaman ---------- */
main{width:100%;max-width:1240px;margin:0 auto;padding:clamp(18px,3.5vw,34px)}
.page-head{display:flex;align-items:flex-end;justify-content:space-between;gap:18px;
  flex-wrap:wrap;margin:4px 0 22px}
.eyebrow{margin:0 0 6px;font-size:11px;font-weight:700;letter-spacing:.16em;
  text-transform:uppercase;color:var(--teal)}
.page-title{display:block;margin:0;font-size:clamp(21px,3vw,27px);line-height:1.2;
  letter-spacing:-.02em;color:#f2f8ff;font-weight:700;text-transform:none}
.page-title::before{display:none}
.page-sub{margin:6px 0 0;color:var(--mute);font-size:13.5px;max-width:62ch}
.page-meta{display:inline-flex;align-items:center;gap:8px;padding:9px 14px;border:1px solid var(--line);
  border-radius:999px;background:var(--surface);color:var(--dim);font-size:12.5px;font-weight:700;
  letter-spacing:.02em;box-shadow:var(--shadow);white-space:nowrap}
h2{display:flex;align-items:center;gap:10px;margin:26px 0 12px;font-size:12.5px;line-height:1.4;
  letter-spacing:.10em;text-transform:uppercase;color:var(--dim);font-weight:700}
h2::before{content:"";width:4px;height:16px;border-radius:2px;flex:0 0 auto;
  background:linear-gradient(180deg,var(--teal),var(--sky))}
.count-badge{display:inline-flex;align-items:center;justify-content:center;min-width:24px;height:22px;
  padding:0 8px;border-radius:999px;background:var(--surface-3);border:1px solid var(--line);
  color:var(--dim);font-size:11px;letter-spacing:0;font-weight:700}

/* ---------- Kartu & KPI ---------- */
.card,.emp,.kpi{background:linear-gradient(180deg,var(--surface-2),var(--surface));
  border:1px solid var(--line-soft);border-radius:var(--r);padding:18px 20px;
  box-shadow:var(--shadow);margin-bottom:16px}
.card,.emp{padding:18px 20px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}
.kpi{position:relative;overflow:hidden;padding:16px 18px;margin-bottom:0;
  transition:transform .18s,border-color .18s}
.kpi::after{content:"";position:absolute;inset:0 0 auto;height:3px;
  background:linear-gradient(90deg,var(--teal),var(--sky));opacity:.9}
.kpi:hover{transform:translateY(-2px);border-color:var(--line)}
.kpi-top{display:flex;align-items:center;gap:10px}
.kpi-icon{display:grid;place-items:center;width:34px;height:34px;border-radius:10px;
  background:rgba(45,212,191,.10);border:1px solid rgba(45,212,191,.22);font-size:16px;flex:0 0 auto}
.kpi-label{font-size:12px;line-height:1.3;color:var(--dim);font-weight:600}
.kpi b,.kpi-value{display:block;margin-top:12px;font-size:clamp(20px,2.4vw,26px);line-height:1.15;
  letter-spacing:-.02em;color:#f2f8ff;font-weight:700;font-variant-numeric:tabular-nums}
.kpi-note{display:block;margin-top:4px;font-size:11.5px;color:var(--mute)}
.kpi.sky::after{background:linear-gradient(90deg,#38bdf8,#818cf8)}
.kpi.amber::after{background:linear-gradient(90deg,#fbbf24,#fb923c)}
.kpi.rose::after{background:linear-gradient(90deg,#fb7185,#f472b6)}
.kpi.violet::after{background:linear-gradient(90deg,#a78bfa,#818cf8)}
.kpi.sky .kpi-icon{background:rgba(56,189,248,.10);border-color:rgba(56,189,248,.24)}
.kpi.amber .kpi-icon{background:rgba(251,191,36,.10);border-color:rgba(251,191,36,.24)}
.kpi.rose .kpi-icon{background:rgba(251,113,133,.10);border-color:rgba(251,113,133,.24)}
.kpi.violet .kpi-icon{background:rgba(167,139,250,.10);border-color:rgba(167,139,250,.24)}
.block-title{margin:0 0 10px;font-size:11px;letter-spacing:.12em;text-transform:uppercase;
  color:var(--mute);font-weight:700}

/* ---------- Tabel ---------- */
.table-wrap{width:100%;overflow-x:auto;margin-bottom:10px;border:1px solid var(--line-soft);
  border-radius:var(--r);background:var(--surface);box-shadow:var(--shadow);
  scrollbar-width:thin;scrollbar-color:var(--line) transparent}
table{width:100%;min-width:520px;border-collapse:collapse;font-size:13.5px}
thead th{position:sticky;top:0;padding:12px 14px;background:var(--surface-3);
  border-bottom:1px solid var(--line);color:var(--dim);font-size:11px;line-height:1.3;
  letter-spacing:.06em;text-transform:uppercase;font-weight:700;text-align:left;white-space:nowrap}
tbody td{padding:11px 14px;border-bottom:1px solid var(--line-soft);vertical-align:middle}
tbody tr:nth-child(even){background:rgba(255,255,255,.015)}
tbody tr:hover{background:var(--surface-2)}
tbody tr:last-child td{border-bottom:0}
td.empty{ padding:24px 16px;color:var(--mute);text-align:center;font-style:italic}
.cell-name{font-weight:700;color:var(--text)}
.cell-sub{margin-top:1px;font-size:11.5px;color:var(--mute)}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.strong{color:#fff;font-weight:700}
.muted{color:var(--mute)}
.mono{font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;font-size:.92em}
.nowrap{white-space:nowrap}
.clamp{max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* ---------- Form ---------- */
input,select,textarea{padding:9px 12px;border:1px solid var(--line);border-radius:10px;
  background:#0a1524;color:var(--text);font-family:inherit;font-size:14px;line-height:1.4;
  min-width:0;transition:border-color .16s,box-shadow .16s,background .16s}
input::placeholder,textarea::placeholder{color:#5f7389}
input:hover,select:hover,textarea:hover{border-color:#2c4767}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--teal);
  box-shadow:var(--focus);background:#0b1829}
select{appearance:none;-webkit-appearance:none;padding-right:34px;cursor:pointer;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'%3E%3Cpath fill='%237b8fa5' d='M1 1l5 5 5-5'/%3E%3C/svg%3E");
  background-repeat:no-repeat;background-position:right 12px center}
label{font-size:12px;color:var(--dim);font-weight:600}
.form-inline{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end}
.form-inline label{display:flex;flex-direction:column;gap:5px}
.form-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;align-items:end}
.form-grid-3{grid-template-columns:repeat(auto-fit,minmax(190px,1fr))}
.form-grid label{display:flex;flex-direction:column;gap:6px}
.form-grid input,.form-grid select,.form-grid textarea{width:100%}
.form-action{display:flex;align-items:flex-end}
.form-action button{width:100%}
.hint{color:var(--mute);font-size:12px;line-height:1.6;margin-top:8px}
code{padding:1px 6px;border-radius:6px;background:rgba(255,255,255,.05);border:1px solid var(--line-soft);
  color:var(--dim);font-size:.92em;font-family:ui-monospace,Consolas,monospace}

/* ---------- Tombol ---------- */
button{display:inline-flex;align-items:center;justify-content:center;gap:7px;padding:10px 16px;
  border:0;border-radius:10px;background:linear-gradient(135deg,#2dd4bf,#38bdf8);color:#04222b;
  font-family:inherit;font-size:13.5px;line-height:1.2;font-weight:700;letter-spacing:.01em;
  white-space:nowrap;cursor:pointer;box-shadow:0 10px 24px -14px rgba(45,212,191,.9);
  transition:transform .16s,filter .16s,background .16s,box-shadow .16s}
button:hover{filter:brightness(1.08);transform:translateY(-1px)}
button:active{transform:translateY(0);filter:brightness(.97)}
button.ghost{background:rgba(45,212,191,.09);color:#5eead4;border:1px solid rgba(45,212,191,.35);
  box-shadow:none}
button.ghost:hover{background:rgba(45,212,191,.16);color:#99f6e4}
button.danger{background:rgba(251,113,133,.12);color:#fda4af;border:1px solid rgba(251,113,133,.35);
  box-shadow:none}
button.danger:hover{background:rgba(251,113,133,.22);color:#fff}

/* ---------- Badge / pill ---------- */
.pill{display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;
  border:1px solid var(--line);background:var(--surface-3);color:var(--dim);
  font-size:11px;line-height:1.5;font-weight:700;white-space:nowrap}
.pill.ok{background:rgba(52,211,153,.12);border-color:rgba(52,211,153,.28);color:#6ee7b7}
.pill.wait{background:rgba(251,191,36,.12);border-color:rgba(251,191,36,.28);color:#fcd34d}
.pill.bad{background:rgba(251,113,133,.12);border-color:rgba(251,113,133,.28);color:#fda4af}
.pill.neutral{background:var(--surface-3);border-color:var(--line);color:var(--dim)}

/* ---------- Flash ---------- */
.flash{display:flex;align-items:flex-start;gap:10px;padding:12px 16px;margin-bottom:18px;
  border:1px solid;border-radius:12px;font-size:13.5px;line-height:1.5;font-weight:600}
.flash::before{font-weight:700;line-height:1.5}
.flash.ok{background:rgba(52,211,153,.09);border-color:rgba(52,211,153,.30);color:#a7f3d0}
.flash.ok::before{content:"✓"}
.flash.err{background:rgba(251,113,133,.09);border-color:rgba(251,113,133,.30);color:#fecdd3}
.flash.err::before{content:"!"}

/* ---------- Kartu karyawan ---------- */
.emp-head{display:flex;justify-content:space-between;align-items:flex-start;gap:14px;
  flex-wrap:wrap;margin-bottom:16px;padding-bottom:14px;border-bottom:1px solid var(--line-soft)}
.emp-title{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0}
.emp-name{font-size:15px;color:#f2f8ff}
.emp-id{display:inline-block;padding:2px 9px;border-radius:7px;background:#0a1524;
  border:1px solid var(--line);font-family:ui-monospace,Consolas,monospace;font-size:12px;
  font-weight:700;color:#5eead4;letter-spacing:.03em}
.emp-meta{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.meta-chip{display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border:1px solid var(--line-soft);
  border-radius:999px;background:rgba(255,255,255,.02);font-size:12px;color:var(--mute)}
.meta-chip b{color:var(--dim);font-weight:700}
.emp-block+.emp-block{margin-top:16px;padding-top:14px;border-top:1px dashed var(--line-soft)}
.emp-form{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;align-items:end}
.emp-form label{display:flex;flex-direction:column;gap:5px;font-size:11.5px;
  letter-spacing:.02em;color:var(--dim);font-weight:600}
.emp-form input,.emp-form select{width:100%}
.shop-form{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;
  align-items:end;min-width:0}
.shop-form label{display:flex;flex-direction:column;gap:5px;font-size:11.5px;color:var(--dim);
  font-weight:600}
.shop-form input{width:100%}

/* ---------- Aksi baris kasbon ---------- */
.actions{display:flex;flex-direction:column;gap:6px;min-width:120px}
.row-actions summary{display:inline-flex;align-items:center;gap:6px;width:max-content;
  padding:6px 10px;border:1px solid rgba(45,212,191,.32);border-radius:8px;
  background:rgba(45,212,191,.08);color:var(--teal);font-size:12px;font-weight:700;cursor:pointer;
  list-style:none;transition:background .16s}
.row-actions summary::-webkit-details-marker{display:none}
.row-actions summary:hover{background:rgba(45,212,191,.16)}
.row-edit{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.row-edit input{flex:1 1 110px;padding:7px 9px;font-size:12.5px}
.row-delete{margin:8px 0 0}

/* ---------- Pintu cepat ---------- */
.pintu{display:grid;grid-template-columns:repeat(auto-fit,minmax(235px,1fr));gap:14px;margin-bottom:8px}
.pintu a{position:relative;display:flex;align-items:flex-start;gap:12px;padding:16px 18px;
  border:1px solid var(--line-soft);border-radius:14px;overflow:hidden;
  background:linear-gradient(160deg,var(--surface-2),var(--surface));color:var(--text);
  text-decoration:none;box-shadow:var(--shadow);
  transition:transform .16s,border-color .16s,background .16s}
.pintu a::before{content:"";position:absolute;inset:0 auto 0 0;width:3px;opacity:0;
  background:linear-gradient(var(--teal),var(--sky));transition:opacity .16s}
.pintu a:hover{transform:translateY(-2px);border-color:rgba(45,212,191,.42);text-decoration:none;
  background:linear-gradient(160deg,var(--surface-3),var(--surface-2))}
.pintu a:hover::before{opacity:1}
.pintu-icon{font-size:21px;line-height:1;margin-top:1px}
.pintu-body{display:flex;flex-direction:column;gap:4px;min-width:0}
.pintu-body strong{font-size:14px;font-weight:700;color:var(--text)}
.pintu small{color:var(--mute);font-size:12px;line-height:1.5;font-weight:400}

/* ---------- Catatan / ringkasan aturan ---------- */
.note-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-top:6px}
.note-grid>div{padding:12px 14px;border:1px solid var(--line-soft);border-radius:12px;
  background:rgba(255,255,255,.02)}
.note-grid span{display:block;font-size:11px;letter-spacing:.08em;text-transform:uppercase;
  color:var(--mute);font-weight:700}
.note-grid b{display:block;margin-top:4px;font-size:15px;color:var(--text);
  font-variant-numeric:tabular-nums}

/* ---------- Login ---------- */
.login-wrap{min-height:calc(100vh - 210px);display:grid;place-items:center;padding:28px 0}
.login-card{position:relative;width:100%;max-width:440px;overflow:hidden;padding:clamp(22px,4vw,36px);
  border:1px solid var(--line);border-radius:22px;
  background:linear-gradient(180deg,var(--surface-2),var(--surface));box-shadow:var(--shadow)}
.login-card::before{content:"";position:absolute;inset:0 0 auto;height:3px;
  background:linear-gradient(90deg,var(--teal),var(--sky))}
.login-mark{display:grid;place-items:center;width:58px;height:58px;margin-bottom:16px;
  border:1px solid rgba(45,212,191,.4);border-radius:16px;font-size:27px;
  background:linear-gradient(135deg,rgba(45,212,191,.20),rgba(56,189,248,.16))}
.login-title{display:block;margin:0;font-size:24px;letter-spacing:-.02em;text-transform:none;
  color:#f2f8ff}
.login-title::before{display:none}
.login-sub{margin:6px 0 20px;color:var(--mute);font-size:13.5px}
.login-form{display:grid;gap:9px}
.login-form label{font-size:11px;letter-spacing:.10em;text-transform:uppercase;
  color:var(--dim);font-weight:700}
.login-form input{width:100%;padding:12px 14px;font-size:15px}
.login-form button{width:100%;margin-top:4px;padding:12px 16px}
.login-hint{margin:18px 0 0;color:var(--mute);font-size:12px;line-height:1.6}
.login-card .flash{margin-bottom:14px}

/* ---------- Footer ---------- */
.foot{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;max-width:1240px;
  margin:8px auto 0;padding:18px clamp(18px,3.5vw,34px) 30px;border-top:1px solid var(--line-soft);
  color:var(--mute);font-size:12px}

/* ---------- Responsif ---------- */
@media(max-width:900px){
  header{gap:12px}
  nav{width:100%;margin-left:0;flex-wrap:nowrap;overflow-x:auto;padding-bottom:4px;
    scrollbar-width:none}
  nav::-webkit-scrollbar{display:none}
  nav a{flex:0 0 auto}
  .page-head{align-items:flex-start}
}
@media(max-width:640px){
  body{font-size:14.5px}
  main{padding:16px 14px 24px}
  .brand-mark{width:36px;height:36px;font-size:18px}
  header h1{font-size:14.5px}
  .grid{grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px}
  .kpi{padding:14px}
  .kpi b,.kpi-value{font-size:21px}
  .card,.emp{padding:15px;border-radius:14px}
  table{min-width:480px}
  .clamp{max-width:170px}
  .form-grid,.form-grid-3,.emp-form,.shop-form{grid-template-columns:1fr}
  .form-action button{width:100%}
  .page-meta{width:100%;justify-content:center}
  .foot{padding:14px}
  .login-wrap{min-height:calc(100vh - 190px);padding:14px 0}
}
@media(prefers-reduced-motion:reduce){
  *{transition:none!important;animation:none!important;scroll-behavior:auto!important}
}
"""


_AKTIF = ""


def _layout(judul: str, isi: str) -> str:
    """Kerangka halaman: header + sub-menu dashboard (rapi di HP)."""
    def tautan(jalur: str, teks: str, kunci: str, aktif: str) -> str:
        kelas = ' class="on"' if kunci == aktif else ""
        return f'<a{kelas} href="{_U(jalur)}">{teks}</a>'

    aktif = _AKTIF.split(" ")[0].lower()
    navigasi = "".join([
        tautan("/dashboard", "🏠 Ringkasan", "dashboard", aktif),
        tautan("/dashboard/karyawan", "👥 Karyawan", "karyawan", aktif),
        tautan("/dashboard/kasbon", "💸 Kasbon", "kasbon", aktif),
        tautan("/dashboard/lembur", "🌙 Lembur", "lembur", aktif),
        tautan("/dashboard/toko", "🔗 Toko", "toko", aktif),
        tautan("/dashboard/aturan", "⚙️ Aturan", "aturan", aktif),
    ])
    menu = "" if aktif == "masuk" else (
        f'<nav aria-label="Navigasi utama">{navigasi}'
        f'<a class="nav-exit" href="{_U("/dashboard/keluar")}">🚪 Keluar</a></nav>'
    )
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0b1424">
<title>{html.escape(judul)} - Absensi</title><style>{CSS}</style></head><body>
<header><div class="brand"><span class="brand-mark">🗂️</span>
<div class="brand-text"><h1>Absensi Samudra</h1><p>Panel operasional</p></div></div>
{menu}</header>
<main>{isi}</main>
<footer class="foot"><span>Absensi Samudra</span><span>Dashboard internal · data real-time</span></footer>
</body></html>"""


def halaman_login(galat: str = "") -> str:
    global _AKTIF
    _AKTIF = "masuk"
    pesan = (
        f'<div class="flash err" role="alert">{html.escape(galat)}</div>' if galat else ""
    )
    return _layout(
        "Masuk",
        f"""<div class="login-wrap">
        <section class="login-card" aria-labelledby="judul-masuk">
          <div class="login-mark">🗂️</div>
          <p class="eyebrow">Akses terbatas</p>
          <h2 class="login-title" id="judul-masuk">Masuk Dashboard</h2>
          <p class="login-sub">Gunakan token admin untuk membuka panel absensi.</p>
          {pesan}
          <form method="post" action="{_U('/dashboard/masuk')}" class="login-form">
            <label for="token-admin">Token admin</label>
            <input id="token-admin" type="password" name="token"
              placeholder="Masukkan token admin" autocomplete="current-password" required autofocus>
            <button type="submit">Masuk ke dashboard</button>
          </form>
          <p class="login-hint">Token tersimpan di berkas <code>.env</code> pada variabel
          <code>ADMIN_TOKEN</code> di server absensi.</p>
        </section>
        </div>""",
    )


def dashboard_ringkasan(request: Request) -> HTMLResponse:
    global _AKTIF
    _AKTIF = "dashboard"
    if not _cek_sesi(request):
        return RedirectResponse(_U("/dashboard/masuk"), status_code=303)

    hari = db.now_wib().strftime("%Y-%m-%d")
    with db.get_conn() as c:
        hadir = c.execute("SELECT COUNT(*) n FROM attendances WHERE work_date=?", (hari,)).fetchone()["n"]
        karyawan = c.execute("SELECT COUNT(*) n FROM employees WHERE is_active=1").fetchone()["n"]
        bonus = c.execute("SELECT COALESCE(SUM(bonus_balance),0) s FROM employees").fetchone()["s"]
        pending = c.execute(
            "SELECT COUNT(*) n FROM payrolls WHERE accept_status IN ('pending','draft')"
        ).fetchone()["n"]
        absen = c.execute(
            """SELECT a.check_in_time, a.mac_address_used, e.full_name FROM attendances a
               JOIN employees e ON e.emp_id=a.emp_id WHERE a.work_date=?
               ORDER BY a.check_in_time""", (hari,)).fetchall()
        antre = c.execute(
            """SELECT e.full_name, p.total_bonus, p.accept_status, p.period_label
               FROM payrolls p JOIN employees e ON e.emp_id=p.emp_id
               WHERE p.accept_status IN ('pending','draft')"""
        ).fetchall()
        pesan_wa = db.riwayat_pesan_wa(5)
        daftar_emp = c.execute(
            "SELECT emp_id, full_name FROM employees "
            "WHERE is_active = 1 AND role <> 'admin' ORDER BY full_name").fetchall()
    kas = db.ringkasan_kasbon()

    # Status per karyawan: Hadir / Libur / Belum absen
    hadir_map = {r["full_name"]: r for r in absen}
    # Libur bisa tercatat di dua tempat: libur_channel (diumumkan bot saat
    # karyawan menekan Libur) dan leaves (input manual/admin). Baca keduanya.
    libur_map = {}
    for r in db.libur_hari(hari):
        libur_map[r["emp_id"]] = {"emp_id": r["emp_id"], "sumber": "leaves"}
    ch = db.get_channel_libur()
    if ch and str(ch.get("leave_date") or "")[:10] == hari:
        libur_map.setdefault(ch["emp_id"], {"emp_id": ch["emp_id"],
                                            "sumber": "channel"})
    libur_rows = list(libur_map.values())
    baris_status = []
    for e in daftar_emp:
        if e["emp_id"] in libur_map:
            baris_status.append(
                f"<tr><td><div class='cell-name'>{html.escape(e['full_name'])}</div></td>"
                f"<td class='num muted'>—</td>"
                f"<td><span class='pill neutral'>Libur</span></td></tr>")
        elif e["full_name"] in hadir_map:
            r = hadir_map[e["full_name"]]
            baris_status.append(
                f"<tr><td><div class='cell-name'>{html.escape(e['full_name'])}</div></td>"
                f"<td class='num'>{r['check_in_time'][:5]}</td>"
                f"<td><span class='pill ok'>Hadir</span></td></tr>")
        else:
            baris_status.append(
                f"<tr><td><div class='cell-name'>{html.escape(e['full_name'])}</div></td>"
                f"<td class='num muted'>—</td>"
                f"<td><span class='pill wait'>Belum absen</span></td></tr>")

    baris = "".join(
        f"<tr><td><div class='cell-name'>{html.escape(r['full_name'])}</div></td>"
        f"<td class='num'>{r['check_in_time'][:5]}</td>"
        f"<td><span class='mono muted'>{html.escape(r['mac_address_used'] or '—')}</span></td></tr>"
        for r in absen
    ) or "<tr><td colspan='3' class='empty'>Belum ada absen hari ini</td></tr>"

    baris_gaji = "".join(
        f"<tr><td><div class='cell-name'>{html.escape(r['full_name'])}</div></td>"
        f"<td class='num strong'>{_rp(r['total_bonus'])}</td>"
        f"<td><span class='pill wait'>Menunggu</span></td></tr>" for r in antre) \
        or "<tr><td colspan='3' class='empty'>Tidak ada gaji menunggu</td></tr>"

    baris_wa = "".join(
        f"<tr><td><div class='cell-name'>{html.escape(r['sender_name'] or '—')}</div></td>"
        f"<td class='clamp'>{html.escape(r['message'][:40])}</td>"
        f"<td class='nowrap muted'>{r['leave_date'] or '—'}</td>"
        f"<td><span class='pill neutral'>{html.escape(str(r['status']))}</span></td></tr>"
        for r in pesan_wa) \
        or "<tr><td colspan='4' class='empty'>Belum ada pesan</td></tr>"

    isi = f"""
    <div class="page-head">
      <div>
        <p class="eyebrow">Operasional</p>
        <h2 class="page-title">Ringkasan</h2>
        <p class="page-sub">Pantau kehadiran, bonus, dan kasbon dalam satu layar.</p>
      </div>
      <div class="page-meta">📅 {hari}</div>
    </div>
    <div class="grid">
      <div class="kpi">
        <div class="kpi-top"><span class="kpi-icon">✅</span>
        <span class="kpi-label">Hadir hari ini</span></div>
        <b class="kpi-value">{hadir}/{karyawan}</b>
        <span class="kpi-note">dari {karyawan} karyawan aktif</span>
      </div>
      <div class="kpi violet">
        <div class="kpi-top"><span class="kpi-icon">🌴</span>
        <span class="kpi-label">Libur hari ini</span></div>
        <b class="kpi-value">{len(libur_rows)}</b>
        <span class="kpi-note">karyawan tercatat libur</span>
      </div>
      <div class="kpi sky">
        <div class="kpi-top"><span class="kpi-icon">💰</span>
        <span class="kpi-label">Total saldo bonus</span></div>
        <b class="kpi-value">{_rp(bonus)}</b>
        <span class="kpi-note">akumulasi saldo bonus</span>
      </div>
      <div class="kpi amber">
        <div class="kpi-top"><span class="kpi-icon">🧾</span>
        <span class="kpi-label">Gaji menunggu persetujuan</span></div>
        <b class="kpi-value">{pending}</b>
        <span class="kpi-note">perlu ditinjau admin</span>
      </div>
      <div class="kpi rose">
        <div class="kpi-top"><span class="kpi-icon">💸</span>
        <span class="kpi-label">Kasbon aktif</span></div>
        <b class="kpi-value">{_rp(kas['aktif_total'])}</b>
        <span class="kpi-note">total pinjaman berjalan</span>
      </div>
    </div>
    <h2>Status karyawan hari ini</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Nama</th><th>Masuk</th><th>Status</th></tr></thead>
      <tbody>{''.join(baris_status) or "<tr><td colspan='3' class='empty'>Tidak ada karyawan aktif</td></tr>"}</tbody>
    </table></div>
    <h2>Pintu cepat</h2>
    <div class="pintu">
      <a href="{_U('/panel/')}"><span class="pintu-icon">🧰</span>
        <span class="pintu-body"><strong>Panel Admin</strong>
        <small>Berkas, Database, Menu Bot, Log, Backup, Diagnosa</small></span></a>
      <a href="{_U('/dashboard/karyawan')}"><span class="pintu-icon">👥</span>
        <span class="pintu-body"><strong>Karyawan</strong>
        <small>Peran, gaji pokok, saldo bonus, HP terdaftar</small></span></a>
      <a href="{_U('/dashboard/kasbon')}"><span class="pintu-icon">💸</span>
        <span class="pintu-body"><strong>Kasbon</strong>
        <small>Menunggu, disetujui, lunas</small></span></a>
      <a href="{_U('/dashboard/aturan')}"><span class="pintu-icon">⚙️</span>
        <span class="pintu-body"><strong>Aturan Bonus</strong>
        <small>Cutoff, nominal, jendela waktu</small></span></a>
    </div>
    <h2>Absensi hari ini</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Nama</th><th>Masuk</th><th>Verifikasi</th></tr></thead>
      <tbody>{baris}</tbody>
    </table></div>
    <h2>Gaji menunggu persetujuan</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Nama</th><th>Bonus</th><th>Status</th></tr></thead>
      <tbody>{baris_gaji}</tbody>
    </table></div>
    <h2>Pesan WhatsApp libur (5 terakhir)</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Pengirim</th><th>Pesan</th><th>Tanggal</th><th>Status</th></tr></thead>
      <tbody>{baris_wa}</tbody>
    </table></div>
    """
    return HTMLResponse(_layout("Ringkasan", isi))


def _flash(request: Request) -> str:
    ok = request.query_params.get("ok") or ""
    err = request.query_params.get("err") or ""
    out = ""
    if ok:
        out += f"<div class='flash ok' role='status'>{html.escape(ok)}</div>"
    if err:
        out += f"<div class='flash err' role='alert'>{html.escape(err)}</div>"
    return out


def dashboard_karyawan(request: Request) -> HTMLResponse:
    global _AKTIF
    _AKTIF = "karyawan"
    if not _cek_sesi(request):
        return RedirectResponse(_U("/dashboard/masuk"), status_code=303)
    emps = db.list_employees(include_inactive=True)
    kartu = ""
    for e in emps:
        eid = html.escape(e["emp_id"])
        tipe = (e["salary_type"] or "bulanan")
        kartu += f"""
    <section class="emp">
      <div class="emp-head">
        <div class="emp-title">
          <span class="emp-id">{eid}</span>
          <b class="emp-name">{html.escape(e['full_name'])}</b>
          <span class="pill {'ok' if e['is_active'] else 'wait'}">{'Aktif' if e['is_active'] else 'Nonaktif'}</span>
          <span class="pill neutral">{html.escape(str(e['role']))}</span>
        </div>
        <div class="emp-meta">
          <span class="meta-chip">💰 Bonus <b>{_rp(e['bonus_balance'])}</b></span>
          <span class="meta-chip">✈️ Telegram <b>{e['telegram_id'] or 'belum terhubung'}</b></span>
        </div>
      </div>
      <div class="emp-block">
        <p class="block-title">Atur saldo bonus</p>
        <form method="post" action="/dashboard/karyawan/bonus" class="emp-form">
          <input type="hidden" name="emp_id" value="{eid}">
          <label>Mode<select name="mode">
            <option value="tambah">Tambah</option>
            <option value="kurang">Kurangi</option>
            <option value="set">Set saldo</option>
          </select></label>
          <label>Nominal<input name="nominal" placeholder="mis. 25000" inputmode="numeric" size="10" required></label>
          <label>Keterangan<input name="keterangan" placeholder="opsional" size="18"></label>
          <div class="form-action"><button class="ghost" type="submit">Simpan bonus</button></div>
        </form>
      </div>
      <div class="emp-block">
        <p class="block-title">Data karyawan</p>
        <form method="post" action="/dashboard/karyawan/simpan" class="emp-form">
          <input type="hidden" name="emp_id_lama" value="{eid}">
          <label>ID karyawan<input name="emp_id" value="{eid}" required maxlength="20"></label>
          <label>Nama<input name="nama" value="{html.escape(e['full_name'])}" required></label>
          <label>Peran<select name="peran">
            <option value="karyawan"{' selected' if e['role'] == 'karyawan' else ''}>karyawan</option>
            <option value="admin"{' selected' if e['role'] == 'admin' else ''}>admin</option>
          </select></label>
          <label>Telegram ID<input name="telegram" value="{e['telegram_id'] or ''}" placeholder="kosong = belum" inputmode="numeric"></label>
          <label>Tipe gaji<select name="tipe">
            <option value="bulanan"{' selected' if tipe == 'bulanan' else ''}>bulanan</option>
            <option value="mingguan"{' selected' if tipe == 'mingguan' else ''}>mingguan</option>
          </select></label>
          <label>Jadwal<input name="jadwal" value="{html.escape(str(e['salary_schedule'] or '1'))}" size="4"></label>
          <label>Gaji pokok<input name="gaji" value="{int(e['base_salary'] or 0)}" inputmode="numeric"></label>
          <label>Status<select name="aktif">
            <option value="1"{' selected' if e['is_active'] else ''}>aktif</option>
            <option value="0"{' selected' if not e['is_active'] else ''}>nonaktif</option>
          </select></label>
          <div class="form-action"><button type="submit">💾 Simpan</button></div>
        </form>
      </div>
    </section>"""
    if not emps:
        kartu = "<div class='card'><p class='hint' style='margin:0'>Belum ada karyawan.</p></div>"
    isi = f"""
    {_flash(request)}
    <div class="page-head">
      <div>
        <p class="eyebrow">Data master</p>
        <h2 class="page-title">Karyawan</h2>
        <p class="page-sub">Kelola identitas, peran, gaji pokok, dan saldo bonus karyawan.</p>
      </div>
      <div class="page-meta">👥 {len(emps)} karyawan</div>
    </div>
    <h2>Tambah karyawan (ID manual)</h2>
    <div class="card">
      <form method="post" action="/dashboard/karyawan/tambah" class="form-grid">
        <label>ID karyawan<input name="emp_id" placeholder="ID, mis. RARA" maxlength="20" required></label>
        <label>Nama<input name="nama" placeholder="Nama karyawan" required></label>
        <label>Peran<select name="peran">
          <option value="karyawan">karyawan</option><option value="admin">admin</option>
        </select></label>
        <label>Tipe gaji<select name="tipe">
          <option value="bulanan">bulanan</option><option value="mingguan">mingguan</option>
        </select></label>
        <label>Jadwal<input name="jadwal" placeholder="1" value="1"></label>
        <label>Gaji pokok<input name="gaji" placeholder="0" value="0"></label>
        <label>Telegram ID<input name="telegram" placeholder="Telegram ID (opsional)"></label>
        <div class="form-action"><button type="submit">Tambah karyawan</button></div>
      </form>
      <div class="hint">ID diisi manual dan mudah diingat (huruf/angka, 2–20 karakter, mis. <b>RARA</b>,
      <b>KASIR1</b>, <b>TULUS</b>). ID ini yang mengikat absen, gaji, bonus, dan akun Telegram.</div>
    </div>
    <h2>Daftar karyawan <span class="count-badge">{len(emps)}</span></h2>
    {kartu}
    <p class="hint">Ubah kolom mana pun lalu tekan <b>💾 Simpan</b> — termasuk mengganti ID
    (riwayat absen/gaji/bonus ikut pindah). Gaji hanya tampil di dashboard admin.</p>
    """
    return HTMLResponse(_layout("Karyawan", isi))


def dashboard_toko(request: Request) -> HTMLResponse:
    global _AKTIF
    _AKTIF = "toko"
    if not _cek_sesi(request):
        return RedirectResponse(_U("/dashboard/masuk"), status_code=303)
    shops = db.list_shops(aktif_saja=False)
    baris = "".join(
        f"""<tr>
          <td><span class="emp-id">{html.escape(s['shop_code'])}</span></td>
          <td>
            <form method="post" action="/dashboard/toko/simpan" class="shop-form">
              <input type="hidden" name="kode" value="{html.escape(s['shop_code'])}">
              <label>Nama toko<input name="nama" value="{html.escape(s['shop_name'])}"></label>
              <label>URL absen<input name="url" value="{html.escape(s['agent_url'])}" placeholder="http://192.168.x.x:8000"></label>
              <label>Penanda IP<input name="ip" value="{html.escape(s['ip_ranges'] or '')}" placeholder="192.168.5.0/24,..."></label>
              <div class="form-action"><button type="submit">Simpan</button></div>
            </form>
          </td>
        </tr>""" for s in shops) or \
        "<tr><td colspan='2' class='empty'>Belum ada lokasi absen.</td></tr>"
    isi = f"""
    <div class="page-head">
      <div>
        <p class="eyebrow">Konfigurasi</p>
        <h2 class="page-title">Toko &amp; Lokasi Absen</h2>
        <p class="page-sub">Atur nama toko, alamat agent absen, dan penanda jaringan IP.</p>
      </div>
      <div class="page-meta">🔗 {len(shops)} lokasi</div>
    </div>
    <h2>Tambah lokasi</h2>
    <div class="card">
      <form method="post" action="/dashboard/toko/simpan" class="form-grid">
        <label>Kode toko<input name="kode" placeholder="TOKO3" required></label>
        <label>Nama toko<input name="nama" placeholder="Nama toko" required></label>
        <label>URL absen<input name="url" placeholder="http://192.168.x.x:8000" required></label>
        <label>Penanda IP<input name="ip" placeholder="192.168.x.0/24"></label>
        <div class="form-action"><button type="submit">Tambah lokasi</button></div>
      </form>
      <div class="hint">Penanda IP boleh dikosongkan jika lokasi tidak dibatasi jaringan tertentu.</div>
    </div>
    <h2>Lokasi absen (tidak bisa dihapus, hanya diubah)</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Kode</th><th>Nama / URL absen / penanda IP</th></tr></thead>
      <tbody>{baris}</tbody>
    </table></div>
    """
    return HTMLResponse(_layout("Toko", isi))


def dashboard_lembur(request: Request) -> HTMLResponse:
    global _AKTIF
    _AKTIF = "lembur"
    """Akuntansi lembur: saldo belum dibayar + riwayat per orang."""
    if not _cek_sesi(request):
        return RedirectResponse(_U("/dashboard/masuk"), status_code=303)

    hari = db.now_wib().strftime("%Y-%m-%d")
    bulan = hari[:7]
    rules = db.get_lembur_rules()
    saldo = db.ringkasan_saldo_lembur()
    rincian = db.rincian_saldo_lembur()
    hari_ini = db.lembur_hari(hari)
    bulan_ini = db.lembur_bulan(bulan)

    lbl = {"BELUM": "belum diputuskan", "TUNAI": "tunai", "SALDO": "saldo lembur"}
    baris_saldo = "".join(
        f"<tr><td><div class='cell-name'>{html.escape(r['full_name'] or r['emp_id'])}</div></td>"
        f"<td><span class='mono muted'>{html.escape(r['emp_id'])}</span></td>"
        f"<td class='num'>{r['hari']} hari</td>"
        f"<td class='num strong'>{_rp(r['total'])}</td></tr>"
        for r in rincian) or "<tr><td colspan='4' class='empty'>Belum ada saldo lembur</td></tr>"

    baris_hari = "".join(
        f"<tr><td><div class='cell-name'>{html.escape(r['full_name'] or r['emp_id'])}</div></td>"
        f"<td class='num strong'>{_rp(r['nominal'])}</td>"
        f"<td><span class='pill neutral'>{html.escape(lbl.get(r['dibayar'], r['dibayar']))}</span></td></tr>"
        for r in hari_ini) or "<tr><td colspan='3' class='empty'>Belum ada lembur hari ini</td></tr>"

    baris_bulan = "".join(
        f"<tr><td class='nowrap muted'>{html.escape(r['lembur_date'])}</td>"
        f"<td><div class='cell-name'>{html.escape(r['full_name'] or r['emp_id'])}</div></td>"
        f"<td class='num strong'>{_rp(r['nominal'])}</td>"
        f"<td><span class='pill neutral'>{html.escape(lbl.get(r['dibayar'], r['dibayar']))}</span></td></tr>"
        for r in bulan_ini) or "<tr><td colspan='4' class='empty'>Belum ada lembur bulan ini</td></tr>"

    total_bulan = sum(int(r["nominal"] or 0) for r in bulan_ini)
    tunai_bulan = sum(int(r["nominal"] or 0) for r in bulan_ini if r["dibayar"] == "TUNAI")
    isi = f"""
    <div class="page-head">
      <div>
        <p class="eyebrow">Penggajian</p>
        <h2 class="page-title">Lembur</h2>
        <p class="page-sub">Pantau saldo lembur yang belum dibayar dan riwayat bulan berjalan.</p>
      </div>
      <div class="page-meta">🌙 Periode {bulan}</div>
    </div>
    <div class="grid">
      <div class="kpi">
        <div class="kpi-top"><span class="kpi-icon">💤</span>
        <span class="kpi-label">Saldo lembur belum dibayar</span></div>
        <b class="kpi-value">{_rp(saldo['total'])}</b>
        <span class="kpi-note">kewajiban lembur berjalan</span>
      </div>
      <div class="kpi sky">
        <div class="kpi-top"><span class="kpi-icon">👥</span>
        <span class="kpi-label">Karyawan bersaldo</span></div>
        <b class="kpi-value">{saldo['orang']}</b>
        <span class="kpi-note">orang memiliki saldo</span>
      </div>
      <div class="kpi violet">
        <div class="kpi-top"><span class="kpi-icon">📌</span>
        <span class="kpi-label">Lembur hari ini</span></div>
        <b class="kpi-value">{len(hari_ini)}</b>
        <span class="kpi-note">orang tercatat lembur</span>
      </div>
      <div class="kpi amber">
        <div class="kpi-top"><span class="kpi-icon">📈</span>
        <span class="kpi-label">Total lembur bulan ini</span></div>
        <b class="kpi-value">{_rp(total_bulan)}</b>
        <span class="kpi-note">tunai {_rp(tunai_bulan)}</span>
      </div>
    </div>
    <div class="card">
      <p class="block-title">Ketentuan lembur</p>
      <div class="note-grid">
        <div><span>Nominal per hari</span><b>{_rp(rules.get('nominal') or 0)}</b></div>
        <div><span>Batas libur → lembur</span><b>{(rules.get('batas_ganti') or '10:00:00')[:5]} WIB</b></div>
        <div><span>Pertanyaan pembayaran</span><b>{(rules.get('jam_tanya') or '21:00:00')[:5]} WIB</b></div>
      </div>
      <p class="hint">Nominal dihitung per hari lembur, bukan per jam. Saldo lembur otomatis
      dibayar saat gaji diserahkan.</p>
    </div>
    <h2>Saldo lembur per karyawan (belum dibayar)</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Nama</th><th>ID</th><th>Hari</th><th>Saldo</th></tr></thead>
      <tbody>{baris_saldo}</tbody>
    </table></div>
    <h2>Lembur hari ini</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Nama</th><th>Nominal</th><th>Status bayar</th></tr></thead>
      <tbody>{baris_hari}</tbody>
    </table></div>
    <h2>Riwayat bulan ini <span class="count-badge">{len(bulan_ini)} hari</span></h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Tanggal</th><th>Nama</th><th>Nominal</th><th>Status</th></tr></thead>
      <tbody>{baris_bulan}</tbody>
    </table></div>
    """
    return HTMLResponse(_layout("Lembur", isi))


def dashboard_kasbon(request: Request) -> HTMLResponse:
    global _AKTIF
    _AKTIF = "kasbon"
    if not _cek_sesi(request):
        return RedirectResponse(_U("/dashboard/masuk"), status_code=303)
    emps = db.list_employees(include_inactive=False)
    r = db.ringkasan_kasbon()
    riwayat = db.riwayat_kasbon_semua(50)

    opsi = "".join(
        f"<option value=\"{html.escape(e['emp_id'])}\">"
        f"{html.escape(e['emp_id'])} • {html.escape(e['full_name'])}"
        f" ({_rp(db.total_kasbon_aktif(e['emp_id']))})</option>"
        for e in emps
    ) or "<option value=\"\">Belum ada karyawan aktif</option>"

    label_status = {"approved": ("aktif", "ok"), "pending": ("menunggu", "wait"),
                    "settled": ("lunas", "ok"), "rejected": ("ditolak", "bad")}
    baris = ""
    for x in riwayat:
        lbl, cls = label_status.get(x["status"], (x["status"], "wait"))
        hapus = ""
        if x["status"] in ("approved", "pending"):
            kid = x["id"]
            hapus = (
                f"<details class=\"row-actions\"><summary>Ubah</summary>"
                f"<form method=\"post\" action=\"/dashboard/kasbon/ubah\" class=\"row-edit\">"
                f"<input type=\"hidden\" name=\"id\" value=\"{kid}\">"
                f"<input name=\"nominal\" value=\"{x['amount']}\" inputmode=\"numeric\" "
                f"size=\"10\" required title=\"Nominal\" aria-label=\"Nominal kasbon\">"
                f"<input name=\"keterangan\" placeholder=\"Keterangan (boleh kosong)\" "
                f"value=\"{html.escape(x['reason'] or '')}\" size=\"18\" aria-label=\"Keterangan kasbon\">"
                f"<button class=\"ghost\" type=\"submit\">Simpan</button></form></details>"
                f"<form method=\"post\" action=\"/dashboard/kasbon/hapus\" class=\"row-delete\" "
                f"onsubmit=\"return confirm('Hapus kasbon {_rp(x['amount'])} ini?')\">"
                f"<input type=\"hidden\" name=\"id\" value=\"{kid}\">"
                f"<button class=\"danger\" type=\"submit\">Hapus</button></form>")
        baris += (
            f"<tr><td class=\"nowrap muted\">{(x['created_at'] or '')[:16].replace('T', ' ')}</td>"
            f"<td><div class=\"cell-name\">{html.escape(x['full_name'] or x['emp_id'])}</div>"
            f"<div class=\"cell-sub mono\">{html.escape(x['emp_id'])}</div></td>"
            f"<td class=\"num strong\">{_rp(x['amount'])}</td>"
            f"<td class=\"clamp\">{html.escape(x['reason'] or '—')}</td>"
            f"<td><span class=\"pill {cls}\">{lbl}</span></td>"
            f"<td><div class=\"actions\">{hapus}</div></td></tr>"
        )
    if not baris:
        baris = "<tr><td colspan='6' class='empty'>Belum ada kasbon tercatat.</td></tr>"

    isi = f"""
    {_flash(request)}
    <div class="page-head">
      <div>
        <p class="eyebrow">Keuangan</p>
        <h2 class="page-title">Kasbon</h2>
        <p class="page-sub">Catat pinjaman karyawan dan pantau status pelunasannya.</p>
      </div>
      <div class="page-meta">💸 {r['aktif_jumlah']} transaksi aktif</div>
    </div>
    <div class="grid">
      <div class="kpi rose">
        <div class="kpi-top"><span class="kpi-icon">💸</span>
        <span class="kpi-label">Kasbon aktif</span></div>
        <b class="kpi-value">{_rp(r['aktif_total'])}</b>
        <span class="kpi-note">total pinjaman berjalan</span>
      </div>
      <div class="kpi amber">
        <div class="kpi-top"><span class="kpi-icon">👥</span>
        <span class="kpi-label">Karyawan berutang</span></div>
        <b class="kpi-value">{r['orang_berutang']}</b>
        <span class="kpi-note">orang memiliki kasbon</span>
      </div>
      <div class="kpi sky">
        <div class="kpi-top"><span class="kpi-icon">🧾</span>
        <span class="kpi-label">Transaksi aktif</span></div>
        <b class="kpi-value">{r['aktif_jumlah']}</b>
        <span class="kpi-note">belum dilunasi</span>
      </div>
      <div class="kpi">
        <div class="kpi-top"><span class="kpi-icon">✅</span>
        <span class="kpi-label">Sudah dilunasi</span></div>
        <b class="kpi-value">{_rp(r['lunas_total'])}</b>
        <span class="kpi-note">akumulasi pelunasan</span>
      </div>
    </div>
    <h2>Input kasbon</h2>
    <div class="card">
      <form method="post" action="/dashboard/kasbon/tambah" class="form-grid form-grid-3">
        <label>Karyawan<select name="emp_id" required>{opsi}</select></label>
        <label>Nominal<input name="nominal" placeholder="Nominal, mis. 100000" inputmode="numeric" required></label>
        <label>Keterangan<input name="keterangan" placeholder="Keterangan (boleh kosong)"></label>
        <div class="form-action"><button type="submit">💸 Simpan Kasbon</button></div>
      </form>
      <div class="hint">Nominal angka saja (titik/koma diabaikan). Keterangan boleh dikosongkan.
      Kasbon langsung <b>disetujui</b> dan dipotong saat gaji diserahkan.</div>
    </div>
    <h2>Riwayat kasbon <span class="count-badge">50 terbaru</span></h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Tanggal</th><th>Karyawan</th><th>Nominal</th><th>Keterangan</th>
        <th>Status</th><th>Aksi</th></tr></thead>
      <tbody>{baris}</tbody>
    </table></div>
    <p class="hint">Tombol <b>Ubah</b> / <b>Hapus</b> hanya untuk kasbon yang belum dilunasi lewat gaji.
    Nominal diisi angka saja; keterangan boleh dikosongkan.</p>
    """
    return HTMLResponse(_layout("Kasbon", isi))


def dashboard_aturan(request: Request) -> HTMLResponse:
    global _AKTIF
    _AKTIF = "aturan"
    if not _cek_sesi(request):
        return RedirectResponse(_U("/dashboard/masuk"), status_code=303)
    r = db.get_bonus_rules()
    isi = f"""
    <div class="page-head">
      <div>
        <p class="eyebrow">Pengaturan</p>
        <h2 class="page-title">Aturan Bonus</h2>
        <p class="page-sub">Atur batas waktu bonus dan parameter jendela absen.</p>
      </div>
      <div class="page-meta">⚙️ Konfigurasi global</div>
    </div>
    <h2>Parameter bonus</h2>
    <div class="card">
      <form method="post" action="/dashboard/aturan/simpan" class="form-grid form-grid-3">
        <label>Batas bonus<input name="cutoff" value="{r['cutoff_time']}"></label>
        <label>Bonus hadir<input name="early" value="{r['early_bonus']}"></label>
        <label>Bonus pertama<input name="first" value="{r['first_bonus']}"></label>
        <div class="form-action"><button type="submit">Simpan aturan</button></div>
      </form>
      <div class="hint">Batas bonus memakai format jam <code>HH:MM</code>. Nominal bonus diisi angka.</div>
    </div>
    <h2>Jendela absen</h2>
    <div class="card">
      <div class="note-grid">
        <div><span>Senin–Sabtu</span><b>{r['window_start_wd']}–{r['window_end_wd']}</b></div>
        <div><span>Minggu</span><b>{r['window_start_sun']}–{r['window_end_sun']}</b></div>
      </div>
    </div>
    """
    return HTMLResponse(_layout("Aturan", isi))


def reroute(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def buat_sesi() -> str:
    tok = secrets.token_urlsafe(24)
    SESI[tok] = datetime.now().timestamp() + 8 * 3600
    return tok


def cocok_token(masukan: str) -> bool:
    asli = _token_admin()
    if not asli or not masukan:
        return False
    return hashlib.sha256(asli.encode()).digest() == hashlib.sha256(masukan.encode()).digest()