import load_env  # noqa: F401
import os
import time as _jam
import subprocess
from typing import Optional, Tuple
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from aiogram import Bot

import database as db

app = FastAPI(title="Absensi WiFi Lokal Armbian")

BOT_TOKEN = os.getenv("BOT_TOKEN", "ISI_BOT_TOKEN_ANDA")
CHANNEL_ID = int(os.getenv("CHANNEL_ID") or "0")  # Contoh: -1001234567890
TEST_MODE = (os.getenv("TEST_MODE") or "1").strip().lower() in ("1", "true", "yes", "on")

bot_client: Optional[Bot] = None


def set_bot_client(bot: Bot) -> None:
    global bot_client
    bot_client = bot


@app.get("/api/absen", response_class=HTMLResponse)
async def endpoint_absen(request: Request, emp_id: str, toko: str | None = None):
    """Absen karyawan di toko: verifikasi LOKASI murni dari IP klien.

    Pendaftaran/pengecekan MAC sudah dihapus dari sistem: absen sah bila IP klien
    berada di jaringan toko terdaftar.
    """
    client_ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() \
        or (request.client.host if request.client else "")
    agen = (request.headers.get("x-shop-agent") or "").strip()

    pilihan = db.get_shop(toko) if toko else None
    if pilihan:
        if client_ip not in ("127.0.0.1", "::1") and not db.ip_di_lokasi(client_ip, pilihan):
            return HTMLResponse(
                content=("<h3>Absensi Ditolak</h3>"
                         f"<p>IP Anda <code>{client_ip}</code> bukan jaringan "
                         f"<b>{pilihan['shop_name']}</b>.</p>"
                         "<p>Sambungkan HP ke <b>WiFi toko</b> lalu ulangi.</p>"),
                status_code=403,
            )
        shop = pilihan
    else:
        shop = db.cari_toko_dari_ip(client_ip)
        if not shop:
            return HTMLResponse(
                content=("<h3>Absensi Ditolak — lokasi tidak dikenali</h3>"
                         f"<p>IP Anda <code>{client_ip}</code> tidak terdeteksi di jaringan toko mana pun.</p>"
                         "<p>Absen hanya sah bila HP terhubung ke <b>WiFi toko</b> (bukan data seluler).</p>"),
                status_code=403,
            )

    catatan = f"ip {client_ip}" + (f", agen {agen}" if agen else "")
    ok, msg, detail = db.catat_absen_dari_lokasi_detail(emp_id, shop["shop_code"], catatan)
    if not ok or not detail:
        return HTMLResponse(
            content=f"<h3>Absensi Ditolak</h3><p>{msg}</p><p>Toko: <b>{shop['shop_name']}</b></p>",
            status_code=400,
        )

    if bot_client and CHANNEL_ID and not TEST_MODE:
        try:
            terkirim = await bot_client.send_message(
                chat_id=CHANNEL_ID,
                text=_teks_absen_channel(detail, shop["shop_name"]),
                parse_mode="HTML",
            )
            if terkirim and getattr(terkirim, "message_id", None):
                db.set_attendance_channel_msg_id(detail["att_id"], terkirim.message_id)
        except Exception:
            pass

    bonus_text = (f"Bonus hari ini: <b>Rp {int(detail['bonus_awarded']):,}</b>".replace(",", ".")
                  if detail["bonus_awarded"] else "Bonus hari ini: <b>Rp 0</b>")
    return HTMLResponse(
        content=f"""
        <h3>Absensi Berhasil</h3>
        <p>Nama: <b>{detail['full_name']}</b> ({detail['emp_id']})</p>
        <p>Jam Masuk: <b>{detail['check_in_time']} WIB</b> — {shop['shop_name']}</p>
        <p>{bonus_text}</p>
        <p><small>Terverifikasi dari IP {client_ip}</small></p>
        <p>Silakan kembali ke Telegram.</p>
        """,
        status_code=200,
    )


if __name__ == "__main__":
    # Mode uji: jalankan API saja tanpa bot (mis. untuk verifikasi endpoint di LAN).
    import uvicorn

    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT") or "8000"))



