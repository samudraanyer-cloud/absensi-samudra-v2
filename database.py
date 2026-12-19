import os
import re
import sqlite3
from datetime import datetime, date, timedelta, time
from typing import Optional, Dict, Any, List, Tuple
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Jakarta")
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "absensi.db")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS employees (
    emp_id            TEXT PRIMARY KEY,
    full_name         TEXT NOT NULL,
    telegram_id       BIGINT UNIQUE,
    role              TEXT NOT NULL DEFAULT 'karyawan'
                      CHECK (role IN ('admin', 'karyawan')),
    salary_type       TEXT NOT NULL DEFAULT 'bulanan'
                      CHECK (salary_type IN ('harian', 'mingguan', 'bulanan')),
    salary_schedule   TEXT NOT NULL,
    base_salary       INTEGER NOT NULL DEFAULT 0,
    bonus_balance     INTEGER NOT NULL DEFAULT 0,
    is_active         INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bonus_rules (
    id                INTEGER PRIMARY KEY CHECK (id = 1),
    cutoff_time       TEXT NOT NULL DEFAULT '08:00:00',
    early_bonus       INTEGER NOT NULL DEFAULT 5000,
    first_bonus       INTEGER NOT NULL DEFAULT 5000,
    window_start_wd   TEXT NOT NULL DEFAULT '07:30:00',
    window_end_wd     TEXT NOT NULL DEFAULT '08:30:00',
    window_start_sun  TEXT NOT NULL DEFAULT '07:30:00',
    window_end_sun    TEXT NOT NULL DEFAULT '09:30:00',
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attendances (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id            TEXT NOT NULL,
    work_date         TEXT NOT NULL,
    check_in_time     TEXT NOT NULL,
    mac_address_used  TEXT NOT NULL,
    is_early          INTEGER NOT NULL DEFAULT 0,
    is_first_arrival  INTEGER NOT NULL DEFAULT 0,
    bonus_awarded     INTEGER NOT NULL DEFAULT 0,
    channel_msg_id    BIGINT,
    channel_deleted   INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT NOT NULL,
    UNIQUE (emp_id, work_date),
    FOREIGN KEY (emp_id) REFERENCES employees(emp_id)
);

CREATE INDEX IF NOT EXISTS idx_att_date_time ON attendances(work_date, check_in_time);
CREATE INDEX IF NOT EXISTS idx_att_emp_date ON attendances(emp_id, work_date);

CREATE TABLE IF NOT EXISTS bonus_ledger (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id            TEXT NOT NULL,
    entry_type        TEXT NOT NULL
                      CHECK (entry_type IN ('early_arrival', 'first_arrival', 'manual_add', 'payroll_reset')),
    amount            INTEGER NOT NULL,
    balance_after     INTEGER NOT NULL,
    ref_date          TEXT NOT NULL,
    payroll_id        INTEGER,
    notes             TEXT,
    created_at        TEXT NOT NULL,
    FOREIGN KEY (emp_id) REFERENCES employees(emp_id)
);

CREATE INDEX IF NOT EXISTS idx_bonus_emp_created ON bonus_ledger(emp_id, created_at);

CREATE TABLE IF NOT EXISTS cash_advances (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id            TEXT NOT NULL,
    amount            INTEGER NOT NULL CHECK (amount > 0),
    reason            TEXT,
    status            TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'approved', 'rejected', 'settled')),
    approved_by       TEXT,
    approved_at       TEXT,
    settled_at        TEXT,
    payroll_id        INTEGER,
    created_at        TEXT NOT NULL,
    FOREIGN KEY (emp_id) REFERENCES employees(emp_id)
);

CREATE INDEX IF NOT EXISTS idx_kasbon_emp_status ON cash_advances(emp_id, status);

CREATE TABLE IF NOT EXISTS leaves (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id            TEXT NOT NULL,
    leave_date        TEXT NOT NULL,
    leave_type        TEXT NOT NULL
                      CHECK (leave_type IN ('today', 'tomorrow', 'other')),
    created_at        TEXT NOT NULL,
    UNIQUE (emp_id, leave_date),
    FOREIGN KEY (emp_id) REFERENCES employees(emp_id)
);

CREATE INDEX IF NOT EXISTS idx_leaves_date ON leaves(leave_date);

-- Satu baris (id=1) = pesan status libur yang sedang aktif di channel Telegram.
-- Penyimpanan kecil untuk id pesan channel / penanda harian.
CREATE TABLE IF NOT EXISTS app_state (
    kunci      TEXT PRIMARY KEY,
    nilai      TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS libur_channel (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    emp_id         TEXT,
    leave_date     TEXT,
    status         TEXT,
    channel_msg_id BIGINT,
    updated_at     TEXT
);

CREATE TABLE IF NOT EXISTS payrolls (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id            TEXT NOT NULL,
    period_label      TEXT NOT NULL,
    salary_type       TEXT NOT NULL CHECK (salary_type IN ('harian', 'mingguan', 'bulanan')),
    base_salary       INTEGER NOT NULL,
    total_bonus       INTEGER NOT NULL DEFAULT 0,
    total_kasbon      INTEGER NOT NULL DEFAULT 0,
    net_salary        INTEGER NOT NULL,
    print_format      TEXT,
    paid_by           TEXT,
    paid_at           TEXT NOT NULL,
    FOREIGN KEY (emp_id) REFERENCES employees(emp_id)
);

CREATE INDEX IF NOT EXISTS idx_payrolls_emp_paid ON payrolls(emp_id, paid_at);
"""


def now_wib() -> datetime:
    return datetime.now(TZ)


def now_str() -> str:
    return now_wib().strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _rebuild_tabel_salary(conn, tabel: str) -> None:
    """Rebuild tabel agar CHECK salary_type menerima 'harian' (idempoten).

    DDL lama di sqlite_master masih memuat CHECK tanpa 'harian'. Tabel dibuat
    ulang dengan nama sementara, seluruh kolom (termasuk yang ditambahkan lewat
    ALTER setelahnya) disalin, lalu tabel lama diganti. Dibatalkan bila
    foreign_key_check menemukan kerusakan.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tabel,)
    ).fetchone()
    if not row or not row["sql"]:
        return
    ddl = str(row["sql"])
    if "'harian'" in ddl:
        return
    cek_baru = "CHECK (salary_type IN ('harian', 'mingguan', 'bulanan'))"
    ddl_baru, n = re.subn(
        r"CHECK\s*\(\s*salary_type\s+IN\s*\([^)]*\)\s*\)", cek_baru, ddl,
        count=1, flags=re.IGNORECASE,
    )
    if n == 0:
        return
    ddl_baru, n2 = re.subn(
        rf"^CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?{tabel}\b",
        f"CREATE TABLE {tabel}__baru", ddl_baru, count=1, flags=re.IGNORECASE,
    )
    if n2 == 0:
        return
    kolom_lama = [r["name"] for r in conn.execute(
        f"PRAGMA table_info({tabel})").fetchall()]
    index_sql = [r["sql"] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
        (tabel,)).fetchall()]

    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        conn.execute(f"DROP TABLE IF EXISTS {tabel}__baru")
        conn.execute(ddl_baru)
        kolom_baru = {r["name"] for r in conn.execute(
            f"PRAGMA table_info({tabel}__baru)").fetchall()}
        for kol in kolom_lama:
            if kol not in kolom_baru:
                info = conn.execute(
                    f"PRAGMA table_info({tabel})").fetchall()
                meta = next((r for r in info if r["name"] == kol), None)
                if meta is None:
                    continue
                tipe = meta["type"] or ""
                tambahan = f"ALTER TABLE {tabel}__baru ADD COLUMN {kol} {tipe}"
                if meta["dflt_value"] is not None:
                    tambahan += f" DEFAULT {meta['dflt_value']}"
                conn.execute(tambahan)
        kolom = ", ".join(kolom_lama)
        conn.execute(
            f"INSERT INTO {tabel}__baru ({kolom}) SELECT {kolom} FROM {tabel}")
        conn.execute(f"DROP TABLE {tabel}")
        conn.execute(f"ALTER TABLE {tabel}__baru RENAME TO {tabel}")
        for sql in index_sql:
            try:
                conn.execute(sql)
            except sqlite3.Error:
                pass
        rusak = conn.execute("PRAGMA foreign_key_check;").fetchall()
        if rusak:
            conn.rollback()
        else:
            conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.commit()


def init_db(admin_telegram_id: int = 0) -> None:
    ts = now_str()
    with get_conn() as conn:
        conn.executescript(SCHEMA_SQL)
        # Migrasi: tipe gaji 'harian' (rebuild tabel bila CHECK lama).
        _rebuild_tabel_salary(conn, "employees")
        _rebuild_tabel_salary(conn, "payrolls")
        # Migrasi: status libur (AKTIF_HARI_INI / TERJADWAL_BESOK).
        kolom = {r["name"] for r in conn.execute("PRAGMA table_info(leaves)")}
        if "status" not in kolom:
            conn.execute(
                "ALTER TABLE leaves ADD COLUMN status TEXT NOT NULL"
                " DEFAULT 'AKTIF_HARI_INI'"
            )
        conn.commit()
        conn.execute(
            """
            INSERT OR IGNORE INTO bonus_rules (id, updated_at)
            VALUES (1, ?)
            """,
            (ts,),
        )
        # Tabel pencatat pesan channel (pembersih otomatis harian)
        _pc = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='pesan_channel'"
        ).fetchone()
        if not _pc:
            conn.execute(
                """CREATE TABLE pesan_channel (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    tanggal     TEXT NOT NULL,
                    jenis       TEXT NOT NULL,
                    msg_id      BIGINT NOT NULL,
                    created_at  TEXT NOT NULL
                )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pesan_channel_tgl "
                         "ON pesan_channel(tanggal)")

        # Migrasi bonus bertingkat (juara 2 & 3 dalam jendela detik yang sama)
        for _kol, _ddl in (
            ("second_bonus", "ALTER TABLE bonus_rules ADD COLUMN second_bonus INTEGER NOT NULL DEFAULT 4000"),
            ("second_window", "ALTER TABLE bonus_rules ADD COLUMN second_window INTEGER NOT NULL DEFAULT 20"),
            ("third_bonus", "ALTER TABLE bonus_rules ADD COLUMN third_bonus INTEGER NOT NULL DEFAULT 3000"),
        ):
            _k = {r["name"] for r in conn.execute("PRAGMA table_info(bonus_rules)").fetchall()}
            if _kol not in _k:
                conn.execute(_ddl)
        if admin_telegram_id:
            # JANGAN berpatokan pada id 'EMP-000': ID admin bisa diganti manual (mis. BOSS).
            # Cukup pastikan akun Telegram pemilik terdaftar dan berperan admin.
            existing = conn.execute(
                "SELECT emp_id, role FROM employees WHERE telegram_id = ?", (admin_telegram_id,)
            ).fetchone()
            if existing:
                if existing["role"] != "admin":
                    conn.execute(
                        "UPDATE employees SET role = 'admin', is_active = 1, updated_at = ?"
                        " WHERE emp_id = ?", (ts, existing["emp_id"]))
            elif not conn.execute(
                "SELECT 1 FROM employees WHERE role = 'admin' AND is_active = 1 LIMIT 1"
            ).fetchone():
                conn.execute(
                    """
                    INSERT INTO employees (
                        emp_id, full_name, telegram_id, role,
                        salary_type, salary_schedule, base_salary,
                        bonus_balance, is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, 'admin', 'bulanan', '1', 0, 0, 1, ?, ?)
                    """,
                    ("EMP-000", "Owner / Admin", admin_telegram_id, ts, ts),
                )
        conn.commit()
    init_admin_audit()
    init_role_audit()
    init_payroll_status()
    init_gaji_muka()


def get_bonus_rules() -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM bonus_rules WHERE id = 1").fetchone()
        return dict(row) if row else {}


def init_cutoff_terpisah() -> None:
    """Kolom cutoff Sen–Sab & Minggu terpisah + nominal bonus juara 1/2/3."""
    with get_conn() as conn:
        kol = {r["name"] for r in conn.execute("PRAGMA table_info(bonus_rules)").fetchall()}
        tambah = (
            ("cutoff_wd", "ALTER TABLE bonus_rules ADD COLUMN cutoff_wd TEXT NOT NULL DEFAULT '08:00:00'"),
            ("cutoff_sun", "ALTER TABLE bonus_rules ADD COLUMN cutoff_sun TEXT NOT NULL DEFAULT '09:00:00'"),
            ("early_bonus_sun", "ALTER TABLE bonus_rules ADD COLUMN early_bonus_sun INTEGER NOT NULL DEFAULT 6000"),
        )
        for kolom, ddl in tambah:
            if kolom not in kol:
                conn.execute(ddl)
        # Isi nilai awal dari cutoff lama supaya perilaku tidak berubah mendadak
        if "cutoff_wd" not in kol or "cutoff_sun" not in kol:
            conn.execute("UPDATE bonus_rules SET cutoff_wd = cutoff_time, "
                         "cutoff_sun = cutoff_time WHERE id = 1")
        conn.commit()


def init_bonus_kedua() -> None:
    """Kolom bonus juara ke-2 (selisih di bawah N detik) + ambangnya."""
    with get_conn() as conn:
        kol = {r["name"] for r in conn.execute("PRAGMA table_info(bonus_rules)").fetchall()}
        if "second_bonus" not in kol:
            conn.execute("ALTER TABLE bonus_rules ADD COLUMN second_bonus INTEGER NOT NULL DEFAULT 4000")
        if "second_window" not in kol:
            conn.execute("ALTER TABLE bonus_rules ADD COLUMN second_window INTEGER NOT NULL DEFAULT 20")
        if "third_bonus" not in kol:
            conn.execute("ALTER TABLE bonus_rules ADD COLUMN third_bonus INTEGER NOT NULL DEFAULT 3000")
        conn.commit()


def update_bonus_rules(cutoff_time: str, early_bonus: int, first_bonus: int) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE bonus_rules
            SET cutoff_time = ?, early_bonus = ?, first_bonus = ?, updated_at = ?
            WHERE id = 1
            """,
            (cutoff_time, early_bonus, first_bonus, now_str()),
        )
        conn.commit()


def aturan_hari(rules: Dict[str, Any], work_date: str) -> Dict[str, Any]:
    """Cutoff & bonus pagi untuk tanggal tertentu (Minggu beda dari Sen–Sab)."""
    from datetime import datetime as _dt
    try:
        dow = _dt.strptime(str(work_date)[:10], "%Y-%m-%d").weekday()
    except (TypeError, ValueError):
        dow = 0
    minggu = dow == 6  # 6 = Minggu
    if minggu:
        cutoff = str(rules.get("cutoff_sun") or rules.get("cutoff_time") or "09:00:00")
        pagi = int(rules.get("early_bonus_sun") or rules.get("early_bonus") or 0)
    else:
        cutoff = str(rules.get("cutoff_wd") or rules.get("cutoff_time") or "08:00:00")
        pagi = int(rules.get("early_bonus") or 0)
    return {"minggu": minggu, "cutoff": cutoff, "bonus_pagi": pagi}


def _bonus_juara(rules: Dict[str, Any], posisi: int) -> int:
    """Bonus urutan ke-1/2/3 terpagi (tanpa syarat jendela detik)."""
    peta = {1: int(rules.get("first_bonus") or 0),
            2: int(rules.get("second_bonus") or 0),
            3: int(rules.get("third_bonus") or 0)}
    return peta.get(posisi, 0)


def _hitung_ulang_peringkat(conn, work_date: str) -> None:
    """Hitung ulang bonus terpagi SELURUH peserta pada satu tanggal.

    Dipakai setelah absen manual, karena jam manual bisa mengubah urutan.
    Hanya selisih bonus terpagi yang disesuaikan (bonus pagi tidak disentuh).
    """
    import fitur as _fitur
    _bonus_on = _fitur.aktif("bonus")
    _ontime_on = _bonus_on and _fitur.aktif("bonus_ontime")
    _gercep_on = _bonus_on and _fitur.aktif("bonus_gercep")

    rules = conn.execute("SELECT * FROM bonus_rules WHERE id = 1").fetchone()
    rules = dict(rules) if rules else {}
    atur = aturan_hari(rules, work_date)
    cutoff = time.fromisoformat(atur["cutoff"])
    early_val = int(atur["bonus_pagi"]) if _ontime_on else 0

    rows_all = [dict(r) for r in conn.execute(
        "SELECT * FROM attendances WHERE work_date = ? "
        "ORDER BY check_in_time ASC, id ASC", (work_date,)).fetchall()]
    if not rows_all:
        return
    # Peringkat hanya dihitung di antara yang absen sebelum cutoff hari itu.
    rows = [r for r in rows_all if str(r["check_in_time"])[:8] < atur["cutoff"]]
    if not rows:
        # Tidak ada yang early -> pastikan semua bonus terpagi dicabut.
        for r in rows_all:
            lama = int(r["bonus_awarded"] or 0)
            if lama:
                conn.execute("UPDATE attendances SET is_first_arrival=0, bonus_awarded=0 WHERE id=?",
                             (r["id"],))
                conn.execute("UPDATE employees SET bonus_balance = COALESCE(bonus_balance,0) - ? "
                             "WHERE emp_id = ?", (lama, r["emp_id"]))
                conn.execute("""INSERT INTO bonus_ledger
                    (emp_id, entry_type, amount, balance_after, ref_date, notes, created_at)
                    VALUES (?, 'manual_add', ?, 0, ?, ?, ?)""",
                    (r["emp_id"], -lama, work_date, "Cabut bonus (di luar jam)", now_str()))
        return

    for idx, r in enumerate(rows):
        posisi = idx + 1
        baru = (_bonus_juara(rules, posisi) if _gercep_on and posisi <= 3 else 0)
        lama = int(r["bonus_awarded"] or 0)
        # Bonus pagi tetap (bila OnTime aktif); total dihitung ulang dari komponennya.
        pagi = early_val if str(r["check_in_time"])[:8] < atur["cutoff"] else 0
        total_baru = pagi + baru
        is_first_baru = 1 if (_gercep_on and posisi == 1) else 0
        if total_baru == lama and is_first_baru == int(r["is_first_arrival"] or 0):
            continue
        selisih = total_baru - lama
        if selisih:
            conn.execute(
                "UPDATE employees SET bonus_balance = COALESCE(bonus_balance,0) + ? "
                "WHERE emp_id = ?", (selisih, r["emp_id"]))
            saldo_baru = conn.execute(
                "SELECT bonus_balance FROM employees WHERE emp_id = ?",
                (r["emp_id"],)).fetchone()["bonus_balance"]
            label = {1: "Juara 1 terpagi", 2: "Juara 2 terpagi",
                     3: "Juara 3 terpagi"}.get(posisi, "Penyesuaian terpagi")
            conn.execute(
                """INSERT INTO bonus_ledger
                   (emp_id, entry_type, amount, balance_after, ref_date, notes, created_at)
                   VALUES (?, 'manual_add', ?, ?, ?, ?, ?)""",
                (r["emp_id"], selisih, saldo_baru, work_date,
                 f"{label} (hitung ulang)", now_str()))
        conn.execute(
            "UPDATE attendances SET is_first_arrival = ?, bonus_awarded = ? WHERE id = ?",
            (is_first_baru, total_baru, r["id"]))


def peringkat_terpagi(emp_id: str, work_date: str,
                      check_in: str) -> Tuple[int, int]:
    """Hitung bonus terpagi untuk satu absen berdasarkan urutan jam sebenarnya.

    Kembalikan (bonus, posisi): posisi 1 = terpagi (first_bonus),
    posisi 2 = juara kedua bila selisih < second_window detik (second_bonus),
    0 = bukan juara. Dihitung real-time, jadi absen manual yang lebih pagi
    otomatis mengambil posisi tanpa mencuri hak orang lain secara permanen.
    """
    with get_conn() as conn:
        rules = conn.execute("SELECT * FROM bonus_rules WHERE id = 1").fetchone()
        rules = dict(rules) if rules else {}
        lain = conn.execute(
            "SELECT emp_id, check_in_time FROM attendances "
            "WHERE work_date = ? AND emp_id <> ? ORDER BY check_in_time ASC, id ASC",
            (work_date, emp_id)).fetchall()
    # Hanya yang absen sebelum cutoff hari itu berhak bonus urutan.
    atur = aturan_hari(rules, work_date)
    try:
        _cut = time.fromisoformat(atur["cutoff"])
        if time.fromisoformat(check_in[:8]) >= _cut:
            return 0, 0
    except ValueError:
        return 0, 0
    # Posisi = urutan kedatangan di antara yang early (tanpa batas detik).
    lebih_awal = [r for r in lain
                  if str(r["check_in_time"])[:8] < str(check_in[:8])
                  and str(r["check_in_time"])[:8] < atur["cutoff"]]
    posisi = len(lebih_awal) + 1
    if posisi > 3:
        return 0, 0
    return _bonus_juara(rules, posisi), posisi


def get_employee_by_tg(telegram_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM employees WHERE telegram_id = ? AND is_active = 1",
            (telegram_id,),
        ).fetchone()
        return dict(row) if row else None


def get_employee_by_id(emp_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM employees WHERE emp_id = ?", (emp_id,)
        ).fetchone()
        return dict(row) if row else None


def list_employees(include_inactive: bool = False) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        sql = "SELECT * FROM employees"
        if not include_inactive:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY emp_id ASC"
        return [dict(r) for r in conn.execute(sql).fetchall()]


def is_within_attendance_window(now: datetime, rules: Dict[str, Any]) -> Tuple[bool, str]:
    is_sunday = now.weekday() == 6
    start_str = rules["window_start_sun"] if is_sunday else rules["window_start_wd"]
    end_str = rules["window_end_sun"] if is_sunday else rules["window_end_wd"]
    t_start = time.fromisoformat(start_str)
    t_end = time.fromisoformat(end_str)
    cur_t = now.time().replace(microsecond=0)
    if t_start <= cur_t <= t_end:
        return True, "OK"
    hari = "Minggu" if is_sunday else "Senin–Sabtu"
    return False, (f"Jam absen sudah/belum berlaku. Absen hanya dibuka "
                   f"{hari} pukul {start_str[:5]} – {end_str[:5]} WIB. "
                   f"Sekarang pukul {cur_t.strftime('%H:%M')} WIB.\n\n"
                   "Bila absen Anda terlewat, hubungi admin untuk dicatat lewat "
                   "Absen Manual.")


