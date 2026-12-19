"""Halaman panel: atur tugas berkala (jadwal) — tambah/ubah/hapus.

Tugas disimpan di tabel `jadwal_tugas_aturan`; loop pengirim membaca tabel itu
setiap kali, jadi perubahan langsung berlaku tanpa restart layanan.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

import html as _html

import database as db
import jadwal_tugas as jt

HARI = jt.HARI

# Jenis alur yang tersedia; menambah jenis = menambah satu entri di sini.
ALUR: Dict[str, Dict[str, str]] = {
    "ya_tidak": {
        "nama": "Ya / Tidak (2 tombol)",
        "ket": "Satu pertanyaan. Sudah = selesai, Belum = ditanya lagi.",
    },
    "tinta": {
        "nama": "Cek tinta (3 tingkat)",
        "ket": "Sudah → Penuh/Habis. Penuh = selesai. Habis → Sudah diisi?",
    },
    "tutup_toko": {
        "nama": "Checklist tutup toko (6 komponen)",
        "ket": "Dikirim tiap hari. Enam komponen wajib; tombol hilang setelah lengkap.",
    },
    "materai": {
        "nama": "Stok materai (wajib angka + foto)",
        "ket": "Isi jumlah pasti → di bawah ambang wajib beli → setor foto bukti.",
    },
    "bonus_rekap": {
        "nama": "Rekap bonus ke channel (otomatis)",
        "ket": "Tidak bertanya ke karyawan. Tiap tgl 15 & akhir bulan, jam kirim, rekap bonus langsung ke channel.",
    },
    "bersih_toko": {
        "nama": "Bersih toko (checklist 9 bagian)",
        "ket": "Centang PC1-4, printer, mesin fotokopi, produk item. Laporan final dikirim ke channel setelah lengkap. Tanpa foto bukti.",
    },
    "stok_opname": {
        "nama": "Stok opname mingguan (Sudah → konfirmasi)",
        "ket": "Sudah → Yakin sudah?. Batal = tanya lagi. Selesai = status toko di channel.",
    },
}

# Tugas yang tidak boleh dihapus (fitur inti memakai tabelnya sendiri).
TAK_BISA_HAPUS = {"tutup_toko", "bersih_toko"}

PILIHAN_STD = [("sudah", "✅ Sudah"), ("belum", "⛔ Belum")]


def _esc(v) -> str:
    return _html.escape(str(v if v is not None else ""))


def _U(jalur: str) -> str:
    """Alamat panel (ikut prefix /panel bila jadi sub-menu)."""
    import os
    base = os.getenv("PANEL_BASE_URL", "")
    return (base + jalur) if base else jalur


def init_tabel() -> None:
    with db.get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS jadwal_tugas_aturan (
            key          TEXT PRIMARY KEY,
            nama         TEXT NOT NULL,
            pertanyaan   TEXT NOT NULL,
            hari         INTEGER NOT NULL,
            jam          TEXT NOT NULL,
            ulang_menit  INTEGER NOT NULL DEFAULT 60,
            alur         TEXT NOT NULL DEFAULT 'ya_tidak',
            teks_selesai TEXT NOT NULL DEFAULT '',
            aktif        INTEGER NOT NULL DEFAULT 1,
            tiap_hari    INTEGER NOT NULL DEFAULT 0,
            created_at   TEXT NOT NULL,
            updated_at   TEXT NOT NULL
        );
        """)


def _migrasi() -> None:
    """Tambah kolom baru pada tabel yang sudah terlanjur dibuat.

    Semua kolom skema saat ini dipastikan ada (bukan cuma `tiap_hari`):
    tabel lama yang dibuat sebelum kolom tertentu ada tidak boleh membuat
    INSERT/UPDATE aturan — termasuk `bersih_toko` — gagal diam-diam.
    """
    init_tabel()
    kolom_baru = {
        "nama": "TEXT NOT NULL DEFAULT ''",
        "pertanyaan": "TEXT NOT NULL DEFAULT ''",
        "hari": "INTEGER NOT NULL DEFAULT 0",
        "jam": "TEXT NOT NULL DEFAULT '09:00'",
        "ulang_menit": "INTEGER NOT NULL DEFAULT 60",
        "alur": "TEXT NOT NULL DEFAULT 'ya_tidak'",
        "teks_selesai": "TEXT NOT NULL DEFAULT ''",
        "aktif": "INTEGER NOT NULL DEFAULT 1",
        "tiap_hari": "INTEGER NOT NULL DEFAULT 0",
        "created_at": "TEXT NOT NULL DEFAULT ''",
        "updated_at": "TEXT NOT NULL DEFAULT ''",
    }
    with db.get_conn() as conn:
        ada = {r["name"] for r in conn.execute("PRAGMA table_info(jadwal_tugas_aturan)")}
        for kol, ddl in kolom_baru.items():
            if kol not in ada:
                conn.execute(
                    f"ALTER TABLE jadwal_tugas_aturan ADD COLUMN {kol} {ddl}")
        conn.commit()


