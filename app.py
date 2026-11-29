import os
import html
import json
import random
import re
import sqlite3
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from werkzeug.middleware.proxy_fix import ProxyFix

try:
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
    from football_attendance.reset import maybe_reset_attendance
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
    from football_attendance.reset import maybe_reset_attendance

load_env()


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


DB_PATH = resolve_db_path()
MAX_ROSTER_YES = int(os.environ.get("MAX_ROSTER_YES", "16"))
MATCH_FEE_EUR = max(0.0, _env_float("MATCH_FEE_EUR", 5.0))
BRANDING = get_branding()
BOARD_URL = "http://127.0.0.1:5000/"
ADMIN_IDLE_SECONDS = 5 * 60
PLAYER_ADD_IDLE_SECONDS = int(os.environ.get("PLAYER_ADD_IDLE_SECONDS", "300"))
PLAYER_ADD_MAX_ATTEMPTS = max(1, int(os.environ.get("PLAYER_ADD_MAX_ATTEMPTS", "5")))
PLAYER_ADD_LOCK_SECONDS = max(1, int(os.environ.get("PLAYER_ADD_LOCK_SECONDS", "900")))
CSRF_SESSION_KEY = "_csrf_token"
EVENT_PAGE_SIZE = max(10, int(os.environ.get("EVENT_PAGE_SIZE", "50")))

app = Flask(__name__)
SECRET_KEY = (os.environ.get("SECRET_KEY") or "").strip() or "dev-secret"
app.secret_key = SECRET_KEY
ADMIN_PIN = (os.environ.get("ADMIN_PIN") or "").strip() or "changeme"
FINANCE_PIN = ((os.environ.get("FINANCE_PIN") or "").strip() or ADMIN_PIN).strip()
PLAYER_ADD_PIN = ((os.environ.get("PLAYER_ADD_PIN") or "").strip() or ADMIN_PIN).strip()
if env_bool("TRUST_PROXY_HEADERS", False):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1, x_prefix=1)

if env_bool("COOKIE_SECURE", False):
    app.config.update(
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE=os.environ.get("SESSION_COOKIE_SAMESITE", "Lax"),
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
        "csrf_token": csrf_token,
        "csrf_field": csrf_field,
    }