def process_payroll_and_reset(
    emp_id: str, period_label: str, admin_emp_id: str, print_format: str = "pdf"
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    ts = now_str()
    today_str = now_wib().strftime("%Y-%m-%d")
    with get_conn() as conn:
        emp = conn.execute(
            "SELECT * FROM employees WHERE emp_id = ?", (emp_id,)
        ).fetchone()
        if not emp:
            return False, "Karyawan tidak ditemukan.", None

        kasbon_row = conn.execute(
            """
            SELECT COALESCE(SUM(amount), 0) AS total_kasbon
            FROM cash_advances
            WHERE emp_id = ? AND status = 'approved'
            """,
            (emp_id,),
        ).fetchone()

        base_salary = int(emp["base_salary"])
        total_bonus = int(emp["bonus_balance"])
        total_kasbon = int(kasbon_row["total_kasbon"])
        net_salary = base_salary + total_bonus - total_kasbon

        cur = conn.execute(
            """
            INSERT INTO payrolls (
                emp_id, period_label, salary_type, base_salary,
                total_bonus, total_kasbon, net_salary, print_format,
                paid_by, paid_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                emp_id,
                period_label,
                emp["salary_type"],
                base_salary,
                total_bonus,
                total_kasbon,
                net_salary,
                print_format,
                admin_emp_id,
                ts,
            ),
        )
        payroll_id = cur.lastrowid

        if total_bonus > 0:
            conn.execute(
                """
                INSERT INTO bonus_ledger (
                    emp_id, entry_type, amount, balance_after,
                    ref_date, payroll_id, notes, created_at
                ) VALUES (?, 'payroll_reset', ?, 0, ?, ?, ?, ?)
                """,
                (
                    emp_id,
                    -total_bonus,
                    today_str,
                    payroll_id,
                    f"Reset bonus saat gajian ({period_label})",
                    ts,
                ),
            )

        conn.execute(
            """
            UPDATE employees
            SET bonus_balance = 0, updated_at = ?
            WHERE emp_id = ?
            """,
            (ts, emp_id),
        )

        conn.execute(
            """
            UPDATE cash_advances
            SET status = 'settled', settled_at = ?, payroll_id = ?
            WHERE emp_id = ? AND status = 'approved'
            """,
            (ts, payroll_id, emp_id),
        )

        conn.commit()

    return (
        True,
        "Gajian diproses, bonus direset ke Rp 0, dan histori tersimpan.",
        {
            "payroll_id": payroll_id,
            "emp_id": emp_id,
            "full_name": emp["full_name"],
            "period_label": period_label,
            "base_salary": base_salary,
            "total_bonus": total_bonus,
            "total_kasbon": total_kasbon,
            "net_salary": net_salary,
        },
    )


# Kunci juara -> (kolom nominal di bonus_rules, label)
JUARA_KUNCI = ((1, "first_bonus", "Juara 1"),
               (2, "second_bonus", "Juara 2"),
               (3, "third_bonus", "Juara 3"))


def juara_aktif(rules: Optional[Dict[str, Any]] = None) -> List[tuple]:
    """Daftar (posisi, label) yang nominalnya diatur > 0."""
    r = rules if rules is not None else get_bonus_rules()
    hasil = []
    for posisi, kunci, label in JUARA_KUNCI:
        if int((r or {}).get(kunci) or 0) > 0:
            hasil.append((posisi, label))
    return hasil


def rekap_channel_harian(work_date: str) -> Dict[str, Any]:
    """Data untuk satu pesan rekap channel: OnTime (semua) + GerCep (3 terpagi).

    - ontime: semua karyawan yang absen hari itu, urut jam; `dapat` = bonus pagi.
    - gercep: maksimal 3 terpagi yang absen sebelum cutoff, dengan nominalnya.
    - belum / libur: untuk info tambahan.
    """
    rules = get_bonus_rules() or {}
    aktif_juara = juara_aktif(rules)
    batas = max([p for p, _ in aktif_juara], default=0)
    nominal_juara = {1: int(rules.get("first_bonus") or 0),
                     2: int(rules.get("second_bonus") or 0),
                     3: int(rules.get("third_bonus") or 0)}
    atur = aturan_hari(rules, work_date)
    cutoff = str(atur.get("cutoff") or "08:00:00")
    bonus_pagi = int(atur.get("bonus_pagi") or 0)

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            """SELECT a.emp_id, a.check_in_time, e.full_name
               FROM attendances a
               JOIN employees e ON e.emp_id = a.emp_id
               WHERE a.work_date = ? AND COALESCE(e.role,'karyawan') <> 'admin'
               ORDER BY a.check_in_time ASC, a.id ASC""", (work_date,)).fetchall()]
        semua = [dict(r) for r in conn.execute(
            """SELECT emp_id, full_name FROM employees
               WHERE is_active = 1 AND COALESCE(role,'karyawan') <> 'admin'""").fetchall()]
        libur = [dict(r) for r in conn.execute(
            """SELECT l.emp_id, e.full_name FROM leaves l
               JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.leave_date = ? AND l.status = 'AKTIF_HARI_INI'
               ORDER BY e.full_name COLLATE NOCASE""", (work_date,)).fetchall()]

    ontime = []
    for r in rows:
        jam = str(r["check_in_time"])[:8]
        dapat = jam < cutoff
        ontime.append({"emp_id": r["emp_id"], "full_name": r["full_name"],
                       "jam": jam, "dapat": dapat,
                       "bonus": bonus_pagi if dapat else 0})

    early = [o for o in ontime if o["dapat"]]
    gercep = []
    for pos, o in enumerate(early[:batas], start=1):
        gercep.append({"pos": pos, "full_name": o["full_name"], "jam": o["jam"],
                       "bonus": nominal_juara.get(pos, 0)})

    hadir_ids = {o["emp_id"] for o in ontime}
    libur_ids = {l["emp_id"] for l in libur}
    belum = [s for s in semua if s["emp_id"] not in hadir_ids
             and s["emp_id"] not in libur_ids]

    return {"tanggal": work_date, "cutoff": cutoff, "bonus_pagi": bonus_pagi,
            "ontime": ontime, "gercep": gercep, "libur": libur,
            "belum": belum, "jml_total": len(semua),
            "jml_hadir": len(ontime), "jml_early": len(early)}


def urutan_per_tanggal(work_date: str) -> Dict[str, Any]:
    """Urutan SEMUA karyawan aktif pada satu tanggal beserta status juaranya.

    - Yang sudah absen diurutkan menurut jam absen.
    - Yang belum absen diletakkan di bawah (urut nama).
    - `posisi` = nomor juara GerCep (1..N) bila absen sebelum cutoff, else 0.
    """
    rules = get_bonus_rules() or {}
    aktif = juara_aktif(rules)
    batas = max([p for p, _ in aktif], default=0)
    atur = aturan_hari(rules, work_date)
    cutoff = str(atur.get("cutoff") or "08:00:00")
    with get_conn() as conn:
        muncul = {r["emp_id"]: dict(r) for r in conn.execute(
            """SELECT a.emp_id, a.check_in_time, e.full_name
               FROM attendances a
               JOIN employees e ON e.emp_id = a.emp_id
               WHERE a.work_date = ? AND COALESCE(e.role,'karyawan') <> 'admin'
               ORDER BY a.check_in_time ASC, a.id ASC""",
            (work_date,)).fetchall()}
        semua = [dict(r) for r in conn.execute(
            """SELECT emp_id, full_name FROM employees
               WHERE is_active = 1 AND COALESCE(role,'karyawan') <> 'admin'
               ORDER BY full_name COLLATE NOCASE ASC""").fetchall()]

    # Tentukan nomor juara: hanya yang absen sebelum cutoff
    early_ids = [e for e, r in muncul.items()
                 if str(r["check_in_time"])[:8] < cutoff]
    early_urut = sorted(early_ids, key=lambda e: (str(muncul[e]["check_in_time"]), e))
    posisi = {e: (i + 1 if i < batas else 0) for i, e in enumerate(early_urut)}

    sudah = []
    for e, r in muncul.items():
        sudah.append({"emp_id": e, "full_name": r["full_name"],
                      "check_in_time": str(r["check_in_time"])[:8],
                      "posisi": posisi.get(e, 0)})
    sudah.sort(key=lambda x: (x["check_in_time"], str(x["full_name"]).lower()))

    belum = [{"emp_id": s["emp_id"], "full_name": s["full_name"],
              "check_in_time": "", "posisi": 0}
             for s in semua if s["emp_id"] not in muncul]

    # Karyawan yang tercatat libur pada tanggal ini (status AKTIF_HARI_INI)
    with get_conn() as conn:
        libur_rows = [dict(r) for r in conn.execute(
            """SELECT l.emp_id, e.full_name, l.leave_type
               FROM leaves l
               JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.leave_date = ? AND l.status = 'AKTIF_HARI_INI'
                 AND COALESCE(e.role,'karyawan') <> 'admin'
               ORDER BY e.full_name COLLATE NOCASE ASC""",
            (work_date,)).fetchall()]

    libur_ids = {r["emp_id"] for r in libur_rows}
    # Yang libur tidak dihitung "belum absen"
    belum = [b for b in belum if b["emp_id"] not in libur_ids]

    return {"tanggal": work_date, "cutoff": cutoff,
            "label": dict(aktif), "batas": batas,
            "ahadir": sudah, "belum": belum, "libur": libur_rows,
            "jml_hadir": len(sudah), "jml_belum": len(belum),
            "jml_libur": len(libur_rows),
            "jml_total": len(semua),
            "jml_early": len(early_urut)}


def gercep_per_tanggal(work_date: str) -> Dict[str, Any]:
    """Juara GerCep pada satu tanggal, dihitung dari jam absen sebenarnya.

    Hanya absen sebelum jam cutoff hari itu yang berhak. Urutan ditentukan
    jam absen (bukan flag is_first_arrival yang bisa berubah setelah koreksi).
    """
    rules = get_bonus_rules() or {}
    aktif = juara_aktif(rules)
    atur = aturan_hari(rules, work_date)
    cutoff = str(atur.get("cutoff") or "08:00:00")
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            """SELECT a.emp_id, a.check_in_time, e.full_name
               FROM attendances a
               JOIN employees e ON e.emp_id = a.emp_id
               WHERE a.work_date = ? AND COALESCE(e.role,'karyawan') <> 'admin'
               ORDER BY a.check_in_time ASC, a.id ASC""",
            (work_date,)).fetchall()]

    early = [r for r in rows if str(r["check_in_time"])[:8] < cutoff]
    juara: Dict[int, List[Dict[str, Any]]] = {}
    for posisi, label in aktif:
        # posisi 1 -> early[0], dst.
        if posisi <= len(early):
            r = early[posisi - 1]
            juara[posisi] = [{"emp_id": r["emp_id"], "full_name": r["full_name"],
                              "check_in_time": str(r["check_in_time"])[:8]}]
        else:
            juara[posisi] = []
    return {"tanggal": work_date, "cutoff": cutoff, "ada_absen": bool(rows),
            "jml_absen": len(rows), "jml_early": len(early),
            "juara": juara, "label": dict(aktif),
            "semua": [{"emp_id": r["emp_id"], "full_name": r["full_name"],
                       "check_in_time": str(r["check_in_time"])[:8]} for r in rows]}


def gercep_akumulasi_per_juara(mulai: str, selesai: str) -> Dict[str, Any]:
    """Berapa kali tiap karyawan menempati Juara 1 / 2 / 3 pada rentang ini."""
    rules = get_bonus_rules() or {}
    aktif = juara_aktif(rules)
    with get_conn() as conn:
        tanggal_rows = [r["work_date"] for r in conn.execute(
            """SELECT DISTINCT work_date FROM attendances
               WHERE work_date BETWEEN ? AND ? ORDER BY work_date DESC""",
            (mulai, selesai)).fetchall()]
        semua_emp = [dict(r) for r in conn.execute(
            """SELECT emp_id, full_name FROM employees
               WHERE is_active = 1 AND COALESCE(role,'karyawan') <> 'admin'""").fetchall()]

    nama = {e["emp_id"]: e["full_name"] for e in semua_emp}
    rekap: Dict[int, Dict[str, int]] = {p: {} for p, _ in aktif}
    for tgl in tanggal_rows:
        info = gercep_per_tanggal(tgl)
        for posisi in rekap:
            for r in info["juara"].get(posisi, []):
                rekap[posisi][r["emp_id"]] = rekap[posisi].get(r["emp_id"], 0) + 1

    hasil: Dict[int, List[Dict[str, Any]]] = {}
    for posisi, label in aktif:
        baris = [{"emp_id": eid, "full_name": nama.get(eid, eid),
                  "metric": jml} for eid, jml in rekap[posisi].items()]
        baris.sort(key=lambda x: (-x["metric"], str(x["full_name"]).lower()))
        hasil[posisi] = baris
    return {"label": dict(aktif), "per_juara": hasil,
            "jml_hari": len(tanggal_rows)}


def get_gercep_akumulasi(mulai: str, selesai: str) -> List[Dict[str, Any]]:
    """Hitung berapa kali tiap karyawan masuk GerCep (3 urutan terpagi).

    Dihitung ulang dari jam absen sebenarnya pada setiap tanggal, karena
    flag is_first_arrival bisa berubah setelah hitung-ulang / koreksi admin.
    Hanya absen sebelum jam cutoff hari itu yang dihitung.
    Syarat: posisi 1..N sesuai aturan (juara 1/2/3 yang nominalnya > 0).
    """
    rules = get_bonus_rules() or {}
    with get_conn() as conn:
        # Batas posisi: juara yang nominalnya diatur > 0
        batas = 0
        for pos, kunci in ((1, "first_bonus"), (2, "second_bonus"), (3, "third_bonus")):
            if int(rules.get(kunci) or 0) > 0:
                batas = pos
        rows = [dict(r) for r in conn.execute(
            """SELECT a.work_date, a.emp_id, a.check_in_time
               FROM attendances a
               JOIN employees e ON e.emp_id = a.emp_id
               WHERE e.is_active = 1 AND COALESCE(e.role,'karyawan') <> 'admin'
                 AND a.work_date BETWEEN ? AND ?
               ORDER BY a.work_date ASC, a.check_in_time ASC, a.id ASC""",
            (mulai, selesai)).fetchall()]
        semua_emp = [dict(r) for r in conn.execute(
            "SELECT emp_id, full_name FROM employees WHERE is_active = 1 "
            "AND COALESCE(role,'karyawan') <> 'admin'").fetchall()]

    hitung: Dict[str, int] = {e["emp_id"]: 0 for e in semua_emp}
    nama: Dict[str, str] = {e["emp_id"]: e["full_name"] for e in semua_emp}
    if batas <= 0:
        return [{"emp_id": e["emp_id"], "full_name": nama[e["emp_id"]], "metric": 0}
                for e in semua_emp]

    # Kelompokkan per tanggal
    per_tanggal: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        per_tanggal.setdefault(r["work_date"], []).append(r)

    for tanggal, daftar in per_tanggal.items():
        atur = aturan_hari(rules, tanggal)
        cutoff = str(atur.get("cutoff") or "08:00:00")
        early = [r for r in daftar if str(r["check_in_time"])[:8] < cutoff]
        for pos, r in enumerate(early, start=1):
            if pos > batas:
                break
            if r["emp_id"] in hitung:
                hitung[r["emp_id"]] += 1

    hasil = [{"emp_id": k, "full_name": nama.get(k, k), "metric": v}
             for k, v in hitung.items()]
    hasil.sort(key=lambda x: (-x["metric"], str(x["full_name"]).lower()))
    return hasil


def get_bonus_terkini() -> List[Dict[str, Any]]:
    """Saldo bonus terakhir tiap karyawan aktif (untuk Peringkat Bonus)."""
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT emp_id, full_name, COALESCE(bonus_balance,0) AS metric
               FROM employees WHERE is_active = 1
                 AND COALESCE(role,'karyawan') <> 'admin'
               ORDER BY metric DESC, full_name ASC"""
        ).fetchall()
        return [dict(r) for r in rows]


def get_global_ranking(kind: str) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if kind == "earliest":
            rows = conn.execute(
                """
                SELECT e.emp_id, e.full_name,
                       time(AVG(strftime('%s', a.check_in_time)), 'unixepoch') AS metric
                FROM attendances a
                JOIN employees e ON e.emp_id = a.emp_id
                WHERE e.is_active = 1
                GROUP BY e.emp_id, e.full_name
                ORDER BY metric ASC
                """
            ).fetchall()
        elif kind == "latest":
            rows = conn.execute(
                """
                SELECT e.emp_id, e.full_name,
                       time(AVG(strftime('%s', a.check_in_time)), 'unixepoch') AS metric
                FROM attendances a
                JOIN employees e ON e.emp_id = a.emp_id
                WHERE e.is_active = 1
                GROUP BY e.emp_id, e.full_name
                ORDER BY metric DESC
                """
            ).fetchall()
        elif kind == "bonus":
            rows = conn.execute(
                """
                SELECT e.emp_id, e.full_name,
                       COALESCE(SUM(CASE WHEN bl.amount > 0 THEN bl.amount ELSE 0 END), 0) AS metric
                FROM employees e
                LEFT JOIN bonus_ledger bl ON bl.emp_id = e.emp_id
                WHERE e.is_active = 1
                GROUP BY e.emp_id, e.full_name
                ORDER BY metric DESC
                """
            ).fetchall()
        else:  # kasbon
            rows = conn.execute(
                """
                SELECT e.emp_id, e.full_name,
                       COALESCE(SUM(ca.amount), 0) AS metric
                FROM employees e
                LEFT JOIN cash_advances ca ON ca.emp_id = e.emp_id
                     AND ca.status IN ('approved', 'settled')
                WHERE e.is_active = 1
                GROUP BY e.emp_id, e.full_name
                ORDER BY metric DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]


def sync_channel_admins(bot_token: str, channel_id: int) -> List[int]:
    """Ambil daftar admin channel Telegram; jadikan mereka admin di sistem.

    - Belum punya akun: dibuat sebagai EMP-9xxxx (role admin, nama dari Telegram).
    - Sudah jadi karyawan: role dinaikkan ke admin.
    Mengembalikan daftar telegram_id yang sekarang admin.
    """
    import json
    import urllib.request

    url = f"https://api.telegram.org/bot{bot_token}/getChatAdministrators?chat_id={channel_id}"
    with urllib.request.urlopen(url, timeout=20) as resp:
        payload = json.load(resp)
    if not payload.get("ok"):
        return []

    hasil: List[int] = []
    ts = now_str()
    with get_conn() as conn:
        for item in payload.get("result", []):
            user = item.get("user") or {}
            if user.get("is_bot"):
                continue
            tg_id = int(user["id"])
            nama = (" ".join(
                filter(None, [user.get("first_name"), user.get("last_name")])
            ) or user.get("username") or f"Admin {tg_id}")
            row = conn.execute(
                "SELECT emp_id, role, is_active FROM employees WHERE telegram_id = ?", (tg_id,)
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE employees SET role = 'admin', is_active = 1, updated_at = ? WHERE emp_id = ?",
                    (ts, row["emp_id"]),
                )
            else:
                emp_id = f"EMP-{tg_id}"
                conn.execute(
                    """
                    INSERT INTO employees (
                        emp_id, full_name, telegram_id, role,
                        salary_type, salary_schedule, base_salary,
                        bonus_balance, is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, 'admin', 'bulanan', '1', 0, 0, 1, ?, ?)
                    """,
                    (emp_id, nama, tg_id, ts, ts),
                )
            hasil.append(tg_id)
        conn.commit()
    return hasil


# =====================================================================
# TOKO / LOKASI ABSEN (agen di jaringan lokal tiap toko)
# =====================================================================
SHOPS_SCHEMA = """
CREATE TABLE IF NOT EXISTS shops (
    shop_code      TEXT PRIMARY KEY,
    shop_name      TEXT NOT NULL,
    agent_url      TEXT NOT NULL,
    is_active      INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
"""

# Penanda lokasi: CIDR jaringan ATAU IP khusus (mis. box Tailscale cabang).
# Disimpan sebagai teks dipisah koma di kolom ip_ranges.
SHOPS_MIGRASI = [
    ("ip_ranges", "ALTER TABLE shops ADD COLUMN ip_ranges TEXT NOT NULL DEFAULT ''"),
]


def init_shops() -> None:
    with get_conn() as conn:
        conn.executescript(SHOPS_SCHEMA)
        ada = {r["name"] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
        for kolom, ddl in SHOPS_MIGRASI:
            if kolom not in ada:
                conn.execute(ddl)
        conn.commit()


def ip_di_lokasi(ip: str, shop: Dict[str, Any]) -> bool:
    """True bila ip termasuk salah satu penanda lokasi toko."""
    import ipaddress

    daftar = (shop.get("ip_ranges") or "").replace(";", ",").split(",")
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return False
    for item in daftar:
        item = item.strip()
        if not item:
            continue
        try:
            if "/" in item:
                if addr in ipaddress.ip_network(item, strict=False):
                    return True
            elif addr == ipaddress.ip_address(item):
                return True
        except ValueError:
            continue
    return False


def cari_toko_dari_ip(ip: str) -> Optional[Dict[str, Any]]:
    for t in list_shops():
        if ip_di_lokasi(ip, t):
            return t
    return None


def list_shops(aktif_saja: bool = True) -> List[Dict[str, Any]]:
    init_shops()
    with get_conn() as conn:
        sql = "SELECT * FROM shops"
        if aktif_saja:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY shop_name"
        return [dict(r) for r in conn.execute(sql).fetchall()]


def get_shop(shop_code: str) -> Optional[Dict[str, Any]]:
    init_shops()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM shops WHERE shop_code = ?", (shop_code,)).fetchone()
        return dict(row) if row else None


def save_shop(shop_code: str, shop_name: str, agent_url: str, is_active: int = 1,
              ip_ranges: Optional[str] = None) -> None:
    init_shops()
    ts = now_str()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO shops (shop_code, shop_name, agent_url, is_active, ip_ranges, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shop_code) DO UPDATE SET
                shop_name = excluded.shop_name,
                agent_url = excluded.agent_url,
                is_active = excluded.is_active,
                ip_ranges = CASE WHEN excluded.ip_ranges = '' THEN shops.ip_ranges
                                 ELSE excluded.ip_ranges END,
                updated_at = excluded.updated_at
            """,
            (shop_code.strip().upper(), shop_name.strip(), agent_url.strip().rstrip("/"),
             is_active, (ip_ranges or "").strip(), ts, ts),
        )
        conn.commit()


def delete_shop(shop_code: str) -> bool:
    init_shops()
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM shops WHERE shop_code = ?", (shop_code.strip().upper(),))
        conn.commit()
        return cur.rowcount > 0


def catat_absen_dari_lokasi(emp_id: str, shop_code: str, catatan: str = "") -> Tuple[bool, str]:
    """Simpan absen terverifikasi lokasi. Versi ringkas dari *_detail."""
    ok, msg, _ = catat_absen_dari_lokasi_detail(emp_id, shop_code, catatan)
    return ok, msg


def catat_absen_dari_lokasi_detail(
    emp_id: str,
    shop_code: str,
    catatan: str = "",
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Catat absen dari lokasi toko + kembalikan rincian (id absen, bonus, status)."""
    init_shops()
    now = now_wib()
    ts = now_str()
    work_date = now.strftime("%Y-%m-%d")
    check_in = now.strftime("%H:%M:%S")
    import fitur as _fitur
    _bonus_on = _fitur.aktif("bonus")
    _ontime_on = _bonus_on and _fitur.aktif("bonus_ontime")
    _gercep_on = _bonus_on and _fitur.aktif("bonus_gercep")
    with get_conn() as conn:
        rules = dict(conn.execute("SELECT * FROM bonus_rules WHERE id = 1").fetchone())
        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ? AND is_active = 1", (emp_id,)).fetchone()
        if not emp:
            return False, "Data karyawan tidak aktif.", None
        if conn.execute("SELECT id FROM attendances WHERE emp_id = ? AND work_date = ?",
                        (emp_id, work_date)).fetchone():
            return False, f"Anda sudah absen hari ini ({work_date}).", None

        # Jendela jam absen: Sen–Sab dan Minggu punya rentang sendiri.
        # Di luar jam itu absen tidak sah (koreksi tetap bisa lewat Absen Manual).
        dalam_jendela, pesan_jendela = is_within_attendance_window(now, rules)
        if not dalam_jendela:
            return False, pesan_jendela, None

        # Cutoff & bonus pagi beda untuk Minggu.
        atur = aturan_hari(rules, work_date)
        cutoff = time.fromisoformat(atur["cutoff"])
        is_early = 1 if now.time() < cutoff else 0

        # Peringkat terpagi dihitung dari URUTAN JAM sebenarnya (bukan siapa tap dulu),
        # sehingga absen manual yang lebih pagi pun bisa mengambil posisi yang benar.
        if _gercep_on:
            bonus_terpagi, posisi = peringkat_terpagi(emp_id, work_date, check_in)
        else:
            bonus_terpagi, posisi = 0, 0
        is_first = 1 if posisi == 1 else 0

        bonus = 0
        saldo = int(emp["bonus_balance"] or 0)
        if is_early and _ontime_on:
            early_val = int(atur["bonus_pagi"])
            bonus += early_val
            if early_val > 0:
                saldo += early_val
                conn.execute(
                    """
                    INSERT INTO bonus_ledger (emp_id, entry_type, amount, balance_after, ref_date, notes, created_at)
                    VALUES (?, 'early_arrival', ?, ?, ?, ?, ?)
                    """,
                    (emp_id, early_val, saldo, work_date, f"Absen di {shop_code}", ts),
                )
        if bonus_terpagi > 0:
            # Batas wajar: total bonus per hari maksimal bonus pagi + bonus juara 1.
            _maks = int(atur["bonus_pagi"]) + int(rules["first_bonus"] or 0)
            if _maks > 0 and bonus + bonus_terpagi > _maks:
                bonus_terpagi = max(0, _maks - bonus)
            if bonus_terpagi <= 0:
                bonus_terpagi = 0
            bonus += bonus_terpagi
            saldo += bonus_terpagi
            label = {1: "Absen pertama", 2: "Absen kedua (beda detik)",
                     3: "Absen ketiga (beda detik)"}.get(posisi, "Bonus terpagi")
        if bonus_terpagi > 0:
            conn.execute(
                """
                INSERT INTO bonus_ledger (emp_id, entry_type, amount, balance_after, ref_date, notes, created_at)
                VALUES (?, 'first_arrival', ?, ?, ?, ?, ?)
                """,
                (emp_id, bonus_terpagi, saldo, work_date,
                 f"{label} di {shop_code}", ts),
            )

        sumber = f"LOKASI:{shop_code}" + (f" ({catatan})" if catatan else "")
        cur = conn.execute(
            """
            INSERT INTO attendances (
                emp_id, work_date, check_in_time, mac_address_used,
                is_early, is_first_arrival, bonus_awarded, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (emp_id, work_date, check_in, sumber, is_early, is_first, bonus, ts),
        )
        if bonus > 0:
            conn.execute(
                "UPDATE employees SET bonus_balance = ?, updated_at = ? WHERE emp_id = ?",
                (saldo, ts, emp_id),
            )
        conn.commit()

    pesan = f"Absen tercatat pukul {check_in[:8]} WIB ({shop_code}). Bonus hari ini: {fmt_rupiah(bonus)}."
    return True, pesan, {
        "att_id": cur.lastrowid,
        "emp_id": emp_id,
        "full_name": emp["full_name"],
        "work_date": work_date,
        "check_in_time": check_in[:8],
        "shop_code": shop_code,
        "shop_name": (get_shop(shop_code) or {}).get("shop_name") or shop_code,
        "is_early": bool(is_early),
        "is_first_arrival": bool(is_first),
        "posisi_terpagi": posisi,
        "bonus_terpagi": bonus_terpagi,
        "bonus_awarded": bonus,
        "bonus_balance": saldo,
    }


def set_greeting_msg_id(tanggal: str, msg_id: Optional[int]) -> None:
    """Simpan id pesan apresiasi terpagi di channel (per tanggal)."""
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO app_state (kunci, nilai, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(kunci) DO UPDATE SET nilai = excluded.nilai,
                                              updated_at = excluded.updated_at""",
            (f"greeting_msg:{tanggal}", str(int(msg_id)), now_str()),
        )
        conn.commit()


def get_greeting_msg_id(tanggal: str) -> Optional[int]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT nilai FROM app_state WHERE kunci = ?",
            (f"greeting_msg:{tanggal}",)).fetchone()
    try:
        return int(row["nilai"]) if row and row["nilai"] not in (None, "", "0") else None
    except (TypeError, ValueError):
        return None


# ---------------- LEMBUR HARIAN ----------------
# Lembur = lembur HARIAN (bukan per jam); nominal 1 hari diambil dari lembur_rules.

def init_lembur() -> None:
    """Tabel lembur + aturan nominal + kolom lembur di payrolls (idempoten)."""
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lembur_rules (
                id            INTEGER PRIMARY KEY CHECK (id = 1),
                nominal       INTEGER NOT NULL DEFAULT 0,
                batas_ganti   TEXT NOT NULL DEFAULT '10:00:00',
                jam_tanya     TEXT NOT NULL DEFAULT '21:00:00',
                updated_at    TEXT NOT NULL
            )
            """
        )
        if not conn.execute("SELECT 1 FROM lembur_rules WHERE id = 1").fetchone():
            conn.execute(
                "INSERT INTO lembur_rules (id, nominal, batas_ganti, jam_tanya, updated_at) "
                "VALUES (1, 50000, '10:00:00', '21:00:00', ?)", (now_str(),))
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lembur (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                emp_id        TEXT NOT NULL,
                lembur_date   TEXT NOT NULL,
                status        TEXT NOT NULL DEFAULT 'AKTIF'
                              CHECK (status IN ('AKTIF', 'DIBATALKAN')),
                dibayar       TEXT NOT NULL DEFAULT 'BELUM'
                              CHECK (dibayar IN ('BELUM', 'TUNAI', 'SALDO')),
                nominal       INTEGER NOT NULL DEFAULT 0,
                isi_libur     INTEGER NOT NULL DEFAULT 0,
                catatan       TEXT,
                asked_at      TEXT,
                decided_at    TEXT,
                created_at    TEXT NOT NULL,
                updated_at    TEXT NOT NULL,
                UNIQUE (emp_id, lembur_date),
                FOREIGN KEY (emp_id) REFERENCES employees(emp_id)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lembur_date ON lembur(lembur_date)")
        # Pesan status lembur di channel disimpan terpisah dari libur
        # (tabel libur_channel dikunci CHECK id = 1).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lembur_channel (
                id             INTEGER PRIMARY KEY CHECK (id = 1),
                emp_id         TEXT,
                lembur_date    TEXT,
                status         TEXT,
                channel_msg_id BIGINT,
                updated_at     TEXT
            )
            """
        )
        for kol, tipe in (("total_lembur", "INTEGER NOT NULL DEFAULT 0"),
                          ("lembur_belum", "INTEGER NOT NULL DEFAULT 0")):
            ada = [r["name"] for r in conn.execute("PRAGMA table_info(payrolls)").fetchall()]
            if kol not in ada:
                conn.execute(f"ALTER TABLE payrolls ADD COLUMN {kol} {tipe}")
        conn.commit()


def get_lembur_rules() -> Dict[str, Any]:
    init_lembur()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM lembur_rules WHERE id = 1").fetchone()
        return dict(row) if row else {}


def simpan_lembur_rules(nominal: Optional[int] = None, batas_ganti: Optional[str] = None,
                        jam_tanya: Optional[str] = None) -> None:
    init_lembur()
    r = get_lembur_rules()
    with get_conn() as conn:
        conn.execute(
            "UPDATE lembur_rules SET nominal = ?, batas_ganti = ?, jam_tanya = ?, updated_at = ? "
            "WHERE id = 1",
            (int(nominal if nominal is not None else r.get("nominal") or 0),
             batas_ganti or r.get("batas_ganti") or "10:00:00",
             jam_tanya or r.get("jam_tanya") or "21:00:00",
             now_str()),
        )
        conn.commit()


def lembur_pada(emp_id: str, tanggal: str) -> Optional[Dict[str, Any]]:
    init_lembur()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM lembur WHERE emp_id = ? AND lembur_date = ?",
            (emp_id, tanggal)).fetchone()
        return dict(row) if row else None


def lembur_hari(tanggal: str) -> List[Dict[str, Any]]:
    """Semua lembur aktif pada satu tanggal (beserta nama)."""
    init_lembur()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.*, e.full_name FROM lembur l
               JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.lembur_date = ? AND l.status = 'AKTIF'
               ORDER BY e.full_name""", (tanggal,)).fetchall()]


def lembur_bulan(tahun_bulan: str) -> List[Dict[str, Any]]:
    init_lembur()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.*, e.full_name FROM lembur l
               JOIN employees e ON e.emp_id = l.emp_id
               WHERE substr(l.lembur_date, 1, 7) = ? AND l.status = 'AKTIF'
               ORDER BY l.lembur_date, e.full_name""", (tahun_bulan,)).fetchall()]


def riwayat_lembur_emp(emp_id: str, limit: int = 30) -> List[Dict[str, Any]]:
    init_lembur()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM lembur WHERE emp_id = ? AND status = 'AKTIF' "
            "ORDER BY lembur_date DESC LIMIT ?", (emp_id, limit)).fetchall()]


def catat_lembur(emp_id: str, tanggal: str, catatan: str = "",
                 isi_libur: bool = False,
                 nominal: Optional[int] = None) -> Tuple[bool, str]:
    """Daftar lembur harian. Lembur tidak dibatasi 1 orang/hari (boleh satu tim)."""
    init_lembur()
    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, f"Karyawan {emp_id} tidak ditemukan."
    if not emp.get("is_active"):
        return False, f"{emp['full_name']} berstatus nonaktif."
    try:
        datetime.strptime(tanggal, "%Y-%m-%d")
    except (TypeError, ValueError):
        return False, "Tanggal harus berformat YYYY-MM-DD."

    rules = get_lembur_rules()
    nilai = int(nominal if nominal is not None else rules.get("nominal") or 0)
    ts = now_str()
    with get_conn() as conn:
        ada = conn.execute(
            "SELECT * FROM lembur WHERE emp_id = ? AND lembur_date = ?",
            (emp_id, tanggal)).fetchone()
        if ada and ada["status"] == "AKTIF":
            return False, (f"{emp['full_name']} sudah tercatat lembur pada "
                           f"<b>{tanggal}</b>.")
        if ada:  # pernah dibatalkan -> aktifkan lagi
            conn.execute(
                "UPDATE lembur SET status = 'AKTIF', dibayar = 'BELUM', nominal = ?, "
                "isi_libur = ?, catatan = ?, asked_at = NULL, decided_at = NULL, "
                "updated_at = ? WHERE id = ?",
                (nilai, 1 if isi_libur else 0, (catatan or "").strip(), ts, ada["id"]))
        else:
            conn.execute(
                """INSERT INTO lembur (emp_id, lembur_date, status, dibayar, nominal,
                                       isi_libur, catatan, created_at, updated_at)
                   VALUES (?, ?, 'AKTIF', 'BELUM', ?, ?, ?, ?, ?)""",
                (emp_id, tanggal, nilai, 1 if isi_libur else 0,
                 (catatan or "").strip(), ts, ts))
        conn.commit()
    return True, (f"Lembur <b>{emp['full_name']}</b> ({emp_id}) pada "
                  f"<b>{tanggal}</b> tercatat.")


def batalkan_lembur(emp_id: str, tanggal: str) -> Tuple[bool, str]:
    """Batalkan lembur (mis. karyawan berubah pikiran)."""
    init_lembur()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM lembur WHERE emp_id = ? AND lembur_date = ? AND status = 'AKTIF'",
            (emp_id, tanggal)).fetchone()
        if not row:
            return False, "Tidak ada lembur aktif pada tanggal itu."
        if row["dibayar"] != "BELUM":
            return False, "Lembur ini sudah dibayar/dimasukkan saldo, tidak bisa dibatalkan."
        conn.execute("UPDATE lembur SET status = 'DIBATALKAN', updated_at = ? WHERE id = ?",
                     (now_str(), row["id"]))
        conn.commit()
    return True, f"Lembur {emp_id} tanggal {tanggal} dibatalkan."


def lembur_menunggu_keputusan(tanggal: str) -> List[Dict[str, Any]]:
    """Lembur aktif yang belum diputuskan bayarnya (calon pertanyaan admin 21:00)."""
    init_lembur()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.*, e.full_name FROM lembur l
               JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.lembur_date = ? AND l.status = 'AKTIF' AND l.dibayar = 'BELUM'
               ORDER BY l.id""", (tanggal,)).fetchall()]


