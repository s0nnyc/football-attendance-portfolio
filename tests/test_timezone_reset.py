import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from football_attendance.db import init_db, set_setting
from football_attendance.reset import get_current_reset_window, maybe_reset_attendance


class TimezoneResetTests(unittest.TestCase):
    def test_reset_boundary_is_ten_in_bratislava_during_summer(self):
        with patch.dict(
            os.environ,
            {
                "APP_TIMEZONE": "Europe/Bratislava",
                "ATTENDANCE_RESET_WEEKDAY": "2",
                "ATTENDANCE_RESET_HOUR": "10",
                "ATTENDANCE_RESET_MINUTE": "0",
            },
            clear=False,
        ):
            _, scheduled = get_current_reset_window(datetime(2026, 8, 12, 8, 5, tzinfo=timezone.utc))

        self.assertEqual(scheduled.isoformat(), "2026-08-12T10:00:00+02:00")

    def test_reset_boundary_is_ten_in_bratislava_during_winter(self):
        with patch.dict(os.environ, {"APP_TIMEZONE": "Europe/Bratislava"}, clear=False):
            _, scheduled = get_current_reset_window(datetime(2026, 12, 2, 9, 5, tzinfo=timezone.utc))

        self.assertEqual(scheduled.isoformat(), "2026-12-02T10:00:00+01:00")

    def test_attendance_is_not_cleared_before_local_ten(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / "attendance.db")
            with patch.dict(
                os.environ,
                {"APP_TIMEZONE": "Europe/Bratislava", "ENABLE_WEEKLY_RESET": "1"},
                clear=False,
            ):
                init_db(db_path)
                conn = sqlite3.connect(db_path)
                conn.execute("INSERT INTO people (name) VALUES ('Test Player')")
                person_id = conn.execute("SELECT id FROM people").fetchone()[0]
                conn.execute("INSERT INTO attendance (person_id, status) VALUES (?, 'yes')", (person_id,))
                set_setting(conn, "attendance_last_reset", "2026-08-05T10:00:00+02:00")
                conn.commit()
                conn.close()

                maybe_reset_attendance(db_path, now=datetime(2026, 8, 12, 7, 59, tzinfo=timezone.utc))
                conn = sqlite3.connect(db_path)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0], 1)
                conn.close()

                maybe_reset_attendance(db_path, now=datetime(2026, 8, 12, 8, 0, tzinfo=timezone.utc))
                conn = sqlite3.connect(db_path)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0], 0)
                event = conn.execute("SELECT activity FROM events ORDER BY id DESC LIMIT 1").fetchone()[0]
                conn.close()

        self.assertIn("2026-08-12 10:00 CEST", event)


if __name__ == "__main__":
    unittest.main()
