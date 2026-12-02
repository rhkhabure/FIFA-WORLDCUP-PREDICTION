"""Player page plan F1: ESPN football player data layer.

Fixtures in tests/fixtures/espn_players are real ESPN responses (Arsenal,
2026-12-02), trimmed: Martin Ødegaard (outfield) and David Raya (goalkeeper).
"""

import json
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_players as ep

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "espn_players"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


URLS = {
    f"{ep.SITE}/eng.1/teams": "pl_teams",
    f"{ep.SITE}/eng.1/teams/359/roster": "arsenal_roster",
    f"{ep.WEB}/eng.1/athletes/203669": "odegaard_athlete",
    f"{ep.WEB}/eng.1/athletes/203669/gamelog": "odegaard_gamelog",
    f"{ep.SITE}/eng.1/teams/359/schedule?fixture=true": "arsenal_schedule",
    f"{ep.WEB}/athletes/203669/stats": "odegaard_stats",
    f"{ep.WEB}/athletes/203669/stats?team=86": "odegaard_stats_team86",
    f"{ep.WEB}/athletes/203669/stats?team=464": "odegaard_stats_team464",
}


class FakeESPN:
    """Serves fixtures by URL and records calls; unknown URLs fail like a 404."""

    def __init__(self, broken=()):
        self.calls, self.broken = [], set(broken)

    def __call__(self, url):
        self.calls.append(url)
        if url in self.broken or url not in URLS:
            raise OSError(f"HTTP 404 {url}")
        return load(URLS[url])