def tandai_lembur_ditanya(lembur_id: int) -> None:
    init_lembur()
    with get_conn() as conn:
        conn.execute("UPDATE lembur SET asked_at = ? WHERE id = ?", (now_str(), lembur_id))
        conn.commit()


def putuskan_pembayaran_lembur(lembur_id: int, mode: str, admin_emp_id: str = ""
                               ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """mode 'TUNAI' = dibayar langsung malam itu; 'SALDO' = masuk saldo lembur (dibayar saat gajian)."""
    init_lembur()
    if mode not in ("TUNAI", "SALDO"):
        return False, "Pilihan pembayaran tidak dikenal.", None
    ts = now_str()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT l.*, e.full_name FROM lembur l JOIN employees e ON e.emp_id = l.emp_id "
            "WHERE l.id = ?", (lembur_id,)).fetchone()
        if not row:
            return False, "Data lembur tidak ditemukan.", None
        if row["status"] != "AKTIF":
            return False, "Lembur ini sudah dibatalkan.", None
        if row["dibayar"] != "BELUM":
            return False, "Pembayaran lembur ini sudah diputuskan.", None
        conn.execute(
            "UPDATE lembur SET dibayar = ?, decided_at = ?, updated_at = ? WHERE id = ?",
            (mode, ts, ts, lembur_id))
        conn.execute(
            """INSERT INTO admin_audit (ts, admin_emp_id, action, target_emp_id, reason, detail)
               VALUES (?, ?, 'lembur_bayar', ?, ?, ?)""",
            (ts, admin_emp_id or "", row["emp_id"],
             "tunai" if mode == "TUNAI" else "masuk saldo lembur",
             f"{row['lembur_date']} nominal {row['nominal']}"))
        conn.commit()
    nama = row["full_name"] or row["emp_id"]
    if mode == "TUNAI":
        return True, (f"Lembur <b>{nama}</b> {row['lembur_date']} dibayar "
                      f"<b>tunai {fmt_rupiah(row['nominal']).lstrip('+')}</b>."), dict(row)
    return True, (f"Lembur <b>{nama}</b> {row['lembur_date']} masuk "
                  f"<b>saldo lembur {fmt_rupiah(row['nominal']).lstrip('+')}</b> "
                  "(dibayar saat gajian)."), dict(row)


def ringkasan_saldo_lembur() -> Dict[str, Any]:
    """Total saldo lembur seluruh karyawan yang belum dibayar."""
    init_lembur()
    with get_conn() as conn:
        r = conn.execute(
            "SELECT COALESCE(SUM(nominal),0) AS total, COUNT(*) AS n, "
            "COUNT(DISTINCT emp_id) AS orang FROM lembur "
            "WHERE status = 'AKTIF' AND dibayar = 'SALDO'").fetchone()
    return {"total": int(r["total"] or 0), "jumlah": int(r["n"] or 0),
            "orang": int(r["orang"] or 0)}


def saldo_lembur_emp(emp_id: str) -> int:
    init_lembur()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(nominal),0) AS t FROM lembur "
            "WHERE emp_id = ? AND status = 'AKTIF' AND dibayar = 'SALDO'", (emp_id,)).fetchone()
    return int(row["t"] or 0)


def rincian_saldo_lembur() -> List[Dict[str, Any]]:
    """Saldo lembur per karyawan (untuk akuntansi & bot)."""
    init_lembur()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.emp_id, e.full_name, SUM(l.nominal) AS total, COUNT(*) AS hari
               FROM lembur l JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.status = 'AKTIF' AND l.dibayar = 'SALDO'
               GROUP BY l.emp_id, e.full_name
               ORDER BY total DESC""").fetchall()]


def tutup_saldo_lembur(emp_id: str, payroll_id: Optional[int] = None,
                       conn=None, mulai: Optional[str] = None,
                       selesai: Optional[str] = None) -> int:
    """Tandai saldo lembur sudah dibayar lewat gajian. Return total yang ditutup.

    `conn` dipakai bila pemanggil sudah memegang koneksi (hindari 'database is locked').
    Bila `mulai`/`selesai` diberikan, hanya lembur dalam rentang kerja tsb yang ditutup
    (lembur periode lain tetap menjadi saldo berjalan).
    """
    init_lembur()
    ts = now_str()

    def _kerja(c) -> int:
        if mulai and selesai:
            rows = c.execute(
                "SELECT id, nominal, lembur_date FROM lembur "
                "WHERE emp_id = ? AND status = 'AKTIF' AND dibayar = 'SALDO' "
                "AND date(lembur_date) BETWEEN ? AND ?",
                (emp_id, mulai, selesai)).fetchall()
        else:
            rows = c.execute(
                "SELECT id, nominal, lembur_date FROM lembur "
                "WHERE emp_id = ? AND status = 'AKTIF' AND dibayar = 'SALDO'",
                (emp_id,)).fetchall()
        total = sum(int(r["nominal"] or 0) for r in rows)
        for r in rows:
            c.execute(
                "UPDATE lembur SET dibayar = 'TUNAI', decided_at = ?, updated_at = ?, "
                "catatan = COALESCE(catatan,'') || ? WHERE id = ?",
                (ts, ts, f" [dibayar gajian #{payroll_id or '-'} {r['lembur_date']}]", r["id"]))
        c.commit()
        return total

    if conn is not None:
        return _kerja(conn)
    with get_conn() as c:
        return _kerja(c)


def ubah_libur_jadi_lembur(emp_id: str, tanggal: str) -> Tuple[bool, str]:
    """Karyawan mengubah status libur -> lembur.

    Syarat: hanya untuk hari ini, dan belum lewat batas (default 10:00 WIB).
    """
    init_lembur()
    rules = get_lembur_rules()
    now = now_wib()
    hari_ini = now.strftime("%Y-%m-%d")
    if tanggal != hari_ini:
        return False, "Perubahan libur menjadi lembur hanya bisa untuk hari ini."
    try:
        batas = time.fromisoformat(str(rules.get("batas_ganti") or "10:00:00"))
    except ValueError:
        batas = time.fromisoformat("10:00:00")
    if now.time() >= batas:
        return False, (f"Batas ubah libur menjadi lembur sudah lewat "
                       f"(pukul {batas.strftime('%H:%M')} WIB).")

    l = libur_pada(tanggal)
    if not l or l["emp_id"] != emp_id:
        return False, "Anda tidak tercatat libur hari ini."
    if lembur_pada(emp_id, tanggal) and (lembur_pada(emp_id, tanggal) or {}).get("status") == "AKTIF":
        return False, "Anda sudah tercatat lembur hari ini."

    ok, pesan = catat_lembur(emp_id, tanggal, "ganti libur jadi lembur", isi_libur=True)
    if not ok:
        return False, pesan
    with get_conn() as conn:
        conn.execute("DELETE FROM leaves WHERE id = ?", (l["id"],))
        conn.commit()
    emp = get_employee_by_id(emp_id) or {}
    return True, (f"Libur <b>{emp.get('full_name', emp_id)}</b> diubah menjadi "
                  f"<b>lembur {tanggal}</b>. Status libur dibatalkan.")


def lembur_ke_slip(emp_id: str) -> Dict[str, Any]:
    """Angka lembur untuk pratinjau slip: belum dibayar (saldo) & sudah dibayar tunai."""
    init_lembur()
    with get_conn() as conn:
        saldo = conn.execute(
            "SELECT COALESCE(SUM(nominal),0) AS t FROM lembur "
            "WHERE emp_id = ? AND status = 'AKTIF' AND dibayar = 'SALDO'", (emp_id,)).fetchone()
        tunai = conn.execute(
            "SELECT COALESCE(SUM(nominal),0) AS t FROM lembur "
            "WHERE emp_id = ? AND status = 'AKTIF' AND dibayar = 'TUNAI'", (emp_id,)).fetchone()
    return {"saldo": int(saldo["t"] or 0), "tunai": int(tunai["t"] or 0)}


def lembur_dibayar_hari(tanggal: str) -> List[Dict[str, Any]]:
    """Lembur yang dibayar tunai pada tanggal itu (untuk laporan/akuntansi)."""
    init_lembur()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.*, e.full_name FROM lembur l
               JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.lembur_date = ? AND l.status = 'AKTIF' AND l.dibayar = 'TUNAI'
               ORDER BY e.full_name""", (tanggal,)).fetchall()]


# ---------------- KASBON CICILAN ----------------
# Kasbon boleh dicicil 2–4 kali gajian. Tiap kasbon punya "sisa" (outstanding)
# dan "cicilan" (potongan per gajian). Kasbon lama tanpa skema -> cicilan = 0,
# artinya tetap dilunasi sekali seperti sebelumnya (data lama tidak berubah).

def init_kasbon_cicilan() -> None:
    """Tambah kolom cicilan & tabel riwayat potongan (idempoten)."""
    with get_conn() as conn:
        ada = {r["name"] for r in conn.execute("PRAGMA table_info(cash_advances)").fetchall()}
        for kol, tipe in (("sisa", "INTEGER"),            # NULL = lunasi sekali (kasbon lama)
                          ("cicilan", "INTEGER NOT NULL DEFAULT 0"),
                          ("rencana_kali", "INTEGER NOT NULL DEFAULT 0"),
                          ("catatan_cicilan", "TEXT")):
            if kol not in ada:
                conn.execute(f"ALTER TABLE cash_advances ADD COLUMN {kol} {tipe}")
        # saldo awal = amount untuk baris yang belum pernah dipotong
        conn.execute("UPDATE cash_advances SET sisa = amount WHERE sisa IS NULL "
                     "AND status IN ('approved', 'pending')")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kasbon_bayar (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                kasbon_id   INTEGER NOT NULL,
                emp_id      TEXT NOT NULL,
                payroll_id  INTEGER,
                tanggal     TEXT NOT NULL,
                nominal     INTEGER NOT NULL,
                sisa_akhir  INTEGER NOT NULL DEFAULT 0,
                created_at  TEXT NOT NULL,
                FOREIGN KEY (kasbon_id) REFERENCES cash_advances(id)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kasbon_bayar ON kasbon_bayar(kasbon_id)")
        conn.commit()


# ---------------- UANG MUKA GAJI (BUKAN KASBON) ----------------
# Uang muka gaji dicatat terpisah dari cash_advances. Saat gajian normal,
# nominalnya dipotong dari slip periode yang sama lalu ditandai 'terpakai'.

def init_gaji_muka() -> None:
    """Buat tabel & indeks uang muka gaji (idempoten)."""
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS gaji_muka (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                emp_id      TEXT NOT NULL,
                period_label TEXT NOT NULL,
                amount      INTEGER NOT NULL,
                status      TEXT NOT NULL DEFAULT 'open',
                payroll_id  INTEGER,
                catatan     TEXT,
                created_by  TEXT,
                created_at  TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gaji_muka_emp ON gaji_muka(emp_id, status)"
        )
        conn.commit()


def _total_gaji_muka_conn(conn, emp_id: str,
                          period_label: Optional[str] = None) -> int:
    if period_label is None:
        row = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t FROM gaji_muka "
            "WHERE emp_id = ? AND status = 'open'", (emp_id,)).fetchone()
    else:
        row = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t FROM gaji_muka "
            "WHERE emp_id = ? AND period_label = ? AND status = 'open'",
            (emp_id, period_label)).fetchone()
    return int(row["t"] or 0)


def total_gaji_muka(emp_id: str, period_label: Optional[str] = None) -> int:
    """Total uang muka gaji yang masih open (semua periode bila None)."""
    init_gaji_muka()
    with get_conn() as conn:
        return _total_gaji_muka_conn(conn, emp_id, period_label)