@app.context_processor
def _inject_layout_counts():
    back_href = get_back_href()
    hide_counts_endpoints = {
        "static",
        "matches",
        "match_detail",
        "match_detail_panel",
        "event_history",
        "finance_page",
        "admin_page",
        "admin_roster",
        "admin_settings",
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
    maybe_reset_attendance(DB_PATH)





@app.route("/health", methods=["GET"])
def health():
    response = jsonify({"ok": True, "time_utc": datetime.now(timezone.utc).isoformat()})
    response.headers["Cache-Control"] = "no-store"
    return response


def get_db():
    return _get_db(DB_PATH)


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
        "match_fee_eur": f"{MATCH_FEE_EUR:.2f}",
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
        config["match_fee_eur"] = f"{max(0.0, float(config['match_fee_eur'])):.2f}"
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


def get_runtime_match_fee_eur(conn) -> float:
    try:
        return max(0.0, float(get_runtime_config(conn)["match_fee_eur"]))
    except (TypeError, ValueError):
        return MATCH_FEE_EUR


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
    return pre_restore


EVENT_LIMIT = 50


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
    # Use the same configured timezone as the weekly reset.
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


def promote_waitlist(conn) -> int:
    yes_count = conn.execute(
        "SELECT COUNT(*) AS c FROM attendance WHERE status='yes'"
    ).fetchone()["c"]
    open_spots = max(0, get_runtime_max_roster_yes(conn) - yes_count)
    if open_spots == 0:
        return 0

    wait_rows = conn.execute(
        """
        SELECT a.person_id, p.name
        FROM attendance a
        JOIN people p ON p.id = a.person_id
        WHERE a.status = 'wait' AND p.archived = 0
        ORDER BY a.person_id ASC
        LIMIT ?
        """,
        (open_spots,),
    ).fetchall()

    for row in wait_rows:
        conn.execute(
            "UPDATE attendance SET status='yes', gk=0, paid=0, gk_team=NULL WHERE person_id=?",
            (row["person_id"],),
        )
        log_event(conn, row["name"], "changed from W to Y")

    return len(wait_rows)


def _now_utc_ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def _clear_player_add_session():
    session.pop("player_add_unlocked", None)
    session.pop("player_add_last_seen", None)


def _clear_player_add_unlock_limits():
    session.pop("player_add_failed_attempts", None)
    session.pop("player_add_lock_until", None)


def _player_add_lock_remaining_seconds(now: int | None = None) -> int:
    if now is None:
        now = _now_utc_ts()
    lock_until = session.get("player_add_lock_until")
    try:
        lock_until_int = int(lock_until) if lock_until is not None else None
    except (TypeError, ValueError):
        lock_until_int = None
    if lock_until_int is None:
        return 0
    remaining = lock_until_int - now
    if remaining <= 0:
        _clear_player_add_unlock_limits()
        return 0
    return remaining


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


def _clear_finance_session():
    session.pop("is_finance", None)
    session.pop("finance_last_seen", None)


def is_finance():
    if not session.get("is_finance"):
        return False

    last_seen = session.get("finance_last_seen")
    now = _now_utc_ts()
    try:
        last_seen_int = int(last_seen) if last_seen is not None else None
    except (TypeError, ValueError):
        last_seen_int = None

    if last_seen_int is None:
        _clear_finance_session()
        flash("Finance session expired. Please log in again.", "error")
        return False

    if (now - last_seen_int) > ADMIN_IDLE_SECONDS:
        _clear_finance_session()
        flash("Finance session expired. Please log in again.", "error")
        return False

    session["finance_last_seen"] = now
    return True


def require_admin_redirect():
    if is_admin():
        return None
    flash("Admin access required.", "error")
    return redirect(url_for("admin_page"))


def require_finance_redirect():
    if is_finance():
        return None
    flash("Finance access required.", "error")
    return redirect(url_for("finance_page"))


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
    if endpoint in {"admin_roster", "admin_settings"}:
        return url_for("admin_page")
    if endpoint in {"match_detail", "match_detail_panel"}:
        return url_for("matches")
    if endpoint in {"admin_page", "finance_page", "matches", "event_history", "add_person"}:
        return url_for("index")
    return None


def _matchday_friday_label() -> str:
    return upcoming_friday_label()


def _matchday_friday_date():
    return upcoming_friday()


def get_admin_workflow(conn, *, locked: bool, teams_json: str) -> list[dict]:
    teams_ready = bool((teams_json or "").strip())

    match_date = _matchday_friday_date().isoformat()
    match_row = conn.execute(
        "SELECT id, winner, wl_applied FROM matches WHERE match_date=?",
        (match_date,),
    ).fetchone()
    match_recorded = bool(match_row)
    wl_done = bool(match_row and (match_row["wl_applied"] == 1 or (match_row["winner"] or "").lower() == "draw"))
    clear_ready = wl_done

    return [
        {
            "label": "Lock roster",
            "status": "done" if locked else "todo",
            "detail": "Prevents late changes before teams are generated.",
            "action": None if locked else "lock",
            "button": "Locked" if locked else "Lock now",
            "success": locked,
        },
        {
            "label": "Generate teams",
            "status": "done" if teams_ready else "todo",
            "detail": "Creates balanced DARK and WHITE teams from YES players.",
            "action": "teams_generate",
            "button": "Generate",
        },
        {
            "label": "Preview team email",
            "status": "todo" if teams_ready and locked else "blocked",
            "detail": "Review the email for the current teams. No messages are sent.",
            "href": url_for("email_preview") if teams_ready and locked else None,
            "button": "Preview email" if teams_ready and locked else None,
        },
        {
            "label": "Record match",
            "status": "done" if match_recorded else ("todo" if teams_ready else "blocked"),
            "detail": f"Stores the teams and result for {match_date}.",
            "action": None,
            "button": None,
        },
        {
            "label": "Apply W/L",
            "status": "done" if wl_done else ("todo" if match_recorded else "blocked"),
            "detail": "Applies +1 to winners and -1 to losers after match history is recorded.",
            "href": url_for("matches") if match_recorded else None,
            "button": "Open match history" if match_recorded else None,
        },
        {
            "label": "Clear roster",
            "status": "todo" if clear_ready else "blocked",
            "detail": "Clears signup state for the next week after history/W-L is handled.",
            "action": "clear",
            "button": "Clear roster",
            "danger": True,
        },
    ]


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
            f'<ul style="margin:0 0 12px 18px;padding:0;color:#1b1f1e;line-height:1.4;">'
            + "".join(items)
            + "</ul>"
        )

    app_url = html.escape(BOARD_URL, quote=True)
    html_body = (
        "<!doctype html><html><head><meta charset=\"utf-8\" />"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />"
        "<title>Teams are ready</title></head>"
        "<body style=\"margin:0;background:#f4f6f2;color:#1b1f1e;font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;padding:22px;\">"
        "<div style=\"max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #dce5dd;border-radius:16px;box-shadow:0 12px 30px rgba(20,40,30,.10);padding:18px;\">"
        "<div style=\"letter-spacing:.18em;text-transform:uppercase;font-size:12px;color:#5c6b66;\">Friday matchday</div>"
        f"<h1 style=\"margin:8px 0 10px;font-size:22px;\">Teams are ready ({html.escape(date_label)})</h1>"
        "<p style=\"margin:0 0 14px;color:#5c6b66;line-height:1.45;\">Roster is locked. Here are the teams:</p>"
        "<div style=\"display:block;margin:0 0 14px;padding:12px 14px;border-radius:12px;border:1px solid #dce5dd;background:#eef3ee;\">"
        + _html_team("DARK", dark)
        + _html_team("WHITE", white)
        + "</div>"
        "<p style=\"margin:0 0 16px;text-align:center;\">"
        f"<a href=\"{app_url}\" style=\"display:inline-block;padding:12px 16px;border-radius:999px;background:#1f9d55;color:#ffffff;text-decoration:none;font-weight:800;\">Open the board</a>"
        "</p>"
        "<div style=\"color:#5c6b66;font-size:13px;line-height:1.4;text-align:center;\">If you can no longer attend, please reply back to this message (the board is locked).</div>"
        "</div></body></html>"
    )

    return {"subject": subject, "text": text, "html": html_body}