def _teks_absen_channel(detail: dict, nama_toko: str, dari_luar: bool = False) -> str:
    """Teks pemberitahuan absen ke channel (dihapus/dibangun ulang oleh rekap harian)."""
    # Nominal bonus sengaja TIDAK dicantumkan: baru dibuka pada rekap 08:31/09:31.
    return (
        "✅ <b>ABSENSI BERHASIL</b>\n"
        f"Nama  : <b>{detail['full_name']}</b> (<code>{detail['emp_id']}</code>)\n"
        f"Waktu : <b>{detail['check_in_time']} WIB</b> ({nama_toko})"
        + ("\n<i>dari luar jaringan toko</i>" if dari_luar else "")
    )


def _kartu(judul: str, isi: str, status_kode: int = 200, ikon: str = "✅") -> HTMLResponse:
    """Kartu HTML respons absen -- tampilan sama dengan halaman Uji Absen."""
    return HTMLResponse(
        content=(
            "<!doctype html><html lang='id'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Absensi</title><style>"
            "body{font-family:system-ui,sans-serif;background:#f4f7fb;margin:0;padding:24px;color:#0f2033}"
            ".k{max-width:430px;margin:8vh auto;background:#fff;border:1px solid #e2e8f0;"
            "border-radius:14px;padding:24px;box-shadow:0 6px 20px #0f203314}"
            "h3{margin:0 0 10px;font-size:19px}p{margin:8px 0;line-height:1.55;font-size:14.5px}"
            ".kecil{color:#5b6b7c;font-size:12.5px}"
            "code{background:#eef2f7;padding:1px 5px;border-radius:5px;font-size:13px}"
            "</style></head><body><div class='k'><h3>" + ikon + " " + judul + "</h3>"
            + isi +
            "</div></body></html>"
        ),
        status_code=status_kode,
    )


@app.get("/api/absen-toko", response_class=HTMLResponse)
async def endpoint_absen_toko(request: Request, emp_id: str, toko: str):
    """Absen yang diverifikasi AGEN TOKO (toko mengirim header X-Shop-Agent).

    MAC tidak dipakai di sini: yang membuktikan karyawan berada di toko adalah
    agen toko itu sendiri (request datang dari jaringan lokal toko).
    """
    agent = (request.headers.get("x-shop-agent") or "").strip()
    ip_klien = (request.headers.get("x-shop-client-ip") or "").strip() or (
        request.client.host if request.client else ""
    )
    if not agent:
        return _kartu(
            "Absen ditolak",
            "<p>Halaman ini hanya bisa dibuka lewat agen toko. "
            "Buka menu Absen di bot dan pilih toko tempat Anda berada.</p>",
            400, "⚠️")

    shop = db.get_shop(toko)
    if not shop:
        return _kartu(
            "Toko tidak dikenal",
            f"<p>Kode: <code>{toko}</code></p>", 400, "⚠️")

    # Agen toko harus datang dari alamat yang memang ditandai milik toko itu
    # (mis. IP Tailscale box toko). Tanpa ini siapa pun bisa mengaku agen.
    penanda = (shop.get("ip_ranges") or "").strip()
    ip_agen = request.client.host if request.client else ""
    if penanda and not db.ip_di_lokasi(ip_agen, shop):
        return _kartu(
            "Absen ditolak",
            f"<p>Agen tidak dikenali untuk <b>{shop['shop_name']}</b> "
            f"(IP agen <code>{ip_agen}</code>).</p>"
            "<p>Periksa penanda IP toko di Panel Admin → Toko Absen.</p>",
            403, "🔴")

    ok, msg, detail = db.catat_absen_dari_lokasi_detail(emp_id, shop["shop_code"])
    if not ok or not detail:
        return _kartu(
            "Absensi Ditolak",
            f"<p>{msg}</p><p>Toko: <b>{shop['shop_name']}</b></p>", 400, "🔴")

    if bot_client and CHANNEL_ID and not TEST_MODE:
        try:
            terkirim = await bot_client.send_message(
                chat_id=CHANNEL_ID,
                text=_teks_absen_channel(detail, shop["shop_name"]),
                parse_mode="HTML",
            )
            if terkirim and getattr(terkirim, "message_id", None):
                db.set_attendance_channel_msg_id(detail["att_id"], terkirim.message_id)
        except Exception:
            pass
    elif TEST_MODE:
        try:
            with open(
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "channel-tertahan.log"),
                "a", encoding="utf-8",
            ) as fh:
                fh.write(f"[{db.now_str()}] TERTAHAN (mode test): {msg}\n")
        except OSError:
            pass

    return _kartu(
        "Absensi Berhasil",
        f"<p>Toko: <b>{shop['shop_name']}</b></p>"
        f"<p>{msg}</p>"
        f"<p class='kecil'>Diverifikasi agen: {agent} ({ip_klien})</p>"
        "<p>Silakan kembali ke Telegram.</p>",
        200, "✅")


