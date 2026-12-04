#!/usr/bin/env python3
"""Satu sumber konfigurasi server/cabang/backup untuk Absensi Samudra.

Semua pengaturan disimpan di ``APP_DIR/.sistem.json`` (mode 600) dan dibaca
ulang setiap kali dipakai, jadi perubahan dari halaman web / panel bot langsung
berlaku tanpa restart layanan.

Modul ini sengaja tidak mengimpor ``bot`` supaya bisa dipakai oleh panel web
tanpa lingkaran impor. Pembacaan metrik lokal dilakukan langsung dari /proc.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import database as db
import pantau_cabang

APP_DIR = os.path.dirname(os.path.abspath(__file__))
KUNCI = os.getenv("PANTAU_KEY") or os.path.join(APP_DIR, ".pantau", "id_ed25519")

NAMA_BERKAS = ".sistem.json"


# ------------------------------------------------------------------ util
def path_berkas() -> str:
    """Lokasi berkas konfigurasi (bisa ditimpa lewat SISTEM_FILE untuk uji)."""
    return os.getenv("SISTEM_FILE") or os.path.join(APP_DIR, NAMA_BERKAS)


def _host_dari(nilai: str) -> str:
    """Ambil host/IP dari teks yang mungkin berupa URL, host:port, atau CIDR."""
    teks = str(nilai or "").strip()
    if not teks:
        return ""
    teks = teks.split()[0]
    if "://" in teks:
        from urllib.parse import urlparse
        teks = urlparse(teks).hostname or ""
    else:
        teks = teks.split("/", 1)[0]
        if teks.count(":") == 1:
            teks = teks.split(":", 1)[0]
    return teks.strip()


def _port_dari(nilai: str, bawaan: int = 8000) -> int:
    teks = str(nilai or "").strip()
    if "://" in teks:
        from urllib.parse import urlparse
        try:
            return int(urlparse(teks).port or bawaan)
        except (TypeError, ValueError):
            return bawaan
    if teks.count(":") == 1:
        try:
            return int(teks.rsplit(":", 1)[1])
        except ValueError:
            return bawaan
    return bawaan


def _ip_lokal() -> List[str]:
    """Perkiraan alamat IPv4 milik mesin ini (untuk mengenali 'pusat')."""
    hasil: List[str] = ["127.0.0.1", "::1"]
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in hasil:
                hasil.append(ip)
    except Exception:  # noqa: BLE001
        pass
    try:
        p = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True,
                           text=True, timeout=4)
        for baris in (p.stdout or "").splitlines():
            bagian = baris.split()
            if len(bagian) >= 4:
                ip = bagian[3].split("/", 1)[0]
                if ip not in hasil:
                    hasil.append(ip)
    except Exception:  # noqa: BLE001
        pass
    return hasil


def _lokal(ip: str) -> bool:
    ip = (ip or "").strip()
    return ip in ("127.0.0.1", "localhost", "::1") or ip in _ip_lokal()


def _deteksi_tailscale() -> str:
    try:
        p = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True,
                           timeout=4)
        ip = (p.stdout or "").strip().splitlines()
        if ip and p.returncode == 0:
            return ip[0].strip()
    except Exception:  # noqa: BLE001
        pass
    for ip in _ip_lokal():
        if ip.startswith("100."):
            return ip
    return ""


def _nama_toko_pusat() -> str:
    """Nama toko dari tabel shops untuk box server ini (fallback masuk akal)."""
    try:
        kode = str(kode_pusat() or "").upper()
        for t in db.list_shops(aktif_saja=False):
            if str(t.get("shop_code") or "").upper() == kode:
                return str(t.get("shop_name") or kode)
    except Exception:  # noqa: BLE001
        pass
    return "Toko"


def kode_pusat() -> str:
    """Kode toko yang box-nya server ini (agent_url menunjuk IP host ini)."""
    import re as _re
    try:
        lokal = set(_ip_lokal()) | {"127.0.0.1"}
    except Exception:  # noqa: BLE001
        lokal = {"127.0.0.1"}
    try:
        shops = [dict(r) for r in db.list_shops(aktif_saja=False)]
    except Exception:  # noqa: BLE001
        shops = []
    for t in shops:
        kode = str(t.get("shop_code") or "").upper()
        if kode in ("", "TEMPAT_LAIN"):
            continue
        m = _re.match(r"^https?://([^/:]+)", str(t.get("agent_url") or ""))
        if m and m.group(1) in lokal:
            return kode
    return "TOKO1"


def _deteksi_lan() -> str:
    for ip in _ip_lokal():
        if ":" in ip or ip.startswith("100.") or ip.startswith("127."):
            continue          # lewati IPv6/loopback/Tailscale
        return ip
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        return ip
    except Exception:  # noqa: BLE001
        return ""


# ------------------------------------------------------------------ skema
def _pusat_bawaan() -> Dict[str, Any]:
    return {
        "nama": os.getenv("NAMA_USAHA") or _nama_toko_pusat(),
        "tailscale_ip": _deteksi_tailscale(),
        "lan_ip": _deteksi_lan(),
        "port": int(os.getenv("PORT") or 8000),
        "ssh_user": os.getenv("PANTAU_USER") or "root",
        "ssh_pass": "",
    }


_BAWAAN_CACHE: Optional[Dict[str, Any]] = None


def bawaan() -> Dict[str, Any]:
    """Nilai bawaan (deteksi Tailscale/LAN hanya sekali, tidak tiap muat)."""
    global _BAWAAN_CACHE
    if _BAWAAN_CACHE is None:
        _BAWAAN_CACHE = {
            "pusat": _pusat_bawaan(),
            "cabang": {},
            "backup": {
                "tujuan": os.getenv("BACKUP_DIR") or "/root/backup-absensi",
                "remote": False,
                "host": "",
                "user": "",
                "pass": "",
                "dir": "",
                "jam": "02:00",
                "simpan": 30,
            },
            "alert": {"suhu": 70, "ram": 85, "disk": 85, "mati_menit": 10},
        }
    return copy.deepcopy(_BAWAAN_CACHE)


def _gabung(bawaan_: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
    """Gabungkan konfigurasi tersimpan dengan nilai bawaan (tanpa kehilangan kunci)."""
    hasil = dict(bawaan_)
    for kunci, nilai in (data or {}).items():
        if isinstance(nilai, dict) and isinstance(hasil.get(kunci), dict):
            hasil[kunci] = {**hasil[kunci], **nilai}
        else:
            hasil[kunci] = nilai
    return hasil


# ------------------------------------------------------------------ simpan/muat
def muat() -> Dict[str, Any]:
    """Baca .sistem.json setiap kali; berkas rusak/hilang -> nilai bawaan."""
    dasar = bawaan()
    jalur = path_berkas()
    try:
        with open(jalur, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return dasar
        return _gabung(dasar, data)
    except FileNotFoundError:
        return dasar
    except Exception:  # noqa: BLE001
        return dasar


def simpan(d: Dict[str, Any]) -> str:
    """Tulis konfigurasi secara atomik, chmod 600, dengan cadangan .bak-<ts>."""
    jalur = Path(path_berkas())
    jalur.parent.mkdir(parents=True, exist_ok=True)
    # Gabung dengan isi yang sudah ada supaya simpan(sebagian) tidak menghapus kunci lain.
    data = _gabung(muat(), d or {})
    stempel = datetime.now().strftime("%Y%m%d-%H%M%S")
    if jalur.exists():
        cadangan = jalur.with_name(jalur.name + f".bak-{stempel}")
        try:
            shutil.copy2(jalur, cadangan)
            os.chmod(cadangan, 0o600)
        except OSError:
            pass
    sementara = jalur.with_name(f".{jalur.name}.tmp-{os.getpid()}-{int(time.time())}")
    with open(sementara, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(sementara, 0o600)
    os.replace(sementara, jalur)
    try:
        os.chmod(jalur, 0o600)
    except OSError:
        pass
    return str(jalur)


# ------------------------------------------------------------------ pembacaan
def baca_pusat() -> Dict[str, Any]:
    return dict(muat().get("pusat") or {})


def _entri_dari_shop(shop: Dict[str, Any]) -> Dict[str, Any]:
    kode = str(shop.get("shop_code") or "").upper()
    url = str(shop.get("agent_url") or "")
    host = _host_dari(url)
    lan = host
    if host.startswith("100."):
        lan = ""
    if not host:
        from urllib.parse import urlparse
        lan = _host_dari((shop.get("ip_ranges") or "").split(",")[0])
    return {
        "nama": shop.get("shop_name") or kode,
        "tailscale_ip": host if host.startswith("100.") else "",
        "lan_ip": lan,
        "port": _port_dari(url),
        "ssh_user": "root",
        "ssh_pass": "",
    }


def baca_cabang() -> Dict[str, Dict[str, Any]]:
    """Gabungan cabang dari .sistem.json + tabel shops (termasuk yang nonaktif)."""
    cfg = muat()
    tersimpan = {str(k).upper(): dict(v) for k, v in (cfg.get("cabang") or {}).items()
                 if isinstance(v, dict)}
    try:
        shops = db.list_shops(aktif_saja=False)
    except Exception:  # noqa: BLE001
        shops = []
    hasil: Dict[str, Dict[str, Any]] = {}
    for shop in shops:
        kode = str(shop.get("shop_code") or "").upper()
        if not kode:
            continue
        if kode in tersimpan:
            entri = dict(tersimpan[kode])
            asal = "json"
        else:
            entri = _entri_dari_shop(shop)
            asal = "db"
        entri["kode"] = kode
        entri["nama"] = entri.get("nama") or shop.get("shop_name") or kode
        entri["aktif"] = bool(shop.get("is_active", 1))
        entri["_sumber"] = asal
        hasil[kode] = entri
    for kode, entri in tersimpan.items():
        if kode in hasil:
            continue
        entri = dict(entri)
        entri["kode"] = kode
        entri["nama"] = entri.get("nama") or kode
        entri.setdefault("aktif", True)
        entri["_sumber"] = "json"
        hasil[kode] = entri
    return hasil


def cabang_saja() -> Dict[str, Dict[str, Any]]:
    """Cabang SUNGGUHAN saja.

    Mengeluarkan dua hal yang bukan cabang:
      * TEMPAT_LAIN  -> penanda absen dari jaringan tak dikenal
      * kode server pusat (kode_pusat()) -> box yang menjalankan server ini
    """
    semua = baca_cabang()
    try:
        pusat = str(kode_pusat() or "").upper()
    except Exception:  # noqa: BLE001
        pusat = ""
    hasil: Dict[str, Dict[str, Any]] = {}
    for kode, entri in semua.items():
        k = str(kode).upper()
        if k == "TEMPAT_LAIN" or (pusat and k == pusat):
            continue
        hasil[kode] = entri
    return hasil


def ip_efektif(cfg: Dict[str, Any]) -> str:
    """Tailscale lebih diutamakan; bila kosong pakai host dari LAN."""
    ts = str((cfg or {}).get("tailscale_ip") or "").strip()
    if ts:
        return _host_dari(ts)
    return _host_dari((cfg or {}).get("lan_ip") or "")


# ------------------------------------------------------------------ penulisan
def _set(bagian: str, kw: Dict[str, Any]) -> Dict[str, Any]:
    data = muat()
    sekarang = dict(data.get(bagian) or {})
    for kunci, nilai in kw.items():
        if nilai is not None:
            sekarang[kunci] = nilai
    data[bagian] = sekarang
    simpan(data)
    return sekarang


def set_pusat(**kw: Any) -> Dict[str, Any]:
    return _set("pusat", kw)


def set_cabang(kode: str, **kw: Any) -> Dict[str, Any]:
    kode = str(kode or "").strip().upper()
    if not kode:
        raise ValueError("kode cabang kosong")
    data = muat()
    cabang = dict(data.get("cabang") or {})
    entri = dict(cabang.get(kode) or {})
    for kunci, nilai in kw.items():
        if nilai is not None:
            entri[kunci] = nilai
    cabang[kode] = entri
    data["cabang"] = cabang
    simpan(data)
    return entri


def hapus_cabang(kode: str) -> bool:
    """Hapus HANYA dari .sistem.json -- tabel shops tidak disentuh."""
    kode = str(kode or "").strip().upper()
    data = muat()
    cabang = dict(data.get("cabang") or {})
    ada = kode in cabang
    cabang.pop(kode, None)
    data["cabang"] = cabang
    simpan(data)
    return ada


def set_backup(**kw: Any) -> Dict[str, Any]:
    return _set("backup", kw)


def set_alert(**kw: Any) -> Dict[str, Any]:
    return _set("alert", kw)


# ------------------------------------------------------------------ SSH
def ssh_eksekusi(host: str, user: str, sandi: str, perintah: str,
                 timeout: int = 8) -> Tuple[bool, str, str]:
    """Jalankan perintah lewat SSH. Sandi TIDAK pernah dicetak/di-log."""
    host = _host_dari(host)
    if not host:
        return False, "", "host kosong"
    user = (user or "root").strip() or "root"
    opsi = [
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=5",
        "-o", "LogLevel=ERROR",
    ]
    if sandi:
        if not shutil.which("sshpass"):
            return False, "", "sshpass belum terpasang"
        cmd = ["sshpass", "-p", str(sandi), "ssh", *opsi, f"{user}@{host}", perintah]
    else:
        cmd = ["ssh", "-i", KUNCI, "-o", "BatchMode=yes", *opsi,
               f"{user}@{host}", perintah]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return False, "", f"SSH ke {host} melebihi {timeout} detik"
    except FileNotFoundError:
        return False, "", "perintah ssh tidak ditemukan"
    except Exception as exc:  # noqa: BLE001
        return False, "", f"{type(exc).__name__}: {exc}"


# ------------------------------------------------------------------ metrik
def _angka(nilai: str, bawaan_: float = 0.0) -> float:
    try:
        return float(nilai)
    except (TypeError, ValueError):
        return bawaan_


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


def _parse_perintah(teks: str) -> Dict[str, Any]:
    """Ubah keluaran perintah baca /proc (format pantau_cabang) jadi metrik."""
    v = pantau_cabang._pasangan(teks)
    ram_total, ram_pakai = ((v.get("ram") or "0 0").split() + ["0", "0"])[:2]
    disk_total, disk_bebas = ((v.get("disk") or "0 0").split() + ["0", "0"])[:2]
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
        ip_baris.append({"if": nama.strip(),
                         "jenis": "tailscale" if alamat.startswith("100.") else "lan",
                         "ip": alamat, "aktif": True})
    return {
        "app": "absensi-v2",
        "host": v.get("host") or "-",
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


def _baca_berkas(p: str) -> str:
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except Exception:  # noqa: BLE001
        return ""


def _metrik_lokal() -> Dict[str, Any]:
    """Metrik mesin ini tanpa lewat SSH (untuk box pusat / 127.0.0.1)."""
    def stat_cpu() -> Tuple[int, int]:
        baris = _baca_berkas("/proc/stat").splitlines()[0].split()
        nilai = [int(x) for x in baris[1:]]
        total = sum(nilai)
        idle = nilai[3] + (nilai[4] if len(nilai) > 4 else 0)
        return total, idle

    cpu = None
    try:
        t1, i1 = stat_cpu()
        time.sleep(0.2)
        t2, i2 = stat_cpu()
        cpu = _cpu_dari_stat(f"{t1} {i1}", f"{t2} {i2}")
    except Exception:  # noqa: BLE001
        pass
    suhu = None
    for p in [f"/sys/class/thermal/thermal_zone{i}/temp" for i in range(4)] + \
             [f"/sys/class/hwmon/hwmon{i}/temp1_input" for i in range(4)]:
        v = _baca_berkas(p)
        if v.isdigit():
            n = int(v)
            if 1000 <= n <= 150000:
                suhu = round(n / 1000.0, 1)
                break
    ram_total = ram_tersedia = 0
    for baris in _baca_berkas("/proc/meminfo").splitlines():
        if baris.startswith("MemTotal:"):
            ram_total = int((baris.split()[1] or "0")) if baris.split()[1].isdigit() else 0
        elif baris.startswith("MemAvailable:"):
            ram_tersedia = int((baris.split()[1] or "0")) if baris.split()[1].isdigit() else 0
    if not ram_tersedia:
        for baris in _baca_berkas("/proc/meminfo").splitlines():
            if baris.startswith("MemFree:"):
                ram_tersedia = int(baris.split()[1])
                break
    ram_pakai = max(0, ram_total - ram_tersedia)
    disk_total = disk_bebas = 0
    try:
        st = os.statvfs("/")
        disk_total, disk_bebas = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
    except Exception:  # noqa: BLE001
        pass
    try:
        uptime = _manusia(float(_baca_berkas("/proc/uptime").split()[0]))
    except Exception:  # noqa: BLE001
        uptime = "-"
    ip_baris = []
    for ip in _ip_lokal():
        if ip in ("127.0.0.1", "::1"):
            continue
        ip_baris.append({"if": "-", "jenis": "tailscale" if ip.startswith("100.") else "lan",
                         "ip": ip, "aktif": True})
    try:
        layanan = subprocess.run(["systemctl", "is-active", "absensi-v2"],
                                 capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:  # noqa: BLE001
        layanan = ""
    return {
        "app": "absensi-v2",
        "host": socket.gethostname(),
        "model": _baca_berkas("/proc/device-tree/model").rstrip("\x00") or "ARM64",
        "n_cpu": os.cpu_count() or 1,
        "uptime": uptime,
        "cpu": cpu,
        "suhu": suhu,
        "ram": {"total_kb": ram_total, "dipakai_kb": ram_pakai,
                "persen": round(ram_pakai / ram_total * 100.0, 1) if ram_total else 0.0},
        "disk": {"persen": round((1 - disk_bebas / disk_total) * 100.0, 1)
                 if disk_total else 0.0,
                 "total": disk_total, "bebas": disk_bebas},
        "ip": ip_baris,
        "layanan_aktif": layanan == "active",
        "waktu": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sumber": "lokal",
    }


def uji_box(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Baca metrik satu box: HTTP/SSH-kunci pantau dulu, lalu ssh_pass.

    Hasil selalu berbentuk ``{ok, data, pesan, sumber}`` dan tidak melempar
    exception, sehingga aman dipanggil dari handler bot maupun halaman web.
    """
    cfg = cfg or {}
    ip = ip_efektif(cfg)
    port = int(cfg.get("port") or 8000)
    if not ip:
        return {"ok": False, "data": None, "pesan": "IP box belum diisi",
                "sumber": ""}
    if _lokal(ip):
        data = _metrik_lokal()
        return {"ok": True, "data": data, "pesan": "", "sumber": "lokal"}
    try:
        hasil = pantau_cabang.baca(ip, port)
    except Exception as exc:  # noqa: BLE001
        hasil = {"ok": False, "pesan": f"{type(exc).__name__}: {exc}"}
    if hasil.get("ok") and hasil.get("data"):
        return {"ok": True, "data": hasil["data"], "pesan": "",
                "sumber": hasil.get("sumber") or "ssh"}
    sandi = str(cfg.get("ssh_pass") or "")
    if sandi:
        ok, out, err = ssh_eksekusi(ip, cfg.get("ssh_user") or "root", sandi,
                                    pantau_cabang.PERINTAH, timeout=12)
        if ok:
            return {"ok": True, "data": _parse_perintah(out), "pesan": "",
                    "sumber": "ssh-sandi"}
        return {"ok": False, "data": None, "pesan": err.strip() or "SSH gagal",
                "sumber": "ssh-sandi"}
    return {"ok": False, "data": None,
            "pesan": str(hasil.get("pesan") or "box tidak menjawab"), "sumber": "ssh"}