@app.route("/admin/email-preview")
def email_preview():
    if not is_admin():
        return redirect(url_for("admin_page"))
    conn = get_db()
    try:
        teams_json = get_setting(conn, "teams_json", "") or ""
        if not get_locked(conn) or not teams_json:
            flash("Lock the roster and generate teams first.", "error")
            return redirect(url_for("admin_page"))
        try:
            teams = json.loads(teams_json)
        except json.JSONDecodeError:
            teams = None
        if not isinstance(teams, dict):
            flash("Teams data is invalid. Re-generate teams.", "error")
            return redirect(url_for("admin_page"))
        recipients = conn.execute(
            "SELECT p.name, p.email FROM people p JOIN attendance a ON a.person_id=p.id "
            "WHERE p.archived=0 AND a.status='yes' ORDER BY p.name COLLATE NOCASE"
        ).fetchall()
        response = app.make_response(render_template(
            "email_preview.html", mail=_build_teams_email(teams), recipients=recipients, locked=True
        ))
        response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        conn.close()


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


def get_finance_rows(conn):
    return conn.execute(
        """
        SELECT p.id, p.name, a.gk, COALESCE(a.paid, 0) AS paid
        FROM people p
        JOIN attendance a ON a.person_id = p.id
        WHERE p.archived = 0 AND a.status = 'yes'
        ORDER BY COALESCE(a.paid, 0) ASC, p.name COLLATE NOCASE
        """
    ).fetchall()


