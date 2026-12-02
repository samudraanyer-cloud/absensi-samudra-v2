#!/usr/bin/env bash
# ======================================================================
#  install.sh — Pasang server utama Absensi Samudra v2 di Armbian/Debian.
#
#  Pemakaian (sebagai root):
#     bash install.sh
#     TARGET_DIR=/opt/absensi-v2 bash install.sh
#
#  Aman dijalankan ulang: .env, database, dan kode pemasangan yang sudah
#  ada TIDAK ditimpa. Berkas program diperbarui.
# ======================================================================
set -uo pipefail

HIJAU=$'\033[32m'; MERAH=$'\033[31m'; KUNING=$'\033[33m'; TEBAL=$'\033[1m'; NOL=$'\033[0m'
info()  { echo "  ${KUNING}•${NOL} $*"; }
ok()    { echo "  ${HIJAU}✔${NOL} $*"; }
gagal() { echo "  ${MERAH}✘${NOL} $*"; }
judul() { echo; echo "${TEBAL}=== $* ===${NOL}"; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="${TARGET_DIR:-/opt/absensi-v2}"
SERVICE="${SERVICE:-absensi-v2}"
LOG_FILE="${LOG_FILE:-/var/log/absensi-v2.log}"

if [ "$(id -u)" -ne 0 ]; then
  gagal "Jalankan sebagai root: sudo bash install.sh"
  exit 1
fi

judul "Absensi Samudra v2 — Installer"
info "Folder sumber : $SCRIPT_DIR"
info "Folder tujuan : $TARGET_DIR"
info "Layanan       : $SERVICE.service"
info "Arsitektur    : $(uname -m)"
if . /etc/os-release 2>/dev/null; then
  info "Sistem        : ${PRETTY_NAME:-$(uname -s)}"
else
  info "Sistem        : $(uname -s)"
fi

# Apakah ini pemasangan ulang dengan token yang sudah terisi?
SUDAH_TERPASANG=0
if [ -f "$TARGET_DIR/.env" ]; then
  TOKEN_LAMA="$(sed -n 's/^BOT_TOKEN=//p' "$TARGET_DIR/.env" | head -1 | tr -d "\"'[:space:]")"
  if [ -n "$TOKEN_LAMA" ] && [ "$TOKEN_LAMA" != "ISI_BOT_TOKEN_ANDA" ] && [[ "$TOKEN_LAMA" == *:* ]]; then
    SUDAH_TERPASANG=1
  fi
fi

# ----------------------------------------------------------------------
judul "1. Zona waktu & paket dasar"
timedatectl set-timezone Asia/Jakarta 2>/dev/null \
  && ok "Zona waktu: $(timedatectl show -p Timezone --value 2>/dev/null || echo Asia/Jakarta)" \
  || info "timedatectl tidak tersedia — lewati pengaturan zona waktu"

export DEBIAN_FRONTEND=noninteractive
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -qq >/dev/null 2>&1 || info "apt-get update gagal (lanjut)"
  if apt-get install -y -qq python3 python3-venv python3-pip sqlite3 curl ca-certificates \
      >/dev/null 2>&1; then
    ok "Paket dasar siap (python3, venv, pip, sqlite3, curl)"
  else
    gagal "Sebagian paket gagal dipasang — periksa koneksi internet."
    exit 1
  fi
else
  gagal "apt-get tidak ditemukan. Script ini untuk Debian/Ubuntu/Armbian."
  exit 1
fi

# ----------------------------------------------------------------------
judul "2. Menyalin aplikasi"
mkdir -p "$TARGET_DIR"
SRC_REAL="$(cd "$SCRIPT_DIR" && pwd -P)"
DST_REAL="$(cd "$TARGET_DIR" && pwd -P)"
if [ "$SRC_REAL" != "$DST_REAL" ]; then
  # Jangan menimpa .env, database, log, backup, dan kode pemasangan.
  if tar -C "$SRC_REAL" \
      --exclude='./.git' --exclude='./venv' --exclude='./.venv' \
      --exclude='./__pycache__' --exclude='*.pyc' \
      --exclude='./.env' --exclude='./.env.bak-*' --exclude='./.setup-kode' \
      --exclude='./*.db' --exclude='./*.db-*' --exclude='./*.sqlite' \
      --exclude='./*.log' --exclude='./*.bak*' \
      --exclude='./slips' --exclude='./laporan' \
      -cf - . 2>/dev/null | tar -C "$DST_REAL" -xf - 2>/dev/null; then
    ok "Berkas program disalin ke $TARGET_DIR"
  else
    gagal "Gagal menyalin berkas program."
    exit 1
  fi
