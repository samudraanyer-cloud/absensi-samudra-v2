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


def _ip_agen(request: Request) -> str:
    """IP asli box agen toko, BUKAN IP HP karyawan.

    Uvicorn (proxy_headers default True) menimpa request.client dengan nilai
    header X-Forwarded-For. Agen toko mengirim XFF berisi IP HP, sehingga
    request.client.host menjadi IP HP -- itu yang membuat pemeriksaan
    "agen tidak dikenal" gagal. Kalau ada header khusus agen, IP asli diambil
    dari scope ASGI (server/client sebelum ditimpa) atau dari header
    X-Shop-Agent-IP yang dikirim agen sendiri.
    """
    khusus = (request.headers.get("x-shop-agent-ip") or "").strip()
    if khusus:
        return khusus
    # scope["client"] = pasangan (host, port) dari soket TCP.
    klien = (request.scope or {}).get("client") or None
    if klien:
        try:
            return str(klien[0])
        except (IndexError, TypeError):
            pass
    return request.client.host if request.client else ""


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
            return _kartu(
                "Absensi Ditolak",
                f"<p>IP Anda <code>{client_ip}</code> bukan jaringan "
                f"<b>{pilihan['shop_name']}</b>.</p>"
                "<p>Sambungkan HP ke <b>WiFi toko</b> lalu ulangi.</p>",
                403, "🔴")
        shop = pilihan
    else:
        shop = db.cari_toko_dari_ip(client_ip)
        if not shop:
            return _kartu(
                "Absensi Ditolak",
                f"<p>IP Anda <code>{client_ip}</code> tidak terdeteksi di jaringan "
                "toko mana pun.</p>"
                "<p>Absen hanya sah bila HP terhubung ke <b>WiFi toko</b> "
                "(bukan data seluler).</p>",
                403, "🔴")

    catatan = f"ip {client_ip}" + (f", agen {agen}" if agen else "")
    ok, msg, detail = db.catat_absen_dari_lokasi_detail(emp_id, shop["shop_code"], catatan)
    if not ok or not detail:
        return _kartu(
            "Absensi Ditolak",
            f"<p>{msg}</p><p>Toko: <b>{shop['shop_name']}</b></p>",
            400, "🔴")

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
    return _kartu(
        "Absensi Berhasil",
        f"<p class='nama'>{detail['full_name']}</p>"
        f"<p>ID: <code>{detail['emp_id']}</code> · Toko: <b>{shop['shop_name']}</b></p>"
        f"<p class='jam'>{detail['check_in_time']} WIB</p>"
        f"<p>{bonus_text}</p>"
        f"<p class='kecil'>Terverifikasi dari IP {client_ip}</p>"
        "<p class='kecil'>Silakan kembali ke Telegram.</p>",
        200, "✅")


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
            "<meta name='viewport' content='width=device-width,initial-scale=1,maximum-scale=2'>"
            "<title>Absensi</title><style>"
            "body{font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;"
            "background:#f4f7fb;margin:0;padding:20px;color:#0f2033;"
            "-webkit-text-size-adjust:100%}"
            ".k{max-width:460px;margin:6vh auto;background:#fff;border:1px solid #e2e8f0;"
            "border-radius:18px;padding:26px 22px;box-shadow:0 8px 26px #0f20331a}"
            "h3{margin:0 0 14px;font-size:23px;line-height:1.25;font-weight:800}"
            "p{margin:10px 0;line-height:1.6;font-size:17px}"
            ".nama{font-size:24px;font-weight:800;margin:2px 0 6px;color:#0f2033}"
            ".jam{font-size:22px;font-weight:800;color:#0d7a63}"
            ".kecil{color:#607085;font-size:13.5px}"
            "code{background:#eef2f7;padding:2px 6px;border-radius:6px;font-size:15px}"
            "@media(max-width:420px){body{padding:14px}"
            ".k{margin:3vh auto;padding:22px 18px;border-radius:16px}"
            "h3{font-size:21px}p{font-size:16.5px}.nama{font-size:22px}.jam{font-size:20px}}"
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
    # IP HP karyawan: HANYA untuk catatan, bukan untuk mengenali agen.
    ip_klien = (request.headers.get("x-shop-client-ip") or "").strip() or (
        request.client.host if request.client else ""
    )
    # IP AGEN diambil dari TCP asli (X-Forwarded-For diabaikan), supaya IP HP
    # tidak dianggap sebagai IP agen.
    ip_agen = _ip_agen(request)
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
async def endpoint_absen_tes(request: Request, emp_id: str, toko: str | None = None):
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
    ip_agen = _ip_agen(request)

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

    # `toko` boleh kosong (tautan lama / bookmark): tebak dari IP pengirim.
    # Tanpa cadangan ini, setiap tautan yang tidak membawa kode toko dijawab
    # 422 "Field required" dan pemilik membaca itu sebagai "absen gagal".
    if not toko:
        ip_tebak = ((request.headers.get("x-shop-client-ip") or "").strip()
                    or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
                    or (request.client.host if request.client else ""))
        tebakan = db.cari_toko_dari_ip(ip_tebak) if ip_tebak else None
        if not tebakan:
            return kartu(
                "Toko belum ditentukan",
                f"<p>Alamat ini tidak menyebut toko, dan IP Anda "
                f"<code>{ip_tebak or '-'}</code> tidak cocok dengan jaringan toko mana pun.</p>"
                "<p>Buka menu 📍 Absen di bot, lalu tekan tombol <b>Test</b> milik "
                "toko tempat Anda berada.</p>",
                400, "⚠️")
        toko = tebakan["shop_code"]

    shop = db.get_shop(toko)
    if not shop:
        return kartu("Toko tidak dikenal",
                     f"<p>Kode: <code>{toko}</code></p>", 400, "⚠️")

    penanda = (shop.get("ip_ranges") or "").strip()

    if not agent:
        # Toko pusat tidak memakai agen: HP absen langsung ke server ini.
        # Uji hanya boleh jalan bila IP klien memang jaringan toko tersebut.
        ip_direct = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() \
            or (request.client.host if request.client else "")
        if ip_direct in ("127.0.0.1", "::1") or db.ip_di_lokasi(ip_direct, shop):
            agent = "langsung"          # lanjut ke pemeriksaan di bawah
        else:
            return kartu(
                "Uji tidak bisa dijalankan",
                f"<p>IP Anda <code>{ip_direct}</code> bukan jaringan "
                f"<b>{shop['shop_name']}</b>.</p>"
                "<p>Buka menu 📍 Absen di bot, lalu pilih <b>Uji Absen</b>.</p>",
                403, "🔴")

    if penanda and agent != "langsung" and not db.ip_di_lokasi(ip_agen, shop):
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
# SETUP WIZARD (pemasangan awal + panel konfigurasi .env)
# =====================================================================
try:
    import setup_wizard as wizard
    app.include_router(wizard.router)
    SETUP_ADA = True
