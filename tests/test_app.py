import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import app as app_module
from football_attendance import db as db_module
from football_attendance.backup import backup_dir, maybe_backup

XHR = {"X-Requested-With": "XMLHttpRequest"}


def status_of(query, person_id):
    rows = query("SELECT status FROM attendance WHERE person_id=?", (person_id,))
    return rows[0]["status"] if rows else None


def make_teams_a_week_old(query):
    """Same situation as opening the app on Wednesday with last Friday's teams saved."""
    next_reset = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    query("UPDATE settings SET value=? WHERE key='attendance_last_reset'", (next_reset,))


# --- pages -------------------------------------------------------------------


def test_pages_load(admin, add_players, respond):
    for person_id in add_players("Ann", "Bob"):
        respond(person_id, "yes")
    admin.post("/admin", data={"action": "teams_generate"})
    admin.post("/admin", data={"action": "match_record", "match_date": "2026-01-02", "winner": "dark"})
    for url in (
        "/", "/admin", "/admin/roster", "/matches", "/matches/1", "/players",
        "/matches/1/panel", "/add-player", "/health", "/admin/email-preview", "/events",
        "/admin/settings", "/api/attendance-state",
    ):
        assert admin.get(url).status_code == 200, url


# --- sign-up and waiting list ------------------------------------------------


def test_waiting_list_is_first_come_first_served(add_players, respond, query):
    a, b, c, early_id, late_id = add_players("A", "B", "C", "D", "E")
    for person_id in (a, b, c):
        respond(person_id, "yes")
    respond(late_id, "yes")  # joins the waiting list first, despite the higher id
    respond(early_id, "yes")
    respond(late_id, "yes")  # pressing Y again must not cost them their place

    respond(a, "no")

    assert status_of(query, late_id) == "yes"
    assert status_of(query, early_id) == "wait"


def test_archiving_a_confirmed_player_promotes_the_next_in_line(admin, add_players, respond, query):
    a, b, c, d = add_players("A", "B", "C", "D")
    for person_id in (a, b, c, d):
        respond(person_id, "yes")
    admin.post("/admin/roster", data={"action": "archive", "person_id": a})
    assert status_of(query, d) == "yes"


def test_archiving_while_locked_waits_for_unlock(admin, add_players, respond, query):
    a, b, c, d = add_players("A", "B", "C", "D")
    for person_id in (a, b, c, d):
        respond(person_id, "yes")
    admin.post("/admin", data={"action": "lock"})
    admin.post("/admin/roster", data={"action": "archive", "person_id": a})
    assert status_of(query, d) == "wait"
    admin.post("/admin", data={"action": "unlock"})
    assert status_of(query, d) == "yes"


def test_only_two_goalkeepers(add_players, respond):
    a, b, c = add_players("A", "B", "C")
    assert respond(a, "gk").status_code == 200
    assert respond(b, "gk").status_code == 200
    assert respond(c, "gk").status_code == 409


def test_locked_list_rejects_changes(admin, add_players, respond):
    (a,) = add_players("A")
    admin.post("/admin", data={"action": "lock"})
    assert respond(a, "yes").status_code == 409


# --- roster editing ----------------------------------------------------------


def roster_form(client, person_id):
    """The values a browser would submit for one player's row."""
    page = client.get("/admin/roster").get_data(as_text=True)
    row = next(
        f for f in re.findall(r"<form.*?</form>", page, re.S)
        if f'name="person_id" value="{person_id}"' in f
    )
    fields = {}
    for tag in re.findall(r"<input[^>]*>", row):
        fields[re.search(r'name="([^"]*)"', tag)[1]] = re.search(r'value="([^"]*)"', tag)[1]
    return fields


def test_editing_a_player_keeps_their_win_loss_score(admin, add_players, query):
    (a,) = add_players("A")
    query("UPDATE people SET wl=4 WHERE id=?", (a,))
    form = roster_form(admin, a)
    admin.post("/admin/roster", data={**form, "action": "update", "email": "new@example.com"}, headers=XHR)
    row = query("SELECT email, wl FROM people WHERE id=?", (a,))[0]
    assert row == {"email": "new@example.com", "wl": 4}


