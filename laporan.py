"""Modul Laporan absensi & keuangan: agregasi data, sortir, rentang, ekspor PDF."""
import json
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

import database as db

TZ = ZoneInfo("Asia/Jakarta")
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "laporan")
os.makedirs(OUT_DIR, exist_ok=True)

# Definisi kolom per jenis laporan: (kunci, judul, lebar_relatif, rata)
JENIS: Dict[str, Dict[str, Any]] = {
    # Urutan kolom SERAGAM untuk semua jenis laporan:
    #   ID · Nama · Tanggal · (info khusus) · (nominal) · Status
    # Lebar ID/Nama/Tanggal dibuat sama agar kolom sejajar antar laporan.
    "gaji": {
        "judul": "Laporan Gaji",
        "tabel": "payrolls",
        "tanggal": "paid_at",
        "kolom": [
            ("emp_id", "ID", 10, "L"),
            ("nama", "Nama", 30, "L"),
            ("tanggal", "Tanggal", 20, "L"),
            ("periode", "Periode", 18, "L"),
            ("base_salary", "Gaji Pokok", 22, "R"),
            ("total_bonus", "Bonus", 18, "R"),
            ("total_kasbon", "Kasbon", 18, "R"),
            ("net_salary", "Bersih", 22, "R"),
        ],
        "total": ["base_salary", "total_bonus", "total_kasbon", "net_salary"],
    },
    "bonus": {
        "judul": "Laporan Bonus",
        "tabel": "bonus_ledger",
        "tanggal": "created_at",
        "kolom": [
            ("emp_id", "ID", 10, "L"),
            ("nama", "Nama", 30, "L"),
            ("tanggal", "Tanggal", 20, "L"),
            ("entry_type", "Jenis", 22, "L"),
            ("notes", "Keterangan", 38, "L"),
            ("amount", "Nominal", 22, "R"),
        ],
        "total": ["amount"],
    },
    "absen": {
        "judul": "Laporan Absen",
        "tabel": "attendances",
        "tanggal": "work_date",
        "kolom": [
            ("emp_id", "ID", 10, "L"),
            ("nama", "Nama", 30, "L"),
            ("tanggal", "Tanggal", 20, "L"),
            ("check_in_time", "Jam", 14, "L"),
            ("status", "Status", 24, "L"),
            ("bonus_awarded", "Bonus", 22, "R"),
        ],
        "total": ["bonus_awarded"],
    },
    "libur": {
        "judul": "Laporan Libur",
        "tabel": "leaves",
        "tanggal": "leave_date",
        "kolom": [
            ("emp_id", "ID", 10, "L"),
            ("nama", "Nama", 30, "L"),
            ("tanggal", "Tanggal", 20, "L"),
            ("leave_type", "Jenis", 24, "L"),
        ],
        "total": [],
    },
    "kasbon": {
        "judul": "Laporan Kasbon",
        "tabel": "cash_advances",
        "tanggal": "created_at",
        "kolom": [
            ("emp_id", "ID", 10, "L"),
            ("nama", "Nama", 30, "L"),
            ("tanggal", "Tanggal", 20, "L"),
            ("status", "Status", 18, "L"),
            ("reason", "Keterangan", 38, "L"),
            ("amount", "Nominal", 22, "R"),
        ],
        "total": ["amount"],
    },
}

JENIS["lembur"] = {
    "judul": "Laporan Lembur",
    "tabel": "lembur",
    "tanggal": "lembur_date",
    "kolom": [
        ("emp_id", "ID", 10, "L"),
        ("nama", "Nama", 30, "L"),
        ("tanggal", "Tanggal", 20, "L"),
        ("status", "Status", 24, "L"),
        ("nominal", "Nominal", 22, "R"),
    ],
    "total": ["nominal"],
}

# Label ramah untuk nilai mentah dari database
LABEL_NILAI = {
    "today": "hari ini", "tomorrow": "besok", "other": "lainnya",
    "early_arrival": "bonus hadir", "first_arrival": "bonus pertama",
    "manual_add": "manual", "payroll_reset": "potong gajian",
    "approved": "aktif", "pending": "menunggu",
    "settled": "lunas", "rejected": "ditolak",
    "BELUM": "belum dibayar", "TUNAI": "tunai", "SALDO": "masuk saldo",
}

SORTIR = {
    "tanggal": "Tanggal (baru dulu)",
    "nama": "Nama (A–Z)",
    "nominal": "Nominal (besar dulu)",
    "emp": "ID Karyawan",
}

RENTANG = {
    "7": "7 hari terakhir",
    "30": "30 hari terakhir",
    "bulan": "Bulan ini",
    "bulan_lalu": "Bulan lalu",
    "semua": "Semua data",
}

JENIS_LABEL = {"gaji": "Gaji", "bonus": "Bonus", "absen": "Absen",
               "libur": "Libur", "kasbon": "Kasbon", "lembur": "Lembur"}

