"""Player page plan F2: football player page helpers and template states."""

import json
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_players as ep
import football_player_view as view

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "espn_players"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


ROSTER = ep.parse_roster(load("arsenal_roster"))
GAMELOG = ep.parse_gamelog(load("odegaard_gamelog"))
KEEPER_LOG = ep.parse_gamelog(load("raya_gamelog"))
BIO = ep.parse_athlete(load("odegaard_athlete"))
PREDICTIONS = [
    # Arsenal v Man City on 29 Nov, logged with the app's short names.
    {"match_id": "2645300", "league": "pl", "home_team": "Arsenal", "away_team": "Man City",
     "kickoff_utc": "2026-11-29T16:30:00Z", "pre_dc_home": 48.1, "pre_dc_draw": 26.0, "pre_dc_away": 25.9},
    # Same clubs, other competition: must not be linked.
    {"match_id": "cup-1", "league": "copadelrey", "home_team": "Arsenal", "away_team": "Man City",
     "kickoff_utc": "2026-11-29T16:30:00Z"},
    {"match_id": "2645321", "league": "pl", "home_team": "Brentford", "away_team": "Arsenal",
     "kickoff_utc": "2026-12-02T20:15:00Z", "pre_dc_home": 22.8, "pre_dc_draw": 34.0, "pre_dc_away": 43.3},
]


class PredictionMatchingTests(unittest.TestCase):
    def test_finds_our_fixture_by_names_and_kickoff(self):
        row = view.find_prediction(PREDICTIONS, "pl", "2026-11-29T16:30:00+00:00",
                                   "Arsenal", "Manchester City")
        self.assertEqual(row["match_id"], "2645300")
        self.assertEqual(view.match_link(row), "/match?match_id=2645300&league=pl")

    def test_wrong_day_league_or_sides_do_not_match(self):
        self.assertIsNone(view.find_prediction(PREDICTIONS, "pl", "2026-11-05T16:30:00Z",
                                               "Arsenal", "Manchester City"))
        self.assertIsNone(view.find_prediction(PREDICTIONS, "laliga", "2026-11-29T16:30:00Z",
                                               "Arsenal", "Manchester City"))
        self.assertIsNone(view.find_prediction(PREDICTIONS, "pl", "2026-11-29T16:30:00Z",
                                               "Manchester City", "Arsenal"))


class FormTests(unittest.TestCase):
    def test_rows_and_links(self):
        rows = view.form_rows(GAMELOG, "Arsenal", "pl", PREDICTIONS, goalkeeper=False)
        self.assertEqual(len(rows), len(GAMELOG["matches"]))
        first = rows[0]
        self.assertEqual(first["opponent"]["name"], "Manchester City")
        self.assertEqual((first["venue"], first["result"], first["score"]), ("H", "D", "2–2"))
        self.assertEqual(first["link"], "/match?match_id=2645300&league=pl")
        self.assertEqual(first["highlight_label"], "goals + assists")
        self.assertIsNone(rows[1]["link"])

    def test_keeper_rows_highlight_saves(self):
        rows = view.form_rows(KEEPER_LOG, "Arsenal", "pl", [], goalkeeper=True)
        self.assertEqual(rows[0]["highlight"], KEEPER_LOG["matches"][0]["stats"]["saves"])
        self.assertEqual(rows[0]["highlight_label"], "saves")

    def test_chart_is_oldest_first_and_scaled(self):
        rows = view.form_rows(GAMELOG, "Arsenal", "pl", [], goalkeeper=False)
        chart = view.form_chart(rows)
        self.assertEqual(chart["bars"][-1]["label"], f"{rows[0]['date']} v Manchester City")
        self.assertEqual(max(b["height"] for b in chart["bars"]), 100)
        self.assertEqual(view.form_chart([]), {"bars": [], "label": ""})

    def test_limit(self):
        self.assertEqual(len(view.form_rows(GAMELOG, "Arsenal", "pl", [], False, limit=2)), 2)
        self.assertEqual(view.form_rows(None, "Arsenal", "pl", [], False), [])


