"""Team page plan T1: ESPN club data and season aggregates from the archive."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_summary_archive as archive
import espn_teams
import team_season as ts

FIXTURES = WEB_ROOT / "tests" / "fixtures" / "espn_teams"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class EspnTeamsTests(unittest.TestCase):
    def test_standings(self):
        table = espn_teams.parse_standings(load("bundesliga_standings.json"))
        rows = table["rows"]
        self.assertEqual(len(rows), 18)
        self.assertEqual([r["position"] for r in rows], list(range(1, 19)))
        top = rows[0]
        self.assertEqual(top["won"] * 3 + top["drawn"], top["points"])
        self.assertEqual(top["goal_difference"], top["goals_for"] - top["goals_against"])
        self.assertEqual(top["zone"], "Champions League")
        self.assertEqual(rows[16]["zone"], "Relegation")
        self.assertEqual(table["season"], 2026)

    def test_results_from_the_clubs_side(self):
        matches = espn_teams.parse_schedule_events(load("bayern_results.json"), "132", "ger.1")
        self.assertTrue(matches)
        self.assertEqual(matches, sorted(matches, key=lambda m: m["date"]))
        done = [m for m in matches if m["completed"]]
        self.assertTrue(all(m["result"] in "WDL" for m in done))
        hamburg = next(m for m in matches if m["opponent"]["name"] == "Hamburg SV")
        self.assertEqual((hamburg["venue"], hamburg["goals_for"], hamburg["result"]), ("A", 0, "D"))

    def test_fixtures_are_league_only_and_upcoming(self):
        matches = espn_teams.parse_schedule_events(load("bayern_fixtures.json"), "132", "ger.1")
        upcoming = [m for m in matches if not m["completed"]]
        self.assertTrue(upcoming)
        self.assertEqual(upcoming[0]["stadium"], "Allianz Arena")
        self.assertEqual(upcoming[0]["venue"], "H")

    def test_team_info(self):
        team = espn_teams.parse_team(load("bayern_team.json"))
        self.assertEqual((team["id"], team["name"]), ("132", "Bayern Munich"))
        self.assertTrue(team["colour"].startswith("#"))
        self.assertEqual(team["record"]["gamesPlayed"], 11)

    def test_bad_shapes_raise(self):
        from espn_players import ShapeError
        for parse in (espn_teams.parse_standings, espn_teams.parse_team):
            with self.assertRaises(ShapeError):
                parse({})


def player(pid, name, position, starter=True, goals=0, assists=0, sub_in=False):
    return {"id": pid, "name": name, "position": position if starter else "SUB", "starter": starter,
            "subbed_in": sub_in, "subbed_out": False, "stats": {"G": goals, "A": assists}}


XI = ["G", "CD-L", "CD-R", "LB", "RB", "DM", "CM-L", "CM-R", "LW", "RW", "F"]


def match(event_id, date, home_goals, away_goals, events=(), home_players=None, formation="4-3-3"):
    home = home_players or [player(f"h{i}", f"Home {i}", pos, goals=home_goals if pos == "F" else 0)
                            for i, pos in enumerate(XI)]
    away = [player(f"a{i}", f"Away {i}", pos) for i, pos in enumerate(XI)]
    return {"event_id": event_id, "slug": "eng.1", "date": date,
            "teams": {"home": {"id": "1", "name": "Home FC", "score": str(home_goals)},
                      "away": {"id": "2", "name": "Away FC", "score": str(away_goals)}},
            "rosters": {"home": {"formation": formation, "players": home},
                        "away": {"formation": "4-4-2", "players": away}},
            "team_stats": {"home": {"possessionPct": "60", "totalPasses": "500", "accuratePasses": "450",
                                    "totalShots": "15"},
                           "away": {"possessionPct": "40", "totalPasses": "300", "accuratePasses": "240",
                                    "totalShots": "5"}},
            "events": list(events), "shots": []}


class SeasonTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        goal = lambda minute, team: {"type": "goal", "minute": minute, "team_id": team}
        archive.save(match("1", "2026-08-20T15:00Z", 2, 0, [goal("10'", "1"), goal("45'+2'", "1")]), self.root)
        archive.save(match("2", "2026-08-27T15:00Z", 1, 1, [goal("50'", "2"), {"type": "own-goal", "minute": "88'",
                                                                                  "team_id": "1"}]), self.root)
        rotated = [player(f"r{i}", f"Reserve {i}", pos) for i, pos in enumerate(XI)]
        archive.save(match("3", "2026-09-03T15:00Z", 0, 1, [goal("90'+4'", "2")], home_players=rotated,
                           formation="3-5-2"), self.root)
        archive.save(match("old", "2025-09-03T15:00Z", 5, 0), self.root)  # previous season
        self.season = ts.league_season("eng.1", 2026, root=self.root, db=self.root / "none.sqlite")
        self.home = self.season["teams"]["1"]

    def test_summary_and_ranks(self):
        summary = self.home["summary"]
        self.assertEqual(summary["played"], 3)
        self.assertEqual(dict(summary["record"]), {"W": 1, "D": 1, "L": 1})
        self.assertEqual((summary["goals_for"], summary["goals_against"]), (1.0, 0.67))
        self.assertEqual(summary["pass_pct"], 90.0)
        self.assertEqual(summary["clean_sheets"], 1)
        ranks = ts.ranks(self.season["teams"], "1")
        self.assertEqual(ranks["possession"], (1, 2))
        self.assertEqual(ranks["shots_against"], (1, 2))  # fewer is better

    def test_goal_timing_keeps_stoppage_time_in_its_half(self):
        timing = ts.goal_timing(self.home["matches"])
        self.assertEqual(timing["scored"], [1, 0, 1, 0, 0, 1])     # 10', 45'+2', own goal 88'
        self.assertEqual(timing["conceded"], [0, 0, 0, 1, 0, 1])   # 50', 90'+4'

    def test_last_and_most_used_xi(self):
        last = ts.last_xi(self.home["matches"])
        self.assertEqual((last["formation"], last["players"][0]["name"]), ("3-5-2", "Reserve 0"))
        most = ts.most_used_xi(self.home["matches"])
        self.assertEqual((most["formation"], most["matches"]), ("4-3-3", 2))
        self.assertEqual([p["name"] for p in most["players"]][:2], ["Home 0", "Home 1"])
        self.assertEqual(len({p["id"] for p in most["players"]}), 11)

    def test_leaders(self):
        top = ts.leaders(self.home["matches"], {"h10": 1.5}, {"h9": 0.4})
        self.assertEqual(top["goals"][0], {"id": "h10", "name": "Home 10", "value": 3, "apps": 2})
        self.assertEqual(top["xg"][0]["value"], 1.5)
        self.assertEqual(top["xa"][0]["name"], "Home 9")

    def test_cache_rebuilds_when_matches_arrive(self):
        archive.save(match("4", "2026-09-10T15:00Z", 3, 0), self.root)
        again = ts.league_season("eng.1", 2026, root=self.root, db=self.root / "none.sqlite")
        self.assertEqual(again["teams"]["1"]["summary"]["played"], 4)


class RecordTests(unittest.TestCase):
    def row(self, home, away, probs, result, kickoff="2026-09-01T15:00:00+00:00"):
        return {"league": "pl", "home_team": home, "away_team": away, "kickoff_utc": kickoff,
                "pre_dc_home": probs[0], "pre_dc_draw": probs[1], "pre_dc_away": probs[2], "actual_result": result}

    def test_record_against_league(self):
        rows = [self.row("Arsenal", "Chelsea", (60, 25, 15), "H"),
                self.row("Leeds", "Arsenal", (20, 30, 50), "H"),
                self.row("Everton", "Fulham", (40, 30, 30), "D"),
                self.row("Arsenal", "Spurs", (70, 20, 10), None),
                {**self.row("Arsenal", "Wolves", (50, 30, 20), "H"), "league": "laliga"}]
        record = ts.prediction_record(rows, "pl", ["Arsenal"])
        self.assertEqual((record["matches"], record["favourite_right"], record["league_matches"]), (2, 1, 3))
        self.assertLess(ts.prediction_record(rows[:1], "pl", ["Arsenal"])["brier"], record["brier"])

    def test_no_matches(self):
        self.assertEqual(ts.prediction_record([], "pl", ["Arsenal"]), {"matches": 0})


if __name__ == "__main__":
    unittest.main()