def test_unreadable_win_loss_score_is_rejected(admin, add_players, query):
    (a,) = add_players("A")
    query("UPDATE people SET wl=4 WHERE id=?", (a,))
    for bad in ("", "abc", "nan"):
        res = admin.post(
            "/admin/roster",
            data={"action": "update", "person_id": a, "name": "A", "score": 3, "wl": bad},
            headers=XHR,
        )
        assert res.status_code == 400
    assert query("SELECT wl FROM people WHERE id=?", (a,))[0]["wl"] == 4


def test_autosave_reports_why_it_failed(admin, add_players):
    a, _ = add_players("A", "B")
    data = {"action": "update", "person_id": a, "name": "A", "score": 3, "wl": 0}
    for change, code in (({"email": "nope"}, 400), ({"email": "b@example.com"}, 409), ({"name": "B"}, 409)):
        res = admin.post("/admin/roster", data={**data, **change}, headers=XHR)
        assert res.status_code == code
        assert res.get_json()["message"]


def test_autosave_reports_an_expired_login(client, add_players):
    (a,) = add_players("A")
    res = client.post("/admin/roster", data={"action": "update", "person_id": a}, headers=XHR)
    assert res.status_code == 401
    assert res.get_json()["ok"] is False


def test_delete_confirmation_survives_an_apostrophe(admin, query):
    query("INSERT INTO people (name, archived) VALUES (?, 1)", ("Pat O'Brien",))
    page = admin.get("/admin/roster").get_data(as_text=True)
    assert "O&#39;Brien? This cannot" not in page
    assert r"O\u0027Brien? This cannot" in page


# --- teams, emails and results -----------------------------------------------


def test_last_weeks_teams_are_hidden_and_not_sent_again(admin, add_players, respond, query):
    for person_id in add_players("Ann", "Bob"):
        respond(person_id, "yes")
    admin.post("/admin", data={"action": "teams_generate"})
    admin.post("/admin", data={"action": "lock"})
    admin.post("/admin", data={"action": "email_roster"})
    assert "Balanced teams" in admin.get("/").get_data(as_text=True)

    make_teams_a_week_old(query)

    assert "Balanced teams" not in admin.get("/").get_data(as_text=True)
    page = admin.post("/admin", data={"action": "email_roster"}, follow_redirects=True)
    assert "last week" in page.get_data(as_text=True)
    # The result can still be entered late.
    admin.post("/admin", data={"action": "match_record", "match_date": "2026-01-02", "winner": "dark"})
    assert len(query("SELECT id FROM matches")) == 1


def test_win_loss_points_apply_once(admin, add_players, respond, query):
    for person_id in add_players("Ann", "Bob"):
        respond(person_id, "yes")
    admin.post("/admin", data={"action": "teams_generate"})
    admin.post("/admin", data={"action": "match_record", "match_date": "2026-01-02", "winner": "dark"})
    for _ in range(2):
        admin.post("/admin", data={"action": "match_apply_wl", "match_id": 1})
    assert sorted(r["wl"] for r in query("SELECT wl FROM people")) == [-1, 1]


def test_balanced_teams_split_goalkeepers_and_everyone_plays():
    players = [{"id": i, "name": str(i), "score": 1 + i % 5, "gk": i < 2} for i in range(11)]
    for _ in range(50):
        dark, white = app_module.balance_teams(players)
        assert sorted(p["id"] for p in dark + white) == list(range(11))
        assert abs(len(dark) - len(white)) == 1
        assert sum(p["gk"] for p in dark) == sum(p["gk"] for p in white) == 1


# --- weekly reset and restarts -----------------------------------------------


def test_weekly_reset_clears_answers_once(client, add_players, respond, query):
    (a,) = add_players("A")
    respond(a, "yes")
    client.get("/")
    assert status_of(query, a) == "yes"
    query("UPDATE settings SET value='2020-01-01T10:00:00+00:00' WHERE key='attendance_last_reset'")
    client.get("/")
    assert status_of(query, a) is None


