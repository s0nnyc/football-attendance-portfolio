"""Season results, worked out from the recorded matches."""

import json

WL_POINT = 0.2  # what one win adds to a player's strength, and one loss takes away


def list_seasons(conn) -> list[int]:
    """Years with at least one recorded match, newest first. The winter break splits seasons."""
    rows = conn.execute("SELECT DISTINCT substr(match_date, 1, 4) AS y FROM matches ORDER BY y DESC")
    return [int(r["y"]) for r in rows]


def season_table(conn, year: int) -> list[dict]:
    """Played, won, drawn, lost and added points for everyone who played that year, most points first."""
    # Current names, so a renamed player keeps one row. Deleted players keep their old name.
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM people")}
    table: dict[int, dict] = {}
    matches = conn.execute(
        "SELECT winner, wl_applied, teams_json FROM matches WHERE substr(match_date, 1, 4) = ?", (str(year),)
    )
    for match in matches:
        teams = json.loads(match["teams_json"])
        for side in ("dark", "white"):
            for player in teams.get(f"team_{side}", []):
                row = table.setdefault(
                    player["id"],
                    {
                        "name": names.get(player["id"], player["name"]),
                        "played": 0,
                        "won": 0,
                        "drawn": 0,
                        "lost": 0,
                        "points": 0,
                    },
                )
                row["played"] += 1
                if match["winner"] == "draw":
                    row["drawn"] += 1
                    continue
                won = match["winner"] == side
                row["won" if won else "lost"] += 1
                if match["wl_applied"]:
                    row["points"] += 1 if won else -1
    for row in table.values():
        row["points"] = round(row["points"] * WL_POINT, 1)
    return sorted(table.values(), key=lambda r: (-r["points"], -r["won"], r["name"].lower()))
