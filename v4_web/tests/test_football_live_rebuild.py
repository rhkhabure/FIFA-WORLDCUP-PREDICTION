"""P6.3 football live rebuild: goal timelines, lead changes, matching, baselines."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from v4_backend.feature_builder import DCStrengthLookup, lead_changes_from_goals
from fetch_espn_goal_timelines import months, parse_clock, parse_events
from rebuild_football_live_candidate import (
    FEATURES_11, PRIORS, build_snapshots, match_bootstrap, match_timelines,
    name_similarity, score_state_table, served_lead_changes,
)


class LeadChangeDefinitionTests(unittest.TestCase):
    def test_counts_each_time_a_team_goes_ahead(self):
        cases = {(): 0, ("home",): 1, ("home", "away"): 1, ("home", "away", "home"): 2,
                 ("home", "away", "away"): 2, ("home", "home", "away", "away"): 1,
                 ("away", "home", "home", "away", "away"): 3}
        for sides, expected in cases.items():
            self.assertEqual(lead_changes_from_goals(sides), expected, sides)

    def test_served_shortcut_matches_live_route(self):
        import routes.match as match_route

        seen = []

        class Stub:
            def build_feature_row(self, **kw):
                seen.append(kw["lead_changes"])
                return [0.0] * 11

        with patch.object(match_route, "dc_lookup", Stub()):
            for hs, as_ in ((0, 0), (2, 0), (0, 1), (1, 1), (3, 2)):
                match_route.live_feature_row("A", "B", "L", 30, hs, as_)
                self.assertEqual(seen[-1], served_lead_changes(hs, as_))


def _event(details, home=2, away=1, completed=True):
    return {"id": "1", "date": "2024-08-16T19:00Z", "competitions": [{
        "status": {"type": {"completed": completed}},
        "competitors": [
            {"id": "10", "homeAway": "home", "score": str(home), "team": {"displayName": "Home FC"}},
            {"id": "20", "homeAway": "away", "score": str(away), "team": {"displayName": "Away FC"}}],
        "details": details}]}


def _goal(team, clock, own=False):
    return {"scoringPlay": True, "team": {"id": team}, "clock": {"displayValue": clock},
            "ownGoal": own}


class EspnParsingTests(unittest.TestCase):
    def test_clock_and_months(self):
        self.assertEqual(parse_clock("45'+2'"), (45, 2))
        self.assertEqual(parse_clock("87'"), (87, 0))
        self.assertIsNone(parse_clock(""))
        self.assertEqual(months("202111", "202202"), ["202111", "202112", "202201", "202202"])

    def test_goals_sorted_with_own_goal_credited_to_benefiting_side(self):
        rows = parse_events({"events": [_event([
            _goal("10", "80'"), _goal("20", "12'"), _goal("10", "45'+1'", own=True),
            {"scoringPlay": False, "team": {"id": "10"}, "clock": {"displayValue": "5'"}}])]}, "L")
        goals = json.loads(rows[0]["goals_json"])
        self.assertEqual([(g["minute"], g["side"]) for g in goals],
                         [(12, "away"), (45, "home"), (80, "home")])
        self.assertTrue(rows[0]["timeline_complete"])

    def test_incomplete_and_unfinished(self):
        rows = parse_events({"events": [_event([_goal("10", "80'")]),
                                        _event([], completed=False)]}, "L")
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["timeline_complete"])


class MatchingTests(unittest.TestCase):
    def test_name_similarity(self):
        self.assertEqual(name_similarity("RB Leipzig", "RB Leipzig"), 1.0)
        self.assertGreater(name_similarity("Borussia M.Gladbach", "Borussia Mönchengladbach"), 0.6)
        self.assertLess(name_similarity("Arsenal", "Chelsea"), 0.45)

    def test_picks_best_name_among_same_score_candidates(self):
        history = pd.DataFrame({
            "league": ["L"], "season": ["2425"], "date": [pd.Timestamp("2024-08-16 19:00")],
            "home_team": ["Manchester United"], "away_team": ["Fulham"],
            "home_goals": [1], "away_goals": [0]})
        espn = pd.DataFrame({
            "league": ["L", "L", "L"], "espn_id": ["a", "b", "c"],
            "date_utc": ["2024-08-16T19:00Z", "2024-08-16T19:00Z", "2024-08-30T19:00Z"],
            "home_team": ["Everton", "Manchester United", "Manchester United"],
            "away_team": ["Brighton", "Fulham", "Fulham"],
            "home_goals": [1, 1, 1], "away_goals": [0, 0, 0],
            "goals_json": ["[]", "[1]", "[2]"], "timeline_complete": [True, True, True]})
        out = match_timelines(history, espn)
        self.assertEqual(out.espn_id.iloc[0], "b")


class SnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dc = DCStrengthLookup(PRIORS)

    def test_real_minutes_and_stoppage(self):
        goals = [{"minute": 12, "added": 0, "side": "away"},
                 {"minute": 45, "added": 2, "side": "home"},
                 {"minute": 88, "added": 0, "side": "home"}]
        row = pd.Series({"league": "ENG-Premier League", "season": "2425",
                         "home_team": "Arsenal", "away_team": "Chelsea",
                         "home_goals": 2, "away_goals": 1, "goals_json": json.dumps(goals)})
        snaps = pd.DataFrame(build_snapshots(row, self.dc))
        self.assertIn(12, set(snaps.minute))
        at45 = snaps[snaps.minute == 45].iloc[0]
        self.assertEqual((at45.goal_diff, at45.is_second_half), (0, 0))
        last = snaps.iloc[-1]
        self.assertEqual((last.minute, last.goal_diff, last.outcome), (90, 1, 2))
        self.assertAlmostEqual(last.lead_changes_norm, 2 / 3)        # away, then home ahead
        self.assertAlmostEqual(last.lead_changes_served_norm, 1 / 3)
        self.assertEqual(list(snaps.columns[4:4 + len(FEATURES_11)]), FEATURES_11)


class BaselineTests(unittest.TestCase):
    def test_score_state_table_is_a_distribution(self):
        train = pd.DataFrame({"goal_diff": [1, 1, -1, 0], "minute": [80, 85, 10, 0],
                              "outcome": [2, 2, 0, 1]})
        p = score_state_table(train)(train)
        np.testing.assert_allclose(p.sum(1), 1.0)
        self.assertGreater(p[0, 2], p[0, 0])

    def test_match_bootstrap_favours_better_forecast(self):
        frame = pd.DataFrame({"match_id": np.repeat(np.arange(40), 3), "outcome": 0})
        good = np.tile([0.8, 0.1, 0.1], (120, 1))
        flat = np.full((120, 3), 1 / 3)
        result = match_bootstrap(good, flat, frame)
        self.assertEqual(result["matches"], 40)
        self.assertLess(result["ci95"][1], 0)


if __name__ == "__main__":
    unittest.main()
