from datetime import date, datetime, timedelta

from .config import get_app_timezone


def ordinal_day(day: int) -> str:
    if 10 < day % 100 < 14:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def upcoming_friday(now: datetime | None = None) -> date:
    app_timezone = get_app_timezone()
    if now is None:
        local_now = datetime.now(tz=app_timezone)
    elif now.tzinfo is None:
        local_now = now.replace(tzinfo=app_timezone)
    else:
        local_now = now.astimezone(app_timezone)
    days_ahead = (4 - local_now.weekday()) % 7
    return (local_now + timedelta(days=days_ahead)).date()


def upcoming_friday_label(now: datetime | None = None) -> str:
    match_date = upcoming_friday(now)
    return f"{match_date.strftime('%a')} {ordinal_day(match_date.day)} {match_date.strftime('%b')}"
