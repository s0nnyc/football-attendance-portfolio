import os
import html
import json
import math
import random
import re
import sqlite3
import secrets
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from flask import Flask, flash, g, has_app_context, jsonify, redirect, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

try:
    from football_attendance.backup import maybe_backup
    from football_attendance.config import (
        env_bool,
        get_app_timezone,
        get_app_timezone_name,
        get_branding,
        load_env,
        resolve_db_path,
    )
    from football_attendance.db import (
        get_db as _get_db,
        get_setting as _get_setting,
        init_db as _init_db,
        set_setting as _set_setting,
    )
    from football_attendance.dates import upcoming_friday, upcoming_friday_label
    from football_attendance.demo import seed_demo
    from football_attendance.pins import check_pin as _check_pin
    from football_attendance.reset import maybe_reset_attendance
    from football_attendance.season import list_seasons, season_table
except ModuleNotFoundError as exc:
    # When running `python app.py` from the repo root without `pip install -e .`,
    # the package isn't on sys.path. In some setups an empty/leftover
    # `football_attendance/` directory can also cause the error to surface as
    # `football_attendance.<submodule>` instead of `football_attendance`.
    if not (exc.name == "football_attendance" or (exc.name or "").startswith("football_attendance.")):
        raise
    # Support running `python app.py` without installing the package.
    src_dir = Path(__file__).resolve().parent / "src"
    if src_dir.exists():
        sys.path.insert(0, str(src_dir))
    from football_attendance.backup import maybe_backup
    from football_attendance.config import (
        env_bool,
        get_app_timezone,
        get_app_timezone_name,
        get_branding,
        load_env,
        resolve_db_path,
    )
    from football_attendance.db import (
        get_db as _get_db,
        get_setting as _get_setting,
        init_db as _init_db,
        set_setting as _set_setting,
    )
    from football_attendance.dates import upcoming_friday, upcoming_friday_label
    from football_attendance.demo import seed_demo
    from football_attendance.pins import check_pin as _check_pin
    from football_attendance.reset import maybe_reset_attendance
    from football_attendance.season import list_seasons, season_table

load_env()


DB_PATH = resolve_db_path()
MAX_ROSTER_YES = int(os.environ.get("MAX_ROSTER_YES", "16"))
BRANDING = get_branding()
ADMIN_IDLE_SECONDS = 5 * 60
PLAYER_ADD_IDLE_SECONDS = int(os.environ.get("PLAYER_ADD_IDLE_SECONDS", "300"))
PLAYER_ADD_MAX_ATTEMPTS = max(1, int(os.environ.get("PLAYER_ADD_MAX_ATTEMPTS", "5")))
PLAYER_ADD_LOCK_SECONDS = max(1, int(os.environ.get("PLAYER_ADD_LOCK_SECONDS", "900")))
BOARD_URL = "https://football.example.com/"  # what the example emails link to
SHOW_DEMO_BANNER = env_bool("SHOW_DEMO_BANNER", True)
BACKUP_KEEP = int(os.environ.get("BACKUP_KEEP", "30"))
CSRF_SESSION_KEY = "_csrf_token"
EVENT_PAGE_SIZE = max(10, int(os.environ.get("EVENT_PAGE_SIZE", "50")))

app = Flask(__name__)
SECRET_KEY = (os.environ.get("SECRET_KEY") or "").strip() or "dev-secret"
app.secret_key = SECRET_KEY
ADMIN_PIN = (os.environ.get("ADMIN_PIN") or "").strip() or "changeme"
PLAYER_ADD_PIN = ((os.environ.get("PLAYER_ADD_PIN") or "").strip() or ADMIN_PIN).strip()

if env_bool("TRUST_PROXY_HEADERS", False):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1, x_prefix=1)

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE=os.environ.get("SESSION_COOKIE_SAMESITE") or "Lax",
    SESSION_COOKIE_SECURE=env_bool("COOKIE_SECURE", False),
)

if env_bool("REQUIRE_SECRETS", False):
    if SECRET_KEY == "dev-secret":
        raise RuntimeError("SECRET_KEY must be set when REQUIRE_SECRETS=1")
    if ADMIN_PIN == "changeme":
        raise RuntimeError("ADMIN_PIN must be set when REQUIRE_SECRETS=1")


def csrf_token() -> str:
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def csrf_field() -> str:
    return f'<input type="hidden" name="{CSRF_SESSION_KEY}" value="{html.escape(csrf_token())}">'


def _csrf_failed_response():
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": False, "message": "Security token expired. Reload the page and try again.", "category": "error"}), 400
    flash("Security token expired. Reload the page and try again.", "error")
    return redirect(request.referrer or url_for("index"))


@app.context_processor
def _inject_branding():
    config = get_runtime_config()
    return {
        "page_title": config["page_title"],
        "hero_eyebrow": config["hero_eyebrow"],
        "hero_title": config["hero_title"],
        "hero_subtitle": config["hero_subtitle"],
        "show_demo_banner": SHOW_DEMO_BANNER,
        "csrf_token": csrf_token,
        "csrf_field": csrf_field,
    }


@app.context_processor
def _inject_layout_counts():
    back_href = get_back_href()
    hide_counts_endpoints = {
        "static",
        "matches",
        "players",
        "match_detail",
        "match_detail_panel",
        "event_history",
        "admin_page",
        "admin_roster",
        "admin_settings",
        "email_preview",
    }
    if request.endpoint in hide_counts_endpoints:
        return {"back_href": back_href}
    conn = get_db()
    counts = get_counts(conn)
    conn.close()
    return {
        "global_counts": counts,
        "back_href": back_href,
    }


@app.before_request
def _csrf_protect():
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    expected = session.get(CSRF_SESSION_KEY)
    submitted = (
        request.form.get(CSRF_SESSION_KEY)
        or request.headers.get("X-CSRF-Token")
        or request.headers.get("X-CSRFToken")
        or ""
    )
    if not expected or not secrets.compare_digest(str(expected), str(submitted)):
        return _csrf_failed_response()
    return None


@app.before_request
def _weekly_attendance_reset_hook():
    if request.endpoint == "static":
        return
    # Before the reset, so the copy still has last week's answers.
    maybe_backup(DB_PATH, keep=BACKUP_KEEP)
    maybe_reset_attendance(DB_PATH)


@app.route("/health")
def health():
    resp = jsonify({"ok": True, "time_utc": datetime.now(timezone.utc).isoformat()})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def get_db():
    """A connection that also closes at the end of the request if something fails before that."""
    conn = _get_db(DB_PATH)
    if has_app_context():
        g.setdefault("connections", []).append(conn)
    return conn


@app.teardown_appcontext
def _close_connections(error=None):
    # Closing rolls back anything that was not committed, so a failed request changes nothing.
    for conn in g.pop("connections", []):
        conn.close()


def get_setting(conn, key: str, default: str | None = None) -> str | None:
    value = _get_setting(conn, key)
    return default if value is None else value


def set_setting(conn, key: str, value: str) -> None:
    _set_setting(conn, key, value)


def _setting_key(name: str) -> str:
    return f"config.{name}"


def _runtime_config_defaults() -> dict:
    return {
        "page_title": BRANDING.page_title,
        "hero_eyebrow": BRANDING.hero_eyebrow,
        "hero_title": BRANDING.hero_title,
        "hero_subtitle": BRANDING.hero_subtitle,
        "max_roster_yes": str(MAX_ROSTER_YES),
    }