else
  ok "Installer dijalankan dari folder aplikasi — tidak perlu menyalin."
fi
chmod +x "$TARGET_DIR/install.sh" "$TARGET_DIR/pemasangan-cabang.sh" 2>/dev/null || true

cd "$TARGET_DIR" || { gagal "Tidak bisa masuk $TARGET_DIR"; exit 1; }

# ----------------------------------------------------------------------
judul "3. Python virtual environment & dependensi"
if [ ! -x "$TARGET_DIR/venv/bin/python" ]; then
  if python3 -m venv "$TARGET_DIR/venv"; then
    ok "Virtual environment dibuat"
  else
    gagal "Gagal membuat venv. Pasang python3-venv lalu ulangi."
    exit 1
  fi
fi
if "$TARGET_DIR/venv/bin/pip" install --quiet --disable-pip-version-check \
    -r "$TARGET_DIR/requirements.txt"; then
  ok "Dependensi Python terpasang"
else
  gagal "pip install gagal — periksa koneksi internet lalu ulangi."
  exit 1
fi

# ----------------------------------------------------------------------
judul "4. Konfigurasi .env & kode pemasangan"
if [ ! -f "$TARGET_DIR/.env" ]; then
  if [ -f "$TARGET_DIR/.env.example" ]; then
    cp "$TARGET_DIR/.env.example" "$TARGET_DIR/.env"
    chmod 600 "$TARGET_DIR/.env"
    ok ".env dibuat dari .env.example"
  else
    gagal ".env.example tidak ditemukan — tidak bisa membuat .env."
    exit 1
  fi
else
  ok ".env sudah ada — tidak ditimpa"
fi

# Isi ADMIN_TOKEN acak bila masih kosong.
ADMIN_TOKEN_BARU="$(python3 - <<'PY'
import secrets, string
print("".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(32)))
PY
)"
ADMIN_TOKEN_BARU="$ADMIN_TOKEN_BARU" ENV_PATH="$TARGET_DIR/.env" python3 - <<'PY'
import os
path = os.environ["ENV_PATH"]
baru = os.environ["ADMIN_TOKEN_BARU"]
try:
    lines = open(path, encoding="utf-8").read().splitlines()
except OSError:
    lines = []
keluar = []
ketemu = False
for raw in lines:
    if raw.strip().startswith("ADMIN_TOKEN="):
        ketemu = True
        nilai = raw.split("=", 1)[1].strip().strip('"').strip("'")
        keluar.append(raw if nilai else "ADMIN_TOKEN=" + baru)
    else:
        keluar.append(raw)
if not ketemu:
    keluar.append("ADMIN_TOKEN=" + baru)
tmp = path + ".tmp-install"
with open(tmp, "w", encoding="utf-8") as fh:
    fh.write("\n".join(keluar).rstrip() + "\n")
os.chmod(tmp, 0o600)
os.replace(tmp, path)
PY
ok "ADMIN_TOKEN dipastikan terisi (tidak ditampilkan di layar)"

if [ ! -f "$TARGET_DIR/.setup-kode" ] || [ ! -s "$TARGET_DIR/.setup-kode" ]; then
  KODE_BARU="$(python3 - <<'PY'
import secrets, string
print("".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8)))
PY
)"
  printf '%s\n' "$KODE_BARU" > "$TARGET_DIR/.setup-kode"
  chmod 600 "$TARGET_DIR/.setup-kode"
  ok "Kode pemasangan baru dibuat (.setup-kode, mode 600)"
else
  ok "Kode pemasangan sudah ada — dipakai ulang"
fi
KODE_PASANG="$(cat "$TARGET_DIR/.setup-kode" 2>/dev/null || true)"