# Kunci resmi (dipakai parser permintaan bebas)
RENTANG_RESMI = ("7_hari", "30_hari", "bulan_ini", "bulan_lalu", "semua_data", "custom")
SORTIR_RESMI = ("tanggal_desc", "tanggal_asc", "nominal_desc", "nominal_asc")

# Peta kunci UI lama -> kunci resmi
ALIAS_RENTANG = {"7": "7_hari", "30": "30_hari", "bulan": "bulan_ini",
                 "bulan_lalu": "bulan_lalu", "semua": "semua_data"}
BALIK_RENTANG = {v: k for k, v in ALIAS_RENTANG.items()}
ALIAS_SORTIR = {"tanggal": "tanggal_desc", "nama": "nama_az", "nominal": "nominal_desc",
                "emp": "id_asc"}
BALIK_SORTIR = {"tanggal_desc": "tanggal", "tanggal_asc": "tanggal_asc",
                "nominal_desc": "nominal", "nominal_asc": "nominal_asc",
                "nama_az": "nama", "id_asc": "emp"}

# Jenis libur disimpan sebagai kode Inggris di DB; laporan harus berbahasa Indonesia.
LABEL_LIBUR = {"today": "hari ini", "tomorrow": "besok", "other": "lainnya"}


def label_libur(kode: str) -> str:
    return LABEL_LIBUR.get(str(kode or ""), str(kode or ""))


def baris_ringkasan(jenis: str, rk: Dict[str, int]) -> List[Tuple[str, str]]:
    """Ringkasan per jenis laporan.

    Blok generik membuat laporan kasbon mencetak 'Gaji pokok Rp 0' dan laporan
    absen mencetak kasbon — pemilik membacanya sebagai salah data.
    """
    if jenis == "gaji":
        return [("Gaji pokok", _rp(rk["gaji"])),
                ("Gajian", f"{rk['gajian']} periode"),
                ("Bonus", _rp(rk["bonus_gaji"])),
                ("Potongan kasbon", _rp(rk["kasbon_gaji"])),
                ("Total bersih", _rp(rk["bersih"]))]
    if jenis == "bonus":
        return [("Bonus periode", _rp(rk["bonus_periode"])),
                ("Saldo bonus", _rp(rk["saldo_bonus"]))]
    if jenis == "absen":
        return [("Hadir periode", f"{rk['hadir']} hari"),
                ("Libur periode", f"{rk['libur']} hari"),
                ("Bonus absen", _rp(rk["bonus_periode"]))]
    if jenis == "libur":
        return [("Libur periode", f"{rk['libur']} hari"),
                ("Hadir periode", f"{rk['hadir']} hari")]
    if jenis == "lembur":
        return [("Hari lembur", f"{rk.get('jumlah_lembur', 0)} hari"),
                ("Total lembur", _rp(rk.get("lembur_total", 0)))]
    return [("Kasbon aktif", _rp(rk["kasbon_aktif"])),
            ("Kasbon periode", _rp(rk["kasbon_periode"]))]


def rentang_tanggal(kunci: str, mulai_custom: Optional[str] = None,
                    selesai_custom: Optional[str] = None) -> Tuple[str, str]:
    """Kembalikan (mulai, selesai) dalam format YYYY-MM-DD.

    Menerima kunci UI lama (7/30/bulan/bulan_lalu/semua) maupun kunci resmi
    (7_hari/30_hari/bulan_ini/bulan_lalu/semua_data/custom).
    """
    kunci = ALIAS_RENTANG.get(kunci, kunci)
    if kunci == "custom" and mulai_custom and selesai_custom:
        a, b = sorted([mulai_custom, selesai_custom])
        return a, b
    hari_ini = db.now_wib().date()
    if kunci == "7_hari":
        mulai = hari_ini - timedelta(days=6)
    elif kunci == "30_hari":
        mulai = hari_ini - timedelta(days=29)
    elif kunci == "bulan_ini":
        mulai = hari_ini.replace(day=1)
    elif kunci == "bulan_lalu":
        akhir_bulan_lalu = hari_ini.replace(day=1) - timedelta(days=1)
        mulai = akhir_bulan_lalu.replace(day=1)
        return mulai.isoformat(), akhir_bulan_lalu.isoformat()
    else:
        return "0000-01-01", hari_ini.isoformat()
    return mulai.isoformat(), hari_ini.isoformat()


def awal_periode(label: str) -> str:
    """Tanggal awal sebuah period_label: 'YYYY-MM' -> tgl 1, 'YYYY-Www' -> hari Senin pekan itu."""
    lbl = str(label or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}", lbl):
        return lbl + "-01"
    m = re.fullmatch(r"(\d{4})-W(\d{1,2})", lbl)
    if m:
        try:
            return date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1).isoformat()
        except ValueError:
            return ""
    return ""