@app.get("/api/absen-tes", response_class=HTMLResponse)
async def endpoint_absen_tes(request: Request, emp_id: str, toko: str):
    """UJI KONEKSI absen -- TIDAK mencatat absen dan TIDAK kirim ke channel.

    Hanya memeriksa hal yang bisa dikerjakan sistem saat ini:
      • agen toko mengenali toko ini
      • agen datang dari alamat toko yang benar
      • karyawan aktif & belum absen hari ini
      • jendela jam absen
    Hasilnya halaman HTML: sukses / ada catatan (mis. di luar jam).
    """
    agent = (request.headers.get("x-shop-agent") or "").strip()
    ip_klien = (request.headers.get("x-shop-client-ip") or "").strip() or (
        request.client.host if request.client else "")

    def kartu(judul: str, isi: str, status_kode: int = 200, ikon: str = "✅") -> HTMLResponse:
        return HTMLResponse(
            content=(
                "<!doctype html><html lang='id'><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<title>Uji Absen</title><style>"
                "body{font-family:system-ui,sans-serif;background:#f4f7fb;margin:0;padding:24px;color:#0f2033}"
                ".k{max-width:430px;margin:8vh auto;background:#fff;border:1px solid #e2e8f0;"
                "border-radius:14px;padding:24px;box-shadow:0 6px 20px #0f203314}"
                "h3{margin:0 0 10px;font-size:19px}p{margin:8px 0;line-height:1.55;font-size:14.5px}"
                ".kecil{color:#5b6b7c;font-size:12.5px}"
                "</style></head><body><div class='k'><h3>" + ikon + " " + judul + "</h3>"
                + isi +
                "<p class='kecil'>Halaman ini hanya uji koneksi — absen Anda "
                "<b>tidak</b> dicatat dan <b>tidak</b> dikirim ke channel.</p>"
                "</div></body></html>"
            ),
            status_code=status_kode,
        )

    if not agent:
        return kartu("Uji tidak bisa dijalankan",
                     "<p>Halaman ini hanya bisa dibuka lewat agen toko. "
                     "Buka menu 📍 Absen di bot, lalu pilih <b>Uji Absen</b>.</p>",
                     400, "⚠️")

    shop = db.get_shop(toko)
    if not shop:
        return kartu("Toko tidak dikenal",
                     f"<p>Kode: <code>{toko}</code></p>", 400, "⚠️")

    penanda = (shop.get("ip_ranges") or "").strip()
    ip_agen = request.client.host if request.client else ""
    if penanda and not db.ip_di_lokasi(ip_agen, shop):
        return kartu(
            "Agen tidak dikenali",
            f"<p>Toko <b>{shop['shop_name']}</b> belum mengenali agen ini "
            f"(IP <code>{ip_agen}</code>).</p>"
            "<p>Hubungi admin untuk memeriksa penanda IP toko.</p>",
            403, "🔴")

    # --- Periksa karyawan & jadwal TANPA menyimpan apa pun ---
    now = db.now_wib()
    hari = now.strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        emp = conn.execute(
            "SELECT * FROM employees WHERE emp_id = ? AND is_active = 1", (emp_id,)).fetchone()
        sudah = conn.execute(
            "SELECT check_in_time FROM attendances WHERE emp_id = ? AND work_date = ?",
            (emp_id, hari)).fetchone()
        rules = dict(conn.execute("SELECT * FROM bonus_rules WHERE id = 1").fetchone())

    if not emp:
        return kartu("Karyawan tidak dikenali",
                     "<p>Data karyawan tidak aktif atau tidak terdaftar.</p>",
                     400, "🔴")

    buka, pesan_jendela = db.is_within_attendance_window(now, rules)
    atur = db.aturan_hari(rules, hari)
    jam = f"{rules['window_start_wd'][:5]}–{rules['window_end_wd'][:5]}"
    if now.weekday() == 6:
        jam = f"{rules['window_start_sun'][:5]}–{rules['window_end_sun'][:5]}"

    rincian = (f"<p>Nama : <b>{emp['full_name']}</b><br>"
               f"Toko : <b>{shop['shop_name']}</b><br>"
               f"Jam sekarang : <b>{now.strftime('%H:%M')} WIB</b><br>"
               f"Jam absen hari ini : <b>{jam} WIB</b></p>")

    if sudah:
        return kartu(
            "HP Anda tersambung",
            rincian +
            f"<p>📌 Anda <b>sudah absen hari ini</b> pukul "
            f"<b>{str(sudah['check_in_time'])[:5]}</b>. Tidak perlu absen lagi.</p>",
            200, "✅")

    if not buka:
        return kartu(
            "HP Anda tersambung ke sistem absen",
            rincian +
            f"<p>⏰ Saat ini <b>di luar jam absen</b>: {pesan_jendela}</p>"
            f"<p><b>Tidak ada kendala teknis.</b> Nanti pada jam "
            f"<b>{jam} WIB</b> Anda bisa absen seperti biasa dari HP ini.</p>",
            200, "✅")

    return kartu(
        "Uji absen BERHASIL",
        rincian +
        "<p>HP Anda <b>terhubung ke sistem absen tanpa kendala</b>.</p>"
        "<p>Jam absen sedang dibuka — silakan kembali ke bot dan tekan tombol "
        "<b>absensi toko</b> Anda untuk absen sungguhan.</p>",
        200, "✅")


