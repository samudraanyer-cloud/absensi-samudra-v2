# Panduan Penggunaan Absensi Samudra v2

Panduan ini untuk pemakaian sehari-hari. Untuk pemasangan pertama, baca
[`PANDUAN-INSTALASI.md`](PANDUAN-INSTALASI.md). Detail teknis semua menu ada di
[`PRESENTASI-ABSENSI-V2.md`](PRESENTASI-ABSENSI-V2.md).

## 1. Dua peran pengguna

| Peran | Masuk lewat | Yang bisa dilakukan |
|---|---|---|
| **Karyawan** | Bot Telegram | Absen, lihat bonus/gaji, lihat kasbon, ajukan libur, lihat lembur, ubah profil, lihat peringkat. |
| **Admin** | Bot Telegram dan dashboard web | Semua menu karyawan, ditambah persetujuan, data karyawan, absen manual, penggajian, kasbon, aturan bonus, laporan, toko/cabang, status server, backup. |

Admin adalah pemilik/toko yang Telegram ID-nya terdaftar sebagai admin. Karyawan
biasa tidak melihat tombol **🛡️ Panel Admin**.

## 2. Alur karyawan

1. Buka bot, tekan **Start**, lalu `/start`.
2. Tekan **📝 Daftar Absensi**, isi **nama lengkap**, kirim.
3. Jika diminta, bergabunglah ke channel rekap. Tunggu admin mengaitkan akun
   Telegram Anda ke ID karyawan.
4. Setelah dikaitkan, menu utama muncul: **📍 Absen, 🎁 Bonus, 💸 Kasbon,
   🏖️ Libur, 🌙 Lembur, 👤 Profil, 🏆 Peringkat**.
5. Untuk absen: sambungkan HP ke **WiFi toko**, buka **📍 Absen**, lalu tekan
   tombol **🏪 Absen di [nama toko]**. Tombol membuka halaman absen di browser.
6. Halaman menampilkan **ABSENSI BERHASIL** bila lokasi dan jam absen sah.
   Gunakan **🧪 Test [toko]** untuk mencoba koneksi; tes tidak mencatat absen.
7. Bonus masuk otomatis ke **saldo bonus** setelah absen sah dan cutoff lewat.
   Lihat di **🎁 Bonus → 💰 Saldo** dan **📜 Riwayat Bonus**.
8. Saat gaji diserahkan, karyawan mendapat pemberitahuan. Buka **🎁 Bonus →
   💼 Persetujuan Gaji**, periksa rincian, lalu tekan **✅ Setuju / Terima**
   setelah uang benar-benar diterima.

Di luar jam absen, absen tidak bisa dicatat sendiri. Hubungi admin agar
dicatat lewat **Absen Manual**.

## 3. Menu admin di bot

Buka **🛡️ Panel Admin**. Menu yang tersedia:

| Menu | Fungsi praktis |
|---|---|
| **📊 Ringkasan** | Jumlah hadir, libur, belum absen, persetujuan, kasbon pending hari ini. |
| **✅ Persetujuan** | Setujui/tolak pendaftaran karyawan baru dan permintaan ubah nama. |
| **👥 Karyawan** | Tambah/edit karyawan, atur gaji pokok, lihat riwayat, nonaktifkan/aktifkan. |
| **📝 Input Manual** | Catat absen yang terlewat (tanggal, jam, alasan) dan input kasbon/lembur. |
| **💸 Penggajian** | Daftar slip, atur potongan kasbon, cetak slip, **Serahkan Gaji**, tandai diterima. |
| **💸 Kasbon** (di Input Manual) | Catat kasbon baru, lihat kasbon aktif/lunas, ubah/hapus selama belum dipotong gaji. |
| **⚙️ Aturan Bonus** | Atur cutoff, nominal, dan jam absen; lihat bonus per karyawan lewat detail karyawan/laporan. |
| **📈 Laporan / 🏆 Peringkat** | Rekap gaji, bonus, kasbon, absen, libur, lembur; peringkat terpagi. |
| **🔗 Link Absen** | Kelola toko/cabang, kode toko, alamat absen, dan CIDR WiFi. |
| **🔄⚙️ Sistem** | Status server, info perangkat, restart layanan, backup, diagnosa, panduan. |