def label_periode_dalam(mulai: str, selesai: str) -> List[str]:
    """Label `period_label` yang jatuh di rentang: bulanan 'YYYY-MM' + mingguan ISO 'YYYY-Www'.

    Dipakai laporan gaji supaya slip yang periodenya masuk rentang tetap terhitung
    walau tanggal bayarnya di luar rentang (gaji dibayar di muka). Rentang panjang
    (>62 hari) dilewati agar tidak memindai ratusan label minggu.
    """
    try:
        d0 = date.fromisoformat(str(mulai))
        d1 = date.fromisoformat(str(selesai))
    except (TypeError, ValueError):
        return []
    if d1 < d0 or (d1 - d0).days > 62:
        return []
    labels = {d0.strftime("%Y-%m"), d1.strftime("%Y-%m")}
    hari = d0
    while hari <= d1:
        iso = hari.isocalendar()
        labels.add("%04d-W%02d" % (iso[0], iso[1]))
        hari += timedelta(days=1)
    return sorted(labels)


def bulan_data_awal() -> str:
    """Bulan paling awal yang punya data (format YYYY-MM), '' bila kosong."""
    kandidat: List[str] = []
    with db.get_conn() as conn:
        for sql in ("SELECT MIN(paid_at) m FROM payrolls",
                    "SELECT MIN(created_at) m FROM cash_advances",
                    "SELECT MIN(work_date) m FROM attendances",
                    "SELECT MIN(leave_date) m FROM leaves",
                    "SELECT MIN(lembur_date) m FROM lembur"):
            try:
                baris = conn.execute(sql).fetchone()
            except Exception:  # noqa: BLE001 - tabel opsional
                continue
            nilai = (baris["m"] if baris else None) or ""
            if len(str(nilai)) >= 7:
                kandidat.append(str(nilai)[:7])
        baris = conn.execute(
            "SELECT MIN(period_label) m FROM payrolls"
            " WHERE period_label GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'").fetchone()
        nilai = (baris["m"] if baris else None) or ""
        if len(str(nilai)) >= 7:
            kandidat.append(str(nilai)[:7])
    return min(kandidat) if kandidat else ""