def get_runtime_config(conn=None) -> dict:
    defaults = _runtime_config_defaults()
    own_conn = conn is None
    if own_conn:
        conn = get_db()
    try:
        config = {}
        for key, default in defaults.items():
            value = get_setting(conn, _setting_key(key), default)
            config[key] = default if value is None else value
        config["max_roster_yes"] = str(max(1, min(99, int(float(config["max_roster_yes"])))))
        return config
    except (TypeError, ValueError, sqlite3.Error):
        return defaults
    finally:
        if own_conn:
            conn.close()


def get_runtime_max_roster_yes(conn) -> int:
    try:
        return max(1, min(99, int(float(get_runtime_config(conn)["max_roster_yes"]))))
    except (TypeError, ValueError):
        return MAX_ROSTER_YES


def get_db_backup_dir() -> Path:
    raw = (os.environ.get("DB_BACKUP_DIR") or "").strip()
    if raw:
        path = Path(raw)
        return path if path.is_absolute() else (Path(DB_PATH).resolve().parent / path)
    return Path(DB_PATH).resolve().parent / "backup_db"


def _safe_backup_label(label: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", (label or "manual").strip().lower()).strip("-")
    return cleaned[:50] or "manual"


def create_db_backup(label: str = "manual") -> Path:
    backup_dir = get_db_backup_dir()
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = backup_dir / f"{stamp}-{_safe_backup_label(label)}.db"
    source = sqlite3.connect(DB_PATH)
    try:
        dest = sqlite3.connect(path)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    return path


def list_db_backups(limit: int = 20) -> list[dict]:
    backup_dir = get_db_backup_dir()
    if not backup_dir.exists():
        return []
    items = []
    for path in backup_dir.glob("*.db"):
        if not path.is_file():
            continue
        stat = path.stat()
        items.append(
            {
                "name": path.name,
                "size_kb": max(1, round(stat.st_size / 1024)),
                "modified": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
                .astimezone(get_app_timezone())
                .strftime("%a %d %b, %H:%M")
                .replace(" 0", " "),
            }
        )
    return sorted(items, key=lambda item: item["name"], reverse=True)[:limit]


def restore_db_backup(filename: str) -> Path:
    name = Path(filename or "").name
    if not name or name != filename or not name.endswith(".db"):
        raise ValueError("Invalid backup name.")
    source_path = get_db_backup_dir() / name
    if not source_path.exists() or not source_path.is_file():
        raise FileNotFoundError("Backup file not found.")

    pre_restore = create_db_backup("pre-restore")
    source = sqlite3.connect(source_path)
    try:
        dest = sqlite3.connect(DB_PATH)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()

    # An older copy may lack newer columns, so upgrade it. Keep the list locked if it was.
    with closing(get_db()) as conn:
        locked = get_locked(conn)
    _init_db(DB_PATH)
    with closing(get_db()) as conn:
        set_locked(conn, locked)
        conn.commit()
    return pre_restore


EVENT_LIMIT = 50


def load_teams(conn) -> dict | None:
    try:
        teams = json.loads(get_setting(conn, "teams_json", "") or "null")
    except json.JSONDecodeError:
        return None
    return teams if isinstance(teams, dict) else None


def teams_are_outdated(conn, teams: dict | None) -> bool:
    """
    True when the teams were generated before the latest weekly reset, so they are last week's.

    They are kept rather than deleted so the admin can still record that match.
    """
    if not teams:
        return False
    try:
        generated_at = datetime.fromisoformat(teams.get("generated_at") or "")
        last_reset = datetime.fromisoformat(get_setting(conn, "attendance_last_reset") or "")
        return generated_at < last_reset
    except (TypeError, ValueError):
        return False


def save_teams(conn, teams: dict) -> None:
    dark, white = (
        round(sum(float(p.get("score") or 0) for p in teams[side]), 1)
        for side in ("team_dark", "team_white")
    )
    teams["totals"] = {"dark": dark, "white": white, "diff": round(abs(dark - white), 1)}
    # A new stamp marks these as different teams, so they can be emailed again.
    teams["generated_at"] = datetime.now(timezone.utc).isoformat()
    set_setting(conn, "teams_json", json.dumps(teams))


def teams_are_visible(conn, teams: dict | None) -> bool:
    """
    Players see teams once the organiser has sent them, until the next weekly reset.

    Teams saved before this setting existed have no `published_at` and were already visible.
    """
    return bool(teams) and bool(teams.get("published_at", True)) and not teams_are_outdated(conn, teams)


def recorded_match(conn, teams: dict | None):
    """The saved match these teams played, or None if no result has been recorded yet."""
    if not teams:
        return None
    for row in conn.execute(
        "SELECT id, match_date, winner, teams_json FROM matches ORDER BY id DESC LIMIT 5"
    ):
        if json.loads(row["teams_json"]).get("generated_at") == teams.get("generated_at"):
            return {k: row[k] for k in ("id", "match_date", "winner")}
    return None


def lineup_changes(conn, teams: dict) -> tuple[list[str], list[str]]:
    """Names that joined and left the confirmed players since the teams were made."""
    playing = {
        r["id"]: r["name"]
        for r in conn.execute(
            """
            SELECT p.id, p.name FROM people p JOIN attendance a ON a.person_id = p.id
            WHERE p.archived = 0 AND a.status = 'yes'
            """
        )
    }
    in_teams = {p["id"]: p["name"] for p in teams["team_dark"] + teams["team_white"]}
    joined = [name for pid, name in playing.items() if pid not in in_teams]
    left = [name for pid, name in in_teams.items() if pid not in playing]
    return sorted(joined), sorted(left)


def match_friday(teams: dict) -> str:
    """The Friday these teams were made for, as YYYY-MM-DD."""
    try:
        made = datetime.fromisoformat(teams.get("generated_at") or "")
    except ValueError:
        made = None
    return upcoming_friday(made).isoformat()


def get_week_step(conn, teams: dict | None) -> str:
    """Where the organiser is this week: open, closed, teams, sent or done."""
    if teams and not teams_are_outdated(conn, teams):
        if recorded_match(conn, teams):
            return "done"
        if get_locked(conn):
            return "sent" if teams.get("sent_stamp") == teams.get("generated_at") else "teams"
    return "closed" if get_locked(conn) else "open"


def _status_label(status: str | None, gk: bool) -> str:
    if status is None:
        return "0"
    if status == "yes":
        return "Y GK" if gk else "Y"
    if status == "no":
        return "N"
    if status == "wait":
        return "W"
    return status.upper()


def log_event(conn, actor: str, activity: str) -> None:
    conn.execute(
        "INSERT INTO events (created_at, actor, activity) VALUES (?, ?, ?)",
        (datetime.now(timezone.utc).isoformat(), actor, activity),
    )


def format_event_timestamp(ts: str) -> tuple[str, str]:
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return ts, ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    # Use the same configured timezone as the weekly reset, not the server timezone.
    local_dt = dt.astimezone(get_app_timezone())
    date_label = local_dt.strftime("%a %d %b").replace(" 0", " ")
    time_label = local_dt.strftime("%I:%M %p").lstrip("0").lower()
    return date_label, time_label


def get_recent_events(conn, limit: int = EVENT_LIMIT) -> list[dict]:
    rows = conn.execute(
        """
        SELECT created_at, actor, activity
        FROM events
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        {
            "date": date_label,
            "time": time_label,
            "actor": row["actor"],
            "activity": row["activity"],
        }
        for row in rows
        for (date_label, time_label) in (format_event_timestamp(row["created_at"]),)
    ]


def get_event_history(conn, query: str = "", page: int = 1, per_page: int = EVENT_PAGE_SIZE) -> dict:
    query = (query or "").strip()
    page = max(1, page)
    per_page = max(10, min(200, per_page))
    where = ""
    params: list = []
    if query:
        where = "WHERE actor LIKE ? OR activity LIKE ?"
        like = f"%{query}%"
        params.extend([like, like])

    total = conn.execute(f"SELECT COUNT(*) AS c FROM events {where}", params).fetchone()["c"]
    pages = max(1, (int(total or 0) + per_page - 1) // per_page)
    page = min(page, pages)
    offset = (page - 1) * per_page
    rows = conn.execute(
        f"""
        SELECT created_at, actor, activity
        FROM events
        {where}
        ORDER BY created_at DESC
        LIMIT ? OFFSET ?
        """,
        (*params, per_page, offset),
    ).fetchall()
    events = [
        {
            "date": date_label,
            "time": time_label,
            "actor": row["actor"],
            "activity": row["activity"],
        }
        for row in rows
        for (date_label, time_label) in (format_event_timestamp(row["created_at"]),)
    ]
    return {
        "events": events,
        "timezone_name": get_app_timezone_name(),
        "query": query,
        "page": page,
        "pages": pages,
        "total": int(total or 0),
        "per_page": per_page,
    }


def get_wait_positions(conn) -> dict[int, int]:
    """Place in line (from 1) of everyone waiting, by player id."""
    rows = conn.execute(
        """
        SELECT a.person_id
        FROM attendance a
        JOIN people p ON p.id = a.person_id
        WHERE a.status = 'wait' AND p.archived = 0
        ORDER BY a.waiting_since ASC, a.person_id ASC
        """
    ).fetchall()
    return {r["person_id"]: i for i, r in enumerate(rows, start=1)}


def promote_waitlist(conn) -> None:
    """Gives open spots to the people waiting longest."""
    yes_count = conn.execute(
        "SELECT COUNT(*) AS c FROM attendance WHERE status='yes'"
    ).fetchone()["c"]
    open_spots = max(0, get_runtime_max_roster_yes(conn) - yes_count)
    if open_spots == 0:
        return

    wait_rows = conn.execute(
        """
        SELECT a.person_id, p.name
        FROM attendance a
        JOIN people p ON p.id = a.person_id
        WHERE a.status = 'wait' AND p.archived = 0
        ORDER BY a.waiting_since ASC, a.person_id ASC
        LIMIT ?
        """,
        (open_spots,),
    ).fetchall()

    for row in wait_rows:
        conn.execute(
            "UPDATE attendance SET status='yes', gk=0, paid=0, gk_team=NULL, waiting_since=NULL WHERE person_id=?",
            (row["person_id"],),
        )
        log_event(conn, row["name"], "changed from W to Y")


def _now_utc_ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def _clear_player_add_session():
    session.pop("player_add_unlocked", None)
    session.pop("player_add_last_seen", None)


def _verify_pin(scope: str, expected: str) -> bool:
    """Checks the submitted PIN and flashes the reason when it is refused."""
    with closing(get_db()) as conn:
        ok, error = _check_pin(
            conn,
            scope,
            request.remote_addr or "unknown",
            request.form.get("pin", "").strip(),
            expected,
            max_attempts=PLAYER_ADD_MAX_ATTEMPTS,
            lock_seconds=PLAYER_ADD_LOCK_SECONDS,
        )
    if not ok:
        flash(error, "error")
    return ok


def is_player_add_unlocked(touch: bool = True, flash_on_expire: bool = False) -> bool:
    if not session.get("player_add_unlocked"):
        return False

    now = _now_utc_ts()
    last_seen = session.get("player_add_last_seen")
    try:
        last_seen_int = int(last_seen) if last_seen is not None else None
    except (TypeError, ValueError):
        last_seen_int = None

    if last_seen_int is None or (now - last_seen_int) > PLAYER_ADD_IDLE_SECONDS:
        _clear_player_add_session()
        if flash_on_expire:
            flash("Add-player unlock expired. Enter PIN again.", "error")
        return False

    if touch:
        session["player_add_last_seen"] = now
    return True


def is_admin():
    if not session.get("is_admin"):
        return False

    last_seen = session.get("admin_last_seen")
    now = _now_utc_ts()
    try:
        last_seen_int = int(last_seen) if last_seen is not None else None
    except (TypeError, ValueError):
        last_seen_int = None

    # If the session predates the timeout feature (no timestamp), force re-login.
    if last_seen_int is None:
        session.pop("is_admin", None)
        session.pop("admin_last_seen", None)
        flash("Admin session expired. Please log in again.", "error")
        return False

    if (now - last_seen_int) > ADMIN_IDLE_SECONDS:
        session.pop("is_admin", None)
        session.pop("admin_last_seen", None)
        flash("Admin session expired. Please log in again.", "error")
        return False

    session["admin_last_seen"] = now
    return True


def require_admin_redirect():
    if is_admin():
        return None
    flash("Admin access required.", "error")
    return redirect(url_for("admin_page"))


def get_counts(conn) -> dict:
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN a.status = 'yes' THEN 1 ELSE 0 END) AS yes_count,
            SUM(CASE WHEN a.status = 'wait' THEN 1 ELSE 0 END) AS wait_count,
            SUM(CASE WHEN a.status = 'no' THEN 1 ELSE 0 END) AS no_count
        FROM people p
        LEFT JOIN attendance a ON a.person_id = p.id
        WHERE p.archived = 0
        """
    ).fetchone()

    total = int(row["total"] or 0)
    yes_count = int(row["yes_count"] or 0)
    wait_count = int(row["wait_count"] or 0)
    no_count = int(row["no_count"] or 0)
    pending_count = max(0, total - yes_count - wait_count - no_count)
    spots_remaining = max(0, get_runtime_max_roster_yes(conn) - yes_count)
    return {
        "spots_remaining": spots_remaining,
        "yes": yes_count,
        "wait": wait_count,
        "no": no_count,
        "pending": pending_count,
    }


def get_back_href():
    endpoint = request.endpoint or ""
    if endpoint in {"admin_roster", "admin_settings", "email_preview"}:
        return url_for("admin_page")
    if endpoint in {"match_detail", "match_detail_panel"}:
        return url_for("matches")
    if endpoint in {"admin_page", "matches", "players", "event_history", "add_person"}:
        return url_for("index")
    return None


def _matchday_friday_label() -> str:
    return upcoming_friday_label()


def _build_teams_email(teams: dict) -> dict:
    date_label = _matchday_friday_label()
    subject = f"Teams are ready ({date_label})"

    dark = teams.get("team_dark") or []
    white = teams.get("team_white") or []

    def _text_team(label: str, players: list[dict]) -> str:
        lines = [f"{label}:"]
        for p in players:
            name = str(p.get("name") or "").strip()
            if not name:
                continue
            gk = " (GK)" if bool(p.get("gk")) else ""
            lines.append(f"- {name}{gk}")
        return "\n".join(lines)

    text = "\n".join(
        [
            f"Teams are locked in for {date_label}.",
            "",
            _text_team("DARK", dark),
            "",
            _text_team("WHITE", white),
            "",
            f"Board: {BOARD_URL}",
        ]
    )

    def _html_team(label: str, players: list[dict]) -> str:
        items = []
        for p in players:
            name = html.escape(str(p.get("name") or "").strip())
            if not name:
                continue
            gk = (
                ' <span style="font-weight:800;color:#5c2c00;">(GK)</span>'
                if bool(p.get("gk"))
                else ""
            )
            items.append(f'<li style="margin:2px 0;">{name}{gk}</li>')
        return (
            f'<div style="font-weight:900;margin:0 0 8px;font-size:14px;">{html.escape(label)}</div>'
            f'<ul style="margin:0 0 12px 18px;padding:0;color:#14163a;line-height:1.4;">'
            + "".join(items)
            + "</ul>"
        )

    app_url = html.escape(BOARD_URL)
    html_body = (
        "<!doctype html><html><head><meta charset=\"utf-8\" />"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />"
        "<title>Teams are ready</title></head>"
        "<body style=\"margin:0;background:#f6f7fc;color:#14163a;font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;padding:22px;\">"
        "<div style=\"max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #d9dcec;border-radius:16px;box-shadow:0 12px 30px rgba(20,22,58,.10);padding:18px;\">"
        "<div style=\"letter-spacing:.18em;text-transform:uppercase;font-size:12px;color:#565a7c;\">Friday matchday</div>"
        f"<h1 style=\"margin:8px 0 10px;font-size:22px;\">Teams are ready ({html.escape(date_label)})</h1>"
        "<p style=\"margin:0 0 14px;color:#565a7c;line-height:1.45;\">Roster is locked. Here are the teams:</p>"
        "<div style=\"display:block;margin:0 0 14px;padding:12px 14px;border-radius:12px;border:1px solid #d9dcec;background:#eef0f8;\">"
        + _html_team("DARK", dark)
        + _html_team("WHITE", white)
        + "</div>"
        "<p style=\"margin:0 0 16px;text-align:center;\">"
        f"<a href=\"{app_url}\" style=\"display:inline-block;padding:12px 16px;border-radius:999px;background:#14163a;color:#ffffff;text-decoration:none;font-weight:800;\">Open the board</a>"
        "</p>"
        "<div style=\"color:#565a7c;font-size:13px;line-height:1.4;text-align:center;\">If you can no longer attend, please reply back to this message (the board is locked).</div>"
        "</div></body></html>"
    )

    return {"subject": subject, "text": text, "html": html_body}


def _build_promoted_email(name: str) -> dict:
    date_label = _matchday_friday_label()
    text = "\n".join(
        [
            f"Hi {name},",
            "",
            f"A spot opened up and you're now playing on {date_label}.",
            "",
            f"If you can't make it, please change your answer to No: {BOARD_URL}",
        ]
    )
    html_body = (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;'
        'font-size:16px;line-height:1.5;color:#14163a;">'
        f"<p>Hi {html.escape(name)},</p>"
        f"<p>A spot opened up and <strong>you're now playing on {html.escape(date_label)}</strong>.</p>"
        "<p>If you can't make it, please "
        f'<a href="{html.escape(BOARD_URL)}">change your answer to No</a>.</p></div>'
    )
    return {"subject": f"You're in: a spot opened for {date_label}", "text": text, "html": html_body}


@app.route("/admin/email-preview")
def email_preview():
    """The emails the real app would send. This edition has no code that can send one."""
    gate = require_admin_redirect()
    if gate:
        return gate
    with closing(get_db()) as conn:
        teams = load_teams(conn)
        if not teams or teams_are_outdated(conn, teams):
            flash("Make teams first.", "error")
            return redirect(url_for("admin_page"))
        recipients = conn.execute(
            """
            SELECT p.name, COALESCE(p.email, '') AS email
            FROM people p
            JOIN attendance a ON a.person_id = p.id
            WHERE p.archived = 0 AND a.status = 'yes'
            ORDER BY p.name COLLATE NOCASE
            """
        ).fetchall()
    resp = app.make_response(
        render_template(
            "email_preview.html",
            recipients=recipients,
            teams_mail=_build_teams_email(teams),
            spot_mail=_build_promoted_email(recipients[0]["name"] if recipients else "Player"),
        )
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


def parse_friday_date(date_str: str | None):
    if not date_str:
        return None
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return None
    # Monday=0 ... Friday=4
    if d.weekday() != 4:
        return None
    return d


def balance_teams(players):
    # players: [{id,name,score,gk(bool)}]
    if len(players) <= 1:
        return players, []

    players = players[:]
    random.shuffle(players)

    gks = [p for p in players if p.get("gk")]
    others = [p for p in players if not p.get("gk")]
    random.shuffle(gks)
    random.shuffle(others)

    team1 = []
    team2 = []

    target1 = len(players) // 2
    target2 = len(players) - target1
    total_gks = sum(1 for p in players if p.get("gk"))

    # Try to split goalkeepers across teams first.
    if gks:
        team1.append(gks.pop())
    if gks and len(team2) < target2:
        team2.append(gks.pop())
    others.extend(gks)

    for p in others:
        if len(team1) < target1:
            team1.append(p)
        else:
            team2.append(p)

    def team_score(team):
        return sum(float(p.get("score") or 0) for p in team)

    def team_gk_count(team):
        return sum(1 for p in team if p.get("gk"))

    team1_score = team_score(team1)
    team2_score = team_score(team2)
    team1_gk = team_gk_count(team1)
    team2_gk = team_gk_count(team2)

    adjusted = True
    while adjusted:
        adjusted = False
        current_diff = abs(team1_score - team2_score)
        for i in range(len(team1)):
            for j in range(len(team2)):
                p1 = team1[i]
                p2 = team2[j]
                p1_is_gk = 1 if p1.get("gk") else 0
                p2_is_gk = 1 if p2.get("gk") else 0

                # Keep goalkeepers split when we have 2+ total GKs.
                if total_gks >= 2:
                    next_team1_gk = team1_gk - p1_is_gk + p2_is_gk
                    next_team2_gk = team2_gk - p2_is_gk + p1_is_gk
                    if next_team1_gk > 1 or next_team2_gk > 1:
                        continue

                temp_score1 = team1_score - float(p1.get("score") or 0) + float(p2.get("score") or 0)
                temp_score2 = team2_score - float(p2.get("score") or 0) + float(p1.get("score") or 0)
                new_diff = abs(temp_score1 - temp_score2)
                if new_diff < current_diff:
                    team1[i], team2[j] = team2[j], team1[i]
                    team1_score = temp_score1
                    team2_score = temp_score2
                    if total_gks >= 2:
                        team1_gk = team1_gk - p1_is_gk + p2_is_gk
                        team2_gk = team2_gk - p2_is_gk + p1_is_gk
                    current_diff = new_diff
                    adjusted = True

    return team1, team2


def get_locked(conn):
    cur = conn.execute("SELECT value FROM settings WHERE key='locked'")
    row = cur.fetchone()
    return row and row["value"] == "1"


def set_locked(conn, locked: bool):
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('locked', ?)",
        ("1" if locked else "0",),
    )


def get_board_state(conn) -> dict:
    """What the player page shows. Ratings stay out of it, because every visitor can read it."""
    wait_positions = get_wait_positions(conn)
    rows = conn.execute(
        """
        SELECT p.id, p.name, a.status, COALESCE(a.gk, 0) AS gk
        FROM people p
        LEFT JOIN attendance a ON a.person_id = p.id
        WHERE p.archived = 0
        ORDER BY p.name COLLATE NOCASE
        """
    ).fetchall()
    teams = load_teams(conn)
    if teams_are_visible(conn, teams):
        teams = {
            side: [{"id": p["id"], "name": p["name"], "gk": bool(p["gk"])} for p in teams[f"team_{side}"]]
            for side in ("dark", "white")
        }
    else:
        teams = None
    return {
        "max_players": get_runtime_max_roster_yes(conn),
        "locked": bool(get_locked(conn)),
        "counts": get_counts(conn),
        "people": [
            {
                "id": int(r["id"]),
                "name": r["name"],
                "status": r["status"],
                "gk": bool(r["gk"]),
                "wait_position": wait_positions.get(r["id"]),
            }
            for r in rows
        ],
        "teams": teams,
        "events": get_recent_events(conn),
    }


@app.route("/api/attendance-state")
def api_attendance_state():
    with closing(get_db()) as conn:
        resp = jsonify(get_board_state(conn))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/")
def index():
    with closing(get_db()) as conn:
        state = get_board_state(conn)
    friday = upcoming_friday()
    return render_template("index.html", state=state, matchday=f"{friday:%A} {friday.day} {friday:%B}")


@app.route("/update", methods=["POST"])
def update():
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    person_id = request.form.get("person_id", type=int)
    action = (request.form.get("action") or request.form.get("status") or "").strip().lower()
    wants_gk = request.form.get("gk") == "on"
    if action == "gk":
        status = "yes"
        wants_gk = True
    else:
        status = action
    gk_team = None

    conn = get_db()
    # Take the write lock before counting, so two people answering at the same moment
    # can't both get the last spot.
    conn.execute("BEGIN IMMEDIATE")

    def _finish(ok: bool, message: str, category: str = "success", code: int = 200, include_state: bool = False):
        if is_ajax:
            payload = {"ok": ok, "message": message, "category": category}
            if include_state:
                payload.update(get_board_state(conn))
            return jsonify(payload), code
        flash(message, category)
        return redirect(url_for("index"))

    locked = get_locked(conn)
    if locked:
        conn.close()
        return _finish(False, "List is locked. Ask admin to unlock.", "error", 409)

    if not person_id or status not in {"yes", "no", "clear"}:
        conn.close()
        return _finish(False, "Please choose your name and respond with Yes/No/GK/Clear.", "error", 400)

    row = conn.execute(
        "SELECT name, archived FROM people WHERE id=?",
        (person_id,),
    ).fetchone()
    if not row or row["archived"] == 1:
        conn.close()
        return _finish(False, "That player is not available. Ask admin to restore them.", "error", 404)

    person_name = row["name"]
    prev_row = conn.execute(
        "SELECT status, gk, COALESCE(paid, 0) AS paid FROM attendance WHERE person_id=?",
        (person_id,),
    ).fetchone()
    prev_status = prev_row["status"] if prev_row else None
    prev_gk = bool(prev_row["gk"]) if prev_row else False
    prev_paid = bool(prev_row["paid"]) if prev_row else False

    if status == "yes":
        yes_count = conn.execute(
            "SELECT COUNT(*) AS c FROM attendance WHERE status='yes' AND person_id != ?",
            (person_id,),
        ).fetchone()["c"]
        if yes_count >= get_runtime_max_roster_yes(conn):
            status = "wait"
            wants_gk = False
            gk_team = None

    if status == "clear":
        conn.execute(
            "INSERT OR IGNORE INTO attendance (person_id, status, gk, paid, gk_team) VALUES (?, NULL, 0, 0, NULL)",
            (person_id,),
        )
        conn.execute(
            "UPDATE attendance SET status=NULL, gk=0, paid=0, gk_team=NULL, waiting_since=NULL WHERE person_id=?",
            (person_id,),
        )
        if prev_status is not None or prev_gk:
            prev_label = _status_label(prev_status, prev_gk)
            new_label = _status_label(None, False)
            log_event(conn, person_name, f"changed from {prev_label} to {new_label}")
        promote_waitlist(conn)
        conn.commit()
        response = _finish(True, "Cleared.", "success", include_state=True)
        conn.close()
        return response

    if wants_gk and status != "yes":
        conn.close()
        return _finish(False, "GK can only be set when response is YES.", "error", 400)

    if wants_gk:
        gk_count = conn.execute(
            """
            SELECT COUNT(*) AS c
            FROM attendance a
            WHERE a.gk = 1 AND a.status = 'yes' AND a.person_id != ?
            """,
            (person_id,),
        ).fetchone()["c"]
        if gk_count >= 2:
            conn.close()
            return _finish(False, "Only two goalkeepers allowed.", "error", 409)

    conn.execute(
        "INSERT OR IGNORE INTO attendance (person_id, status, gk, paid, gk_team) VALUES (?, NULL, 0, 0, NULL)",
        (person_id,),
    )
    next_paid = 1 if (status == "yes" and prev_status == "yes" and prev_paid) else 0
    # Keep the original time when someone already waiting presses Y again.
    conn.execute(
        """
        UPDATE attendance
        SET status=?, gk=?, paid=?, gk_team=?,
            waiting_since = CASE WHEN ? = 'wait' THEN
                CASE WHEN status = 'wait' THEN waiting_since ELSE ? END
            END
        WHERE person_id=?
        """,
        (
            status,
            1 if wants_gk else 0,
            next_paid,
            gk_team,
            status,
            datetime.now(timezone.utc).isoformat(),
            person_id,
        ),
    )
    new_status = status
    new_gk = True if wants_gk else False
    if new_status != prev_status or new_gk != prev_gk:
        prev_label = _status_label(prev_status, prev_gk)
        new_label = _status_label(new_status, new_gk)
        log_event(conn, person_name, f"changed from {prev_label} to {new_label}")
    promote_waitlist(conn)
    conn.commit()
    if status == "yes":
        success_message = f"{person_name} has been added to the current roster."
    elif status == "wait":
        position = get_wait_positions(conn)[person_id]
        success_message = f"The squad is full. {person_name} is number {position} on the waiting list."
    else:
        success_message = f"{person_name} marked as not attending."
    response = _finish(True, success_message, "success", include_state=True)
    conn.close()
    return response


@app.route("/add", methods=["GET", "POST"])
@app.route("/add-player", methods=["GET", "POST"])
def add_person():
    unlocked = is_player_add_unlocked(touch=True, flash_on_expire=(request.method == "GET"))

    if request.method == "GET":
        return render_template(
            "add_person.html",
            unlocked=unlocked,
            player_add_idle_seconds=PLAYER_ADD_IDLE_SECONDS,
        )

    action = (request.form.get("action") or "add").strip().lower()

    if action == "unlock":
        if not _verify_pin("player_add", PLAYER_ADD_PIN):
            return redirect(url_for("add_person"))
        session["player_add_unlocked"] = True
        session["player_add_last_seen"] = _now_utc_ts()
        flash("Add-player unlocked.", "success")
        return redirect(url_for("add_person"))

    if action == "lock":
        _clear_player_add_session()
        flash("Add-player locked.", "success")
        return redirect(url_for("add_person"))

    if not is_player_add_unlocked(touch=True, flash_on_expire=True):
        flash("Unlock add-player first.", "error")
        return redirect(url_for("add_person"))

    name = (request.form.get("name") or "").strip()
    if not name:
        first_name = (request.form.get("first_name") or "").strip()
        surname = (
            (request.form.get("surname") or "")
            or (request.form.get("last_name") or "")
            or (request.form.get("last") or "")
        ).strip()
        if not first_name or not surname:
            flash("Name and surname are required.", "error")
            return redirect(url_for("add_person"))
        name = f"{first_name} {surname}".strip()

    # Normalize whitespace.
    name = " ".join(name.split())
    score = request.form.get("score", type=int)
    if not name:
        flash("Name is required.", "error")
        return redirect(url_for("add_person"))
    if score is None:
        flash("Rating is required.", "error")
        return redirect(url_for("add_person"))
    if score < 1 or score > 5:
        flash("Rating must be between 1 and 5.", "error")
        return redirect(url_for("add_person"))

    conn = get_db()
    exists = conn.execute(
        "SELECT 1 FROM people WHERE name = ? COLLATE NOCASE LIMIT 1",
        (name,),
    ).fetchone()
    if exists:
        conn.close()
        flash("Name already exists (possibly archived). Restore it from Admin → Manage roster.", "error")
        return redirect(url_for("add_person"))
    try:
        conn.execute("INSERT INTO people (name, score, wl) VALUES (?, ?, 0)", (name, score))
        log_event(conn, name, "joined roster")
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        flash("Name already exists.", "error")
        return redirect(url_for("add_person"))
    conn.close()
    flash("Player added.", "success")
    return redirect(url_for("index"))


@app.route("/admin", methods=["GET"])
def admin_page():
    conn = get_db()
    locked = get_locked(conn)
    if not is_admin():
        conn.close()
        if (request.args.get("expired") or "").strip() == "1":
            flash("Admin session expired. Please log in again.", "error")
        return render_template(
            "admin.html",
            is_admin=False,
            admin_idle_seconds=ADMIN_IDLE_SECONDS,
            locked=locked,
        )

    teams = load_teams(conn)
    teams_outdated = teams_are_outdated(conn, teams)
    backups = list_db_backups()
    rows = conn.execute(
        """
        SELECT
            p.id,
            p.name,
            a.status,
            a.gk,
            ROUND((COALESCE(p.wl, 0) * 0.2) + COALESCE(p.score, 0), 1) AS total_score
        FROM people p
        LEFT JOIN attendance a ON a.person_id = p.id
        WHERE p.archived = 0
        ORDER BY p.name COLLATE NOCASE
        """
    ).fetchall()
    counts = {"total": len(rows), **get_counts(conn)}
    wait_positions = get_wait_positions(conn)
    people = [{**dict(r), "wait_position": wait_positions.get(r["id"])} for r in rows]
    step = get_week_step(conn, teams)
    match = recorded_match(conn, teams)
    joined, left = lineup_changes(conn, teams) if step in {"teams", "sent"} else ([], [])
    conn.close()

    return render_template(
        "admin.html",
        is_admin=True,
        admin_idle_seconds=ADMIN_IDLE_SECONDS,
        locked=locked,
        people=people,
        teams=teams,
        teams_outdated=teams_outdated,
        counts=counts,
        step=step,
        match=match,
        match_date=match_friday(teams) if teams else None,
        lineup_joined=joined,
        lineup_left=left,
        backups=backups,
    )


@app.route("/admin/login", methods=["POST"])
def admin_login():
    if not _verify_pin("admin", ADMIN_PIN):
        return redirect(url_for("admin_page"))
    session["is_admin"] = True
    session["admin_last_seen"] = _now_utc_ts()
    flash("Admin unlocked.", "success")
    return redirect(url_for("admin_page"))


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    session.pop("is_admin", None)
    session.pop("admin_last_seen", None)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return ("", 204)
    flash("Logged out.", "success")
    return redirect(url_for("index"))


@app.route("/admin/settings", methods=["GET", "POST"])
def admin_settings():
    gate = require_admin_redirect()
    if gate:
        return gate

    conn = get_db()
    if request.method == "GET":
        config = get_runtime_config(conn)
        conn.close()
        return render_template(
            "admin_settings.html",
            config=config,
        )

    values = {
        "page_title": (request.form.get("page_title") or "").strip(),
        "hero_title": (request.form.get("hero_title") or "").strip(),
        "max_roster_yes": (request.form.get("max_roster_yes") or "").strip(),
    }

    if not values["page_title"] or not values["hero_title"]:
        conn.close()
        flash("Both names are required.", "error")
        return redirect(url_for("admin_settings"))

    try:
        max_roster = max(1, min(99, int(float(values["max_roster_yes"]))))
    except ValueError:
        conn.close()
        flash("Spots per match must be a number.", "error")
        return redirect(url_for("admin_settings"))

    values["max_roster_yes"] = str(max_roster)
    for key, value in values.items():
        set_setting(conn, _setting_key(key), value)
    log_event(conn, "Admin", "updated site settings")
    # Extra spots go to the people waiting. While sign-up is closed, reopening it does that.
    if not get_locked(conn):
        promote_waitlist(conn)
    conn.commit()
    conn.close()
    flash("Settings saved.", "success")
    return redirect(url_for("admin_settings"))


@app.route("/admin", methods=["POST"])
def admin_actions():
    action = request.form.get("action") or "update"

    gate = require_admin_redirect()
    if gate is not None:
        return gate

    if action == "backup_create":
        path = create_db_backup("manual")
        conn = get_db()
        log_event(conn, "Admin", f"created DB backup {path.name}")
        conn.commit()
        conn.close()
        flash(f"Backup created: {path.name}", "success")
        return redirect(url_for("admin_page"))

    if action == "backup_restore":
        backup_name = (request.form.get("backup_name") or "").strip()
        try:
            pre_restore = restore_db_backup(backup_name)
        except (ValueError, FileNotFoundError, sqlite3.Error) as exc:
            flash(f"Restore failed: {exc}", "error")
            return redirect(url_for("admin_page"))
        conn = get_db()
        log_event(conn, "Admin", f"restored DB backup {backup_name}")
        conn.commit()
        conn.close()
        flash(f"Backup restored. Safety backup before restore: {pre_restore.name}", "success")
        return redirect(url_for("admin_page"))

    with closing(get_db()) as conn:
        return _run_admin_action(conn, action)


def add_result_points(conn, teams: dict, winner: str, *, undo: bool = False) -> None:
    """+1 W/L for each winner and -1 for each loser. A draw changes nothing."""
    if winner not in {"dark", "white"}:
        return
    for side in ("dark", "white"):
        delta = 1 if side == winner else -1
        conn.executemany(
            "UPDATE people SET wl = wl + ? WHERE id = ?",
            [(-delta if undo else delta, p["id"]) for p in teams[f"team_{side}"]],
        )


def _run_admin_action(conn, action: str):
    if action == "lock":
        set_locked(conn, True)
        flash("Sign-up closed.", "success")
    elif action == "unlock":
        set_locked(conn, False)
        # Spots freed while the list was locked go to the people waiting.
        promote_waitlist(conn)
        conn.commit()
        flash("Sign-up reopened.", "success")
    elif action == "clear":
        backup_path = create_db_backup("before-clear-roster")
        had_teams = bool(get_setting(conn, "teams_json", ""))
        conn.execute("UPDATE attendance SET status=NULL, gk=0, paid=0, gk_team=NULL, waiting_since=NULL")
        set_setting(conn, "teams_json", "")
        log_event(conn, "Admin", f"cleared roster (backup {backup_path.name})")
        if had_teams:
            log_event(conn, "Admin", "cleared teams")
        flash(f"Attendance cleared. Backup created: {backup_path.name}", "success")
    elif action == "teams_generate":
        yes_players = conn.execute(
            """
            SELECT
                p.id AS id,
                p.name AS name,
                a.gk AS gk,
                ((p.wl * 0.2) + p.score) AS score
            FROM people p
            JOIN attendance a ON a.person_id = p.id
            WHERE p.archived = 0 AND a.status = 'yes'
            """
        ).fetchall()

        players = [
            {"id": r["id"], "name": r["name"], "gk": bool(r["gk"]), "score": float(r["score"] or 0)}
            for r in yes_players
        ]
        if len(players) < 2:
            flash("Need at least 2 YES players to generate teams.", "error")
        else:
            team_dark, team_white = balance_teams(players)
            teams_payload = {"team_dark": team_dark, "team_white": team_white, "published_at": None}
            save_teams(conn, teams_payload)
            log_event(conn, "Admin", "generated teams")
            flash(
                f"Teams generated. Diff: {teams_payload['totals']['diff']:.1f}",
                "success",
            )
    elif action == "teams_swap":
        teams = load_teams(conn)
        if not teams or teams_are_outdated(conn, teams):
            flash("Make teams first.", "error")
            return redirect(url_for("admin_page"))
        if recorded_match(conn, teams):
            flash("The result is already saved. Undo it first to change the teams.", "error")
            return redirect(url_for("admin_page"))
        dark, white = teams["team_dark"], teams["team_white"]
        dark_id = request.form.get("dark_id", type=int)
        white_id = request.form.get("white_id", type=int)
        d = next((i for i, p in enumerate(dark) if p["id"] == dark_id), None)
        w = next((i for i, p in enumerate(white) if p["id"] == white_id), None)
        if d is None or w is None:
            flash("Pick one player from each team to swap.", "error")
            return redirect(url_for("admin_page"))
        dark[d], white[w] = white[w], dark[d]
        save_teams(conn, teams)
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            conn.commit()
            return jsonify({"teams": teams, "step": get_week_step(conn, teams)})
        flash(
            f"Swapped {white[w]['name']} and {dark[d]['name']}. Diff: {teams['totals']['diff']:.1f}",
            "success",
        )
    elif action == "teams_clear":
        backup_path = create_db_backup("before-clear-teams")
        set_setting(conn, "teams_json", "")
        log_event(conn, "Admin", f"cleared teams (backup {backup_path.name})")
        flash(f"Teams cleared. Backup created: {backup_path.name}", "success")
    elif action == "email_roster":
        if not get_locked(conn):
            flash("Close sign-up before sending the teams.", "error")
            return redirect(url_for("admin_page"))
        teams = load_teams(conn)
        if not teams:
            flash("Make teams first.", "error")
            return redirect(url_for("admin_page"))
        if teams_are_outdated(conn, teams):
            flash("These are last week's teams. Make new teams first.", "error")
            return redirect(url_for("admin_page"))
        teams["published_at"] = datetime.now(timezone.utc).isoformat()
        teams["sent_stamp"] = teams.get("generated_at")
        set_setting(conn, "teams_json", json.dumps(teams))
        log_event(conn, "Admin", "sent the teams (demo, no email)")
        flash("Teams are on the board. The demo sends no email, but you can preview it.", "success")
    elif action == "match_record":
        match_date = parse_friday_date(request.form.get("match_date"))
        winner = (request.form.get("winner") or "").strip().lower()
        if not match_date:
            flash("Pick a Friday date (YYYY-MM-DD).", "error")
            return redirect(url_for("admin_page"))
        if winner not in {"dark", "white", "draw"}:
            flash("Pick a winner: DARK, WHITE, or DRAW.", "error")
            return redirect(url_for("admin_page"))

        # Lock first, so a double click can't save the result twice.
        conn.execute("BEGIN IMMEDIATE")
        teams = load_teams(conn)
        if not teams:
            flash("Make teams first.", "error")
            return redirect(url_for("admin_page"))
        if recorded_match(conn, teams):
            flash("The result is already saved.", "error")
            return redirect(url_for("admin_page"))

        active_roster = conn.execute(
            """
            SELECT p.id, p.name, a.status, a.gk, COALESCE(a.paid, 0) AS paid
            FROM people p
            LEFT JOIN attendance a ON a.person_id = p.id
            WHERE p.archived = 0
            ORDER BY p.name COLLATE NOCASE
            """
        ).fetchall()
        roster_payload = [
            {
                "id": r["id"],
                "name": r["name"],
                "status": r["status"],
                "gk": bool(r["gk"] or 0),
                "paid": bool(r["paid"] or 0),
            }
            for r in active_roster
        ]
        if teams_are_outdated(conn, teams):
            # The weekly reset has cleared that week's answers, so only the teams still say who played.
            roster_payload = [
                {"id": p["id"], "name": p["name"], "status": "yes", "gk": bool(p["gk"]), "paid": False}
                for p in teams["team_dark"] + teams["team_white"]
            ]

        try:
            conn.execute(
                """
                INSERT INTO matches (match_date, winner, roster_json, teams_json, created_at, wl_applied)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    match_date.isoformat(),
                    winner,
                    json.dumps(roster_payload),
                    json.dumps(teams),
                    datetime.now(timezone.utc).isoformat(),
                    0 if winner == "draw" else 1,
                ),
            )
            log_event(conn, "Admin", "recorded match history")
            add_result_points(conn, teams, winner)
            flash("Result saved. Win/loss scores are updated.", "success")
        except sqlite3.IntegrityError:
            flash("That match date already exists in history.", "error")
            return redirect(url_for("admin_page"))
    elif action == "match_undo":
        conn.execute("BEGIN IMMEDIATE")
        match = recorded_match(conn, load_teams(conn))
        # Only the match on the admin page, so an old form can't remove another week's result.
        if not match or match["id"] != request.form.get("match_id", type=int):
            flash("That result can't be undone here.", "error")
            return redirect(url_for("admin_page"))
        row = conn.execute(
            "SELECT teams_json, wl_applied FROM matches WHERE id=?", (match["id"],)
        ).fetchone()
        if row["wl_applied"]:
            add_result_points(conn, json.loads(row["teams_json"]), match["winner"], undo=True)
        conn.execute("DELETE FROM matches WHERE id=?", (match["id"],))
        log_event(conn, "Admin", "undid the match result")
        flash("Result removed. Win/loss scores are back to what they were.", "success")
    elif action == "match_apply_wl":
        match_id = request.form.get("match_id", type=int)
        if not match_id:
            flash("Missing match.", "error")
            return redirect(url_for("matches"))

        # Lock first, so a double click can't apply the points twice.
        conn.execute("BEGIN IMMEDIATE")
        match_row = conn.execute(
            "SELECT id, winner, teams_json, wl_applied FROM matches WHERE id=?",
            (match_id,),
        ).fetchone()
        if not match_row:
            flash("Match not found.", "error")
            return redirect(url_for("matches"))
        if match_row["wl_applied"] == 1:
            flash("W/L already applied for this match.", "error")
            return redirect(url_for("matches"))

        teams = json.loads(match_row["teams_json"])
        winner = (match_row["winner"] or "").lower()
        if winner == "draw":
            flash("Draw. W/L not applicable.", "error")
            return redirect(url_for("matches"))
        if winner not in {"dark", "white"}:
            flash("Invalid winner on match record.", "error")
            return redirect(url_for("matches"))

        add_result_points(conn, teams, winner)
        conn.execute("UPDATE matches SET wl_applied=1 WHERE id=?", (match_id,))
        log_event(conn, "Admin", "applied W/L points")
        conn.commit()
        flash("W/L updated for this match.", "success")
    conn.commit()
    if action == "match_apply_wl":
        return redirect(url_for("matches"))
    return redirect(url_for("admin_page"))


@app.route("/matches")
def matches():
    with closing(get_db()) as conn:
        rows = conn.execute(
            """
            SELECT id, match_date, winner, wl_applied
            FROM matches
            ORDER BY match_date DESC
            """
        ).fetchall()
    return render_template("matches.html", matches=rows)


@app.route("/players")
def players():
    """Everyone's season: matches played, won, drawn and lost, and the points that gave them."""
    with closing(get_db()) as conn:
        seasons = list_seasons(conn)
        season = request.args.get("season", type=int)
        if season not in seasons:
            season = seasons[0] if seasons else None
        table = season_table(conn, season) if season else []
    return render_template("players.html", seasons=seasons, season=season, season_table=table)


@app.route("/events")
def event_history():
    page = request.args.get("page", type=int) or 1
    query = request.args.get("q", "")
    conn = get_db()
    history = get_event_history(conn, query=query, page=page)
    conn.close()
    return render_template("events.html", **history)


def _load_match(match_id: int) -> dict | None:
    """Template variables for one match, or None if it doesn't exist."""
    with closing(get_db()) as conn:
        row = conn.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
    if not row:
        return None
    return {
        "match": {k: row[k] for k in ("id", "match_date", "winner", "created_at", "wl_applied")},
        "teams": json.loads(row["teams_json"]),
    }


@app.route("/matches/<int:match_id>")
def match_detail(match_id: int):
    data = _load_match(match_id)
    if data is None:
        flash("Match not found.", "error")
        return redirect(url_for("matches"))
    return render_template("match_detail.html", **data)


@app.route("/matches/<int:match_id>/panel")
def match_detail_panel(match_id: int):
    data = _load_match(match_id)
    if data is None:
        return ("Match not found.", 404)
    return render_template("_match_detail_panel.html", **data)


@app.route("/admin/roster", methods=["GET", "POST"])
def admin_roster():
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if is_ajax and not is_admin():
        return jsonify({"ok": False, "message": "Not saved: please log in again."}), 401
    gate = require_admin_redirect()
    if gate:
        return gate

    def normalize_sort(sort_key: str | None, sort_dir: str | None):
        sort_key = (sort_key or "name").lower()
        sort_dir = (sort_dir or "asc").lower()
        sort_dir = "desc" if sort_dir == "desc" else "asc"
        allowed = {"name", "wl", "points", "rating", "total"}
        if sort_key not in allowed:
            sort_key = "name"
        return sort_key, sort_dir

    def normalize_email(value: str | None) -> str | None:
        email = (value or "").strip()
        if not email:
            return None
        email = email.lower()
        if " " in email or email.count("@") != 1:
            raise ValueError
        at = email.rfind("@")
        if at <= 0 or at >= (len(email) - 1):
            raise ValueError
        if "." not in email[at + 1 :]:
            raise ValueError
        return email

    if request.method == "GET":
        sort_key, sort_dir = normalize_sort(request.args.get("sort"), request.args.get("dir"))

        sort_columns = {
            "name": "name COLLATE NOCASE",
            "wl": "wl",
            "points": "points",
            "total": "total_score",
            "rating": "score",
        }
        order_primary = sort_columns.get(sort_key, sort_columns["name"])
        order_clause = f"{order_primary} {sort_dir.upper()}, name COLLATE NOCASE ASC"

        conn = get_db()
        people = conn.execute(
            f"""
            SELECT
                id,
                name,
                email,
                score,
                wl,
                (wl * 0.2) AS points,
                ((wl * 0.2) + score) AS total_score
            FROM people
            WHERE archived = 0
            ORDER BY {order_clause}
            """
        ).fetchall()
        archived_people = conn.execute(
            """
            SELECT
                id,
                name,
                email,
                score,
                wl,
                (wl * 0.2) AS points,
                ((wl * 0.2) + score) AS total_score
            FROM people
            WHERE archived = 1
            ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
        conn.close()
        return render_template(
            "admin_roster.html",
            people=people,
            archived_people=archived_people,
            sort=sort_key,
            dir=sort_dir,
            admin_idle_seconds=ADMIN_IDLE_SECONDS,
        )

    action = request.form.get("action")
    sort_key, sort_dir = normalize_sort(request.form.get("sort"), request.form.get("dir"))
    conn = get_db()

    if action == "add":
        name = request.form.get("name", "").strip()
        try:
            email = normalize_email(request.form.get("email"))
        except ValueError:
            conn.close()
            flash("Email looks invalid.", "error")
            return redirect(url_for("admin_roster", sort=sort_key, dir=sort_dir))
        score = request.form.get("score", type=int)
        wl = request.form.get("wl", type=int)
        if not name:
            conn.close()
            flash("Name is required.", "error")
            return redirect(url_for("admin_roster"))
        if score is None:
            score = 3
        if score < 1 or score > 5:
            conn.close()
            flash("Rating must be between 1 and 5.", "error")
            return redirect(url_for("admin_roster"))
        exists = conn.execute(
            "SELECT 1 FROM people WHERE name = ? COLLATE NOCASE LIMIT 1",
            (name,),
        ).fetchone()
        if exists:
            conn.close()
            flash("Name already exists (possibly archived). Restore it below instead.", "error")
            return redirect(url_for("admin_roster", sort=sort_key, dir=sort_dir))
        if email:
            existing_email = conn.execute(
                "SELECT 1 FROM people WHERE email = ? COLLATE NOCASE LIMIT 1",
                (email,),
            ).fetchone()
            if existing_email:
                conn.close()
                flash("Email already belongs to another player.", "error")
                return redirect(url_for("admin_roster", sort=sort_key, dir=sort_dir))
        try:
            conn.execute(
                """
                INSERT INTO people (name, email, score, wl)
                VALUES (?, ?, ?, ?)
                """,
                (name, email, score, wl or 0),
            )
            conn.commit()
            flash("Player added.", "success")
        except sqlite3.IntegrityError:
            flash("Name already exists.", "error")

    elif action == "update":

        def _reject(message: str, code: int):
            conn.close()
            if is_ajax:
                return jsonify({"ok": False, "message": message}), code
            flash(message, "error")
            return redirect(url_for("admin_roster", sort=sort_key, dir=sort_dir))

        person_id = request.form.get("person_id", type=int)
        name = request.form.get("name", "").strip()
        try:
            email = normalize_email(request.form.get("email"))
        except ValueError:
            return _reject("Email looks invalid.", 400)
        score = request.form.get("score", type=int)
        # W/L is stored as a decimal, so the form sends "4.0", which type=int can't read.
        wl = request.form.get("wl", type=float)
        if not person_id or not name:
            return _reject("Name is required.", 400)
        if score is None or score < 1 or score > 5:
            return _reject("Rating must be between 1 and 5.", 400)
        if wl is None or not math.isfinite(wl):
            return _reject("W/L must be a number.", 400)
        if email:
            existing_email = conn.execute(
                "SELECT 1 FROM people WHERE email = ? COLLATE NOCASE AND id != ? LIMIT 1",
                (email, person_id),
            ).fetchone()
            if existing_email:
                return _reject("Email already belongs to another player.", 409)
        try:
            conn.execute(
                "UPDATE people SET name=?, email=?, score=?, wl=? WHERE id=?",
                (name, email, score, wl, person_id),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            return _reject("Name already exists.", 409)
        if is_ajax:
            conn.close()
            points = wl * 0.2
            return jsonify(
                {"ok": True, "points": round(points, 1), "total_score": round(points + score, 1)}
            )
        flash("Player updated.", "success")

    elif action == "archive":
        person_id = request.form.get("person_id", type=int)
        if person_id:
            create_db_backup("before-archive-player")
            conn.execute("UPDATE people SET archived=1 WHERE id=?", (person_id,))
            conn.execute("DELETE FROM attendance WHERE person_id=?", (person_id,))
            # While the list is locked nobody moves; unlocking promotes them instead.
            if not get_locked(conn):
                promote_waitlist(conn)
            conn.commit()
            flash("Player archived.", "success")

    elif action == "restore":
        person_id = request.form.get("person_id", type=int)
        if person_id:
            conn.execute("UPDATE people SET archived=0 WHERE id=?", (person_id,))
            conn.commit()
            flash("Player restored.", "success")

    elif action == "purge":
        person_id = request.form.get("person_id", type=int)
        row = conn.execute("SELECT archived FROM people WHERE id=?", (person_id,)).fetchone()
        if not row or row["archived"] != 1:
            flash("Only archived players can be deleted.", "error")
        # Being logged in is not enough here: this is the one action that can't be undone.
        elif _verify_pin("admin", ADMIN_PIN):
            create_db_backup("before-delete-player")
            conn.execute("DELETE FROM attendance WHERE person_id=?", (person_id,))
            conn.execute("DELETE FROM people WHERE id=?", (person_id,))
            conn.commit()
            flash("Player deleted permanently.", "success")

    conn.close()
    return redirect(url_for("admin_roster", sort=sort_key, dir=sort_dir))


_init_db(DB_PATH)
seed_demo(DB_PATH)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)))