@app.get("/api/absen-lokasi", response_class=HTMLResponse)
async def endpoint_absen_lokasi(request: Request, emp_id: str, toko: str | None = None):
    """Absen berbasis lokasi: IP klien HARUS termasuk jaringan toko terdaftar.

    Sebelumnya IP di luar toko jatuh ke "TEMPAT_LAIN" dan tetap dicatat — itu
    membuat absen dari rumah/luar jangkauan tetap sah. Sekarang ditolak.

    - IP termasuk jaringan Toko Pusat / Cabang -> dicatat sesuai toko itu
    - ?toko=KODE dipakai bila IP tidak bisa dibaca (mis. proxy), tapi IP tetap
      wajib cocok dengan penanda toko tersebut
    - IP di luar semua toko -> DITOLAK (400)
    """
    ip_klien = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() \
        or (request.client.host if request.client else "")

    pilihan = db.get_shop(toko) if toko else None
    if pilihan:
        # Uji lokal di server sendiri (127.0.0.1) hanya bila toko diminta eksplisit.
        if ip_klien in ("127.0.0.1", "::1") or db.ip_di_lokasi(ip_klien, pilihan):
            shop = pilihan
        else:
            return _kartu(
                "Absensi Ditolak",
                f"<p>IP Anda <code>{ip_klien}</code> bukan jaringan "
                f"<b>{pilihan['shop_name']}</b> (<code>{pilihan.get('ip_ranges') or '-'}</code>).</p>"
                "<p>Sambungkan HP ke <b>WiFi toko</b> lalu ulangi.</p>",
                403, "🔴")
    else:
        shop = db.cari_toko_dari_ip(ip_klien)
        if not shop:
            return _kartu(
                "Absensi Ditolak — lokasi tidak dikenali",
                f"<p>IP Anda <code>{ip_klien}</code> tidak terdeteksi di jaringan toko mana pun.</p>"
                "<p>Absen hanya sah bila HP terhubung ke <b>WiFi toko</b>. "
                "Bila Anda memakai data seluler, absen tidak akan diterima.</p>",
                403, "🔴")

    kode = shop["shop_code"]
    nama = shop["shop_name"]
    dari_luar = False

    ok, msg, detail = db.catat_absen_dari_lokasi_detail(emp_id, kode, catatan=f"ip {ip_klien}")
    if not ok or not detail:
        return _kartu("Absensi Ditolak", f"<p>{msg}</p>", 400, "🔴")

    if bot_client and CHANNEL_ID and not TEST_MODE:
        try:
            terkirim = await bot_client.send_message(
                chat_id=CHANNEL_ID,
                text=_teks_absen_channel(detail, nama, dari_luar=dari_luar),
                parse_mode="HTML",
            )
            if terkirim and getattr(terkirim, "message_id", None):
                db.set_attendance_channel_msg_id(detail["att_id"], terkirim.message_id)
        except Exception:
            pass

    catatan_warna = "#b45309" if dari_luar else "#047857"
    return _kartu(
        "Absensi Berhasil",
        f"<p>Lokasi: <b style='color:{catatan_warna}'>{nama}</b></p>"
        f"<p>{msg}</p>"
        f"<p class='kecil'>IP terdeteksi: {ip_klien}</p>"
        + ("<p><b>⚠️ Anda terdeteksi absen dari luar jaringan toko.</b></p>" if dari_luar else "")
        + "<p>Silakan kembali ke Telegram.</p>",
        200, "✅")