def _baris_mentah(jenis: str, mulai: str, selesai: str) -> List[Dict[str, Any]]:
    """Ambil baris sesuai jenis laporan, dipetakan ke kolom seragam."""
    conf = JENIS[jenis]
    kol_tgl = conf["tanggal"]
    with db.get_conn() as conn:
        if jenis == "gaji":
            lbl = label_periode_dalam(mulai, selesai)
            args: List[Any] = [mulai, selesai]
            extra = ""
            if lbl:
                extra = " OR p.period_label IN (%s)" % ", ".join("?" * len(lbl))
                args += lbl
            rows = conn.execute(
                """
                SELECT p.id, p.emp_id, e.full_name AS nama, p.period_label AS periode,
                       p.base_salary, p.total_bonus, p.total_kasbon, p.net_salary,
                       p.paid_at, p.accept_status
                FROM payrolls p LEFT JOIN employees e ON e.emp_id = p.emp_id
                WHERE substr(p.paid_at, 1, 10) BETWEEN ? AND ?""" + extra, args).fetchall()
            data = []
            for r in rows:
                d = dict(r)
                bayar = (d.get("paid_at") or "")[:10]
                awal = awal_periode(d.get("periode"))
                # Gaji yang dibayar di muka (mis. slip Desember dibayar 27 Nov)
                # masuk bulan periodenya, bukan bulan pembayarannya.
                d["tanggal_efektif"] = max(bayar, awal) if awal else bayar
                if not (mulai <= d["tanggal_efektif"] <= selesai):
                    continue
                d["status"] = {"accepted": "lunas", "pending": "menunggu",
                               "draft": "draft"}.get(d.get("accept_status"), "-")
                d["tanggal"] = bayar
                data.append(d)
        elif jenis == "bonus":
            rows = conn.execute(
                """
                SELECT bl.id, bl.emp_id, e.full_name AS nama, bl.ref_date,
                       bl.entry_type, bl.amount, bl.notes, bl.created_at
                FROM bonus_ledger bl LEFT JOIN employees e ON e.emp_id = bl.emp_id
                WHERE substr(bl.created_at, 1, 10) BETWEEN ? AND ?
                """, (mulai, selesai)).fetchall()
            data = [dict(r) for r in rows]
            for d in data:
                d["tanggal"] = d["ref_date"] or (d.get("created_at") or "")[:10]
                d["entry_type"] = LABEL_NILAI.get(d["entry_type"], d["entry_type"])
        elif jenis == "absen":
            rows = conn.execute(
                """
                SELECT a.id, a.emp_id, e.full_name AS nama, a.work_date,
                       a.check_in_time, a.bonus_awarded, a.is_early, a.is_first_arrival
                FROM attendances a LEFT JOIN employees e ON e.emp_id = a.emp_id
                WHERE a.work_date BETWEEN ? AND ?
                """, (mulai, selesai)).fetchall()
            data = [dict(r) for r in rows]
            for d in data:
                tanda = []
                if d["is_early"]:
                    tanda.append("pagi")
                if d["is_first_arrival"]:
                    tanda.append("terpagi")
                d["status"] = " · ".join(tanda) or "hadir"
                d["tanggal"] = d["work_date"]
                d["check_in_time"] = (d["check_in_time"] or "")[:5]
        elif jenis == "libur":
            rows = conn.execute(
                """
                SELECT l.id, l.emp_id, e.full_name AS nama, l.leave_date, l.leave_type
                FROM leaves l LEFT JOIN employees e ON e.emp_id = l.emp_id
                WHERE l.leave_date BETWEEN ? AND ?
                """, (mulai, selesai)).fetchall()
            data = [dict(r) for r in rows]
            for d in data:
                d["tanggal"] = d["leave_date"]
                d["leave_type"] = LABEL_NILAI.get(d["leave_type"], d["leave_type"])
                d["leave_type"] = label_libur(d["leave_type"])
        elif jenis == "lembur":
            rows = conn.execute(
                """
                SELECT l.id, l.emp_id, e.full_name AS nama, l.lembur_date,
                       l.nominal, l.dibayar, l.isi_libur
                FROM lembur l LEFT JOIN employees e ON e.emp_id = l.emp_id
                WHERE l.lembur_date BETWEEN ? AND ? AND l.status = 'AKTIF'
                """, (mulai, selesai)).fetchall()
            data = [dict(r) for r in rows]
            for d in data:
                d["tanggal"] = d["lembur_date"]
                d["status"] = LABEL_NILAI.get(d["dibayar"], d["dibayar"])
                if d.get("isi_libur"):
                    d["status"] += " (ganti libur)"
        else:  # kasbon
            rows = conn.execute(
                """
                SELECT ca.id, ca.emp_id, e.full_name AS nama, ca.created_at,
                       ca.amount, ca.status, ca.reason
                FROM cash_advances ca LEFT JOIN employees e ON e.emp_id = ca.emp_id
                WHERE substr(ca.created_at, 1, 10) BETWEEN ? AND ?
                """, (mulai, selesai)).fetchall()
            data = [dict(r) for r in rows]
            for d in data:
                d["tanggal"] = (d.get("created_at") or "")[:10]
                d["status"] = {"approved": "aktif", "pending": "menunggu",
                               "settled": "lunas", "rejected": "ditolak"
                               }.get(d["status"], d["status"])
    return data


def ambil_laporan(jenis: str, rentang: str = "30", sortir: str = "tanggal",
                  cari: str = "", batas: Optional[int] = None,
                  mulai_custom: Optional[str] = None,
                  selesai_custom: Optional[str] = None) -> Dict[str, Any]:
    """Data laporan siap tampil/ekspor."""
    mulai, selesai = rentang_tanggal(rentang, mulai_custom, selesai_custom)
    data = _baris_mentah(jenis, mulai, selesai)

    if cari:
        q = cari.lower().strip()
        data = [d for d in data
                if q in str(d.get("nama") or "").lower()
                or q in str(d.get("emp_id") or "").lower()]

    if sortir == "nama":
        data.sort(key=lambda d: (str(d.get("nama") or "").lower(), d.get("tanggal") or ""))
    elif sortir == "tanggal_asc":
        data.sort(key=lambda d: (str(d.get("tanggal") or ""), str(d.get("emp_id") or "")))
    elif sortir == "nominal_asc":
        kol = ("amount" if jenis in ("bonus", "kasbon") else
               "nominal" if jenis == "lembur" else
               "net_salary" if jenis == "gaji" else
               "bonus_awarded" if jenis == "absen" else "id")
        data.sort(key=lambda d: abs(int(d.get(kol) or 0)))
    elif sortir == "nominal":
        kol = ("amount" if jenis in ("bonus", "kasbon") else
               "nominal" if jenis == "lembur" else
               "net_salary" if jenis == "gaji" else
               "bonus_awarded" if jenis == "absen" else "id")
        data.sort(key=lambda d: abs(int(d.get(kol) or 0)), reverse=True)
    elif sortir == "emp":
        data.sort(key=lambda d: (str(d.get("emp_id") or ""), d.get("tanggal") or ""))
    else:
        if jenis == "gaji":
            # urutkan pakai tanggal efektif (bayar / awal periode), bukan paid_at mentah:
            # slip yang dibayar di muka (27-11) tidak boleh menimpa urutan bulan Desember.
            data.sort(key=lambda d: (str(d.get("tanggal_efektif") or d.get("tanggal") or ""),
                                    str(d.get("paid_at") or ""),
                                    str(d.get("emp_id") or "")), reverse=True)
        else:
            data.sort(key=lambda d: (str(d.get("tanggal") or ""), str(d.get("emp_id") or "")),
                      reverse=True)

    total = {}
    for kol in JENIS[jenis]["total"]:
        total[kol] = sum(int(d.get(kol) or 0) for d in data)

    semua = len(data)
    if batas:
        data = data[:batas]
    return {"jenis": jenis, "mulai": mulai, "selesai": selesai, "data": data,
            "total": total, "jumlah": semua, "tampil": len(data)}


