#!/usr/bin/env python3
"""Pantau box cabang lewat SSH (cadangan bila agen HTTP tidak menjawab).

Dipakai oleh bot di server pusat: bila `http://<ip-cabang>:8000/api/status`
gagal, modul ini menjalankan satu perintah baca-saja lewat SSH dan mengubah
hasilnya menjadi bentuk yang sama dengan `status_json()` milik bot, sehingga
penampil metrik yang sudah ada bisa langsung memakainya.

Kunci SSH pusat disiapkan oleh wizard `/setup` (berkas `.pantau/id_ed25519`);
sisi cabang memasang kunci publiknya lewat `pemasangan-pantau.sh`.
"""
from __future__ import annotations

import os
import re
import subprocess
from typing import Any, Dict, Optional

APP_DIR = os.path.dirname(os.path.abspath(__file__))
KUNCI = os.getenv("PANTAU_KEY") or os.path.join(APP_DIR, ".pantau", "id_ed25519")
PENGGUNA = os.getenv("PANTAU_USER") or "root"

# Satu perintah baca-saja: tidak menulis apa pun di box cabang.
PERINTAH = r"""
echo "host=$(hostname 2>/dev/null)"
echo "model=$(tr -d '\000' < /proc/device-tree/model 2>/dev/null)"
echo "nproc=$(nproc 2>/dev/null || echo 1)"
echo "uptime=$(cut -d. -f1 /proc/uptime 2>/dev/null)"
echo "load=$(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null)"
echo "stat1=$(awk '/^cpu /{t=0;for(i=2;i<=8;i++)t+=$i;print t" "$5}' /proc/stat 2>/dev/null)"
sleep 0.3
echo "stat2=$(awk '/^cpu /{t=0;for(i=2;i<=8;i++)t+=$i;print t" "$5}' /proc/stat 2>/dev/null)"
echo "suhu=$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null)"
echo "ram=$(free -k 2>/dev/null | awk '/^Mem:/{print $2" "$3}')"
echo "disk=$(df -k / 2>/dev/null | awk 'NR==2{print $2" "$4}')"
echo "ip=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $2"="$4}' | paste -sd, -)"
L=""; for s in absensi-v2 shop-agent absensi; do if systemctl is-active --quiet "$s" 2>/dev/null; then L="$s"; break; fi; done; echo "layanan=${L:-tidak}"
echo "waktu=$(date '+%Y-%m-%d %H:%M:%S' 2>/dev/null)"
""".strip()


def _pasangan(teks: str) -> Dict[str, str]:
    hasil: Dict[str, str] = {}
    for baris in teks.splitlines():
        if "=" in baris:
            k, _, v = baris.partition("=")
            hasil[k.strip()] = v.strip()
    return hasil


def _angka(nilai: str, bawaan: float = 0.0) -> float:
    try:
        return float(nilai)
    except (TypeError, ValueError):
        return bawaan


def _cpu_dari_stat(a: str, b: str) -> Optional[float]:
    try:
        t1, i1 = (int(x) for x in a.split())
        t2, i2 = (int(x) for x in b.split())
    except (TypeError, ValueError):
        return None
    dt, di = t2 - t1, i2 - i1
    if dt <= 0:
        return None
    return round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1)


def _manusia(detik: float) -> str:
    d = int(detik)
    hari, sisa = divmod(d, 86400)
    jam, sisa = divmod(sisa, 3600)
    menit = sisa // 60
    if hari:
        return f"{hari}h {jam}j"
    if jam:
        return f"{jam}j {menit}m"
    return f"{menit}m"


def baca(ip: str, port: int = 8000, timeout: int = 12,
         kunci: str = "") -> Dict[str, Any]:
    """Baca metrik box cabang lewat SSH. Tidak pernah melempar exception."""
    hasil: Dict[str, Any] = {"ok": False, "sumber": "ssh", "data": None,
                             "pesan": ""}
    ip = (ip or "").strip()
    if not ip:
        hasil["pesan"] = "IP cabang kosong"
        return hasil
    kunci = kunci or KUNCI
    if not os.path.exists(kunci):
        hasil["pesan"] = ("kunci SSH pusat belum dibuat — buka wizard /setup "
                          "langkah 3 dan tekan Siapkan kunci pantau")
        return hasil
    cmd = [
        "ssh", "-i", kunci,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", f"ConnectTimeout={max(3, int(timeout / 2))}",
        "-o", "LogLevel=ERROR",
        f"{PENGGUNA}@{ip}", "sh -s",
    ]
    try:
        p = subprocess.run(cmd, input=PERINTAH, capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        hasil["pesan"] = f"SSH ke {ip} melebihi {timeout} detik"
        return hasil
    except Exception as exc:  # noqa: BLE001
        hasil["pesan"] = f"SSH gagal: {type(exc).__name__}"
        return hasil
    if p.returncode != 0:
        galat = (p.stderr or "").strip().splitlines()
        hasil["pesan"] = galat[-1] if galat else f"SSH keluar kode {p.returncode}"
        return hasil

    v = _pasangan(p.stdout or "")
    ram_total, ram_pakai = (v.get("ram") or "0 0").split()[:2] if v.get("ram") else ("0", "0")
    disk_total, disk_bebas = (v.get("disk") or "0 0").split()[:2] if v.get("disk") else ("0", "0")
    total_kb = int(_angka(ram_total))
    pakai_kb = int(_angka(ram_pakai))
    suhu_mentah = _angka(v.get("suhu"), -1.0)
    suhu = round(suhu_mentah / 1000.0, 1) if suhu_mentah > 0 else None
    ip_baris = []
    for bagian in (v.get("ip") or "").split(","):
        if "=" not in bagian:
            continue
        nama, _, alamat = bagian.partition("=")
        alamat = alamat.split("/")[0]
        ip_baris.append({"if": nama.strip(), "jenis": "tailscale"
                         if alamat.startswith("100.") else "lan",
                         "ip": alamat, "aktif": True})
    data = {
        "app": "absensi-v2",
        "host": v.get("host") or ip,
        "model": v.get("model") or "-",
        "n_cpu": int(_angka(v.get("nproc"), 1)),
        "uptime": _manusia(_angka(v.get("uptime"), 0)),
        "cpu": _cpu_dari_stat(v.get("stat1", ""), v.get("stat2", "")),
        "suhu": suhu,
        "ram": {"total_kb": total_kb, "dipakai_kb": pakai_kb,
                "persen": round(pakai_kb / total_kb * 100.0, 1) if total_kb else 0.0},
        "disk": {"persen": round((1 - _angka(disk_bebas) / _angka(disk_total)) * 100.0, 1)
                 if _angka(disk_total) else 0.0,
                 "total": disk_total, "bebas": disk_bebas},
        "ip": ip_baris,
        "layanan_aktif": (v.get("layanan") or "").strip() not in
                         ("", "tidak", "inactive", "failed", "unknown",
                          "activating", "deactivating"),
        "layanan_nama": (v.get("layanan") or "").strip(),
        "waktu": v.get("waktu") or "",
        "sumber": "ssh",
    }
    hasil.update({"ok": True, "data": data})
    return hasil
