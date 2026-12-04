"""Dashboard web absensi: pantau + edit data dari browser.

Login: sandi dashboard (ADMIN_PASS di .env) + sesi cookie.
Akses: http://192.168.5.2:8000/dashboard  atau  http://100.64.43.50:8000/dashboard
"""
import hashlib
import html
import os
import re
import secrets
from datetime import datetime
from typing import Optional

from urllib.parse import quote

from fastapi import Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

import database as db

P = ""            # prefix alamat: "" (standalone) atau "/panel" (sub-menu 8000)
COOKIE = "absensi_sesi"
SESI: dict[str, int] = {}   # token sesi -> waktu kedaluwarsa (epoch)


def _token_admin() -> str:
    return os.getenv("ADMIN_PASS") or os.getenv("ADMIN_TOKEN") or ""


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
nav a.nav-back{display:none;color:#5eead4;border-color:rgba(45,212,191,.35);
  background:rgba(45,212,191,.09);font-weight:700}
nav a.nav-back:hover{background:rgba(45,212,191,.18);color:#99f6e4}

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
table{width:100%;min-width:0;border-collapse:collapse;font-size:13.5px}
thead th{position:sticky;top:0;padding:12px 14px;background:var(--surface-3);
  border-bottom:1px solid var(--line);color:var(--dim);font-size:11px;line-height:1.3;
  letter-spacing:.06em;text-transform:uppercase;font-weight:700;text-align:left;white-space:nowrap}
tbody td{padding:11px 14px;border-bottom:1px solid var(--line-soft);vertical-align:middle;word-break:break-word}
tbody tr:nth-child(even){background:rgba(255,255,255,.015)}
tbody tr:hover{background:var(--surface-2)}
tbody tr:last-child td{border-bottom:0}
td.empty{ padding:24px 16px;color:var(--mute);text-align:center;font-style:italic}

.table-wrap{position:relative}
.geser-petunjuk{display:none}
@media(max-width:560px){
  table{min-width:0;font-size:12.5px}
  thead th{padding:9px 8px;font-size:10px}
  tbody td{padding:9px 8px}
  .table-wrap{border-radius:12px;overflow-x:auto;-webkit-overflow-scrolling:touch}
  .table-wrap::after{content:"";display:block}
  .geser-petunjuk{display:block;font-size:11.5px;color:var(--mute);
    padding:6px 2px 0;letter-spacing:.02em}
}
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

/* ---------- Status chip & kartu ramah awam ---------- */
.chip{display:inline-flex;align-items:center;gap:9px;padding:9px 13px;border-radius:12px;
  border:1px solid var(--line);background:var(--surface-2);color:var(--dim);
  font-size:12.5px;line-height:1.4;font-weight:700}
.chip .chip-ikon{font-size:16px;line-height:1}
.chip.ok{border-color:rgba(52,211,153,.35);background:rgba(52,211,153,.10);color:#bbf7d0}
.chip.warn{border-color:rgba(251,191,36,.35);background:rgba(251,191,36,.10);color:#fde68a}
.chip.bad{border-color:rgba(251,113,133,.35);background:rgba(251,113,133,.10);color:#fecdd3}
.bantu{display:block;font-size:11.5px;line-height:1.5;color:var(--mute);font-weight:400;margin-top:2px}
.tombol-utama{display:inline-flex;align-items:center;justify-content:center;gap:7px;
  padding:11px 17px;border:0;border-radius:10px;background:linear-gradient(135deg,var(--teal),var(--sky));
  color:#04222b;font-size:13.5px;line-height:1.2;font-weight:700;text-decoration:none;
  box-shadow:0 10px 24px -14px rgba(45,212,191,.9)}
.tombol-utama:hover{filter:brightness(1.08);text-decoration:none}
.baris-chip{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0 0}
.baris-chip .chip{flex:1 1 170px}
.hari-ini{position:relative;overflow:hidden;padding:clamp(18px,3vw,26px)}
.hari-ini::before{content:"";position:absolute;inset:0 0 auto;height:4px;
  background:linear-gradient(90deg,var(--teal),var(--sky))}
.hari-ini.warn::before{background:linear-gradient(90deg,var(--warn),#fb923c)}
.hari-ini.bad::before{background:linear-gradient(90deg,var(--bad),#f472b6)}
.hari-ini h2{display:block;margin:0;font-size:clamp(18px,2.4vw,23px);letter-spacing:-.01em;
  text-transform:none;color:#f2f8ff}
.hari-ini h2::before{display:none}
.hari-sub{margin:7px 0 0;color:var(--dim);font-size:14px;line-height:1.6}
.hari-sub b{color:#fff}
.tindakan{display:grid;gap:10px;margin-bottom:4px}
.tindakan-baris{display:flex;align-items:center;gap:12px;flex-wrap:wrap;
  padding:12px 14px;border:1px solid var(--line-soft);border-radius:12px;
  background:rgba(255,255,255,.02)}
.tindakan-baris .ikon{font-size:20px;line-height:1;flex:0 0 auto}
.tindakan-teks{flex:1 1 220px;min-width:0;font-size:13.5px;color:var(--text)}
.tindakan-teks b{display:block;font-weight:700}
.tindakan-baris .tombol-utama{padding:8px 12px;font-size:12.5px}
@media(max-width:560px){
  .tindakan-baris .tombol-utama{width:100%}
}
details>summary{cursor:pointer;font-weight:700;padding:10px 0}
.detail-teknis{border:1px solid var(--line-soft);border-radius:14px;background:var(--surface);
  padding:4px 16px 8px;margin-top:22px}
.detail-teknis>summary{font-size:13px;color:var(--dim);list-style:none}
.detail-teknis>summary::-webkit-details-marker{display:none}
.detail-teknis[open]>summary{color:var(--text);border-bottom:1px solid var(--line-soft);
  margin-bottom:10px}
.detail-teknis h2{margin-top:18px}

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
  nav{width:100%;margin-left:0;flex-wrap:wrap;gap:6px;overflow:visible;padding-bottom:2px}
  nav a{flex:0 0 auto}
  nav a.nav-back{display:inline-flex;margin-left:0}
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
  /* tabel TIDAK dipaksa lebar: biar muat di layar HP, tidak terlihat terpotong */
  table{min-width:0}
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
.nav-toggle{display:none;align-items:center;gap:6px;background:var(--surface-2);color:var(--text);
  border:1px solid var(--line);border-radius:999px;padding:8px 13px;font-size:13px;font-weight:700;
  cursor:pointer;font-family:inherit}
.nav-toggle::after{content:"☰"}
@media(max-width:760px){
  /* backdrop-filter membuat header jadi acuan posisi untuk elemen fixed,
     akibatnya drawer menu terkurung di dalam header. Matikan di HP. */
  header{flex-wrap:nowrap;gap:8px;backdrop-filter:none;-webkit-backdrop-filter:none}
  .brand-text p{display:none}
  .brand{flex:1 1 auto}
  .nav-toggle{margin-left:auto;display:inline-flex}
  header[data-buka="0"] > nav{display:none}
  header[data-buka="1"] > nav{display:flex}
  header > nav{position:fixed;top:56px;left:0;right:0;bottom:0;z-index:30;margin:0;
    width:100%;flex-direction:column;flex-wrap:nowrap;justify-content:flex-start;
    align-items:stretch;gap:8px;padding:14px 16px 30px;
    overflow:auto;background:#0e1a2c;border-top:1px solid var(--line)}
  header > nav a{flex:0 0 auto;width:100%;box-sizing:border-box;padding:11px 12px;font-size:14px}
  header > nav a.nav-exit{width:100%;box-sizing:border-box;justify-content:center;
    border-top:1px solid var(--line);padding-top:12px;margin-top:8px}
}
"""


_AKTIF = ""


def _layout(judul: str, isi: str, request: Optional[Request] = None) -> str:
    """Kerangka halaman: header + sub-menu dashboard (rapi di HP)."""
    def tautan(jalur: str, teks: str, kunci: str, aktif: str) -> str:
        cur = ' aria-current="page"' if kunci == aktif else ""
        kelas = ' class="on"' if kunci == aktif else ""
        return f'<a{kelas} href="{_U(jalur)}"{cur}>{teks}</a>'

    # Kunci aktif dihitung dari URL (request.url.path); fallback _AKTIF.
    jalur = (request.url.path if request is not None else "") or _AKTIF
    bagian = [b for b in jalur.split(" ")[0].lower().strip("/").split("/") if b]
    if not bagian:
        aktif = "dashboard"
    elif bagian[0] == "dashboard":
        aktif = "dashboard" if len(bagian) == 1 else bagian[1]
    else:
        aktif = bagian[0]
    if aktif in ("dashboard", "") and _AKTIF.split(" ")[0].lower() in ("aturan", "slip"):
        aktif = _AKTIF.split(" ")[0].lower()
    # Data karyawan/kasbon/lembur/toko dikelola lewat bot Telegram; web hanya
    # ringkasan, aturan bonus, slip gaji, pengaturan server, dan setting aplikasi.
    navigasi = "".join([
        tautan("/dashboard", "🏠 Home", "dashboard", aktif),
        tautan("/setup/pengaturan", "⚙️ Setting", "setup", aktif),
        tautan("/sistem", "🖥️ Sistem", "sistem", aktif),
    ])
    kembali = ("" if aktif in ("masuk", "dashboard") else
               f'<a class="nav-back" href="{_U("/dashboard")}" aria-label="Kembali ke Home">'
               f'&lsaquo; Kembali</a>')
    menu = "" if aktif == "masuk" else (
        f'<button type="button" class="nav-toggle" aria-label="Buka menu" '
        f'aria-expanded="false"><span>Menu</span></button>'
        f'<nav aria-label="Navigasi utama">{kembali}{navigasi}'
        f'<a class="nav-exit" href="{_U("/dashboard/keluar")}">🚪 Keluar</a></nav>'
        f'<script>var h=document.currentScript.closest("header");'
        f'var b=h.querySelector(".nav-toggle");h.setAttribute("data-buka","0");'
        f'b.onclick=function(){{var o=h.getAttribute("data-buka")==="1";'
        f'h.setAttribute("data-buka",o?"0":"1");b.setAttribute("aria-expanded",o?"false":"true")}};'
        f'h.querySelector("nav").addEventListener("click",function(e){{'
        f'if(e.target.closest("a")){{h.setAttribute("data-buka","0");'
        f'b.setAttribute("aria-expanded","false")}}}})</script>'
    )
    buka = "" if aktif == "masuk" else ' data-buka="0"'
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0b1424">
<title>{html.escape(judul)} - Absensi</title><style>{CSS}</style></head><body>
<header{buka}><div class="brand"><span class="brand-mark">🗂️</span>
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
          <p class="login-sub">Gunakan sandi dashboard untuk membuka panel absensi.</p>
          {pesan}
          <form method="post" action="{_U('/dashboard/masuk')}" class="login-form">
            <label for="token-admin">Sandi</label>
            <input id="token-admin" type="password" name="sandi"
              placeholder="Masukkan sandi" autocomplete="current-password" required autofocus>
            <button type="submit">Masuk ke dashboard</button>
          </form>
          <p class="login-hint">Token tersimpan di berkas <code>.env</code> pada variabel
          <code>ADMIN_PASS</code> di server absensi, atau atur ulang di wizard <code>/setup</code>.</p>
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
        n_pending = c.execute(
            "SELECT COUNT(*) n FROM payrolls WHERE accept_status='pending'"
        ).fetchone()["n"]
        n_draft = c.execute(
            "SELECT COUNT(*) n FROM payrolls WHERE accept_status='draft'"
        ).fetchone()["n"]
        absen = c.execute(
            """SELECT a.check_in_time, a.mac_address_used, e.full_name FROM attendances a
               JOIN employees e ON e.emp_id=a.emp_id WHERE a.work_date=?
               ORDER BY a.check_in_time""", (hari,)).fetchall()
        tunggu = c.execute(
            """SELECT e.full_name, p.total_bonus, p.period_label, p.paid_at
               FROM payrolls p JOIN employees e ON e.emp_id=p.emp_id
               WHERE p.accept_status='pending'
               ORDER BY p.paid_at DESC, p.id DESC LIMIT 10"""
        ).fetchall()
        draf = c.execute(
            """SELECT e.full_name, p.total_bonus, p.period_label, p.paid_at
               FROM payrolls p JOIN employees e ON e.emp_id=p.emp_id
               WHERE p.accept_status='draft'
               ORDER BY p.paid_at DESC, p.id DESC LIMIT 10"""
        ).fetchall()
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

    baris_tunggu = "".join(
        f"<tr><td><div class='cell-name'>{html.escape(r['full_name'])}</div></td>"
        f"<td class='num strong'>{_rp(r['total_bonus'])}</td>"
        f"<td><span class='mono'>{html.escape(r['period_label'] or '—')}</span></td>"
        f"<td><span class='pill wait'>Menunggu diterima</span></td>"
        f"<td class='nowrap muted'>{html.escape(str(r['paid_at'] or '—'))}</td></tr>"
        for r in tunggu) \
        or "<tr><td colspan='5' class='empty'>tidak ada</td></tr>"
    baris_draf = "".join(
        f"<tr><td><div class='cell-name'>{html.escape(r['full_name'])}</div></td>"
        f"<td class='num strong'>{_rp(r['total_bonus'])}</td>"
        f"<td><span class='mono'>{html.escape(r['period_label'] or '—')}</span></td>"
        f"<td><span class='pill neutral'>Draf</span> "
        f"<span class='muted'>belum diserahkan</span></td>"
        f"<td class='nowrap muted'>{html.escape(str(r['paid_at'] or '—'))}</td></tr>"
        for r in draf) \
        or "<tr><td colspan='5' class='empty'>tidak ada</td></tr>"

    # --- Ringkasan untuk orang awam: status hari ini & yang perlu dilakukan ---
    try:
        aturan = db.get_bonus_rules() or {}
    except Exception:  # noqa: BLE001
        aturan = {}
    sekarang = db.now_wib()
    cutoff = (aturan.get("cutoff_sun") if sekarang.weekday() == 6
              else aturan.get("cutoff_wd")) or aturan.get("cutoff_time") or ""
    lewat_cutoff = False
    try:
        cutoff_jam = datetime.strptime(str(cutoff)[:5], "%H:%M").time()
        lewat_cutoff = sekarang.time() >= cutoff_jam
    except (TypeError, ValueError):
        pass
    hadir_hari = sum(1 for e in daftar_emp if e["full_name"] in hadir_map)
    belum_hari = max(0, len(daftar_emp) - hadir_hari - len(libur_rows))
    if belum_hari == 0:
        kelas_hari = "ok"
        chip_hari = "✅ Aman — semua sudah absen atau tercatat libur"
        teks_hari = "Semua karyawan sudah masuk atau tercatat libur."
    elif lewat_cutoff:
        kelas_hari = "warn"
        chip_hari = "⚠️ Perlu dicek — masih ada yang belum absen"
        teks_hari = "Jam absen sudah lewat, tetapi ada yang belum masuk."
    else:
        kelas_hari = ""
        chip_hari = "ℹ️ Menunggu jam absen — belum semua masuk"
        teks_hari = "Masih menunggu karyawan masuk sebelum jam batas."
    gaji_due = []
    try:
        for emp in db.list_employees():
            per = db.periode_serah_awal(emp)
            sisa = int(per.get("hari_lebih_awal") or 0)
            if 0 <= sisa <= 5:
                gaji_due.append((emp.get("full_name") or emp.get("emp_id") or "-", sisa))
    except Exception:  # noqa: BLE001
        gaji_due = []
    tindakan = []
    if n_draft:
        tindakan.append(("🧾", f"{n_draft} slip draf belum diserahkan",
                         "Slip sudah dibuat tetapi belum diberikan ke karyawan.",
                         "Lihat slip", "/dashboard/slip"))
    if n_pending:
        tindakan.append(("⏳", f"{n_pending} slip menunggu konfirmasi karyawan",
                         "Karyawan belum menekan tombol terima di Telegram.",
                         "Lihat slip", "/dashboard/slip"))
    if gaji_due:
        nama_due = ", ".join(html.escape(n) for n, _s in gaji_due[:3])
        sisa_nama = "" if len(gaji_due) <= 3 else f" +{len(gaji_due) - 3} lagi"
        tindakan.append(("📅",
                         f"Gaji jatuh tempo ≤ 5 hari: {nama_due}{sisa_nama}",
                         "Segera siapkan dan serahkan slip gaji.",
                         "Buka slip", "/dashboard/slip"))
    tindakan_html = ""
    if tindakan:
        baris_tindakan = "".join(
            f'<div class="tindakan-baris"><span class="ikon">{ikon}</span>'
            f'<div class="tindakan-teks"><b>{teks}</b>'
            f'<span class="bantu">{ket}</span></div>'
            f'<a class="tombol-utama" href="{_U(jalur)}">{label}</a></div>'
            for ikon, teks, ket, label, jalur in tindakan)
        tindakan_html = f'<h2>Perlu tindakan</h2><div class="tindakan">{baris_tindakan}</div>'

    isi = f"""
    <div class="page-head">
      <div>
        <p class="eyebrow">Hari ini</p>
        <h2 class="page-title">Home</h2>
        <p class="page-sub">Ringkasan kehadiran dan hal yang perlu dilakukan hari ini.</p>
      </div>
      <div class="page-meta">📅 {hari}</div>
    </div>
    <section class="card hari-ini {kelas_hari}">
      <p class="eyebrow">Selamat datang 👋</p>
      <h2>Hari ini: {hadir_hari} hadir · {belum_hari} belum absen · {len(libur_rows)} libur</h2>
      <p class="hari-sub">{teks_hari}</p>
      <div class="baris-chip">
        <span class="chip {kelas_hari}"><span class="chip-ikon">📋</span>
          <span>{chip_hari}</span></span>
        <span class="chip ok"><span class="chip-ikon">✅</span>
          <span>{hadir_hari} sudah absen<span class="bantu">dari {karyawan} karyawan aktif</span></span></span>
        <span class="chip"><span class="chip-ikon">🌴</span>
          <span>{len(libur_rows)} libur<span class="bantu">tercatat libur hari ini</span></span></span>
      </div>
    </section>
    {tindakan_html}
    <h2>Pintu cepat</h2>
    <div class="pintu">
      <a href="{_U('/dashboard/slip')}"><span class="pintu-icon">🧾</span>
        <span class="pintu-body"><strong>Slip Gaji</strong>
        <small>Cetak dan serahkan slip gaji karyawan.</small></span></a>
      <a href="{_U('/setup')}"><span class="pintu-icon">🧭</span>
        <span class="pintu-body"><strong>Setting</strong>
        <small>Ubah identitas toko, Telegram, cabang, dan jam kerja.</small></span></a>
      <a href="{_U('/dashboard/aturan')}"><span class="pintu-icon">⚙️</span>
        <span class="pintu-body"><strong>Aturan Bonus</strong>
        <small>Atur batas jam absen dan besaran bonus.</small></span></a>
    </div>
    <h2>Absensi hari ini</h2>
    <p class="bantu" style="margin:-4px 0 10px">Siapa yang sudah masuk hari ini.</p>
    <div class="table-wrap"><table>
      <thead><tr><th>Nama</th><th>Masuk</th><th>Status</th></tr></thead>
      <tbody>{''.join(baris_status) or "<tr><td colspan='3' class='empty'>Tidak ada karyawan aktif</td></tr>"}</tbody>
    </table></div>
    <span class="geser-petunjuk">↔️ Geser tabel untuk lihat kolom lain</span>
    <details class="detail-teknis">
      <summary>Lihat detail</summary>
      <h2>Catatan absen lengkap</h2>
      <div class="table-wrap"><table>
        <thead><tr><th>Nama</th><th>Masuk</th><th>Verifikasi</th></tr></thead>
        <tbody>{baris}</tbody>
      </table></div>
    <span class="geser-petunjuk">↔️ Geser tabel untuk lihat kolom lain</span>
      <h2>Menunggu diterima karyawan
        <span class="count-badge">{n_pending}</span></h2>
      <div class="table-wrap"><table>
        <thead><tr><th>Nama</th><th>Bonus</th><th>Periode</th>
          <th>Status</th><th>Sejak</th></tr></thead>
        <tbody>{baris_tunggu}</tbody>
      </table></div>
    <span class="geser-petunjuk">↔️ Geser tabel untuk lihat kolom lain</span>
      <h2>Slip draf (belum diserahkan)
        <span class="count-badge">{n_draft}</span></h2>
      <div class="table-wrap"><table>
        <thead><tr><th>Nama</th><th>Bonus</th><th>Periode</th>
          <th>Status</th><th>Dibuat</th></tr></thead>
        <tbody>{baris_draf}</tbody>
      </table></div>
    <span class="geser-petunjuk">↔️ Geser tabel untuk lihat kolom lain</span>
      <h2>Ringkasan angka</h2>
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
          <span class="kpi-label">Slip belum selesai</span></div>
          <b class="kpi-value">{n_pending + n_draft}</b>
          <span class="kpi-note">{n_pending} menunggu diterima · {n_draft} draf</span>
        </div>
        <div class="kpi rose">
          <div class="kpi-top"><span class="kpi-icon">💸</span>
          <span class="kpi-label">Kasbon aktif</span></div>
          <b class="kpi-value">{_rp(kas['aktif_total'])}</b>
          <span class="kpi-note">total pinjaman berjalan</span>
        </div>
      </div>
    </details>
    """
    return HTMLResponse(_layout("Home", isi, request))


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
    """Halaman Karyawan dihapus: pengelolaan lewat bot Telegram."""
    dari = _U("/dashboard")
    return RedirectResponse(dari + "?info=" + quote(
        "Karyawan sekarang dikelola lewat bot Telegram (Panel Admin)."),
        status_code=303)

def dashboard_toko(request: Request) -> HTMLResponse:
    """Halaman Toko dihapus: pengelolaan lewat bot Telegram."""
    dari = _U("/dashboard")
    return RedirectResponse(dari + "?info=" + quote(
        "Toko sekarang dikelola lewat bot Telegram (Panel Admin)."),
        status_code=303)

def dashboard_lembur(request: Request) -> HTMLResponse:
    """Halaman Lembur dihapus: pengelolaan lewat bot Telegram."""
    dari = _U("/dashboard")
    return RedirectResponse(dari + "?info=" + quote(
        "Lembur sekarang dikelola lewat bot Telegram (Panel Admin)."),
        status_code=303)

def dashboard_kasbon(request: Request) -> HTMLResponse:
    """Halaman Kasbon dihapus: pengelolaan lewat bot Telegram."""
    dari = _U("/dashboard")
    return RedirectResponse(dari + "?info=" + quote(
        "Kasbon sekarang dikelola lewat bot Telegram (Panel Admin)."),
        status_code=303)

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
    return HTMLResponse(_layout("Aturan", isi, request))


# =====================================================================
# SLIP GAJI (pratinjau + PDF, hanya baca data)
# =====================================================================
_NAMA_BULAN = (
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)


def _periode_sah(periode: str) -> bool:
    """Periode gaji bulanan wajib berformat YYYY-MM."""
    if not re.fullmatch(r"\d{4}-\d{2}", periode or ""):
        return False
    return 1 <= int(periode[5:7]) <= 12


def _periode_manusia(periode: str) -> str:
    try:
        return f"{_NAMA_BULAN[int(periode[5:7]) - 1]} {periode[:4]}"
    except (ValueError, IndexError):
        return periode


def _status_slip(emp_id: str, periode: str) -> tuple[str, str]:
    """Status slip periode ini (baca saja, tidak mengubah payroll)."""
    db.init_payroll_status()  # pastikan kolom status ada (idempoten, tanpa ubah data)
    lunas = db.slip_lunas(emp_id, periode)
    if lunas:
        return "pill ok", "✅ Lunas / sudah diterima"
    aktif = db.slip_aktif(emp_id, periode)
    if aktif:
        if (aktif.get("accept_status") or "draft") == "draft":
            return "pill wait", "📝 Draf (belum diserahkan)"
        return "pill wait", "⏳ Menunggu diterima"
    return "pill neutral", "Belum diterima (belum ada slip)"


def _rincian_bonus_slip(emp_id: str, total_bonus: int,
                        payroll: Optional[dict] = None) -> Optional[dict]:
    """Pecahan bonus OnTime/GerCep untuk slip.

    Disamakan dengan bot.cb_slip_cetak: slip yang sudah ada dibaca lewat
    `db.rincian_bonus_slip(payroll)` (termasuk catatan reset bonus), sedangkan
    slip yang belum ada memakai `db.rincian_bonus_berjalan(emp_id)` seperti
    jalur estimasi bot. Bila tidak ada komponen bonus, kembalikan None supaya
    `slip_pdf.buat_slip` hanya menampilkan total — sama seperti bot.
    """
    total = int(total_bonus or 0)
    if total <= 0:
        return None
    try:
        if payroll:
            hasil = db.rincian_bonus_slip(payroll)
        else:
            hasil = db.rincian_bonus_berjalan(emp_id)
    except Exception:  # noqa: BLE001 - jangan gagalkan cetak slip
        hasil = {"ontime": 0, "gercep": 0, "total": total}
    ontime = int(hasil.get("ontime") or 0)
    gercep = int(hasil.get("gercep") or 0)
    if ontime <= 0 and gercep <= 0:
        # Tidak ada komponen yang bisa dirinci: biarkan PDF menampilkan total.
        return None
    sisa = total - ontime - gercep
    if sisa > 0:            # bonus manual/lain-lain, sama seperti database
        ontime += sisa
    elif sisa < 0:
        # Ledger bisa bertambah setelah slip dibuat sehingga pecahan > total.
        # Total pada slip adalah angka yang dibayar: kurangi pecahan agar
        # OnTime + GerCep SELALU sama dengan total (tidak ada angka yang
        # saling bertentangan saat dicetak).
        kurang = -sisa
        potong = min(kurang, gercep)
        gercep -= potong
        kurang -= potong
        if kurang:
            ontime = max(0, ontime - kurang)
    return {"ontime": ontime, "gercep": gercep, "total": total}


def _angka_slip(emp: dict, periode: Optional[str] = None) -> dict:
    """Hitung angka slip dengan urutan yang sama seperti bot._angka_gaji.

    Disamakan dengan bot._angka_gaji — gaji pokok + saldo bonus + saldo lembur
    − total kasbon aktif. Bila slip periode itu sudah ada, angka dibaca dari
    payroll seperti bot.cb_slip_cetak supaya PDF web dan PDF bot identik.
    """
    emp_id = emp["emp_id"]
    payroll = None
    if periode:
        payroll = (db.slip_lunas(emp_id, periode)
                   or db.slip_aktif(emp_id, periode))
    if payroll:
        gaji = int(payroll.get("base_salary") or 0)
        bonus = int(payroll.get("total_bonus") or 0)
        kasbon = int(payroll.get("total_kasbon") or 0)
        lembur = int(payroll.get("total_lembur") or 0)
    else:
        gaji = int(emp.get("base_salary") or 0)
        bonus = int(emp.get("bonus_balance") or 0)
        kasbon = int(db.total_kasbon_aktif(emp_id) or 0)
        lembur = int(db.saldo_lembur_emp(emp_id) or 0)
    return {"gaji": gaji, "bonus": bonus, "kasbon": kasbon, "lembur": lembur,
            "bersih": gaji + bonus + lembur - kasbon,
            "rincian_bonus": _rincian_bonus_slip(emp_id, bonus, payroll)}


def _opsi_karyawan(employees: list[dict], terpilih: str) -> str:
    out = ['<option value="">— Pilih karyawan —</option>']
    for e in employees:
        sel = " selected" if e["emp_id"] == terpilih else ""
        out.append(
            f'<option value="{html.escape(e["emp_id"])}"{sel}>'
            f'{html.escape(e["emp_id"])} · {html.escape(e.get("full_name") or "-")}'
            "</option>")
    return "".join(out)


def dashboard_slip(request: Request) -> HTMLResponse:
    """Halaman Slip Gaji: pilih karyawan/periode, pratinjau, unduh PDF."""
    global _AKTIF
    _AKTIF = "slip"
    if not _cek_sesi(request):
        return RedirectResponse(_U("/dashboard/masuk"), status_code=303)

    employees = db.list_employees(include_inactive=False)
    emp_id = (request.query_params.get("emp") or "").strip()
    periode = (request.query_params.get("periode") or "").strip()
    lembar = (request.query_params.get("lembar") or "pdf").strip().lower()
    if lembar not in ("pdf", "envelope"):
        lembar = "pdf"
    catatan = (request.query_params.get("catatan") or "").strip()[:200]
    if not periode:
        periode = db.now_wib().strftime("%Y-%m")

    pesan = _flash(request)
    emp = None
    if emp_id:
        emp = db.get_employee_by_id(emp_id)
        if not emp:
            pesan += ("<div class='flash err' role='alert'>Karyawan tidak ditemukan."
                      "</div>")
    if (request.query_params.get("periode") or "").strip() and not _periode_sah(periode):
        pesan += ("<div class='flash err' role='alert'>Periode harus berformat "
                  "YYYY-MM (contoh 2026-12).</div>")
        emp = None

    pratinjau = ""
    if emp and _periode_sah(periode):
        ang = _angka_slip(emp, periode)
        kelas_status, teks_status = _status_slip(emp["emp_id"], periode)
        baris_bonus = ""
        rincian = ang.get("rincian_bonus")
        if rincian:
            baris_bonus = (
                f"<tr><td class='muted'>· Bonus OnTime (datang pagi)</td>"
                f"<td class='num muted'>+{_rp(rincian.get('ontime'))}</td></tr>"
                f"<tr><td class='muted'>· Bonus GerCep (absen terpagi)</td>"
                f"<td class='num muted'>+{_rp(rincian.get('gercep'))}</td></tr>")
        nilai_tersembunyi = (
            f'<input type="hidden" name="emp" value="{html.escape(emp["emp_id"])}">'
            f'<input type="hidden" name="periode" value="{html.escape(periode)}">'
            f'<input type="hidden" name="lembar" value="{lembar}">'
            f'<input type="hidden" name="catatan" value="{html.escape(catatan)}">'
        )
        pratinjau = f"""
    <h2>Pratinjau slip</h2>
    <div class="card">
      <div class="emp-head">
        <div class="emp-title">
          <span class="emp-name">{html.escape(emp.get("full_name") or "-")}</span>
          <span class="emp-id">{html.escape(emp["emp_id"])}</span>
        </div>
        <div class="emp-meta">
          <span class="meta-chip"><b>Periode</b> {html.escape(periode)}
            ({html.escape(_periode_manusia(periode))})</span>
          <span class="pill {kelas_status}">{html.escape(teks_status)}</span>
        </div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>Komponen</th><th class="num">Nominal</th></tr></thead>
        <tbody>
          <tr><td>Gaji pokok</td><td class="num">{_rp(ang['gaji'])}</td></tr>
          <tr><td>Bonus (saldo)</td><td class="num">+{_rp(ang['bonus'])}</td></tr>
          {baris_bonus}
          <tr><td>Kasbon dipotong</td><td class="num">-{_rp(ang['kasbon'])}</td></tr>
          <tr><td>Lembur</td><td class="num">+{_rp(ang['lembur'])}</td></tr>
          <tr><td class="strong">Gaji bersih</td>
            <td class="num strong">{_rp(ang['bersih'])}</td></tr>
        </tbody>
      </table></div>
    <span class="geser-petunjuk">↔️ Geser tabel untuk lihat kolom lain</span>
      <div class="hint">Angka mengikuti slip periode ini bila sudah dibuat; slip
        baru dihitung saat ini dengan urutan yang sama seperti perhitungan bot.
        Mencetak ulang tidak mengubah saldo, kasbon, atau status slip apa pun.</div>
      <div class="form-inline" style="margin-top:14px">
        <form method="post" action="{_U('/dashboard/slip/pdf')}" class="form-inline">
          {nilai_tersembunyi}
          <button type="submit">⬇️ Unduh PDF</button>
        </form>
        <form method="get" action="{_U('/dashboard/slip/pdf')}" target="_blank"
              rel="noopener" class="form-inline">
          {nilai_tersembunyi}
          <button type="submit" class="ghost">🖨️ Buka PDF (tab baru)</button>
        </form>
      </div>
    </div>
        """

    isi = f"""
    <div class="page-head">
      <div>
        <p class="eyebrow">Penggajian</p>
        <h2 class="page-title">Slip Gaji</h2>
        <p class="page-sub">Pilih karyawan dan periode, lihat pratinjau angka,
          lalu unduh PDF langsung dari browser komputer.</p>
      </div>
      <div class="page-meta">🧾 Cetak slip &amp; amplop</div>
    </div>
    {pesan}
    <h2>Pilih slip</h2>
    <div class="card">
      <form method="get" action="{_U('/dashboard/slip')}" class="form-grid form-grid-3">
        <label>Karyawan
          <select name="emp" required>{_opsi_karyawan(employees, emp_id)}</select>
        </label>
        <label>Periode
          <input type="month" name="periode" value="{html.escape(periode)}" required>
        </label>
        <label>Lembar
          <select name="lembar">
            <option value="pdf"{' selected' if lembar == 'pdf' else ''}>Slip A4</option>
            <option value="envelope"{' selected' if lembar == 'envelope' else ''}>Amplop 150×95 mm</option>
          </select>
        </label>
        <label>Catatan (opsional)
          <input name="catatan" value="{html.escape(catatan)}" maxlength="200"
                 placeholder="Mis. terima kasih">
        </label>
        <div class="form-action"><button type="submit">Tampilkan pratinjau</button></div>
      </form>
      <div class="hint">Gaji bersih = gaji pokok + bonus + lembur − kasbon aktif,
        sama seperti perhitungan bot.</div>
    </div>
    {pratinjau}
    """
    return HTMLResponse(_layout("Slip Gaji", isi, request))


def _buat_pdf_slip(emp: dict, ang: dict, periode: str, fmt: str,
                   catatan: str) -> str:
    """Panggil slip_pdf.buat_slip di proses terpisah dengan font tertanam.

    slip_pdf memakai font base-14 (tidak ditanam), sehingga PDF-nya sangat
    ringkas dan tipografinya bisa bergeser saat dicetak di komputer lain.
    Proses anak menanam Vera (font bawaan reportlab) sebagai Helvetica supaya
    hasil cetak konsisten. Bila proses anak gagal, panggil langsung di proses
    ini sebagai cadangan.
    """
    import json
    import subprocess
    import sys

    app_dir = os.path.dirname(os.path.abspath(__file__))
    skrip = (
        "import json, os, sys\n"
        "from reportlab.pdfbase import pdfmetrics\n"
        "from reportlab.pdfbase.ttfonts import TTFont\n"
        "import reportlab\n"
        "fd = os.path.join(os.path.dirname(reportlab.__file__), 'fonts')\n"
        "pdfmetrics.registerFont(TTFont('Helvetica', os.path.join(fd, 'Vera.ttf')))\n"
        "pdfmetrics.registerFont(TTFont('Helvetica-Bold', os.path.join(fd, 'VeraBd.ttf')))\n"
        "import slip_pdf\n"
        "d = json.loads(sys.stdin.read())\n"
        "print(slip_pdf.buat_slip(d['emp'], d['gaji'], d['bonus'], d['kasbon'],\n"
        "                         d['bersih'], d['periode'], d['fmt'], d['catatan'],\n"
        "                         d['lembur'], d.get('rincian_bonus')))\n"
    )
    data = {"emp": emp, "gaji": ang["gaji"], "bonus": ang["bonus"],
            "kasbon": ang["kasbon"], "bersih": ang["bersih"],
            "periode": periode, "fmt": fmt, "catatan": catatan,
            "lembur": ang["lembur"],
            "rincian_bonus": ang.get("rincian_bonus") or None}
    env = os.environ.copy()
    env["PYTHONPATH"] = app_dir + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        hasil = subprocess.run(
            [sys.executable, "-c", skrip], input=json.dumps(data), text=True,
            capture_output=True, cwd=app_dir, env=env, timeout=20)
        if hasil.returncode == 0:
            path = (hasil.stdout or "").strip().splitlines()[-1]
            if os.path.isfile(path):
                return path
        print(f"[slip] proses font tertanam gagal: {(hasil.stderr or '')[-300:]}",
              flush=True)
    except Exception as exc:  # noqa: BLE001 - selalu ada jalur cadangan
        print(f"[slip] proses font tertanam error: {exc}", flush=True)

    import slip_pdf
    return slip_pdf.buat_slip(
        emp, ang["gaji"], ang["bonus"], ang["kasbon"], ang["bersih"],
        periode, fmt, catatan, ang["lembur"],
        ang.get("rincian_bonus") or None)


def dashboard_slip_pdf(request: Request, emp: str = "", periode: str = "",
                       lembar: str = "pdf", catatan: str = ""):
    """Buat PDF slip lewat slip_pdf.buat_slip lalu kembalikan FileResponse."""
    if not _cek_sesi(request):
        return RedirectResponse(_U("/dashboard/masuk"), status_code=303)

    emp_id = (emp or "").strip()
    periode = (periode or "").strip()
    tujuan = _U("/dashboard/slip")
    if not emp_id:
        return RedirectResponse(tujuan + "?err=" + quote("Karyawan belum dipilih."),
                                status_code=303)
    if not _periode_sah(periode):
        return RedirectResponse(
            tujuan + "?err=" + quote("Periode harus berformat YYYY-MM."),
            status_code=303)
    emp_row = db.get_employee_by_id(emp_id)
    if not emp_row:
        return RedirectResponse(tujuan + "?err=" + quote("Karyawan tidak ditemukan."),
                                status_code=303)

    fmt = "envelope" if (lembar or "").lower() in ("envelope", "amplop") else "pdf"
    ang = _angka_slip(emp_row, periode)
    catatan = (catatan or "").strip()[:200]

    try:
        path = _buat_pdf_slip(emp_row, ang, periode, fmt, catatan)
    except Exception as exc:  # noqa: BLE001 - jangan bocorkan detail path server
        print(f"[slip] gagal membuat PDF {emp_id} {periode}: {exc}", flush=True)
        return RedirectResponse(
            tujuan + "?err=" + quote("Gagal membuat PDF slip. Coba lagi."),
            status_code=303)

    aman = re.sub(r"[^A-Za-z0-9._-]", "_", emp_id) or "karyawan"
    nama_file = f"slip_{aman}_{periode}.pdf"
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{nama_file}"'},
    )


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