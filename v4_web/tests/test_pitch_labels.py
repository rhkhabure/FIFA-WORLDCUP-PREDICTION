"""Pitch graphic labels: short, escaped, linked and not overlapping."""

import re
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

from utils import PITCH_CHAR_W, PITCH_FONT, PITCH_LABEL_MAX, generate_pitch_svg_horizontal, pitch_label

LABEL = re.compile(r'<text x="([\d.]+)" y="([\d.]+)" fill="white" font-family="[^"]+" '
                   r'font-size="6px" text-anchor="middle" style="[^"]+">([^<]*)</text>')

BRENTFORD = ["Caoimhín Kelleher", "Michael Kayode", "Keane Lewis-Potter", "Sepp van den Berg",
             "Kristoffer Ajer", "Dango Ouattara", "Vitaly Janelt", "Kevin Schade",
             "Mikkel Damsgaard", "Mamadou Sangare", "Jaidon Anthony"]
ARSENAL = ["David Raya", "Ben White", "William Saliba", "Piero Hincapié", "Gabriel Magalhães",
           "Martin Ødegaard", "Noni Madueke", "Eberechi Eze", "Bruno Guimarães", "Mikel Merino",
           "Viktor Gyökeres"]


def labels(svg):
    return [(float(x), float(y), text) for x, y, text in LABEL.findall(svg)]


class PitchLabelTests(unittest.TestCase):
    def test_surnames_keep_particles(self):
        self.assertEqual(pitch_label("Virgil van Dijk"), "van Dijk")
        self.assertEqual(pitch_label("Alexis Mac Allister"), "Mac Allister")
        self.assertEqual(pitch_label("Kevin De Bruyne"), "De Bruyne")
        self.assertEqual(pitch_label("Sepp van den Berg"), "van den Berg")
        self.assertEqual(pitch_label("Pedri"), "Pedri")
        self.assertEqual(pitch_label(""), "")

    def test_long_names_are_shortened(self):
        label = pitch_label("Trent Alexander-Arnold")
        self.assertLessEqual(len(label), PITCH_LABEL_MAX)
        self.assertTrue(label.endswith("…"))

    def test_labels_never_overlap_or_leave_the_pitch(self):
        for home_f, away_f in (("4-2-3-1", "4-2-3-1"), ("4-3-3", "4-4-2"), ("3-5-2", "5-3-2")):
            svg = generate_pitch_svg_horizontal(home_f, away_f, home_players=BRENTFORD,
                                                away_players=ARSENAL, home_team="Brentford",
                                                away_team="Arsenal")
            boxes = [(x - len(t) * PITCH_CHAR_W / 2, y - PITCH_FONT, x + len(t) * PITCH_CHAR_W / 2, y + 1.5)
                     for x, y, t in labels(svg)]
            self.assertEqual(len(boxes), 22)
            for i, a in enumerate(boxes):
                self.assertGreaterEqual(a[0], 0)
                self.assertLessEqual(a[2], 320)
                for b in boxes[i + 1:]:
                    overlap = a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
                    self.assertFalse(overlap, (home_f, away_f, a, b))

    def test_names_are_escaped_and_linked(self):
        svg = generate_pitch_svg_horizontal(
            home_players=["A & <B>"] * 11, away_players=ARSENAL, home_team="Brentford",
            away_team="Arsenal", player_hrefs={"Martin Ødegaard": "/football/player/203669?league=pl&team=359"})
        self.assertNotIn("<B>", svg)
        self.assertIn("&lt;B&gt;", svg)
        self.assertIn('href="/football/player/203669?league=pl&amp;team=359"', svg)
        self.assertIn("<title>Martin Ødegaard</title>", svg)
        self.assertIn("/player?name=Ben%20White&amp;team=Arsenal", svg)  # fallback link


if __name__ == "__main__":
    unittest.main()
