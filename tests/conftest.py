import os
import sys
import tempfile
from pathlib import Path

import pytest
from flask.testing import FlaskClient

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

# `app.py` reads its settings on import, so set them before anything imports it.
# These win over a developer's local `.env`, which keeps tests off the real database.
os.environ.update(
    {
        "DB_PATH": str(Path(tempfile.mkdtemp()) / "import.db"),
        "SECRET_KEY": "test-secret",
        "ADMIN_PIN": "1111",
        "PLAYER_ADD_PIN": "3333",
        "PLAYER_ADD_MAX_ATTEMPTS": "5",
        "PLAYER_ADD_LOCK_SECONDS": "900",
        "MAX_ROSTER_YES": "3",
        "ENABLE_WEEKLY_RESET": "1",
        "AUTO_UNLOCK_ON_STARTUP": "1",
        "PRESET_DIR": "",
        "PLAYERS_SEED_FILE": "",
        "BACKUP_KEEP": "30",
        "TRUST_PROXY_HEADERS": "0",
        "COOKIE_SECURE": "0",
    }
)

import app as app_module  # noqa: E402
from football_attendance.db import get_db, init_db  # noqa: E402


class BrowserClient(FlaskClient):
    """Sends the CSRF token with every form, as the pages do. Pass csrf=False to leave it out."""

    def post(self, *args, csrf=True, **kwargs):
        if csrf:
            with self.session_transaction() as session:
                token = session.setdefault(app_module.CSRF_SESSION_KEY, "test-csrf-token")
            kwargs["headers"] = {**(kwargs.get("headers") or {}), "X-CSRF-Token": token}
        return super().post(*args, **kwargs)


app_module.app.test_client_class = BrowserClient


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = str(tmp_path / "test.db")
    init_db(path)
    monkeypatch.setattr(app_module, "DB_PATH", path)
    return path


@pytest.fixture
def client(db_path):
    client = app_module.app.test_client()
    # Runs this week's reset now, so it can't wipe what a test sets up next.
    client.get("/health")
    return client


@pytest.fixture
def admin(client):
    client.post("/admin/login", data={"pin": "1111"})
    return client


@pytest.fixture
def query(db_path):
    def run(sql, params=()):
        conn = get_db(db_path)
        try:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
            conn.commit()
            return rows
        finally:
            conn.close()

    return run


@pytest.fixture
def add_players(query):
    """Adds players and returns their ids, in the order the names were given."""

    def add(*names):
        for name in names:
            query(
                "INSERT INTO people (name, email, score) VALUES (?, ?, 3)",
                (name, f"{name.lower()}@example.com"),
            )
        return [query("SELECT id FROM people WHERE name=?", (n,))[0]["id"] for n in names]

    return add


@pytest.fixture
def respond(client):
    def post(person_id, action):
        return client.post(
            "/update",
            data={"person_id": person_id, "action": action},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )

    return post