def catat_gaji_muka(emp_id: str, amount: int,
                    period_label: Optional[str] = None,
                    admin_emp_id: str = "") -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Catat uang muka gaji. Tidak pernah menyentuh tabel kasbon."""
    init_gaji_muka()
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return False, "Nominal tidak valid.", None
    if amount <= 0:
        return False, "Nominal harus lebih dari 0.", None
    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, "Karyawan tidak ditemukan.", None
    if period_label is None:
        per = periode_gaji(emp)
        period_label = per["label"]
        # Bila periode berjalan sudah lunas, uang muka untuk periode berikutnya.
        if slip_lunas(emp_id, period_label):
            period_label = periode_serah_awal(emp)["label"]
    period_label = str(period_label).strip()
    gaji = int(emp.get("base_salary") or 0)
    sudah = total_gaji_muka(emp_id, period_label)
    if sudah + amount > gaji:
        return False, (
            f"Uang muka melebihi gaji pokok. Gaji pokok "
            f"{fmt_rupiah(gaji).lstrip('+')}, sudah diajukan "
            f"{fmt_rupiah(sudah).lstrip('+')}."
        ), None
    with get_conn() as conn:
        ada = conn.execute(
            "SELECT accept_status FROM payrolls WHERE emp_id = ? AND period_label = ? "
            "AND accept_status IN ('pending','accepted') ORDER BY id DESC LIMIT 1",
            (emp_id, period_label)).fetchone()
        if ada:
            return False, (f"Periode {period_label} sudah ada slip "
                           f"{ada['accept_status']}. Tidak bisa menambah uang muka."), None
        cur = conn.execute(
            """INSERT INTO gaji_muka
               (emp_id, period_label, amount, status, payroll_id, catatan,
                created_by, created_at)
               VALUES (?, ?, ?, 'open', NULL, ?, ?, ?)""",
            (emp_id, period_label, amount, "uang muka gaji", admin_emp_id, now_str()))
        conn.commit()
        row = conn.execute("SELECT * FROM gaji_muka WHERE id = ?",
                           (cur.lastrowid,)).fetchone()
    return True, (f"Uang muka gaji {fmt_rupiah(amount).lstrip('+')} dicatat "
                  f"untuk periode {period_label}."), dict(row)


def daftar_gaji_muka(emp_id: str,
                     period_label: Optional[str] = None) -> List[Dict[str, Any]]:
    init_gaji_muka()
    with get_conn() as conn:
        if period_label is None:
            rows = conn.execute(
                "SELECT * FROM gaji_muka WHERE emp_id = ? ORDER BY id DESC",
                (emp_id,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM gaji_muka WHERE emp_id = ? AND period_label = ? "
                "ORDER BY id DESC", (emp_id, period_label)).fetchall()
    return [dict(r) for r in rows]


def batalkan_gaji_muka(gaji_muka_id: int,
                       admin_emp_id: str = "") -> Tuple[bool, str]:
    """Batalkan uang muka yang masih open."""
    init_gaji_muka()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM gaji_muka WHERE id = ?",
                           (gaji_muka_id,)).fetchone()
        if not row:
            return False, "Uang muka tidak ditemukan."
        if row["status"] != "open":
            return False, "Hanya uang muka berstatus open yang bisa dibatalkan."
        conn.execute("UPDATE gaji_muka SET status = 'batal' WHERE id = ?",
                     (gaji_muka_id,))
        conn.execute(
            """INSERT INTO admin_audit
               (ts, admin_emp_id, action, target_emp_id, reason, detail)
               VALUES (?, ?, 'gaji_muka_batal', ?, ?, ?)""",
            (now_str(), admin_emp_id or "", row["emp_id"], "batalkan uang muka gaji",
             f"id {gaji_muka_id}; nominal {int(row['amount'] or 0)}"))
        conn.commit()
    return True, "Uang muka gaji dibatalkan."


def pakai_gaji_muka_untuk_payroll(payroll_id: int, conn=None) -> int:
    """Tandai uang muka open karyawan+periode slip ini sebagai terpakai."""
    if conn is None:
        init_gaji_muka()
        with get_conn() as c:
            total = _pakai_gaji_muka_untuk_payroll(payroll_id, c)
            c.commit()
            return total
    return _pakai_gaji_muka_untuk_payroll(payroll_id, conn)


def _pakai_gaji_muka_untuk_payroll(payroll_id: int, conn) -> int:
    p = conn.execute(
        "SELECT emp_id, period_label FROM payrolls WHERE id = ?",
        (payroll_id,)).fetchone()
    if not p:
        return 0
    rows = conn.execute(
        "SELECT id, amount FROM gaji_muka WHERE emp_id = ? AND period_label = ? "
        "AND status = 'open'", (p["emp_id"], p["period_label"])).fetchall()
    total = sum(int(r["amount"] or 0) for r in rows)
    if rows:
        conn.execute(
            "UPDATE gaji_muka SET status = 'terpakai', payroll_id = ? "
            "WHERE emp_id = ? AND period_label = ? AND status = 'open'",
            (payroll_id, p["emp_id"], p["period_label"]))
    return total


def sisa_kasbon(kasbon: Dict[str, Any]) -> int:
    """Sisa hutang satu kasbon (NULL/None = belum skema cicilan -> sebesar amount)."""
    s = kasbon.get("sisa")
    return int(kasbon.get("amount") or 0) if s is None else int(s)


def kasbon_cicilan_aktif(emp_id: str) -> List[Dict[str, Any]]:
    """Kasbon aktif yang masih punya sisa hutang, urut terlama dulu (FIFO)."""
    init_kasbon_cicilan()
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM cash_advances WHERE emp_id = ? AND status IN ('approved','pending') "
            "ORDER BY approved_at, id", (emp_id,)).fetchall()]
    return [r for r in rows if sisa_kasbon(r) > 0]


def _batasi_cicilan(kasbon: Dict[str, Any], nominal: int) -> int:
    """Jaga cicilan tidak melebihi sisa dan tidak lebih kecil dari 1 rupiah."""
    sisa = sisa_kasbon(kasbon)
    n = max(0, min(int(nominal), sisa))
    return n


def potongan_kasbon_gajian(emp_id: str) -> Tuple[int, List[Dict[str, Any]]]:
    """Hitung total potongan kasbon untuk gajian ini + rinciannya.

    Aturan: tiap kasbon dipotong sebesar `cicilan`-nya (atau seluruh sisa bila
    tidak bercicilan), dibatasi sisa hutang, urut terlama dulu.
    """
    init_kasbon_cicilan()
    total = 0
    rincian = []
    for k in kasbon_cicilan_aktif(emp_id):
        sisa = sisa_kasbon(k)
        cic = int(k.get("cicilan") or 0)
        potong = sisa if cic <= 0 else _batasi_cicilan(k, cic)
        if potong <= 0:
            continue
        total += potong
        rincian.append({"kasbon_id": k["id"], "amount": int(k["amount"]),
                        "sisa_awal": sisa, "potong": potong,
                        "sisa_akhir": sisa - potong,
                        "cicilan": cic, "reason": k.get("reason") or ""})
    return total, rincian


def hitung_lembur_untuk_gaji(emp_id: str) -> int:
    """Total saldo lembur yang akan ikut gajian karyawan ini."""
    init_lembur()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(nominal),0) AS t FROM lembur "
            "WHERE emp_id = ? AND status = 'AKTIF' AND dibayar = 'SALDO'", (emp_id,)).fetchone()
    return int(row["t"] or 0)


def catat_absen_manual(
    emp_id: str,
    tanggal: str,
    jam: str,
    admin_emp_id: str = "",
    alasan: str = "",
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Absen/koreksi manual oleh admin (cadangan bila absen normal gagal).

    - `tanggal` YYYY-MM-DD, `jam` HH:MM atau HH:MM:SS (waktu WIB saat karyawan
      sebenarnya masuk, bukan waktu admin mengetik).
    - Bila sudah ada absen di tanggal itu -> dianggap KOREKSI: jam dan bonus
      dihitung ulang, selisih bonus lama dikembalikan lewat ledger.
    - is_early/is_first_arrival dihitung dari jam manual, jadi peringkat terpagi
      ikut menyesuaikan jam yang diketik admin.
    - Semua tindakan dicatat di admin_audit.
    """
    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, f"Karyawan {emp_id} tidak ditemukan.", None
    if not emp.get("is_active"):
        return False, f"Karyawan {emp.get('full_name', emp_id)} sudah nonaktif.", None

    try:
        tgl = datetime.strptime(str(tanggal).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False, "Tanggal tidak valid (format YYYY-MM-DD).", None

    jam_bersih = str(jam).strip().replace(".", ":").replace(",", ":")
    try:
        j = time.fromisoformat(jam_bersih if jam_bersih.count(":") == 2 else jam_bersih + ":00")
    except ValueError:
        return False, "Jam tidak valid (format HH:MM atau HH:MM:SS).", None

    today = now_wib().date()
    if tgl > today:
        return False, "Tanggal absen tidak boleh di masa depan.", None
    if tgl == today and j > now_wib().time():
        return False, "Jam absen tidak boleh melebihi jam sekarang.", None
    if tgl < today - timedelta(days=31):
        return False, "Koreksi dibatasi maksimal 31 hari ke belakang.", None

    work_date = tgl.strftime("%Y-%m-%d")
    check_in = j.strftime("%H:%M:%S")
    ts = now_str()
    alasan_bersih = (alasan or "").strip()
    sumber = "KOREKSI ADMIN (absen manual)" + (f" — {alasan_bersih}" if alasan_bersih else "")

    import fitur as _fitur
    _bonus_on = _fitur.aktif("bonus")
    _ontime_on = _bonus_on and _fitur.aktif("bonus_ontime")
    _gercep_on = _bonus_on and _fitur.aktif("bonus_gercep")
    with get_conn() as conn:
        rules = conn.execute("SELECT * FROM bonus_rules WHERE id = 1").fetchone()
        rules = dict(rules) if rules else {}
        atur = aturan_hari(rules, work_date)
        cutoff = time.fromisoformat(atur["cutoff"])
        early_val = int(atur["bonus_pagi"]) if _ontime_on else 0
        first_val = int(rules.get("first_bonus") or 0)

        koreksi = conn.execute(
            "SELECT * FROM attendances WHERE emp_id = ? AND work_date = ?",
            (emp_id, work_date),
        ).fetchone()

        is_early = 1 if j < cutoff else 0
        # Peringkat dihitung dari urutan jam sebenarnya pada tanggal itu.
        if _gercep_on:
            bonus_terpagi, posisi = peringkat_terpagi(emp_id, work_date, check_in)
        else:
            bonus_terpagi, posisi = 0, 0
        is_first = 1 if posisi == 1 else 0

        bonus = 0
        saldo = int(emp["bonus_balance"] or 0)
        bonus_lama = int(koreksi["bonus_awarded"] or 0) if koreksi else 0
        if is_early and early_val:
            bonus += early_val
        if bonus_terpagi:
            bonus += bonus_terpagi
        # Batas wajar: maksimal early_bonus + first_bonus per hari (mis. 5.000 + 5.000).
        _maks = early_val + int(rules.get("first_bonus") or 0)  # pagi + juara 1
        if _maks > 0 and bonus > _maks:
            bonus = _maks
        # Selisih bonus vs yang sudah tercatat harus masuk ledger, baik untuk
        # absen manual baru maupun koreksi, agar saldo bisa diaudit.
        perlu_update_saldo = bonus != bonus_lama
        if perlu_update_saldo:
            selisih_bonus = bonus - bonus_lama
            catatan_ledger = (f"Absen manual {work_date} {check_in[:8]} "
                              f"(sebelumnya {bonus_lama})")
            saldo = _catat_bonus(conn, emp_id, selisih_bonus, catatan_ledger,
                                 "manual_add", ref_date=work_date)

        if koreksi:
            conn.execute(
                """UPDATE attendances
                   SET check_in_time = ?, mac_address_used = ?, is_early = ?,
                       is_first_arrival = ?, bonus_awarded = ?, channel_deleted = 1
                   WHERE id = ?""",
                (check_in, sumber, is_early, is_first, bonus, koreksi["id"]),
            )
            att_id = int(koreksi["id"])
        else:
            cur = conn.execute(
                """INSERT INTO attendances (
                    emp_id, work_date, check_in_time, mac_address_used,
                    is_early, is_first_arrival, bonus_awarded, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (emp_id, work_date, check_in, sumber, is_early, is_first, bonus, ts),
            )
            att_id = int(cur.lastrowid)

        if perlu_update_saldo:
            conn.execute(
                "UPDATE employees SET bonus_balance = ?, updated_at = ? WHERE emp_id = ?",
                (saldo, ts, emp_id),
            )
        # Absen manual bisa mengubah urutan terpagi hari itu -> hitung ulang semua.
        _hitung_ulang_peringkat(conn, work_date)
        conn.execute(
            """INSERT INTO admin_audit
               (ts, admin_emp_id, action, target_emp_id, reason, detail)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (ts, admin_emp_id or "", "absen_manual_koreksi" if koreksi else "absen_manual_baru",
             emp_id, alasan_bersih,
             f"{work_date} {check_in}; bonus lama {bonus_lama} -> {bonus}"),
        )
        conn.commit()

    pesan = (
        f"Absen manual {'DIPERBARUI' if koreksi else 'DICATAT'}: "
        f"{emp['full_name']} ({emp_id}) — {work_date} {check_in[:5]} WIB."
    )
    return True, pesan, {
        "att_id": att_id,
        "emp_id": emp_id,
        "full_name": emp["full_name"],
        "work_date": work_date,
        "check_in_time": check_in[:8],
        "koreksi": bool(koreksi),
        "is_early": bool(is_early),
        "is_first_arrival": bool(is_first),
        "bonus_awarded": bonus,
        "bonus_lama": bonus_lama,
    }


def absen_satu_hari(tanggal: str) -> List[Dict[str, Any]]:
    """Daftar absen pada satu tanggal (untuk tampilan/hapus manual di bot)."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT a.id, a.emp_id, a.work_date, a.check_in_time,
                      a.mac_address_used, a.bonus_awarded, e.full_name
               FROM attendances a JOIN employees e ON e.emp_id = a.emp_id
               WHERE a.work_date = ?
               ORDER BY a.check_in_time, a.id""",
            (tanggal,)).fetchall()]


def bersihkan_ledger_yatim() -> int:
    """Hapus baris ledger yang tidak punya absen (sisa koreksi/hapus).

    Ledger tanpa absen membuat saldo menggelembung dan tidak bisa diaudit.
    Return jumlah baris yang dihapus.
    """
    with get_conn() as conn:
        yatim = conn.execute(
            """SELECT l.id, l.emp_id, l.amount FROM bonus_ledger l
               LEFT JOIN attendances a
                 ON a.emp_id = l.emp_id AND a.work_date = l.ref_date
               WHERE l.entry_type IN ('early_arrival','first_arrival','manual_add')
                 AND a.id IS NULL"""
        ).fetchall()
        if not yatim:
            return 0
        for r in yatim:
            conn.execute("DELETE FROM bonus_ledger WHERE id = ?", (r["id"],))
        ids = sorted({r["emp_id"] for r in yatim})
        for e in ids:
            _recalc_bonus(conn, e)
        conn.commit()
        return len(yatim)


def hapus_absen_manual(att_id: int, admin_emp_id: str = "",
                       alasan: str = "") -> Tuple[bool, str]:
    """Hapus satu absen (koreksi penghapusan) & kembalikan bonus yang pernah diberi."""
    ts = now_str()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM attendances WHERE id = ?", (att_id,)).fetchone()
        if not row:
            return False, "Data absen tidak ditemukan."
        bonus = int(row["bonus_awarded"] or 0)
        saldo = 0
        emp = conn.execute(
            "SELECT bonus_balance FROM employees WHERE emp_id = ?",
            (row["emp_id"],)).fetchone()
        if emp is not None:
            saldo = int(emp["bonus_balance"] or 0) - bonus
            if bonus:
                conn.execute(
                    """INSERT INTO bonus_ledger
                       (emp_id, entry_type, amount, balance_after, ref_date, notes, created_at)
                       VALUES (?, 'manual_add', ?, ?, ?, ?, ?)""",
                    (row["emp_id"], -bonus, saldo, row["work_date"],
                     f"Absen {row['check_in_time'][:5]} dihapus admin", ts),
                )
                conn.execute(
                    "UPDATE employees SET bonus_balance = ?, updated_at = ? WHERE emp_id = ?",
                    (saldo, ts, row["emp_id"]),
                )
        # Bila yang dihapus adalah pemegang status terpagi, berikan ke absen awal berikutnya.
        if int(row["is_first_arrival"] or 0):
            pengganti = conn.execute(
                """SELECT id FROM attendances
                   WHERE work_date = ? AND is_early = 1 AND id <> ?
                   ORDER BY check_in_time, id LIMIT 1""",
                (row["work_date"], att_id)).fetchone()
            if pengganti:
                conn.execute("UPDATE attendances SET is_first_arrival = 1 WHERE id = ?",
                             (pengganti["id"],))
        conn.execute("DELETE FROM attendances WHERE id = ?", (att_id,))
        conn.execute(
            """INSERT INTO admin_audit
               (ts, admin_emp_id, action, target_emp_id, reason, detail)
               VALUES (?, ?, 'absen_manual_hapus', ?, ?, ?)""",
            (ts, admin_emp_id or "", row["emp_id"], (alasan or "").strip(),
             f"{row['work_date']} {row['check_in_time']}; bonus dikembalikan {bonus}"),
        )
        conn.commit()
    return True, (f"Absen {row['emp_id']} tanggal {row['work_date']} "
                  f"({row['check_in_time'][:5]}) dihapus. Bonus "
                  f"{fmt_rupiah(bonus).lstrip('+')} ditarik kembali.")


def validasi_tanggal_absen_manual(emp_id: str, tanggal: str) -> Tuple[bool, str]:
    """Cek karyawan & tanggal sebelum admin mengetik jam."""
    emp = get_employee_by_id(emp_id) if emp_id else None
    if not emp:
        return False, "Karyawan tidak ditemukan."
    if not emp.get("is_active"):
        return False, f"{emp.get('full_name', emp_id)} sudah nonaktif."
    try:
        tgl = datetime.strptime(str(tanggal).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False, "Tanggal tidak valid (format YYYY-MM-DD)."
    today = now_wib().date()
    if tgl > today:
        return False, "Tanggal absen tidak boleh di masa depan."
    if tgl < today - timedelta(days=31):
        return False, "Koreksi dibatasi maksimal 31 hari ke belakang."
    return True, ""


def absen_hari_ada(tanggal: str) -> bool:
    with get_conn() as conn:
        return conn.execute(
            "SELECT 1 FROM attendances WHERE work_date = ? LIMIT 1", (tanggal,)
        ).fetchone() is not None


def init_pesan_channel() -> None:
    """Tabel pencatat semua pesan bot di channel supaya bisa dihapus otomatis."""
    with get_conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS pesan_channel (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                tanggal     TEXT NOT NULL,
                jenis       TEXT NOT NULL,
                msg_id      BIGINT NOT NULL,
                created_at  TEXT NOT NULL
            )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pesan_channel_tgl "
                     "ON pesan_channel(tanggal)")
        conn.commit()


def simpan_pesan_channel(tanggal: str, jenis: str, msg_id: int) -> None:
    """Catat pesan bot di channel agar bisa dihapus saat hari berganti."""
    init_pesan_channel()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO pesan_channel (tanggal, jenis, msg_id, created_at)
               VALUES (?, ?, ?, ?)""",
            (str(tanggal)[:10], jenis, int(msg_id), now_str()))
        conn.commit()


def pesan_channel_lama(tanggal_hari_ini: str) -> List[int]:
    """ID pesan channel dari tanggal sebelum hari ini."""
    init_pesan_channel()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT msg_id FROM pesan_channel WHERE tanggal < ?",
            (str(tanggal_hari_ini)[:10],)).fetchall()
        return [int(r["msg_id"]) for r in rows if r["msg_id"]]


def hapus_catatan_pesan_channel(ids: List[int]) -> None:
    if not ids:
        return
    with get_conn() as conn:
        q = ",".join("?" * len(ids))
        conn.execute(f"DELETE FROM pesan_channel WHERE msg_id IN ({q})",
                     tuple(int(i) for i in ids))
        conn.commit()


def attendance_channel_lama(tanggal_hari_ini: str) -> List[Dict[str, Any]]:
    """Absen dari hari sebelum tanggal_hari_ini yang masih punya pesan channel aktif."""
    batas = str(tanggal_hari_ini)[:10]
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id, channel_msg_id, work_date FROM attendances
               WHERE work_date < ? AND channel_msg_id IS NOT NULL
                 AND COALESCE(channel_deleted, 0) = 0
               ORDER BY work_date ASC, id ASC""",
            (batas,),
        ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "channel_msg_id": int(r["channel_msg_id"]),
            "work_date": str(r["work_date"] or ""),
        }
        for r in rows if r["channel_msg_id"]
    ]


def tandai_attendance_channel_deleted(att_id: int) -> None:
    """Tandai pesan channel absen sudah terhapus (idempoten)."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE attendances SET channel_deleted = 1 WHERE id = ?",
            (int(att_id),),
        )
        conn.commit()


def greeting_msg_lama(tanggal_hari_ini: str) -> List[Dict[str, Any]]:
    """Greeting/apresiasi channel dari tanggal sebelum hari ini."""
    batas = str(tanggal_hari_ini)[:10]
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT kunci, nilai FROM app_state WHERE kunci LIKE 'greeting_msg:%'"
        ).fetchall()
    hasil: List[Dict[str, Any]] = []
    for r in rows:
        kunci = str(r["kunci"] or "")
        tgl = kunci.split(":", 1)[1] if ":" in kunci else ""
        if not tgl or tgl >= batas:
            continue
        try:
            mid = int(r["nilai"])
        except (TypeError, ValueError):
            mid = 0
        if mid > 0:
            hasil.append({"kunci": kunci, "tanggal": tgl, "msg_id": mid})
    return hasil


def hapus_app_state(kunci: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM app_state WHERE kunci = ?", (str(kunci),))
        conn.commit()


def get_app_state(kunci: str) -> Optional[str]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT nilai FROM app_state WHERE kunci = ?", (str(kunci),)
        ).fetchone()
    if not row:
        return None
    nilai = row["nilai"]
    return None if nilai is None else str(nilai)


def set_app_state(kunci: str, nilai: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO app_state (kunci, nilai, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(kunci) DO UPDATE SET nilai = excluded.nilai,
                                               updated_at = excluded.updated_at""",
            (str(kunci), str(nilai), now_str()),
        )
        conn.commit()


def bersihkan_channel_kemarin(tanggal_hari_ini: str) -> Dict[str, int]:
    """Hapus jejak channel untuk hari-hari sebelum tanggal_hari_ini.

    Mengembalikan {'absen': jumlah pesan absen yang ditandai terhapus,
                  'apresiasi': jumlah tanggal apresiasi yang dilupakan}.
    """
    hasil = {"absen": 0, "apresiasi": 0}
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id, channel_msg_id FROM attendances
               WHERE work_date < ? AND channel_msg_id IS NOT NULL
                 AND COALESCE(channel_deleted, 0) = 0""", (tanggal_hari_ini,)
        ).fetchall()
        # Tandai semua pesan absen hari kemarin supaya tidak dikirim ulang.
        hasil["absen_msg"] = []
        for r in rows:
            conn.execute("UPDATE attendances SET channel_deleted = 1 WHERE id = ?", (r["id"],))
            if r["channel_msg_id"]:
                hasil["absen_msg"].append(int(r["channel_msg_id"]))
        hasil["absen"] = len(rows)

        # Apresiasi: kumpulkan id pesan dari hari sebelumnya lalu lupakan.
        greets = conn.execute(
            "SELECT kunci, nilai FROM app_state WHERE kunci LIKE 'greeting_msg:%'"
        ).fetchall()
        hasil["apresiasi_msg"] = []
        for g in greets:
            tgl = g["kunci"].split(":", 1)[1]
            if tgl >= tanggal_hari_ini:
                continue
            try:
                mid = int(g["nilai"])
            except (TypeError, ValueError):
                mid = 0
            hasil["apresiasi"] += 1
            if mid:
                hasil["apresiasi_msg"].append(mid)
            conn.execute("DELETE FROM app_state WHERE kunci = ?", (g["kunci"],))
        # Pesan tabel harian & apresiasi yang tercatat di pesan_channel.
        hasil["tabel_msg"] = pesan_channel_lama(tanggal_hari_ini)
        conn.commit()
    return hasil


def set_attendance_channel_msg_id(att_id: int, msg_id: int) -> None:
    """Simpan id pesan channel untuk absen ini (dipakai rekap harian saat hapus/ulang)."""
    with get_conn() as conn:
        conn.execute("UPDATE attendances SET channel_msg_id = ? WHERE id = ?",
                     (int(msg_id), int(att_id)))
        conn.commit()


def update_employee_profile(
    emp_id: str,
    full_name: Optional[str] = None,
    base_salary: Optional[int] = None,
) -> Tuple[bool, str]:
    """Ubah nama dan/atau gaji pokok karyawan dengan mempertahankan emp_id yang sama."""
    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, "Data karyawan tidak ditemukan."
    nama_baru = (full_name if full_name is not None else emp["full_name"]).strip()
    if len(nama_baru) < 2:
        return False, "Nama minimal 2 karakter."
    gaji_baru = int(base_salary) if base_salary is not None else int(emp["base_salary"] or 0)
    if gaji_baru < 0:
        return False, "Gaji pokok tidak boleh negatif."

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE employees
            SET full_name = ?, base_salary = ?, updated_at = ?
            WHERE emp_id = ?
            """,
            (nama_baru, gaji_baru, now_str(), emp_id),
        )
        conn.commit()
    return True, f"Data karyawan <code>{emp_id}</code> diperbarui: <b>{nama_baru}</b> (Gaji: {fmt_rupiah(gaji_baru).lstrip('+')})."

REGISTRASI_SCHEMA = """
CREATE TABLE IF NOT EXISTS registrations (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id    BIGINT NOT NULL,
    telegram_name  TEXT,
    submitted_name TEXT NOT NULL,
    emp_id         TEXT,
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'approved', 'rejected')),
    approved_by    TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT,
    matched_emp_id TEXT
);
"""

REGISTRASI_MIGRASI = [
    ("telegram_name", "ALTER TABLE registrations ADD COLUMN telegram_name TEXT"),
    ("emp_id", "ALTER TABLE registrations ADD COLUMN emp_id TEXT"),
    ("approved_by", "ALTER TABLE registrations ADD COLUMN approved_by TEXT"),
    ("updated_at", "ALTER TABLE registrations ADD COLUMN updated_at TEXT"),
    ("matched_emp_id", "ALTER TABLE registrations ADD COLUMN matched_emp_id TEXT"),
]


def init_registrations() -> None:
    with get_conn() as conn:
        conn.executescript(REGISTRASI_SCHEMA)
        ada = {r["name"] for r in conn.execute("PRAGMA table_info(registrations)").fetchall()}
        for kolom, ddl in REGISTRASI_MIGRASI:
            if kolom not in ada:
                conn.execute(ddl)
        conn.commit()


def list_registrations(status: str = "pending") -> List[Dict[str, Any]]:
    init_registrations()
    with get_conn() as conn:
        return [
            dict(r) for r in conn.execute(
                "SELECT * FROM registrations WHERE status = ? ORDER BY id ASC", (status,)
            ).fetchall()
        ]


def get_registration(reg_id: int) -> Optional[Dict[str, Any]]:
    init_registrations()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM registrations WHERE id = ?", (reg_id,)).fetchone()
        return dict(row) if row else None


def nomor_emp_berikut(prefix: str = "EMP-") -> str:
    init_registrations()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT emp_id FROM employees WHERE emp_id LIKE ?", (prefix + "%",)
        ).fetchall()
    nomor = []
    for r in rows:
        ekor = r["emp_id"][len(prefix):]
        # hanya nomor pendek (EMP-001..EMP-999); EMP-<telegram_id> diabaikan
        if ekor.isdigit() and len(ekor) <= 4:
            nomor.append(int(ekor))
    return f"{prefix}{(max(nomor) + 1) if nomor else 1:03d}"


def valid_emp_id(kode: str) -> Optional[str]:
    """Normalisasi ID karyawan manual. None bila tidak valid."""
    kode = (kode or "").strip().upper().replace(" ", "-")
    if not (2 <= len(kode) <= 20):
        return None
    if not all(ch.isalnum() or ch in "-_." for ch in kode):
        return None
    if not any(ch.isalnum() for ch in kode):
        return None
    return kode


