import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routes import nba as nba_routes

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates"
PAGES_SHOWING_PREGAME = (
    "nba_hub.html",
    "nba_match.html",
    "nba_history.html",
    "nba_team.html",
)


class NBAPregameCaveatTests(unittest.TestCase):
    def test_flag_is_exposed_to_nba_templates(self):
        self.assertIn("nba_pregame_caveat", nba_routes.templates.env.globals)

    def test_caveat_renders_when_enabled(self):
        env = nba_routes.templates.env
        html = env.get_template("_nba_pregame_caveat.html").render(
            nba_pregame_caveat=True
        )
        self.assertIn('data-testid="nba-pregame-caveat"', html)
        self.assertIn("Pregame odds under review", html)

    def test_caveat_hidden_when_disabled(self):
        env = nba_routes.templates.env
        html = env.get_template("_nba_pregame_caveat.html").render(
            nba_pregame_caveat=False
        )
        self.assertNotIn("nba-pregame-caveat", html)

    def test_every_page_with_pregame_odds_includes_caveat(self):
        for page in PAGES_SHOWING_PREGAME:
            with self.subTest(page=page):
                source = (TEMPLATE_DIR / page).read_text(encoding="utf-8")
                self.assertIn('{% include "_nba_pregame_caveat.html" %}', source)


if __name__ == "__main__":
    unittest.main()