def _seed() -> None:
    """Isi tiga tugas awal sekali saja, supaya halaman tidak kosong."""
    init_tabel()
    bawaan = [
        ("buka14", "Info buka pukul 14.00",
         "Sudah tempel info <b>buka kembali pukul 14.00</b>?", 4, "11:31", 10,
         "ya_tidak", "{toko} sudah tempel info buka pukul 14.00"),
        ("tinta", "Cek tinta printer",
         "Udah cek tinta semua printer?", 0, "09:00", 60,
         "tinta", "{toko} sudah isi tinta"),
        ("barang", "Tulis barang kosong",
         "Udah tulis barang kosong?", 6, "13:00", 60,
         "ya_tidak", "{toko} sudah tulis barang kosong"),
        ("tutup_toko", "Checklist tutup toko",
         "Persiapan tutup — sudah dimatikan semua?", 0, "20:59", 30,
         "tutup_toko", "{toko} sudah tutup"),
    ]
    with db.get_conn() as conn:
        ada = conn.execute("SELECT COUNT(*) FROM jadwal_tugas_aturan").fetchone()[0]
        if ada:
            return
        for k, nama, tanya, hari, jam, ulang, alur, selesai in bawaan:
            conn.execute(
                "INSERT INTO jadwal_tugas_aturan (key, nama, pertanyaan, hari, jam,"
                " ulang_menit, alur, teks_selesai, aktif, tiap_hari, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,1,?,?,?)",
                (k, nama, tanya, hari, jam, ulang, alur, selesai,
                 1 if alur == "tutup_toko" else 0, db.now_str(), db.now_str()))


def pastikan_materai() -> None:
    """Sisipkan tugas 'materai' (Sabtu 11.00) bila belum ada."""
    _migrasi()
    with db.get_conn() as conn:
        ada = conn.execute("SELECT key FROM jadwal_tugas_aturan WHERE key = 'materai'"
                           ).fetchone()
        if ada:
            return
        conn.execute(
            "INSERT INTO jadwal_tugas_aturan (key, nama, pertanyaan, hari, jam,"
            " ulang_menit, alur, teks_selesai, aktif, tiap_hari, created_at, updated_at)"
            " VALUES ('materai','Stok materai',"
            "'Besok Minggu POS tutup. Cek materai, pastikan cukup sampai Minggu malam.',"
            "5,'11:00',30,'materai','{toko} — stok materai sudah dicek',1,0,?,?)",
            (db.now_str(), db.now_str()))


def pastikan_tutup_toko() -> None:
    """Sisipkan baris 'tutup_toko' bila belum ada.

    Tugas ini sudah berjalan sebagai modul sendiri sejak awal, jadi tabelnya
    sering dibuat setelah baris lainnya ada — _seed() berhenti begitu tabel
    berisi. Tanpa fungsi ini barisnya tidak pernah muncul di panel.
    """
    _migrasi()
    with db.get_conn() as conn:
        ada = conn.execute("SELECT key FROM jadwal_tugas_aturan WHERE key = 'tutup_toko'"
                           ).fetchone()
        if ada:
            return
        conn.execute(
            "INSERT INTO jadwal_tugas_aturan (key, nama, pertanyaan, hari, jam,"
            " ulang_menit, alur, teks_selesai, aktif, tiap_hari, created_at, updated_at)"
            " VALUES ('tutup_toko','Checklist tutup toko',"
            "'Persiapan tutup — sudah dimatikan semua?',0,'20:59',30,"
            "'tutup_toko','{toko} sudah tutup',1,1,?,?)",
            (db.now_str(), db.now_str()))


