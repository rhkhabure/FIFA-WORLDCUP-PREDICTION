"""Player page plan F4: Melios Dira xG model, shot table and player figures."""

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
import football_player_view as view
import football_xg as xg

MODEL = xg.load_model()


def shot(kind, text, x=0.15, y=0.5, team="Home FC", who=("Ann Striker",)):
    return {"type": kind, "text": text, "x": x, "y": y, "team": team, "minute": "10'",
            "participants": list(who)}


def match(event_id="1", date="2026-10-01T15:00Z", shots=()):
    return {"event_id": event_id, "slug": "eng.1", "date": date,
            "teams": {"home": {"id": "10", "name": "Home FC", "score": "2"},
                      "away": {"id": "20", "name": "Away FC", "score": "0"}},
            "rosters": {"home": {"players": [{"id": "p1", "name": "Ann Striker"}, {"id": "p2", "name": "Bo Maker"}]},
                        "away": {"players": [{"id": "p9", "name": "Cy Keeper"}]}},
            "shots": list(shots), "events": [], "team_stats": {}}


class FeatureTests(unittest.TestCase):
    def test_committed_model_passed_its_gates(self):
        self.assertIsNotNone(MODEL)
        self.assertTrue(all(json.loads(xg.MODEL_PATH.read_text(encoding="utf-8"))["gates"].values()))

    def test_unpassed_model_is_not_served(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        path = folder / "m.json"
        path.write_text(json.dumps({**MODEL, "passed": False}), encoding="utf-8")
        self.assertIsNone(xg.load_model(path))
        xg._model_cache.clear()

    def test_close_central_shot_beats_long_range(self):
        close = xg.shot_features(shot("shot-on-target", "Shot from the centre of the box", x=0.15))
        far = xg.shot_features(shot("shot-off-target", "Shot from outside the box", x=0.5))
        self.assertGreater(xg.shot_xg(MODEL, close), 3 * xg.shot_xg(MODEL, far))

    def test_penalties_use_the_learned_rate_and_own_goals_are_skipped(self):
        pen = xg.shot_features(shot("penalty---scored", "Goal! converts the penalty"))
        self.assertEqual(xg.shot_xg(MODEL, pen), MODEL["penalty_rate"])
        self.assertIsNone(xg.shot_features(shot("own-goal", "Own Goal by someone")))

    def test_both_espn_coordinate_formats_give_metres(self):
        # to 2025/26: x is the distance from goal as a share of half the pitch
        self.assertEqual(xg.shot_position(0.2, 0.5), (10.5, 0.5))
        # from 2026/27: 0-100 over the whole pitch, attacking towards 100
        self.assertEqual(xg.shot_position(90, 50), (10.5, 0.5))
        self.assertAlmostEqual(xg.geometry(0.2, 0.5)[0], xg.geometry(90, 50)[0])
        self.assertEqual(xg.pitch_point(90, 30), (0.1, 0.3))
        self.assertIsNone(xg.pitch_point(None, 0.5))

    def test_same_shot_same_xg_in_both_formats(self):
        old = xg.shot_features(shot("shot-on-target", "Shot from the centre of the box", x=0.2, y=0.45))
        new = xg.shot_features(shot("shot-on-target", "Shot from the centre of the box", x=90, y=45))
        self.assertAlmostEqual(xg.shot_xg(MODEL, old), xg.shot_xg(MODEL, new))


class TableTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.db = self.root / "xg.sqlite"
        shots = [shot("goal", "Goal! Ann Striker shot from the centre of the box. Assisted by Bo Maker.",
                      who=("Ann Striker", "Bo Maker")),
                 shot("shot-off-target", "Ann Striker shot from outside the box", x=0.45),
                 shot("penalty---scored", "Goal! Ann Striker converts the penalty"),
                 shot("shot-blocked", "Cy Keeper shot blocked", team="Away FC", who=("Cy Keeper",))]
        archive.save(match(shots=shots), self.root)
        self.assertEqual(xg.update(self.root, self.db, MODEL), 1)

    def test_update_is_idempotent(self):
        self.assertEqual(xg.update(self.root, self.db, MODEL), 0)

    def test_player_season_figures(self):
        stats = xg.player_season("p1", 2026, "eng.1", db=self.db)
        self.assertEqual((stats["shots"], stats["np_shots"], stats["penalties"]), (3, 2, 1))
        self.assertEqual((stats["goals"], stats["np_goals"], stats["penalty_goals"]), (2, 1, 1))
        self.assertAlmostEqual(stats["goals_minus_xg"], 1 - stats["np_xg"], places=2)
        self.assertEqual(len(stats["map"]), 3)

    def test_assister_gets_xa(self):
        stats = xg.player_season("p2", 2026, "eng.1", db=self.db)
        self.assertEqual((stats["shots"], stats["key_passes"], stats["assists_from_shots"]), (0, 1, 1))
        self.assertGreater(stats["xa"], 0)

    def test_other_season_is_empty(self):
        self.assertEqual(xg.player_season("p1", 2024, "eng.1", db=self.db)["shots"], 0)


class ViewTests(unittest.TestCase):
    STATS = {"shots": 30, "np_shots": 28, "np_xg": 6.2, "np_goals": 9, "goals_minus_xg": 2.8,
             "xg_per_shot": 0.22, "big_chances": 7, "xa": 1.4, "key_passes": 12, "penalties": 2,
             "penalty_goals": 1, "matches_scored": 150,
             "map": [{"nx": 0.1, "ny": 0.5, "xg": 0.25, "goal": True, "penalty": False, "header": False,
                      "minute": "12'", "date": "2026-10-01"},
                     {"nx": 0.2, "ny": 0.4, "xg": 0.04, "goal": False, "penalty": False, "header": True,
                      "minute": "80'", "date": "2026-10-08"}]}

    def test_tiles_and_verdict(self):
        result = view.xg_view(self.STATS, goalkeeper=False)
        self.assertEqual([t["label"] for t in result["tiles"]],
                         ["xG", "Goals − xG", "xG per shot", "Big chances", "xA", "Penalties"])
        self.assertIn("above expectation", result["verdict"])
        self.assertEqual(result["tiles"][1]["value"], "+2.8")

    def test_map_points_in_pitch_units_goals_last(self):
        points = view.xg_view(self.STATS, goalkeeper=False)["points"]
        self.assertEqual([p["goal"] for p in points], [False, True])
        self.assertEqual((points[1]["x"], points[1]["y"]), (34.0, 10.5))

    def test_small_samples_and_goalkeepers(self):
        few = {**self.STATS, "np_shots": 4}
        self.assertIn("Too few shots", view.xg_view(few, False)["verdict"])
        self.assertIsNone(view.xg_view(self.STATS, goalkeeper=True))
        self.assertIsNone(view.xg_view(None, goalkeeper=False))
        self.assertTrue(view.xg_view({"shots": 0, "key_passes": 0, "matches_scored": 5}, False)["empty"])

    def test_negative_difference_uses_a_true_minus(self):
        result = view.xg_view({**self.STATS, "goals_minus_xg": -2.0}, False)
        self.assertEqual(result["tiles"][1]["value"], "−2.0")
        self.assertIn("fewer than the chances", result["verdict"])


if __name__ == "__main__":
    unittest.main()