except Exception as _exc_setup:  # noqa: BLE001 - wizard tidak boleh menggagalkan API
    wizard = None
    SETUP_ADA = False
    print(f"[setup] gagal dipasang: {_exc_setup}", flush=True)


# =====================================================================
# DASHBOARD WEB (pantau + edit, login token admin)
# =====================================================================
@app.get("/dashboard/masuk", response_class=HTMLResponse)
async def web_login_form(request: Request):
    import dashboard_web as w
    return HTMLResponse(w.halaman_login())


@app.post("/dashboard/masuk")
async def web_login_proses(request: Request, token: str = Form(""),
                            sandi: str = Form("")):
    """Satu gerbang: sandi dashboard (ADMIN_PASS) atau sandi panel lama."""
    import secrets as _sec
    import dashboard_web as w
    token = (sandi or token or "").strip()
    sah = w.cocok_token(token)
    if not sah:
        tok_panel = os.getenv("PANEL_TOKEN") or ""
        sah = bool(PANEL_ADA and tok_panel and _sec.compare_digest(token, tok_panel))
    if not sah:
        return HTMLResponse(w.halaman_login("Sandi salah."), status_code=401)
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
async def panel_ke_sistem():
    """Panel teknis tidak dipakai lagi: arahkan ke halaman Sistem."""
    return RedirectResponse("/sistem", status_code=303)