@app.post("/api/wa/libur")
async def endpoint_wa_libur(request: Request):
    """Webhook pesan grup WhatsApp untuk pengajuan libur.

    Keamanan: header X-WA-Token harus sama dengan WA_AGENT_TOKEN di .env.
    Semua pesan disimpan; yang berisi kata libur + nama karyawan + tanggal
    otomatis tercatat di tabel leaves.
    """
    import wa_libur

    token = os.getenv("WA_AGENT_TOKEN") or (wa_libur._token())
    if token and request.headers.get("x-wa-token") != token:
        return JSONResponse({"ok": False, "error": "token salah"}, status_code=401)

    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "body harus JSON"}, status_code=400)

    pesan = (data.get("message") or "").strip()
    pengirim = str(data.get("sender") or "")
    nama = (data.get("sender_name") or "").strip()
    if not pesan:
        return JSONResponse({"ok": False, "error": "message kosong"}, status_code=400)

    kode, hasil = wa_libur.proses_pesan(pengirim, nama, pesan)
    try:
        print(f"[wa-libur] {nama or pengirim}: {pesan[:60]} -> {hasil}", flush=True)
    except Exception:
        pass
    return JSONResponse(hasil, status_code=kode)


@app.get("/api/status")
async def api_status():
    """Status mesin ringkas (tanpa login, tanpa data karyawan) untuk Server Pusat."""
    try:
        import bot as _bot
        return JSONResponse(_bot.status_json())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"galat": f"{type(exc).__name__}: {exc}"}, status_code=500)


# =====================================================================
# PANEL ADMIN (dulu port 8010) -- kini sub-menu di dalam dashboard ini
# =====================================================================
# Modulnya dipakai langsung (bukan disalin) sehingga logika berkas/DB/backup
# tetap satu sumber. Token panel = ADMIN_TOKEN bila PANEL_TOKEN kosong.
try:
    import panel_admin as panel
    app.mount("/panel", panel.router, name="panel")
    PANEL_ADA = True
except Exception as _exc_panel:  # noqa: BLE001 - panel tidak boleh menggagalkan API
    panel = None
    PANEL_ADA = False
    print(f"[panel] gagal dipasang: {_exc_panel}", flush=True)


# =====================================================================
# DASHBOARD WEB (pantau + edit, login token admin)
# =====================================================================
@app.get("/dashboard/masuk", response_class=HTMLResponse)
async def web_login_form(request: Request):
    import dashboard_web as w
    return HTMLResponse(w.halaman_login())


@app.post("/dashboard/masuk")
async def web_login_proses(request: Request, token: str = Form(...)):
    """Satu gerbang: token dashboard (ADMIN_TOKEN) atau token panel lama."""
    import secrets as _sec
    import dashboard_web as w
    token = (token or "").strip()
    sah = w.cocok_token(token)
    if not sah:
        tok_panel = os.getenv("PANEL_TOKEN") or ""
        sah = bool(PANEL_ADA and tok_panel and _sec.compare_digest(token, tok_panel))
    if not sah:
        return HTMLResponse(w.halaman_login("Token salah."), status_code=401)
    tok = w.buat_sesi()
    resp = RedirectResponse("/dashboard", status_code=303)
    resp.set_cookie(w.COOKIE, tok, httponly=True, samesite="lax", max_age=8 * 3600)
    # sekalian buka kunci panel (sub-menu) di peramban yang sama
    if PANEL_ADA:
        try:
            tok_p = _sec.token_urlsafe(24)
            panel.SESI[tok_p] = _jam.time() + 8 * 3600
            resp.set_cookie(panel.COOKIE, tok_p, httponly=True, samesite="lax",
                            max_age=8 * 3600)
        except Exception:  # noqa: BLE001
            pass
    return resp


@app.get("/dashboard/keluar")
async def web_logout(request: Request):
    import dashboard_web as w
    if PANEL_ADA:
        try:
            panel.SESI.pop(request.cookies.get(panel.COOKIE, ""), None)
        except Exception:  # noqa: BLE001
            pass
    resp = RedirectResponse("/dashboard/masuk", status_code=303)
    resp.delete_cookie(w.COOKIE)
    if PANEL_ADA:
        resp.delete_cookie(panel.COOKIE)
    return resp


