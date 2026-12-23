import json

import pytest

import app as app_module
from test_app import make_teams_a_week_old


@pytest.fixture
def act(admin):
    def post(action, **data):
        page = admin.post("/admin", data={"action": action, **data}, follow_redirects=True)
        return page.get_data(as_text=True)

    return post


@pytest.fixture
def teams(query):
    def load():
        return json.loads(query("SELECT value FROM settings WHERE key='teams_json'")[0]["value"])

    return load


@pytest.fixture
def two_playing(admin, add_players, respond):
    ids = add_players("Ann", "Bob")
    for person_id in ids:
        respond(person_id, "yes")
    return ids


def scores(query):
    return {r["name"]: r["wl"] for r in query("SELECT name, wl FROM people")}


# --- waiting list ------------------------------------------------------------


def test_waiting_players_see_their_place_in_line(client, add_players, respond):
    *playing, zoe, ann = add_players("B", "C", "D", "Zoe", "Ann")
    for person_id in playing:
        respond(person_id, "yes")
    respond(zoe, "yes")
    answer = respond(ann, "yes").get_json()
    assert "number 2 on the waiting list" in answer["message"]
    assert {p["name"]: p["wait_position"] for p in answer["people"]}["Ann"] == 2
    page = client.get("/").get_data(as_text=True)
    assert page.index("1. Zoe") < page.index("2. Ann")


# --- the organiser's week ----------------------------------------------------


def test_the_admin_page_leads_through_the_week(act, admin, two_playing):
    assert "Close sign-up" in admin.get("/admin").get_data(as_text=True)
    assert "Make teams" in act("lock")
    assert "Check the teams, then send them" in act("teams_generate")
    assert "Teams are out. Who won?" in act("email_roster")
    page = act("match_record", match_date="2026-04-03", winner="dark")
    assert "Dark won on 2026-04-03" in page
    assert "Undo result" in page


def test_players_see_teams_only_once_sent(act, admin, two_playing):
    act("lock")
    act("teams_generate")
    assert "Balanced teams" not in admin.get("/").get_data(as_text=True)
    act("email_roster")
    assert "Balanced teams" in admin.get("/").get_data(as_text=True)


def test_teams_saved_by_the_previous_version_stay_visible(act, admin, two_playing, teams, query):
    act("teams_generate")
    old = teams()
    del old["published_at"]
    query("UPDATE settings SET value=? WHERE key='teams_json'", (json.dumps(old),))
    assert "Balanced teams" in admin.get("/").get_data(as_text=True)


def test_swapping_updates_totals_and_lets_the_new_teams_be_sent(act, two_playing, teams, query):
    query("UPDATE people SET score=5 WHERE name='Ann'")
    act("lock")
    act("teams_generate")
    act("email_roster")
    before = teams()
    page = act(
        "teams_swap", dark_id=before["team_dark"][0]["id"], white_id=before["team_white"][0]["id"]
    )
    after = teams()
    assert after["team_dark"] == before["team_white"]
    assert after["totals"]["dark"] == before["totals"]["white"]
    assert "Players still need an email with these teams" in page
    assert "Teams are out. Who won?" in act("email_roster")


def test_swap_needs_one_player_from_each_team(act, two_playing, teams):
    act("teams_generate")
    before = teams()
    dark_id = before["team_dark"][0]["id"]
    for data in ({}, {"dark_id": dark_id}, {"dark_id": dark_id, "white_id": dark_id}):
        assert "Pick one player from each team" in act("teams_swap", **data)
    assert teams() == before


def test_a_changed_line_up_is_pointed_out(act, add_players, respond, two_playing):
    (cid,) = add_players("Cid")
    act("lock")
    act("teams_generate")
    act("unlock")
    respond(two_playing[0], "no")
    respond(cid, "yes")
    page = act("lock")
    assert "New: Cid." in page
    assert "Out: Ann." in page


def test_result_updates_scores_once_and_can_be_undone(act, two_playing, teams, query):
    act("teams_generate")
    winner = teams()["team_white"][0]["name"]
    for _ in range(2):
        act("match_record", match_date="2026-04-03", winner="white")
    assert scores(query)[winner] == 1
    assert sorted(scores(query).values()) == [-1, 1]

    match_id = query("SELECT id FROM matches")[0]["id"]
    act("match_undo", match_id=match_id + 1)
    assert len(query("SELECT id FROM matches")) == 1
    act("match_undo", match_id=match_id)
    assert set(scores(query).values()) == {0}
    assert query("SELECT id FROM matches") == []

    act("match_record", match_date="2026-04-03", winner="draw")
    assert set(scores(query).values()) == {0}


