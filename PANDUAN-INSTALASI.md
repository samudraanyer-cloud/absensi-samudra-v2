# Panduan Instalasi Absensi Samudra v2

Panduan ini untuk **pemilik toko**, bukan programmer. Ikuti dari atas ke bawah.
Perkiraan waktu: **60–120 menit** untuk satu toko, ditambah pemasangan box cabang.

**Box** di sini adalah STB Android (mis. Amlogic HG680P) yang sistemnya sudah
diganti menjadi Armbian/Ubuntu. Box menjadi server absensi di toko.

> Jangan mengubah berkas program (`.py`/`.sh`). Semua pengaturan lewat wizard
> `/setup` atau dashboard.

## 1. Yang perlu disiapkan

| Barang / akun | Keterangan |
|---|---|
| STB Android Amlogic | Mis. HG680P, akan di-flash Armbian/Ubuntu. |
| Media boot | microSD/USB 8 GB+ dan card reader. |
| Kabel LAN | Box ke port LAN router toko (bukan port WAN). |
| Router toko | Memberi IP ke box dan HP karyawan. |
| HP Android | Untuk wizard, bot Telegram, dan uji absen. |
| Akun Telegram | Untuk bot dan channel rekap. |
| Akun Tailscale (opsional) | Untuk cabang atau akses admin dari luar toko. |
| Laptop/PC | Untuk flashing dan SSH (bisa diganti aplikasi SSH di HP). |

Siapkan juga: **token bot** dari `@BotFather`, **Telegram ID admin** dari
`@userinfobot`, **ID channel** diawali `-100`, dan **CIDR WiFi toko**
(mis. `192.168.1.0/24`).

## 2. Gambaran hasil akhir

```
HP karyawan ──WiFi toko──> Router ──LAN──> Box server
                                      ├── Bot Telegram
                                      ├── Halaman absen  http://IP:8000
                                      └── Dashboard      http://IP:8000/dashboard
```

Box cabang dihubungkan ke pusat lewat **Tailscale**. HP karyawan tetap memakai
**WiFi toko**, bukan Tailscale.

## Langkah 1 — Siapkan box dan jaringan toko

### 1.1 Flash box dengan Armbian
1. Unduh image Armbian untuk Amlogic dari <https://www.armbian.com/download/>
   (pilih keluarga **Amlogic**) atau halaman box Anda di situs Armbian.