@app.get("/panel", include_in_schema=False)
async def panel_ke_dashboard():
    """Panel hanya dibuka lewat dashboard (satu gerbang login)."""
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/dashboard", response_class=HTMLResponse)
async def web_ringkasan(request: Request):
    import dashboard_web as w
    return w.dashboard_ringkasan(request)


@app.get("/dashboard/karyawan", response_class=HTMLResponse)
async def web_karyawan(request: Request):
    import dashboard_web as w
    return w.dashboard_karyawan(request)


@app.get("/dashboard/lembur", response_class=HTMLResponse)
async def web_lembur(request: Request):
    import dashboard_web as w
    return w.dashboard_lembur(request)


@app.get("/dashboard/kasbon", response_class=HTMLResponse)
async def web_kasbon(request: Request):
    import dashboard_web as w
    return w.dashboard_kasbon(request)


def _redir_kasbon(pesan: "tuple[str, str] | None" = None) -> RedirectResponse:
    from urllib.parse import quote
    url = "/dashboard/kasbon"
    if pesan:
        jenis, isi = pesan
        url += f"?{jenis}={quote(isi)}"
    return RedirectResponse(url, status_code=303)


@app.post("/dashboard/kasbon/tambah")
async def web_kasbon_tambah(request: Request, emp_id: str = Form(""),
                            nominal: str = Form(""), keterangan: str = Form("")):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    digits = "".join(ch for ch in (nominal or "") if ch.isdigit())
    if not (emp_id or "").strip():
        return _redir_kasbon(("err", "Pilih karyawan dulu."))
    if not digits or int(digits) <= 0:
        return _redir_kasbon(("err", "Nominal kasbon tidak valid — isi angka lebih dari 0."))
    ok, pesan, _ = db.tambah_kasbon_manual(emp_id.strip(), int(digits),
                                           (keterangan or "").strip(), "dashboard")
    bersih = pesan.replace("<b>", "").replace("</b>", "")
    return _redir_kasbon(("ok" if ok else "err", bersih))


@app.post("/dashboard/karyawan/bonus")
async def web_karyawan_bonus(request: Request, emp_id: str = Form(""),
                             mode: str = Form("tambah"), nominal: str = Form(""),
                             keterangan: str = Form("")):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)

    def balik(pesan):
        from urllib.parse import quote
        jenis, isi = pesan
        return RedirectResponse(f"/dashboard/karyawan?{jenis}={quote(isi)}", status_code=303)

    emp_id = (emp_id or "").strip()
    if not emp_id or not db.get_employee_by_id(emp_id):
        return balik(("err", "Karyawan tidak ditemukan."))
    digits = "".join(ch for ch in (nominal or "") if ch.isdigit())
    asli_minus = (nominal or "").strip().startswith("-")
    if not digits:
        return balik(("err", "Nominal bonus tidak valid — isi angka."))
    nilai = int(digits)
    catatan = (keterangan or "").strip()

    if mode == "set":
        ok, pesan = db.set_bonus_manual(emp_id, nilai, catatan)
    elif mode == "kurang":
        ok, pesan = db.tambah_bonus_manual(emp_id, -nilai, catatan)
    else:
        ok, pesan = db.tambah_bonus_manual(emp_id, nilai, catatan)
    bersih = (pesan.replace("<b>", "").replace("</b>", "")
                   .replace("<i>", "").replace("</i>", ""))
    return balik(("ok" if ok else "err", bersih))


@app.post("/dashboard/kasbon/ubah")
async def web_kasbon_ubah(request: Request, id: str = Form(...),
                          nominal: str = Form(""), keterangan: str = Form("")):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    try:
        kid = int(id)
    except (TypeError, ValueError):
        return _redir_kasbon(("err", "ID kasbon tidak valid."))

    nominal = (nominal or "").strip()
    amount = None
    if nominal:
        digits = "".join(ch for ch in nominal if ch.isdigit())
        if not digits or int(digits) <= 0:
            return _redir_kasbon(("err", "Nominal kasbon tidak valid — isi angka lebih dari 0."))
        amount = int(digits)

    ok, pesan = db.ubah_kasbon(kid, amount=amount, reason=(keterangan or "").strip())
    bersih = pesan.replace("<b>", "").replace("</b>", "")
    return _redir_kasbon(("ok" if ok else "err", bersih))