def get_public_attendance_state(conn) -> dict:
    counts = get_counts(conn)
    people_rows = conn.execute(
        """
        SELECT p.id, p.name, a.status, COALESCE(a.gk, 0) AS gk
        FROM people p
        LEFT JOIN attendance a ON a.person_id = p.id
        WHERE p.archived = 0
        ORDER BY p.name COLLATE NOCASE
        """
    ).fetchall()
    return {
        "counts": counts,
        "locked": bool(get_locked(conn)),
        "people": [
            {
                "id": int(row["id"]),
                "name": row["name"],
                "status": row["status"],
                "gk": bool(row["gk"]),
            }
            for row in people_rows
        ],
    }


@app.route("/api/attendance-state")
def api_attendance_state():
    conn = get_db()
    try:
        payload = get_public_attendance_state(conn)
    finally:
        conn.close()
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/")
def index():
    conn = get_db()
    locked = get_locked(conn)
    rows = conn.execute(
        """
        SELECT p.id, p.name, p.score, a.status, a.gk, a.gk_team
        FROM people p
        LEFT JOIN attendance a ON a.person_id = p.id
        WHERE p.archived = 0
        ORDER BY p.name COLLATE NOCASE
        """
    ).fetchall()

    teams_json = get_setting(conn, "teams_json", "")
    counts = get_counts(conn)
    conn.close()

    teams = None
    if teams_json:
        try:
            teams = json.loads(teams_json)
        except json.JSONDecodeError:
            teams = None

    return render_template(
        "index.html",
        people=rows,
        teams=teams,
        counts=counts,
        locked=locked,
        matchday_label=_matchday_friday_label(),
    )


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

    def _collect_state():
        return get_public_attendance_state(conn)

    def _finish(ok: bool, message: str, category: str = "success", code: int = 200, include_state: bool = False):
        if is_ajax:
            payload = {"ok": ok, "message": message, "category": category}
            if include_state:
                payload.update(_collect_state())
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
    success_message = ""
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
        if yes_count >= MAX_ROSTER_YES:
            status = "wait"
            wants_gk = False
            gk_team = None
            success_message = "Roster is full. Added you to the waiting list."

    if status == "clear":
        conn.execute(
            "INSERT OR IGNORE INTO attendance (person_id, status, gk, paid, gk_team) VALUES (?, NULL, 0, 0, NULL)",
            (person_id,),
        )
        conn.execute(
            "UPDATE attendance SET status=NULL, gk=0, paid=0, gk_team=NULL WHERE person_id=?",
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
    conn.execute(
        "UPDATE attendance SET status=?, gk=?, paid=?, gk_team=? WHERE person_id=?",
        (status, 1 if wants_gk else 0, next_paid, gk_team, person_id),
    )
    new_status = status
    new_gk = True if wants_gk else False
    if new_status != prev_status or new_gk != prev_gk:
        prev_label = _status_label(prev_status, prev_gk)
        new_label = _status_label(new_status, new_gk)
        log_event(conn, person_name, f"changed from {prev_label} to {new_label}")
    promote_waitlist(conn)
    conn.commit()
    if not success_message:
        if status == "yes":
            success_message = f"{person_name} has been added to the current roster."
        elif status == "no":
            success_message = f"{person_name} marked as not attending."
        else:
            success_message = "Saved."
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
        lock_remaining = _player_add_lock_remaining_seconds()
        if lock_remaining > 0:
            flash(f"Too many failed attempts. Try again in {lock_remaining} seconds.", "error")
            return redirect(url_for("add_person"))

        pin = request.form.get("pin", "").strip()
        if not pin or pin != PLAYER_ADD_PIN:
            raw_attempts = session.get("player_add_failed_attempts", 0)
            try:
                attempts = int(raw_attempts)
            except (TypeError, ValueError):
                attempts = 0
            attempts += 1
            if attempts >= PLAYER_ADD_MAX_ATTEMPTS:
                session["player_add_failed_attempts"] = 0
                session["player_add_lock_until"] = _now_utc_ts() + PLAYER_ADD_LOCK_SECONDS
                flash(f"Too many failed attempts. Locked for {PLAYER_ADD_LOCK_SECONDS} seconds.", "error")
                return redirect(url_for("add_person"))
            attempts_left = PLAYER_ADD_MAX_ATTEMPTS - attempts
            session["player_add_failed_attempts"] = attempts
            flash(f"Invalid PIN. {attempts_left} attempt(s) left.", "error")
            return redirect(url_for("add_person"))
        _clear_player_add_unlock_limits()
        session["player_add_unlocked"] = True
        session["player_add_last_seen"] = _now_utc_ts()
        flash("Add-player unlocked.", "success")
        return redirect(url_for("add_person"))

    if action == "lock":
        _clear_player_add_session()
        _clear_player_add_unlock_limits()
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

    teams_json = get_setting(conn, "teams_json", "")
    workflow = get_admin_workflow(conn, locked=locked, teams_json=teams_json)
    backups = list_db_backups()
    app_config = get_runtime_config(conn)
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
    conn.close()

    total = len(rows)
    yes_count = sum(1 for r in rows if r["status"] == "yes")
    wait_count = sum(1 for r in rows if r["status"] == "wait")
    no_count = sum(1 for r in rows if r["status"] == "no")
    pending_count = total - yes_count - wait_count - no_count

    teams = None
    if teams_json:
        try:
            teams = json.loads(teams_json)
        except json.JSONDecodeError:
            teams = None

    return render_template(
        "admin.html",
        is_admin=True,
        admin_idle_seconds=ADMIN_IDLE_SECONDS,
        locked=locked,
        people=rows,
        teams=teams,
        counts={
            "total": total,
            "yes": yes_count,
            "wait": wait_count,
            "no": no_count,
            "pending": pending_count,
        },
        workflow=workflow,
        backups=backups,
        app_config=app_config,
    )


@app.route("/finance", methods=["GET"])
def finance_page():
    conn = get_db()
    locked = get_locked(conn)
    if not is_finance():
        conn.close()
        if (request.args.get("expired") or "").strip() == "1":
            flash("Finance session expired. Please log in again.", "error")
        return render_template(
            "finance.html",
            is_finance=False,
            finance_idle_seconds=ADMIN_IDLE_SECONDS,
            locked=locked,
        )

    rows = get_finance_rows(conn)
    match_fee_eur = get_runtime_match_fee_eur(conn)
    conn.close()

    paid_count = sum(1 for r in rows if r["paid"])
    total = len(rows)
    counts = {
        "total": total,
        "paid": paid_count,
        "unpaid": max(0, total - paid_count),
        "collected_amount": round(paid_count * match_fee_eur, 2),
        "expected_amount": round(total * match_fee_eur, 2),
    }
    counts["outstanding_amount"] = max(0.0, round(counts["expected_amount"] - counts["collected_amount"], 2))
    return render_template(
        "finance.html",
        is_finance=True,
        finance_idle_seconds=ADMIN_IDLE_SECONDS,
        locked=locked,
        people=rows,
        counts=counts,
        match_fee_eur=match_fee_eur,
    )


@app.route("/admin/login", methods=["POST"])
def admin_login():
    pin = request.form.get("pin", "").strip()
    if pin != (ADMIN_PIN or "").strip():
        flash("Invalid PIN.", "error")
        return redirect(url_for("admin_page"))
    session["is_admin"] = True
    session["admin_last_seen"] = _now_utc_ts()
    flash("Admin unlocked.", "success")
    return redirect(url_for("admin_page"))


@app.route("/finance/login", methods=["POST"])
def finance_login():
    pin = request.form.get("pin", "").strip()
    if pin != (FINANCE_PIN or "").strip():
        flash("Invalid PIN.", "error")
        return redirect(url_for("finance_page"))
    session["is_finance"] = True
    session["finance_last_seen"] = _now_utc_ts()
    flash("Finance unlocked.", "success")
    return redirect(url_for("finance_page"))


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    session.pop("is_admin", None)
    session.pop("admin_last_seen", None)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return ("", 204)
    flash("Logged out.", "success")
    return redirect(url_for("index"))


@app.route("/finance/logout", methods=["POST"])
def finance_logout():
    _clear_finance_session()
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return ("", 204)
    flash("Logged out.", "success")
    return redirect(url_for("finance_page"))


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
            defaults=_runtime_config_defaults(),
            admin_idle_seconds=ADMIN_IDLE_SECONDS,
        )

    values = {
        "page_title": (request.form.get("page_title") or "").strip(),
        "hero_eyebrow": (request.form.get("hero_eyebrow") or "").strip(),
        "hero_title": (request.form.get("hero_title") or "").strip(),
        "hero_subtitle": (request.form.get("hero_subtitle") or "").strip(),
        "max_roster_yes": (request.form.get("max_roster_yes") or "").strip(),
        "match_fee_eur": (request.form.get("match_fee_eur") or "").strip(),
    }

    if not values["page_title"] or not values["hero_title"]:
        conn.close()
        flash("Page title and hero title are required.", "error")
        return redirect(url_for("admin_settings"))

    try:
        max_roster = max(1, min(99, int(float(values["max_roster_yes"]))))
        match_fee = max(0.0, float(values["match_fee_eur"]))
    except ValueError:
        conn.close()
        flash("Max roster must be a number and match fee must be numeric.", "error")
        return redirect(url_for("admin_settings"))

    values["max_roster_yes"] = str(max_roster)
    values["match_fee_eur"] = f"{match_fee:.2f}"
    for key, value in values.items():
        set_setting(conn, _setting_key(key), value)
    log_event(conn, "Admin", "updated site settings")
    conn.commit()
    conn.close()
    flash("Settings saved.", "success")
    return redirect(url_for("admin_settings"))


