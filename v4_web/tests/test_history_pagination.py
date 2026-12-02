"""/history table is paginated; statistics still use every row (plan P1)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main


class HistoryPaginationTests(unittest.TestCase):
    def test_slices(self):
        rows = list(range(120))
        first = main.history_page_slice(rows, None)
        self.assertEqual((first["finished"][0], len(first["finished"])), (0, 50))
        self.assertEqual(first["history_page"], {"page": 1, "pages": 3, "total": 120, "first": 1, "last": 50})
        last = main.history_page_slice(rows, "3")
        self.assertEqual((last["finished"], last["history_page"]["last"]), (rows[100:], 120))

    def test_bad_and_out_of_range_pages(self):
        rows = list(range(10))
        self.assertEqual(main.history_page_slice(rows, "abc")["history_page"]["page"], 1)
        self.assertEqual(main.history_page_slice(rows, "99")["history_page"]["page"], 1)
        self.assertEqual(main.history_page_slice([], "1")["history_page"],
                         {"page": 1, "pages": 1, "total": 0, "first": 0, "last": 0})


if __name__ == "__main__":
    unittest.main()