@app.post("/dashboard/kasbon/hapus")
async def web_kasbon_hapus(request: Request, id: str = Form(...)):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    ok, pesan = db.hapus_kasbon(id)
    return _redir_kasbon(("ok" if ok else "err", pesan))


@app.get("/dashboard/toko", response_class=HTMLResponse)
async def web_toko(request: Request):
    import dashboard_web as w
    return w.dashboard_toko(request)


@app.get("/dashboard/aturan", response_class=HTMLResponse)
async def web_aturan(request: Request):
    import dashboard_web as w
    return w.dashboard_aturan(request)


def _redir_karyawan(pesan: "tuple[str, str] | None" = None) -> RedirectResponse:
    from urllib.parse import quote
    url = "/dashboard/karyawan"
    if pesan:
        jenis, isi = pesan
        url += f"?{jenis}={quote(isi)}"
    return RedirectResponse(url, status_code=303)


@app.post("/dashboard/karyawan/tambah")
async def web_karyawan_tambah(request: Request, emp_id: str = Form(...),
                              nama: str = Form(...), tipe: str = Form("bulanan"),
                              jadwal: str = Form("1"), gaji: str = Form("0"),
                              peran: str = Form("karyawan"), telegram: str = Form("")):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    kode = db.valid_emp_id(emp_id)
    if not kode:
        return _redir_karyawan(("err", "ID tidak valid: 2-20 karakter, huruf/angka/-/_/."))
    nama = (nama or "").strip()
    if len(nama) < 2:
        return _redir_karyawan(("err", "Nama karyawan terlalu pendek."))
    tg = "".join(ch for ch in telegram if ch.isdigit()) or None
    digits = "".join(ch for ch in gaji if ch.isdigit()) or "0"
    ts = db.now_str()
    with db.get_conn() as c:
        if c.execute("SELECT 1 FROM employees WHERE emp_id=?", (kode,)).fetchone():
            return _redir_karyawan(("err", f"ID {kode} sudah dipakai. Pakai ID lain."))
        if tg and c.execute("SELECT 1 FROM employees WHERE telegram_id=?", (int(tg),)).fetchone():
            return _redir_karyawan(("err", f"Telegram ID {tg} sudah terhubung ke karyawan lain."))
        c.execute(
            """INSERT INTO employees (emp_id, full_name, telegram_id, role, salary_type,
               salary_schedule, base_salary, bonus_balance, is_active, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,0,1,?,?)""",
            (kode, nama, int(tg) if tg else None,
             "admin" if peran == "admin" else "karyawan",
             "mingguan" if tipe == "mingguan" else "bulanan",
             jadwal.strip() or "1", int(digits), ts, ts),
        )
        c.commit()
    return _redir_karyawan(("ok", f"Karyawan {nama} ditambahkan dengan ID {kode}."))


def _sync_slip_draft_web(emp_id: str) -> None:
    """Slip gaji DRAFT ikut gaji pokok terbaru saat gaji diubah dari dashboard."""
    try:
        emp = db.get_employee_by_id(emp_id) or {}
        gaji_baru = int(emp.get("base_salary") or 0)
        with db.get_conn() as c:
            rows = c.execute("SELECT * FROM payrolls WHERE emp_id = ? AND accept_status = 'draft'",
                             (emp_id,)).fetchall()
            for r in rows:
                if int(r["base_salary"] or 0) == gaji_baru:
                    continue
                bonus = int(r["total_bonus"] or 0)
                lembur = int(r["total_lembur"] or 0) if "total_lembur" in r.keys() else 0
                kasbon = int(c.execute(
                    "SELECT COALESCE(SUM(amount),0) AS t FROM cash_advances "
                    "WHERE emp_id = ? AND status = 'approved'", (emp_id,)).fetchone()["t"] or 0)
                potongan = min(int(r["total_kasbon"] or 0), gaji_baru if gaji_baru > 0 else 0)
                potongan = min(potongan, kasbon)
                c.execute("UPDATE payrolls SET base_salary = ?, total_kasbon = ?, "
                          "kasbon_potong = ?, net_salary = ? WHERE id = ?",
                          (gaji_baru, potongan, str(potongan),
                           gaji_baru + bonus + lembur - potongan, r["id"]))
            c.commit()
    except Exception as exc:  # noqa: BLE001 - jangan gagalkan simpan data karyawan
        print(f"[slip] gagal sinkron draft {emp_id}: {exc}", flush=True)