Untuk menambah karyawan: **👥 Karyawan → ➕ Tambah Karyawan**, lalu ikuti 3
langkah: ID karyawan (mis. `EMP-002`), nama lengkap, dan gaji pokok.

Untuk mengaitkan karyawan yang sudah mendaftar sendiri: **✅ Persetujuan →
🔗 Kaitkan #nomor**, lalu pilih ID karyawan yang sesuai.

## 4. Dashboard web

Buka `http://IP-BOX:8000/dashboard`, masukkan `ADMIN_TOKEN`. Menu:

| Halaman | Isi |
|---|---|
| **🏠 Ringkasan** | Kehadiran hari ini, libur, total bonus, gaji menunggu, kasbon aktif, pintu cepat. |
| **👥 Karyawan** | Tambah karyawan, ubah nama/gaji/peran, lihat saldo bonus dan HP terdaftar. |
| **💸 Kasbon** | Input kasbon, lihat status menunggu/disetujui/lunas, ubah/hapus. |
| **🌙 Lembur** | Catat lembur, lihat saldo lembur dan pengajuan hari ini. |
| **🔗 Toko** | Atur toko/cabang, alamat agen, dan jaringan IP absen. |
| **⚙️ Aturan** | Atur cutoff, jendela absen, dan nominal bonus. |

Di dashboard ada pintu **🧰 Panel Admin** untuk berkas, database, menu bot, log,
**backup**, diagnosa, pengaturan, dan restart layanan. Alamat langsungnya
`http://IP-BOX:8000/panel/`.

## 5. Aturan bonus dan gaji yang berlaku

### Gaji
- **Gaji bersifat nominal tetap** sesuai gaji pokok yang diatur admin untuk
  setiap karyawan. Besarnya **bukan** hasil penjumlahan absensi.
- Absensi dipakai untuk bonus dan administrasi kehadiran, bukan untuk
  menghitung ulang gaji pokok.
- Gaji yang diterima = **gaji pokok + bonus + lembur − potongan kasbon**.
- Jika karyawan tidak masuk, gaji pokok tidak otomatis berkurang. Sanksi
  ketidakhadiran, bila ada, diputuskan admin di luar perhitungan otomatis.

### Bonus
- **Bonus datang pagi (OnTime):** absen sebelum cutoff. Contoh: Senin–Sabtu
  sebelum `08:00` mendapat `Rp 5.000`; Minggu sebelum `09:00` mendapat
  `Rp 6.000`.
- **Bonus terpagi (GerCep):** urutan absen tercepat hari itu. Contoh: urutan 1
  `Rp 5.000`, urutan 2 `Rp 4.000`, urutan 3 `Rp 3.000`.
- Satu hari maksimal bonus datang pagi + bonus urutan pertama (contoh
  `Rp 10.000`).
- Absen harus di dalam **jam buka–tutup absen** dan dari **WiFi toko**.
- Bonus masuk ke saldo, dicairkan bersama gaji, lalu **saldo direset ke Rp 0**
  untuk periode berikutnya. Riwayat tetap tersimpan.
- Perubahan nominal oleh admin berlaku untuk hari itu dan seterusnya; bonus
  yang sudah tercatat tidak berubah.

### Kasbon dan lembur
- Kasbon yang disetujui **dipotong saat gaji diserahkan**. Sisa kasbon (bila
  potongan tidak penuh) tetap tercatat untuk gaji berikutnya.
- Lembur dapat dibayar tunai atau masuk saldo, lalu ikut diperhitungkan saat
  gaji sesuai keputusan admin.

## 6. Rutinitas harian dan mingguan

**Setiap pagi (admin):**
1. Cek **📊 Ringkasan** atau dashboard: server hidup, kehadiran masuk.
2. Buka **✅ Persetujuan** bila ada karyawan baru.
3. Pantau channel rekap dan pesan karyawan yang absennya terlewat.
4. Catat absen susulan lewat **📝 Input Manual → Absen Manual** (maksimal 31
   hari ke belakang, tidak boleh tanggal masa depan).

**Setiap tutup toko:**
1. Cocokkan daftar hadir dengan kondisi lapangan.
2. Selesaikan kasbon/lembur yang masih pending.
3. Pastikan backup harian berjalan (lihat bagian 7).