@app.route("/admin", methods=["POST"])
def admin_actions():
    action = request.form.get("action") or "update"

    if not is_admin():
        # Back-compat: allow a PIN on the action POST, but set session for future actions.
        pin = request.form.get("pin", "").strip()
        if pin != (ADMIN_PIN or "").strip():
            flash("Invalid PIN.", "error")
            return redirect(url_for("admin_page"))
        session["is_admin"] = True
        session["admin_last_seen"] = _now_utc_ts()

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

    conn = get_db()
    if action == "lock":
        set_locked(conn, True)
        flash("List locked.", "success")
    elif action == "unlock":
        set_locked(conn, False)
        flash("List unlocked.", "success")
    elif action == "clear":
        backup_path = create_db_backup("before-clear-roster")
        had_teams = bool(get_setting(conn, "teams_json", ""))
        conn.execute("UPDATE attendance SET status=NULL, gk=0, paid=0, gk_team=NULL")
        set_setting(conn, "teams_json", "")
        set_setting(conn, "teams_email_state_json", "")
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
            total_dark = round(sum(p["score"] for p in team_dark), 1)
            total_white = round(sum(p["score"] for p in team_white), 1)
            teams_payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "team_dark": team_dark,
                "team_white": team_white,
                "totals": {
                    "dark": total_dark,
                    "white": total_white,
                    "diff": round(abs(total_dark - total_white), 1),
                },
            }
            set_setting(conn, "teams_json", json.dumps(teams_payload))
            log_event(conn, "Admin", "generated teams")
            flash(
                f"Teams generated. Diff: {teams_payload['totals']['diff']:.1f}",
                "success",
            )
    elif action == "teams_clear":
        backup_path = create_db_backup("before-clear-teams")
        set_setting(conn, "teams_json", "")
        set_setting(conn, "teams_email_state_json", "")
        log_event(conn, "Admin", f"cleared teams (backup {backup_path.name})")
        flash(f"Teams cleared. Backup created: {backup_path.name}", "success")
    elif action in {"email_roster", "email_mark_sent", "email_mark_unsent"}:
        conn.close()
        return redirect(url_for("email_preview"))
    elif action == "match_record":
        match_date = parse_friday_date(request.form.get("match_date"))
        winner = (request.form.get("winner") or "").strip().lower()
        if not match_date:
            flash("Pick a Friday date (YYYY-MM-DD).", "error")
            return redirect(url_for("admin_page"))
        if winner not in {"dark", "white", "draw"}:
            flash("Pick a winner: DARK, WHITE, or DRAW.", "error")
            return redirect(url_for("admin_page"))

        teams_json = get_setting(conn, "teams_json", "")
        if not teams_json:
            flash("Generate teams first.", "error")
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

        try:
            conn.execute(
                """
                INSERT INTO matches (match_date, winner, roster_json, teams_json, created_at, wl_applied)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (
                    match_date.isoformat(),
                    winner,
                    json.dumps(roster_payload),
                    teams_json,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            log_event(conn, "Admin", "recorded match history")
            flash("Match recorded.", "success")
        except sqlite3.IntegrityError:
            flash("That match date already exists in history.", "error")
            return redirect(url_for("admin_page"))
    elif action == "match_apply_wl":
        match_id = request.form.get("match_id", type=int)
        if not match_id:
            flash("Missing match.", "error")
            return redirect(url_for("matches"))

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
        dark_ids = [p.get("id") for p in teams.get("team_dark", []) if p.get("id")]
        white_ids = [p.get("id") for p in teams.get("team_white", []) if p.get("id")]

        winner = (match_row["winner"] or "").lower()
        if winner == "draw":
            flash("Draw. W/L not applicable.", "error")
            return redirect(url_for("matches"))
        if winner not in {"dark", "white"}:
            flash("Invalid winner on match record.", "error")
            return redirect(url_for("matches"))

        win_ids = dark_ids if winner == "dark" else white_ids
        lose_ids = white_ids if winner == "dark" else dark_ids

        def update_wl(delta: int, ids):
            if not ids:
                return
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE people SET wl = wl + ? WHERE id IN ({placeholders})",
                (delta, *ids),
            )

        update_wl(+1, win_ids)
        update_wl(-1, lose_ids)
        conn.execute("UPDATE matches SET wl_applied=1 WHERE id=?", (match_id,))
        log_event(conn, "Admin", "applied W/L points")
        conn.commit()
        flash("W/L updated for this match.", "success")
    conn.commit()
    conn.close()
    if action == "match_apply_wl":
        return redirect(url_for("matches"))
    return redirect(url_for("admin_page"))


@app.route("/finance", methods=["POST"])
def finance_actions():
    gate = require_finance_redirect()
    if gate is not None:
        return gate

    action = (request.form.get("action") or "").strip().lower()
    conn = get_db()

    if action == "clear_paid":
        backup_path = create_db_backup("before-clear-paid")
        updated = conn.execute(
            "UPDATE attendance SET paid=0 WHERE status='yes' AND COALESCE(paid, 0) != 0"
        ).rowcount
        conn.commit()
        conn.close()
        if updated:
            flash(f"Payment marks cleared. Backup created: {backup_path.name}", "success")
        else:
            flash("No paid marks to clear.", "success")
        return redirect(url_for("finance_page"))

    person_id = request.form.get("person_id", type=int)
    if not person_id or action not in {"mark_paid", "mark_unpaid"}:
        conn.close()
        flash("Choose a player and payment action.", "error")
        return redirect(url_for("finance_page"))

    row = conn.execute(
        """
        SELECT p.name, p.archived, a.status, COALESCE(a.paid, 0) AS paid
        FROM people p
        LEFT JOIN attendance a ON a.person_id = p.id
        WHERE p.id = ?
        """,
        (person_id,),
    ).fetchone()
    if not row or row["archived"] == 1 or row["status"] != "yes":
        conn.close()
        flash("Only current YES players can be updated here.", "error")
        return redirect(url_for("finance_page"))

    desired_paid = 1 if action == "mark_paid" else 0
    conn.execute(
        "UPDATE attendance SET paid=? WHERE person_id=? AND status='yes'",
        (desired_paid, person_id),
    )
    conn.commit()
    conn.close()

    if desired_paid:
        flash(f"{row['name']} marked as paid.", "success")
    else:
        flash(f"{row['name']} marked as unpaid.", "success")
    return redirect(url_for("finance_page"))


@app.route("/matches")
def matches():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT id, match_date, winner, wl_applied
        FROM matches
        ORDER BY match_date DESC
        """
    ).fetchall()
    conn.close()
    return render_template("matches.html", matches=rows)