class NextMatchAndDisciplineTests(unittest.TestCase):
    def test_next_match_gets_our_probabilities(self):
        match = ep.parse_schedule(load("arsenal_schedule"))["upcoming"][0]
        shown = view.next_match_view(match, PREDICTIONS, "pl")
        self.assertEqual(shown["probs"], {"home": 22.8, "draw": 34.0, "away": 43.3})
        self.assertEqual(shown["link"], "/match?match_id=2645321&league=pl")
        self.assertIn("EAT", shown["when"])
        self.assertIsNone(view.next_match_view(None, PREDICTIONS, "pl"))

    def test_next_match_without_prediction(self):
        match = ep.parse_schedule(load("arsenal_schedule"))["upcoming"][1]
        shown = view.next_match_view(match, PREDICTIONS, "pl")
        self.assertIsNone(shown["probs"])
        self.assertIsNone(shown["link"])

    def test_discipline(self):
        rows = view.discipline_rows(ep.roster_player(ROSTER, "203669"))
        by_label = {r["label"]: r for r in rows}
        self.assertEqual(by_label["Yellow cards"]["value"], 1)
        self.assertEqual(by_label["Fouls won"]["per_app"], round(14 / 12, 2))
        self.assertEqual(max(r["width"] for r in rows), 100)
        self.assertEqual(view.discipline_rows(None), [])


class IdentityTests(unittest.TestCase):
    TSDB = {"id": "1", "name": "Martin Ødegaard", "dob": "1998-12-17", "photo_url": "https://x/cut.png"}

    def test_thesportsdb_only_when_same_person(self):
        self.assertTrue(view.same_person(BIO, self.TSDB))
        self.assertFalse(view.same_person(BIO, {**self.TSDB, "dob": "1998-12-18"}))
        self.assertFalse(view.same_person(BIO, {**self.TSDB, "name": "Someone Else"}))
        self.assertFalse(view.same_person(BIO, None))

    def test_photo_order(self):
        self.assertEqual(view.photo_url({**BIO, "headshot": "https://espn/h.png"}, self.TSDB),
                         "https://espn/h.png")
        self.assertEqual(view.photo_url(BIO, self.TSDB), "https://x/cut.png")
        self.assertIsNone(view.photo_url(BIO, {**self.TSDB, "dob": "2001-01-01"}))

    def test_move_types(self):
        clubs = [{"team": {"name": "Vitesse"}}, {"team": {"name": "Real Madrid"}}, {"team": {"name": "Arsenal"}}]
        moves = [{"team_name": "Vitesse", "move_type": "Loan"},
                 {"team_name": "Real Madrid B", "move_type": "Permanent"}]
        annotated = view.annotate_moves(clubs, moves)
        self.assertEqual([c["move"] for c in annotated], ["Loan", "Permanent", None])


class ModelCardTests(unittest.TestCase):
    PRIORS = {"teams": {"Arsenal": {"alpha": 1.8, "beta": 0.6}, "Manchester City": {"alpha": 2.0, "beta": 0.7},
                        "Liverpool": {"alpha": 1.9, "beta": 0.8}, "Luton": {"alpha": 0.5, "beta": 2.0},
                        "Leeds": {"alpha": 0.9, "beta": 1.3}}}
    CURRENT = ["Arsenal", "Manchester City", "Liverpool", "Leeds United", "Sunderland"]

    def test_ranks_among_current_clubs(self):
        card = view.model_card("Arsenal", self.PRIORS, {"Leeds United": "Leeds"}, self.CURRENT, "Premier League")
        self.assertTrue(card["rated"])
        self.assertEqual((card["attack_rank"], card["defence_rank"], card["count"]), (3, 1, 4))
        self.assertEqual(card["unrated"], 1)  # Sunderland
        self.assertIn("the 3rd-best attack and the best defence of the 4 Premier League clubs", card["text"])
        self.assertIn("1 newly promoted club uses an estimate", card["text"])

    def test_promoted_club(self):
        card = view.model_card("Sunderland", self.PRIORS, {}, self.CURRENT, "Premier League")
        self.assertFalse(card["rated"])
        self.assertIn("no rating in our model yet", card["text"])

    def test_ordinals(self):
        self.assertEqual([view.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22)],
                         ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd"])


