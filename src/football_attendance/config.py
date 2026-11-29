import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv


_repo_root = Path(__file__).resolve().parents[1]
if _repo_root.name == "src":
    _repo_root = _repo_root.parent
APP_DIR = _repo_root
DEFAULT_APP_TIMEZONE = "Europe/Bratislava"


@dataclass(frozen=True)
class Branding:
    page_title: str
    hero_eyebrow: str
    hero_title: str
    hero_subtitle: str


def _load_dotenv_if_exists(path: Path, *, override: bool) -> None:
    if path.exists() and path.is_file():
        load_dotenv(path, override=override)


def load_env() -> None:
    """
    Loads environment variables from local files (if present).

    Priority (highest to lowest). Existing OS environment variables are never overridden:
      1) OS environment (always wins)
      2) `.env` (local, not committed)
      3) preset `preset.env` (optional, selected by `PRESET_DIR`)
      4) `.env.example` (repo defaults)
    """
    # Load higher-priority files first; later loads only fill in missing keys.
    _load_dotenv_if_exists(APP_DIR / ".env", override=False)

    preset_dir = (os.environ.get("PRESET_DIR") or "").strip()
    if preset_dir:
        _load_dotenv_if_exists(APP_DIR / preset_dir / "preset.env", override=False)

    _load_dotenv_if_exists(APP_DIR / ".env.example", override=False)


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "y", "on")


def get_app_timezone_name() -> str:
    """Return the single timezone used by all user-facing and scheduled times."""
    return (
        os.environ.get("APP_TIMEZONE")
        or os.environ.get("RESET_TZ")
        or DEFAULT_APP_TIMEZONE
    ).strip() or DEFAULT_APP_TIMEZONE


def get_app_timezone() -> ZoneInfo:
    timezone_name = get_app_timezone_name()
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise RuntimeError(
            f"Invalid APP_TIMEZONE/RESET_TZ value: {timezone_name!r}. "
            "Use an IANA timezone such as Europe/Bratislava."
        ) from exc


def resolve_db_path() -> str:
    value = (os.environ.get("DB_PATH") or "").strip()
    if not value:
        return str(APP_DIR / "attendance.db")
    path = Path(value)
    return str(path if path.is_absolute() else (APP_DIR / path))


def get_players_seed_file() -> str | None:
    value = (os.environ.get("PLAYERS_SEED_FILE") or "").strip()
    if value:
        path = Path(value)
        resolved = path if path.is_absolute() else (APP_DIR / path)
        return str(resolved)

    preset_dir = (os.environ.get("PRESET_DIR") or "").strip()
    if preset_dir:
        candidate = APP_DIR / preset_dir / "players.csv"
        return str(candidate) if candidate.exists() else None

    return None


def get_branding() -> Branding:
    def _get(name: str, default: str) -> str:
        return (os.environ.get(name) or default).strip()

    return Branding(
        page_title=_get("PAGE_TITLE", "Football Attendance"),
        hero_eyebrow=_get("HERO_EYEBROW", "Matchday"),
        hero_title=_get("HERO_TITLE", "Football Board"),
        hero_subtitle=_get("HERO_SUBTITLE", "Simple attendance + balanced teams for your weekly game."),
    )
