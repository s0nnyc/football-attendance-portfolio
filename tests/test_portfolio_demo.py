"""What makes this edition safe to publish and fun to try, plus rules under pressure."""

import re
import socket
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, get_ident

import pytest

import app as app_module
from conftest import ROOT
from football_attendance import db as db_module
from football_attendance.demo import seed_demo


@pytest.fixture
def demo(client, db_path, query):
    seed_demo(db_path)
    query("INSERT OR REPLACE INTO settings VALUES ('config.max_roster_yes', '16')")
    return client


# --- demo data -----------------------------------------------------------------


def test_the_demo_starts_one_player_short_of_a_full_squad(demo, db_path, query):
    seed_demo(db_path)  # a second start adds nothing
    assert demo.get("/api/attendance-state").json["counts"] == {
        "spots_remaining": 1, "yes": 15, "wait": 0, "no": 2, "pending": 3,
    }
    assert all(p["email"].endswith("@example.com") for p in query("SELECT email FROM people"))


def test_the_sample_season_adds_up(demo, query):
    matches = query("SELECT match_date, winner FROM matches ORDER BY match_date")
    assert len(matches) == 8
    assert sum(p["wl"] for p in query("SELECT wl FROM people")) == 0
    for path in ("/matches", "/matches/1", "/players", "/events"):
        assert demo.get(path).status_code == 200


def test_clearing_the_players_does_not_bring_the_sample_back(demo, db_path, query):
    query("DELETE FROM people")
    seed_demo(db_path)
    assert query("SELECT * FROM people") == []


# --- nothing leaves the demo -----------------------------------------------------


def test_sending_teams_never_opens_a_connection(demo, monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("Unexpected network connection")

    monkeypatch.setattr(socket, "socket", blocked)
    demo.post("/admin/login", data={"pin": "1111"})
    for action in ("lock", "teams_generate", "email_roster"):
        demo.post("/admin", data={"action": action})
    page = demo.get("/admin/email-preview")
    assert page.headers["Cache-Control"] == "no-store"
    text = page.get_data(as_text=True)
    assert "15 recipients" in text
    assert "gus.glove@example.com" in text
    assert text.count('sandbox=""') == 2


def test_the_preview_needs_a_login_and_teams(client):
    assert client.get("/admin/email-preview").status_code == 302
    client.post("/admin/login", data={"pin": "1111"})
    assert client.get("/admin/email-preview").status_code == 302


def test_every_address_in_the_repository_is_an_example():
    skip = {".git", ".venv", "venv", "_site", "node_modules", "backups", "backup_db"}
    for path in ROOT.rglob("*"):
        if not path.is_file() or skip & set(path.relative_to(ROOT).parts):
            continue
        if path.suffix not in {".py", ".html", ".js", ".mjs", ".css", ".md", ".csv", ".yml", ".toml", ".txt", ".example"}:
            continue
        for address in re.findall(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", path.read_text(encoding="utf-8")):
            assert address.endswith("@example.com"), f"{address} in {path}"


# --- two people at the same moment --------------------------------------------------


def run_together(monkeypatch, *calls):
    """Runs the calls at once, each with its own browser and all connected before any goes on."""
    barrier = Barrier(len(calls))
    connect = app_module._get_db
    waited = set()

    def connect_together(path):
        conn = connect(path)
        if get_ident() not in waited:
            waited.add(get_ident())
            barrier.wait(timeout=5)
        return conn

    monkeypatch.setattr(app_module, "_get_db", connect_together)
    with ThreadPoolExecutor(len(calls)) as pool:
        results = [f.result() for f in [pool.submit(call) for call in calls]]
    monkeypatch.setattr(app_module, "_get_db", connect)
    return results


def new_browser(admin=False):
    browser = app_module.app.test_client()
    if admin:
        browser.post("/admin/login", data={"pin": "1111"})
    return browser


def test_the_last_spot_goes_to_one_person_only(demo, query, monkeypatch):
    ids = [r["person_id"] for r in query("SELECT person_id FROM attendance WHERE status IS NULL LIMIT 2")]
    browsers = [new_browser(), new_browser()]
    run_together(
        monkeypatch,
        *(lambda b=b, i=i: b.post("/update", data={"person_id": i, "action": "yes"}) for b, i in zip(browsers, ids)),
    )
    counts = demo.get("/api/attendance-state").json["counts"]
    assert (counts["yes"], counts["wait"]) == (16, 1)


def test_a_result_saved_twice_at_once_counts_once(demo, query, monkeypatch):
    query("UPDATE people SET wl = 0")
    browsers = [new_browser(admin=True), new_browser(admin=True)]
    browsers[0].post("/admin", data={"action": "teams_generate"})
    result = {"action": "match_record", "match_date": "2020-01-03", "winner": "dark"}
    run_together(monkeypatch, *(lambda b=b: b.post("/admin", data=result) for b in browsers))
    assert len(query("SELECT id FROM matches WHERE match_date='2020-01-03'")) == 1
    assert {abs(p["wl"]) for p in query("SELECT wl FROM people")} == {0, 1}


# --- failures leave nothing half done -------------------------------------------------


def test_a_crash_while_signing_up_saves_nothing_and_closes_the_database(demo, query, monkeypatch):
    connections = []
    connect = app_module._get_db

    def tracked(path):
        connections.append(connect(path))
        return connections[-1]

    def crash(*args):
        raise RuntimeError("simulated failure")

    (player,) = query("SELECT person_id FROM attendance WHERE status IS NULL LIMIT 1")
    answer = {"person_id": player["person_id"], "action": "yes"}
    with monkeypatch.context() as patch:
        patch.setattr(app_module, "_get_db", tracked)
        patch.setattr(app_module, "log_event", crash)
        assert demo.post("/update", data=answer).status_code == 500
    assert connections
    for conn in connections:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
    assert query("SELECT status FROM attendance WHERE person_id=?", (player["person_id"],))[0]["status"] is None
    assert demo.post("/update", data=answer).status_code == 302


def test_a_failed_start_closes_the_database(tmp_path, monkeypatch):
    conn = db_module.get_db(str(tmp_path / "new.db"))
    monkeypatch.setattr(db_module, "get_db", lambda path: conn)

    def crash(conn):
        raise RuntimeError("seed failure")

    monkeypatch.setattr(db_module, "_maybe_seed_players", crash)
    with pytest.raises(RuntimeError, match="seed failure"):
        db_module.init_db(str(tmp_path / "new.db"))
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
