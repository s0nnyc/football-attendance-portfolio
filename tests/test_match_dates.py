import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from football_attendance.dates import ordinal_day, upcoming_friday, upcoming_friday_label


class MatchDateTests(unittest.TestCase):
    def test_ordinal_suffixes(self):
        expected = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 11: "11th", 12: "12th", 13: "13th", 21: "21st"}
        for day, label in expected.items():
            with self.subTest(day=day):
                self.assertEqual(ordinal_day(day), label)

    def test_wednesday_points_to_this_friday_in_app_timezone(self):
        with patch.dict(os.environ, {"APP_TIMEZONE": "Europe/Bratislava"}, clear=False):
            now = datetime(2026, 9, 30, 8, 0, tzinfo=timezone.utc)
            self.assertEqual(upcoming_friday(now).isoformat(), "2026-10-02")
            self.assertEqual(upcoming_friday_label(now), "Fri 2nd Oct")

    def test_weekend_points_to_next_friday(self):
        with patch.dict(os.environ, {"APP_TIMEZONE": "Europe/Bratislava"}, clear=False):
            now = datetime(2026, 10, 3, 10, 0, tzinfo=timezone.utc)
            self.assertEqual(upcoming_friday(now).isoformat(), "2026-10-09")


if __name__ == "__main__":
    unittest.main()