# Tabel yang menyimpan emp_id (untuk rename ID tanpa memutus riwayat)
_EMP_REF: Dict[str, List[str]] = {
    "attendances": ["emp_id"],
    "bonus_ledger": ["emp_id"],
    "cash_advances": ["emp_id"],
    "leaves": ["emp_id"],
    "payrolls": ["emp_id"],
    "registrations": ["emp_id", "matched_emp_id"],
    "name_requests": ["emp_id"],
}


def rename_emp_id(lama: str, baru: str) -> Tuple[bool, str]:
    """Ganti ID karyawan beserta seluruh riwayatnya (absen, gaji, bonus, kasbon).

    FK di DB aktif tanpa ON UPDATE CASCADE, jadi relasi dimatikan sementara
    selagi ID lama diganti ke ID baru di semua tabel.
    """
    lama = (lama or "").strip()
    baru_norm = valid_emp_id(baru)
    if not baru_norm:
        return False, "ID baru tidak valid (2-20 karakter: huruf/angka/-/_/.)."
    if lama == baru_norm:
        return True, "ID tidak berubah."
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        if not conn.execute("SELECT 1 FROM employees WHERE emp_id = ?", (lama,)).fetchone():
            return False, f"Karyawan {lama} tidak ada."
        if conn.execute("SELECT 1 FROM employees WHERE emp_id = ?", (baru_norm,)).fetchone():
            return False, f"ID {baru_norm} sudah dipakai karyawan lain."
        conn.execute("UPDATE employees SET emp_id = ?, updated_at = ? WHERE emp_id = ?",
                     (baru_norm, now_str(), lama))
        for tabel, kolom in _EMP_REF.items():
            for k in kolom:
                try:
                    conn.execute(f"UPDATE {tabel} SET {k} = ? WHERE {k} = ?", (baru_norm, lama))
                except Exception:  # noqa: BLE001 - tabel/kolom mungkin belum ada
                    pass
        conn.commit()
        rusak = conn.execute("PRAGMA foreign_key_check").fetchall()
        if rusak:
            conn.rollback()
            return False, "Rename dibatalkan: ada relasi data yang rusak."
        return True, f"ID {lama} diganti menjadi {baru_norm}."
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        return False, f"Gagal mengganti ID: {exc}"
    finally:
        conn.close()


def approve_registration(reg_id: int, admin_emp_id: str,
                         nama: Optional[str] = None,
                         emp_id: Optional[str] = None) -> Tuple[bool, str, Optional[str]]:
    """Setujui pendaftaran -> buat akun karyawan. emp_id manual bila diberikan."""
    init_registrations()
    ts = now_str()
    reg = get_registration(reg_id)
    if not reg or reg["status"] != "pending":
        return False, "Pendaftaran tidak ditemukan atau sudah diproses.", None

    with get_conn() as conn:
        sudah = conn.execute(
            "SELECT emp_id FROM employees WHERE telegram_id = ? AND is_active = 1",
            (reg["telegram_id"],),
        ).fetchone()
        if sudah:
            conn.execute(
                "UPDATE registrations SET status = 'approved', emp_id = ?, approved_by = ?, "
                "updated_at = ? WHERE id = ?",
                (sudah["emp_id"], admin_emp_id, ts, reg_id),
            )
            conn.commit()
            return True, f"Sudah punya akun: {sudah['emp_id']}.", sudah["emp_id"]

        if emp_id:
            manual = valid_emp_id(emp_id)
            if not manual:
                return False, "ID karyawan tidak valid (2-20 karakter: huruf/angka/-/_/.).", None
            if conn.execute("SELECT 1 FROM employees WHERE emp_id = ?", (manual,)).fetchone():
                return False, f"ID {manual} sudah dipakai karyawan lain.", None
            emp_id = manual
        else:
            emp_id = nomor_emp_berikut()
        nama_final = nama or reg["submitted_name"]
        conn.execute(
            """
            INSERT INTO employees (
                emp_id, full_name, telegram_id, role,
                salary_type, salary_schedule, base_salary,
                bonus_balance, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, 'karyawan', 'bulanan', '1', 0, 0, 1, ?, ?)
            """,
            (emp_id, nama_final, reg["telegram_id"], ts, ts),
        )
        conn.execute(
            "UPDATE registrations SET status = 'approved', emp_id = ?, approved_by = ?, "
            "updated_at = ? WHERE id = ?",
            (emp_id, admin_emp_id, ts, reg_id),
        )
        conn.commit()
    return True, f"Disetujui sebagai {emp_id} ({nama_final}).", emp_id


def reject_registration(reg_id: int, admin_emp_id: str) -> Tuple[bool, str]:
    init_registrations()
    reg = get_registration(reg_id)
    if not reg or reg["status"] != "pending":
        return False, "Pendaftaran tidak ditemukan atau sudah diproses."
    with get_conn() as conn:
        conn.execute(
            "UPDATE registrations SET status = 'rejected', approved_by = ?, updated_at = ? WHERE id = ?",
            (admin_emp_id, now_str(), reg_id),
        )
        conn.commit()
    return True, "Pendaftaran ditolak."


# =====================================================================
# GAJI: persetujuan karyawan (admin serahkan -> karyawan klik Terima)
# =====================================================================
PAYROLL_STATUS_DDL = [
    ("accept_status", "ALTER TABLE payrolls ADD COLUMN accept_status TEXT NOT NULL DEFAULT 'accepted'"),
    ("accepted_at", "ALTER TABLE payrolls ADD COLUMN accepted_at TEXT"),
    ("notified_at", "ALTER TABLE payrolls ADD COLUMN notified_at TEXT"),
    ("total_gaji_muka", "ALTER TABLE payrolls ADD COLUMN total_gaji_muka INTEGER NOT NULL DEFAULT 0"),
    ("bonus_ditahan", "ALTER TABLE payrolls ADD COLUMN bonus_ditahan INTEGER NOT NULL DEFAULT 0"),
]


def init_payroll_status() -> None:
    with get_conn() as conn:
        ada = {r["name"] for r in conn.execute("PRAGMA table_info(payrolls)").fetchall()}
        for kolom, ddl in PAYROLL_STATUS_DDL:
            if kolom not in ada:
                conn.execute(ddl)
        conn.commit()


def migrasi_periode_bayar_bulanan() -> None:
    """Migrasi SEKALI jalan: slip draft lama 2026-11 -> label bulan bayar baru.

    Hanya menyentuh slip draft milik karyawan bulanan berlabel 2026-11.
    Idempoten lewat penanda app_state `migrasi_periode_bayar_v1`.
    """
    try:
        if get_app_state("migrasi_periode_bayar_v1") == "1":
            return
    except Exception:  # noqa: BLE001 - jangan gagalkan startup karena penanda
        pass
    init_payroll_status()
    init_gaji_muka()
    diproses: List[Tuple[str, str]] = []
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            """SELECT p.* FROM payrolls p
               JOIN employees e ON e.emp_id = p.emp_id
               WHERE p.accept_status = 'draft' AND p.period_label = '2026-11'
                 AND e.salary_type = 'bulanan'
               ORDER BY p.id""").fetchall()]
        for row in rows:
            emp_row = conn.execute(
                "SELECT * FROM employees WHERE emp_id = ?",
                (row["emp_id"],)).fetchone()
            if not emp_row:
                continue
            emp = dict(emp_row)
            per = periode_gaji(emp)
            label = str(per.get("label") or "")
            if not label or label == row["period_label"]:
                continue
            mulai, selesai = rentang_kerja(per)
            gaji = int(emp.get("base_salary") or 0)
            bonus = bonus_rentang(row["emp_id"], mulai, selesai)
            lembur = lembur_rentang(row["emp_id"], mulai, selesai)
            sisa_kasbon = _kasbon_total(conn, row["emp_id"])
            kasbon = min(gaji, sisa_kasbon) if gaji > 0 else 0
            uang_muka = _total_gaji_muka_conn(conn, row["emp_id"], label)
            bersih = gaji + bonus + lembur - kasbon - uang_muka
            conn.execute(
                """UPDATE payrolls SET period_label = ?, base_salary = ?,
                   total_bonus = ?, total_lembur = ?, lembur_belum = ?,
                   total_kasbon = ?, kasbon_potong = ?, total_gaji_muka = ?,
                   net_salary = ?, bonus_ditahan = 0 WHERE id = ?""",
                (label, gaji, bonus, lembur, lembur, kasbon, str(kasbon),
                 uang_muka, bersih, row["id"]))
            diproses.append((row["emp_id"], label))
            print(f"[migrasi-periode] slip #{row['id']} {row['emp_id']} "
                  f"{row['period_label']} -> {label}", flush=True)
        # Bila ada (emp_id,label) ganda, tandai slip lama (id kecil) dibatalkan.
        for emp_id, label in sorted(set(diproses)):
            ids = [int(r["id"]) for r in conn.execute(
                "SELECT id FROM payrolls WHERE emp_id = ? AND period_label = ? "
                "ORDER BY id", (emp_id, label)).fetchall()]
            if len(ids) <= 1:
                continue
            for pid in ids[:-1]:
                lama = conn.execute(
                    "SELECT accept_status FROM payrolls WHERE id = ?",
                    (pid,)).fetchone()
                if lama and lama["accept_status"] == "draft":
                    conn.execute(
                        "UPDATE payrolls SET accept_status = 'dibatalkan' WHERE id = ?",
                        (pid,))
                    print(f"[migrasi-periode] slip #{pid} ({emp_id} {label}) "
                          "duplikat -> dibatalkan", flush=True)
        conn.execute(
            """INSERT INTO app_state (kunci, nilai, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(kunci) DO UPDATE SET nilai = excluded.nilai,
                                              updated_at = excluded.updated_at""",
            ("migrasi_periode_bayar_v1", "1", now_str()))
        conn.commit()


# =====================================================================
# PERIODE GAJI (bulanan per tanggal / mingguan per hari, beda tiap karyawan)
# =====================================================================
_HARI_KE_NAMA = {0: "senin", 1: "selasa", 2: "rabu", 3: "kamis",
                 4: "jumat", 5: "sabtu", 6: "minggu"}


def _jadwal_hari(emp: Dict[str, Any]) -> int:
    """Index hari (0=Senin..6=Minggu) untuk jadwal mingguan karyawan."""
    jadwal = str(emp.get("salary_schedule") or "").strip().lower().replace("'", "")
    peta = {"senin": 0, "selasa": 1, "rabu": 2, "kamis": 3,
            "jumat": 4, "jum at": 4, "sabtu": 5, "minggu": 6}
    return peta.get(jadwal, 4)  # default Jumat


def periode_gaji(emp: Dict[str, Any], sekarang=None) -> Dict[str, Any]:
    """Hitung periode gaji karyawan berdasarkan jadwalnya.

    Return dict: label, mulai, selesai, jatuh_tempo, sudah_waktunya, sudah_lewat.
    Bulanan tgl 6 -> label = BULAN BAYAR (6 Des = 2026-12), rentang kerja
    7 Nov..6 Des. Mingguan Jumat -> siklus Sabtu..Jumat (label dari Jumat).
    """
    from datetime import date as _date, timedelta as _td
    now = sekarang or now_wib()
    tgl = now.date() if hasattr(now, "date") else now
    tipe = str(emp.get("salary_type") or "bulanan").strip().lower()

    if tipe == "harian":
        iso = tgl.strftime("%Y-%m-%d")
        return {
            "label": iso, "tipe": "harian",
            "mulai": iso,
            "selesai": iso,
            "jatuh_tempo": iso,
            "sudah_waktunya": True,
            "sudah_lewat": False,
            "hari_lebih_awal": 0,
            "keterangan": (f"Harian ({tgl.strftime('%d/%m')})"),
        }

    if tipe == "mingguan":
        # Siklus Sabtu..Jumat: mulai sehari setelah hari gajian, selesai pada
        # hari gajian berikutnya (sekaligus jatuh tempo).
        hari_gaji = _jadwal_hari(emp)
        selisih = (hari_gaji - tgl.weekday()) % 7
        selesai = tgl + _td(days=selisih)
        mulai = selesai - _td(days=6)
        iso = selesai.isocalendar()
        label = f"{iso[0]}-W{iso[1]:02d}"
        return {
            "label": label, "tipe": "mingguan",
            "mulai": mulai.strftime("%Y-%m-%d"),
            "selesai": selesai.strftime("%Y-%m-%d"),
            "jatuh_tempo": selesai.strftime("%Y-%m-%d"),
            "sudah_waktunya": tgl >= selesai,
            "sudah_lewat": tgl > selesai,
            "hari_lebih_awal": (selesai - tgl).days,
            "keterangan": (f"Mingguan tiap {_HARI_KE_NAMA[hari_gaji].capitalize()} "
                           f"({mulai.strftime('%d/%m')}–{selesai.strftime('%d/%m')})"),
        }

    # Bulanan: schedule = tanggal gajian (1..31). Label = BULAN BAYAR.
    try:
        tgl_gaji = int(str(emp.get("salary_schedule") or "1").strip())
    except (TypeError, ValueError):
        tgl_gaji = 1
    tgl_gaji = min(max(tgl_gaji, 1), 31)
    import calendar

    def _tempo(tahun_: int, bulan_: int) -> _date:
        hari_maks = calendar.monthrange(tahun_, bulan_)[1]
        return _date(tahun_, bulan_, min(tgl_gaji, hari_maks))

    tahun, bulan = tgl.year, tgl.month
    # Bulan bayar = bulan berjalan bila jatuh tempo bulan ini belum lewat,
    # selain itu bulan berikutnya. (6 Des -> Desember; 7 Des -> Januari.)
    if tgl > _tempo(tahun, bulan):
        bulan += 1
        if bulan == 13:
            bulan, tahun = 1, tahun + 1
    tempo = _tempo(tahun, bulan)
    # Rentang kerja = (tanggal gaji bulan sebelumnya + 1 hari) s/d jatuh tempo.
    if bulan == 1:
        tahun_lalu, bulan_lalu = tahun - 1, 12
    else:
        tahun_lalu, bulan_lalu = tahun, bulan - 1
    mulai = _tempo(tahun_lalu, bulan_lalu) + _td(days=1)
    label = f"{tahun}-{bulan:02d}"
    return {
        "label": label, "bulan_bayar": label, "tipe": "bulanan",
        "mulai": mulai.strftime("%Y-%m-%d"),
        "selesai": tempo.strftime("%Y-%m-%d"),
        "jatuh_tempo": tempo.strftime("%Y-%m-%d"),
        "sudah_waktunya": tgl >= tempo,
        "sudah_lewat": tgl > tempo,
        "hari_lebih_awal": (tempo - tgl).days,
        "keterangan": (f"Bulanan tgl {tgl_gaji} · bayar "
                       f"{tempo.strftime('%d-%m-%Y')}"),
    }


def _periode_bulanan_untuk(emp: Dict[str, Any], tahun: int, bulan: int,
                           tgl: date) -> Dict[str, Any]:
    """Bentuk periode bulanan untuk tahun/bulan tertentu (sama seperti periode_gaji)."""
    try:
        tgl_gaji = int(str(emp.get("salary_schedule") or "1").strip())
    except (TypeError, ValueError):
        tgl_gaji = 1
    tgl_gaji = min(max(tgl_gaji, 1), 31)
    if bulan == 12:
        hari_maks = 31
    else:
        hari_maks = (date(tahun, bulan + 1, 1) - timedelta(days=1)).day
    tempo_hari = min(tgl_gaji, hari_maks)
    tempo = date(tahun, bulan, tempo_hari)
    return {
        "label": f"{tahun}-{bulan:02d}", "tipe": "bulanan",
        "mulai": f"{tahun}-{bulan:02d}-01",
        "selesai": f"{tahun}-{bulan:02d}-{hari_maks:02d}",
        "jatuh_tempo": tempo.strftime("%Y-%m-%d"),
        "sudah_waktunya": tgl >= tempo,
        "hari_lebih_awal": (tempo - tgl).days,
        "keterangan": f"Bulanan tgl {tgl_gaji}",
    }


def _periode_mingguan_untuk(emp: Dict[str, Any], mulai: date,
                            tgl: date) -> Dict[str, Any]:
    """Bentuk periode mingguan mulai tanggal tertentu (sama seperti periode_gaji)."""
    hari_gaji = _jadwal_hari(emp)
    selesai = mulai + timedelta(days=6)
    iso = mulai.isocalendar()
    return {
        "label": f"{iso[0]}-W{iso[1]:02d}", "tipe": "mingguan",
        "mulai": mulai.strftime("%Y-%m-%d"),
        "selesai": selesai.strftime("%Y-%m-%d"),
        "jatuh_tempo": mulai.strftime("%Y-%m-%d"),
        "sudah_waktunya": tgl >= mulai,
        "keterangan": (f"Mingguan tiap {_HARI_KE_NAMA[hari_gaji].capitalize()} "
                       f"({mulai.strftime('%d/%m')}–{selesai.strftime('%d/%m')})"),
    }


def jendela_serah(per: Dict[str, Any]) -> Dict[str, Any]:
    """Jendela penyerahan gaji: boleh bila <= 5 hari sebelum jatuh tempo."""
    tempo = datetime.strptime(str(per["jatuh_tempo"])[:10], "%Y-%m-%d").date()
    if per.get("hari_lebih_awal") is None:
        hari = (tempo - now_wib().date()).days
    else:
        hari = int(per["hari_lebih_awal"])
    buka = tempo - timedelta(days=5)
    return {
        "boleh": hari <= 5,
        "hari": hari,
        "buka_pada": buka.strftime("%Y-%m-%d"),
    }


def periode_serah_awal(emp: Dict[str, Any], sekarang=None) -> Dict[str, Any]:
    """Periode yang dibayar bila gaji diserahkan lebih awal.

    Memakai periode_gaji() untuk semua tipe (tidak menggeser manual).
    Ditambah hari_lebih_awal, boleh_bonus (<= 5 hari), dan jendela_serah.
    """
    now = sekarang or now_wib()
    tgl = now.date() if hasattr(now, "date") else now
    per = dict(periode_gaji(emp, sekarang))
    tempo = datetime.strptime(per["jatuh_tempo"], "%Y-%m-%d").date()
    per["hari_lebih_awal"] = (tempo - tgl).days
    per["boleh_bonus"] = per["hari_lebih_awal"] <= 5
    per["jendela_serah"] = jendela_serah(per)
    return per


def rentang_kerja(per: Dict[str, Any]) -> Tuple[str, str]:
    """Rentang kerja (mulai, selesai) dari periode yang sudah dihitung."""
    return (str(per.get("mulai") or ""), str(per.get("selesai") or ""))


def periode_untuk_label(emp: Dict[str, Any], period_label: str) -> Dict[str, Any]:
    """Bentuk kembali periode (mulai/selesai/jatuh_tempo) dari label tersimpan.

    Dipakai untuk slip periode lama (tunggakan) agar rentang kerjanya tetap
    diturunkan dari jadwal karyawan, bukan dari tanggal pembayaran.
    """
    label = str(period_label or "").strip()
    if not label:
        return {}
    tipe = str(emp.get("salary_type") or "bulanan").strip().lower()

    if tipe == "harian":
        try:
            tgl = date.fromisoformat(label)
        except ValueError:
            return {}
        iso = tgl.strftime("%Y-%m-%d")
        return {"label": iso, "tipe": "harian", "mulai": iso, "selesai": iso,
                "jatuh_tempo": iso}

    if tipe == "mingguan":
        m = re.match(r"^(\d{4})-W(\d{1,2})$", label)
        if not m:
            return {}
        tahun, minggu = int(m.group(1)), int(m.group(2))
        hari_gaji = _jadwal_hari(emp)
        try:
            selesai = date.fromisocalendar(tahun, minggu, hari_gaji + 1)
        except ValueError:
            return {}
        mulai = selesai - timedelta(days=6)
        return {
            "label": label, "tipe": "mingguan",
            "mulai": mulai.strftime("%Y-%m-%d"),
            "selesai": selesai.strftime("%Y-%m-%d"),
            "jatuh_tempo": selesai.strftime("%Y-%m-%d"),
        }

    # Bulanan: label = bulan bayar; tempo = tanggal gajian di bulan itu,
    # rentang kerja = sehari setelah tempo bulan sebelumnya s/d tempo bulan ini.
    m = re.match(r"^(\d{4})-(\d{1,2})$", label)
    if not m:
        return {}
    import calendar
    tahun, bulan = int(m.group(1)), int(m.group(2))
    if bulan < 1 or bulan > 12:
        return {}
    try:
        tgl_gaji = int(str(emp.get("salary_schedule") or "1").strip())
    except (TypeError, ValueError):
        tgl_gaji = 1
    tgl_gaji = min(max(tgl_gaji, 1), 31)

    def _tempo(tahun_: int, bulan_: int) -> date:
        hari_maks = calendar.monthrange(tahun_, bulan_)[1]
        return date(tahun_, bulan_, min(tgl_gaji, hari_maks))

    tempo = _tempo(tahun, bulan)
    if bulan == 1:
        tahun_lalu, bulan_lalu = tahun - 1, 12
    else:
        tahun_lalu, bulan_lalu = tahun, bulan - 1
    mulai = _tempo(tahun_lalu, bulan_lalu) + timedelta(days=1)
    return {
        "label": label, "tipe": "bulanan",
        "mulai": mulai.strftime("%Y-%m-%d"),
        "selesai": tempo.strftime("%Y-%m-%d"),
        "jatuh_tempo": tempo.strftime("%Y-%m-%d"),
    }


def bonus_rentang(emp_id: str, mulai: str, selesai: str) -> int:
    """Total bonus OnTime/GerCep yang belum masuk slip pada rentang tanggal."""
    if not mulai or not selesai:
        return 0
    with get_conn() as conn:
        row = conn.execute(
            """SELECT COALESCE(SUM(amount),0) AS t FROM bonus_ledger
               WHERE emp_id = ? AND entry_type IN ('early_arrival','first_arrival')
                 AND payroll_id IS NULL AND amount > 0
                 AND date(ref_date) BETWEEN ? AND ?""",
            (emp_id, mulai, selesai)).fetchone()
    return int(row["t"] or 0)


def lembur_rentang(emp_id: str, mulai: str, selesai: str) -> int:
    """Total saldo lembur yang belum dibayar pada rentang tanggal."""
    if not mulai or not selesai:
        return 0
    init_lembur()
    with get_conn() as conn:
        row = conn.execute(
            """SELECT COALESCE(SUM(nominal),0) AS t FROM lembur
               WHERE emp_id = ? AND status = 'AKTIF' AND dibayar = 'SALDO'
                 AND date(lembur_date) BETWEEN ? AND ?""",
            (emp_id, mulai, selesai)).fetchone()
    return int(row["t"] or 0)


def catat_potongan_kasbon_sebagian(emp_id: str, nominal: int,
                                   admin_emp_id: str = "") -> Tuple[bool, str]:
    """Admin memilih potong kasbon SEBAGIAN saat cetak slip.

    Sisa hutang disimpan (kasbon tetap 'approved' dengan amount diperkecil),
    sehingga gajian berikutnya otomatis memotong sisanya. Bila nominal >= total
    kasbon, semua kasbon dilunasi (sama seperti potong full).
    """
    init_kasbon_cicilan()
    try:
        nominal = int(nominal)
    except (TypeError, ValueError):
        return False, "Nominal tidak valid."
    if nominal <= 0:
        return False, "Nominal harus lebih dari 0."
    ts = now_str()
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM cash_advances WHERE emp_id = ? AND status = 'approved' "
            "ORDER BY approved_at, id", (emp_id,)).fetchall()]
        total = sum(int(r["amount"] or 0) for r in rows)
        if total <= 0:
            return False, "Tidak ada kasbon aktif."
        if nominal > total:
            return False, f"Nominal melebihi total kasbon ({fmt_rupiah(total).lstrip('+')})."
        # PENTING: amount TIDAK diubah di sini. Keputusan potong disimpan ke payroll
        # saat siapkan_gaji, lalu amount baru dikecilkan saat gaji DITERIMA.
        # Kalau diubah sekarang, layar Bayar Gaji akan memotong sisanya lagi (dobel).
        sisa_potong = nominal
        for r in rows:
            if sisa_potong <= 0:
                break
            sisa_potong -= min(sisa_potong, int(r["amount"]))
        conn.execute(
            """INSERT INTO admin_audit (ts, admin_emp_id, action, target_emp_id, reason, detail)
               VALUES (?, ?, 'kasbon_potong_sebagian', ?, ?, ?)""",
            (ts, admin_emp_id or "", emp_id, "potong sebagian saat slip",
             f"dipotong {nominal} dari total {total}"))
        conn.commit()
    sisa_total = total - nominal
    if sisa_total > 0:
        return True, (f"Kasbon dipotong <b>{fmt_rupiah(nominal).lstrip('+')}</b>. "
                      f"Sisa hutang <b>{fmt_rupiah(sisa_total).lstrip('+')}</b> "
                      "dipotong pada gajian berikutnya.")
    return True, f"Kasbon <b>{fmt_rupiah(nominal).lstrip('+')}</b> dilunasi penuh."