# ------------------------------------------------------------------ backup
def _tujuan_backup(cfg: Optional[Dict[str, Any]] = None) -> Path:
    cfg = cfg or (muat().get("backup") or {})
    return Path(str(cfg.get("tujuan") or "/root/backup-absensi")).expanduser()


def _ukuran(n: float) -> str:
    n = float(n or 0)
    for satuan in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or satuan == "TB":
            return f"{n:.0f} {satuan}" if satuan in ("B", "KB") else f"{n:.1f} {satuan}"
        n /= 1024.0
    return f"{n:.1f} TB"


def riwayat_backup(n: int = 5) -> List[Dict[str, Any]]:
    """Arsip terbaru dari folder tujuan: nama, ukuran, waktu."""
    tujuan = _tujuan_backup()
    if not tujuan.exists() or not tujuan.is_dir():
        return []
    arsip = list(tujuan.glob("absensi-*.tar.gz"))
    if not arsip:
        arsip = list(tujuan.glob("*.tar.gz"))
    arsip.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    hasil = []
    for p in arsip[:max(0, int(n))]:
        try:
            st = p.stat()
            hasil.append({
                "nama": p.name,
                "ukuran": st.st_size,
                "ukuran_teks": _ukuran(st.st_size),
                "waktu": datetime.fromtimestamp(st.st_mtime),
                "waktu_teks": datetime.fromtimestamp(st.st_mtime).strftime("%d-%m-%Y %H:%M"),
                "path": str(p),
            })
        except OSError:
            continue
    return hasil


