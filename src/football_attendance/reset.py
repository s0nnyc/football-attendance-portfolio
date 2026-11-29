import os
from datetime import datetime, timedelta, timezone

from .config import env_bool, get_app_timezone
from .db import get_db, get_setting, set_setting


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def get_current_reset_window(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Return the current local time and the latest weekly reset boundary."""
    app_tz = get_app_timezone()
    if now is None:
        local_now = datetime.now(tz=app_tz)
    elif now.tzinfo is None:
        local_now = now.replace(tzinfo=app_tz)
    else:
        local_now = now.astimezone(app_tz)

    reset_weekday = int(os.environ.get("ATTENDANCE_RESET_WEEKDAY", "2"))
    reset_hour = int(os.environ.get("ATTENDANCE_RESET_HOUR", "10"))
    reset_minute = int(os.environ.get("ATTENDANCE_RESET_MINUTE", "0"))
    if reset_weekday not in range(7):
        raise RuntimeError("ATTENDANCE_RESET_WEEKDAY must be between 0 and 6")
    if reset_hour not in range(24) or reset_minute not in range(60):
        raise RuntimeError("Attendance reset time must be a valid local time")

    scheduled = local_now.replace(hour=reset_hour, minute=reset_minute, second=0, microsecond=0)
    days_since = (scheduled.weekday() - reset_weekday) % 7
    scheduled -= timedelta(days=days_since)
    if scheduled > local_now:
        scheduled -= timedelta(days=7)
    return local_now, scheduled


def maybe_reset_attendance(db_path: str, *, now: datetime | None = None) -> None:
    """
    Clears the weekly `attendance` table once per week after a configured reset time.

    Intended for deployments that are stopped/started (e.g. weekly schedule) without
    requiring a separate scheduled job.
    """
    if not env_bool("ENABLE_WEEKLY_RESET", True):
        return

    local_now, scheduled = get_current_reset_window(now)

    conn = get_db(db_path)
    try:
        # Serialize the check-and-reset operation across Gunicorn workers.
        conn.execute("BEGIN IMMEDIATE")
        last_reset = _parse_iso_dt(get_setting(conn, "attendance_last_reset"))
        if last_reset and last_reset.astimezone(timezone.utc) >= scheduled.astimezone(timezone.utc):
            conn.rollback()
            return

        conn.execute("DELETE FROM attendance")
        set_setting(conn, "attendance_last_reset", scheduled.isoformat())
        conn.execute(
            "INSERT INTO events (created_at, actor, activity) VALUES (?, ?, ?)",
            (
                local_now.astimezone(timezone.utc).isoformat(),
                "System",
                f"reset weekly attendance at {scheduled.strftime('%Y-%m-%d %H:%M %Z')}",
            ),
        )
        conn.commit()
    finally:
        conn.close()