def simpan_keputusan_slip(emp_id: str, potongan: int) -> None:
    """Simpan potongan kasbon yang dipilih admin saat mencetak slip.

    Dipakai siapkan_gaji agar Bayar Gaji memakai angka yang SAMA dengan slip,
    bukan menghitung ulang dari amount kasbon.
    """
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO app_state (kunci, nilai, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(kunci) DO UPDATE SET nilai = excluded.nilai,
                                              updated_at = excluded.updated_at""",
            (f"slip_kasbon:{emp_id}", str(int(potongan)), now_str()))
        conn.commit()


def ambil_keputusan_slip(emp_id: str) -> Optional[int]:
    """Ambil potongan kasbon dari slip terakhir. None = tidak ada keputusan."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT nilai FROM app_state WHERE kunci = ?",
            (f"slip_kasbon:{emp_id}",)).fetchone()
    if not row:
        return None
    try:
        return int(row["nilai"])
    except (TypeError, ValueError):
        return None


def hapus_keputusan_slip(emp_id: str, conn=None) -> None:
    """Hapus keputusan slip. Terima conn supaya aman dipanggil saat transaksi aktif."""
    if conn is not None:
        conn.execute("DELETE FROM app_state WHERE kunci = ?", (f"slip_kasbon:{emp_id}",))
        return
    with get_conn() as c:
        c.execute("DELETE FROM app_state WHERE kunci = ?", (f"slip_kasbon:{emp_id}",))
        c.commit()


def siapkan_gaji(emp_id: str, period_label: str, admin_emp_id: str,
                print_format: str = "pdf") -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Admin menyerahkan gaji: hitung nominal, bonus BELUM direset (menunggu persetujuan)."""
    init_payroll_status()
    ts = now_str()
    today = now_wib().strftime("%Y-%m-%d")
    with get_conn() as conn:
        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ?", (emp_id,)).fetchone()
        if not emp:
            return False, "Karyawan tidak ditemukan.", None

        ada = conn.execute(
            "SELECT id FROM payrolls WHERE emp_id = ? AND accept_status = 'pending'", (emp_id,)
        ).fetchone()
        if ada:
            return False, "Sudah ada gaji yang menunggu persetujuan karyawan.", None

        # Potongan kasbon: pakai keputusan admin saat cetak slip bila ada,
        # supaya Bayar Gaji SAMA dengan angka di slip. Bila belum ada slip,
        # pakai seluruh kasbon aktif (perilaku default).
        kasbon_total = int(conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t FROM cash_advances "
            "WHERE emp_id = ? AND status = 'approved'", (emp_id,)).fetchone()["t"] or 0)
        slip = ambil_keputusan_slip(emp_id)
        potongan = kasbon_total if slip is None else min(int(slip), kasbon_total)
        rincian_kasbon = []

        gaji = int(emp["base_salary"])
        bonus = int(emp["bonus_balance"])
        lembur_saldo = hitung_lembur_untuk_gaji(emp_id)
        bersih = gaji + bonus + lembur_saldo - potongan

        cur = conn.execute(
            """
            INSERT INTO payrolls (
                emp_id, period_label, salary_type, base_salary,
                total_bonus, total_kasbon, total_lembur, lembur_belum,
                net_salary, print_format, paid_by, paid_at, accept_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (emp_id, period_label, emp["salary_type"], gaji, bonus, potongan,
             lembur_saldo, lembur_saldo, bersih, print_format, admin_emp_id, ts),
        )
        conn.commit()
        return True, "Gaji diserahkan, menunggu persetujuan karyawan.", {
            "payroll_id": cur.lastrowid,
            "emp_id": emp_id,
            "full_name": emp["full_name"],
            "telegram_id": emp["telegram_id"],
            "period_label": period_label,
            "base_salary": gaji,
            "total_bonus": bonus,
            "total_kasbon": potongan,
            "total_lembur": lembur_saldo,
            "net_salary": bersih,
            "rincian_kasbon": rincian_kasbon,
        }


# =====================================================================
# SLIP GAJI: DRAFT -> MENUNGGU (pending) -> LUNAS (accepted) | BATAL -> DRAFT
# =====================================================================

def slip_aktif(emp_id: str, periode: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Slip yang belum LUNAS untuk periode tertentu (draft/pending)."""
    init_payroll_status()
    with get_conn() as conn:
        if periode:
            row = conn.execute(
                "SELECT * FROM payrolls WHERE emp_id = ? AND period_label = ? "
                "AND accept_status IN ('draft','pending') ORDER BY id DESC LIMIT 1",
                (emp_id, periode)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM payrolls WHERE emp_id = ? "
                "AND accept_status IN ('draft','pending') ORDER BY id DESC LIMIT 1",
                (emp_id,)).fetchone()
        return dict(row) if row else None


def slip_tunggakan(emp_id: str, periode_kini: str) -> List[Dict[str, Any]]:
    """Slip DRAFT/pending periode LAMA (tunggakan) milik satu karyawan.

    Periode yang sudah berganti tetap harus bisa diserahkan; tanpa fungsi ini
    slip lama tidak muncul di daftar karena daftar memakai periode berjalan.
    """
    init_payroll_status()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM payrolls WHERE emp_id = ? AND period_label <> ? "
            "AND accept_status IN ('draft','pending') ORDER BY id DESC",
            (emp_id, periode_kini)).fetchall()
        return [dict(r) for r in rows]


def slip_lunas(emp_id: str, periode: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM payrolls WHERE emp_id = ? AND period_label = ? "
            "AND accept_status = 'accepted' ORDER BY id DESC LIMIT 1",
            (emp_id, periode)).fetchone()
        return dict(row) if row else None


def _kasbon_total(conn, emp_id: str) -> int:
    return int(conn.execute(
        "SELECT COALESCE(SUM(amount),0) AS t FROM cash_advances "
        "WHERE emp_id = ? AND status = 'approved'", (emp_id,)).fetchone()["t"] or 0)


def buat_atau_ambil_slip(emp_id: str, admin_emp_id: str = "") -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Buka slip periode karyawan. Reuse slip DRAFT/pending bila sudah ada.

    Potongan default = min(gaji_pokok, sisa kasbon). Kasbon BELUM dipotong.
    Uang muka gaji periode ini ikut dikurangkan dari net.
    """
    init_payroll_status()
    init_gaji_muka()
    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, "Karyawan tidak ditemukan.", None
    per = periode_gaji(emp)
    ada = slip_aktif(emp_id, per["label"])
    if ada:
        return True, "Slip sudah ada.", ada
    if slip_lunas(emp_id, per["label"]):
        return False, f"Periode {per['label']} sudah LUNAS. Tidak bisa buat slip baru.", None

    with get_conn() as conn:
        gaji = int(emp["base_salary"] or 0)
        mulai, selesai = rentang_kerja(per)
        bonus = bonus_rentang(emp_id, mulai, selesai)
        lembur = lembur_rentang(emp_id, mulai, selesai)
        kasbon = _kasbon_total(conn, emp_id)
        potongan = min(gaji, kasbon) if gaji > 0 else 0
        uang_muka = _total_gaji_muka_conn(conn, emp_id, per["label"])
        bersih = gaji + bonus + lembur - potongan - uang_muka
        cur = conn.execute(
            """INSERT INTO payrolls
               (emp_id, period_label, salary_type, base_salary, total_bonus,
                total_kasbon, net_salary, print_format, paid_by, paid_at,
                accept_status, total_lembur, lembur_belum, kasbon_potong,
                total_gaji_muka, bonus_ditahan)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'pdf', ?, ?, 'draft', ?, ?, ?, ?, 0)""",
            (emp_id, per["label"], emp["salary_type"], gaji, bonus, potongan, bersih,
             admin_emp_id, now_str(), lembur, lembur, str(potongan), uang_muka),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM payrolls WHERE id = ?", (cur.lastrowid,)).fetchone()
        return True, "Slip dibuat (DRAFT).", dict(row)


def pastikan_slip(emp_id: str, admin_emp_id: str = "",
                  periode: Optional[Dict[str, Any]] = None
                  ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Buat/lookup slip untuk periode tertentu (termasuk penyerahan lebih awal)."""
    init_payroll_status()
    init_gaji_muka()
    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, "Karyawan tidak ditemukan.", None
    per = dict(periode) if periode else periode_gaji(emp)
    label = str(per.get("label") or "")
    with get_conn() as conn:
        ada = conn.execute(
            "SELECT * FROM payrolls WHERE emp_id = ? AND period_label = ? "
            "AND accept_status IN ('draft','pending','accepted') "
            "ORDER BY id DESC LIMIT 1", (emp_id, label)).fetchone()
        if ada:
            pesan = {
                "draft": f"Slip periode {label} sudah ada (DRAFT).",
                "pending": f"Slip periode {label} sudah diserahkan (menunggu konfirmasi).",
                "accepted": f"Slip periode {label} sudah LUNAS.",
            }.get(ada["accept_status"], f"Slip periode {label} sudah ada.")
            return True, pesan, dict(ada)
        gaji = int(emp.get("base_salary") or 0)
        mulai, selesai = rentang_kerja(per)
        bonus = bonus_rentang(emp_id, mulai, selesai)
        lembur = lembur_rentang(emp_id, mulai, selesai)
        kasbon = _kasbon_total(conn, emp_id)
        potongan = min(gaji, kasbon) if gaji > 0 else 0
        uang_muka = _total_gaji_muka_conn(conn, emp_id, label)
        bersih = gaji + bonus + lembur - potongan - uang_muka
        cur = conn.execute(
            """INSERT INTO payrolls
               (emp_id, period_label, salary_type, base_salary, total_bonus,
                total_kasbon, net_salary, print_format, paid_by, paid_at,
                accept_status, total_lembur, lembur_belum, kasbon_potong,
                total_gaji_muka, bonus_ditahan)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'pdf', ?, ?, 'draft', ?, ?, ?, ?, 0)""",
            (emp_id, label, emp["salary_type"], gaji, bonus, potongan, bersih,
             admin_emp_id, now_str(), lembur, lembur, str(potongan),
             uang_muka),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM payrolls WHERE id = ?", (cur.lastrowid,)).fetchone()
        return True, "Slip dibuat (DRAFT).", dict(row)


def ubah_potongan_slip(payroll_id: int, potongan: int) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Ubah potongan kasbon pada slip DRAFT. Kasbon tetap belum dipotong."""
    init_payroll_status()
    init_gaji_muka()
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (payroll_id,)).fetchone()
        if not p:
            return False, "Slip tidak ditemukan.", None
        if p["accept_status"] != "draft":
            return False, "Slip sudah diserahkan. Batalkan serahan dulu untuk mengubah.", None
        gaji = int(p["base_salary"] or 0)
        sisa = _kasbon_total(conn, p["emp_id"])
        try:
            potongan = int(potongan)
        except (TypeError, ValueError):
            return False, "Nominal tidak valid.", None
        if potongan < 0:
            return False, "Potongan tidak boleh negatif.", None
        maks = min(gaji, sisa) if gaji > 0 else 0
        if potongan > maks:
            return False, (f"Potongan melebihi batas. Maksimal {fmt_rupiah(maks).lstrip('+')} "
                           f"(gaji pokok / sisa kasbon)."), None
        bonus = int(p["total_bonus"] or 0)
        lembur = int(p["total_lembur"] or 0) if "total_lembur" in p.keys() else 0
        uang_muka = (int(p["total_gaji_muka"] or 0)
                     if "total_gaji_muka" in p.keys()
                     else _total_gaji_muka_conn(conn, p["emp_id"], p["period_label"]))
        bersih = gaji + bonus + lembur - potongan - uang_muka
        conn.execute(
            "UPDATE payrolls SET total_kasbon = ?, kasbon_potong = ?, "
            "total_gaji_muka = ?, net_salary = ? WHERE id = ?",
            (potongan, str(potongan), uang_muka, bersih, payroll_id))
        conn.commit()
        row = conn.execute("SELECT * FROM payrolls WHERE id = ?", (payroll_id,)).fetchone()
        return True, "Potongan diperbarui.", dict(row)


def serahkan_gaji(payroll_id: int) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """DRAFT -> pending (MENUNGGU). Kasbon belum dipotong."""
    init_payroll_status()
    init_gaji_muka()
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (payroll_id,)).fetchone()
        if not p:
            return False, "Slip tidak ditemukan.", None
        if p["accept_status"] == "pending":
            return False, "Gaji ini sudah diserahkan, menunggu konfirmasi karyawan.", None
        if p["accept_status"] == "accepted":
            return False, "Gaji ini sudah LUNAS.", None
        if p["accept_status"] != "draft":
            return False, "Status slip tidak valid.", None
        # Bekukan angka: bonus/lembur dihitung ulang agar sama dengan hari penyerahan.
        # Bila bonus_ditahan=1, bonus & lembur sengaja TIDAK ditambahkan.
        emp = get_employee_by_id(p["emp_id"]) or {}
        ditahan = int(p["bonus_ditahan"] or 0) if "bonus_ditahan" in p.keys() else 0
        if ditahan:
            bonus = int(p["total_bonus"] or 0)
            lembur = int(p["total_lembur"] or 0) if "total_lembur" in p.keys() else 0
        else:
            per_sekarang = periode_gaji(emp) if emp else {}
            if per_sekarang.get("label") == p["period_label"]:
                mulai, selesai = rentang_kerja(per_sekarang)
                bonus = bonus_rentang(p["emp_id"], mulai, selesai)
                lembur = lembur_rentang(p["emp_id"], mulai, selesai)
            else:
                # Periode lama (tunggakan): hitung dari rentang kerja periode
                # slip itu sendiri; fallback ke angka beku bila gagal.
                per_lama = periode_untuk_label(emp, p["period_label"])
                mulai, selesai = rentang_kerja(per_lama) if per_lama else ("", "")
                if per_lama and mulai and selesai:
                    bonus = bonus_rentang(p["emp_id"], mulai, selesai)
                    lembur = lembur_rentang(p["emp_id"], mulai, selesai)
                else:
                    bonus = int(p["total_bonus"] or 0)
                    lembur = (int(p["total_lembur"] or 0)
                              if "total_lembur" in p.keys() else 0)
        potongan = int(p["total_kasbon"] or 0)
        sisa = _kasbon_total(conn, p["emp_id"])
        if potongan > sisa:
            potongan = sisa  # kasbon berkurang setelah slip dibuat
        gaji = int(p["base_salary"] or 0)
        uang_muka = _total_gaji_muka_conn(conn, p["emp_id"], p["period_label"])
        bersih = gaji + bonus + lembur - potongan - uang_muka
        conn.execute(
            """UPDATE payrolls SET accept_status = 'pending', total_bonus = ?,
               total_lembur = ?, lembur_belum = ?, total_kasbon = ?, kasbon_potong = ?,
               total_gaji_muka = ?, net_salary = ?, notified_at = ? WHERE id = ?""",
            (bonus, lembur, lembur, potongan, str(potongan), uang_muka,
             bersih, now_str(), payroll_id))
        conn.commit()
        row = conn.execute("SELECT * FROM payrolls WHERE id = ?", (payroll_id,)).fetchone()
        return True, "Gaji diserahkan, menunggu konfirmasi karyawan.", dict(row)


def batalkan_serah(payroll_id: int) -> Tuple[bool, str]:
    """pending (MENUNGGU) -> draft. Kembali bisa diedit."""
    init_payroll_status()
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (payroll_id,)).fetchone()
        if not p:
            return False, "Slip tidak ditemukan."
        if p["accept_status"] == "draft":
            return False, "Slip ini memang masih DRAFT."
        if p["accept_status"] == "accepted":
            return False, "Gaji sudah LUNAS, tidak bisa dibatalkan."
        if p["accept_status"] != "pending":
            return False, "Status slip tidak valid."
        conn.execute(
            "UPDATE payrolls SET accept_status = 'draft', notified_at = NULL WHERE id = ?",
            (payroll_id,))
        conn.commit()
        return True, "Serahan dibatalkan. Slip kembali DRAFT."


def gaji_menunggu(emp_id: str) -> Optional[Dict[str, Any]]:
    init_payroll_status()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM payrolls WHERE emp_id = ? AND accept_status = 'pending' ORDER BY id DESC LIMIT 1",
            (emp_id,),
        ).fetchone()
        return dict(row) if row else None


def daftar_gaji_menunggu() -> List[Dict[str, Any]]:
    init_payroll_status()
    with get_conn() as conn:
        return [
            dict(r) for r in conn.execute(
                """
                SELECT p.*, e.full_name FROM payrolls p
                JOIN employees e ON e.emp_id = p.emp_id
                WHERE p.accept_status = 'pending' ORDER BY p.id DESC
                """
            ).fetchall()
        ]


def rincian_bonus_berjalan(emp_id: str) -> Dict[str, int]:
    """Rincian bonus berjalan (OnTime vs GerCep) pada periode kerja sekarang.

    Dipakai amplop ESTIMASI: bukan pembayaran, jadi cukup saldo berjalan.
    """
    hasil = {"ontime": 0, "gercep": 0, "total": 0}
    emp = get_employee_by_id(emp_id) or {}
    per = periode_gaji(emp) if emp else {}
    mulai, selesai = rentang_kerja(per) if per else ("", "")
    with get_conn() as conn:
        if mulai and selesai:
            for j, isi in (("ontime", "early_arrival"), ("gercep", "first_arrival")):
                hasil[j] = int(conn.execute(
                    "SELECT COALESCE(SUM(amount),0) AS t FROM bonus_ledger "
                    "WHERE emp_id=? AND entry_type=? AND payroll_id IS NULL "
                    "AND amount>0 AND date(ref_date) BETWEEN ? AND ?",
                    (emp_id, isi, mulai, selesai)).fetchone()["t"] or 0)
        else:
            reset = conn.execute(
                "SELECT COALESCE(MAX(id),0) AS i FROM bonus_ledger "
                "WHERE emp_id = ? AND entry_type = 'payroll_reset'", (emp_id,)).fetchone()["i"]
            for j, isi in (("ontime", "early_arrival"), ("gercep", "first_arrival")):
                hasil[j] = int(conn.execute(
                    "SELECT COALESCE(SUM(amount),0) AS t FROM bonus_ledger "
                    "WHERE emp_id=? AND entry_type=? AND amount>0 AND id>?",
                    (emp_id, isi, reset)).fetchone()["t"] or 0)
    hasil["total"] = hasil["ontime"] + hasil["gercep"]
    return hasil


def rincian_bonus_slip(payroll: Dict[str, Any],
                       mulai: Optional[str] = None,
                       selesai: Optional[str] = None) -> Dict[str, int]:
    """Rincian bonus ONTIME vs GERPEC untuk satu slip.

    Slip lunas  -> dibaca dari catatan reset yang dibekukan saat gajian
                   (mis. "[ontime=10000;gercep=4000]") — angka tetap akurat.
    Slip draft  -> dihitung dari ledger yang belum masuk slip mana pun.
    Bila mulai/selesai diberikan, rincian draft mengikuti rentang slip.
    Nilai yang tidak diketahui diisi 0; total selalu sama dengan total_bonus.
    """
    import re as _re
    total = int(payroll.get("total_bonus") or 0)
    hasil = {"ontime": 0, "gercep": 0, "total": total}
    pid = payroll.get("id")
    with get_conn() as conn:
        reset = conn.execute(
            "SELECT notes FROM bonus_ledger WHERE payroll_id = ? AND entry_type='payroll_reset'",
            (pid,)).fetchone()
        if reset and reset["notes"]:
            m_on = _re.search(r"ontime=(\d+)", reset["notes"] or "")
            m_gc = _re.search(r"gercep=(\d+)", reset["notes"] or "")
            if m_on or m_gc:
                hasil["ontime"] = int(m_on.group(1)) if m_on else 0
                hasil["gercep"] = int(m_gc.group(1)) if m_gc else 0
                sisa = total - hasil["ontime"] - hasil["gercep"]
                if sisa > 0:            # bonus manual/lain-lain
                    hasil["ontime"] += sisa
                return hasil
        if mulai and selesai:
            # draft dengan rentang periode: ikuti tanggal rentang slip.
            for j, isi in (("ontime", "early_arrival"), ("gercep", "first_arrival")):
                hasil[j] = int(conn.execute(
                    "SELECT COALESCE(SUM(amount),0) AS t FROM bonus_ledger "
                    "WHERE emp_id = ? AND entry_type = ? AND payroll_id IS NULL "
                    "AND amount > 0 AND date(ref_date) BETWEEN ? AND ?",
                    (payroll.get("emp_id"), isi, mulai, selesai)).fetchone()["t"] or 0)
        else:
            # draft lama: hanya bonus SETELAH reset gajian terakhir.
            reset_terakhir = conn.execute(
                "SELECT COALESCE(MAX(id),0) AS i FROM bonus_ledger "
                "WHERE emp_id = ? AND entry_type = 'payroll_reset'",
                (payroll.get("emp_id"),)).fetchone()["i"]
            for j, isi in (("ontime", "early_arrival"), ("gercep", "first_arrival")):
                hasil[j] = int(conn.execute(
                    "SELECT COALESCE(SUM(amount),0) AS t FROM bonus_ledger "
                    "WHERE emp_id = ? AND entry_type = ? AND payroll_id IS NULL "
                    "AND amount > 0 AND id > ?",
                    (payroll.get("emp_id"), isi, reset_terakhir)).fetchone()["t"] or 0)
    jml = hasil["ontime"] + hasil["gercep"]
    if jml <= 0 or jml > total:
        # tidak bisa dirinci -> tampilkan seluruhnya sebagai OnTime
        hasil["ontime"] = total
        hasil["gercep"] = 0
    return hasil


