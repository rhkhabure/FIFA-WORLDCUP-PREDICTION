"""Key-player plan K1 candidate: accent-safe names, club aliases, current
squad check. The live prediction job still uses v1."""

import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import lineup_adjustment as la

ARSENAL_XI = ["David Raya", "Ben White", "William Saliba", "Piero Hincapié", "Gabriel Magalhães",
              "Martin Ødegaard", "Noni Madueke", "Eberechi Eze", "Bruno Guimarães", "Mikel Merino",
              "Viktor Gyökeres"]
ARSENAL_SQUAD = ARSENAL_XI + ["Bukayo Saka", "Kai Havertz", "Declan Rice", "Kepa Arrizabalaga"]


class NameMatchingTests(unittest.TestCase):
    def test_letters_unicode_does_not_decompose(self):
        self.assertTrue(la._name_in("Odegaard", ["Martin Ødegaard"]))
        self.assertTrue(la._name_in("Mac Allister", ["Alexis Mac Allister"]))
        self.assertTrue(la._name_in("Guehi", ["Marc Guéhi"]))
        self.assertFalse(la._name_in("Saka", ARSENAL_XI))

    def test_v1_had_the_o_slash_bug(self):
        # Documented fault: v1 marks Ødegaard absent although he starts.
        _, _, _ = la.compute_lineup_adjusted_odds("Arsenal", "x", ARSENAL_XI, [], 1.5, 1.0)
        self.assertIn("Odegaard", la.get_absent_key_players("Arsenal", ARSENAL_XI))


class ClubTableTests(unittest.TestCase):
    def test_app_names_find_the_table(self):
        for app, table in (("Man City", "Manchester City"), ("Man Utd", "Manchester United"),
                           ("Newcastle", "Newcastle United"), ("Coventry City", "Coventry"),
                           ("Spurs", "Tottenham"), ("Arsenal", "Arsenal")):
            self.assertEqual(la._key_table_for(app, "pl")[0], table, app)

    def test_other_leagues_and_loose_names_do_not_borrow_a_table(self):
        self.assertEqual(la._key_table_for("Barcelona", "laliga"), (None, {}))
        self.assertEqual(la._key_table_for("Barcelona", "pl"), (None, {}))


class AbsenceTests(unittest.TestCase):
    def test_departed_and_benched_are_separated(self):
        result = la.k1_absences("Arsenal", "pl", ARSENAL_XI, ARSENAL_SQUAD)
        self.assertEqual(sorted(result["absent"]), ["Havertz", "Saka"])   # in squad, not starting
        self.assertNotIn("Odegaard", result["absent"])
        self.assertEqual(result["departed"], [])
        departed = la.k1_absences("Arsenal", "pl", ARSENAL_XI, [p for p in ARSENAL_SQUAD if p != "Kai Havertz"])
        self.assertEqual(departed["departed"], ["Havertz"])

    def test_unknown_squad_counts_nobody(self):
        result = la.k1_absences("Arsenal", "pl", ARSENAL_XI, None)
        self.assertEqual(result["absent"], [])
        self.assertEqual(sorted(result["unchecked"]), ["Havertz", "Saka"])
        self.assertFalse(result["squad_checked"])

    def test_no_absences_means_no_change(self):
        squad = [p for p in ARSENAL_SQUAD if p not in ("Bukayo Saka", "Kai Havertz")]
        k1, lam, mu, _ = la.compute_lineup_adjusted_odds_k1(
            "Arsenal", "Brentford", ARSENAL_XI, [], 1.6, 1.1, league="pl",
            home_squad=squad, away_squad=[])
        base, base_lam, base_mu = la.compute_lineup_adjusted_odds("__none__", "__none__", [], [], 1.6, 1.1)
        self.assertEqual((k1, lam, mu), (base, base_lam, base_mu))

    def test_real_absence_lowers_attack(self):
        k1, lam, _, details = la.compute_lineup_adjusted_odds_k1(
            "Arsenal", "Brentford", ARSENAL_XI, [], 1.6, 1.1, league="pl",
            home_squad=ARSENAL_SQUAD, away_squad=[])
        self.assertLess(lam, 1.6)
        self.assertEqual(sorted(details["home"]["absent"]), ["Havertz", "Saka"])


if __name__ == "__main__":
    unittest.main()
