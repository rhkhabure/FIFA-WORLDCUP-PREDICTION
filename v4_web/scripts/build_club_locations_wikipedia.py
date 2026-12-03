"""Stadium coordinates for the league map from English Wikipedia (team map plan M1).

The owner chose Wikipedia/Wikidata as the source. The Wikidata query service
was rate-limited to 1 request a minute during an outage (2026-12-03), so this
reads Wikipedia directly:
  1. search each ESPN club's article (one search per club);
  2. read the "ground" field of its football-club infobox (batched);
  3. read that stadium article's coordinates and "location" (batched).

Merges into v4_web/football/maps/clubs.json
  {league: {espn_team_id: {name, wikipedia, stadium, city, lat, lon}}}
and prints a review table; entries outside the country box or unresolved are
listed for a manual fix (OVERRIDES: {espn_team_id: club article title}).

Run:  python scripts/build_club_locations_wikipedia.py [--leagues pl ...]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB.parent))
sys.path.insert(0, str(WEB))

MAPS = WEB / "football" / "maps"
OUT = MAPS / "clubs.json"
API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "MeliosDiraMapBuilder/1.0 (one-off club stadium lookup)"
LEAGUES = ("pl", "laliga", "bundesliga", "seriea", "ligue1")
SEARCH_HINT = {"pl": "football club England", "laliga": "football club Spain", "bundesliga": "football club Germany",
               "seriea": "football club Italy", "ligue1": "football club France"}
# Reviewed 2026-12-03: ESPN club name -> the right Wikipedia article, where
# the search picked a namesake (Inter -> "Internazionale FC Torino", VfB ->
# its reserve team, Athletic -> "Alumni Athletic Club") or found nothing.
OVERRIDES: dict[str, str] = {
    "Internazionale": "Inter Milan", "VfB Stuttgart": "VfB Stuttgart", "Athletic Club": "Athletic Bilbao",
    "Hamburg SV": "Hamburger SV", "FC Cologne": "1. FC Köln", "SV Elversberg": "SV Elversberg",
}
# Reviewed city names: infobox "location" gives a region, suburb or street.
CITY_FIX = {
    "Manchester United": "Manchester", "Nottingham Forest": "Nottingham", "Brighton & Hove Albion": "Brighton",
    "Real Sociedad": "San Sebastián", "Mainz": "Mainz", "RB Leipzig": "Leipzig", "TSG Hoffenheim": "Sinsheim",
    "SC Freiburg": "Freiburg", "Cagliari": "Cagliari", "Napoli": "Naples", "Parma": "Parma",
    "Sassuolo": "Reggio Emilia", "Udinese": "Udine", "Lille": "Lille", "Lyon": "Lyon", "Marseille": "Marseille",
    "Angers": "Angers", "Brest": "Brest", "Paris FC": "Paris", "Stade Rennais": "Rennes",
    "Paris Saint-Germain": "Paris", "SV Elversberg": "Spiesen-Elversberg",
    "Athletic Club": "Bilbao", "Celta Vigo": "Vigo", "Osasuna": "Pamplona", "Valencia": "Valencia",
    "FC Cologne": "Cologne", "Hamburg SV": "Hamburg", "VfB Stuttgart": "Stuttgart",
}
# Grounds whose Wikipedia article has no machine-readable coordinates
# (checked by hand against the article, 2026-12-03).
MANUAL = {
    "Paris Saint-Germain": {"wikipedia": "Paris Saint-Germain FC", "stadium": "Parc des Princes", "city": "Paris",
                            "lat": 48.8414, "lon": 2.253},
}


def infobox_coord(text: str) -> tuple[float, float] | None:
    """Coordinates from the first {{coord|...}} template: decimal
    ({{coord|39.47|-0.36}}) or degrees/minutes/seconds with N/S/E/W."""
    m = re.search(r"\{\{\s*[Cc]oord\s*\|([^}]*)\}\}", text)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split("|") if "=" not in p]
    number = re.compile(r"-?\d+(?:\.\d+)?")
    if "N" not in parts and "S" not in parts:
        nums = [float(p) for p in parts if number.fullmatch(p)]
        return (round(nums[0], 4), round(nums[1], 4)) if len(nums) >= 2 else None
    try:
        ns = next(i for i, p in enumerate(parts) if p in ("N", "S"))
        ew = next(i for i, p in enumerate(parts) if p in ("E", "W") and i > ns)
    except StopIteration:
        return None

    def dms(values, hemi):
        v = [float(x) for x in values if number.fullmatch(x)] + [0, 0]
        return (-1 if hemi in "SW" else 1) * (v[0] + v[1] / 60 + v[2] / 3600)
    return round(dms(parts[:ns], parts[ns]), 4), round(dms(parts[ns + 1:ew], parts[ew]), 4)


def call(params: dict) -> dict:
    url = API + "?" + urllib.parse.urlencode({**params, "format": "json", "formatversion": 2, "maxlag": 5})
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
            time.sleep(1.0)
            if data.get("error", {}).get("code") == "maxlag":
                time.sleep(10)
                continue
            return data
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 503) or attempt == 5:
                raise
            wait = int(exc.headers.get("Retry-After") or 30)
            print(f"  (rate limited, waiting {wait} s)", flush=True)
            time.sleep(wait)
    raise RuntimeError("Wikipedia API unavailable")


def wikitexts(titles: list[str]) -> dict:
    """{requested title: (resolved title, wikitext)}, following redirects."""
    out = {}
    for i in range(0, len(titles), 40):
        chunk = titles[i:i + 40]
        data = call({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                     "titles": "|".join(chunk), "redirects": 1})
        query = data.get("query", {})
        redirect = {r["from"]: r["to"] for r in query.get("redirects", [])}
        normal = {n["from"]: n["to"] for n in query.get("normalized", [])}
        pages = {p["title"]: p for p in query.get("pages", [])}
        for title in chunk:
            t = normal.get(title, title)
            t = redirect.get(t, t)
            page = pages.get(t, {})
            revs = page.get("revisions") or []
            text = revs[0]["slots"]["main"]["content"] if revs else ""
            out[title] = (t, text)
    return out


def coordinates(titles: list[str]) -> dict:
    out = {}
    for i in range(0, len(titles), 40):
        chunk = titles[i:i + 40]
        data = call({"action": "query", "prop": "coordinates", "titles": "|".join(chunk), "redirects": 1,
                     "colimit": "max"})
        query = data.get("query", {})
        redirect = {r["from"]: r["to"] for r in query.get("redirects", [])}
        normal = {n["from"]: n["to"] for n in query.get("normalized", [])}
        pages = {p["title"]: p for p in query.get("pages", [])}
        for title in chunk:
            t = normal.get(title, title)
            t = redirect.get(t, t)
            coords = pages.get(t, {}).get("coordinates") or []
            if coords:
                out[title] = (round(coords[0]["lat"], 4), round(coords[0]["lon"], 4))
    return out


def field(text: str, name: str) -> str | None:
    m = re.search(r"\n\s*\|\s*" + name + r"\s*=\s*(.+)", text)
    return m.group(1).strip() if m else None


def first_link(value: str | None) -> str | None:
    if not value:
        return None
    m = re.search(r"\[\[([^\]|#]+)", value)
    return m.group(1).strip() if m else None


NOT_CITIES = {"england", "united kingdom", "uk", "spain", "germany", "italy", "france", "greater manchester",
              "merseyside", "west midlands", "west yorkshire", "east sussex", "tyne and wear", "suffolk",
              "nottinghamshire", "dorset", "east riding of yorkshire", "greater london", "lombardy", "bavaria",
              "north rhine-westphalia", "catalonia", "andalusia", "community of madrid", "île-de-france",
              "west midlands (county)", "east yorkshire"}
STREETY = re.compile(r"\b(way|road|street|lane|avenue|circle|dock|park|stadium|ground|calle|via|strasse|straße|rue|"
                     r"allee|platz|piazza|avenida|paseo|boulevard)\b", re.I)


def city_of(value: str | None) -> str | None:
    """The city from an infobox "location": split at commas and line breaks,
    drop countries, regions and street-like parts, keep the last place."""
    if not value:
        return None
    value = re.sub(r"<ref[^>]*?/>|<ref.*?</ref>|\{\{[^}]*\}\}", "", value)
    value = re.sub(r"<br\s*/?>", ",", value)
    value = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", r"\1", value)
    value = re.sub(r"<[^>]+>|'{2,3}", "", value)
    parts = [p.strip() for p in value.split(",") if p.strip()]
    parts = [p for p in parts if p.lower() not in NOT_CITIES and not STREETY.search(p) and not re.search(r"\d", p)]
    return parts[-1] if parts else None


def find_article(name: str, league: str) -> str | None:
    from espn_lineups import team_score

    hits = call({"action": "query", "list": "search", "srsearch": f"{name} {SEARCH_HINT[league]}",
                 "srlimit": 6}).get("query", {}).get("search", [])
    titles = [h["title"] for h in hits]
    texts = wikitexts(titles)
    for title in titles:
        resolved, text = texts.get(title, (title, ""))
        lowered = resolved.lower()
        if ("nfobox football club" in text and "women" not in lowered and "w.f.c" not in lowered
                and "ladies" not in lowered and "femen" not in lowered and "frauen" not in lowered):
            clean = re.sub(r"\b(A\.?F\.?C\.?|F\.?C\.?|C\.?F\.?|S\.?S\.?C\.?|A\.?C\.?|S\.?C\.?)(?=\s|$)", " ", resolved)
            clean = re.sub(r"\(.*?\)", "", clean)
            if team_score(name, clean) >= 0.6:
                return resolved
    return None


def main() -> int:
    import espn_players

    ap = argparse.ArgumentParser()
    ap.add_argument("--leagues", nargs="*", default=list(LEAGUES))
    args = ap.parse_args()
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    problems = []
    for league in args.leagues:
        bbox = json.loads((MAPS / f"{league}.json").read_text(encoding="utf-8"))["bbox"]
        rows = data.setdefault(league, {})
        teams = [t for t in espn_players.league_teams(league) or []
                 if t["id"] not in rows]                                     # only clubs not yet resolved
        articles = {}
        for team in teams:
            article = OVERRIDES.get(team["name"]) or find_article(team["name"], league)
            if article:
                articles[team["id"]] = article
            else:
                problems.append((league, team["name"], "no club article"))
        club_texts = wikitexts(sorted(set(articles.values())))
        grounds = {}
        for tid, article in articles.items():
            text = club_texts.get(article, ("", ""))[1]
            ground = first_link(field(text, "ground")) or first_link(field(text, "stadium"))
            if ground:
                grounds[tid] = ground
            else:
                problems.append((league, article, "no ground in infobox"))
        ground_texts = wikitexts(sorted(set(grounds.values())))
        coords = coordinates(sorted(set(grounds.values())))
        for team in teams:
            tid = team["id"]
            ground = grounds.get(tid)
            if not ground:
                continue
            resolved, text = ground_texts.get(ground, (ground, ""))
            point = coords.get(ground) or infobox_coord(text)
            if not point:
                problems.append((league, team["name"], f"no coordinates for {ground}"))
                continue
            lat, lon = point
            if not (bbox[0] - 0.3 <= lon <= bbox[2] + 0.3 and bbox[1] - 0.3 <= lat <= bbox[3] + 0.3):
                problems.append((league, team["name"], f"outside box {lat},{lon} ({ground})"))
                continue
            city = city_of(field(text, "location")) or city_of(field(text, "city"))
            rows[tid] = {"name": team["name"], "wikipedia": articles[tid], "stadium": resolved, "city": city,
                         "lat": lat, "lon": lon}
            print(f"{league:10} {team['name']:26} {articles[tid][:28]:28} {resolved[:34]:34} {(city or '?')[:20]:20} {lat:8.4f} {lon:8.4f}", flush=True)
        for team in espn_players.league_teams(league) or []:
            if team["name"] in MANUAL and team["id"] not in rows:
                rows[team["id"]] = {"name": team["name"], **MANUAL[team["name"]]}
        for row in rows.values():
            if row["name"] in CITY_FIX:
                row["city"] = CITY_FIX[row["name"]]
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    for p in problems:
        print("REVIEW:", *p)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