def terima_gaji(payroll_id: int) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Karyawan menekan Terima: bonus direset 0, kasbon dilunasi, masuk riwayat."""
    init_payroll_status()
    init_gaji_muka()
    ts = now_str()
    today = now_wib().strftime("%Y-%m-%d")
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (payroll_id,)).fetchone()
        if not p:
            return False, "Data gaji tidak ditemukan.", None
        if p["accept_status"] not in ("pending", "draft"):
            return False, "Gaji ini sudah diproses.", None

        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ?", (p["emp_id"],)).fetchone()
        bonus = int(p["total_bonus"] or 0)
        emp_d = dict(emp) if emp else {}
        per_p = periode_untuk_label(emp_d, p["period_label"]) if emp_d else {}
        mulai, selesai = rentang_kerja(per_p) if per_p else ("", "")
        ditahan = int(p["bonus_ditahan"] or 0) if "bonus_ditahan" in p.keys() else 0

        # Tandai entri bonus yang benar-benar dibayar slip periode P:
        # hanya entri belum ber-payroll_id yang ref_date-nya di rentang kerja P.
        baris_bonus = []
        if not ditahan and mulai and selesai:
            baris_bonus = [dict(r) for r in conn.execute(
                """SELECT id, entry_type, amount FROM bonus_ledger
                   WHERE emp_id = ? AND entry_type IN ('early_arrival','first_arrival')
                     AND payroll_id IS NULL AND amount > 0
                     AND date(ref_date) BETWEEN ? AND ?""",
                (p["emp_id"], mulai, selesai)).fetchall()]
        if baris_bonus:
            ids = [int(r["id"]) for r in baris_bonus]
            tanda = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE bonus_ledger SET payroll_id = ? "
                f"WHERE payroll_id IS NULL AND id IN ({tanda})",
                [payroll_id] + ids,
            )
        ditandai = sum(int(r["amount"] or 0) for r in baris_bonus)
        _rinci = {
            "ontime": sum(int(r["amount"] or 0) for r in baris_bonus
                          if r["entry_type"] == "early_arrival"),
            "gercep": sum(int(r["amount"] or 0) for r in baris_bonus
                          if r["entry_type"] == "first_arrival"),
        }

        if bonus > 0 or ditandai > 0:
            saldo_akhir = int(emp["bonus_balance"] or 0) - ditandai
            # Catat rincian bonus yang dibayar (OnTime / GerCep) supaya slip &
            # amplop bisa menampilkan keterangan walau saldo sudah direset.
            catatan_reset = (f"Reset bonus saat gajian ({p['period_label']}) "
                             f"[ontime={_rinci['ontime']};gercep={_rinci['gercep']}]")
            selisih = bonus - ditandai
            if selisih:
                catatan_reset += (f" selisih={selisih} "
                                  f"(slip={bonus},ditandai={ditandai})")
            conn.execute(
                """
                INSERT INTO bonus_ledger (
                    emp_id, entry_type, amount, balance_after, ref_date, payroll_id, notes, created_at
                ) VALUES (?, 'payroll_reset', ?, ?, ?, ?, ?, ?)
                """,
                (p["emp_id"], -ditandai, saldo_akhir, today, payroll_id,
                 catatan_reset, ts),
            )
            conn.execute(
                "UPDATE employees SET bonus_balance = ?, updated_at = ? WHERE emp_id = ?",
                (saldo_akhir, ts, p["emp_id"]),
            )

        # Kasbon: potong nominal yang TERTULIS DI PAYROLL (angka yang sama dengan slip).
        # Tiap pemotongan dicatat di kasbon_bayar supaya bisa diaudit.
        _potong = int(p["total_kasbon"] or 0)
        sisa_akhir_total = 0
        if _potong > 0:
            rows_k = [dict(r) for r in conn.execute(
                "SELECT * FROM cash_advances WHERE emp_id = ? AND status = 'approved' "
                "ORDER BY approved_at, id", (p["emp_id"],)).fetchall()]
            sisa_potong = _potong
            for r in rows_k:
                if sisa_potong <= 0:
                    break
                pakai = min(sisa_potong, int(r["amount"]))
                baru = int(r["amount"]) - pakai
                if baru <= 0:
                    conn.execute(
                        "UPDATE cash_advances SET status = 'settled', settled_at = ?, "
                        "payroll_id = ? WHERE id = ?", (ts, payroll_id, r["id"]))
                else:
                    conn.execute(
                        "UPDATE cash_advances SET amount = ?, catatan_cicilan = ? WHERE id = ?",
                        (baru, f"potong gajian #{payroll_id}", r["id"]))
                conn.execute(
                    """INSERT INTO kasbon_bayar
                       (kasbon_id, emp_id, payroll_id, tanggal, nominal, sisa_akhir, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (r["id"], p["emp_id"], payroll_id, today, pakai, baru, ts))
                sisa_potong -= pakai
            # Catat riwayat walau kasbon sudah lunas semua
            sisa_akhir_total = int(conn.execute(
                "SELECT COALESCE(SUM(amount),0) AS t FROM cash_advances "
                "WHERE emp_id = ? AND status = 'approved'",
                (p["emp_id"],)).fetchone()["t"] or 0)
        hapus_keputusan_slip(p["emp_id"], conn=conn)
        lembur_dibayar = int(p["total_lembur"] or 0) if "total_lembur" in p.keys() else 0
        if lembur_dibayar and mulai and selesai:
            tutup_saldo_lembur(p["emp_id"], payroll_id, conn=conn,
                               mulai=mulai, selesai=selesai)
            conn.execute("UPDATE payrolls SET lembur_belum = 0 WHERE id = ?", (payroll_id,))
        conn.execute(
            "UPDATE payrolls SET accept_status = 'accepted', accepted_at = ?, "
            "total_kasbon = ?, net_salary = ? WHERE id = ?",
            (ts, int(p["total_kasbon"] or 0), int(p["net_salary"] or 0), payroll_id),
        )
        pakai_gaji_muka_untuk_payroll(payroll_id, conn=conn)
        conn.commit()
        return True, "Gaji diterima. Bonus direset ke Rp 0.", {
            "payroll_id": payroll_id,
            "emp_id": p["emp_id"],
            "full_name": emp["full_name"] if emp else p["emp_id"],
            "period_label": p["period_label"],
            "base_salary": int(p["base_salary"]),
            "total_bonus": bonus,
            "total_kasbon": int(p["total_kasbon"]),
            "total_lembur": lembur_dibayar,
            "net_salary": int(p["net_salary"]),
            "sisa_kasbon": sisa_akhir_total,
        }


def hapus_gaji_lunas(payroll_id: int, admin_emp_id: str = "") -> Tuple[bool, str]:
    """Hapus slip yang sudah LUNAS. Bonus DAN kasbon dikembalikan ke karyawan."""
    init_payroll_status()
    init_gaji_muka()
    ts = now_str()
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM payrolls WHERE id = ?", (payroll_id,)).fetchone()
        if not p:
            return False, "Data gaji tidak ditemukan."
        if p["accept_status"] != "accepted":
            return False, ("Hanya gaji berstatus LUNAS yang bisa dihapus. "
                           "Untuk DRAFT/MENUNGGU gunakan Batalkan.")
        emp = get_employee_by_id(p["emp_id"]) or {}

        # 1. Kembalikan kasbon: jumlahkan lagi potongan yang pernah dicatat
        pot = int(p["total_kasbon"] or 0)
        kembali = 0
        if pot > 0:
            riwayat = conn.execute(
                "SELECT kasbon_id, nominal, sisa_akhir FROM kasbon_bayar "
                "WHERE payroll_id = ? ORDER BY id DESC", (payroll_id,)).fetchall()
            for r in riwayat:
                kb = conn.execute("SELECT * FROM cash_advances WHERE id = ?",
                                  (r["kasbon_id"],)).fetchone()
                if not kb:
                    continue
                baru = min(int(kb["sisa"] or kb["amount"] or 0),
                           int(kb["amount"] or 0) + int(r["nominal"]))
                conn.execute(
                    "UPDATE cash_advances SET amount = ?, status = 'approved', "
                    "settled_at = NULL, payroll_id = NULL WHERE id = ?",
                    (baru, r["kasbon_id"]))
                kembali += int(r["nominal"])
            conn.execute("DELETE FROM kasbon_bayar WHERE payroll_id = ?", (payroll_id,))

        # 2. Kembalikan bonus yang direset saat gaji diterima
        bonus_kembali = 0
        reset = conn.execute(
            """SELECT id, amount FROM bonus_ledger
               WHERE payroll_id = ? AND entry_type = 'payroll_reset'
               ORDER BY id DESC""", (payroll_id,)).fetchall()
        for r in reset:
            bonus_kembali += abs(int(r["amount"] or 0))
        if reset:
            conn.execute(
                "DELETE FROM bonus_ledger WHERE payroll_id = ? AND entry_type = 'payroll_reset'",
                (payroll_id,))
        # Lepas tanda pembayaran entri bonus agar kembali menjadi saldo berjalan.
        conn.execute(
            """UPDATE bonus_ledger SET payroll_id = NULL
               WHERE payroll_id = ? AND entry_type IN ('early_arrival','first_arrival')""",
            (payroll_id,))
        if bonus_kembali > 0:
            # Cukup hapus baris payroll_reset lalu hitung ulang: bonus otomatis
            # kembali karena mutasi reset sudah tidak ada. Jangan tambah manual
            # (itu membuat bonus dobel).
            saldo_baru = _recalc_bonus(conn, p["emp_id"])
            conn.execute(
                """INSERT INTO bonus_ledger
                   (emp_id, entry_type, amount, balance_after, ref_date, notes, created_at)
                   VALUES (?, 'manual_add', 0, ?, ?, ?, ?)""",
                (p["emp_id"], saldo_baru, ts[:10],
                 f"Gaji #{payroll_id} dihapus — bonus {bonus_kembali} dipulihkan", ts))
            _recalc_bonus(conn, p["emp_id"])

        # 3. Kembalikan uang muka gaji yang terkait slip ini menjadi open
        conn.execute(
            "UPDATE gaji_muka SET status = 'open', payroll_id = NULL "
            "WHERE payroll_id = ?", (payroll_id,))

        # 4. Hapus slip
        conn.execute("DELETE FROM payrolls WHERE id = ?", (payroll_id,))
        conn.execute(
            """INSERT INTO admin_audit (ts, admin_emp_id, action, target_emp_id, reason, detail)
               VALUES (?, ?, 'gaji_hapus', ?, ?, ?)""",
            (ts, admin_emp_id or "", p["emp_id"], "hapus gaji LUNAS",
             f"periode {p['period_label']}; kasbon dikembalikan {kembali}; "
             f"bonus dikembalikan {bonus_kembali}"))
        conn.commit()
    return True, (f"Gaji periode {p['period_label']} dihapus. "
                  f"Kasbon dikembalikan {fmt_rupiah(kembali).lstrip('+')}. "
                  f"Bonus dikembalikan {fmt_rupiah(bonus_kembali).lstrip('+')}.")


def riwayat_gaji(emp_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    init_payroll_status()
    with get_conn() as conn:
        return [
            dict(r) for r in conn.execute(
                "SELECT * FROM payrolls WHERE emp_id = ? ORDER BY id DESC LIMIT ?",
                (emp_id, limit),
            ).fetchall()
        ]


# =====================================================================
# PERUBAHAN NAMA (diajukan karyawan, disetujui admin)
# =====================================================================
NAMA_SCHEMA = """
CREATE TABLE IF NOT EXISTS name_requests (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id         TEXT NOT NULL,
    old_name       TEXT NOT NULL,
    new_name       TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at     TEXT NOT NULL,
    updated_at     TEXT
);
"""


def init_name_requests() -> None:
    with get_conn() as conn:
        conn.executescript(NAMA_SCHEMA)
        conn.commit()


def ajukan_ubah_nama(emp_id: str, nama_baru: str) -> Tuple[bool, str]:
    init_name_requests()
    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, "Data karyawan tidak ditemukan."
    nama_baru = nama_baru.strip()
    if nama_baru == emp["full_name"]:
        return False, "Nama baru sama dengan nama sekarang."
    ts = now_str()
    with get_conn() as conn:
        # Auto approve: nama langsung dipakai, tidak perlu persetujuan admin.
        conn.execute(
            "UPDATE employees SET full_name = ?, updated_at = ? WHERE emp_id = ?",
            (nama_baru, ts, emp_id),
        )
        # Tetap dicatat sebagai riwayat (status approved) untuk jejak perubahan.
        conn.execute(
            "INSERT INTO name_requests (emp_id, old_name, new_name, status, created_at, updated_at) "
            "VALUES (?, ?, ?, 'approved', ?, ?)",
            (emp_id, emp["full_name"], nama_baru, ts, ts),
        )
        conn.commit()
    return True, (f"Nama berhasil diubah menjadi <b>{nama_baru}</b>. "
                  "Perubahan langsung berlaku.")


def list_name_requests(status: str = "pending") -> List[Dict[str, Any]]:
    init_name_requests()
    with get_conn() as conn:
        return [
            dict(r) for r in conn.execute(
                "SELECT * FROM name_requests WHERE status = ? ORDER BY id ASC", (status,)
            ).fetchall()
        ]


def approve_name_request(req_id: int) -> Tuple[bool, str]:
    init_name_requests()
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM name_requests WHERE id = ?", (req_id,)).fetchone()
        if not r or r["status"] != "pending":
            return False, "Permintaan tidak ditemukan atau sudah diproses."
        ts = now_str()
        conn.execute(
            "UPDATE employees SET full_name = ?, updated_at = ? WHERE emp_id = ?",
            (r["new_name"], ts, r["emp_id"]),
        )
        conn.execute(
            "UPDATE name_requests SET status = 'approved', updated_at = ? WHERE id = ?",
            (ts, req_id),
        )
        conn.commit()
    return True, f"Nama {r['emp_id']} diubah menjadi {r['new_name']}."


def reject_name_request(req_id: int) -> Tuple[bool, str]:
    init_name_requests()
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM name_requests WHERE id = ?", (req_id,)).fetchone()
        if not r or r["status"] != "pending":
            return False, "Permintaan tidak ditemukan atau sudah diproses."
        conn.execute(
            "UPDATE name_requests SET status = 'rejected', updated_at = ? WHERE id = ?",
            (now_str(), req_id),
        )
        conn.commit()
    return True, "Permintaan ubah nama ditolak."


def tautkan_telegram(emp_id: str, telegram_id: int, telegram_name: str = "",
                     nama_tampil: Optional[str] = None) -> Tuple[bool, str]:
    """Hubungkan akun Telegram baru ke ID karyawan yang sudah ada (ID TETAP).

    Dipakai saat karyawan ganti HP/akun Telegram. Riwayat absen, bonus, dan gaji
    tetap menempel pada emp_id yang sama.
    """
    ts = now_str()
    with get_conn() as conn:
        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ?", (emp_id,)).fetchone()
        if not emp:
            return False, f"ID {emp_id} belum ada. Buat dulu di Dashboard Admin - Karyawan."

        bentrok = conn.execute(
            "SELECT emp_id FROM employees WHERE telegram_id = ? AND emp_id != ?",
            (telegram_id, emp_id),
        ).fetchone()
        if bentrok:
            return False, f"Akun Telegram ini sudah terhubung ke {bentrok['emp_id']}."

        conn.execute(
            "UPDATE employees SET telegram_id = ?, is_active = 1, updated_at = ? WHERE emp_id = ?",
            (telegram_id, ts, emp_id),
        )
        if nama_tampil:
            conn.execute(
                "UPDATE employees SET full_name = ?, updated_at = ? WHERE emp_id = ?",
                (nama_tampil.strip(), ts, emp_id),
            )
        conn.commit()
    return True, f"Akun Telegram terhubung ke ID <code>{emp_id}</code>."


def set_status_libur(emp_id: str, tanggal: str, status: str) -> None:
    """Ubah status satu catatan libur (AKTIF_HARI_INI / TERJADWAL_BESOK)."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE leaves SET status = ? WHERE emp_id = ? AND leave_date = ?",
            (status, emp_id, tanggal),
        )
        conn.commit()


def libur_terjadwal_semua(tanggal: str) -> List[Dict[str, Any]]:
    """Semua libur berstatus TERJADWAL_BESOK pada tanggal itu (bisa lebih dari satu)."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.id, l.emp_id, l.leave_date, l.leave_type, l.status, e.full_name
               FROM leaves l LEFT JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.leave_date = ? AND l.status = 'TERJADWAL_BESOK'
               ORDER BY l.id""", (tanggal,)).fetchall()]


def libur_terjadwal(tanggal: str) -> Optional[Dict[str, Any]]:
    """Libur yang dijadwalkan (TERJADWAL_BESOK) untuk tanggal tertentu (yang pertama)."""
    rows = libur_terjadwal_semua(tanggal)
    return rows[0] if rows else None


def riwayat_libur_emp(emp_id: str, limit: int = 30) -> List[Dict[str, Any]]:
    """Semua tanggal libur milik satu karyawan (lewat maupun terjadwal)."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT id, leave_date, leave_type, status, created_at
               FROM leaves WHERE emp_id = ?
               ORDER BY leave_date DESC LIMIT ?""", (emp_id, limit)).fetchall()]


def libur_hari(tanggal: str) -> List[Dict[str, Any]]:
    """Semua karyawan aktif yang libur pada tanggal itu."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.id, l.emp_id, l.leave_date, l.status, e.full_name
               FROM leaves l JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.leave_date = ? AND e.is_active = 1
               ORDER BY e.full_name""", (tanggal,)).fetchall()]


def _tabel_channel(kunci: str) -> str:
    """Tabel pesan status channel: libur_channel atau lembur_channel."""
    return "lembur_channel" if (kunci or "").lower() == "lembur" else "libur_channel"


def set_channel_libur(emp_id: str, leave_date: str, status: str,
                      msg_id: Optional[int], kunci: str = "libur") -> None:
    """Simpan pesan status libur/lembur yang aktif di channel (satu baris per jenis)."""
    tabel = _tabel_channel(kunci)
    if tabel == "lembur_channel":
        init_lembur()
    kol_tgl = "lembur_date" if tabel == "lembur_channel" else "leave_date"
    with get_conn() as conn:
        conn.execute(
            f"""INSERT INTO {tabel} (id, emp_id, {kol_tgl}, status,
                                     channel_msg_id, updated_at)
                VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  emp_id = excluded.emp_id,
                  {kol_tgl} = excluded.{kol_tgl},
                  status = excluded.status,
                  channel_msg_id = excluded.channel_msg_id,
                  updated_at = excluded.updated_at""",
            (emp_id, leave_date, status,
             int(msg_id) if msg_id else None, now_str()),
        )
        conn.commit()


def get_channel_libur(kunci: str = "libur") -> Optional[Dict[str, Any]]:
    """Pesan status libur/lembur yang sedang aktif (untuk dihapus saat ada klik baru)."""
    tabel = _tabel_channel(kunci)
    with get_conn() as conn:
        try:
            row = conn.execute(f"SELECT * FROM {tabel} WHERE id = 1").fetchone()
        except sqlite3.OperationalError:
            return None
    return dict(row) if row else None


def clear_channel_libur(kunci: str = "libur") -> None:
    """Lupakan pesan channel yang lama (dipakai setelah dihapus dari Telegram)."""
    tabel = _tabel_channel(kunci)
    with get_conn() as conn:
        try:
            conn.execute(f"UPDATE {tabel} SET channel_msg_id = NULL WHERE id = 1")
            conn.commit()
        except sqlite3.OperationalError:
            pass


def libur_maks_per_hari() -> int:
    """Batas jumlah karyawan yang boleh libur pada satu hari (default 2)."""
    try:
        n = int(get_app_state("libur_maks_per_hari") or 2)
    except (TypeError, ValueError):
        n = 2
    return max(1, n)


def set_libur_maks_per_hari(n: int) -> None:
    set_app_state("libur_maks_per_hari", str(max(1, int(n))))


def libur_tercatat(tanggal: str) -> List[Dict[str, Any]]:
    """Semua catatan libur pada tanggal itu, termasuk karyawan nonaktif.

    Dipakai untuk menghitung aturan batas libur per hari, supaya karyawan yang
    baru dinonaktifkan tetap terhitung pada hari yang sama.
    """
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.id, l.emp_id, l.leave_date, l.status, e.full_name
               FROM leaves l LEFT JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.leave_date = ? ORDER BY l.id""", (tanggal,)).fetchall()]


def emp_libur_pada(emp_id: str, tanggal: str) -> Optional[Dict[str, Any]]:
    """Catatan libur milik satu karyawan pada tanggal tertentu (None bila tidak libur)."""
    with get_conn() as conn:
        row = conn.execute(
            """SELECT l.id, l.emp_id, l.leave_date, l.leave_type, l.status, e.full_name
               FROM leaves l LEFT JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.leave_date = ? AND l.emp_id = ? LIMIT 1""", (tanggal, emp_id)
        ).fetchone()
    return dict(row) if row else None


def libur_pada(tanggal: str) -> Optional[Dict[str, Any]]:
    """Siapa yang libur pada tanggal itu. Aturan: maksimal 1 karyawan per hari."""
    with get_conn() as conn:
        row = conn.execute(
            """SELECT l.id, l.emp_id, l.leave_date, l.leave_type, l.status, e.full_name
               FROM leaves l LEFT JOIN employees e ON e.emp_id = l.emp_id
               WHERE l.leave_date = ? ORDER BY l.id LIMIT 1""", (tanggal,)
        ).fetchone()
    return dict(row) if row else None