_KATA_JENIS = {
    "gaji": ("gaji", "gajian", "payroll", "slip", "upah", "honor"),
    "bonus": ("bonus", "insentif", "reward", "tunjangan"),
    "absen": ("absen", "absensi", "kehadiran", "hadir", "masuk"),
    "libur": ("libur", "cuti", "izin", "off"),
    "kasbon": ("kasbon", "bon", "pinjaman", "hutang", "utang", "kas"),
    "lembur": ("lembur", "overtime", "saldo lembur"),
}

_KATA_BANTUAN = ("bantuan", "cara pakai", "cara menggunakan", "tentang",
                 "help", "panduan", "gimana", "bagaimana", "apa saja",
                 "menu apa", "contoh")

_POLA_TANGGAL = (
    (r"(\d{4})-(\d{2})-(\d{2})", "ymd"),
    (r"(\d{2})/(\d{2})/(\d{4})", "dmy"),
    (r"(\d{2})-(\d{2})-(\d{4})", "dmy"),
)

_BULAN = {"januari": 1, "februari": 2, "maret": 3, "april": 4, "mei": 5, "juni": 6,
          "juli": 7, "agustus": 8, "september": 9, "oktober": 10, "november": 11,
          "desember": 12}


def _tanggal_dari_teks(teks: str) -> List[str]:
    """Ambil semua tanggal eksplisit dalam teks (format ISO/DD-MM-YYYY/nama bulan)."""
    hasil: List[str] = []
    for pola, tipe in _POLA_TANGGAL:
        for m in re.finditer(pola, teks):
            g = m.groups()
            try:
                if tipe == "ymd":
                    y, mo, d = int(g[0]), int(g[1]), int(g[2])
                else:
                    d, mo, y = int(g[0]), int(g[1]), int(g[2])
                hasil.append(datetime(y, mo, d).strftime("%Y-%m-%d"))
            except ValueError:
                continue
    if not hasil:
        # "1 november" / "november 2026" / "1 nov 2026"
        tahun_now = db.now_wib().year
        for m in re.finditer(r"(\d{1,2})?\s*(januari|februari|maret|april|mei|juni|juli|"
                             r"agustus|september|oktober|november|desember)\s*(\d{4})?", teks):
            hari = int(m.group(1)) if m.group(1) else 1
            mo = _BULAN[m.group(2)]
            y = int(m.group(3)) if m.group(3) else tahun_now
            try:
                hasil.append(datetime(y, mo, hari).strftime("%Y-%m-%d"))
            except ValueError:
                continue
    return hasil


