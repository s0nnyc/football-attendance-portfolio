"""Daily copies of the database, so a deleted or vandalised roster can be restored.

There is no separate scheduled job: the server only runs a few days a week, so the first
request of each day makes that day's copy, before anyone can change anything.
"""

import logging
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


def backup_dir(db_path: str) -> Path:
    return Path(db_path).resolve().parent / "backups"


def maybe_backup(db_path: str, *, keep: int) -> None:
    """Makes today's copy if there isn't one, and keeps the newest `keep`. 0 turns it off.

    A failed backup is logged and never stops the page from loading.
    """
    if keep <= 0:
        return
    folder = backup_dir(db_path)
    target = folder / f"attendance-{datetime.now(timezone.utc):%Y-%m-%d}.db"
    if target.exists():
        return
    try:
        # The copies hold email addresses, so only the app's own user may read them.
        folder.mkdir(mode=0o700, exist_ok=True)
        _copy(db_path, target)
        for old in sorted(folder.glob("attendance-*.db"))[:-keep]:
            old.unlink(missing_ok=True)
    except (OSError, sqlite3.Error):
        logger.exception("Daily database backup failed")


def _copy(db_path: str, target: Path) -> None:
    # Write under a temporary name first, so an interrupted copy never looks like a good one.
    fd, tmp = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    os.close(fd)
    try:
        with closing(sqlite3.connect(db_path)) as source, closing(sqlite3.connect(tmp)) as copy:
            source.backup(copy)
        # Another worker may have finished first. Its copy is the earlier one, so keep that.
        if not target.exists():
            os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)