def info_disk(tujuan: Optional[str] = None) -> Dict[str, Any]:
    """Sisa ruang disk dari folder tujuan (atau induk terdekat yang ada)."""
    p = Path(tujuan or str(_tujuan_backup())).expanduser()
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        st = shutil.disk_usage(str(p))
        return {"total": st.total, "bebas": st.free,
                "persen": round(st.used / st.total * 100.0, 1) if st.total else 0.0,
                "teks_bebas": _ukuran(st.free), "teks_total": _ukuran(st.total)}
    except Exception:  # noqa: BLE001
        return {"total": 0, "bebas": 0, "persen": 0.0,
                "teks_bebas": "-", "teks_total": "-"}


def uji_tulis(tujuan: Optional[str] = None) -> Tuple[bool, str]:
    """Buat+tulis+hapus satu berkas uji di folder tujuan backup."""
    folder = Path(tujuan or str(_tujuan_backup())).expanduser()
    berkas = folder / f".uji-tulis-{os.getpid()}-{int(time.time())}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(berkas, "w", encoding="utf-8") as fh:
            fh.write("uji tulis absensi-v2\n")
        with open(berkas, "r", encoding="utf-8") as fh:
            isi = fh.read().strip()
        berkas.unlink(missing_ok=True)
        if isi != "uji tulis absensi-v2":
            return False, "isi berkas uji tidak cocok"
        return True, f"Folder {folder} bisa ditulis"
    except Exception as exc:  # noqa: BLE001
        try:
            berkas.unlink(missing_ok=True)
        except OSError:
            pass
        return False, f"Gagal menulis ke {folder}: {type(exc).__name__}: {exc}"