@app.route("/events")
def event_history():
    page = request.args.get("page", type=int) or 1
    query = request.args.get("q", "")
    conn = get_db()
    history = get_event_history(conn, query=query, page=page)
    conn.close()
    return render_template("events.html", **history)


@app.route("/matches/<int:match_id>")
def match_detail(match_id: int):
    conn = get_db()
    row = conn.execute(
        "SELECT id, match_date, winner, roster_json, teams_json, created_at, wl_applied FROM matches WHERE id=?",
        (match_id,),
    ).fetchone()
    conn.close()
    if not row:
        flash("Match not found.", "error")
        return redirect(url_for("matches"))

    roster = json.loads(row["roster_json"])
    teams = json.loads(row["teams_json"])
    return render_template(
        "match_detail.html",
        match={
            "id": row["id"],
            "match_date": row["match_date"],
            "winner": row["winner"],
            "created_at": row["created_at"],
            "wl_applied": row["wl_applied"],
        },
        roster=roster,
        teams=teams,
    )


@app.route("/matches/<int:match_id>/panel")
def match_detail_panel(match_id: int):
    conn = get_db()
    row = conn.execute(
        "SELECT id, match_date, winner, roster_json, teams_json, created_at, wl_applied FROM matches WHERE id=?",
        (match_id,),
    ).fetchone()
    conn.close()
    if not row:
        return ("Match not found.", 404)

    roster = json.loads(row["roster_json"])
    teams = json.loads(row["teams_json"])
    return render_template(
        "_match_detail_panel.html",
        match={
            "id": row["id"],
            "match_date": row["match_date"],
            "winner": row["winner"],
            "created_at": row["created_at"],
            "wl_applied": row["wl_applied"],
        },
        roster=roster,
        teams=teams,
    )


