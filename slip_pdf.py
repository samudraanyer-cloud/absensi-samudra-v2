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
        # ---- Amplop gaji 150 x 95 mm (9,5 x 15 cm), desain Opsi B ----
        navy = colors.HexColor("#12314F")
        gold = colors.HexColor("#B4884B")
        grey = colors.HexColor("#6B7A8C")
        line = colors.HexColor("#D5DDE5")
        dark = colors.HexColor("#16202B")
        pale = colors.HexColor("#B9CBDB")

        def _lebar(t, f, u):
            return stringWidth(t, f, u)

        def _tulis(x, y, teks, font, uk, warna, spasi=0.0):
            # Selalu set Tc (termasuk 0): operator Tc global di content stream,
            # letter-spacing teks sebelumnya bisa bocor kalau tidak direset.
            c.setFillColor(warna)
            t = c.beginText(x, y)
            t.setFont(font, uk)
            t.setCharSpace(spasi or 0)
            t.textOut(teks)
            c.drawText(t)
            return _lebar(teks, font, uk) + ((spasi or 0) * max(0, len(teks) - 1))

        def _tulis_kanan(x_kanan, y, teks, font, uk, warna, spasi=0.0):
            w = _lebar(teks, font, uk) + ((spasi or 0) * max(0, len(teks) - 1))
            _tulis(x_kanan - w, y, teks, font, uk, warna, spasi)
            return w

        def _muat(teks, font, uk_maks, lebar_maks):
            uk = uk_maks
            while uk > 5 and _lebar(teks, font, uk) > lebar_maks:
                uk -= 0.5
            return uk

        # ---- pita navy atas + garis emas ----
        pita = 15 * mm
        c.setFillColor(navy)
        c.rect(0, h - pita, w, pita, fill=1, stroke=0)
        c.setFillColor(gold)
        c.rect(0, h - pita - 1.1 * mm, w, 1.1 * mm, fill=1, stroke=0)

        _tulis(8 * mm, h - 9.5 * mm, "AMPLOP GAJI", "Helvetica-Bold", 8,
               colors.white, 2.2)
        _tulis_kanan(w - 8 * mm, h - 9.2 * mm, f"Periode {period_label}",
                     "Helvetica", 6.6, pale)

        m = 8 * mm
        _tulis(m, h - 24 * mm, "KEPADA YTH.", "Helvetica", 5.4, grey, 1.1)

        nama = str(emp.get("full_name") or "")
        uk_nama = _muat(nama, "Helvetica-Bold", 17, w - 2 * m)
        _tulis(m, h - 34 * mm, nama, "Helvetica-Bold", uk_nama, navy)

        _tulis(m, h - 39.5 * mm,
               f"{emp.get('emp_id') or '-'}  \u00b7  {emp.get('salary_type', '-')}",
               "Helvetica", 6.2, grey)

        # ---- total besar kiri bawah ----
        _tulis(m, 24 * mm, "TOTAL DITERIMA", "Helvetica", 5.4, grey, 1.1)
        uk_net = _muat(_rp(net_salary), "Helvetica-Bold", 20, 70 * mm)
        _tulis(m, 15 * mm, _rp(net_salary), "Helvetica-Bold", uk_net, navy)

        # ---- rincian kanan ----
        rx = w * 0.55
        rblok = w - m - rx
        c.setStrokeColor(line)
        c.setLineWidth(0.6)
        c.line(rx - 5 * mm, 31 * mm, rx - 5 * mm, 13 * mm)

        y_row = 27 * mm
        for label, val in (("GAJI POKOK", _rp(base_salary)),
                           ("BONUS", f"+{_rp(bonus)}"),
                           ("LEMBUR", f"+{_rp(lembur)}" if lembur else "-"),
                           ("POTONGAN KASBON", f"-{_rp(kasbon)}")):
            _tulis(rx, y_row, label, "Helvetica", 5.8, grey, 0.6)
            _tulis_kanan(rx + rblok, y_row, val, "Helvetica-Bold", 7.2, dark)
            y_row -= 5.4 * mm
            # Keterangan asal bonus: OnTime (datang pagi) & GerCep (terpagi).
            if label == "BONUS" and rincian_bonus and bonus > 0:
                y_row -= 1.2 * mm
                _tulis(rx + 2 * mm, y_row, "OnTime", "Helvetica", 4.6, grey)
                _tulis_kanan(rx + rblok, y_row, _rp(int(rincian_bonus.get("ontime") or 0)),
                             "Helvetica", 5.4, grey)
                y_row -= 3.6 * mm
                _tulis(rx + 2 * mm, y_row, "GerCep", "Helvetica", 4.6, grey)
                _tulis_kanan(rx + rblok, y_row, _rp(int(rincian_bonus.get("gercep") or 0)),
                             "Helvetica", 5.4, grey)
                y_row -= 3.6 * mm

        _tulis_kanan(w - m, 7 * mm, f"dicetak {now_wib}", "Helvetica", 4.8, grey)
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