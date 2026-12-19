"""Tema antarmuka Pi-hole bersama untuk dashboard, setup, dan panel admin.

Berkas ini murni tampilan: hanya berisi konstanta CSS. Dimuat TERAKHIR oleh
masing-masing modul agar menimpa variabel/kelas lama tanpa menghapusnya.
"""

TEMA_PI = r"""
/* ===================== tema Pi-hole ===================== */
:root,html{
  color-scheme:dark;
  --bg:#0b0f14;--bg-2:#0b0f14;--bg2:#0b0f14;
  --surface:#131a22;--surface-2:#131a22;--surface-3:#1b2733;
  --kartu:#131a22;--kartu2:#131a22;
  --line:#1f2a35;--line-soft:#1f2a35;--garis:#1f2a35;
  --text:#e6edf3;--teks:#e6edf3;
  --dim:#8b98a5;--redup:#8b98a5;--mute:#8b98a5;--samar:#8b98a5;
  --teal:#22c1a4;--sky:#22c1a4;--langit:#22c1a4;
  --ok:#22c1a4;--warn:#d6a01e;--bad:#e5534b;
  --r:8px;--r-sm:6px;
  --shadow:none;--focus:0 0 0 2px rgba(34,193,164,.35);
}
*{box-sizing:border-box}
body{
  font-family:-apple-system,"Segoe UI",Roboto,sans-serif!important;
  font-size:14px!important;line-height:1.5!important;
  color:#e6edf3!important;background:#0b0f14!important;background-image:none!important;
  background-attachment:scroll!important;-webkit-font-smoothing:antialiased;
}
a{color:#22c1a4!important}
a:hover{text-decoration:underline;text-underline-offset:3px}
:focus-visible{outline:2px solid #22c1a4!important;outline-offset:2px!important}

/* ---------- header & nav vertikal ---------- */
header{
  display:flex!important;flex-direction:column!important;align-items:stretch!important;
  gap:10px!important;padding:14px 20px!important;background:#131a22!important;
  border-bottom:1px solid #1f2a35!important;box-shadow:none!important;
  backdrop-filter:none!important;-webkit-backdrop-filter:none!important;
}
.brand{display:flex!important;align-items:center!important;gap:10px!important}
.brand-mark{
  width:34px!important;height:34px!important;border-radius:8px!important;font-size:16px!important;
  background:#1b2733!important;border:1px solid #1f2a35!important;box-shadow:none!important;
}
header h1{font-size:20px!important;line-height:1.2!important;font-weight:600!important;
  color:#e6edf3!important;max-width:none!important;white-space:normal!important}
.brand-text p{font-size:11px!important;letter-spacing:.1em!important;color:#8b98a5!important;
  font-weight:600!important}
nav{
  display:flex!important;flex-direction:column!important;align-items:stretch!important;
  gap:2px!important;width:100%!important;margin:0!important;flex-wrap:nowrap!important;
}
nav a{
  display:flex!important;align-items:center!important;gap:8px!important;
  padding:8px 12px!important;border:0!important;border-left:3px solid transparent!important;
  border-radius:6px!important;background:transparent!important;color:#8b98a5!important;
  font-size:13px!important;font-weight:500!important;box-shadow:none!important;
  text-decoration:none!important;width:auto!important;
}
nav a:hover{background:#161f28!important;color:#e6edf3!important;text-decoration:none!important}
nav a.on,nav a[aria-current="page"]{
  background:#1b2733!important;border-left-color:#22c1a4!important;
  color:#e6edf3!important;font-weight:600!important;
}
nav a.nav-back{display:flex!important;color:#8b98a5!important;font-size:12px!important;
  padding:4px 12px 10px!important;border-left-color:transparent!important}
nav a.nav-back:hover{background:transparent!important;color:#22c1a4!important}
nav a.nav-exit{color:#e5534b!important;border-left-color:transparent!important;background:transparent!important}
nav a.nav-exit:hover{background:rgba(229,83,75,.12)!important;color:#e5534b!important}
nav .nav-sep,nav .sep{display:none!important}
.nav-toggle{display:none!important}

.nav-grup{display:flex!important;flex-direction:column!important;gap:1px!important;
  width:100%!important;margin:8px 0 0!important;align-items:stretch!important}
.nav-grup:first-child{margin-top:0!important}
.nav-grup .judul{display:block!important;padding:6px 12px 4px!important;
  font-size:11px!important;letter-spacing:.12em!important;text-transform:uppercase!important;
  color:#8b98a5!important;font-weight:600!important}
.nav-grup-teknisi{margin-top:14px!important;padding-top:10px!important;
  border-top:1px solid #1f2a35!important}
.nav-lain{width:100%!important}
.nav-lain>summary{display:block!important;padding:8px 12px!important;border-radius:6px!important;
  background:transparent!important;color:#8b98a5!important;font-size:13px!important;
  font-weight:500!important;cursor:pointer}
.nav-lain>summary:hover{background:#161f28!important;color:#e6edf3!important}
.nav-lain .isi{position:static!important;min-width:0!important;padding:1px 0 1px 12px!important;
  background:transparent!important;border:0!important;box-shadow:none!important}
.nav-lain .isi a{background:transparent!important;padding:8px 12px!important}
.nav-pintas{display:flex!important;flex-direction:column!important;gap:2px!important;
  width:100%!important;padding:0 0 8px!important;margin:0 0 4px!important;
  border-bottom:1px solid #1f2a35!important}

/* ---------- kerangka halaman: sidebar + konten (ala Pi-hole) ---------- */
body{display:grid!important;grid-template-columns:240px minmax(0,1fr)!important;
  grid-template-areas:"sisi isi" "sisi kaki"!important;
  align-content:start!important;min-height:100vh!important;margin:0!important;
  column-gap:0!important;row-gap:0!important}
header{grid-area:sisi!important;position:sticky!important;top:0!important;
  height:100vh!important;max-height:100vh!important;overflow-x:hidden!important;
  overflow-y:auto!important;flex-wrap:nowrap!important;
  border-bottom:0!important;border-right:1px solid #1f2a35!important;
  padding:14px 12px!important;align-self:start!important}
main{grid-area:isi!important;width:100%!important;max-width:980px!important;
  margin:0 auto!important;padding:24px 28px!important;min-width:0!important}
.foot{grid-area:kaki!important;width:100%!important;max-width:980px!important;
  margin:0 auto!important;padding:0 28px 24px!important;border-top:0!important}
.foot{color:#8b98a5!important;font-size:11.5px!important;border-top:1px solid #1f2a35!important;
  margin-top:24px!important}
h1,.judul,.page-title{font-size:20px!important;line-height:1.25!important;
  font-weight:600!important;letter-spacing:0!important;color:#e6edf3!important;
  text-transform:none!important}
.page-title::before,h2::before{display:none!important}
h2{margin:22px 0 10px!important;font-size:13px!important;line-height:1.4!important;
  letter-spacing:.06em!important;text-transform:uppercase!important;color:#8b98a5!important;
  font-weight:600!important;display:block!important}
h3{font-size:15px!important;font-weight:600!important;color:#e6edf3!important}
.sub,.page-sub,.petunjuk,.catatan,.hint,.kecil,.muted,.kpi-note,.page-meta{
  font-size:13px!important;color:#8b98a5!important}
.eyebrow{font-size:11px!important;letter-spacing:.14em!important;color:#22c1a4!important;
  text-transform:uppercase!important;font-weight:600!important}

/* ---------- kartu ---------- */
.kartu,.card,.kpi,.emp,.login,.login-card,.kartu-atur,details{
  background:#131a22!important;border:1px solid #1f2a35!important;border-radius:8px!important;
  box-shadow:none!important;
}
.kartu,.card,.login-card{padding:18px!important;margin-bottom:16px!important}
.kpi{padding:16px!important;margin-bottom:0!important}
.kpi::after{display:none!important}
.kpi:hover{transform:none!important;border-color:#1f2a35!important}
.kpi b,.kpi-value{font-size:22px!important;color:#e6edf3!important}
.kpi-icon{background:#1b2733!important;border-color:#1f2a35!important;border-radius:6px!important}
h2+*,.kartu+.kartu{margin-top:16px!important}
.kartu-atur .dalam{padding:16px 18px!important;gap:14px!important}
.kartu-atur .nomor{width:26px!important;height:26px!important;font-size:12px!important;
  background:#1b2733!important;border:1px solid #1f2a35!important;color:#22c1a4!important}
.kartu-atur .kaki{padding:10px 18px!important;border-top:1px solid #1f2a35!important;
  background:transparent!important}
.daftar-atur .kartu-atur+.kartu-atur{border-top:1px solid #1f2a35!important}
.daftar-atur .kartu-atur:first-child,.daftar-atur .kartu-atur:last-child,
.kartu-atur+.kartu-atur{border-radius:8px!important}
details>summary{background:#131a22!important;padding:12px 16px!important}
details>summary:hover{color:#22c1a4!important}

/* ---------- badge / status ---------- */
.pil,.pill{padding:2px 9px!important;border-radius:999px!important;font-size:11px!important;
  line-height:1.5!important;font-weight:600!important;border:1px solid #2a3947!important;
  background:#1b2733!important;color:#8b98a5!important}
.pil.ok,.pill.ok,.chip.ok{background:rgba(34,193,164,.12)!important;
  border-color:rgba(34,193,164,.45)!important;color:#22c1a4!important}
.pil.bad,.pill.bad,.chip.bad{background:rgba(229,83,75,.12)!important;
  border-color:rgba(229,83,75,.45)!important;color:#e5534b!important}
.pil.warn,.pill.wait,.chip.warn{background:rgba(214,160,30,.12)!important;
  border-color:rgba(214,160,30,.45)!important;color:#d6a01e!important}
.pil.neutral,.pill.neutral{background:#1b2733!important;border-color:#1f2a35!important;
  color:#8b98a5!important}
.chip{padding:10px 14px!important;border-radius:8px!important;font-size:13px!important;
  border:1px solid #1f2a35!important;background:#131a22!important;color:#e6edf3!important}
.chip .bantu{color:#8b98a5!important}
.baris-chip .chip{flex:1 1 200px}
.ringkas-status,.ringkasan-status{display:flex!important;flex-wrap:wrap!important;
  gap:8px!important;margin:0 0 16px!important}

/* ---------- baris setting ---------- */
.baris-fitur{display:flex!important;align-items:center!important;gap:16px!important;
  padding:12px 0!important;margin:0!important;border:0!important;
  border-bottom:1px solid #1f2a35!important;border-radius:0!important;background:transparent!important}
.baris-fitur:last-child{border-bottom:0!important}
.baris-fitur .ket{flex:1 1 auto!important;min-width:0!important}
.baris-fitur .ket b{font-size:14px!important;font-weight:600!important;color:#e6edf3!important}
.baris-fitur .ket span{font-size:12px!important;color:#8b98a5!important;margin-top:2px!important}
.baris-fitur .selalu{align-self:center!important}
.radio label{border:1px solid #1f2a35!important;border-radius:6px!important;
  background:#131a22!important}
.radio label:hover{border-color:#2a3947!important}

/* ---------- form ---------- */
label{display:block!important;font-size:12px!important;color:#8b98a5!important;
  font-weight:500!important;letter-spacing:0!important}
input,select,textarea{
  height:34px!important;padding:6px 10px!important;border:1px solid #2a3947!important;
  border-radius:6px!important;background:#0e151c!important;color:#e6edf3!important;
  font-family:inherit!important;font-size:13px!important;line-height:1.4!important;
  box-shadow:none!important;
}
textarea{height:auto!important;min-height:220px!important}
input[type=checkbox],input[type=radio]{height:auto!important;padding:0!important}
input:focus,select:focus,textarea:focus{outline:none!important;border-color:#22c1a4!important;
  box-shadow:none!important;background:#0e151c!important}
input::placeholder,textarea::placeholder{color:#6b7784!important}

/* ---------- tombol ---------- */
button,.tombol{
  display:inline-flex!important;align-items:center!important;justify-content:center!important;
  min-height:34px!important;height:34px!important;padding:0 14px!important;
  border:1px solid #2a3947!important;border-radius:6px!important;
  background:transparent!important;color:#e6edf3!important;
  font-family:inherit!important;font-size:13px!important;font-weight:600!important;
  line-height:1.2!important;cursor:pointer;box-shadow:none!important;transform:none!important;
}
button:hover,.tombol:hover{background:#161f28!important;border-color:#22c1a4!important;
  color:#e6edf3!important;filter:none!important;transform:none!important}
button.utama,.tombol.utama,.tombol-utama,button[type=submit]{
  background:#22c1a4!important;border-color:#22c1a4!important;color:#06231e!important;
}
button.utama:hover,.tombol.utama:hover,.tombol-utama:hover,button[type=submit]:hover{
  background:#2ad0b2!important;border-color:#2ad0b2!important;color:#06231e!important;
  filter:none!important;
}
button.bahaya,button.danger{background:transparent!important;border-color:#e5534b!important;
  color:#e5534b!important}
button.bahaya:hover,button.danger:hover{background:rgba(229,83,75,.12)!important;color:#e5534b!important}
button.ghost{background:transparent!important;border:1px solid #2a3947!important;color:#e6edf3!important}
button.mini,.tombol.mini{height:30px!important;min-height:30px!important;padding:0 10px!important;
  font-size:12px!important}
.aksi{gap:8px!important;margin-top:16px!important}

/* ---------- switch ---------- */
.switch{width:40px!important;height:22px!important}
.switch input{width:40px!important;height:22px!important;border-radius:999px!important;
  background:#0e151c!important;border:1px solid #2a3947!important}
.switch input::before{top:2px!important;left:2px!important;width:16px!important;
  height:16px!important;background:#8b98a5!important}
.switch input:checked{background:#22c1a4!important;border-color:#22c1a4!important}
.switch input:checked::before{left:20px!important;background:#06231e!important}
.switch input:focus-visible{outline:2px solid #22c1a4!important;outline-offset:2px!important}

/* ---------- tabel ---------- */
table{width:100%!important;border-collapse:collapse!important;font-size:13px!important}
thead th,table th{position:static!important;padding:10px 12px!important;
  background:transparent!important;border-bottom:1px solid #1f2a35!important;
  color:#8b98a5!important;font-size:11px!important;letter-spacing:.08em!important;
  text-transform:uppercase!important;font-weight:600!important;text-align:left!important}
tbody td,table td{padding:10px 12px!important;border-bottom:1px solid #1f2a35!important;
  vertical-align:middle!important}
tbody tr:nth-child(even),table tr:nth-child(even){background:transparent!important}
tbody tr:hover td,table tr:hover td{background:#161f28!important}
tbody tr:last-child td{border-bottom:0!important}
.table-wrap,.tabel-wrap{border:1px solid #1f2a35!important;border-radius:8px!important;
  background:#131a22!important;box-shadow:none!important}

/* ---------- baris komponen checklist ---------- */
#daftar-komponen{counter-reset:komp}
.baris-komponen{display:flex!important;align-items:center!important;gap:8px!important;
  padding:10px 0!important;margin:0!important;border-bottom:1px solid #1f2a35!important}
.baris-komponen:last-child{border-bottom:0!important}
.baris-komponen::before{counter-increment:komp;content:counter(komp);flex:0 0 auto;
  display:grid;place-items:center;width:24px;height:24px;border-radius:6px;
  background:#1b2733;border:1px solid #1f2a35;color:#8b98a5;font-size:12px;font-weight:600}
.baris-komponen input{flex:1 1 auto!important;min-width:0!important}
.baris-komponen button{height:30px!important;min-height:30px!important;padding:0 9px!important}

/* ---------- stepper ---------- */
.stepper{gap:4px!important}
.step{font-size:11px!important;color:#8b98a5!important}
.step .n{width:24px!important;height:24px!important;font-size:11px!important;
  background:#1b2733!important;border:1px solid #1f2a35!important}
.step::after{background:#1f2a35!important}
.step.on .n{background:#22c1a4!important;color:#06231e!important;border-color:#22c1a4!important}
.step.lewat .n{border-color:rgba(34,193,164,.5)!important;color:#22c1a4!important}

/* ---------- flash ---------- */
.flash{border-radius:6px!important;font-size:13px!important;box-shadow:none!important}

/* ---------- responsive ---------- */
@media(max-width:760px){
  header,header[data-buka] > nav{
    position:static!important;top:auto!important;left:auto!important;right:auto!important;
    bottom:auto!important;display:flex!important;flex-direction:column!important;
    padding:12px 14px!important;border-top:0!important;overflow:visible!important;
    background:#131a22!important;z-index:auto!important;
  }
  header > nav{display:flex!important}
  header[data-buka="0"] > nav{display:flex!important}
  header > nav a,header > nav .nav-lain>summary{width:100%!important;box-sizing:border-box!important}
  .nav-toggle{display:none!important}
  .nav-pintas{width:100%!important}
}
@media(max-width:640px){
  body{grid-template-columns:1fr!important;
    grid-template-areas:"sisi" "isi" "kaki"!important}
  header{position:static!important;height:auto!important;max-height:none!important;
    overflow:visible!important;border-right:0!important;border-bottom:1px solid #1f2a35!important}
  .brand{justify-content:space-between!important}
  /* menu lipat: nav disembunyikan sampai tombol Menu ditekan */
  .nav-toggle{display:inline-flex!important;align-items:center!important;
    margin-left:auto!important;padding:6px 12px!important;border-radius:6px!important;
    border:1px solid #2a3947!important;background:#131a22!important;color:#e6edf3!important;
    font-size:13px!important;font-weight:600!important;cursor:pointer!important}
  header[data-buka="0"] > nav{display:none!important}
  header[data-buka="1"] > nav{display:flex!important}
  main{padding:14px!important}
  header{padding:12px 14px!important}
  .baris-fitur{flex-direction:column!important;align-items:stretch!important;gap:8px!important}
  .baris-fitur .ket{width:100%!important}
  .baris-fitur .switch,.baris-fitur .selalu{align-self:flex-start!important}
  nav a{padding:10px 12px!important}
  .baris,.baris3{grid-template-columns:1fr!important}
  .tabel tr,.table tr{display:block!important;padding:10px 0!important;
    border:0!important;border-bottom:1px solid #1f2a35!important;background:transparent!important}
  .tabel td,.table td{display:block!important;border:0!important;padding:4px 0!important}
  .baris-komponen{flex-wrap:wrap!important}
  .baris-komponen input{flex:1 1 100%!important}
}
"""