@app.route("/admin/roster", methods=["GET", "POST"])
def admin_roster():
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
        person_id = request.form.get("person_id", type=int)
        name = request.form.get("name", "").strip()
        try:
            email = normalize_email(request.form.get("email"))
        except ValueError:
            conn.close()
            flash("Email looks invalid.", "error")
            return redirect(url_for("admin_roster", sort=sort_key, dir=sort_dir))
        score = request.form.get("score", type=int)
        wl = request.form.get("wl", type=int)
        if not person_id or not name:
            conn.close()
            flash("Name is required.", "error")
            return redirect(url_for("admin_roster"))
        if score is None:
            score = 3
        if score < 1 or score > 5:
            conn.close()
            flash("Rating must be between 1 and 5.", "error")
            return redirect(url_for("admin_roster"))
        if email:
            existing_email = conn.execute(
                "SELECT 1 FROM people WHERE email = ? COLLATE NOCASE AND id != ? LIMIT 1",
                (email, person_id),
            ).fetchone()
            if existing_email:
                conn.close()
                flash("Email already belongs to another player.", "error")
                return redirect(url_for("admin_roster", sort=sort_key, dir=sort_dir))
        try:
            conn.execute(
                """
                UPDATE people
                SET name=?, email=?, score=?, wl=?
                WHERE id=?
                """,
                (
                    name,
                    email,
                    score,
                    wl or 0,
                    person_id,
                ),
            )
            conn.commit()
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                row = conn.execute(
                    """
                    SELECT
                        (wl * 0.2) AS points,
                        ((wl * 0.2) + score) AS total_score
                    FROM people
                    WHERE id=?
                    """,
                    (person_id,),
                ).fetchone()
                conn.close()
                return jsonify(
                    {
                        "ok": True,
                        "points": round(row["points"], 1) if row and row["points"] is not None else 0,
                        "total_score": round(row["total_score"], 1) if row and row["total_score"] is not None else None,
                    }
                )
            flash("Player updated.", "success")
        except sqlite3.IntegrityError:
            flash("Name already exists.", "error")

    elif action == "archive":
        person_id = request.form.get("person_id", type=int)
        if person_id:
            create_db_backup("before-archive-player")
            conn.execute("UPDATE people SET archived=1 WHERE id=?", (person_id,))
            conn.execute("DELETE FROM attendance WHERE person_id=?", (person_id,))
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
        if person_id:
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