def parse_permintaan(teks: str) -> str:
    """Ubah permintaan bebas admin menjadi JSON valid (tanpa teks lain).

    Skema:
      {"kategori": <str|null>, "rentang": <str|null>,
       "start_date": <str|null>, "end_date": <str|null>,
       "sort": <str|null>, "bantuan": <bool>}
    Nilai yang tidak disebut tetap null supaya state aktif dipakai.
    """
    t = (teks or "").lower().strip()
    hasil: Dict[str, Any] = {"kategori": None, "rentang": None,
                             "start_date": None, "end_date": None,
                             "sort": None, "bantuan": False}
    if not t:
        return json.dumps(hasil, ensure_ascii=False)

    # ---- bantuan: hanya jika tidak ada kata kunci data sama sekali ----
    ada_jenis = any(k in t for k in sum(_KATA_JENIS.values(), ()))
    ada_rentang = any(k in t for k in ("hari", "minggu", "bulan", "semua", "seluruh",
                                       "custom", "tanggal", "s/d", "sampai"))
    if not ada_jenis and not ada_rentang and any(k in t for k in _KATA_BANTUAN):
        hasil["bantuan"] = True
        return json.dumps(hasil, ensure_ascii=False)

    # ---- kategori (ambil yang paling spesifik: kata terpanjang menang) ----
    kandidat = []
    for jenis, kata in _KATA_JENIS.items():
        for k in kata:
            if re.search(r"\b" + re.escape(k) + r"\b", t):
                kandidat.append((len(k), jenis))
    if kandidat:
        kandidat.sort(reverse=True)
        hasil["kategori"] = kandidat[0][1]

    # ---- tanggal eksplisit -> custom ----
    tanggal = _tanggal_dari_teks(t)
    if len(tanggal) >= 2:
        hasil["rentang"] = "custom"
        hasil["start_date"], hasil["end_date"] = sorted(tanggal)[0], sorted(tanggal)[-1]
    elif len(tanggal) == 1:
        hasil["rentang"] = "custom"
        hasil["start_date"] = hasil["end_date"] = tanggal[0]

    # ---- rentang kata kunci ----
    if hasil["rentang"] is None:
        if "bulan lalu" in t or "bulan kemarin" in t or "bulan sebelumnya" in t:
            hasil["rentang"] = "bulan_lalu"
        elif "bulan ini" in t or "bulan berjalan" in t:
            hasil["rentang"] = "bulan_ini"
        elif "semua" in t or "seluruh" in t or "keseluruhan" in t or "all" in t:
            hasil["rentang"] = "semua_data"
        elif "bulan terakhir" in t:
            hasil["rentang"] = "30_hari"
        elif "minggu terakhir" in t or "pekan terakhir" in t:
            hasil["rentang"] = "7_hari"
        elif "30" in t or "sebulan" in t or "tiga puluh" in t:
            hasil["rentang"] = "30_hari"
        elif "7" in t or "seminggu" in t or "satu minggu" in t or "minggu ini" in t:
            hasil["rentang"] = "7_hari"

    # ---- sortir ----
    # "terakhir" hanya perintah urut bila bukan bagian "N hari/minggu terakhir".
    ada_frasa_terakhir = re.search(
        r"(\d+\s*)?(hari|minggu|bulan)\s+terakhir", t) is not None
    if re.search(r"(terbaru|baru dulu|paling baru|desc.*tanggal)", t) or (
            "terakhir" in t and not ada_frasa_terakhir):
        hasil["sort"] = "tanggal_desc"
    elif re.search(r"(terlama|lama dulu|paling lama|awal dulu|asc.*tanggal)", t):
        hasil["sort"] = "tanggal_asc"
    elif re.search(r"(terbesar|paling besar|tertinggi|terbanyak|nominal.*turun|"
                   r"besar dulu)", t):
        hasil["sort"] = "nominal_desc"
    elif re.search(r"(terkecil|paling kecil|terendah|paling sedikit|"
                   r"nominal.*naik|kecil dulu)", t):
        hasil["sort"] = "nominal_asc"

    return json.dumps(hasil, ensure_ascii=False)


def teks_bantuan_laporan() -> str:
    """Panduan singkat isi menu Laporan."""
    return (
        "<b>❓ Bantuan Laporan</b>\n"
        "━━━━━━━━━━\n"
        "Ketik permintaan bebas, bot akan membaca maksudnya.\n\n"
        "<b>Kategori</b>\n"
        "gaji · bonus · absen · libur · kasbon\n\n"
        "<b>Rentang</b>\n"
        "7 hari · 30 hari · bulan ini · bulan lalu · semua\n"
        "atau tanggal sendiri: <code>2026-11-01 s/d 2026-11-20</code>\n\n"
        "<b>Urutan</b>\n"
        "terbaru · terlama · terbesar · terkecil\n\n"
        "<b>Contoh</b>\n"
        "• <code>kasbon bulan lalu</code>\n"
        "• <code>bonus terbesar 30 hari</code>\n"
        "• <code>absen 2026-11-01 s/d 2026-11-15</code>\n"
        "• <code>laporan gaji semua data terbaru</code>"
    )


def ringkasan_keuangan(mulai: str, selesai: str) -> Dict[str, int]:
    """Ringkasan semua komponen keuangan untuk periode tertentu."""
    # Slip gaji: pakai baris laporan gaji (tanggal efektif) agar angka ringkasan
    # selalu sama dengan daftar yang ditampilkan.
    baris_gaji = _baris_mentah("gaji", mulai, selesai)

    def _jum(kunci: str) -> int:
        return sum(int(b.get(kunci) or 0) for b in baris_gaji)

    with db.get_conn() as conn:
        kas_aktif = conn.execute(
            "SELECT COALESCE(SUM(amount),0) t FROM cash_advances"
            " WHERE status='approved'").fetchone()["t"]
        bonus_saldo = conn.execute(
            "SELECT COALESCE(SUM(bonus_balance),0) t FROM employees").fetchone()["t"]
        hadir = conn.execute(
            "SELECT COUNT(*) c FROM attendances WHERE work_date BETWEEN ? AND ?",
            (mulai, selesai)).fetchone()["c"]
        libur = conn.execute(
            "SELECT COUNT(*) c FROM leaves WHERE leave_date BETWEEN ? AND ?",
            (mulai, selesai)).fetchone()["c"]
        bonus_periode = conn.execute(
            "SELECT COALESCE(SUM(amount),0) t FROM bonus_ledger"
            " WHERE substr(created_at,1,10) BETWEEN ? AND ?"
            " AND amount > 0", (mulai, selesai)).fetchone()["t"]
        kasbon_periode = conn.execute(
            "SELECT COALESCE(SUM(amount),0) t FROM cash_advances"
            " WHERE substr(created_at,1,10) BETWEEN ? AND ?", (mulai, selesai)).fetchone()["t"]
    return {"gaji": _jum("base_salary"), "bonus_gaji": _jum("total_bonus"),
            "kasbon_gaji": _jum("total_kasbon"), "bersih": _jum("net_salary"),
            "gajian": len(baris_gaji),
            "kasbon_aktif": int(kas_aktif), "saldo_bonus": int(bonus_saldo),
            "hadir": int(hadir), "libur": int(libur),
            "bonus_periode": int(bonus_periode), "kasbon_periode": int(kasbon_periode)}