class TemplateRenderTests(unittest.TestCase):
    """The template renders for an outfield player, a keeper, empty data and
    an unknown id (rendered with a minimal stand-in for base.html)."""

    @classmethod
    def setUpClass(cls):
        from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
        cls.env = Environment(autoescape=True, loader=ChoiceLoader([
            DictLoader({"base.html": "{% block content %}{% endblock %}"}),
            FileSystemLoader(str(WEB_ROOT / "templates"))]))
        cls.env.globals["url_for"] = lambda name, path="": f"/static/{path}"

    def render(self, **overrides):
        entry = ep.roster_player(ROSTER, "203669")
        form = view.form_rows(GAMELOG, "Arsenal", "pl", PREDICTIONS, False)
        career = ep._produce_career("203669", lambda url: load(
            {f"{ep.WEB}/athletes/203669/stats": "odegaard_stats",
             f"{ep.WEB}/athletes/203669/stats?team=86": "odegaard_stats_team86",
             f"{ep.WEB}/athletes/203669/stats?team=464": "odegaard_stats_team464"}.get(url, "missing")))
        context = {
            "not_found": False, "athlete_id": "203669", "league": "pl", "league_display": "Premier League",
            "bio": BIO, "entry": entry, "team": ROSTER["team"], "team_link": "/team/57", "photo": None,
            "summary": ep.season_summary(entry, GAMELOG), "season_label": "2026-27",
            "form": form, "form_chart": view.form_chart(form),
            "next_match": view.next_match_view(ep.parse_schedule(load("arsenal_schedule"))["upcoming"][0],
                                               PREDICTIONS, "pl"),
            "discipline": view.discipline_rows(entry), "career": view.career_tables(career),
            "career_pending": False, "clubs": view.annotate_moves(ep.career_clubs(career), []),
            "model": view.model_card("Arsenal", ModelCardTests.PRIORS, {}, ModelCardTests.CURRENT,
                                     "Premier League"),
            "used_thesportsdb": False, "updated": "02 Dec 2026, 22:00 EAT",
        }
        context.update(overrides)
        return self.env.get_template("football_player.html").render(**context)

    def test_full_page(self):
        html = self.render()
        for text in ("Martin Ødegaard", "This season", "Recent form", "Next match", "Brentford",
                     "Club in our model", "Discipline and fouls", "Real Madrid", "National team",
                     "/match?match_id=2645300&amp;league=pl"):
            self.assertIn(text, html)
        self.assertNotIn("data-defer-src=", html)

    def test_career_pending_loads_later(self):
        html = self.render(career_pending=True, career=view.career_tables(None), clubs=[])
        self.assertIn('data-defer-src="/football/player/203669/career?league=pl"', html)
        self.assertIn("Loading career history", html)

    def test_empty_sections_explain_themselves(self):
        html = self.render(entry=None, summary=ep.season_summary(None), form=[], form_chart=view.form_chart([]),
                           next_match=None, discipline=[], career=view.career_tables(None), clubs=[],
                           model={"rated": False, "text": None})
        for text in ("No Premier League appearances", "No matches this season yet",
                     "No upcoming Premier League match", "No discipline figures",
                     "ESPN has no career rows"):
            self.assertIn(text, html)

    def test_not_found(self):
        html = self.env.get_template("football_player.html").render(not_found=True, league="pl")
        self.assertIn("Player not found", html)


if __name__ == "__main__":
    unittest.main()