class CacheIsolation(unittest.TestCase):
    """Every test gets an empty in-memory provider cache and no cool-downs."""

    def setUp(self):
        self.store = {}
        patches = [
            patch.object(ep, "_cache_get", side_effect=lambda k: self.store.get(k)),
            patch.object(ep, "_cache_set", side_effect=lambda k, t, p: self.store.__setitem__(
                k, {"fetched_at": t, "payload": json.loads(json.dumps(p))})),
            patch.dict(ep._recent_failures, clear=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


class RosterTests(unittest.TestCase):
    def setUp(self):
        self.roster = ep.parse_roster(load("arsenal_roster"))

    def player(self, athlete_id):
        return ep.roster_player(self.roster, athlete_id)

    def test_team_and_bio_fields(self):
        self.assertEqual(self.roster["team"]["id"], "359")
        odegaard = self.player("203669")
        self.assertEqual(odegaard["name"], "Martin Ødegaard")
        self.assertEqual((odegaard["jersey"], odegaard["position_code"], odegaard["group"]),
                         ("8", "M", "Midfielder"))
        self.assertEqual(odegaard["height_cm"], 178)
        self.assertEqual(odegaard["nationality"], "Norway")
        self.assertTrue(odegaard["flag"].startswith("https://a.espncdn.com/"))

    def test_season_totals_and_starts(self):
        stats = self.player("203669")["stats"]
        self.assertEqual((stats["apps"], stats["subs"], stats["starts"]), (12, 0, 12))
        self.assertEqual((stats["goals"], stats["assists"], stats["shots"], stats["on_target"]),
                         (3, 1, 16, 6))
        raya = self.player("196176")["stats"]
        self.assertEqual((raya["saves"], raya["conceded"]), (25, 9))

    def test_player_without_appearances_has_no_stats(self):
        unused = [p for p in self.roster["players"] if not p["has_stats"]]
        self.assertTrue(unused)
        self.assertIsNone(unused[0]["stats"]["apps"])

    def test_bad_payloads_raise_shape_error(self):
        for payload in ({}, {"athletes": []}, {"athletes": "x", "team": {}},
                        {"athletes": [{"id": ""}], "team": {}}):
            with self.assertRaises(ep.ShapeError):
                ep.parse_roster(payload)


class MatchPlayerTests(unittest.TestCase):
    def setUp(self):
        self.players = ep.parse_roster(load("arsenal_roster"))["players"]

    def name_for(self, query, players=None):
        found = ep.match_player(query, self.players if players is None else players)
        return found and found["name"]

    def test_spellings_and_short_forms(self):
        for query in ("Martin Ødegaard", "Martin Odegaard", "Ødegaard", "M. Ødegaard",
                      "MARTIN ODEGAARD"):
            self.assertEqual(self.name_for(query), "Martin Ødegaard", query)
        self.assertEqual(self.name_for("Raya"), "David Raya")
        self.assertEqual(self.name_for("Bukayo Saka"), "Bukayo Saka")

    def test_absent_or_ambiguous_names_return_none(self):
        self.assertIsNone(self.name_for("Gabriel Jesus"))
        self.assertIsNone(self.name_for(""))
        twins = [{"name": "Ben White", "short_name": "B. White"},
                 {"name": "Tom White", "short_name": "T. White"}]
        self.assertIsNone(self.name_for("White", twins))
        self.assertEqual(self.name_for("Tom White", twins), "Tom White")

    def test_surname_with_wrong_first_name_is_rejected(self):
        self.assertIsNone(self.name_for("Alex White"))


class AthleteAndGamelogTests(unittest.TestCase):
    def test_athlete_bio(self):
        bio = ep.parse_athlete(load("odegaard_athlete"))
        self.assertEqual(bio["dob"], "1998-12-17")
        self.assertEqual(bio["jersey"], "8")
        self.assertEqual(bio["team"]["name"], "Arsenal")
        self.assertIsNone(bio["headshot"])  # ESPN has none for most footballers
        with self.assertRaises(ep.ShapeError):
            ep.parse_athlete({"athlete": {}})

    def test_gamelog_rows_are_from_the_players_side(self):
        log = ep.parse_gamelog(load("odegaard_gamelog"))
        self.assertEqual(log["season"], "2026-27")
        dates = [m["date"] for m in log["matches"]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        for match in log["matches"]:
            self.assertEqual(match["team_id"], "359")
            self.assertNotEqual(match["opponent"]["id"], "359")
            self.assertIn(match["result"], ("W", "D", "L"))
            if match["result"] == "W":
                self.assertGreater(match["score_for"], match["score_against"])
            if match["result"] == "L":
                self.assertLess(match["score_for"], match["score_against"])
        self.assertIn("goals", log["matches"][0]["stats"])

    def test_goalkeeper_gamelog_has_keeper_columns(self):
        log = ep.parse_gamelog(load("raya_gamelog"))
        self.assertEqual(log["labels"][:3], ["clean_sheet", "saves", "conceded"])


class CareerTests(unittest.TestCase):
    def test_merges_every_club_and_marks_national_team(self):
        career = ep._produce_career("203669", FakeESPN())
        teams = {row["team"]["name"] for row in career["rows"]}
        self.assertTrue({"Arsenal", "Real Madrid", "Norway"} <= teams)
        self.assertTrue(all(r["national"] == (r["team"]["name"] == "Norway") for r in career["rows"]))
        # Heerenveen, Real Sociedad, Vitesse and Strømsgodset are not in the fixtures.
        self.assertFalse(career["complete"])

    def test_season_labels(self):
        career = ep._produce_career("203669", FakeESPN())
        seasons = {(r["team"]["name"], r["season"]) for r in career["rows"]}
        self.assertIn(("Arsenal", "2026-27"), seasons)
        self.assertIn(("Real Madrid", "2014-15"), seasons)
        self.assertIn(("Norway", "2018"), seasons)  # "League A" row has no season text

    def test_clubs_exclude_national_team(self):
        clubs = ep.career_clubs(ep._produce_career("203669", FakeESPN()))
        self.assertEqual([c["team"]["name"] for c in clubs], ["Arsenal", "Real Madrid"])
        arsenal = clubs[0]
        self.assertEqual((arsenal["first"], arsenal["last"]), (2020, 2026))
        self.assertEqual(arsenal["goals"], 3 + 1 + 3 + 8 + 15 + 7 + 1)

    def test_complete_when_every_club_loads(self):
        fake = FakeESPN()
        first = ep.parse_career_stats(load("odegaard_stats"))
        for team in first["teams"]:
            URLS.setdefault(f"{ep.WEB}/athletes/203669/stats?team={team['id']}", "odegaard_stats_team86")
        try:
            self.assertTrue(ep._produce_career("203669", fake)["complete"])
        finally:
            for team in first["teams"]:
                if team["id"] not in ("86", "464"):
                    URLS.pop(f"{ep.WEB}/athletes/203669/stats?team={team['id']}", None)


class NextMatchTests(CacheIsolation):
    def test_next_match_from_club_schedule(self):
        match = ep.team_next_match("359", "pl", FakeESPN(),
                                   now=datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertEqual((match["home"]["name"], match["away"]["name"]), ("Brentford", "Arsenal"))
        self.assertEqual(match["venue"], "Gtech Community Stadium")

    def test_kicked_off_matches_are_skipped(self):
        match = ep.team_next_match("359", "pl", FakeESPN(),
                                   now=datetime(2026, 12, 3, tzinfo=timezone.utc))
        self.assertEqual(match["home"]["name"], "Tottenham Hotspur")
        self.assertIsNone(ep.team_next_match("359", "pl", FakeESPN(),
                                             now=datetime(2027, 6, 1, tzinfo=timezone.utc)))

    def test_finished_events_are_not_upcoming(self):
        payload = load("arsenal_schedule")
        payload["events"][0]["competitions"][0]["status"]["type"]["state"] = "post"
        upcoming = ep.parse_schedule(payload)["upcoming"]
        self.assertEqual(len(upcoming), 2)
        with self.assertRaises(ep.ShapeError):
            ep.parse_schedule({"events": None})


class TeamAndNationalTests(CacheIsolation):
    def teams_payload(self, *names):
        return {"sports": [{"leagues": [{"teams": [
            {"team": {"id": str(i + 1), "displayName": n}} for i, n in enumerate(names)]}]}]}

    def test_containment_ties_pick_the_closest_club(self):
        serie_a = self.teams_payload("AC Milan", "Internazionale", "Juventus")
        found = ep.find_team("FC Internazionale Milano", "seriea", lambda url: serie_a)
        self.assertEqual(found["name"], "Internazionale")
        self.assertEqual(ep.find_team("AC Milan", "seriea", lambda url: serie_a)["name"], "AC Milan")

    def test_paris_clubs(self):
        ligue_1 = self.teams_payload("Paris FC", "Paris Saint-Germain", "Lens")
        found = ep.find_team("Paris Saint-Germain FC", "ligue1", lambda url: ligue_1)
        self.assertEqual(found["name"], "Paris Saint-Germain")

    def test_national_and_youth_teams(self):
        self.assertTrue(ep._is_national("nor", "Norway", "uefa.nations"))
        self.assertTrue(ep._is_national("nor.u20", "Norway U20", "fifa.world.u20"))
        self.assertTrue(ep._is_national("eng.u21", "England U21", "uefa.euro.u21"))
        self.assertFalse(ep._is_national("eng.arsenal", "Arsenal", "eng.1"))
        self.assertFalse(ep._is_national("aut.salzburg", "RB Salzburg", "uefa.champions"))


class BundleTests(CacheIsolation):
    def test_bundle_with_team_id(self):
        fake = FakeESPN()
        with patch.object(ep, "datetime") as fake_datetime:
            fake_datetime.now.return_value = datetime(2026, 12, 1, tzinfo=timezone.utc)
            fake_datetime.fromisoformat = datetime.fromisoformat
            fake_datetime.strptime = datetime.strptime
            bundle = ep.player_bundle("203669", "pl", team_id="359", fetch=fake)
        self.assertEqual(bundle["bio"]["name"], "Martin Ødegaard")
        self.assertEqual(bundle["roster_entry"]["jersey"], "8")
        self.assertEqual(bundle["team"]["name"], "Arsenal")
        self.assertTrue(bundle["summary"]["available"])
        self.assertEqual(bundle["clubs"][0]["team"]["name"], "Arsenal")
        self.assertEqual(bundle["next_match"]["home"]["name"], "Brentford")

    def test_bundle_learns_club_from_bio(self):
        bundle = ep.player_bundle("203669", "pl", fetch=FakeESPN())
        self.assertEqual(bundle["team_id"], "359")
        self.assertIsNotNone(bundle["roster_entry"])

    def test_bundle_survives_missing_parts(self):
        broken = {f"{ep.WEB}/athletes/203669/stats", f"{ep.WEB}/eng.1/athletes/203669/gamelog"}
        bundle = ep.player_bundle("203669", "pl", team_id="359", fetch=FakeESPN(broken))
        self.assertIsNone(bundle["career"])
        self.assertEqual(bundle["clubs"], [])
        self.assertIsNone(bundle["gamelog"])
        self.assertTrue(bundle["summary"]["available"])  # season totals come from the roster

    def test_bundle_validates_ids(self):
        with self.assertRaises(ValueError):
            ep.player_bundle("203669", "pl", team_id="359; drop")


class SeasonSummaryTests(unittest.TestCase):
    def setUp(self):
        self.roster = ep.parse_roster(load("arsenal_roster"))

    def tiles(self, summary):
        return {t["label"]: t["value"] for t in summary["tiles"]}

    def test_outfield_tiles(self):
        summary = ep.season_summary(ep.roster_player(self.roster, "203669"))
        tiles = self.tiles(summary)
        self.assertFalse(summary["goalkeeper"])
        self.assertEqual((tiles["Goals"], tiles["Assists"], tiles["Shots"]), (3, 1, 16))
        self.assertEqual(tiles["Goal involvements per appearance"], 0.33)
        self.assertNotIn("Saves", tiles)

    def test_goalkeeper_tiles(self):
        log = ep.parse_gamelog(load("raya_gamelog"))
        summary = ep.season_summary(ep.roster_player(self.roster, "196176"), log)
        tiles = self.tiles(summary)
        self.assertTrue(summary["goalkeeper"])
        self.assertEqual((tiles["Saves"], tiles["Goals conceded"], tiles["Save rate"]),
                         (25, 9, "74%"))
        self.assertEqual(tiles["Clean sheets"],
                         sum(m["stats"]["clean_sheet"] for m in log["matches"]))
        self.assertNotIn("Goals", tiles)

    def test_no_stats(self):
        unused = [p for p in self.roster["players"] if not p["has_stats"]][0]
        self.assertFalse(ep.season_summary(unused)["available"])
        self.assertFalse(ep.season_summary(None)["available"])


class ResolveAndCacheTests(CacheIsolation):
    def test_resolve_by_app_team_name(self):
        fake = FakeESPN()
        self.assertEqual(ep.resolve_player("Ødegaard", "Arsenal FC", "pl", fake),
                         {"athlete_id": "203669", "team_id": "359"})
        self.assertIsNone(ep.resolve_player("Nobody Atall", "Arsenal", "pl", fake))
        self.assertIsNone(ep.resolve_player("Ødegaard", "Real Madrid", "pl", fake))

    def test_fresh_copy_needs_no_fetch(self):
        fake = FakeESPN()
        ep.athlete_profile("203669", "pl", fake)
        ep.athlete_profile("203669", "pl", fake)
        self.assertEqual(len(fake.calls), 1)
        self.assertTrue(all(k.startswith(ep.CACHE_VERSION + ":") for k in self.store))

    def test_only_parsed_data_is_stored(self):
        ep.athlete_gamelog("203669", "pl", FakeESPN())
        (payload,) = [v["payload"] for v in self.store.values()]
        self.assertEqual(set(payload), {"labels", "season", "matches"})

    def test_failures_are_not_cached_and_cool_down(self):
        fake = FakeESPN(broken={f"{ep.WEB}/eng.1/athletes/203669"})
        self.assertIsNone(ep.athlete_profile("203669", "pl", fake))
        self.assertIsNone(ep.athlete_profile("203669", "pl", fake))
        self.assertEqual(len(fake.calls), 1)  # second call is inside the cool-down
        self.assertEqual(self.store, {})

    def test_shape_error_is_a_failure(self):
        self.assertIsNone(ep.athlete_profile("203669", "pl", lambda url: {"unexpected": True}))
        self.assertEqual(self.store, {})

    def test_stale_copy_served_while_refreshing(self):
        key = f"{ep.CACHE_VERSION}:athlete:eng.1:203669"
        self.store[key] = {"fetched_at": time.time() - ep.TTL["athlete"] - 5,
                           "payload": {"id": "203669", "name": "Old copy"}}
        with patch.object(ep, "refresh_async") as refresh:
            result = ep.athlete_profile("203669", "pl", FakeESPN())
        self.assertEqual(result["name"], "Old copy")
        refresh.assert_called_once()

    def test_very_old_copy_is_refetched_now(self):
        key = f"{ep.CACHE_VERSION}:athlete:eng.1:203669"
        self.store[key] = {"fetched_at": time.time() - ep.TTL["athlete"] * 20,
                           "payload": {"id": "203669", "name": "Ancient"}}
        self.assertEqual(ep.athlete_profile("203669", "pl", FakeESPN())["name"], "Martin Ødegaard")

    def test_stale_copy_kept_when_refetch_fails(self):
        key = f"{ep.CACHE_VERSION}:athlete:eng.1:203669"
        self.store[key] = {"fetched_at": time.time() - ep.TTL["athlete"] * 20,
                           "payload": {"id": "203669", "name": "Ancient"}}
        fake = FakeESPN(broken={f"{ep.WEB}/eng.1/athletes/203669"})
        self.assertEqual(ep.athlete_profile("203669", "pl", fake)["name"], "Ancient")

    def test_ids_and_leagues_are_validated(self):
        with self.assertRaises(ValueError):
            ep.athlete_profile("12/../x", "pl", FakeESPN())
        with self.assertRaises(ValueError):
            ep.athlete_profile("203669", "mls", FakeESPN())


if __name__ == "__main__":
    unittest.main()
