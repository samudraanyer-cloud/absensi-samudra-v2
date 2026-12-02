#!/bin/bash
# ======================================================================
#  pemasangan-cabang.sh — Pasang box absensi cabang dari NOL (Armbian).
#
#  Pemakaian (di box cabang yang baru, sebagai root):
#     bash pemasangan-cabang.sh TOKO3 100.64.43.50
#        argumen 1 = KODE TOKO (harus sama dengan nama toko di dashboard)
#        argumen 2 = IP Tailscale server pusat (opsional, default 100.64.43.50)
#
#  Yang dikerjakan (10 langkah):
#    1. Cek sistem & arsitektur
#    2. Pasang paket dasar (curl, ssh, python3)
#    3. Pasang Tailscale
#    4. Hidupkan SSH (root) supaya pusat bisa masuk
#    5. Install agen toko (shop_agent.py)
#    6. Buat layanan shop-agent
#    7. Jalankan & uji agen lokal
#    8. Uji jalur ke server pusat
#    9. Tampilkan IP LAN + IP Tailscale (untuk didaftarkan di pusat)
#   10. Ringkasan akhir
#
#  Skrip ini AMAN dijalankan ulang (idempoten) dan tidak menyimpan data
#  absen apa pun: box cabang hanya jembatan penerus.
# ======================================================================
set -uo pipefail

KODE="${1:-}"
PUSAT="${2:-100.64.43.50}"
PORT="${LISTEN_PORT:-8000}"

HIJAU=$'\033[32m'; MERAH=$'\033[31m'; KUNING=$'\033[33m'; TEBAL=$'\033[1m'; NOL=$'\033[0m'
langkah() { echo; echo "${TEBAL}[$1/10] $2${NOL}"; }
ok()      { echo "  ${HIJAU}✔${NOL} $*"; }
gagal()   { echo "  ${MERAH}✘${NOL} $*"; }
info()    { echo "  ${KUNING}•${NOL} $*"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "${MERAH}Jalankan sebagai root: sudo bash $0 KODE_TOKO${NOL}"; exit 1
fi
# Kode cabang otomatis: tanya server pusat berdasarkan IP box ini.
if [ -z "$KODE" ]; then
  IPS="$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | paste -sd, -)"
  info "Kode toko tidak diberikan — menanyakan ke pusat (IP: ${IPS:-tidak terbaca})…"
  JAWAB="$(curl -fsS --max-time 12 "http://$PUSAT:$PORT/setup/kode-cabang?ip=$IPS" 2>/dev/null)"
  KODE="$(printf '%s' "$JAWAB" | sed -n 's/.*"kode": *"\([A-Z0-9_-]*\)".*/\1/p')"
  if [ -z "$KODE" ]; then
    echo "${MERAH}Kode cabang tidak bisa ditentukan otomatis.${NOL}"
    echo "  Jawaban pusat: ${JAWAB:-tidak ada jawaban}"
    echo
    echo "  Tambahkan box ini di wizard pusat (Langkah 3 -> + Tambah cabang),"
    echo "  isi IP LAN box dan IP Tailscale box, lalu jalankan ulang skrip."
    echo "  Atau sebutkan kodenya: bash $0 TOKO3 $PUSAT"
    exit 1
  fi
  ok "Terdeteksi sebagai cabang: ${TEBAL}$KODE${NOL}"
fi
KODE="$(echo "$KODE" | tr '[:lower:]' '[:upper:]')"
case "$KODE" in
  TOKO1|PUSAT)
    echo "PERINGATAN: $KODE biasanya kode toko PUSAT, bukan cabang."
    echo "Isi dengan kode CABANG (mis. TOKO2 / TOKO3) sesuai daftar di wizard."
    ;;
esac

echo "${TEBAL}=== Pasang box absensi cabang: $KODE ===${NOL}"
echo "Server pusat : http://$PUSAT:$PORT"
echo "Port lokal   : $PORT"

# ----------------------------------------------------------------------
langkah 1 "Cek sistem"
ARSI="$(uname -m)"
info "OS     : $(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME" || uname -s)"
info "Mesin  : $ARSI"
info "Host   : $(hostname)"
case "$ARSI" in
  aarch64|arm64|x86_64|armv7l) ok "Arsitektur didukung" ;;
  *) gagal "Arsitektur $ARSI belum diuji — lanjutkan dengan hati-hati" ;;
esac
if ! . /etc/os-release 2>/dev/null || [ "${ID:-}" != "ubuntu" ]; then
  info "Bukan Ubuntu/Debian — perintah paket mungkin perlu disesuaikan"