@app.post("/dashboard/karyawan/simpan")
async def web_karyawan_simpan(request: Request, emp_id_lama: str = Form(...),
                              emp_id: str = Form(...), nama: str = Form(...),
                              tipe: str = Form("bulanan"), jadwal: str = Form("1"),
                              gaji: str = Form("0"), peran: str = Form("karyawan"),
                              telegram: str = Form(""), aktif: str = Form("1")):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    lama = (emp_id_lama or "").strip()
    if not db.get_employee_by_id(lama):
        return _redir_karyawan(("err", f"Karyawan {lama} tidak ditemukan."))
    nama = (nama or "").strip()
    if len(nama) < 2:
        return _redir_karyawan(("err", "Nama karyawan terlalu pendek."))
    tg = "".join(ch for ch in telegram if ch.isdigit()) or None
    digits = "".join(ch for ch in gaji if ch.isdigit()) or "0"
    with db.get_conn() as c:
        if tg:
            lain = c.execute("SELECT emp_id FROM employees WHERE telegram_id=?", (int(tg),)).fetchone()
            if lain and lain["emp_id"] != lama:
                return _redir_karyawan(("err", f"Telegram ID {tg} sudah dipakai {lain['emp_id']}."))
        c.execute(
            """UPDATE employees SET full_name=?, telegram_id=?, role=?, salary_type=?,
               salary_schedule=?, base_salary=?, is_active=?, updated_at=? WHERE emp_id=?""",
            (nama, int(tg) if tg else None, "admin" if peran == "admin" else "karyawan",
             "mingguan" if tipe == "mingguan" else "bulanan", jadwal.strip() or "1",
             int(digits), 1 if aktif == "1" else 0, db.now_str(), lama),
        )
        c.commit()
    _sync_slip_draft_web(lama)
    kode = db.valid_emp_id(emp_id)
    if not kode:
        return _redir_karyawan(("err", "Data tersimpan, tapi ID baru tidak valid — ID tidak diubah."))
    if kode != lama:
        ok, pesan = db.rename_emp_id(lama, kode)
        if not ok:
            return _redir_karyawan(("err", f"Data tersimpan, tapi ID gagal diubah: {pesan}"))
        return _redir_karyawan(("ok", f"Data {nama} tersimpan, {pesan}"))
    return _redir_karyawan(("ok", f"Data {nama} ({kode}) tersimpan."))


@app.post("/dashboard/karyawan/nama")
async def web_karyawan_nama(request: Request, emp_id: str = Form(...), nama: str = Form(...)):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    with db.get_conn() as c:
        c.execute("UPDATE employees SET full_name=?, updated_at=? WHERE emp_id=?",
                  (nama.strip(), db.now_str(), emp_id))
        c.commit()
    return RedirectResponse("/dashboard/karyawan", status_code=303)


@app.post("/dashboard/karyawan/gaji")
async def web_karyawan_gaji(request: Request, emp_id: str = Form(...), tipe: str = Form("bulanan"),
                            jadwal: str = Form("1"), gaji: str = Form("0")):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    digits = "".join(ch for ch in gaji if ch.isdigit()) or "0"
    with db.get_conn() as c:
        c.execute("""UPDATE employees SET salary_type=?, salary_schedule=?, base_salary=?,
                     updated_at=? WHERE emp_id=?""",
                  (tipe, jadwal.strip(), int(digits), db.now_str(), emp_id))
        c.commit()
    _sync_slip_draft_web(emp_id)
    return RedirectResponse("/dashboard/karyawan", status_code=303)


@app.post("/dashboard/toko/simpan")
async def web_toko_simpan(request: Request, kode: str = Form(...), nama: str = Form(...),
                          url: str = Form(...), ip: str = Form("")):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    db.save_shop(kode, nama, url, ip_ranges=ip.replace(" ", ""))
    return RedirectResponse("/dashboard/toko", status_code=303)


@app.post("/dashboard/aturan/simpan")
async def web_aturan_simpan(request: Request, cutoff: str = Form(...), early: str = Form(...),
                            first: str = Form(...)):
    import dashboard_web as w
    if not w._cek_sesi(request):
        return RedirectResponse("/dashboard/masuk", status_code=303)
    e = "".join(ch for ch in early if ch.isdigit()) or "0"
    f = "".join(ch for ch in first if ch.isdigit()) or "0"
    db.update_bonus_rules(cutoff.strip(), int(e), int(f))
    return RedirectResponse("/dashboard/aturan", status_code=303)
