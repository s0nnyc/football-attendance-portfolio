import importlib
import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch


class AttendanceRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, {
            "DB_PATH": str(Path(cls.temp.name) / "startup.db"),
            "SECRET_KEY": "test-session-key",
            "ADMIN_PIN": "test-demo-pin",
            "ENABLE_WEEKLY_RESET": "0",
            "AUTO_UNLOCK_ON_STARTUP": "0",
            "PRESET_DIR": "",
            "PLAYERS_SEED_FILE": "",
        })
        cls.env.start()
        spec = importlib.util.spec_from_file_location(
            "attendance_rules_app", Path(__file__).resolve().parents[1] / "app.py"
        )
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)
        cls.module.app.config.update(TESTING=True)

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.temp.cleanup()

    def setUp(self):
        self.test_dir = tempfile.TemporaryDirectory(dir=self.temp.name)
        self.addCleanup(self.test_dir.cleanup)
        self.db_path = str(Path(self.test_dir.name) / "attendance.db")
        db_patch = patch.object(self.module, "DB_PATH", self.db_path)
        db_patch.start()
        self.addCleanup(db_patch.stop)
        self.module._init_db(self.db_path)
        self.module.seed_demo(self.db_path)
        self.client = self.new_client()

    def new_client(self, admin=False):
        client = self.module.app.test_client()
        with client.session_transaction() as session:
            session[self.module.CSRF_SESSION_KEY] = "test-csrf"
            if admin:
                session["is_admin"] = True
                session["admin_last_seen"] = self.module._now_utc_ts()
        return client

    def post(self, path, client=None, **data):
        data[self.module.CSRF_SESSION_KEY] = "test-csrf"
        return (client or self.client).post(
            path, data=data, headers={"X-Requested-With": "XMLHttpRequest"}
        )

    def execute(self, sql, params=()):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            return conn.execute(sql, params).fetchall()

    def configure_roster(self, capacity, yes_count):
        self.execute("INSERT OR REPLACE INTO settings VALUES ('config.max_roster_yes', ?)", (str(capacity),))
        self.execute("UPDATE attendance SET status=CASE WHEN person_id <= ? THEN 'yes' ELSE NULL END, gk=0, paid=0", (yes_count,))

    def test_reduced_capacity_is_enforced_and_matches_display(self):
        self.configure_roster(10, 9)
        first = self.post("/update", person_id=19, status="yes")
        second = self.post("/update", person_id=20, status="yes")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(self.execute("SELECT status FROM attendance WHERE person_id=20"), [("wait",)])
        self.assertEqual(second.json["counts"]["yes"], 10)
        self.assertEqual(second.json["counts"]["spots_remaining"], 0)

    def test_increased_capacity_allows_goalkeeper_above_startup_limit(self):
        self.configure_roster(18, 16)
        response = self.post("/update", person_id=19, action="gk")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.execute("SELECT status, gk FROM attendance WHERE person_id=19"), [("yes", 1)])
        self.assertNotIn("Roster is full", response.json["message"])

    def test_waitlist_promotes_one_player_when_place_is_freed(self):
        self.configure_roster(10, 10)
        self.post("/update", person_id=19, status="yes")
        self.post("/update", person_id=20, status="yes")
        response = self.post("/update", person_id=1, status="no")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.execute("SELECT person_id, status FROM attendance WHERE person_id IN (19,20) ORDER BY person_id"), [(19, "yes"), (20, "wait")])
        self.assertEqual(response.json["counts"]["yes"], 10)
        self.assertEqual(response.json["counts"]["wait"], 1)

    def test_locked_roster_rejects_every_signup_action_without_changes(self):
        self.execute("UPDATE settings SET value='1' WHERE key='locked'")
        before = self.execute("SELECT * FROM attendance ORDER BY person_id")
        for action in ("yes", "no", "clear", "gk"):
            with self.subTest(action=action):
                response = self.post("/update", person_id=1, action=action)
                self.assertEqual(response.status_code, 409)
        self.assertEqual(self.execute("SELECT * FROM attendance ORDER BY person_id"), before)

    def test_third_goalkeeper_is_rejected(self):
        response = self.post("/update", person_id=3, action="gk")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.execute("SELECT COUNT(*) FROM attendance WHERE gk=1"), [(2,)])

    def record_match(self, winner="dark"):
        admin = self.new_client(admin=True)
        self.post("/admin", client=admin, action="lock")
        self.post("/admin", client=admin, action="teams_generate")
        response = self.post("/admin", client=admin, action="match_record", winner=winner, match_date="2026-12-04")
        self.assertEqual(response.status_code, 302)
        match_id, teams_json = self.execute("SELECT id, teams_json FROM matches")[0]
        return admin, match_id, json.loads(teams_json)

    def test_wl_points_are_applied_exactly_once(self):
        admin, match_id, teams = self.record_match()
        for _ in range(2):
            self.post("/admin", client=admin, action="match_apply_wl", match_id=match_id)
        scores = dict(self.execute("SELECT id, wl FROM people"))
        for player in teams["team_dark"]:
            self.assertEqual(scores[player["id"]], 1)
        for player in teams["team_white"]:
            self.assertEqual(scores[player["id"]], -1)
        self.assertEqual(self.execute("SELECT wl_applied FROM matches WHERE id=?", (match_id,)), [(1,)])

    def test_draw_does_not_change_wl_points(self):
        admin, match_id, _ = self.record_match(winner="draw")
        self.post("/admin", client=admin, action="match_apply_wl", match_id=match_id)
        self.assertEqual(self.execute("SELECT COUNT(*) FROM people WHERE wl != 0"), [(0,)])

    def run_simultaneously(self, requests):
        barrier = Barrier(len(requests))
        original_connect = self.module._get_db

        def connect(db_path):
            conn = original_connect(db_path)
            barrier.wait(timeout=5)
            return conn

        with patch.object(self.module, "_get_db", side_effect=connect):
            with ThreadPoolExecutor(max_workers=len(requests)) as pool:
                return list(pool.map(lambda call: call(), requests))

    def test_simultaneous_signups_do_not_overbook_last_place(self):
        self.configure_roster(10, 9)
        clients = [self.new_client(), self.new_client()]
        responses = self.run_simultaneously([
            lambda: self.post("/update", client=clients[0], person_id=19, status="yes"),
            lambda: self.post("/update", client=clients[1], person_id=20, status="yes"),
        ])
        self.assertEqual([r.status_code for r in responses], [200, 200])
        self.assertEqual(self.execute("SELECT status, COUNT(*) FROM attendance WHERE status IS NOT NULL GROUP BY status ORDER BY status"), [("wait", 1), ("yes", 10)])

    def test_simultaneous_wl_requests_do_not_double_count(self):
        _, match_id, _ = self.record_match()
        clients = [self.new_client(admin=True), self.new_client(admin=True)]
        self.run_simultaneously([
            lambda: self.post("/admin", client=clients[0], action="match_apply_wl", match_id=match_id),
            lambda: self.post("/admin", client=clients[1], action="match_apply_wl", match_id=match_id),
        ])
        self.assertEqual(self.execute("SELECT COUNT(*) FROM people WHERE ABS(wl)=1"), [(16,)])

    def track_connections(self):
        connections = []

        def connect(db_path):
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            connections.append(conn)
            self.addCleanup(conn.close)
            return conn

        return connections, patch.object(self.module, "_get_db", side_effect=connect)

    def assert_closed(self, connections):
        self.assertTrue(connections)
        for conn in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute("SELECT 1")

    def test_invalid_admin_action_closes_connection(self):
        connections, tracked = self.track_connections()
        with tracked:
            response = self.post("/admin", client=self.new_client(admin=True), action="match_record", match_date="invalid")
        self.assertEqual(response.status_code, 302)
        self.assert_closed(connections)

    def test_successful_page_closes_shared_request_connection(self):
        connections, tracked = self.track_connections()
        with tracked:
            response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(connections), 1)
        self.assert_closed(connections)

    def test_initialization_failure_closes_connection(self):
        db_module = importlib.import_module("football_attendance.db")
        conn = db_module.get_db(self.db_path)
        self.addCleanup(conn.close)
        with patch.object(db_module, "get_db", return_value=conn):
            with patch.object(db_module, "_maybe_seed_players", side_effect=RuntimeError("seed failure")):
                with self.assertRaisesRegex(RuntimeError, "seed failure"):
                    db_module.init_db(self.db_path)
        self.assert_closed([conn])

    def test_duplicate_match_closes_connection_and_releases_write_lock(self):
        admin, _, _ = self.record_match()
        connections, tracked = self.track_connections()
        with tracked:
            self.post("/admin", client=admin, action="match_record", winner="dark", match_date="2026-12-04")
        self.assert_closed(connections)
        self.execute("UPDATE settings SET value='0' WHERE key='locked'")
        self.assertEqual(self.execute("SELECT COUNT(*) FROM matches"), [(1,)])

    def test_exception_closes_connection_and_rolls_back_partial_signup(self):
        self.configure_roster(10, 9)
        connections, tracked = self.track_connections()
        with tracked, patch.object(self.module, "log_event", side_effect=RuntimeError("simulated failure")):
            with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                self.post("/update", person_id=19, status="yes")
        self.assert_closed(connections)
        self.assertEqual(self.execute("SELECT status FROM attendance WHERE person_id=19"), [(None,)])
        self.assertEqual(self.post("/update", person_id=19, status="yes").status_code, 200)

    def test_failed_wl_update_rolls_back_all_points_and_can_be_retried(self):
        admin, match_id, _ = self.record_match()
        with patch.object(self.module, "log_event", side_effect=RuntimeError("simulated failure")):
            with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                self.post("/admin", client=admin, action="match_apply_wl", match_id=match_id)
        self.assertEqual(self.execute("SELECT COUNT(*) FROM people WHERE wl != 0"), [(0,)])
        self.assertEqual(self.execute("SELECT wl_applied FROM matches WHERE id=?", (match_id,)), [(0,)])
        self.post("/admin", client=admin, action="match_apply_wl", match_id=match_id)
        self.assertEqual(self.execute("SELECT COUNT(*) FROM people WHERE ABS(wl)=1"), [(16,)])


if __name__ == "__main__":
    unittest.main()
