"""NBA training-feature rebuild (plan WS5)."""

import sys
import unittest
from pathlib import Path

import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from build_feature_baseline import select_split
from rebuild_nba_training_features import (
    replay_elo,
    season_of,
    walk_serving_rule,
    walk_training_rule,
)

HOME, AWAY = 1, 2


def _action(kind, team, home=None, away=None, period=1, clock="PT10M00.00S"):
    return {"actionType": kind, "subType": "", "description": "", "teamId": team,
            "period": period, "clock": clock, "scoreHome": home, "scoreAway": away}


GAME = [
    _action("period", 0, 0, 0),             # score-bearing, team-less
    _action("Made Shot", HOME, 2, 0),
    _action("Missed Shot", AWAY),           # no score -> no row
    _action("Made Shot", AWAY, 2, 3),       # lead change? no: first leader was home
    _action("Made Shot", HOME, 4, 3),       # lead change home->away->home
    _action("period", 0, 4, 3, period=1, clock="PT00M00.00S"),
]


class TrainingRuleTests(unittest.TestCase):
    def test_one_row_per_score_bearing_action(self):
        self.assertEqual(len(walk_training_rule(GAME, HOME)), 5)

    def test_possession_zero_on_team_less_rows(self):
        rows = walk_training_rule(GAME, HOME)
        self.assertEqual([r["possession"] for r in rows], [0.0, 1.0, 0.0, 1.0, 0.0])

    def test_lead_changes_divided_by_score_bearing_rows(self):
        rows = walk_training_rule(GAME, HOME)
        # home led, away took lead (1), home retook lead (2); 5 rows at the end
        self.assertAlmostEqual(rows[-1]["lead_changes_norm"], 2 / 5)

    def test_serving_rule_differs(self):
        serving = walk_serving_rule(GAME, HOME)
        self.assertEqual(len(serving), 3)  # score changes only
        self.assertAlmostEqual(serving[-1]["lead_changes_norm"], 2 / 3)

    def test_fouls_reset_each_period_and_set_bonus(self):
        game = [_action("Foul", AWAY) for _ in range(5)] + [_action("Made Shot", HOME, 2, 0)]
        game += [_action("Made Shot", HOME, 4, 0, period=2)]
        rows = walk_training_rule(game, HOME)
        self.assertEqual([r["home_in_bonus"] for r in rows], [1, 0])


class EloAndSplitTests(unittest.TestCase):
    def test_season_from_game_id(self):
        self.assertEqual(season_of("0021800001"), "2018-19")
        self.assertEqual(season_of("0049900001"), "1999-00")

    def test_replay_regresses_at_season_start(self):
        games = pd.DataFrame({
            "season": ["2018-19", "2019-20"],
            "team_id_home": [HOME, HOME], "team_id_away": [AWAY, AWAY],
            "pts_home": [100, 100], "pts_away": [90, 90],
        })
        pre_home, _, _ = replay_elo(games, k=20, hca=0, carry=0.5, mov=False)
        self.assertEqual(pre_home[0], 1500.0)
        self.assertAlmostEqual(pre_home[1], 1500.0 + 0.5 * 10.0)

    def test_season_subset_split(self):
        frame = pd.DataFrame({"season": ["2018-19", "2023-24", "2024-25"]})
        spec = {"method": "season_subset", "seasons": ["2018-19", "2023-24"]}
        self.assertEqual(list(select_split(frame, spec)), [0, 1])


if __name__ == "__main__":
    unittest.main()