def _rp(n) -> str:
    return "Rp " + f"{int(n or 0):,}".replace(",", ".")


def label_periode(laporan: Dict[str, Any]) -> str:
    """Periode yang enak dibaca (bukan 0000-01-01 saat 'semua')."""
    if str(laporan["mulai"]).startswith("0000"):
        return f"s/d {laporan['selesai']} (semua data)"
    return f"{laporan['mulai']} s/d {laporan['selesai']}"


def buat_pdf(jenis: str, laporan: Dict[str, Any],
             ringkasan: Optional[Dict[str, int]] = None) -> str:
    """Buat PDF laporan. Return path file."""
    conf = JENIS[jenis]
    kode = f"{jenis}_{laporan['mulai']}_{laporan['selesai']}".replace("-", "")
    path = os.path.join(OUT_DIR, f"laporan_{kode}.pdf")

    styles = getSampleStyleSheet()
    judul = ParagraphStyle("judul", parent=styles["Title"], fontSize=15,
                           spaceAfter=2, textColor=colors.HexColor("#111827"))
    sub = ParagraphStyle("sub", parent=styles["Normal"], fontSize=9,
                         textColor=colors.HexColor("#6b7280"), spaceAfter=10)
    kecil = ParagraphStyle("kecil", parent=styles["Normal"], fontSize=8)

    doc = SimpleDocTemplate(path, pagesize=A4,
                            leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"{conf['judul']} {label_periode(laporan)}")
    isi = [
        Paragraph(f"{conf['judul']} — Samudra Fotokopi &amp; Percetakan", judul),
        Paragraph(f"Periode {label_periode(laporan)} · "
                  f"{laporan['jumlah']} baris · dicetak "
                  f"{db.now_wib().strftime('%d-%m-%Y %H:%M')} WIB", sub),
    ]

    if ringkasan:
        isi.append(Paragraph("<b>Ringkasan</b>", kecil))
        isi.append(Spacer(1, 4))
        if jenis == "lembur":
            ringkasan = {**ringkasan,
                         "jumlah_lembur": laporan.get("jumlah", 0),
                         "lembur_total": (laporan.get("total") or {}).get("nominal", 0)}
        pasangan = baris_ringkasan(jenis, ringkasan)
        rk = []
        for i in range(0, len(pasangan), 2):
            kiri = pasangan[i]
            kanan = pasangan[i + 1] if i + 1 < len(pasangan) else ("", "")
            rk.append([kiri[0], kiri[1], kanan[0], kanan[1]])
        t = Table(rk, colWidths=[38 * mm, 32 * mm, 38 * mm, 32 * mm])
        t.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#6b7280")),
            ("TEXTCOLOR", (2, 0), (2, -1), colors.HexColor("#6b7280")),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("ALIGN", (3, 0), (3, -1), "RIGHT"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("LINEBELOW", (0, 0), (-1, -2), 0.3, colors.HexColor("#e5e7eb")),
        ]))
        isi += [t, Spacer(1, 10)]

    kolom = conf["kolom"]
    total_w = 182 * mm
    bobot = sum(k[2] for k in kolom)
    widths = [total_w * k[2] / bobot for k in kolom]

    def sel(kunci, nilai, rata):
        if kunci in ("base_salary", "total_bonus", "total_kasbon", "net_salary",
                     "amount", "bonus_awarded"):
            teks = _rp(nilai)
        else:
            teks = str(nilai if nilai not in (None, "") else "-")
        if len(teks) > 46:
            teks = teks[:43] + "..."
        return Paragraph(teks, kecil)

    baris = [[Paragraph(f"<b>{k[1]}</b>", kecil) for k in kolom]]
    for d in laporan["data"]:
        baris.append([sel(k[0], d.get(k[0]), k[3]) for k in kolom])

    t = Table(baris, colWidths=widths, repeatRows=1)
    gaya = [
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111827")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LINEBELOW", (0, 0), (-1, -2), 0.25, colors.HexColor("#e5e7eb")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
        ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
    ]
    for i, k in enumerate(kolom):
        if k[3] == "R":
            gaya.append(("ALIGN", (i, 0), (i, -1), "RIGHT"))
    t.setStyle(TableStyle(gaya))
    isi.append(t)

    if laporan["total"]:
        isi.append(Spacer(1, 6))
        teks = " · ".join(f"{dict((k[0], k[1]) for k in kolom)[key]}: "
                          f"<b>{_rp(val)}</b>"
                          for key, val in laporan["total"].items())
        isi.append(Paragraph("Total — " + teks, kecil))

    isi.append(Spacer(1, 8))
    isi.append(Paragraph(
        f"<i>Dicetak dari bot SamudraAbsen. "
        f"{laporan['tampil']} dari {laporan['jumlah']} baris ditampilkan.</i>", kecil))

    doc.build(isi)
    return path