# ----------------------------------------------------------------------
judul "5. Layanan systemd"
UNIT="/etc/systemd/system/${SERVICE}.service"
cat > "$UNIT" <<EOF
[Unit]
Description=Absensi Samudra v2 (bot Telegram + API absen + dashboard)
After=network-online.target tailscaled.service
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$TARGET_DIR
EnvironmentFile=$TARGET_DIR/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=$TARGET_DIR/venv/bin/python $TARGET_DIR/run.py
Restart=always
RestartSec=5
StandardOutput=append:$LOG_FILE
StandardError=append:$LOG_FILE

[Install]
WantedBy=multi-user.target
EOF
chmod 644 "$UNIT"
touch "$LOG_FILE" 2>/dev/null || true
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null 2>&1 \
  && ok "Layanan ${SERVICE}.service diaktifkan saat boot" \
  || info "Gagal enable layanan — periksa systemctl"

if [ "$SUDAH_TERPASANG" -eq 1 ]; then
  systemctl restart "$SERVICE" >/dev/null 2>&1 || true
else
  systemctl enable --now "$SERVICE" >/dev/null 2>&1 || true
fi

info "Menunggu layanan siap (maksimal 20 detik)…"
STATUS=""
for _ in $(seq 1 20); do
  sleep 1
  STATUS="$(systemctl is-active "$SERVICE" 2>/dev/null || true)"
  [ "$STATUS" = "active" ] && break
done

if [ "$STATUS" = "active" ]; then
  ok "Layanan ${SERVICE} AKTIF"
else
  gagal "Layanan ${SERVICE} belum aktif (status: ${STATUS:-unknown})."
  info "Periksa log: tail -n 40 $LOG_FILE"
  info "Bila BOT_TOKEN masih placeholder, layanan tetap menjalankan API untuk wizard."
fi

# ----------------------------------------------------------------------
judul "6. Alamat & kode pemasangan"
LAN_IP="$(ip -4 -o addr show 2>/dev/null \
  | awk '{print $4}' | cut -d/ -f1 \
  | grep -E '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' \
  | grep -v '^100\.' | head -1)"
TS_IP="$(tailscale ip -4 2>/dev/null | head -1 || true)"
[ -z "$LAN_IP" ] && LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -z "$LAN_IP" ] && LAN_IP="127.0.0.1"

# Port yang benar-benar dipakai .env (bisa diubah pengguna, bukan selalu 8000).
PORT_APP="$(sed -n 's/^PORT=//p' "$TARGET_DIR/.env" 2>/dev/null | head -1 | tr -d '"'\''[:space:]')"
[ -z "$PORT_APP" ] && PORT_APP=8000

echo
echo "  ${TEBAL}IP LAN        :${NOL} $LAN_IP"
[ -n "$TS_IP" ] && echo "  ${TEBAL}IP Tailscale  :${NOL} $TS_IP"
echo "  ${TEBAL}Buka wizard   :${NOL} http://$LAN_IP:$PORT_APP/setup"
[ -n "$TS_IP" ] && echo "                   http://$TS_IP:$PORT_APP/setup"
echo "  ${TEBAL}Kode pemasangan:${NOL} ${KODE_PASANG:-'(lihat .setup-kode)'}"
echo "  ${TEBAL}Sandi dashboard:${NOL} lihat ADMIN_TOKEN di $TARGET_DIR/.env"
echo "  ${TEBAL}Log layanan    :${NOL} $LOG_FILE"
echo

if [ "$SUDAH_TERPASANG" -eq 1 ]; then
  echo "${HIJAU}Server sudah terpasang.${NOL} Berkas kode sudah diperbarui;"
  echo "database dan .env lama tidak diubah."
else
  echo "${TEBAL}Langkah berikutnya:${NOL}"
  echo "  1. Buka http://$LAN_IP:$PORT_APP/setup dari HP/komputer yang satu jaringan."
  echo "  2. Masukkan kode pemasangan di atas."
  echo "  3. Isi 5 langkah wizard, lalu tekan Simpan & Jalankan."
  echo "  4. Login dashboard di http://$LAN_IP:$PORT_APP/dashboard."
fi
echo