def test_a_date_already_used_changes_no_scores(act, two_playing, query):
    act("teams_generate")
    act("match_record", match_date="2026-04-03", winner="draw")
    act("teams_generate")
    assert "already exists" in act("match_record", match_date="2026-04-03", winner="dark")
    assert set(scores(query).values()) == {0}


def test_last_weeks_result_can_be_saved_late(act, admin, two_playing, query):
    act("teams_generate")
    make_teams_a_week_old(query)
    query("DELETE FROM attendance")  # as the weekly reset does
    page = admin.get("/admin").get_data(as_text=True)
    assert "Last week&#39;s match has no result yet" in page or "Last week's match has no result yet" in page
    assert "Close sign-up" in page
    page = act("match_record", match_date="2026-04-03", winner="dark")
    assert "has no result yet" not in page
    (match,) = query("SELECT roster_json FROM matches")
    assert sorted(p["name"] for p in json.loads(match["roster_json"]) if p["status"] == "yes") == ["Ann", "Bob"]


@pytest.mark.parametrize(
    ("made", "friday"),
    [
        ("2026-04-02T18:00:00+00:00", "2026-04-03"),  # Thursday
        ("2026-04-03T18:00:00+00:00", "2026-04-03"),  # Friday
        ("2026-04-04T08:00:00+00:00", "2026-04-10"),  # Saturday
    ],
)
def test_match_date_is_filled_in(made, friday):
    assert app_module.match_friday({"generated_at": made}) == friday


# --- season results ----------------------------------------------------------


def test_season_table_counts_each_year_separately(admin, add_players, query):
    ann, bob = add_players("Ann", "Bob")

    def played(date, winner, counted=1):
        side = lambda i, n: [{"id": i, "name": n, "gk": False, "score": 3}]  # noqa: E731
        teams = {"team_dark": side(ann, "Ann"), "team_white": side(bob, "Bob"), "totals": {}}
        query(
            "INSERT INTO matches (match_date, winner, roster_json, teams_json, created_at, wl_applied) VALUES (?,?,'[]',?,'',?)",
            (date, winner, json.dumps(teams), counted),
        )

    played("2025-10-03", "white")
    played("2026-04-03", "dark")
    played("2026-04-10", "dark")
    played("2026-04-17", "draw", 0)
    played("2026-04-24", "dark", 0)  # recorded, but its points were never given out
    query("UPDATE people SET name='Anna' WHERE id=?", (ann,))

    conn = app_module.get_db()
    table = app_module.season_table(conn, 2026)
    conn.close()
    assert table == [
        {"name": "Anna", "played": 4, "won": 3, "drawn": 1, "lost": 0, "points": 0.4},
        {"name": "Bob", "played": 4, "won": 0, "drawn": 1, "lost": 3, "points": -0.4},
    ]
    assert "Players in 2026" in admin.get("/players").get_data(as_text=True)
    assert "Players in 2025" in admin.get("/players?season=2025").get_data(as_text=True)
    assert "Players in 2026" in admin.get("/players?season=1999").get_data(as_text=True)


def test_a_dragged_swap_is_saved_without_a_page_load(act, admin, two_playing, teams):
    act("lock")
    act("teams_generate")
    before = teams()
    swap = {"action": "teams_swap", "dark_id": before["team_dark"][0]["id"], "white_id": before["team_white"][0]["id"]}
    answer = admin.post("/admin", data=swap, headers={"X-Requested-With": "XMLHttpRequest"}).get_json()
    assert answer["step"] == "teams"
    assert answer["teams"] == teams()
    assert teams()["team_dark"][0]["id"] == before["team_white"][0]["id"]


def test_players_never_receive_ratings(act, admin, two_playing, respond):
    act("lock")
    act("teams_generate")
    act("email_roster")
    page = admin.get("/").get_data(as_text=True)
    state = json.loads(page.split('id="board-state" type="application/json">')[1].split("</script>")[0])
    assert {tuple(p) for side in ("dark", "white") for p in state["teams"][side]} == {("gk", "id", "name")}
    assert "score" not in json.dumps(state)


def test_more_spots_in_settings_go_to_the_waiting_list(admin, add_players, respond, query):
    people = add_players("A", "B")
    settings = {"page_title": "T", "hero_title": "H", "max_roster_yes": "1"}
    admin.post("/admin/settings", data=settings)
    for person_id in people:
        respond(person_id, "yes")
    admin.post("/admin/settings", data={**settings, "max_roster_yes": "2"})
    assert [r["status"] for r in query("SELECT status FROM attendance")] == ["yes", "yes"]