def pastikan_bonus_rekap() -> None:
    """Sisipkan baris 'bonus_rekap' bila belum ada.

    Pengirimnya bonus_broadcast.py (tiap tgl 15 & akhir bulan), tapi baris
    aturannya tetap ada supaya jam & aktif bisa diatur dari panel/bot.
    """
    _migrasi()
    with db.get_conn() as conn:
        ada = conn.execute("SELECT key FROM jadwal_tugas_aturan WHERE key = 'bonus_rekap'"
                           ).fetchone()
        if ada:
            return
        conn.execute(
            "INSERT INTO jadwal_tugas_aturan (key, nama, pertanyaan, hari, jam,"
            " ulang_menit, alur, teks_selesai, aktif, tiap_hari, created_at, updated_at)"
            " VALUES ('bonus_rekap','Rekap bonus ke channel',"
            "'Rekap bonus terbanyak bulan ini dikirim ke channel (tgl 15 & akhir bulan).',"
            "0,'08:40',0,'bonus_rekap','{toko} sudah terima rekap bonus',1,1,?,?)",
            (db.now_str(), db.now_str()))


def pastikan_bersih_toko() -> None:
    """Sisipkan baris 'bersih_toko' bila belum ada.

    Pengirimnya bersih_toko.py (tiap hari 08.50), tapi baris aturannya tetap
    ada supaya jam & aktif bisa diatur dari panel/bot. INSERT OR IGNORE:
    fungsi ini hanya mengisi baris yang benar-benar belum ada — jam, aktif,
    pertanyaan, dan teks_selesai yang sudah disimpan lewat web tidak pernah
    ditimpa balik ke 08:50 di sini.
    """
    _migrasi()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO jadwal_tugas_aturan (key, nama, pertanyaan, hari, jam,"
            " ulang_menit, alur, teks_selesai, aktif, tiap_hari, created_at, updated_at)"
            " VALUES ('bersih_toko','Bersih toko',"
            "'Bersihkan PC1-3, kasir, printer, dan mesin fotokopi. Centang tiap bagian di channel.',"
            "0,'08:50',30,'bersih_toko','{toko} sudah bersih',1,1,?,?)",
            (db.now_str(), db.now_str()))
        conn.commit()


def pastikan_stok_opname() -> None:
    """Sisipkan tugas 'stok_opname' (Sabtu 12.00) bila belum ada."""
    _migrasi()
    with db.get_conn() as conn:
        ada = conn.execute(
            "SELECT key FROM jadwal_tugas_aturan WHERE key = 'stok_opname'"
        ).fetchone()
        if ada:
            return
        conn.execute(
            "INSERT INTO jadwal_tugas_aturan (key, nama, pertanyaan, hari, jam,"
            " ulang_menit, alur, teks_selesai, aktif, tiap_hari, created_at, updated_at)"
            " VALUES ('stok_opname','Stok Opname',"
            "'{toko} sudah melakukan Stok Opname?',"
            "5,'12:00',120,'stok_opname','{toko} sudah melakukan Stok Opname',1,0,?,?)",
            (db.now_str(), db.now_str()))


def daftar() -> List[Dict[str, Any]]:
    _migrasi()
    _seed()
    pastikan_tutup_toko()
    pastikan_materai()
    pastikan_bonus_rekap()
    pastikan_bersih_toko()
    with db.get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM jadwal_tugas_aturan"
            " ORDER BY tiap_hari DESC, hari, jam")]


def aturan(key: str) -> Dict[str, Any] | None:
    _migrasi()
    if key == "tutup_toko":
        pastikan_tutup_toko()
    if key == "bonus_rekap":
        pastikan_bonus_rekap()
    if key == "bersih_toko":
        pastikan_bersih_toko()
    with db.get_conn() as conn:
        r = conn.execute("SELECT * FROM jadwal_tugas_aturan WHERE key = ?", (key,)).fetchone()
        return dict(r) if r else None


def _kunci_aman(teks: str) -> str:
    k = re.sub(r"[^a-z0-9]+", "_", (teks or "").lower()).strip("_")
    return (k or "tugas")[:32]