**Mingguan:**
1. Tinjau **📈 Laporan** bonus, absen, kasbon, dan lembur.
2. Periksa **🏆 Peringkat** bila ada sengketa bonus terpagi.
3. Cek saldo kasbon karyawan dan potongan yang akan masuk gaji.
4. Uji satu kali proses backup/pemulihan di komputer lain.

**Menjelang gajian:**
1. Buka **💸 Penggajian**, tekan **🔄 Segarkan Semua** agar angka terbaru.
2. Periksa gaji pokok, bonus, lembur, dan potongan kasbon tiap slip.
3. Cetak slip, serahkan gaji, lalu tandai **📨 Serahkan Gaji**.
4. Karyawan menekan **✅ Setuju / Terima** di bot. Setelah itu bonus direset
   untuk periode berikutnya.

## 7. Backup dan pemulihan

- Buka dashboard → **🧰 Panel Admin → 💾 Backup**.
- Klik **💾 Buat backup sekarang** untuk backup manual.
- Isi jam `23:30` lalu klik **⏰ Pasang jadwal harian** untuk backup otomatis.
- Arsip tersimpan di `/root/backup-absensi` (bawaan), maksimal 30 arsip.
- Untuk memulihkan, pilih arsip → centang **saya yakin** → **⏪ Pulihkan DB**.
  Sistem menyimpan salinan database saat ini lebih dulu.
- Backup berisi database, kode, dan `.env`; simpan di tempat aman.

## 8. Pertanyaan yang sering ditanya karyawan

**“Kenapa absen saya ditolak, padahal sudah menekan tombol?”**
Pastikan HP terhubung **WiFi toko**, bukan data seluler/WiFi tetangga. Matikan
Tailscale di HP. Coba **🧪 Test [toko]** lebih dulu.

**“Sudah absen, tapi tidak muncul di riwayat.”**
Periksa **📍 Absen → 📜 Riwayat Absen**. Jika tetap tidak ada, hubungi admin
untuk dicatat lewat Absen Manual.

**“Kenapa bonus saya tidak masuk?”**
Bonus hanya untuk absen sah sebelum cutoff di dalam jam absen. Cek **🎁 Bonus →
💰 Saldo** dan **📜 Riwayat Bonus**. Bonus juga baru terlihat setelah rekap pagi.

**“Kenapa bonus saya lebih kecil dari teman?”**
Nominal tergantung jam absen, urutan terpagi, dan hari (Senin–Sabtu berbeda
dengan Minggu). Bonus urutan 2/3 lebih kecil dari urutan 1.

**“Apakah gaji saya berkurang kalau tidak absen?”**
Gaji pokok bersifat tetap dan tidak dihitung dari absensi. Yang bisa hilang
adalah bonus hari itu. Sanksi lain, bila ada, diatur admin.

**“Kapan kasbon dipotong?”**
Saat gaji diserahkan. Lihat sisa kasbon di **💸 Kasbon → 💵 Sisa Kasbon**.

**“Saya sudah terima uangnya, kenapa status gaji belum lunas?”**
Buka **🎁 Bonus → 💼 Persetujuan Gaji**, lalu tekan **✅ Setuju / Terima**.

**“Saya ganti HP/nomor Telegram.”**
Hubungi admin. Admin memperbarui data karyawan lewat **👥 Karyawan** agar akun
Telegram baru bisa dikaitkan.

**“Akses dari luar toko bagaimana?”**
Karyawan tetap harus absen dari WiFi toko. Admin dapat membuka dashboard dari
luar toko memakai **Tailscale**, bukan IP publik.

## 9. Bila ada masalah

1. Cek **🔄⚙️ Sistem → 📊 Status Lengkap** di bot admin.
2. Cek dashboard dan pastikan layanan serta port hijau.
3. Untuk masalah teknis yang lebih dalam, lihat bagian **Troubleshooting** di
   [`PANDUAN-INSTALASI.md`](PANDUAN-INSTALASI.md).
4. Untuk penjelasan lengkap setiap menu dan alur data, buka
   [`PRESENTASI-ABSENSI-V2.md`](PRESENTASI-ABSENSI-V2.md).