def catat_libur(emp_id: str, tanggal: str, leave_type: str = "other"
                ) -> Tuple[bool, str]:
    """Catat libur dengan aturan: 1 karyawan per hari.

    Gagal bila tanggal itu sudah dipakai karyawan lain, atau karyawan ini
    sudah tercatat libur pada tanggal tersebut.
    """
    izin = {"today", "tomorrow", "other"}
    jenis = leave_type if leave_type in izin else "other"

    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, f"Karyawan {emp_id} tidak ditemukan."
    if not emp.get("is_active"):
        return False, f"{emp['full_name']} berstatus nonaktif."

    try:
        datetime.strptime(tanggal, "%Y-%m-%d")
    except (TypeError, ValueError):
        return False, "Tanggal harus berformat YYYY-MM-DD (contoh 2026-11-27)."

    milik_sendiri = emp_libur_pada(emp_id, tanggal)
    if milik_sendiri:
        return False, (f"{emp['full_name']} sudah tercatat libur pada "
                       f"{tanggal} — tidak perlu diinput lagi.")

    batas = libur_maks_per_hari()
    seharinya = libur_tercatat(tanggal)
    if len(seharinya) >= batas:
        nama_lain = ", ".join(f"<b>{r['full_name'] or r['emp_id']}</b>"
                              for r in seharinya)
        return False, (f"Tanggal {tanggal} sudah dipakai {nama_lain}.\n\n"
                       f"Aturan: <b>maksimal {batas} karyawan libur per hari</b>. "
                       "Pilih tanggal lain, atau hapus libur yang lama dulu.")

    status = "AKTIF_HARI_INI" if tanggal == now_wib().strftime("%Y-%m-%d") \
        else "TERJADWAL_BESOK"
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO leaves (emp_id, leave_date, leave_type, created_at, status)
               VALUES (?, ?, ?, ?, ?)""",
            (emp_id, tanggal, jenis, now_str(), status),
        )
        conn.commit()
    return True, (f"Libur <b>{emp['full_name']}</b> ({emp_id}) tercatat "
                  f"pada <b>{tanggal}</b>.")


def hapus_libur(leave_id: int) -> Tuple[bool, str]:
    """Hapus catatan libur (untuk koreksi salah input)."""
    try:
        lid = int(leave_id)
    except (TypeError, ValueError):
        return False, "ID libur tidak valid."
    with get_conn() as conn:
        row = conn.execute(
            """SELECT l.*, e.full_name FROM leaves l
               LEFT JOIN employees e ON e.emp_id = l.emp_id WHERE l.id = ?""", (lid,)
        ).fetchone()
        if not row:
            return False, f"Libur #{lid} tidak ditemukan."
        conn.execute("DELETE FROM leaves WHERE id = ?", (lid,))
        conn.commit()
    nama = row["full_name"] or row["emp_id"]
    return True, (f"Libur #{lid} {nama} pada {row['leave_date']} dihapus.")


def libur_bulan(tahun_bulan: str) -> List[Dict[str, Any]]:
    """Daftar libur satu bulan (format YYYY-MM)."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT l.id, l.emp_id, l.leave_date, l.leave_type, e.full_name
               FROM leaves l LEFT JOIN employees e ON e.emp_id = l.emp_id
               WHERE substr(l.leave_date, 1, 7) = ?
               ORDER BY l.leave_date""", (tahun_bulan,)).fetchall()]


def tambah_libur(emp_id: str, leave_date: str, leave_type: str = "wa") -> bool:
    """Catat libur (kompatibilitas lama). Aturan 1 orang/hari tetap berlaku."""
    ok, _ = catat_libur(emp_id, leave_date, leave_type)
    return ok


def cari_karyawan_dari_nama(nama: str) -> List[Dict[str, Any]]:
    """Cocokkan nama pengirim WhatsApp dengan karyawan (nama tampilan / panggilan)."""
    nama = (nama or "").strip().lower()
    if not nama:
        return []
    hasil = []
    for e in list_employees():
        tampil = (e["full_name"] or "").lower()
        panggilan = tampil.split()[0] if tampil else ""
        if nama == tampil or nama == panggilan or nama in tampil:
            hasil.append(e)
    return hasil


def _total_bonus_ledger(conn, emp_id: str) -> int:
    """Total mutasi bonus dari ledger (tanpa menyentuh database)."""
    row = conn.execute(
        "SELECT COALESCE(SUM(amount),0) AS t FROM bonus_ledger WHERE emp_id = ?", (emp_id,)
    ).fetchone()
    return int(row["t"] or 0)


def _recalc_bonus(conn, emp_id: str) -> int:
    """Hitung ulang saldo bonus dari ledger (sumber kebenaran) dan sinkronkan."""
    rows = conn.execute(
        "SELECT id, amount FROM bonus_ledger WHERE emp_id = ? ORDER BY id", (emp_id,)
    ).fetchall()
    saldo = 0
    for r in rows:
        saldo += int(r["amount"] or 0)
        conn.execute("UPDATE bonus_ledger SET balance_after = ? WHERE id = ?",
                     (saldo, r["id"]))
    conn.execute("UPDATE employees SET bonus_balance = ?, updated_at = ? WHERE emp_id = ?",
                 (saldo, now_str(), emp_id))
    return saldo


def _catat_bonus(conn, emp_id: str, nominal: int, catatan: str, jenis: str,
                 ref_date: Optional[str] = None) -> int:
    """Tulis satu mutasi bonus lalu sinkronkan saldo. Return saldo akhir.

    ref_date = tanggal kejadian (untuk absen manual pakai tanggal absennya,
    bukan tanggal admin mengetik).
    """
    ts = now_str()
    hari = ref_date or now_wib().strftime("%Y-%m-%d")
    conn.execute(
        """INSERT INTO bonus_ledger (emp_id, entry_type, amount, balance_after, ref_date, notes, created_at)
           VALUES (?, 'manual_add', ?, 0, ?, ?, ?)""",
        (emp_id, int(nominal), hari, (catatan or "").strip(), ts),
    )
    return _recalc_bonus(conn, emp_id)


def tambah_bonus_manual(emp_id: str, nominal: int, catatan: str = "") -> Tuple[bool, str]:
    """Tambah/kurangi bonus karyawan secara manual oleh Admin (tercatat di ledger).

    nominal negatif = pengurangan; tidak boleh membuat saldo minus.
    """
    try:
        nominal = int(nominal)
    except (TypeError, ValueError):
        return False, "Nominal bonus tidak valid."
    if nominal == 0:
        return False, "Nominal bonus tidak boleh 0."
    with get_conn() as conn:
        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ?", (emp_id,)).fetchone()
        if not emp:
            return False, "Karyawan tidak ditemukan."
        saldo_lama = int(emp["bonus_balance"] or 0)
        if nominal < 0 and saldo_lama + nominal < 0:
            nominal = -saldo_lama
            if nominal == 0:
                return False, ("Saldo bonus karyawan ini sudah Rp 0 — "
                               "tidak ada yang bisa dikurangi.")
        saldo_baru = _catat_bonus(conn, emp_id, nominal, catatan, "manual_add")
        conn.commit()
    aksi = "ditambah" if nominal > 0 else "dikurangi"
    return True, (
        f"Bonus {emp['full_name']} {aksi} <b>{fmt_rupiah(abs(nominal)).lstrip('+')}</b>. "
        f"Saldo sekarang <b>{fmt_rupiah(saldo_baru).lstrip('+')}</b>."
    )


def set_bonus_manual(emp_id: str, saldo_baru: int, catatan: str = "") -> Tuple[bool, str]:
    """Ubah (set) saldo bonus ke angka tertentu; selisihnya dicatat di ledger."""
    try:
        target = int(saldo_baru)
    except (TypeError, ValueError):
        return False, "Saldo bonus tidak valid."
    if target < 0:
        return False, "Saldo bonus tidak boleh negatif."
    with get_conn() as conn:
        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ?", (emp_id,)).fetchone()
        if not emp:
            return False, "Karyawan tidak ditemukan."
        lama = int(emp["bonus_balance"] or 0)
        selisih = target - lama
        if selisih == 0:
            return False, (f"Saldo bonus {emp['full_name']} sudah "
                           f"{fmt_rupiah(lama)} — tidak ada perubahan.")
        note = (catatan or "").strip() or "Koreksi saldo oleh Admin"
        akhir = _catat_bonus(conn, emp_id, selisih, note, "manual_add")
        conn.commit()
    return True, (
        f"Saldo bonus {emp['full_name']} diubah dari "
        f"{fmt_rupiah(lama).lstrip('+')} menjadi <b>{fmt_rupiah(akhir).lstrip('+')}</b>."
    )


def riwayat_bonus_emp(emp_id: str, limit: int = 15) -> List[Dict[str, Any]]:
    """Mutasi bonus satu karyawan (terbaru dulu)."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """
            SELECT bl.*, e.full_name FROM bonus_ledger bl
            LEFT JOIN employees e ON e.emp_id = bl.emp_id
            WHERE bl.emp_id = ? ORDER BY bl.id DESC LIMIT ?
            """, (emp_id, limit)).fetchall()]


def ringkasan_bonus_emp(emp_id: str) -> Dict[str, Any]:
    """Saldo bonus + total masuk/keluar satu karyawan."""
    with get_conn() as conn:
        emp = conn.execute("SELECT bonus_balance FROM employees WHERE emp_id = ?",
                           (emp_id,)).fetchone()
        row = conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN amount > 0 THEN amount END),0) AS masuk,"
            " COALESCE(SUM(CASE WHEN amount < 0 THEN -amount END),0) AS keluar"
            " FROM bonus_ledger WHERE emp_id = ?", (emp_id,)).fetchone()
    return {"saldo": int((emp or {"bonus_balance": 0})["bonus_balance"] or 0),
            "masuk": int(row["masuk"] or 0), "keluar": int(row["keluar"] or 0)}


def ambil_bonus_ledger(ledger_id: int) -> Optional[Dict[str, Any]]:
    try:
        lid = int(ledger_id)
    except (TypeError, ValueError):
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT bl.*, e.full_name FROM bonus_ledger bl"
            " LEFT JOIN employees e ON e.emp_id = bl.emp_id WHERE bl.id = ?", (lid,)
        ).fetchone()
    return dict(row) if row else None


def ubah_bonus_ledger(ledger_id: int, amount: Optional[int] = None,
                      notes: Optional[str] = None) -> Tuple[bool, str]:
    """Ubah nominal/keterangan satu mutasi bonus manual. Saldo dihitung ulang."""
    row = ambil_bonus_ledger(ledger_id)
    if not row:
        return False, f"Mutasi bonus #{ledger_id} tidak ditemukan."
    if row["entry_type"] != "manual_add":
        return False, ("Mutasi ini berasal dari absen/gajian otomatis — tidak bisa diubah. "
                       "Buat penyesuaian manual sebagai gantinya.")
    fields, params = [], []
    if amount is not None:
        try:
            nominal = int(amount)
        except (TypeError, ValueError):
            return False, "Nominal bonus tidak valid."
        if nominal == 0:
            return False, "Nominal bonus tidak boleh 0."
        fields.append("amount = ?")
        params.append(nominal)
    if notes is not None:
        fields.append("notes = ?")
        params.append((notes or "").strip())
    if not fields:
        return False, "Tidak ada perubahan yang dikirim."
    params.append(row["id"])
    with get_conn() as conn:
        if amount is not None:
            total_lain = _total_bonus_ledger(conn, row["emp_id"]) - int(row["amount"] or 0)
            if total_lain + int(amount) < 0:
                return False, ("Perubahan ini membuat saldo bonus jadi minus "
                               f"(sisa mutasi lain {fmt_rupiah(total_lain).lstrip('+')}). "
                               "Perkecil nominalnya atau tambah mutasi masuk dulu.")
        conn.execute(f"UPDATE bonus_ledger SET {', '.join(fields)} WHERE id = ?", params)
        saldo = _recalc_bonus(conn, row["emp_id"])
        conn.commit()
    nama = row["full_name"] or row["emp_id"]
    bagian = []
    if amount is not None:
        bagian.append(f"nominal {fmt_rupiah_tanda(row['amount'])} → "
                      f"{fmt_rupiah_tanda(int(amount))}")
    if notes is not None:
        bagian.append(f"keterangan {row['notes'] or '(kosong)'} → {(notes or '').strip() or '(kosong)'}")
    return True, (f"Mutasi bonus #{row['id']} {nama} diperbarui: " + "; ".join(bagian)
                  + f". Saldo bonus sekarang <b>{fmt_rupiah(saldo).lstrip('+')}</b>.")


def hapus_bonus_ledger(ledger_id: int) -> Tuple[bool, str]:
    """Hapus satu mutasi bonus manual; saldo dihitung ulang."""
    row = ambil_bonus_ledger(ledger_id)
    if not row:
        return False, f"Mutasi bonus #{ledger_id} tidak ditemukan."
    if row["entry_type"] != "manual_add":
        return False, ("Mutasi ini berasal dari absen/gajian otomatis — tidak bisa dihapus. "
                       "Buat penyesuaian manual sebagai gantinya.")
    with get_conn() as conn:
        total_lain = _total_bonus_ledger(conn, row["emp_id"]) - int(row["amount"] or 0)
        if total_lain < 0:
            return False, ("Mutasi ini tidak bisa dihapus karena saldo bonus akan jadi minus "
                           f"(sisa mutasi lain {fmt_rupiah(total_lain).lstrip('+')}). "
                           "Ubah nominalnya menjadi penyesuaian, atau tambah mutasi masuk dulu.")
        conn.execute("DELETE FROM bonus_ledger WHERE id = ?", (row["id"],))
        saldo = _recalc_bonus(conn, row["emp_id"])
        conn.commit()
    nama = row["full_name"] or row["emp_id"]
    return True, (f"Mutasi bonus #{row['id']} {nama} "
                  f"({fmt_rupiah_tanda(row['amount'])}) dihapus. "
                  f"Saldo bonus sekarang <b>{fmt_rupiah(saldo).lstrip('+')}</b>.")


def fmt_rupiah_tanda(n: int) -> str:
    """Rupiah dengan tanda +/- (fmt_rupiah membuang tanda minus)."""
    v = int(n or 0)
    tanda = "+" if v > 0 else ("-" if v < 0 else "")
    return f"{tanda}Rp {abs(v):,}".replace(",", ".")

def fmt_rupiah(n: int) -> str:
    tanda = "+" if n > 0 else ""
    return f"{tanda}Rp {abs(int(n)):,}".replace(",", ".")


def simpan_aturan_bonus(**ubah) -> None:
    """Simpan sebagian/semua aturan bonus. Hanya kolom yang dikirim yang diubah."""
    izin = {"cutoff_time", "early_bonus", "early_bonus_sun", "first_bonus",
            "second_bonus", "third_bonus", "cutoff_wd", "cutoff_sun",
            "window_start_wd", "window_end_wd", "window_start_sun", "window_end_sun"}
    kolom = {k: v for k, v in ubah.items() if k in izin}
    if not kolom:
        return
    setara = ", ".join(f"{k} = ?" for k in kolom)
    with get_conn() as conn:
        conn.execute(f"UPDATE bonus_rules SET {setara}, updated_at = ? WHERE id = 1",
                     (*kolom.values(), now_str()))
        conn.commit()


# ---------------- AUDIT & AKSI ADMIN BERISIKO (peran / nonaktif) ----------------

def init_role_audit() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS role_audit_log (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                target_emp_id      TEXT NOT NULL,
                old_role           TEXT NOT NULL,
                new_role           TEXT NOT NULL,
                changed_by_emp_id  TEXT NOT NULL,
                reason             TEXT,
                created_at         TEXT NOT NULL
            )
            """
        )
        conn.commit()


def init_admin_audit() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS admin_audit (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                ts            TEXT NOT NULL,
                admin_emp_id  TEXT,
                action        TEXT NOT NULL,
                target_emp_id TEXT,
                reason        TEXT,
                detail        TEXT
            )
            """
        )
        conn.commit()


def _catat_audit(conn, admin_emp_id: str, action: str, target_emp_id: str,
                 reason: str = "", detail: str = "") -> None:
    conn.execute(
        "INSERT INTO admin_audit (ts, admin_emp_id, action, target_emp_id, reason, detail)"
        " VALUES (?,?,?,?,?,?)",
        (now_str(), admin_emp_id, action, target_emp_id, reason or "", detail or ""),
    )


def _jumlah_admin_aktif(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) AS c FROM employees WHERE role = 'admin' AND is_active = 1"
    ).fetchone()["c"]


def get_employee_liabilities(emp_id: str) -> Dict[str, Any]:
    """Ringkasan status & tanggungan karyawan sebelum dinonaktifkan."""
    with get_conn() as conn:
        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ?", (emp_id,)).fetchone()
        if not emp:
            return {"exists": False}
        kasbon = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS t FROM cash_advances"
            " WHERE emp_id = ? AND status = 'approved'", (emp_id,)
        ).fetchone()["t"]
        gaji_pending = conn.execute(
            "SELECT COUNT(*) AS c FROM payrolls WHERE emp_id = ? AND accept_status = 'pending'",
            (emp_id,)
        ).fetchone()["c"]
        return {
            "exists": True,
            "emp_id": emp["emp_id"],
            "full_name": emp["full_name"],
            "role": emp["role"],
            "is_active": int(emp["is_active"] or 0),
            "bonus_balance": int(emp["bonus_balance"] or 0),
            "kasbon_aktif": int(kasbon or 0),
            "gaji_pending_count": int(gaji_pending or 0),
            "jumlah_admin_aktif": _jumlah_admin_aktif(conn),
        }


def reactivate_employee(emp_id: str) -> Tuple[bool, str]:
    """Aktifkan kembali karyawan nonaktif."""
    with get_conn() as conn:
        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ?", (emp_id,)).fetchone()
        if not emp:
            return False, f"Karyawan {emp_id} tidak ditemukan."
        if int(emp["is_active"] or 0) == 1:
            return False, f"Karyawan {emp_id} sudah aktif."
        conn.execute(
            "UPDATE employees SET is_active = 1, updated_at = ? WHERE emp_id = ?",
            (now_str(), emp_id),
        )
        conn.commit()
    return True, f"Karyawan <b>{emp['full_name']}</b> (<code>{emp_id}</code>) diaktifkan kembali."


def set_employee_role_checked(
    target_emp_id: str,
    new_role: str,
    admin_emp_id: str,
    confirm_phrase: str,
    reason: str = "",
) -> Tuple[bool, str]:
    """Ubah peran dengan konfirmasi frasa + proteksi admin terakhir + audit."""
    if target_emp_id == admin_emp_id:
        return False, "Anda tidak dapat mengubah hak akses akun Anda sendiri."
    if new_role not in ("admin", "karyawan"):
        return False, "Opsi peran tidak valid."
    emp = get_employee_by_id(target_emp_id)
    if not emp:
        return False, "Data karyawan tidak ditemukan."
    if not emp["is_active"]:
        return False, "Karyawan nonaktif tidak dapat diubah hak aksesnya."
    if emp["role"] == new_role:
        return False, f"Hak akses karyawan sudah berada pada opsi {new_role}."
    if new_role == "admin" and not emp.get("telegram_id"):
        return False, "Opsi Admin ditolak: akun Telegram karyawan belum terhubung."

    expected = f"SETUJU ADMIN {target_emp_id}" if new_role == "admin" else f"TURUNKAN {target_emp_id}"
    if (confirm_phrase or "").strip().upper() != expected:
        return False, f"Frasa konfirmasi tidak sesuai. Ketik persis: {expected}"

    ts = now_str()
    with get_conn() as conn:
        if (new_role == "karyawan" and emp["role"] == "admin"
                and _jumlah_admin_aktif(conn) <= 1):
            return False, "Ditolak: ini satu-satunya Admin aktif. Angkat Admin lain lebih dulu."
        conn.execute(
            "UPDATE employees SET role = ?, updated_at = ? WHERE emp_id = ?",
            (new_role, ts, target_emp_id),
        )
        conn.execute(
            """
            INSERT INTO role_audit_log (
                target_emp_id, old_role, new_role, changed_by_emp_id, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (target_emp_id, emp["role"], new_role, admin_emp_id, (reason or "").strip(), ts),
        )
        conn.commit()
    return True, f"Hak akses <b>{emp['full_name']}</b> (<code>{target_emp_id}</code>) diubah menjadi <b>{new_role}</b>."

def deactivate_employee_checked(emp_id: str, admin_emp_id: str,
                               confirm_phrase: str) -> Tuple[bool, str]:
    """Nonaktifkan karyawan dengan konfirmasi frasa + proteksi admin terakhir."""
    harapan = f"NONAKTIFKAN {emp_id}"
    if (confirm_phrase or "").strip().upper() != harapan.upper():
        return False, f"Konfirmasi tidak sesuai. Ketik persis: <code>{harapan}</code>"
    if emp_id == admin_emp_id:
        return False, "Anda tidak dapat menonaktifkan akun Anda sendiri."
    with get_conn() as conn:
        emp = conn.execute("SELECT * FROM employees WHERE emp_id = ?", (emp_id,)).fetchone()
        if not emp:
            return False, f"Karyawan {emp_id} tidak ditemukan."
        if int(emp["is_active"] or 0) != 1:
            return False, "Karyawan sudah nonaktif."
        if emp["role"] == "admin" and _jumlah_admin_aktif(conn) <= 1:
            return False, "Ditolak: ini satu-satunya Admin aktif."
        conn.execute(
            "UPDATE employees SET is_active = 0, updated_at = ? WHERE emp_id = ?",
            (now_str(), emp_id),
        )
        _catat_audit(conn, admin_emp_id, "nonaktifkan", emp_id, "", "lewat bot")
        conn.commit()
    return True, (f"Karyawan <b>{emp['full_name']}</b> (<code>{emp_id}</code>) dinonaktifkan. "
                  "Riwayat tetap tersimpan dan akun bisa diaktifkan kembali.")


# ---------------- KASBON: INPUT MANUAL & RIWAYAT (ADMIN) ----------------

def tambah_kasbon_manual(emp_id: str, amount: int, reason: str = "",
                         admin_emp_id: str = "") -> Tuple[bool, str, int]:
    """Catat kasbon atas nama karyawan, langsung berstatus disetujui (input Admin)."""
    emp = get_employee_by_id(emp_id)
    if not emp:
        return False, f"Karyawan {emp_id} tidak ditemukan.", 0
    try:
        nominal = int(amount)
    except (TypeError, ValueError):
        return False, "Nominal kasbon tidak valid.", 0
    if nominal <= 0:
        return False, "Nominal kasbon harus lebih dari 0.", 0
    ts = now_str()
    init_kasbon_cicilan()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO cash_advances
                (emp_id, amount, reason, status, approved_by, approved_at, created_at,
                 sisa, cicilan, rencana_kali)
            VALUES (?, ?, ?, 'approved', ?, ?, ?, ?, 0, 0)
            """,
            (emp_id, nominal, (reason or "").strip(), admin_emp_id or "", ts, ts, nominal),
        )
        kid = int(cur.lastrowid)
        conn.commit()
    sisa = total_kasbon_aktif(emp_id)
    return True, (f"Kasbon <b>{emp['full_name']}</b> ({emp_id}) dicatat "
                  f"<b>{fmt_rupiah(nominal).lstrip('+')}</b>. "
                  f"Total kasbon aktif sekarang <b>{fmt_rupiah(sisa).lstrip('+')}</b>."), kid


def hapus_kasbon(kasbon_id: int) -> Tuple[bool, str]:
    """Hapus kasbon yang belum dilunasi (status approved/pending)."""
    try:
        kid = int(kasbon_id)
    except (TypeError, ValueError):
        return False, "ID kasbon tidak valid."
    with get_conn() as conn:
        row = conn.execute(
            "SELECT ca.*, e.full_name FROM cash_advances ca"
            " LEFT JOIN employees e ON e.emp_id = ca.emp_id WHERE ca.id = ?", (kid,)
        ).fetchone()
        if not row:
            return False, f"Kasbon #{kid} tidak ditemukan."
        if row["status"] == "settled":
            return False, "Kasbon ini sudah dilunasi lewat gaji — tidak bisa dihapus."
        conn.execute("DELETE FROM cash_advances WHERE id = ?", (kid,))
        conn.commit()
    nama = row["full_name"] or row["emp_id"]
    return True, (f"Kasbon #{kid} {nama} sebesar {fmt_rupiah(row['amount']).lstrip('+')} dihapus. "
                  f"Sisa kasbon aktif {nama}: "
                  f"{fmt_rupiah(total_kasbon_aktif(row['emp_id'])).lstrip('+')}.")


def ambil_kasbon(kasbon_id: int) -> Optional[Dict[str, Any]]:
    """Ambil satu baris kasbon lengkap dengan nama karyawan."""
    try:
        kid = int(kasbon_id)
    except (TypeError, ValueError):
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT ca.*, e.full_name FROM cash_advances ca"
            " LEFT JOIN employees e ON e.emp_id = ca.emp_id WHERE ca.id = ?", (kid,)
        ).fetchone()
    return dict(row) if row else None


def ubah_kasbon(kasbon_id: int, amount: Optional[int] = None,
                reason: Optional[str] = None) -> Tuple[bool, str]:
    """Ubah nominal dan/atau keterangan kasbon yang belum dilunasi.

    amount/reason = None berarti tidak diubah; reason = "" berarti dikosongkan.
    """
    row = ambil_kasbon(kasbon_id)
    if not row:
        return False, f"Kasbon #{kasbon_id} tidak ditemukan."
    if row["status"] == "settled":
        return False, ("Kasbon ini sudah dilunasi lewat gaji — nominal dan "
                       "keterangannya tidak bisa diubah lagi.")
    fields, params = [], []
    if amount is not None:
        try:
            nominal = int(amount)
        except (TypeError, ValueError):
            return False, "Nominal kasbon tidak valid."
        if nominal <= 0:
            return False, "Nominal kasbon harus lebih dari 0."
        fields.append("amount = ?")
        params.append(nominal)
    if reason is not None:
        fields.append("reason = ?")
        params.append((reason or "").strip())
    if not fields:
        return False, "Tidak ada perubahan yang dikirim."
    params.append(row["id"])
    with get_conn() as conn:
        conn.execute(f"UPDATE cash_advances SET {', '.join(fields)} WHERE id = ?", params)
        conn.commit()
    baru = ambil_kasbon(row["id"])
    nama = row["full_name"] or row["emp_id"]
    bagian = []
    if amount is not None:
        bagian.append(f"nominal {fmt_rupiah(row['amount']).lstrip('+')} → "
                      f"{fmt_rupiah(baru['amount']).lstrip('+')}")
    if reason is not None:
        lama = row["reason"] or "-"
        kini = baru["reason"] or "(kosong)"
        bagian.append(f"keterangan {lama} → {kini}")
    return True, (f"Kasbon #{row['id']} {nama} diperbarui: "
                  + "; ".join(bagian) + ". "
                  + f"Total kasbon aktif {nama}: "
                  + f"{fmt_rupiah(total_kasbon_aktif(row['emp_id'])).lstrip('+')}.")


def total_kasbon_aktif(emp_id: str) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS t FROM cash_advances"
            " WHERE emp_id = ? AND status = 'approved'", (emp_id,)
        ).fetchone()
        return int(row["t"] or 0)


def riwayat_kasbon_emp(emp_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    """Riwayat kasbon satu karyawan (terbaru dulu), termasuk skema cicilannya."""
    init_kasbon_cicilan()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """
            SELECT ca.id, ca.emp_id, e.full_name, ca.amount, ca.reason, ca.status,
                   ca.created_at, ca.settled_at, ca.sisa, ca.cicilan, ca.rencana_kali
            FROM cash_advances ca
            LEFT JOIN employees e ON e.emp_id = ca.emp_id
            WHERE ca.emp_id = ?
            ORDER BY ca.id DESC LIMIT ?
            """, (emp_id, limit)).fetchall()]


def ringkasan_kasbon_emp(emp_id: str) -> Dict[str, Any]:
    """Total kasbon aktif + jumlah transaksi aktif satu karyawan."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t, COUNT(*) AS c FROM cash_advances"
            " WHERE emp_id = ? AND status = 'approved'", (emp_id,)).fetchone()
        lunas = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t FROM cash_advances"
            " WHERE emp_id = ? AND status = 'settled'", (emp_id,)).fetchone()["t"]
    return {"aktif": int(row["t"] or 0), "jumlah": int(row["c"] or 0),
            "lunas": int(lunas or 0)}


def riwayat_kasbon_semua(limit: int = 20) -> List[Dict[str, Any]]:
    """Riwayat kasbon semua karyawan (terbaru dulu)."""
    init_kasbon_cicilan()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """
            SELECT ca.id, ca.emp_id, e.full_name, ca.amount, ca.reason, ca.status,
                   ca.created_at, ca.settled_at, ca.sisa, ca.cicilan, ca.rencana_kali
            FROM cash_advances ca
            LEFT JOIN employees e ON e.emp_id = ca.emp_id
            ORDER BY ca.id DESC LIMIT ?
            """, (limit,)).fetchall()]


def riwayat_kasbon_rentang(mulai: str, selesai: str, limit: int = 100) -> List[Dict[str, Any]]:
    """Riwayat kasbon semua karyawan berdasarkan TANGGAL INPUT (created_at)."""
    init_kasbon_cicilan()
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            """
            SELECT ca.id, ca.emp_id, e.full_name, ca.amount, ca.reason, ca.status,
                   ca.created_at, ca.settled_at, ca.sisa, ca.cicilan, ca.rencana_kali
            FROM cash_advances ca
            LEFT JOIN employees e ON e.emp_id = ca.emp_id
            WHERE substr(ca.created_at,1,10) BETWEEN ? AND ?
            ORDER BY ca.id DESC LIMIT ?
            """, (mulai, selesai, limit)).fetchall()]


def ringkasan_kasbon_rentang(mulai: str, selesai: str) -> Dict[str, Any]:
    """Ringkasan nominal kasbon dalam rentang tanggal input."""
    with get_conn() as conn:
        r = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t, COUNT(*) AS c FROM cash_advances"
            " WHERE substr(created_at,1,10) BETWEEN ? AND ?", (mulai, selesai)).fetchone()
        return {"total": int(r["t"] or 0), "jumlah": int(r["c"] or 0)}


def ringkasan_kasbon() -> Dict[str, Any]:
    with get_conn() as conn:
        aktif = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t, COUNT(*) AS c FROM cash_advances"
            " WHERE status = 'approved'").fetchone()
        pending = conn.execute(
            "SELECT COUNT(*) AS c FROM cash_advances WHERE status = 'pending'").fetchone()["c"]
        lunas = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t FROM cash_advances WHERE status = 'settled'"
        ).fetchone()["t"]
        orang = conn.execute(
            "SELECT COUNT(DISTINCT emp_id) AS c FROM cash_advances WHERE status = 'approved'"
        ).fetchone()["c"]
        return {"aktif_total": int(aktif["t"] or 0), "aktif_jumlah": int(aktif["c"] or 0),
                "pending_jumlah": int(pending or 0), "lunas_total": int(lunas or 0),
                "orang_berutang": int(orang or 0)}
