"""Fills a new demo database with made-up players, this week's answers and a short season."""

import csv
import json
from contextlib import closing
from datetime import datetime, time, timedelta, timezone

from .config import APP_DIR, get_app_timezone
from .dates import upcoming_friday
from .db import get_db, get_setting, set_setting
from .season import WL_POINT

RESULTS = ("dark", "white", "dark", "draw", "white", "dark", "dark", "white")  # oldest first
PLAYERS_PER_MATCH = 16


def seed_demo(db_path: str) -> None:
    """Does nothing when the database already has players or was seeded before."""
    with closing(get_db(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if get_setting(conn, "demo_seeded") == "1":
            return
        if conn.execute("SELECT 1 FROM people LIMIT 1").fetchone():
            return
        now = datetime.now(timezone.utc)
        players = _add_players(conn, now)
        _add_season(conn, players)
        set_setting(conn, "demo_seeded", "1")
        conn.commit()


def _add_event(conn, when: datetime, actor: str, activity: str) -> None:
    conn.execute(
        "INSERT INTO events (created_at, actor, activity) VALUES (?, ?, ?)",
        (when.astimezone(timezone.utc).isoformat(), actor, activity),
    )


def _add_players(conn, now: datetime) -> list[dict]:
    with (APP_DIR / "fixtures" / "demo_players.csv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    players = []
    for i, row in enumerate(rows):
        status, gk = row["status"] or None, row["gk"] == "1"
        person_id = conn.execute(
            "INSERT INTO people (name, email, score) VALUES (?, ?, ?)",
            (row["name"], row["email"], int(row["score"])),
        ).lastrowid
        conn.execute(
            "INSERT INTO attendance (person_id, status, gk) VALUES (?, ?, ?)", (person_id, status, int(gk))
        )
        if status:
            answer = {"yes": "Y GK" if gk else "Y", "no": "N"}[status]
            _add_event(conn, now - timedelta(minutes=17 * (len(rows) - i)), row["name"], f"changed from 0 to {answer}")
        players.append({"id": person_id, "name": row["name"], "gk": gk, "score": int(row["score"]), "wl": 0})
    return players


def _add_season(conn, players: list[dict]) -> None:
    """One match on each of the last Fridays, with the win/loss scores they lead to."""
    for i, winner in enumerate(RESULTS):
        friday = upcoming_friday() - timedelta(weeks=len(RESULTS) - i)
        kick_off = datetime.combine(friday, time(18), get_app_timezone())
        resting = {players[(i * 5 + k * 3) % len(players)]["id"] for k in range(len(players) - PLAYERS_PER_MATCH)}
        lineup = [
            {"id": p["id"], "name": p["name"], "gk": p["gk"], "score": round(p["score"] + p["wl"] * WL_POINT, 1)}
            for p in players
            if p["id"] not in resting
        ]
        # Keepers first, then strongest first, dealt out 1-2-2-1 so the teams come out even.
        lineup.sort(key=lambda p: (not p["gk"], -p["score"], p["name"]))
        teams = {
            "team_dark": [p for k, p in enumerate(lineup) if k % 4 in (0, 3)],
            "team_white": [p for k, p in enumerate(lineup) if k % 4 in (1, 2)],
        }
        dark, white = (round(sum(p["score"] for p in teams[side]), 1) for side in ("team_dark", "team_white"))
        made = (kick_off - timedelta(hours=6)).astimezone(timezone.utc).isoformat()
        teams |= {
            "totals": {"dark": dark, "white": white, "diff": round(abs(dark - white), 1)},
            "generated_at": made,
            "published_at": made,
            "sent_stamp": made,
        }
        playing = {p["id"] for p in lineup}
        roster = [
            {"id": p["id"], "name": p["name"], "status": "yes" if p["id"] in playing else "no", "gk": p["gk"], "paid": False}
            for p in players
        ]
        saved = kick_off + timedelta(hours=2)
        conn.execute(
            """
            INSERT INTO matches (match_date, winner, roster_json, teams_json, created_at, wl_applied)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                friday.isoformat(),
                winner,
                json.dumps(roster),
                json.dumps(teams),
                saved.astimezone(timezone.utc).isoformat(),
                int(winner != "draw"),
            ),
        )
        _add_event(conn, saved, "Admin", "recorded match history")
        if winner != "draw":
            winners = {p["id"] for p in teams[f"team_{winner}"]}
            for p in players:
                if p["id"] in playing:
                    p["wl"] += 1 if p["id"] in winners else -1
    conn.executemany("UPDATE people SET wl = ? WHERE id = ?", [(p["wl"], p["id"]) for p in players])