def _form(a: Dict[str, Any] | None, pesan: str = "", error: str = "") -> str:
    a = a or {}
    tiap = int(a.get("tiap_hari") or 0)
    opsi_hari = (f'<option value="-1"{" selected" if tiap else ""}>Setiap hari</option>'
                 + "".join(
        f'<option value="{i}"'
        f'{" selected" if (not tiap and int(a.get("hari", 0)) == i) else ""}>'
        f'{HARI[i]}</option>' for i in range(7)))
    opsi_alur = "".join(
        f'<option value="{k}"{" selected" if (a.get("alur") or "ya_tidak") == k else ""}>'
        f'{_esc(v["nama"])}</option>' for k, v in ALUR.items())
    return f"""
    {f'<div class="card ok">{_esc(pesan)}</div>' if pesan else ''}
    {f'<div class="card bad">{_esc(error)}</div>' if error else ''}
    <div class="card">
      <h2 style="margin-top:0">{"Ubah tugas" if a.get("key") else "Tambah tugas"}</h2>
      <form method="post" action="{_U('/jadwal/simpan')}">
        <div class="grid">
          <div><label class="muted kecil">Nama tugas (dilihat karyawan)</label>
            <input type="text" name="nama" required value="{_esc(a.get('nama',''))}"
              placeholder="Cek tinta printer"></div>
          <div><label class="muted kecil">Hari</label>
            <select name="hari">{opsi_hari}</select></div>
          <div><label class="muted kecil">Jam kirim (WIB)</label>
            <input type="text" name="jam" required value="{_esc(a.get('jam','09:00'))}"
              placeholder="09:00"></div>
          <div><label class="muted kecil">Tanya lagi setiap (menit)</label>
            <input type="number" name="ulang_menit" min="1" max="1440"
              value="{int(a.get('ulang_menit', 60))}"></div>
        </div>
        <div style="margin-top:10px">
          <label class="muted kecil">Pertanyaan di channel</label>
          <input type="text" name="pertanyaan" required value="{_esc(a.get('pertanyaan',''))}"
            placeholder="Udah cek tinta semua printer?">
          <span class="bantu">Boleh tag HTML sederhana seperti &lt;b&gt;..&lt;/b&gt;.</span>
        </div>
        <div class="grid" style="margin-top:10px">
          <div><label class="muted kecil">Jenis alur</label>
            <select name="alur">{opsi_alur}</select>
            <span class="bantu">{' · '.join(_esc(v['ket']) for v in ALUR.values())}</span></div>
          <div><label class="muted kecil">Teks status saat selesai</label>
            <input type="text" name="teks_selesai" value="{_esc(a.get('teks_selesai',''))}"
              placeholder="{{toko}} sudah tulis barang kosong">
            <span class="bantu"><code>{{toko}}</code> diganti nama toko.</span></div>
        </div>
        <div class="row" style="margin-top:14px">
          <input type="hidden" name="key" value="{_esc(a.get('key',''))}">
          <label class="muted kecil"><input type="checkbox" name="aktif" value="1"
            {'checked' if a.get('aktif', 1) else ''}> aktif</label>
          <button class="tombol-utama">💾 Simpan</button>
          <a href="{_U('/jadwal')}"><button type="button" class="ghost">✖ Batal</button></a>
        </div>
      </form>
    </div>
    """


def _tabel(rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return '<div class="card"><p class="bantu">Belum ada tugas.</p></div>'
    baris = ""
    for r in rows:
        alur = ALUR.get(r.get("alur") or "ya_tidak", {}).get("nama", r.get("alur"))
        aktif = ("<span class=\"chip ok\">aktif</span>" if r.get("aktif")
                 else "<span class=\"chip\">nonaktif</span>")
        hari_teks = "Tiap hari" if int(r.get("tiap_hari") or 0) else HARI[int(r["hari"])]
        hapus = ('' if r["key"] in TAK_BISA_HAPUS else
                 f'''<form method="post" action="{_U('/jadwal/hapus')}" style="display:inline"
                  onsubmit="return confirm('Hapus tugas {_esc(r['nama'])}?')">
              <input type="hidden" name="key" value="{_esc(r['key'])}">
              <button class="ghost">🗑️</button>
            </form>''')
        baris += f"""<tr>
          <td>{_esc(r['nama'])}<div class="muted kecil">{_esc(r.get('pertanyaan',''))}</div></td>
          <td class="kecil">{hari_teks} · {_esc(r['jam'])}</td>
          <td class="kecil">{int(r['ulang_menit'])} mnt</td>
          <td class="kecil">{_esc(alur)}</td>
          <td>{aktif}</td>
          <td class="kecil">
            <a href="{_U('/jadwal')}?key={_esc(r['key'])}"><button class="ghost">✏️ Ubah</button></a>
            {hapus}
          </td></tr>"""
    return f"""<div class="card"><div style="overflow:auto"><table>
      <thead><tr><th>Tugas</th><th>Jadwal</th><th>Ulang</th><th>Alur</th>
      <th>Status</th><th></th></tr></thead><tbody>{baris}</tbody></table></div></div>"""