def _catat_backup(ok: bool, pesan: str) -> None:
    """Catat hasil backup ke log sederhana di folder tujuan (tanpa sandi)."""
    try:
        tujuan = _tujuan_backup()
        tujuan.mkdir(parents=True, exist_ok=True)
        with open(tujuan / ".backup-sistem.log", "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}|"
                     f"{'ok' if ok else 'gagal'}|{pesan}\n")
    except Exception:  # noqa: BLE001
        pass


def hasil_backup_terakhir() -> Optional[Dict[str, Any]]:
    """Baris terakhir log backup lokal/remote (tanpa sandi)."""
    jalur = _tujuan_backup() / ".backup-sistem.log"
    try:
        with open(jalur, "r", encoding="utf-8", errors="replace") as fh:
            baris = [b.rstrip("\n") for b in fh if b.strip()]
        if not baris:
            return None
        bagian = baris[-1].split("|", 2)
        waktu = bagian[0]
        status = bagian[1] if len(bagian) > 1 else ""
        pesan = bagian[2] if len(bagian) > 2 else ""
        return {"waktu": waktu, "ok": status == "ok", "pesan": pesan,
                "waktu_dt": datetime.strptime(waktu, "%Y-%m-%d %H:%M:%S")}
    except Exception:  # noqa: BLE001
        return None


