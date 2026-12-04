"""Halaman panel: Riwayat Channel (arsip pesan tugas yang sudah dihapus).

Pola sama dengan panel_jadwal.py: fungsi pembangun HTML dipanggil dari
panel_admin.py. Isi pesan Telegram di-escape sebelum ditampilkan.
"""

from __future__ import annotations

import html as _html
import os
import re
from typing import Any, Dict, List

JENIS_LABEL = {"jadwal": "Jadwal", "tutup_toko": "Tutup Toko", "notice": "Notice"}


def _esc(v: Any) -> str:
    return _html.escape(str(v if v is not None else ""))


_TAG_DIKENAL = r"b|strong|i|em|u|ins|s|strike|del|code|pre|span|tg-spoiler"


def _teks_tampil(teks: Any) -> str:
    t = str(teks if teks is not None else "")
    t = re.sub(r'(?is)<a\s+[^>]*href=["\']([^"\']*)["\'][^>]*>(.*?)</a>',
               lambda m: f"{m.group(2)} ({m.group(1)})", t)
    t = re.sub(r'(?is)<a\s+[^>]*>(.*?)</a>', lambda m: m.group(1), t)
    t = re.sub(r'(?is)<br\s*/?>', "\n", t)
    t = re.sub(rf'(?is)</?(?:{_TAG_DIKENAL})\b[^>]*>', "", t)
    t = _html.unescape(t)
    return _html.escape(t)


def _U(jalur: str) -> str:
    base = os.getenv("PANEL_BASE_URL", "")
    return (base + jalur) if base else jalur


def _filter(dari: str, sampai: str, pesan: str = "", error: str = "",
            jam: str = "23:58") -> str:
    return f"""
    {f'<div class="card ok">{_esc(pesan)}</div>' if pesan else ''}
    {f'<div class="card bad">{_esc(error)}</div>' if error else ''}
    <div class="card">
      <h2 style="margin-top:0">Rentang tanggal</h2>
      <form method="get" action="{_U('/riwayat')}">
        <div class="grid">
          <div><label class="muted kecil">Dari</label>
            <input type="date" name="dari" value="{_esc(dari)}"></div>
          <div><label class="muted kecil">Sampai</label>
            <input type="date" name="sampai" value="{_esc(sampai)}"></div>
        </div>
        <div class="row" style="margin-top:14px">
          <button class="tombol-utama">🔎 Tampilkan</button>
        </div>
      </form>
    </div>
    <div class="card">
      <h2 style="margin-top:0">Setelan jam pembersihan</h2>
      <form method="post" action="{_U('/riwayat/jam')}">
        <div class="grid">
          <div><label class="muted kecil">Jam bersih channel (WIB, HH:MM)</label>
            <input type="text" name="jam" value="{_esc(jam)}" placeholder="23:58"></div>
        </div>
        <div class="row" style="margin-top:14px">
          <button class="tombol-utama">💾 Simpan</button>
        </div>
      </form>
    </div>
    """


def _ringkasan(rows: List[Dict[str, Any]]) -> str:
    total = len(rows)
    hitung = {k: 0 for k in JENIS_LABEL}
    for r in rows:
        j = r.get("jenis") or ""
        hitung[j] = hitung.get(j, 0) + 1
    chip = "".join(
        f'<span class="chip">{_esc(JENIS_LABEL.get(k, k))}: {n}</span> '
        for k, n in hitung.items())
    return (f'<div class="card"><b>{total}</b> pesan terarsip '
            f'<div style="margin-top:6px">{chip}</div></div>')


def _daftar(rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return ('<div class="card"><p class="bantu">'
                'Belum ada riwayat untuk rentang ini.</p></div>')

    per_tanggal: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        per_tanggal.setdefault(r.get("tanggal") or "", []).append(r)

    blok = ""
    for tgl in sorted(per_tanggal, reverse=True):
        items = per_tanggal[tgl]
        baris = ""
        for r in items:
            label = JENIS_LABEL.get(r.get("jenis") or "", r.get("jenis") or "")
            toko = r.get("toko") or ""
            baris += f"""<div style="margin:10px 0;padding:10px;border-top:1px solid #24303d">
              <div><b>{_esc(r.get('judul'))}</b>
                <span class="chip">{_esc(label)}</span>
                {f'<span class="muted kecil">{_esc(toko)}</span>' if toko else ''}</div>
              <div class="muted kecil">Dihapus {_esc(r.get('hapus_at'))}</div>
              <pre style="white-space:pre-wrap;margin:8px 0 0">{_teks_tampil(r.get('teks'))}</pre>
            </div>"""
        blok += (f'<details class="card" open><summary><b>{_esc(tgl)}</b> '
                 f'({len(items)} pesan)</summary>{baris}</details>')
    return blok


def _isi(rows: List[Dict[str, Any]], dari: str, sampai: str, pesan: str = "",
         error: str = "", jam: str = "23:58") -> str:
    return (_filter(dari, sampai, pesan, error, jam)
            + _ringkasan(rows) + _daftar(rows))
