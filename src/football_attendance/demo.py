"""Seed a new portfolio database with explicit, fictional CSV fixtures."""

import csv

from .config import APP_DIR
from .db import get_db, get_setting, set_setting


def seed_demo(db_path: str) -> None:
    conn = get_db(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        if get_setting(conn, "demo_seeded") == "1":
            return
        if conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]:
            return
        with (APP_DIR / "fixtures" / "demo_players.csv").open(encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source):
                person_id = conn.execute(
                    "INSERT INTO people (name, email, score) VALUES (?, ?, ?)",
                    (row["name"], row["email"], int(row["score"])),
                ).lastrowid
                conn.execute(
                    "INSERT INTO attendance (person_id, status, gk, paid) VALUES (?, ?, ?, ?)",
                    (person_id, row["status"] or None, int(row["gk"]), int(row["paid"])),
                )
        set_setting(conn, "demo_seeded", "1")
        conn.commit()
    finally:
        conn.close()
