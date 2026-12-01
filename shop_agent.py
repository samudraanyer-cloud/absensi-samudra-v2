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
