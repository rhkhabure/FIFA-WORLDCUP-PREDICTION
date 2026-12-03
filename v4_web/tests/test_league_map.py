"""Team map plan M1-M3: geometry, clusters, arcs and the map view."""

import math
import sys
import unittest
from pathlib import Path
from unittest import mock

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import league_map
import team_map_view


class GeometryTests(unittest.TestCase):
    def test_outlines_exist_for_all_leagues(self):
        for league in ("pl", "laliga", "bundesliga", "seriea", "ligue1"):
            path, proj = league_map.outline_path(league)
            self.assertTrue(path.startswith("M"))
            self.assertGreater(min(proj.width, proj.height), 300)

    def test_projection_fits_the_viewbox(self):
        _, proj = league_map.outline_path("pl")
        bbox = league_map.outline("pl")["bbox"]
        x0, y0 = proj(bbox[0], bbox[3])
        x1, y1 = proj(bbox[2], bbox[1])
        self.assertEqual((x0, y0), (league_map.PAD, league_map.PAD))
        self.assertAlmostEqual(x1, proj.width - league_map.PAD, delta=0.2)
        self.assertAlmostEqual(y1, proj.height - league_map.PAD, delta=0.2)
        self.assertAlmostEqual(max(proj.width, proj.height), league_map.WIDTH, delta=0.2)

    def test_london_style_clusters_fan_out(self):
        _, proj = league_map.outline_path("pl")
        london = [{"id": str(i), "lat": 51.5 + i * 0.01, "lon": -0.1 + i * 0.01} for i in range(6)]
        far = [{"id": "far", "lat": 54.9, "lon": -1.6}]
        placed = {c["id"]: c for c in league_map.place_clubs(london + far, proj)}
        self.assertIsNone(placed["far"]["cluster"])
        self.assertEqual((placed["far"]["cx"], placed["far"]["cy"]), (placed["far"]["x"], placed["far"]["y"]))
        crests = [(placed[str(i)]["cx"], placed[str(i)]["cy"]) for i in range(6)]
        self.assertEqual(len({placed[str(i)]["cluster"] for i in range(6)}), 1)
        gaps = [math.dist(a, b) for i, a in enumerate(crests) for b in crests[i + 1:]]
        self.assertGreaterEqual(min(gaps), league_map.CREST * 0.95)  # no overlapping crests

    def test_no_two_crests_overlap_in_any_league(self):
        import espn_players
        for league in ("pl", "laliga", "bundesliga", "seriea", "ligue1"):
            _, proj = league_map.outline_path(league)
            rows = [r for r in league_map.stadiums().get(league, {}).values()]
            placed = league_map.place_clubs(rows, proj)
            for i, a in enumerate(placed):
                for b in placed[i + 1:]:
                    clear = (abs(a["cx"] - b["cx"]) >= league_map.MIN_GAP_X - 1
                             or abs(a["cy"] - b["cy"]) >= league_map.MIN_GAP_Y - 1)
                    self.assertTrue(clear, (league, a["name"], b["name"]))

    def test_distance_and_arc(self):
        self.assertAlmostEqual(league_map.km((51.5074, -0.1278), (53.4808, -2.2426)), 262, delta=3)
        self.assertTrue(league_map.arc(0, 0, 100, 0).startswith("M0.0,0.0 Q50.0,22.0 100.0,0.0"))


def event(eid, date, home, away, hid, aid, state="pre", probs=None, pick=None, top=None):
    team = lambda name, tid: {"id": tid, "name": name, "short": name, "abbr": name[:3].upper(), "logo": None, "score": None}
    return {"id": eid, "date": date, "state": state, "completed": False, "home": team(home, hid), "away": team(away, aid),
            "probs": probs, "pick": pick, "pick_label": {"home": home, "away": away, "draw": "Draw"}.get(pick),
            "top": top, "link": None, "when": date}


class MapViewTests(unittest.TestCase):
    STADIUMS = {"pl": {"1": {"name": "North FC", "stadium": "North Park", "city": "Newcastle", "lat": 54.97, "lon": -1.62},
                       "2": {"name": "South FC", "stadium": "South Ground", "city": "Brighton", "lat": 50.86, "lon": -0.08},
                       "3": {"name": "City A", "stadium": "A Arena", "city": "Manchester", "lat": 53.48, "lon": -2.20},
                       "4": {"name": "City B", "stadium": "B Arena", "city": "Manchester", "lat": 53.46, "lon": -2.29}}}

    def build(self):
        teams = [{"id": tid, "name": row["name"], "abbr": row["name"][:3].upper(), "logo": None, "color": "112233"}
                 for tid, row in self.STADIUMS["pl"].items()] + [{"id": "5", "name": "Nowhere", "abbr": "NOW", "logo": None}]
        table = [{"team_id": tid, "position": i, "points": 30 - 3 * i, "played": 10, "goal_difference": 5 - i,
                  "zone": None} for i, tid in enumerate(["3", "1", "4", "2", "5"], 1)]
        events = [event("e1", "2026-12-05T15:00Z", "North FC", "South FC", "1", "2", probs={"home": 60, "draw": 25, "away": 15},
                        pick="home", top=60),
                  event("e2", "2026-12-06T15:00Z", "City A", "City B", "3", "4"),
                  event("e3", "2026-12-20T15:00Z", "South FC", "City A", "2", "3")]
        with mock.patch.object(league_map, "stadiums", return_value=self.STADIUMS):
            return team_map_view.build("pl", "Premier League", teams, table, None, events, {}, {})

    def test_build(self):
        m = self.build()
        self.assertEqual([c["name"] for c in m["clubs"]][:2], ["City A", "North FC"])
        self.assertEqual(m["missing"], ["Nowhere"])
        self.assertEqual(len(m["mapped"]), 4)
        self.assertEqual(len(m["arcs"]), 2)                        # e3 is beyond the next round
        north = next(a for a in m["arcs"] if a["home"] == "North FC")
        self.assertGreater(north["km"], 450)
        self.assertEqual(north["pick"], "home")
        self.assertEqual(m["clubs"][0]["heat"], "hsl(140 72% 42%)")  # top of the table is green

    def test_facts_and_derby(self):
        facts = {f["label"]: f for f in self.build()["facts"]}
        self.assertIn("Longest trip this round", facts)
        self.assertEqual(facts["Football capital"]["text"], "clubs in Manchester")
        self.assertIn("City A and City B", facts["Closest neighbours"]["text"])

    def test_next_fixture_on_each_club(self):
        north = next(c for c in self.build()["clubs"] if c["id"] == "1")
        self.assertEqual((north["next"]["venue"], north["next"]["opponent"]["name"], north["next"]["top"]), ("H", "South FC", 60))


if __name__ == "__main__":
    unittest.main()