def test_only_a_server_reboot_reopens_a_locked_list(db_path, query, monkeypatch):
    def locked():
        return query("SELECT value FROM settings WHERE key='locked'")[0]["value"]

    monkeypatch.setattr(db_module, "_boot_id", lambda: "boot-1")
    db_module.init_db(db_path)
    query("UPDATE settings SET value='1' WHERE key='locked'")
    db_module.init_db(db_path)  # app process restarted, same boot
    assert locked() == "1"
    monkeypatch.setattr(db_module, "_boot_id", lambda: "boot-2")
    db_module.init_db(db_path)
    assert locked() == "0"


def test_upgrading_an_existing_database_keeps_its_data(tmp_path):
    path = str(tmp_path / "old.db")
    conn = db_module.get_db(path)
    conn.executescript(
        """
        CREATE TABLE people (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
            email TEXT, score INTEGER NOT NULL DEFAULT 3, solo REAL NOT NULL DEFAULT 0,
            wl REAL NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE attendance (person_id INTEGER PRIMARY KEY, status TEXT,
            gk INTEGER NOT NULL DEFAULT 0, paid INTEGER NOT NULL DEFAULT 0, gk_team TEXT);
        INSERT INTO people (name, wl) VALUES ('Ann', 2);
        INSERT INTO attendance (person_id, status) VALUES (1, 'wait');
        """
    )
    conn.close()
    db_module.init_db(path)
    conn = db_module.get_db(path)
    row = conn.execute(
        "SELECT p.name, p.wl, a.status, a.waiting_since FROM people p JOIN attendance a ON a.person_id=p.id"
    ).fetchone()
    conn.close()
    assert tuple(row) == ("Ann", 2, "wait", None)


# --- PINs --------------------------------------------------------------------


def test_wrong_pins_lock_out_even_with_a_new_browser(db_path):
    logins = (
        ("/admin/login", {}, "1111", "is_admin"),
        ("/add-player", {"action": "unlock"}, "3333", "player_add_unlocked"),
    )
    for url, extra, pin, flag in logins:
        for _ in range(5):
            app_module.app.test_client().post(url, data={**extra, "pin": "wrong"})
        fresh = app_module.app.test_client()
        fresh.post(url, data={**extra, "pin": pin})
        with fresh.session_transaction() as session:
            assert flag not in session, url


def test_lockout_ends_and_a_correct_pin_resets_the_count(client, query):
    def logged_in(pin):
        client.post("/admin/logout")
        client.post("/admin/login", data={"pin": pin})
        with client.session_transaction() as session:
            return bool(session.get("is_admin"))

    for _ in range(4):
        assert not logged_in("wrong")
    assert logged_in("1111")
    for _ in range(4):
        assert not logged_in("wrong")
    assert logged_in("1111")
    for _ in range(5):
        logged_in("wrong")
    assert not logged_in("1111")
    query("UPDATE pin_attempts SET locked_until = locked_until - 1000, last_failed = last_failed - 1000")
    assert logged_in("1111")


def test_admin_actions_need_a_login(client, query):
    client.post("/admin", data={"action": "lock"})
    client.post("/admin", data={"action": "lock", "pin": "1111"})
    assert query("SELECT value FROM settings WHERE key='locked'")[0]["value"] == "0"


def test_deleting_forever_needs_an_archived_player_and_the_pin(admin, add_players, query):
    (alice,) = add_players("Alice")

    def purge(pin):
        admin.post("/admin/roster", data={"action": "purge", "person_id": alice, "pin": pin})
        return query("SELECT COUNT(*) AS c FROM people")[0]["c"] == 0

    assert not purge("1111")  # still active
    admin.post("/admin/roster", data={"action": "archive", "person_id": alice})
    assert not purge("")
    assert not purge("9999")
    assert purge("1111")


