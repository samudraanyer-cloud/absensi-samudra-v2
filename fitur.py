"""Toggle fitur opsional aplikasi.

Penyimpanan memakai tabel `app_state` dengan kunci `fitur:<nama>`. Nilai
`"1"` = nyala, `"0"` = mati. Bila belum pernah diset, dipakai nilai default
(semua ON) supaya perilaku lama tidak berubah.

Modul ini murni DB (tanpa dependensi baru) dan aman diimpor dari bot, web,
maupun database.
"""
from __future__ import annotations

from typing import Any, Dict, List

import database as db

# Urutan di dict = urutan tampil. `induk` = fitur yang harus aktif lebih dulu.
DAFTAR: Dict[str, Dict[str, Any]] = {
    "absen": {
        "grup": "Menu karyawan",
        "label": "Tombol Absen",
        "keterangan": "Tombol absen utama di bot. Selalu aktif.",
        "default": True,
        "induk": None,
        "terkunci": True,
    },
    "bonus": {
        "grup": "Menu karyawan",
        "label": "Menu Bonus",
        "keterangan": "Menu bonus & gaji di bot.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "kasbon": {
        "grup": "Menu karyawan",
        "label": "Menu Kasbon",
        "keterangan": "Menu pengajuan kasbon.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "libur": {
        "grup": "Menu karyawan",
        "label": "Menu Libur",
        "keterangan": "Menu pengajuan libur.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "lembur": {
        "grup": "Menu karyawan",
        "label": "Menu Lembur",
        "keterangan": "Menu lembur harian.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "peringkat": {
        "grup": "Menu karyawan",
        "label": "Menu Peringkat",
        "keterangan": "Papan peringkat karyawan.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "bonus_ontime": {
        "grup": "Menu karyawan",
        "label": "Bonus OnTime (datang sebelum jadwal masuk)",
        "keterangan": "Bonus bagi yang absen sebelum jam cutoff.",
        "default": True,
        "induk": "bonus",
        "terkunci": False,
    },
    "bonus_gercep": {
        "grup": "Menu karyawan",
        "label": "Bonus Gercep (datang paling awal)",
        "keterangan": "Bonus bagi urutan kedatangan paling awal.",
        "default": True,
        "induk": "bonus",
        "terkunci": False,
    },
    "gaji": {
        "grup": "Gaji",
        "label": "Menu Gaji",
        "keterangan": "Menu penggajian di bot & panel.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "gaji_harian": {
        "grup": "Gaji",
        "label": "Gaji harian",
        "keterangan": "Tipe gaji dibayar tiap hari.",
        "default": True,
        "induk": "gaji",
        "terkunci": False,
    },
    "gaji_mingguan": {
        "grup": "Gaji",
        "label": "Gaji mingguan",
        "keterangan": "Tipe gaji dibayar tiap minggu.",
        "default": True,
        "induk": "gaji",
        "terkunci": False,
    },
    "gaji_bulanan": {
        "grup": "Gaji",
        "label": "Gaji bulanan",
        "keterangan": "Tipe gaji dibayar tiap bulan.",
        "default": True,
        "induk": "gaji",
        "terkunci": False,
    },
    "bc_sekali": {
        "grup": "Broadcast",
        "label": "Broadcast sekali",
        "keterangan": "Broadcast tugas satu kali.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "bc_rutin": {
        "grup": "Broadcast",
        "label": "Broadcast rutin",
        "keterangan": "Broadcast tugas berulang.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "panel_karyawan": {
        "grup": "Panel admin",
        "label": "Tombol Karyawan di panel admin",
        "keterangan": "Tombol kelola karyawan di panel admin bot.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
    "panel_gaji": {
        "grup": "Panel admin",
        "label": "Tombol Gaji di panel admin",
        "keterangan": "Tombol gaji di panel admin bot.",
        "default": True,
        "induk": None,
        "terkunci": False,
    },
}


def _baca(kunci: str):
    """Nilai tersimpan mentah: True/False, atau None bila belum pernah diset."""
    nilai = db.get_app_state("fitur:" + kunci)
    if nilai in ("1", "0"):
        return nilai == "1"
    return None


def aktif(kunci: str) -> bool:
    """Nilai efektif satu fitur. Kunci tak dikenal dianggap aktif."""
    if kunci not in DAFTAR:
        return True
    info = DAFTAR[kunci]
    induk = info.get("induk")
    if induk and not aktif(induk):
        return False
    nilai = _baca(kunci)
    if nilai is None:
        return bool(info.get("default", True))
    return nilai


def _tulis(conn, kunci: str, nyala: bool) -> None:
    conn.execute(
        """INSERT INTO app_state (kunci, nilai, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(kunci) DO UPDATE SET nilai = excluded.nilai,
                                           updated_at = excluded.updated_at""",
        ("fitur:" + kunci, "1" if nyala else "0", db.now_str()),
    )


def atur(kunci: str, nyala: bool, oleh: str = "") -> str:
    """Ubah satu toggle. Mengembalikan pesan hasil (galat bila tak bisa)."""
    if kunci not in DAFTAR:
        return "Fitur tidak dikenal."
    info = DAFTAR[kunci]
    if kunci == "absen" and not nyala:
        return "Tombol Absen selalu aktif dan tidak bisa dimatikan."
    anak = [k for k, v in DAFTAR.items() if v.get("induk") == kunci]
    db.init_admin_audit()
    with db.get_conn() as conn:
        _tulis(conn, kunci, bool(nyala))
        if not nyala:
            for a in anak:
                _tulis(conn, a, False)
        conn.execute(
            """INSERT INTO admin_audit
               (ts, admin_emp_id, action, target_emp_id, reason, detail)
               VALUES (?, ?, 'fitur_ubah', ?, ?, ?)""",
            (db.now_str(), oleh or "", "", "fitur " + kunci,
             "1" if nyala else "0"),
        )
        conn.commit()
    label = info.get("label") or kunci
    status = "dinyalakan" if nyala else "dimatikan"
    pesan = f"Fitur {label} {status}."
    if not nyala and anak:
        pesan += " Fitur turunannya ikut dimatikan."
    return pesan


def semua() -> Dict[str, bool]:
    """Nilai efektif semua kunci (untuk render)."""
    return {k: aktif(k) for k in DAFTAR}


def grup() -> Dict[str, List[Dict[str, Any]]]:
    """Data siap render, dikelompokkan per grup sesuai urutan DAFTAR."""
    hasil: Dict[str, List[Dict[str, Any]]] = {}
    for kunci, info in DAFTAR.items():
        induk = info.get("induk")
        induk_aktif = True if not induk else aktif(induk)
        baris = {
            "kunci": kunci,
            "label": info.get("label") or kunci,
            "keterangan": info.get("keterangan") or "",
            "grup": info.get("grup") or "Lainnya",
            "induk": induk,
            "induk_label": (DAFTAR.get(induk) or {}).get("label") if induk else None,
            "induk_aktif": induk_aktif,
            "terkunci": bool(info.get("terkunci")),
            "aktif": aktif(kunci),
        }
        hasil.setdefault(baris["grup"], []).append(baris)
    return hasil