def _kirim_remote(arsip: Path, cfg: Dict[str, Any]) -> Tuple[bool, str]:
    host = str(cfg.get("host") or "").strip()
    user = str(cfg.get("user") or "").strip()
    sandi = str(cfg.get("pass") or "")
    folder = str(cfg.get("dir") or "").strip().rstrip("/")
    if not host:
        return False, "remote aktif tetapi host tujuan kosong"
    if user:
        if not shutil.which("scp"):
            return False, "scp belum terpasang"
        tujuan = f"{user}@{_host_dari(host)}:{folder + '/' if folder else ''}{arsip.name}"
        if sandi:
            if not shutil.which("sshpass"):
                return False, "sshpass belum terpasang"
            cmd = ["sshpass", "-p", sandi, "scp", "-o", "StrictHostKeyChecking=no",
                   "-o", "ConnectTimeout=8", str(arsip), tujuan]
        else:
            cmd = ["scp", "-i", KUNCI, "-o", "BatchMode=yes",
                   "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8",
                   str(arsip), tujuan]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            return False, "scp melebihi 180 detik"
        except FileNotFoundError:
            return False, "scp belum terpasang"
        except Exception as exc:  # noqa: BLE001
            return False, f"scp gagal: {type(exc).__name__}: {exc}"
        if p.returncode != 0:
            return False, f"scp gagal: {(p.stderr or '').strip()[:200]}"
        return True, f"scp ke {host}"

    if not shutil.which("smbclient"):
        return False, "smbclient belum terpasang"
    bagian = [b for b in folder.strip("/").split("/") if b]
    share = f"//{host}/{bagian[0]}" if bagian else f"//{host}"
    subdir = "/".join(bagian[1:]) if len(bagian) > 1 else ""
    cmd = ["smbclient", share, "-U", f"{user or 'guest'}%{sandi}"]
    if subdir:
        cmd += ["-D", subdir]
    cmd += ["-c", f"put {arsip} {arsip.name}"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        return False, "smbclient melebihi 180 detik"
    except FileNotFoundError:
        return False, "smbclient belum terpasang"
    except Exception as exc:  # noqa: BLE001
        return False, f"smbclient gagal: {type(exc).__name__}: {exc}"
    if p.returncode != 0:
        return False, f"smbclient gagal: {(p.stderr or '').strip()[:200]}"
    return True, f"smbclient ke {host}"


def jalankan_backup(panel_module: Any = None) -> Tuple[bool, str]:
    """Buat backup lokal lewat panel_admin.buat_backup, lalu kirim bila remote."""
    cfg = muat().get("backup") or {}
    tujuan = _tujuan_backup(cfg)
    try:
        tujuan.mkdir(parents=True, exist_ok=True)
    except Exception as exc:  # noqa: BLE001
        pesan = f"Folder tujuan tidak bisa dibuat: {type(exc).__name__}: {exc}"
        _catat_backup(False, pesan)
        return False, pesan
    if panel_module is None:
        try:
            import panel_admin as panel_module  # type: ignore
        except Exception as exc:  # noqa: BLE001
            pesan = f"panel_admin tidak bisa dimuat: {type(exc).__name__}: {exc}"
            _catat_backup(False, pesan)
            return False, pesan
    # Selaraskan folder backup panel dengan tujuan di .sistem.json.
    try:
        panel_module.BACKUP_DIR = tujuan
        if hasattr(panel_module, "KEEP_BACKUPS"):
            panel_module.KEEP_BACKUPS = int(cfg.get("simpan") or 30)
    except Exception:  # noqa: BLE001
        pass
    try:
        arsip = Path(panel_module.buat_backup("sistem"))
    except Exception as exc:  # noqa: BLE001
        pesan = f"Backup lokal gagal: {type(exc).__name__}: {exc}"
        _catat_backup(False, pesan)
        return False, pesan
    try:
        ukuran = _ukuran(arsip.stat().st_size)
    except OSError:
        ukuran = "-"
    pesan = f"Backup lokal: {arsip.name} ({ukuran})"
    if not cfg.get("remote"):
        _catat_backup(True, pesan)
        return True, pesan
    ok, ket = _kirim_remote(arsip, cfg)
    if ok:
        pesan += f" · terkirim ({ket})"
        _catat_backup(True, pesan)
        return True, pesan
    pesan += f" · GAGAL kirim: {ket}"
    _catat_backup(False, pesan)
    return False, pesan


# ------------------------------------------------------------------ alert
def ambang() -> Dict[str, Any]:
    return dict(muat().get("alert") or {})
