"""Team page plan T2/T3: template-ready sections."""

import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import football_team_view as view


def result(date, venue, gf, ga, opp="Opp FC", home="Club", away="Opp FC"):
    r = "W" if gf > ga else "D" if gf == ga else "L"
    return {"event_id": date, "date": f"{date}T15:00Z", "venue": venue, "opponent": {"id": "9", "name": opp},
            "home": home if venue == "H" else opp, "away": opp if venue == "H" else home,
            "goals_for": gf, "goals_against": ga, "result": r, "completed": True}


def prediction(home, away, kickoff, probs):
    return {"league": "pl", "home_team": home, "away_team": away, "kickoff_utc": f"{kickoff}T15:00:00+00:00",
            "pre_dc_home": probs[0], "pre_dc_draw": probs[1], "pre_dc_away": probs[2], "match_id": "m" + kickoff}


class SectionTests(unittest.TestCase):
    def test_results_show_what_we_gave_the_actual_result(self):
        results = [result("2026-09-01", "H", 2, 0), result("2026-09-08", "A", 1, 1), result("2026-09-15", "A", 0, 1)]
        preds = [prediction("Club", "Opp FC", "2026-09-01", (60, 25, 15)),
                 prediction("Opp FC", "Club", "2026-09-08", (40, 30, 30))]
        rows = view.results_view(results, preds, "pl")
        self.assertEqual([r["date"][:10] for r in rows], ["2026-09-15", "2026-09-08", "2026-09-01"])
        self.assertEqual([r["gave"] for r in rows], [None, 30, 60])
        self.assertEqual(rows[2]["link"], "/match?match_id=m2026-09-01&league=pl")

    def test_away_win_uses_the_away_probability(self):
        rows = view.results_view([result("2026-09-08", "A", 2, 0)],
                                 [prediction("Opp FC", "Club", "2026-09-08", (50, 30, 20))], "pl")
        self.assertEqual(rows[0]["gave"], 20)

    def test_header_and_form(self):
        results = [result(f"2026-09-{d:02d}", "H", g, 1) for d, g in ((1, 2), (8, 1), (15, 0), (22, 3), (29, 1), (30, 2))]
        row = {"position": 2, "played": 6, "won": 3, "drawn": 2, "lost": 1, "goals_for": 9, "goals_against": 6,
               "points": 11, "team_name": "Club", "crest": "c.png"}
        head = view.header({"name": "Club", "logo": "l.png", "colour": "#dc052d"}, row, results, "Bundesliga",
                           "Arena", "Coach")
        self.assertEqual(head["position"], "2nd in the Bundesliga")
        self.assertEqual([c["result"] for c in head["form"]], ["D", "L", "W", "D", "W"])
        self.assertIn("11 pts", head["record"])
        self.assertEqual(view.league_phrase("La Liga"), "La Liga")
        self.assertEqual(view.league_phrase("Premier League"), "the Premier League")

    def test_tiles_carry_league_ranks(self):
        summary = {"played": 5, "goals_for": 2.0, "goals_against": 0.8, "xg_for": 1.9, "xg_against": None,
                   "possession": 61.4, "pass_pct": 88.2, "shots": 15.4, "clean_sheets": 2}
        tiles = view.season_tiles(summary, {"goals_for": (1, 18), "possession": (5, 18)})
        labels = [t["label"] for t in tiles]
        self.assertNotIn("xG against per match", labels)
        first = tiles[0]
        self.assertEqual((first["value"], first["rank"], first["top"]), ("2.00", "1st of 18", True))
        self.assertEqual(next(t for t in tiles if t["label"] == "Possession")["value"], "61%")
        self.assertEqual(view.season_tiles({"played": 0}, {}), [])

    def test_table_from_archived_season(self):
        teams = {"1": {"matches": [result("2025-09-01", "H", 2, 0, opp="B")]},
                 "2": {"matches": [result("2025-09-01", "A", 0, 2, opp="A")]}}
        rows = view.standings_from_season(teams, {"1": "A", "2": "B"})
        self.assertEqual([(r["position"], r["team_name"], r["points"]) for r in rows], [(1, "A", 3), (2, "B", 0)])

    def test_record_wording(self):
        self.assertIn("No settled forecasts", view.record_view({"matches": 0}, "Club", 2026)["text"])
        good = view.record_view({"matches": 10, "favourite_right": 7, "brier": 0.50, "league_brier": 0.60},
                                "Club", 2026)
        self.assertIn("won 7 of them (70%)", good["text"])
        self.assertEqual(good["comparison"], "more accurate than our forecasts across the league")


class ChartTests(unittest.TestCase):
    def test_xg_trend(self):
        matches = [{**result(f"2026-09-{d:02d}", "H", g, 1), "xg_for": x, "xg_against": 0.8}
                   for d, g, x in ((1, 2, 2.1), (8, 0, 1.2), (15, 3, 2.4))]
        chart = view.xg_trend(matches)
        self.assertEqual(len(chart["bars"]), 3)
        self.assertEqual((chart["goals_for"], chart["xg_for"]), (5, 5.7))
        self.assertIn("in line", chart["verdict"])
        self.assertEqual(len(chart["line"].split()), 3)
        self.assertIsNone(view.xg_trend(matches[:1]))

    def test_lineup_fills_formation_lines(self):
        codes = ["G", "CD-L", "CD-R", "LB", "RB", "AM", "LM", "RM", "F", "AM-L", "AM-R"]
        xi = {"formation": "4-2-3-1", "players": [{"id": str(i), "name": f"P{i} Name{i}", "position": c}
                                                  for i, c in enumerate(codes)]}
        players = view.lineup_view(xi, "bundesliga", "132")["players"]
        rows = sorted({p["y"] for p in players}, reverse=True)
        self.assertEqual(len(rows), 5)
        counts = [sum(1 for p in players if p["y"] == y) for y in rows]
        self.assertEqual(counts, [1, 4, 2, 3, 1])
        lm = next(p for p in players if p["position"] == "LM")
        self.assertGreater(lm["x"], 30)  # the double pivot stays central
        self.assertEqual(players[0]["href"], "/football/player/0?league=bundesliga&team=132")
        numbered = view.lineup_view(xi, "bundesliga", "132", {"0": "1", "8": "9"})["players"]
        self.assertEqual((numbered[0]["number"], numbered[0]["keeper"], numbered[8]["number"]), ("1", True, "9"))
        self.assertIsNone(numbered[1]["number"])

    def test_unknown_formation_uses_position_codes(self):
        xi = {"formation": None, "players": [{"id": "1", "name": "Keeper", "position": "G"}]}
        self.assertEqual(view.lineup_view(xi, "pl", None)["players"][0]["y"], 91)

    def test_goal_timing_and_leaders(self):
        timing = view.goal_timing_view({"labels": ["a", "b"], "scored": [4, 2], "conceded": [1, 0]})
        self.assertEqual(timing["rows"][0]["w_scored"], 100)
        self.assertIsNone(view.goal_timing_view({"labels": ["a"], "scored": [0], "conceded": [0]}))
        groups = view.leaders_view({"goals": [{"id": "7", "name": "A", "value": 6, "apps": 9}], "xa": []}, "pl", "1")
        self.assertEqual([g["key"] for g in groups], ["goals"])
        self.assertEqual(groups[0]["rows"][0]["href"], "/football/player/7?league=pl&team=1")


if __name__ == "__main__":
    unittest.main()