else
  ok "Distribusi Debian/Ubuntu terdeteksi"
fi

# ----------------------------------------------------------------------
langkah 2 "Pasang paket dasar (curl, openssh, python3)"
export DEBIAN_FRONTEND=noninteractive
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -qq >/dev/null 2>&1 || info "apt update gagal (lanjut)"
  apt-get install -y -qq curl openssh-server openssh-client python3 ca-certificates \
      >/dev/null 2>&1 && ok "Paket dasar terpasang" || gagal "Sebagian paket gagal dipasang"
else
  gagal "apt-get tidak ada — pasang manual: curl, openssh-server, python3"
fi

# ----------------------------------------------------------------------
langkah 3 "Pasang Tailscale"
if command -v tailscale >/dev/null 2>&1; then
  ok "Tailscale sudah ada: $(tailscale version 2>/dev/null | head -1)"
else
  info "Menambah repo Tailscale & memasang…"
  CODENAME="$(. /etc/os-release && echo "${VERSION_CODENAME:-jammy}")"
  curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${CODENAME}.noarmor.gpg" \
    | tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null 2>&1
  curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${CODENAME}.tailscale-keyring.list" \
    | tee /etc/apt/sources.list.d/tailscale.list >/dev/null 2>&1
  apt-get update -qq >/dev/null 2>&1
  apt-get install -y -qq tailscale >/dev/null 2>&1 \
    && ok "Tailscale terpasang: $(tailscale version 2>/dev/null | head -1)" \
    || gagal "Tailscale gagal dipasang"
fi
systemctl enable --now tailscaled >/dev/null 2>&1 && ok "Layanan tailscaled aktif"
TS_IP="$(tailscale ip -4 2>/dev/null | head -1)"
if [ -n "$TS_IP" ]; then
  ok "Sudah login Tailscale: $TS_IP"
else
  info "Belum login Tailscale. Jalankan perintah ini lalu ulangi skrip:"
  echo "     ${TEBAL}tailscale up --accept-routes${NOL}"
  echo "     (buka tautan yang muncul, login dengan akun yang sama seperti pusat)"
fi

# ----------------------------------------------------------------------
langkah 4 "Hidupkan SSH (agar server pusat bisa memeriksa box ini)"
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config 2>/dev/null
sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config 2>/dev/null
mkdir -p /root/.ssh && chmod 700 /root/.ssh
touch /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys
systemctl enable --now ssh >/dev/null 2>&1 || systemctl enable --now sshd >/dev/null 2>&1
systemctl restart ssh >/dev/null 2>&1 || systemctl restart sshd >/dev/null 2>&1
if ss -lnt 2>/dev/null | grep -q ':22 '; then
  ok "SSH aktif di port 22"
else
  gagal "SSH belum aktif — cek: systemctl status ssh"
fi

# ----------------------------------------------------------------------
langkah 5 "Pasang agen toko"
mkdir -p /opt/shop-agent
if [ -f /opt/shop-agent/shop_agent.py ]; then
  ok "Agen sudah ada (dipakai ulang)"
else
  cat > /opt/shop-agent/shop_agent.py <<'AGEN'
#!/usr/bin/env python3
"""Agen absensi untuk box Armbian Tailscale di tiap toko.

Kenapa perlu agen ini?
  Kalau HP karyawan membuka IP Tailscale box absen (100.64.43.50), server absen
  hanya melihat IP Tailscale HP -- MAC address tidak mungkin dibaca dari sana.
  Agen ini jalan DI DALAM jaringan toko, jadi ia bisa membaca MAC HP dari tabel
  ARP lokal (ip neigh), lalu meneruskannya ke server absen lewat header khusus.

Cara pakai di box Armbian toko:
  SERVER_URL=http://100.64.43.50:8000 LISTEN_PORT=8000 python3 shop_agent.py

Lalu tombol absen di bot diarahkan ke http://<ip-lan-agen>:8000/api/absen?emp_id=...
Agen meneruskan ke server absen beserta MAC hasil bacaan lokal.
"""
import http.client
import os
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SERVER_URL = os.getenv("SERVER_URL", "http://100.64.43.50:8000").rstrip("/")
# Kode toko ini di server absen (harus sama dengan "Toko Absen" di Dashboard Admin).
SHOP_CODE = os.getenv("SHOP_CODE", "").strip().upper()
LISTEN_HOST = os.getenv("LISTEN_HOST", "0.0.0.0")
LISTEN_PORT = int(os.getenv("LISTEN_PORT", "8000"))
AGENT_NAME = os.getenv("AGENT_NAME", os.uname().nodename)


