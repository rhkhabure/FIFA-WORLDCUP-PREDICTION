"""Season labels are computed from the date."""

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import club_locations as cl


class SeasonLabelTests(unittest.TestCase):
    def test_season_label(self):
        self.assertEqual(cl.current_season_label(date(2026, 12, 2)), "2026/27")
        self.assertEqual(cl.current_season_label(date(2027, 5, 30)), "2026/27")
        self.assertEqual(cl.current_season_label(date(2027, 8, 1)), "2027/28")


if __name__ == "__main__":
    unittest.main()
