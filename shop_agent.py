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