def normalize_mac(mac: str) -> str:
    return mac.strip().upper().replace("-", ":")


def mac_dari_ip(ip: str):
    """Baca MAC milik ip dari tabel ARP/neighbor lokal."""
    try:
        with open("/proc/net/arp", "r", encoding="utf-8") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[0] == ip:
                    mac = normalize_mac(parts[3])
                    if mac != "00:00:00:00:00:00":
                        return mac
    except OSError:
        pass
    try:
        out = subprocess.run(["ip", "neigh", "show", ip], capture_output=True, text=True, timeout=5).stdout
        for token in out.replace("\n", " ").split():
            if len(token) == 17 and token.count(":") == 5:
                mac = normalize_mac(token)
                if mac != "00:00:00:00:00:00":
                    return mac
    except Exception:
        pass
    return None


def _baca(p: str) -> str:
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:  # noqa: BLE001
        return ""


def _baca_int(p: str, bawaan: int = 0) -> int:
    v = _baca(p)
    if not v:
        return bawaan
    try:
        return int(v)
    except ValueError:
        try:
            return int(float(v))
        except ValueError:
            return bawaan


def _cpu_persen(jeda: float = 0.20):
    """Beban CPU dari selisih /proc/stat (baca 2x)."""
    def ambil():
        baris = _baca("/proc/stat").splitlines()[0].split()
        n = [int(x) for x in baris[1:]]
        total = sum(n)
        idle = n[3] + (n[4] if len(n) > 4 else 0)
        return total, idle
    try:
        t1, i1 = ambil()
        import time as _t
        _t.sleep(jeda)
        t2, i2 = ambil()
        dt, di = t2 - t1, i2 - i1
        if dt <= 0:
            return None
        return round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1)
    except Exception:  # noqa: BLE001
        return None


def _suhu():
    for p in ("/sys/class/thermal/thermal_zone0/temp",
              "/sys/class/hwmon/hwmon0/temp1_input",
              "/sys/class/hwmon/hwmon1/temp1_input"):
        n = _baca_int(p, -1)
        if 1000 <= n <= 150000:
            return round(n / 1000.0, 1)
    return None


def _ram():
    d = {}
    for baris in _baca("/proc/meminfo").splitlines():
        b = baris.split(":")
        if len(b) == 2:
            d[b[0]] = b[1].strip()
    def kb(k):
        v = d.get(k, "0 kB").split()[0]
        return int(v) if v.isdigit() else 0
    total = kb("MemTotal")
    tersedia = kb("MemAvailable") or kb("MemFree")
    return {"total_kb": total, "tersedia_kb": tersedia,
            "dipakai_kb": max(0, total - tersedia),
            "persen": round((max(0, total - tersedia) / total * 100.0), 1) if total else 0.0}


def _disk():
    try:
        st = os.statvfs("/")
        total = st.f_blocks * st.f_frsize
        bebas = st.f_bavail * st.f_frsize
        dipakai = total - st.f_bfree * st.f_frsize
        return {"total": total, "bebas": bebas,
                "persen": round((dipakai / total * 100.0), 1) if total else 0.0}
    except Exception:  # noqa: BLE001
        return {"total": 0, "bebas": 0, "persen": 0.0}


def _uptime() -> str:
    try:
        up = float(_baca("/proc/uptime").split()[0])
    except Exception:  # noqa: BLE001
        return "-"
    hari, sisa = divmod(int(up), 86400)
    jam, sisa2 = divmod(sisa, 3600)
    menit = sisa2 // 60
    return (f"{hari}h {jam}j" if hari else (f"{jam}j {menit}m" if jam else f"{menit}m"))


def _ip_lokal():
    """IP perangkat ini (tanpa perintah eksternal)."""
    import fcntl
    import socket
    import struct
    hasil = []
    try:
        nama_if = sorted(os.listdir("/sys/class/net"))
    except Exception:  # noqa: BLE001
        return hasil
    dipakai = set()
    for baris in _baca("/proc/net/route").splitlines()[1:]:
        b = baris.split()
        if len(b) >= 8 and b[1] == "00000000" and b[0]:
            dipakai.add(b[0])
    for nama in nama_if:
        if nama == "lo":
            continue
        s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            paket = struct.pack("256s", nama[:15].encode())
            ip = socket.inet_ntoa(fcntl.ioctl(s_.fileno(), 0x8915, paket)[20:24])
        except Exception:  # noqa: BLE001
            ip = ""
        finally:
            s_.close()
        if not ip:
            continue
        if nama == "tailscale0":
            jenis = "Tailscale"
        elif os.path.isdir(f"/sys/class/net/{nama}/wireless"):
            jenis = "WiFi"
        else:
            jenis = "Kabel"
        hasil.append({"if": nama, "jenis": jenis, "ip": ip, "aktif": nama in dipakai})
    return hasil


