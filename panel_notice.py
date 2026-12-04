"""Halaman panel: kelola Notice & Tugas sekali jalan (tambah/kirim/hapus).

Seluruh state disimpan di notice_state.json lewat modul `notice` — halaman ini
TIDAK menulis apa pun ke SQLite. Tombol "Kirim sekarang" hanya menurunkan
jadwal ke sekarang lalu membiarkan notice_loop bot yang mengirim (panel tidak
memegang instance Bot).
"""

from __future__ import annotations

import html as _html
import os
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List

import notice as nt

SASARAN = nt.SASARAN
TUJUAN = nt.TUJUAN
ULANG = nt.ULANG


def _esc(v) -> str:
    return _html.escape(str(v if v is not None else ""))


def _U(jalur: str) -> str:
    base = os.getenv("PANEL_BASE_URL", "")
    return (base + jalur) if base else jalur


def _jam_wib() -> str:
    try:
        import database as db
        return db.now_wib().strftime("%Y-%m-%dT%H:%M")
    except Exception:  # noqa: BLE001
        return datetime.now().strftime("%Y-%m-%dT%H:%M")


def _opt(peta: Dict[str, str], dipilih: str) -> str:
    return "".join(
        f'<option value="{_esc(k)}"{" selected" if k == dipilih else ""}>{_esc(v)}</option>'
        for k, v in peta.items())


def _form(pesan: str = "", error: str = "") -> str:
    return f"""
    {f'<div class="card ok">{_esc(pesan)}</div>' if pesan else ''}
    {f'<div class="card bad">{_esc(error)}</div>' if error else ''}
    <div class="card">
      <h2 style="margin-top:0">Buat tugas baru</h2>
      <form method="post" action="{_U('/notice/simpan')}">
        <div class="grid">
          <div><label class="muted kecil">Judul tugas</label>
            <input type="text" name="judul" required placeholder="Sticky Note instruksi semalam"></div>
          <div><label class="muted kecil">Sasaran</label>
            <select name="sasaran">{_opt(SASARAN, "toko")}</select>
            <span class="bantu">Per toko: perwakilan cukup. Per karyawan: masing-masing menjawab.</span></div>
        </div>
        <div style="margin-top:10px">
          <label class="muted kecil">Pertanyaan yang tampil di pesan</label>
          <input type="text" name="pertanyaan" required
            placeholder="Sudah siapkan Sticky Note sesuai instruksi?">
          <span class="bantu">Boleh tag HTML sederhana seperti &lt;b&gt;..&lt;/b&gt;.</span>
        </div>
        <div style="margin-top:10px">
          <label class="muted kecil">Teks status saat selesai</label>
          <input type="text" name="teks_selesai" placeholder="Udah siapkan sticky note sesuai instruksi.">
        </div>
        <div class="grid" style="margin-top:10px">
          <div><label class="muted kecil">Tujuan</label>
            <select name="tujuan">{_opt(TUJUAN, "channel")}</select></div>
          <div><label class="muted kecil">Kalau tidak direspons</label>
            <select name="ulang">{_opt(ULANG, "ulang30")}</select></div>
        </div>
        <div class="grid" style="margin-top:10px">
          <div><label class="muted kecil">Perlu bukti gambar?</label>
            <label class="muted kecil"><input type="checkbox" name="bukti" value="1" checked>
              wajib foto bukti</label></div>
          <div><label class="muted kecil">Waktu kirim</label>
            <label class="muted kecil"><input type="radio" name="waktu" value="sekarang" checked>
              sekarang</label>
            <label class="muted kecil"><input type="radio" name="waktu" value="nanti">
              tanggal &amp; jam tertentu</label>
            <input type="datetime-local" name="jadwal" value="{_esc(_jam_wib())}">
            <span class="bantu">Diabaikan bila memilih "sekarang".</span></div>
        </div>
        <div class="row" style="margin-top:14px">
          <button class="tombol-utama">💾 Simpan tugas</button>
        </div>
      </form>
    </div>
    """


def _tabel(rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return ('<div class="card"><p class="bantu">Belum ada tugas. '
                'Buat yang pertama di atas.</p></div>')
    baris = ""
    for j in rows:
        token = j.get("token") or ""
        sasaran = SASARAN.get(j.get("sasaran"), j.get("sasaran") or "-")
        tujuan = TUJUAN.get(j.get("tujuan"), j.get("tujuan") or "-")
        ulang = ULANG.get(j.get("ulang"), j.get("ulang") or "-")
        bukti = "Wajib foto" if int(j.get("bukti") or 0) else "Tanpa foto"
        sudah = bool(j.get("dikirim"))
        status = ('<span class="chip ok">sudah dikirim</span>' if sudah
                  else '<span class="chip">belum dikirim</span>')
        kirim = ("" if sudah else
                 f'''<form method="post" action="{_U('/notice/kirim')}" style="display:inline">
               <input type="hidden" name="token" value="{_esc(token)}">
               <button class="ghost">📤 Kirim sekarang</button>
             </form>''')
        hapus = (f'''<form method="post" action="{_U('/notice/hapus')}" style="display:inline"
               onsubmit="return confirm('Hapus tugas {_esc(j.get('judul'))}?')">
             <input type="hidden" name="token" value="{_esc(token)}">
             <button class="ghost">🗑️ Hapus</button>
           </form>''')
        baris += f"""<tr>
          <td>{_esc(j.get('judul'))}<div class="muted kecil">{_esc(j.get('pertanyaan'))}</div></td>
          <td class="kecil">{_esc(sasaran)}</td>
          <td class="kecil">{_esc(tujuan)}</td>
          <td class="kecil">{_esc(ulang)}</td>
          <td class="kecil">{_esc(bukti)}</td>
          <td class="kecil">{_esc(j.get('jadwal'))}</td>
          <td>{status}</td>
          <td class="kecil">{kirim} {hapus}</td></tr>"""
    return f"""<div class="card"><div style="overflow:auto"><table>
      <thead><tr><th>Tugas</th><th>Sasaran</th><th>Tujuan</th><th>Ulang</th>
      <th>Bukti</th><th>Jadwal</th><th>Status</th><th></th></tr></thead>
      <tbody>{baris}</tbody></table></div></div>"""