def buat_pdf_keuangan(r: Dict[str, Any]) -> str:
    """PDF ringkasan laporan keuangan (satu halaman)."""
    from reportlab.lib.pagesizes import A4  # noqa: F811
    from reportlab.pdfgen import canvas  # noqa: F811
    from reportlab.lib import colors as _colors  # noqa: F811
    from reportlab.lib.units import mm as _mm  # noqa: F811
    from datetime import datetime  # noqa: F811

    path = os.path.join(OUT_DIR, f"keuangan_{r['mulai']}_{r['selesai']}.pdf")
    c = canvas.Canvas(path, pagesize=A4)
    w, h = A4
    navy = _colors.HexColor("#12314F")
    grey = _colors.HexColor("#6B7A8C")

    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(20 * _mm, h - 25 * _mm, "LAPORAN KEUANGAN")
    c.setFont("Helvetica", 9)
    c.setFillColor(grey)
    c.drawString(20 * _mm, h - 32 * _mm,
                 f"Periode {r['mulai']} s/d {r['selesai']}")
    c.drawString(20 * _mm, h - 38 * _mm,
                 f"Dicetak {datetime.now().strftime('%Y-%m-%d %H:%M')}")

    y = h - 52 * _mm
    c.setStrokeColor(_colors.HexColor("#D5DDE5"))
    c.line(20 * _mm, y + 4 * _mm, w - 20 * _mm, y + 4 * _mm)

    def judul(teks):
        nonlocal y
        c.setFillColor(navy)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(20 * _mm, y, teks)
        y -= 6 * _mm

    def baris(label, nilai, tebal=False):
        nonlocal y
        c.setFillColor(_colors.black)
        c.setFont("Helvetica-Bold" if tebal else "Helvetica", 9)
        c.drawString(24 * _mm, y, label)
        _teks = _rp(nilai)
        if _teks.startswith("Rp -"):
            _teks = "-Rp " + _teks[4:]
        c.drawRightString(w - 20 * _mm, y, _teks)
        y -= 5.5 * _mm

    judul("PENGELUARAN GAJI")
    baris("Gaji pokok", r["gaji"])
    baris("Bonus tergabung gaji", r["bonus_gaji"])
    baris("Potongan kasbon", -r["kasbon_gaji"])
    baris(f"Total gajian lunas ({r['gajian']} gajian)", r["bersih"], True)
    baris(f"Gaji belum cair ({r['gaji_belum_n']} slip)", r["gaji_belum"])
    baris("Lembur dibayar tunai", r["lembur_tunai"])
    y -= 1 * _mm
    baris("TOTAL KELUAR", r["bersih"] + r["lembur_tunai"], True)

    y -= 3 * _mm
    judul("KEWAJIBAN BERJALAN")
    baris("Saldo bonus karyawan", r["saldo_bonus"])
    baris(f"Saldo lembur belum dibayar ({r['saldo_lembur_orang']} orang)", r["saldo_lembur"])
    baris("Kasbon aktif", r["kasbon_aktif"])

    y -= 3 * _mm
    judul("AKTIVITAS PERIODE")
    baris("Bonus diperoleh", r["bonus_periode"])
    baris("Kasbon baru", r["kasbon_periode"])
    baris("Kasbon dilunasi", r["kasbon_lunas"])
    c.setFillColor(_colors.black)
    c.setFont("Helvetica", 9)
    c.drawString(24 * _mm, y, f"Kehadiran {r['hadir']} hari · Libur {r['libur']} hari")

    c.setFillColor(grey)
    c.setFont("Helvetica-Oblique", 7.5)
    c.drawString(20 * _mm, 15 * _mm,
                 "Total keluar = gajian lunas + lembur tunai. "
                 "Saldo bonus/lembur belum dicairkan sehingga belum dihitung.")
    c.showPage()
    c.save()
    return path
