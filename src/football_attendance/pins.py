"""PIN checks with a lockout after too many wrong guesses.

Attempts are counted in the database, per page and per IP address. Keeping the count in
the visitor's cookie would let anyone start over by clearing their cookies.
"""

import secrets
import sqlite3
import time


def lock_remaining_seconds(conn: sqlite3.Connection, scope: str, client: str) -> int:
    row = conn.execute(
        "SELECT locked_until FROM pin_attempts WHERE scope=? AND client=?",
        (scope, client),
    ).fetchone()
    return max(0, row["locked_until"] - int(time.time())) if row else 0


def check_pin(
    conn: sqlite3.Connection,
    scope: str,
    client: str,
    provided: str,
    expected: str,
    *,
    max_attempts: int,
    lock_seconds: int,
) -> tuple[bool, str]:
    """Returns (ok, error message) and records the attempt."""
    # One attempt at a time, so parallel guesses can't slip past the limit.
    conn.execute("BEGIN IMMEDIATE")
    try:
        remaining = lock_remaining_seconds(conn, scope, client)
        if remaining:
            return False, f"Too many failed attempts. Try again in {remaining} seconds."

        if secrets.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
            conn.execute("DELETE FROM pin_attempts WHERE scope=? AND client=?", (scope, client))
            return True, ""

        now = int(time.time())
        # Forget old mistakes; this also keeps the table small.
        conn.execute("DELETE FROM pin_attempts WHERE last_failed <= ?", (now - lock_seconds,))
        row = conn.execute(
            "SELECT failed FROM pin_attempts WHERE scope=? AND client=?",
            (scope, client),
        ).fetchone()
        failed = (row["failed"] if row else 0) + 1
        locked = failed >= max_attempts
        conn.execute(
            """
            INSERT OR REPLACE INTO pin_attempts (scope, client, failed, last_failed, locked_until)
            VALUES (?, ?, ?, ?, ?)
            """,
            (scope, client, failed, now, now + lock_seconds if locked else 0),
        )
        if locked:
            return False, f"Too many failed attempts. Locked for {lock_seconds} seconds."
        return False, f"Invalid PIN. {max_attempts - failed} attempt(s) left."
    finally:
        conn.commit()