def status_lokal() -> dict:
    """Metrik BOX INI (bukan data pusat) — untuk dipantau dari server pusat."""
    return {
        "app": "shop-agent",
        "host": os.uname().nodename,
        "model": _baca("/proc/device-tree/model").rstrip("\x00") or "ARM64",
        "n_cpu": os.cpu_count() or 1,
        "uptime": _uptime(),
        "suhu": _suhu(),
        "cpu": _cpu_persen(),
        "ram": _ram(),
        "disk": _disk(),
        "ip": _ip_lokal(),
        "toko": SHOP_CODE,
        "waktu": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def bangun_handler(server_url: str):
    parsed = urllib.parse.urlparse(server_url)
    host = parsed.hostname or "100.64.43.50"
    port = parsed.port or 80
    skema = parsed.scheme or "http"

    class Handler(BaseHTTPRequestHandler):
        server_version = "AbsensiShopAgent/1.0"

        def log_message(self, fmt, *args):  # ringkas ke stdout
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        def do_GET(self):  # noqa: N802
            # Metrik box cabang ITU SENDIRI -- jangan diteruskan ke pusat.
            if self.path.split("?")[0] in ("/status-lokal", "/api/status"):
                try:
                    import json as _json
                    data = _json.dumps(status_lokal()).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except Exception as exc:  # noqa: BLE001
                    pesan = f'{{"galat":"{type(exc).__name__}"}}'.encode()
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(pesan)))
                    self.end_headers()
                    self.wfile.write(pesan)
                return

            klien_ip = self.client_address[0]
            mac = mac_dari_ip(klien_ip)
            headers = {
                "X-Shop-Agent": AGENT_NAME,
                "X-Shop-Client-IP": klien_ip,
                "X-Forwarded-For": klien_ip,
            }
            if mac:
                headers["X-Shop-MAC"] = mac

            # Rute absen lewat agen: /api/absen-toko?emp_id=...&toko=KODE
            path = self.path
            if path.startswith("/api/absen?") or path.startswith("/api/absen/?"):
                if SHOP_CODE:
                    path = "/api/absen-toko" + path[len("/api/absen"):]
                    if "toko=" not in path:
                        path += f"&toko={SHOP_CODE}"
            elif path.startswith("/api/absen-tes?"):
                # Uji koneksi: teruskan ke pusat sebagai uji, bukan absen.
                if SHOP_CODE and "toko=" not in path:
                    path += f"&toko={SHOP_CODE}"

            conn_cls = http.client.HTTPSConnection if skema == "https" else http.client.HTTPConnection
            try:
                conn = conn_cls(host, port, timeout=25)
                conn.request("GET", path, headers=headers)
                resp = conn.getresponse()
                body = resp.read()
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.getheader("Content-Type", "text/html; charset=utf-8"))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as exc:  # noqa: BLE001
                pesan = (
                    "<h3>Agen toko tidak bisa menghubungi server absen</h3>"
                    f"<p>Server: <code>{server_url}</code></p><p>Galat: {exc}</p>"
                ).encode()
                self.send_response(502)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(pesan)))
                self.end_headers()
                self.wfile.write(pesan)
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    return Handler


if __name__ == "__main__":
    srv = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), bangun_handler(SERVER_URL))
    print(f"agen absensi '{AGENT_NAME}' di {LISTEN_HOST}:{LISTEN_PORT} -> {SERVER_URL}", flush=True)
    srv.serve_forever()
AGEN
  chmod 755 /opt/shop-agent/shop_agent.py
  ok "Agen ditulis ke /opt/shop-agent/shop_agent.py"
fi
python3 -c "import ast,sys; ast.parse(open('/opt/shop-agent/shop_agent.py').read())" \
  && ok "Sintaks agen valid" || gagal "Sintaks agen rusak"

# ----------------------------------------------------------------------
langkah 6 "Buat layanan shop-agent"
cat > /etc/systemd/system/shop-agent.service <<LAYANAN
[Unit]
Description=Agen Absensi Toko (proxy absen ke server pusat)
After=network-online.target tailscaled.service
Wants=network-online.target