def test_guessing_the_pin_on_delete_locks_out(admin, add_players, query):
    (alice,) = add_players("Alice")
    admin.post("/admin/roster", data={"action": "archive", "person_id": alice})
    for pin in ["0"] * 5 + ["1111"]:
        admin.post("/admin/roster", data={"action": "purge", "person_id": alice, "pin": pin})
    assert query("SELECT COUNT(*) AS c FROM people")[0]["c"] == 1


def test_daily_backup_is_made_before_the_reset_and_can_be_restored(
    client, db_path, add_players, respond, query
):
    (alice,) = add_players("Alice")
    respond(alice, "yes")
    folder = backup_dir(db_path)
    for copy in folder.iterdir():
        copy.unlink()
    query("DELETE FROM settings WHERE key='attendance_last_reset'")

    client.get("/health")
    assert query("SELECT * FROM attendance") == []
    query("DELETE FROM people")
    client.get("/health")  # must not overwrite today's good copy

    (copy,) = folder.iterdir()
    with closing(sqlite3.connect(copy)) as conn:
        assert conn.execute(
            "SELECT name, status FROM people JOIN attendance ON person_id = id"
        ).fetchall() == [("Alice", "yes")]


def test_old_backups_are_removed(db_path):
    folder = backup_dir(db_path)
    folder.mkdir()
    for day in range(1, 6):
        (folder / f"attendance-2020-01-0{day}.db").touch()
    maybe_backup(db_path, keep=3)
    names = sorted(f.name for f in folder.iterdir())
    assert names[:2] == ["attendance-2020-01-04.db", "attendance-2020-01-05.db"]
    assert len(names) == 3


def test_a_failed_backup_does_not_break_the_page(client, db_path):
    folder = backup_dir(db_path)
    for copy in folder.iterdir():
        copy.unlink()
    folder.rmdir()
    folder.write_text("in the way")
    assert client.get("/").status_code == 200


# --- forms, settings and manual backups --------------------------------------


def test_forms_without_the_security_token_are_refused(add_players, client, query):
    (a,) = add_players("A")
    client.get("/")
    client.post("/update", data={"person_id": a, "action": "yes"}, csrf=False)
    assert query("SELECT * FROM attendance") == []


def test_every_form_sends_the_security_token(admin, add_players):
    a, _ = add_players("A", "B")
    admin.post("/admin/roster", data={"action": "archive", "person_id": a})
    admin.post("/admin", data={"action": "backup_create"})
    for url in ("/admin", "/admin/roster", "/admin/settings", "/add-player"):
        html = admin.get(url).get_data(as_text=True)
        forms = re.findall(r"<form\b[^>]*method=.post.*?</form>", html, re.S | re.I)
        assert forms, url
        assert all(app_module.CSRF_SESSION_KEY in form for form in forms), url


def test_roster_size_setting_applies_to_sign_up(admin, add_players, respond, query):
    a, b = add_players("A", "B")
    settings = {
        "page_title": "T", "hero_title": "H", "max_roster_yes": "1",
    }
    admin.post("/admin/settings", data=settings)
    respond(a, "yes")
    respond(b, "yes")
    assert (status_of(query, a), status_of(query, b)) == ("yes", "wait")


def test_restoring_a_backup_from_before_an_upgrade(admin, add_players, respond, query, db_path):
    (a,) = add_players("A")
    admin.post("/admin", data={"action": "lock"})
    admin.post("/admin", data={"action": "backup_create"})
    (backup,) = app_module.get_db_backup_dir().glob("*.db")
    with closing(sqlite3.connect(backup)) as conn:
        conn.execute("ALTER TABLE attendance DROP COLUMN waiting_since")
        conn.execute("DROP TABLE pin_attempts")
        conn.execute("DELETE FROM settings WHERE key='last_boot_id'")
        conn.commit()
    query("DELETE FROM people")

    admin.post("/admin", data={"action": "backup_restore", "backup_name": backup.name})

    assert query("SELECT name FROM people") == [{"name": "A"}]
    assert query("SELECT value FROM settings WHERE key='locked'") == [{"value": "1"}]
    admin.post("/admin", data={"action": "unlock"})
    respond(a, "yes")
    assert status_of(query, a) == "yes"
