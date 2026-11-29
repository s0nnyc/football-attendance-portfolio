import importlib.util
import json
import os
from contextlib import closing
from pathlib import Path
import socket
import sqlite3
import tempfile
import unittest
from unittest.mock import patch


class PortfolioDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.db_path = str(Path(cls.temp.name) / "demo.db")
        cls.env = patch.dict(os.environ, {
            "DB_PATH": cls.db_path,
            "ADMIN_PIN": "test-demo-pin",
            "SECRET_KEY": "test-session-key",
            "PRESET_DIR": "",
            "PLAYERS_SEED_FILE": "",
            "ENABLE_WEEKLY_RESET": "0",
            "AUTO_UNLOCK_ON_STARTUP": "0",
            # Even inherited live sender settings cannot enable delivery.
            "SMTP_HOST": "smtp.example.com",
            "SMTP_USERNAME": "player1@example.com",
            "SMTP_PASSWORD": "sample-value",
            "TEAM_EMAIL_SENDER_URL": "https://example.com/send",
            "PRIVATE_API_TOKEN": "sample-value",
        })
        cls.env.start()
        spec = importlib.util.spec_from_file_location("portfolio_app", Path(__file__).resolve().parents[1] / "app.py")
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)
        cls.module.app.config.update(TESTING=True)

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.temp.cleanup()

    def setUp(self):
        self.client = self.module.app.test_client()
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("UPDATE settings SET value='0' WHERE key='locked'")
            conn.execute("DELETE FROM settings WHERE key='teams_json'")
            conn.commit()

    def post(self, path, **data):
        self.client.get("/admin")
        with self.client.session_transaction() as session:
            data[self.module.CSRF_SESSION_KEY] = session[self.module.CSRF_SESSION_KEY]
        return self.client.post(path, data=data, follow_redirects=True)

    def login(self):
        response = self.post("/admin/login", pin="test-demo-pin")
        self.assertIn(b"Admin unlocked", response.data)

    def prepare_teams(self):
        self.login()
        self.post("/admin", action="lock")
        response = self.post("/admin", action="teams_generate")
        self.assertIn(b"Teams generated", response.data)

    def test_seed_has_only_fictional_players_and_is_idempotent(self):
        self.module.seed_demo(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as conn:
            players = conn.execute("SELECT name, email FROM people ORDER BY id").fetchall()
            counts = dict(conn.execute("SELECT status, count(*) FROM attendance GROUP BY status"))
        self.assertEqual(len(players), 20)
        for number, (name, email) in enumerate(players, 1):
            self.assertEqual(name, f"Player {number:02}")
            self.assertEqual(email, f"player{number}@example.com")
        self.assertEqual(counts, {"yes": 16, "wait": 2, "no": 1, None: 1})

    def test_public_pages_render(self):
        for path in ("/", "/admin", "/finance", "/matches", "/events", "/add-player", "/health"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
        response = self.client.get("/")
        self.assertIn(b"Portfolio demo", response.data)

    def test_preview_requires_admin(self):
        response = self.client.get("/admin/email-preview")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith("/admin"))

    def test_authenticated_pages_and_match_recording(self):
        self.prepare_teams()
        for path in ("/admin", "/admin/roster", "/admin/settings", "/finance"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        match_date = self.module._matchday_friday_date().isoformat()
        response = self.post("/admin", action="match_record", match_date=match_date, winner="draw")
        self.assertEqual(response.status_code, 200)
        with closing(sqlite3.connect(self.db_path)) as conn:
            match_id = conn.execute("SELECT id FROM matches WHERE match_date=?", (match_date,)).fetchone()[0]
        self.assertEqual(self.client.get(f"/matches/{match_id}").status_code, 200)

    def test_preview_requires_locked_generated_teams(self):
        self.login()
        response = self.client.get("/admin/email-preview", follow_redirects=True)
        self.assertIn(b"Lock the roster and generate teams first", response.data)

    def test_preview_and_legacy_actions_never_open_network(self):
        with patch.object(socket, "socket", side_effect=AssertionError("Unexpected network connection")):
            self.prepare_teams()
            response = self.client.get("/admin/email-preview")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"No email has been sent", response.data)
            self.assertIn(b"player1@example.com", response.data)
            self.assertIn(b'sandbox=""', response.data)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            for action in ("email_roster", "email_mark_sent", "email_mark_unsent"):
                response = self.post("/admin", action=action)
                self.assertIn(b"No email has been sent", response.data)
            self.assertNotIn(b"https://example.com/send", self.client.get("/admin").data)
        with closing(sqlite3.connect(self.db_path)) as conn:
            teams = json.loads(conn.execute("SELECT value FROM settings WHERE key='teams_json'").fetchone()[0])
            self.assertIsNone(conn.execute("SELECT value FROM settings WHERE key='teams_email_state_json'").fetchone())
        self.assertEqual(len(teams["team_dark"]), 8)
        self.assertEqual(len(teams["team_white"]), 8)
        for team in (teams["team_dark"], teams["team_white"]):
            self.assertEqual(sum(p["gk"] for p in team), 1)

    def test_removed_integrations_are_unavailable(self):
        for path in ("/api/private/teams-email", "/sw.js", "/send_teams.php"):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_csrf_blocks_admin_post(self):
        self.client.post("/admin/login", data={"pin": "test-demo-pin"})
        with self.client.session_transaction() as session:
            self.assertFalse(session.get("is_admin", False))


if __name__ == "__main__":
    unittest.main()