@app.get("/sistem", include_in_schema=False)
async def sistem_root():
    """Alias halaman Sistem (sebelumnya /panel/sistem)."""
    return RedirectResponse("/panel/sistem", status_code=303)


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
async def web_kasbon_tambah(request: Request):
    """Dinonaktifkan: Kasbon dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Kasbon sekarang lewat bot Telegram", status_code=303)

@app.post("/dashboard/karyawan/bonus")
async def web_karyawan_bonus(request: Request):
    """Dinonaktifkan: Bonus karyawan dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Bonus karyawan sekarang lewat bot Telegram", status_code=303)

@app.post("/dashboard/kasbon/ubah")
async def web_kasbon_ubah(request: Request):
    """Dinonaktifkan: Kasbon dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Kasbon sekarang lewat bot Telegram", status_code=303)

@app.post("/dashboard/kasbon/hapus")
async def web_kasbon_hapus(request: Request):
    """Dinonaktifkan: Kasbon dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Kasbon sekarang lewat bot Telegram", status_code=303)

@app.get("/dashboard/toko", response_class=HTMLResponse)
async def web_toko(request: Request):
    import dashboard_web as w
    return w.dashboard_toko(request)


@app.get("/dashboard/aturan", response_class=HTMLResponse)
async def web_aturan(request: Request):
    import dashboard_web as w
    return w.dashboard_aturan(request)


@app.get("/dashboard/slip", response_class=HTMLResponse)
async def web_slip(request: Request):
    import dashboard_web as w
    return w.dashboard_slip(request)


@app.get("/dashboard/slip/pdf")
async def web_slip_pdf_get(request: Request, emp: str = "", periode: str = "",
                           lembar: str = "pdf", catatan: str = ""):
    import dashboard_web as w
    return w.dashboard_slip_pdf(request, emp=emp, periode=periode,
                                lembar=lembar, catatan=catatan)


@app.post("/dashboard/slip/pdf")
async def web_slip_pdf_post(request: Request, emp: str = Form(""),
                            periode: str = Form(""), lembar: str = Form("pdf"),
                            catatan: str = Form("")):
    import dashboard_web as w
    return w.dashboard_slip_pdf(request, emp=emp, periode=periode,
                                lembar=lembar, catatan=catatan)


def _redir_karyawan(pesan: "tuple[str, str] | None" = None) -> RedirectResponse:
    from urllib.parse import quote
    url = "/dashboard/karyawan"
    if pesan:
        jenis, isi = pesan
        url += f"?{jenis}={quote(isi)}"
    return RedirectResponse(url, status_code=303)


@app.post("/dashboard/karyawan/tambah")
async def web_karyawan_tambah(request: Request):
    """Dinonaktifkan: Tambah karyawan dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Tambah karyawan sekarang lewat bot Telegram", status_code=303)

@app.post("/dashboard/karyawan/simpan")
async def web_karyawan_simpan(request: Request):
    """Dinonaktifkan: Data karyawan dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Data karyawan sekarang lewat bot Telegram", status_code=303)

@app.post("/dashboard/karyawan/nama")
async def web_karyawan_nama(request: Request):
    """Dinonaktifkan: Nama karyawan dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Nama karyawan sekarang lewat bot Telegram", status_code=303)

@app.post("/dashboard/karyawan/gaji")
async def web_karyawan_gaji(request: Request):
    """Dinonaktifkan: Gaji karyawan dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Gaji karyawan sekarang lewat bot Telegram", status_code=303)

@app.post("/dashboard/toko/simpan")
async def web_toko_simpan(request: Request):
    """Dinonaktifkan: Toko dikelola lewat bot Telegram."""
    return RedirectResponse(
        "/dashboard?info=" + "Toko sekarang lewat bot Telegram", status_code=303)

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
