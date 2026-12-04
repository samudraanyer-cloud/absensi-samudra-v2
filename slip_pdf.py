import os
from datetime import datetime
from typing import Any, Dict
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.pdfbase.pdfmetrics import stringWidth

TZ = ZoneInfo("Asia/Jakarta")
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slips")
os.makedirs(OUT_DIR, exist_ok=True)

# Ukuran amplop gaji lanskap (220 mm x 110 mm)
ENVELOPE_SIZE = (150 * mm, 95 * mm)   # 9,5 x 15 cm horizontal


def _rp(val: int | float | None) -> str:
    n = int(val or 0)
    tanda = "-" if n < 0 else ""
    return f"{tanda}Rp {abs(n):,}".replace(",", ".")


def buat_slip(
    emp: Dict[str, Any],
    base_salary: int,
    bonus: int,
    kasbon: int,
    net_salary: int,
    period_label: str,
    fmt: str = "pdf",
    catatan: str = "",
    lembur: int = 0,
    rincian_bonus: dict | None = None,
    sisa_kasbon: int | None = None,
    nomor: str | int | None = None,
    rentang: tuple | None = None,
) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    is_env = (fmt or "").lower() == "envelope"
    mode_tag = "amplop" if is_env else "slip"
    fname = f"{mode_tag}_{emp['emp_id']}_{period_label.replace('/', '-')}.pdf"
    path = os.path.join(OUT_DIR, fname)

    page_size = ENVELOPE_SIZE if is_env else A4
    c = canvas.Canvas(path, pagesize=page_size)
    w, h = page_size
    c.setTitle(f"Slip Gaji {emp['emp_id']} - {period_label}")

    now_wib = datetime.now(TZ).strftime("%Y-%m-%d %H:%M WIB")

    if is_env:
        orange = colors.HexColor("#F39223")
        hitam = colors.HexColor("#333333")
        putih = colors.white
        abu = colors.HexColor("#8A8A8A")
        abu_muda = colors.HexColor("#E6E6E6")
        teks = colors.HexColor("#222222")

        def _lebar(t, f, u):
            return stringWidth(t, f, u)

        def _tulis(x, y, s, font, uk, warna, spasi=0.0):
            c.setFillColor(warna)
            t = c.beginText(x, y)
            t.setFont(font, uk)
            t.setCharSpace(spasi or 0)
            t.textOut(s)
            c.drawText(t)
            return _lebar(s, font, uk) + ((spasi or 0) * max(0, len(s) - 1))

        def _tulis_kanan(x_kanan, y, s, font, uk, warna, spasi=0.0):
            w_ = _lebar(s, font, uk) + ((spasi or 0) * max(0, len(s) - 1))
            _tulis(x_kanan - w_, y, s, font, uk, warna, spasi)
            return w_

        def _tulis_tengah(x_tengah, y, s, font, uk, warna, spasi=0.0):
            _tulis_kanan(x_tengah + (_lebar(s, font, uk) / 2), y, s, font, uk, warna, spasi)

        def _muat(s, font, uk_maks, lebar_maks):
            uk = uk_maks
            while uk > 5 and _lebar(s, font, uk) > lebar_maks:
                uk -= 0.5
            return uk

        m = 7 * mm
        c.setStrokeColor(abu_muda)
        c.setLineWidth(0.5)
        c.rect(4 * mm, 4 * mm, w - 8 * mm, h - 8 * mm, fill=0, stroke=1)

        y_logo = h - 15 * mm
        kotak = 9 * mm
        c.setFillColor(orange)
        px, py = m + kotak / 2, y_logo
        c.saveState()
        c.translate(px, py)
        c.rotate(45)
        c.roundRect(-kotak / 2.6, -kotak / 2.6, kotak / 1.3, kotak / 1.3, 1.2 * mm, fill=1, stroke=0)
        c.restoreState()
        _tulis_tengah(px, py - 2.2 * mm, "A", "Helvetica-Bold", 11, putih)

        x_teks = m + kotak + 4 * mm
        _tulis(x_teks, y_logo - 1.4 * mm, "AMPLOP GAJI", "Helvetica-Bold", 10.5, teks, 1.6)

        nama = str(emp.get("full_name") or "")
        tipe = str(emp.get("salary_type") or "-")
        jadwal = str(emp.get("salary_schedule") or "").strip()
        tipe_jadwal = f"{tipe} \u00b7 {jadwal}" if jadwal else tipe
        uk_nama = _muat(nama, "Helvetica-Bold", 12.5, 66 * mm)
        _tulis_kanan(w - m, y_logo + 2.2 * mm, nama, "Helvetica-Bold", uk_nama, orange)
        _tulis_kanan(w - m, y_logo - 3.6 * mm,
                     f"ID {emp.get('emp_id') or '-'}", "Helvetica-Bold", 6.2, teks)
        info_jadwal = (f"tgl gaji {jadwal}" if tipe == "bulanan" and jadwal
                       else ("gajian " + jadwal if jadwal else tipe))
        _tulis_kanan(w - m, y_logo - 7.0 * mm, info_jadwal, "Helvetica", 5.8, abu)

        pita_h = 8 * mm
        pita_top = h - 25 * mm
        pita_bot = pita_top - pita_h
        c.setFillColor(orange)
        p = c.beginPath()
        p.moveTo(0, pita_top)
        p.lineTo(w * 0.74, pita_top)
        p.lineTo(w * 0.68, pita_bot)
        p.lineTo(0, pita_bot)
        p.close()
        c.drawPath(p, fill=1, stroke=0)
        c.setFillColor(hitam)
        p = c.beginPath()
        p.moveTo(w * 0.74, pita_top)
        p.lineTo(w, pita_top)
        p.lineTo(w, pita_bot)
        p.lineTo(w * 0.68, pita_bot)
        p.close()
        c.drawPath(p, fill=1, stroke=0)

        y_pita = pita_bot + 2.7 * mm
        teks_periode = f"PERIODE {period_label}"
        uk_periode = _muat(teks_periode, "Helvetica-Bold", 6.2, w * 0.58 - 5 * mm)
        _tulis(5 * mm, y_pita, teks_periode, "Helvetica-Bold", uk_periode, putih, 0.4)
        teks_tipe = tipe.capitalize()
        uk_tipe = _muat(teks_tipe, "Helvetica-Bold", 5.8, w * 0.30 - 5 * mm)
        _tulis_kanan(w - 5 * mm, y_pita, teks_tipe, "Helvetica-Bold", uk_tipe, putih)

        total_w = 95 * mm
        total_y = 6 * mm
        total_h = 10 * mm
        kiri_x = m + 3 * mm
        kiri_kanan = m + total_w - 3 * mm
        kanan_x = m + total_w + 5 * mm
        kanan_kanan = w - m

        y = h - 36.5 * mm
        if isinstance(rentang, (tuple, list)) and len(rentang) == 2:
            mulai, selesai = rentang
            if mulai or selesai:
                _tulis(kiri_x, y, f"Rentang kerja {mulai or '-'} s/d {selesai or '-'}",
                       "Helvetica", 5.0, abu)
                y -= 4.5 * mm

        baris = [("GAJI POKOK", _rp(base_salary)),
                 ("BONUS", f"+{_rp(bonus)}"),
                 ("LEMBUR", f"+{_rp(lembur)}"),
                 ("POTONGAN KASBON", f"-{_rp(kasbon)}")]

        for label, val in baris:
            if label == "LEMBUR" and not lembur:
                continue
            if label == "POTONGAN KASBON" and not int(kasbon or 0):
                continue
            _tulis(kiri_x, y, label, "Helvetica", 6.2, abu, 0.3)
            _tulis_kanan(kiri_kanan, y, val, "Helvetica-Bold", 7.0, teks)
            y -= 5.8 * mm
            if label == "BONUS" and rincian_bonus and bonus > 0:
                y -= 0.9 * mm
                for sub, key in (("OnTime", "ontime"), ("GerCep", "gercep")):
                    _tulis(kiri_x + 3 * mm, y, sub, "Helvetica", 5.4, abu)
                    _tulis_kanan(kiri_kanan, y, f"+{_rp(int(rincian_bonus.get(key) or 0))}",
                                 "Helvetica", 5.8, abu)
                    y -= 3.6 * mm
                y -= 0.8 * mm

        c.setFillColor(orange)
        c.rect(m, total_y, total_w, total_h, fill=1, stroke=0)
        _tulis(m + 3 * mm, total_y + 6.3 * mm, "TOTAL DITERIMA",
               "Helvetica-Bold", 5.8, putih, 0.6)
        _tulis(m + 3 * mm, total_y + 1.8 * mm, _rp(net_salary), "Helvetica-Bold", 12.5, putih)

        if sisa_kasbon is not None:
            _tulis(kanan_x, h - 37 * mm, "SISA KASBON", "Helvetica", 5.2, abu, 0.8)
            _tulis(kanan_x, h - 43 * mm, _rp(sisa_kasbon), "Helvetica-Bold", 9.5, orange)

        sig_y = 27 * mm
        uk_nama_ttd = _muat(nama, "Helvetica-Bold", 6.2, kanan_kanan - kanan_x)
        _tulis(kanan_x, sig_y + 2.4 * mm, nama, "Helvetica-Bold", uk_nama_ttd, teks)
        c.setStrokeColor(teks)
        c.setLineWidth(0.6)
        c.setDash(1.2, 1.2)
        c.line(kanan_x, sig_y, kanan_kanan, sig_y)
        c.setDash()
        _tulis(kanan_x, sig_y - 3.6 * mm, "Tanda tangan penerima", "Helvetica", 5.0, abu)

        if nomor not in (None, ""):
            _tulis(kanan_x, 12 * mm, f"Payroll #{nomor}", "Helvetica-Bold", 5.2, teks)
        _tulis(kanan_x, 7.5 * mm, f"dicetak {now_wib}", "Helvetica", 4.4, abu)

    else:
        # Format A4 standar
        c.setFont("Helvetica-Bold", 15)
        c.drawString(50, h - 60, "SLIP RINCIAN GAJI — ABSENSI SAMUDRA")
        c.setFont("Helvetica", 10)
        c.drawString(50, h - 80, f"Periode : {period_label}")
        c.drawString(50, h - 96, f"Dicetak : {now_wib}")

        c.line(50, h - 108, w - 50, h - 108)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(50, h - 130, f"Nama        : {emp.get('full_name')}")
        c.setFont("Helvetica", 11)
        c.drawString(50, h - 148, f"ID Karyawan : {emp.get('emp_id')}")
        c.drawString(50, h - 166, f"Tipe Gaji   : {emp.get('salary_type')} ({emp.get('salary_schedule')})")

        y = h - 205
        rincian = [("Gaji Pokok", _rp(base_salary)),
                   ("Bonus Terkumpul", f"+{_rp(bonus)}")]
        if lembur:
            rincian.append(("Lembur", f"+{_rp(lembur)}"))
        rincian.append(("Potongan Kasbon", f"-{_rp(kasbon)}"))
        for label, val in rincian:
            c.drawString(50, y, label)
            c.drawRightString(w - 50, y, val)
            y -= 22
            if label.startswith("Bonus") and rincian_bonus and bonus > 0:
                c.setFont("Helvetica-Oblique", 9)
                c.setFillColorRGB(0.35, 0.4, 0.47)
                for sub, key in (("- Bonus OnTime (datang pagi)", "ontime"),
                                 ("- Bonus GerCep (absen terpagi)", "gercep")):
                    c.drawString(68, y, sub)
                    c.drawRightString(w - 50, y, f"+{_rp(int(rincian_bonus.get(key) or 0))}")
                    y -= 16
                c.setFillColorRGB(0, 0, 0)
                c.setFont("Helvetica", 11)

        c.line(50, y + 8, w - 50, y + 8)
        c.setFont("Helvetica-Bold", 12)
        c.drawString(50, y - 14, "TOTAL BERSIH")
        c.drawRightString(w - 50, y - 14, _rp(net_salary))

        if catatan:
            c.setFont("Helvetica-Oblique", 9)
            c.drawString(50, y - 48, f"Catatan: {catatan}")

    c.showPage()
    c.save()
    return path