[Service]
Type=simple
User=root
Environment=SHOP_CODE=$KODE
Environment=SERVER_URL=http://$PUSAT:$PORT
Environment=LISTEN_HOST=0.0.0.0
Environment=LISTEN_PORT=$PORT
Environment=AGENT_NAME=$(hostname)-$(echo "$KODE" | tr 'A-Z' 'a-z')
ExecStart=/usr/bin/python3 /opt/shop-agent/shop_agent.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
LAYANAN
systemctl daemon-reload >/dev/null 2>&1
systemctl enable shop-agent >/dev/null 2>&1 && ok "Layanan dibuat & diaktifkan"

# ----------------------------------------------------------------------
langkah 7 "Jalankan & uji agen lokal"
systemctl restart shop-agent >/dev/null 2>&1
sleep 2
if systemctl is-active --quiet shop-agent; then
  ok "shop-agent aktif"
else
  gagal "shop-agent gagal jalan — lihat: journalctl -u shop-agent -n 20"
fi
KODE_HTTP="$(curl -s -m 5 -o /dev/null -w '%{http_code}' \
  "http://127.0.0.1:$PORT/api/absen-toko?emp_id=UJI&toko=UJI" 2>/dev/null)"
case "$KODE_HTTP" in
  400|401|403|422) ok "Agen menjawab (HTTP $KODE_HTTP = normal untuk kode uji)" ;;
  000) gagal "Agen tidak menjawab di port $PORT" ;;
  *) ok "Agen menjawab HTTP $KODE_HTTP" ;;
esac
# metrik box ini harus terbaca (CPU/RAM/suhu/storage)
METRIK="$(curl -s -m 6 "http://127.0.0.1:$PORT/status-lokal" 2>/dev/null)"
case "$METRIK" in
  *'"host"'*) ok "Metrik box terbaca (/status-lokal)" ;;
  *) gagal "Metrik box tidak terbaca — agen belum versi baru" ;;
esac

# ----------------------------------------------------------------------
langkah 8 "Uji jalur ke server pusat"
PING_OK=0
ping -c2 -W2 "$PUSAT" >/dev/null 2>&1 && PING_OK=1
if [ "$PING_OK" = 1 ]; then ok "Pusat terjangkau (ping)"; else gagal "Pusat tidak menjawab ping"; fi
PUSAT_HTTP="$(curl -s -m 8 -o /dev/null -w '%{http_code}' "http://$PUSAT:$PORT/api/status" 2>/dev/null)"
if [ "$PUSAT_HTTP" = "200" ]; then
  ok "Server pusat menjawab (HTTP 200)"
else
  gagal "Server pusat tidak menjawab (HTTP $PUSAT_HTTP)"
  info "Periksa: apakah Tailscale sudah login & pusat menyala?"
fi

# ----------------------------------------------------------------------
langkah 9 "Alamat box ini"
IP_LAN="$(ip -4 -o addr show 2>/dev/null | awk '$2!="lo" && $2!="tailscale0" {print $4}' | cut -d/ -f1 | head -1)"
IP_TS="$(tailscale ip -4 2>/dev/null | head -1)"
echo "  LAN       : ${TEBAL}${IP_LAN:-tidak terdeteksi}${NOL}  (link absen karyawan toko)"
echo "  Tailscale : ${TEBAL}${IP_TS:-belum login}${NOL}  (didaftarkan di pusat)"
info "SELESAI. Simpan dua alamat ini."

# ----------------------------------------------------------------------
langkah 10 "Ringkasan"
cat <<RINGKASAN

${TEBAL}=== RINGKASAN ===${NOL}
Kode toko      : ${TEBAL}$KODE${NOL}
Server pusat   : http://$PUSAT:$PORT
Agen           : /opt/shop-agent/shop_agent.py (layanan shop-agent)
Port lokal     : $PORT
IP LAN         : ${IP_LAN:-?}
IP Tailscale   : ${IP_TS:-?}

${TEBAL}Langkah terakhir di SERVER PUSAT (bot Telegram):${NOL}
  1. ⚙️ Sistem → 🏬 Cabang & Bridge → ➕ Tambah Cabang
  2. Nama: ${KODE}   IP: ${IP_TS:-<IP tailscale>}   Port: $PORT
  3. Tekan 🔍 Cek Koneksi sampai hasilnya 🟢 Siap
  4. 🔗 Link Absen → daftarkan/ubah alamat toko ${KODE}
     agar karyawan memakai http://${IP_LAN:-<IP LAN>}:$PORT

${TEBAL}Kalau bermasalah:${NOL}
  systemctl status shop-agent     # agen hidup?
  journalctl -u shop-agent -n 30  # log agen
  tailscale status                # tersambung ke pusat?
  ping $PUSAT                     # jalur jaringan
RINGKASAN