2. Tulis image ke microSD/USB memakai **balenaEtcher**
   (<https://etcher.balena.io/>).
3. Boot box sesuai petunjuk box Anda (biasanya tombol reset ditusuk saat
   menyalakan box, atau lewat USB Burning Tool).
4. Saat pertama menyala, buat sandi **root** Armbian. Catat sandi ini; ini bukan
   sandi dashboard.
5. Pilih instalasi **Minimal/CLI**, bukan desktop, agar box ringan.

Cek hasilnya:

```bash
uname -m
cat /etc/os-release | head -3
```

Harus muncul `aarch64`/`armv7l` dan sistem **Ubuntu/Debian/Armbian**. Jika box
sudah ber-Armbian, lewati bagian ini.

### 1.2 Sambungkan kabel LAN
1. Colok kabel LAN dari box ke **port LAN router toko**.
2. Nyalakan box, tunggu 1–2 menit.
3. Buka admin router (mis. `http://192.168.1.1`) → **Daftar klien/DHCP**.
4. Catat **IP LAN** box, mis. `192.168.1.50`. Sebaiknya jadikan IP tetap lewat
   *DHCP reservation* agar tidak berubah.

Alternatif dari dalam box: `hostname -I`.

### 1.3 Masuk SSH sebagai root

```bash
ssh root@192.168.1.50
```

Ganti IP sesuai box Anda. Ketik `yes` bila muncul fingerprint, lalu masukkan
sandi root Armbian. Prompt yang benar: `root@armbian:~#`.

## Langkah 2 — Ambil aplikasi dan jalankan installer

### 2.1 Ambil kode aplikasi

**Cara A — repo privat (disarankan):**

```bash
git clone https://github.com/NAMA-AKUN/absensi-samudra-v2.git
cd absensi-samudra-v2
```

Ganti `NAMA-AKUN` dengan alamat repo Anda. Jika diminta sandi, pakai
**personal access token** GitHub, bukan sandi akun.

**Cara B — unggah ZIP.** Dari laptop:

```bash
scp absensi-samudra-v2.zip root@192.168.1.50:/root/
```

Lalu di box:

```bash
apt install -y unzip
unzip absensi-samudra-v2.zip
cd absensi-samudra-v2
```

### 2.2 Jalankan installer

```bash
bash install.sh
```

Installer harus dijalankan sebagai **root**. Ia mengatur zona waktu
`Asia/Jakarta`, memasang Python/dependensi, menyalin aplikasi ke
`/opt/absensi-v2`, membuat `.env` dan sandi dashboard acak, membuat **kode
pemasangan 8 karakter**, lalu menyalakan layanan `absensi-v2`.

Contoh output yang harus terlihat:

```
=== Absensi Samudra v2 — Installer ===
✔ Paket dasar siap
✔ Berkas program disalin ke /opt/absensi-v2
✔ Dependensi Python terpasang
✔ .env dibuat dari .env.example
✔ Kode pemasangan baru dibuat
✔ Layanan absensi-v2 AKTIF

IP LAN         : 192.168.1.50
Buka wizard    : http://192.168.1.50:8000/setup
Kode pemasangan: A1B2C3D4
Sandi dashboard: lihat ADMIN_TOKEN di /opt/absensi-v2/.env
Log layanan    : /var/log/absensi-v2.log
```

Catat **IP LAN** dan **kode pemasangan**. Jika kode tidak terlihat lagi:

```bash
cat /opt/absensi-v2/.setup-kode
```

Installer **aman dijalankan ulang**: `.env`, database, dan kode pemasangan yang
sudah ada tidak ditimpa. Jika layanan belum `AKTIF` karena token masih kosong,
itu normal; wizard tetap bisa dibuka.

## Langkah 3 — Buka wizard dari HP
1. Sambungkan HP ke **WiFi toko yang sama** dengan box.
2. Buka `http://192.168.1.50:8000/setup`.
3. Masukkan **kode pemasangan 8 karakter** dari Langkah 2.
4. Tekan **Buka wizard**.

Harusnya muncul **Langkah 1 dari 5 — Identitas & Alamat**. Bila yang muncul
permintaan **sandi admin**, server sudah pernah dipasang: masukkan `ADMIN_TOKEN`
dari `/opt/absensi-v2/.env`. Kode pemasangan hanya untuk pemasangan awal.

## Langkah 4 — Isi 5 langkah wizard

### Persiapan data Telegram
**Token bot:** buka `@BotFather` → `/newbot` → isi nama dan username berakhiran
`bot` → salin token `123456789:AA...`.

**Telegram ID admin:** buka `@userinfobot` → Start → salin angka `Id`,
mis. `123456789`.

**Channel rekap:** buat channel, tambahkan bot sebagai **admin channel** (bukan
hanya anggota), lalu teruskan pesan channel ke `@userinfobot` untuk melihat ID.
ID harus diawali `-100`, mis. `-1001234567890`.

### Wizard 1 — Identitas & Alamat

| Isian | Contoh | Keterangan |
|---|---|---|
| Nama usaha | `Samudra Fotokopi & Percetakan` | Judul dashboard. |
| URL bot Telegram | `https://t.me/samudra_absen_bot` | Boleh kosong, bisa otomatis. |
| Host listen | `0.0.0.0` | Biarkan bawaan. |
| Port | `8000` | Biarkan, kecuali bentrok. |
| IP host terdeteksi | `192.168.1.50` | Dipakai HP karyawan. |

Tekan **Simpan & Lanjut**.

### Wizard 2 — Telegram

| Isian | Contoh | Keterangan |
|---|---|---|
| Token bot | `123456789:AAH...` | Dari `@BotFather`. |
| Telegram ID admin | `123456789` | Dari `@userinfobot`. |
| Channel rekap | `-1001234567890` | Bot harus admin channel. |
| Mode uji | tidak dicentang | Hanya untuk latihan tanpa kirim ke channel. |

Tekan **Uji Token** sampai muncul `✅ @namabot`, lalu **Uji Channel** sampai
muncul nama channel. Baru tekan **Simpan & Lanjut**.

### Wizard 3 — Cabang & Topologi
Pilih **Server ini ada di toko (1 cabang)** untuk toko tunggal, atau **Server
pusat + box agen di tiap cabang** bila multi-cabang. Untuk toko tunggal:

| Isian | Contoh |
|---|---|
| Kode toko | `TOKO1` |
| Nama toko | `Samudra Cabang Utama` |
| Jaringan IP HP karyawan | `192.168.1.0/24` |
| URL absen | `http://192.168.1.50:8000` |

`192.168.1.0/24` berarti semua HP ber-IP `192.168.1.x` dianggap di toko.
Sesuaikan dengan router Anda. Tekan **Simpan & Lanjut**.

### Wizard 4 — Jam Kerja & Bonus

| Isian | Senin–Sabtu | Minggu |
|---|---|---|
| Cutoff bonus pagi | `08:00` | `09:00` |
| Jam buka absen | `07:30` | `07:30` |
| Jam tutup absen | `08:30` | `09:30` |
| Bonus datang awal (Rp) | `5000` | `6000` |
| Bonus paling pagi (Rp) | `5000` | `5000` |
| Bonus juara 2 (Rp) | `4000` | `4000` |
| Bonus juara 3 (Rp) | `3000` | `3000` |

Angka hanya contoh; sesuaikan kesepakatan toko. Tekan **Simpan & Lanjut**.

### Wizard 5 — Keamanan & Terapkan
1. Periksa **Ringkasan**.
2. **Sandi dashboard (ADMIN_TOKEN):** kosongkan bila tidak ingin mengganti;
   installer sudah membuat sandi acak.
3. **Token panel teknis:** boleh dikosongkan.
4. Tekan **Simpan & Jalankan**. Muncul **Konfigurasi Tersimpan**, lalu layanan
   dijalankan ulang otomatis.

## Langkah 5 — Cek status hijau dan login dashboard

Tunggu 10–30 detik, lalu buka `http://192.168.1.50:8000/setup/status`. Semua
**5 cek** harus hijau:

| Cek | Yang diharapkan |
|---|---|
| Token bot | `OK — @namabot` |
| Channel rekap | `OK — nama channel` |
| Database | `OK — ... karyawan, ... toko` |
| Layanan | `active (absensi-v2)` |
| Port | `port 8000 mendengarkan` |

Jika ada yang merah, lihat **Troubleshooting**. Setelah hijau, buka
`http://192.168.1.50:8000/dashboard` dan masukkan `ADMIN_TOKEN`:

```bash
grep '^ADMIN_TOKEN=' /opt/absensi-v2/.env
```

Harusnya muncul **Ringkasan** berisi jumlah karyawan, kehadiran hari ini, bonus,
dan kasbon.

## Langkah 6 — Daftarkan karyawan dan uji absen

### 6.1 Karyawan mendaftar lewat bot
1. Karyawan buka bot → **Start** → `/start`.
2. Tekan **📝 Daftar Absensi**, isi **nama lengkap**, kirim.
3. Bila diminta, pastikan karyawan sudah bergabung ke channel rekap.

### 6.2 Admin mengaitkan karyawan
1. Di bot admin: **🛡️ Panel Admin → 👥 Karyawan → ➕ Tambah Karyawan**.
2. Ikuti 3 langkah: ID karyawan, nama lengkap, lalu gaji pokok. Peran default
   `karyawan`; ubah lewat detail karyawan bila perlu.
3. Bila karyawan sudah mendaftar sendiri, buka **✅ Persetujuan**, setujui, dan
   kaitkan ke ID karyawan yang benar.

Harusnya karyawan menerima pesan bahwa akunnya terhubung dan menu karyawan
muncul.

### 6.3 Uji absen
1. Sambungkan HP karyawan ke **WiFi toko**.
2. Buka bot → **📍 Absen** → **🏪 Absen di [nama toko]**.
3. Browser terbuka dan menampilkan **ABSENSI BERHASIL**.

Di luar jam absen, pakai **🧪 Test [nama toko]**; tes tidak mencatat absen dan
tidak mengirim notifikasi. Cek hasil di dashboard **Ringkasan** dan channel.

## Langkah 7 — Pasang box cabang (bila multi-cabang)

Lakukan hanya jika memilih topologi **Server pusat + box agen**.

### 7.1 Siapkan box cabang
1. Flash box cabang seperti Langkah 1, sambungkan ke LAN router cabang, cari IP
   LAN, lalu masuk SSH.
2. Pasang Tailscale dengan akun **sama** seperti pusat:

```bash
tailscale up --accept-routes
```

Buka tautan yang muncul, login, lalu `tailscale ip -4`. Catat IP Tailscale box
cabang, mis. `100.64.1.10`.

### 7.2 Jalankan skrip dari wizard pusat
Di wizard pusat Langkah 3, klik **Unduh skrip** atau salin perintahnya. Di box
cabang (ganti IP pusat dengan IP Tailscale pusat):

```bash
curl -fsSL http://100.64.43.50:8000/setup/skrip-cabang -o pemasangan-cabang.sh
bash pemasangan-cabang.sh TOKO2 100.64.43.50
```

`TOKO2` harus sama dengan kode toko di dashboard pusat; `100.64.43.50` adalah IP
Tailscale server pusat. Skrip menampilkan **IP LAN**, **IP Tailscale** box
cabang, dan layanan `shop-agent` aktif.

### 7.3 Daftarkan box cabang di pusat
Kembali ke wizard pusat Langkah 3, isi baris cabang:

| Kolom | Contoh |
|---|---|
| Kode | `TOKO2` |
| Nama | `Samudra Cabang Pasar` |
| IP LAN box | `192.168.10.5` |
| IP Tailscale box | `100.64.1.10` |
| CIDR WiFi tambahan | `192.168.10.0/24` |

Tekan **Simpan & Lanjut**, lalu **Simpan & Jalankan** di Langkah 5.

### 7.4 Uji absen cabang
HP karyawan cabang tersambung ke WiFi cabang → bot → **📍 Absen → 🏪 Absen di
[cabang]**. Pastikan kartu berhasil muncul dan lokasi tercatat di dashboard
pusat.

## Troubleshooting

| Gejala | Penyebab umum | Solusi |
|---|---|---|
| Bot tidak menjawab `/start` | Token salah, layanan mati, bot belum di-start | Cek `systemctl status absensi-v2`; buka `/setup/status`; pastikan token valid dan layanan `active`. |
| `/setup` tidak terbuka | HP beda jaringan, IP salah, port tertutup | Pastikan HP di WiFi toko; cek `hostname -I`; buka `http://IP:8000/setup`; cek `ss -lntp \| grep :8000`. |
| Kode pemasangan ditolak | Salah ketik, `O` vs `0`, kode sudah diganti | Baca `cat /opt/absensi-v2/.setup-kode`; salin-tempel, jangan diketik manual. |
| Token bot invalid | Token salah, sudah di-revoke, ada spasi | Buat token baru di `@BotFather` (`/token`/`/revoke`), isi ulang di Wizard 2. |
| Channel bukan admin | Bot hanya anggota, ID channel salah | Jadikan bot **admin** channel; pastikan ID diawali `-100`; tekan **Uji Channel**. |
| Absen ditolak “IP bukan jaringan toko” | HP tidak di WiFi toko, CIDR salah, WiFi tamu | Sambungkan ke WiFi toko; sesuaikan CIDR (mis. `192.168.1.0/24`); matikan isolasi klien/WiFi tamu. |
| HP memakai Tailscale, IP terdeteksi `100.x` | Tailscale aktif di HP karyawan | Matikan Tailscale di HP karyawan; Tailscale hanya untuk box cabang dan admin. |
| Jam absen meleset / zona waktu salah | Box memakai UTC | `timedatectl set-timezone Asia/Jakarta`; cek `date`; restart layanan. |
| Layanan mati | Crash, token bermasalah, port bentrok | `systemctl status absensi-v2`; `tail -n 50 /var/log/absensi-v2.log`; perbaiki lalu restart. |
| Port bentrok | Aplikasi lain memakai 8000 | `ss -lntp \| grep :8000`; hentikan aplikasi itu atau ganti port di Wizard 1. |
| Sandi dashboard lupa | `ADMIN_TOKEN` tidak dicatat | `grep '^ADMIN_TOKEN=' /opt/absensi-v2/.env` sebagai root; ganti lewat Wizard 5 bila perlu. |

## Perawatan rutin

**Backup.** Buka dashboard → **🧰 Panel Admin → 💾 Backup** → **💾 Buat backup
sekarang**. Untuk harian otomatis, isi jam `23:30` lalu tekan **⏰ Pasang jadwal
harian**. Arsip tersimpan di `/root/backup-absensi` (bawaan), 30 arsip terakhir.
Backup berisi database, kode, dan `.env`, jadi simpan di tempat aman.

**Update kode.**

```bash
cd absensi-samudra-v2
git pull
bash install.sh
```

Installer memperbarui program tanpa menimpa `.env`, database, atau kode
pemasangan. Tetap buat backup sebelum update.

**Ganti token bot.** Di `@BotFather` pilih bot → `/revoke` atau `/token`. Buka
wizard `/setup`, masuk dengan `ADMIN_TOKEN`, lalu Wizard 2 → **Ganti token** →
isi token baru → **Uji Token** → simpan. Alternatif: edit `BOT_TOKEN` di
`/opt/absensi-v2/.env`, lalu `systemctl restart absensi-v2`.

**Restart layanan.**

```bash
systemctl restart absensi-v2
systemctl status absensi-v2 --no-pager
tail -n 50 /var/log/absensi-v2.log
```

## Keamanan

- `.env` berisi token dan sandi. Pastikan `chmod 600 /opt/absensi-v2/.env`.
- **Kode pemasangan hanya untuk sekali pemasangan.** Setelah wizard selesai,
  kode tidak diperlukan lagi. Jangan kirim ke chat/grup.
- `ADMIN_TOKEN` harus panjang dan acak; jangan memakai `123456` atau nama toko.
- **Jangan membuka port 8000 ke internet** lewat port forwarding. Cukup akses
  dari WiFi toko.
- Untuk admin dari luar toko, gunakan **Tailscale**, bukan IP publik.
- Jadikan channel rekap **privat** dan hanya berisi karyawan.
- Ganti token bila bocor, lalu jalankan ulang wizard. Simpan backup di tempat
  aman karena berisi salinan `.env`.

## Setelah selesai

- Operasional harian: [`PANDUAN-PENGGUNAAN.md`](PANDUAN-PENGGUNAAN.md).
- Detail menu, data, dan arsitektur:
  [`PRESENTASI-ABSENSI-V2.md`](PRESENTASI-ABSENSI-V2.md).
