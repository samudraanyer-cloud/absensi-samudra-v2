#!/usr/bin/env bash
# ======================================================================
#  pemasangan-pantau.sh — izinkan server PUSAT membaca CPU/RAM/suhu box ini.
#
#  Jalankan di BOX CABANG (sebagai root), setelah Tailscale tersambung:
#
#     bash pemasangan-pantau.sh
#
#  Skrip ini hanya menambah SATU kunci publik di ~/.ssh/authorized_keys,
#  dibatasi hanya dari jaringan Tailscale (100.64.0.0/10). Tidak mengubah
#  konfigurasi sshd, tidak menyentuh password root, tidak menyimpan data.
#  Aman dijalankan berulang (idempoten).
# ======================================================================
set -uo pipefail

HIJAU=$'\033[32m'; MERAH=$'\033[31m'; KUNING=$'\033[33m'; TEBAL=$'\033[1m'; NOL=$'\033[0m'
ok()   { echo "  ${HIJAU}✔${NOL} $*"; }
gagal(){ echo "  ${MERAH}✘${NOL} $*"; }
info() { echo "  ${KUNING}•${NOL} $*"; }
judul(){ echo; echo "${TEBAL}=== $* ===${NOL}"; }

KUNCI_PUSAT="${1:-__PUBKEY__}"
AUTH_KEYS="${AUTH_KEYS:-/root/.ssh/authorized_keys}"
BATAS="${PANTAU_FROM:-100.64.0.0/10}"     # hanya dari Tailscale
PENANDA="pantau-pusat-absensi"

if [ "$(id -u)" -ne 0 ]; then
  gagal "Jalankan sebagai root: sudo bash $0"
  exit 1
fi

judul "Izin pantau dari server pusat"
info "Box    : $(hostname)"
info "Kunci  : ${KUNCI_PUSAT:0:40}…"

if [ -z "$KUNCI_PUSAT" ] || [ "$KUNCI_PUSAT" = "__PUBKEY__" ] \
   || ! printf '%s' "$KUNCI_PUSAT" | grep -qE '^(ssh-|ecdsa-)'; then
  gagal "Kunci publik pusat belum ada di dalam skrip."
  info "Unduh ulang skrip dari wizard pusat (Langkah 3 → Pantau box cabang),"
  info "atau jalankan: bash $0 \"ssh-ed25519 AAAA... admin@pusat\""
  exit 1
fi

judul "1. Pastikan SSH server hidup"
if ! command -v sshd >/dev/null 2>&1; then
  info "Memasang openssh-server…"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq >/dev/null 2>&1
  apt-get install -y -qq openssh-server >/dev/null 2>&1
fi
if command -v sshd >/dev/null 2>&1; then
  systemctl enable --now ssh >/dev/null 2>&1 || systemctl enable --now sshd >/dev/null 2>&1
  if systemctl is-active --quiet ssh 2>/dev/null || systemctl is-active --quiet sshd 2>/dev/null; then
    ok "SSH server aktif (port 22)"
  else
    gagal "SSH server tidak mau aktif — periksa: systemctl status ssh"
  fi
else
  gagal "openssh-server gagal dipasang — periksa koneksi internet box."
  exit 1
fi

judul "2. Pasang kunci publik pusat"
mkdir -p "$(dirname "$AUTH_KEYS")"
chmod 700 "$(dirname "$AUTH_KEYS")" 2>/dev/null || true
touch "$AUTH_KEYS"
chmod 600 "$AUTH_KEYS"

INTI_KUNCI="$(printf '%s' "$KUNCI_PUSAT" | awk '{print $1" "$2}')"
if grep -qF "$INTI_KUNCI" "$AUTH_KEYS" 2>/dev/null; then
  ok "Kunci pusat sudah terpasang — tidak ditambah ulang"
else
  printf 'from="%s",no-agent-forwarding,no-port-forwarding,no-pty %s %s\n' \
    "$BATAS" "$INTI_KUNCI" "$PENANDA@$(hostname)" >> "$AUTH_KEYS"
  ok "Kunci pusat ditambahkan (hanya dari $BATAS)"
fi

judul "3. Periksa hasil"
JUMLAH="$(grep -c "$PENANDA" "$AUTH_KEYS" 2>/dev/null || echo 0)"
info "Baris pantau di $AUTH_KEYS: $JUMLAH"
if command -v tailscale >/dev/null 2>&1; then
  TS="$(tailscale ip -4 2>/dev/null | head -1)"
  [ -n "$TS" ] && info "IP Tailscale box ini: $TS" || info "Tailscale belum login (jalankan: tailscale up)"
fi
info "Uji dari pusat: ssh root@$(hostname) hostname  (atau tombol Uji SSH di wizard)"

echo
echo "${HIJAU}Selesai.${NOL} Server pusat sekarang bisa membaca kondisi box ini"
echo "lewat Tailscale. Cek di bot: 🛡️ Panel Admin → 🏬 Cabang → Pantau."
