"""P6.5 NBA live candidate: serving parity, Elo timing, baselines."""

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from nba_api_client import _snapshot_from_pbp
from rebuild_nba_training_features import walk_serving_rule
from train_nba_live_candidate import (
    candidate_frame, game_bootstrap, score_time_table, served_frame,
)

HOME, AWAY = 10, 20


def _action(period, clock, team, home, away, kind="Made Shot"):
    return {"actionType": kind, "subType": "", "description": "", "teamId": team,
            "period": period, "clock": clock, "scoreHome": home, "scoreAway": away}


ACTIONS = [
    _action(1, "PT11M30.00S", HOME, 2, 0),
    _action(1, "PT11M00.00S", AWAY, None, None, kind="Foul"),
    _action(1, "PT10M40.00S", AWAY, 2, 3),
    _action(1, "PT10M10.00S", None, None, None, kind="Timeout"),
    _action(2, "PT09M00.00S", HOME, 4, 3),
    _action(2, "PT08M30.00S", AWAY, 4, 5),
]


class ServingParityTests(unittest.TestCase):
    def test_training_rows_equal_live_snapshot_at_each_score(self):
        rows = walk_serving_rule(ACTIONS, HOME)
        self.assertEqual(len(rows), 4)
        scored = [i for i, a in enumerate(ACTIONS) if a["scoreHome"] is not None]
        for row, idx in zip(rows, scored):
            action = ACTIONS[idx]
            game = {"home_team_id": HOME, "period": action["period"], "clock": action["clock"],
                    "home_score": action["scoreHome"], "away_score": action["scoreAway"]}
            snap = _snapshot_from_pbp(game, ACTIONS[:idx + 1], 1500.0, 1500.0, 0, 0.0, 0.0)
            for key in ("score_diff", "time_remaining_sec", "quarter", "quarter_time_elapsed_pct",
                        "is_overtime", "lead_changes_norm", "possession",
                        "home_in_bonus", "away_in_bonus"):
                self.assertAlmostEqual(float(row[key]), float(snap[key]), places=6, msg=(idx, key))


def _games():
    return pd.DataFrame({
        "game_id": ["0022400001", "0022400002", "0022500001"],
        "game_date": ["2024-10-22", "2024-10-23", "2025-10-21"],
        "team_id_home": [HOME, AWAY, HOME], "team_id_away": [AWAY, HOME, AWAY],
        "pts_home": [110, 100, 99], "pts_away": [100, 90, 98],
        "season": ["2024-25", "2024-25", "2025-26"], "start_year": [2024, 2024, 2025]})


class EloTests(unittest.TestCase):
    def test_elo_is_pregame_and_served_uses_frozen_ratings(self):
        rows = pd.DataFrame({"game_id": ["0022400001", "0022400002", "0022500001"],
                             "home_team_id": [HOME, AWAY, HOME], "away_team_id": [AWAY, HOME, AWAY],
                             "score_diff": [0, 0, 0], "time_remaining_sec": [2880.0] * 3,
                             "is_playoffs": [0, 0, 1]})
        frame = candidate_frame(rows, _games())
        self.assertEqual(frame.home_elo.iloc[0], 1500.0)          # nothing known yet
        self.assertGreater(frame.away_elo.iloc[1], 1500.0)        # game 1 winner, now away
        served = served_frame(frame, {str(HOME): 1600.0})
        self.assertEqual(list(served.home_elo), [1600.0, 1500.0, 1600.0])
        self.assertEqual(list(served.is_playoffs), [0, 0, 0])
        self.assertEqual(list(frame.is_playoffs), [0, 0, 1])


class BaselineTests(unittest.TestCase):
    def test_score_time_table_monotone_in_lead(self):
        train = pd.DataFrame({"score_diff": [10] * 20 + [-10] * 20,
                              "time_remaining_sec": [100.0] * 40,
                              "home_team_won": [1] * 18 + [0] * 2 + [0] * 18 + [1] * 2})
        p = score_time_table(train)(pd.DataFrame({"score_diff": [10, -10],
                                                  "time_remaining_sec": [100.0, 100.0]}))
        self.assertGreater(p[0], 0.8)
        self.assertLess(p[1], 0.2)

    def test_game_bootstrap_sign(self):
        frame = pd.DataFrame({"game_id": np.repeat(np.arange(50), 4), "home_team_won": 1})
        result = game_bootstrap(np.full(200, 0.9), np.full(200, 0.5), frame)
        self.assertEqual(result["games"], 50)
        self.assertLess(result["ci95"][1], 0)


if __name__ == "__main__":
    unittest.main()
