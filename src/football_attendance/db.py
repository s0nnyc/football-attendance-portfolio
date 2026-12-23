import csv
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .config import env_bool, get_players_seed_file


def get_db(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        (key, value),
    )


def _boot_id() -> str | None:
    """Changes each time the (Linux) server boots. None where that can't be determined."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip() or None
    except OSError:
        return None


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _maybe_migrate_legacy_ratings(conn: sqlite3.Connection) -> None:
    """
    Older versions stored per-rater scores in multiple `r_*` columns.
    For the public version we use a single `score` (1..5) column.

    If legacy columns exist and we haven't migrated before, copy the average of those
    values into `score` where at least one legacy value exists.
    """
    if not env_bool("MIGRATE_LEGACY_RATINGS", True):
        return
    if get_setting(conn, "migrated_legacy_ratings") == "1":
        return

    cols = _table_columns(conn, "people")
    legacy = [c for c in cols if c.startswith("r_")]
    if not legacy:
        set_setting(conn, "migrated_legacy_ratings", "1")
        conn.commit()
        return

    select_expr = " + ".join([f"COALESCE({c}, 0)" for c in legacy])
    count_expr = " + ".join([f"({c} IS NOT NULL)" for c in legacy])

    conn.execute(
        f"""
        UPDATE people
        SET score = ROUND((1.0 * ({select_expr})) / NULLIF(({count_expr}), 0), 0)
        WHERE ({count_expr}) > 0
        """
    )
    set_setting(conn, "migrated_legacy_ratings", "1")
    conn.commit()


def _maybe_seed_players(conn: sqlite3.Connection) -> None:
    seed_file = get_players_seed_file()
    if not seed_file:
        return

    existing = conn.execute("SELECT COUNT(*) AS c FROM people").fetchone()["c"]
    if existing and int(existing) > 0:
        return

    path = Path(seed_file)
    if not path.exists():
        return

    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows = []
        for row in reader:
            name = (row.get("name") or "").strip()
            if not name:
                continue
            score_raw = (row.get("score") or "").strip()
            score_int = 3
            if score_raw:
                try:
                    score_int = int(float(score_raw))
                except ValueError:
                    score_int = 3
            score_int = min(5, max(1, score_int))
            rows.append((name, score_int))

    if not rows:
        return

    conn.executemany("INSERT INTO people (name, score) VALUES (?, ?)", rows)
    conn.commit()


def init_db(db_path: str) -> None:
    with closing(get_db(db_path)) as conn:
        _create_or_upgrade(conn)


def _create_or_upgrade(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS people (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            email TEXT,
            score INTEGER NOT NULL DEFAULT 3,
            solo REAL NOT NULL DEFAULT 0,
            wl REAL NOT NULL DEFAULT 0,
            archived INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS attendance (
            person_id INTEGER PRIMARY KEY,
            status TEXT,
            gk INTEGER NOT NULL DEFAULT 0,
            paid INTEGER NOT NULL DEFAULT 0,
            gk_team TEXT,
            waiting_since TEXT,
            FOREIGN KEY (person_id) REFERENCES people(id)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS matches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_date TEXT NOT NULL UNIQUE,
            winner TEXT NOT NULL,
            roster_json TEXT NOT NULL,
            teams_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            wl_applied INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            activity TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS pin_attempts (
            scope TEXT NOT NULL,
            client TEXT NOT NULL,
            failed INTEGER NOT NULL,
            last_failed INTEGER NOT NULL,
            locked_until INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (scope, client)
        )
        """
    )
    cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('locked', '0')")
    conn.commit()

    # If the server was stopped while sign-up was locked (common on Fridays), re-open sign-up
    # on the next boot so Wednesday starts "open" by default. This must not happen when only
    # the app process restarts (a deploy or a crashed worker), or a locked list would reopen
    # by itself mid-week.
    boot_id = _boot_id()
    if boot_id is None or get_setting(conn, "last_boot_id") != boot_id:
        if env_bool("AUTO_UNLOCK_ON_STARTUP", True):
            set_setting(conn, "locked", "0")
        if boot_id is not None:
            set_setting(conn, "last_boot_id", boot_id)
        conn.commit()

    existing_cols = _table_columns(conn, "people")
    migrations = {
        "email": "ALTER TABLE people ADD COLUMN email TEXT",
        "solo": "ALTER TABLE people ADD COLUMN solo REAL NOT NULL DEFAULT 0",
        "wl": "ALTER TABLE people ADD COLUMN wl REAL NOT NULL DEFAULT 0",
        "archived": "ALTER TABLE people ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
    }
    for col, sql in migrations.items():
        if col not in existing_cols:
            conn.execute(sql)

    existing_attendance_cols = _table_columns(conn, "attendance")
    if "paid" not in existing_attendance_cols:
        conn.execute("ALTER TABLE attendance ADD COLUMN paid INTEGER NOT NULL DEFAULT 0")
    if "waiting_since" not in existing_attendance_cols:
        conn.execute("ALTER TABLE attendance ADD COLUMN waiting_since TEXT")

    # Optional unique index: one email address maps to at most one person (excluding NULL/empty).
    # If the host SQLite is too old for partial indexes, ignore the error and rely on app-level checks.
    try:
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS people_email_unique
            ON people(email COLLATE NOCASE)
            WHERE email IS NOT NULL AND email <> ''
            """
        )
    except sqlite3.Error:
        pass

    existing_match_cols = _table_columns(conn, "matches")
    if "wl_applied" not in existing_match_cols:
        conn.execute("ALTER TABLE matches ADD COLUMN wl_applied INTEGER NOT NULL DEFAULT 0")

    conn.commit()

    _maybe_migrate_legacy_ratings(conn)
    _maybe_seed_players(conn)

    set_setting(conn, "last_startup_utc", datetime.now(tz=timezone.utc).isoformat())
    conn.commit()
