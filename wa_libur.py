import os
import re
import sys
from datetime import date, timedelta
from typing import Optional, Tuple

sys.path.insert(0, "/opt/absensi-v2")
import load_env  # noqa
import database as db

ENV_PATH = "/opt/absensi-v2/.env"
TOKEN_VAR = "WA_AGENT_TOKEN"

POLA_LIBUR = re.compile(r"\b(libur|ijin|izin|off|cuti)\b", re.IGNORECASE)
POLA_BESOK = re.compile(r"\b(besok|bsk|esok)\b", re.IGNORECASE)
POLA_HARI_INI = re.compile(r"\b(hari\s*ini|skrg|sekarang)\b", re.IGNORECASE)
HARI = {
    "senin": 0, "selasa": 1, "rabu": 2, "kamis": 3, "jumat": 4, "jum'at": 4,
    "sabtu": 5, "minggu": 6,
}


def _token() -> str:
    if os.getenv(TOKEN_VAR):
        return os.getenv(TOKEN_VAR)
    with open(ENV_PATH, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith(TOKEN_VAR + "="):
                return line.strip().split("=", 1)[1]
    return ""


def parse_tanggal_libur(pesan: str, hari_ini: Optional[date] = None) -> Optional[str]:
    """Tentukan tanggal libur dari teks pesan. None bila tidak ada penanda waktu."""
    hari_ini = hari_ini or db.now_wib().date()
    teks = pesan.lower()

    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", teks)
    if m:
        return m.group(0)
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", teks)
    if m:
        d, mo = int(m.group(1)), int(m.group(2))
        th = int(m.group(3)) if m.group(3) else hari_ini.year
        if th < 100:
            th += 2000
        try:
            return date(th, mo, d).isoformat()
        except ValueError:
            return None

    if POLA_BESOK.search(teks):
        return (hari_ini + timedelta(days=1)).isoformat()
    if POLA_HARI_INI.search(teks):
        return hari_ini.isoformat()
    for nama, idx in HARI.items():
        if nama in teks:
            selisih = (idx - hari_ini.weekday()) % 7
            if selisih == 0:
                selisih = 7
            return (hari_ini + timedelta(days=selisih)).isoformat()
    return None


def _isi_env(kunci: str, nilai: str) -> None:
    baris = []
    ada = False
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as fh:
            baris = fh.read().splitlines()
    hasil = []
    for b in baris:
        if b.startswith(kunci + "="):
            hasil.append(f"{kunci}={nilai}")
            ada = True
        else:
            hasil.append(b)
    if not ada:
        hasil.append(f"{kunci}={nilai}")
    with open(ENV_PATH, "w", encoding="utf-8") as fh:
        fh.write("\n".join(hasil) + "\n")
    os.chmod(ENV_PATH, 0o600)


def proses_pesan(pengirim: str, nama_pengirim: str, pesan: str) -> Tuple[int, dict]:
    """Catat pesan libur dari grup WhatsApp. Selalu tersimpan di database."""
    if not POLA_LIBUR.search(pesan):
        db.catat_pesan_wa(pengirim, nama_pengirim, pesan, None, None, "bukan_libur")
        return 200, {"ok": True, "status": "bukan_libur"}

    tanggal = parse_tanggal_libur(pesan)
    kandidat = db.cari_karyawan_dari_nama(nama_pengirim)

    if len(kandidat) == 1 and tanggal:
        emp = kandidat[0]
        ok, pesan = db.catat_libur(emp["emp_id"], tanggal, "other")
        bersih = pesan.replace("<b>", "").replace("</b>", "")
        if not ok:
            # Mis. tanggal itu sudah dipakai karyawan lain (aturan 1 orang/hari).
            db.catat_pesan_wa(pengirim, nama_pengirim, pesan, tanggal,
                              emp["emp_id"], "ditolak")
            return 200, {
                "ok": False, "status": "ditolak", "alasan": bersih,
                "emp_id": emp["emp_id"], "nama": emp["full_name"],
                "tanggal": tanggal,
            }
        db.catat_pesan_wa(pengirim, nama_pengirim, pesan, tanggal,
                          emp["emp_id"], "tercatat")
        return 200, {
            "ok": True, "status": "tercatat", "emp_id": emp["emp_id"],
            "nama": emp["full_name"], "tanggal": tanggal, "baru": True,
        }

    alasan = "nama tidak dikenali" if not kandidat else (
        "nama cocok lebih dari satu" if len(kandidat) > 1 else "tanggal tidak jelas")
    db.catat_pesan_wa(pengirim, nama_pengirim, pesan, tanggal,
                      kandidat[0]["emp_id"] if len(kandidat) == 1 else None, "tidak_dikenali")
    return 200, {"ok": False, "status": "tidak_dikenali", "alasan": alasan, "tanggal": tanggal}