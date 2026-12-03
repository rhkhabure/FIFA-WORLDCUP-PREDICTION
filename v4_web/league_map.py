"""Geometry for the league map (team map plan M1).

Pure functions, no provider calls:
  * ``project``: lon/lat -> SVG units (equirectangular, longitude scaled by
    the cosine of the mid latitude), fitted to a 1000-unit-wide viewBox;
  * ``outline_path``: the country outline as one SVG path;
  * ``place_clubs``: crest positions. Clubs whose crests would overlap
    (same city, a few km apart) form a cluster; its crests fan out in a ring
    around the true point, each with a thin leader line back to its stadium,
    so every club stays visible without zooming;
  * ``arc``: a curved fixture line from the away stadium to the home one;
  * ``km``: great-circle distance for travel figures.

Data: v4_web/football/maps/{league}.json (Natural Earth outline) and
clubs.json (stadium coordinates from Wikipedia), built by scripts/build_club_locations_wikipedia.py.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

MAPS = Path(__file__).resolve().parent / "football" / "maps"
WIDTH = 1000.0
PAD = 40.0
CREST = 44.0          # crest diameter in map units (map fits 1000 x 1000)
CLUSTER_GAP = 1.15    # crests closer than this many diameters are clustered


@lru_cache(maxsize=8)
def outline(league: str) -> dict:
    return json.loads((MAPS / f"{league}.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def stadiums() -> dict:
    path = MAPS / "clubs.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


class Projection:
    """Fits the country inside a WIDTH x WIDTH box, so a tall country
    (England) and a wide one (Spain) get crests of the same size."""

    def __init__(self, bbox: list[float]):
        lon0, lat0, lon1, lat1 = bbox
        self.lon0, self.lat1 = lon0, lat1
        self.kx = math.cos(math.radians((lat0 + lat1) / 2))
        span_x, span_y = (lon1 - lon0) * self.kx, lat1 - lat0
        self.scale = (WIDTH - 2 * PAD) / max(span_x, span_y)
        self.width = round(span_x * self.scale + 2 * PAD, 1)
        self.height = round(span_y * self.scale + 2 * PAD, 1)

    def __call__(self, lon: float, lat: float) -> tuple[float, float]:
        return (round(PAD + (lon - self.lon0) * self.kx * self.scale, 1),
                round(PAD + (self.lat1 - lat) * self.scale, 1))


def outline_path(league: str) -> tuple[str, Projection]:
    data = outline(league)
    proj = Projection(data["bbox"])
    parts = []
    for ring in data["polygons"]:
        points = [proj(lon, lat) for lon, lat in ring]
        parts.append("M" + " L".join(f"{x},{y}" for x, y in points) + " Z")
    return " ".join(parts), proj


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance in km between (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def place_clubs(clubs: list[dict], proj: Projection) -> list[dict]:
    """Each club dict needs "lat"/"lon"; adds "x"/"y" (true point), "cx"/"cy"
    (where the crest is drawn) and "cluster" (cluster id or None)."""
    placed = [{**c, "x": proj(c["lon"], c["lat"])[0], "y": proj(c["lon"], c["lat"])[1]} for c in clubs]
    # Union-find on crest overlap
    parent = list(range(len(placed)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(placed)):
        for j in range(i + 1, len(placed)):
            if math.dist((placed[i]["x"], placed[i]["y"]), (placed[j]["x"], placed[j]["y"])) < CREST * CLUSTER_GAP:
                parent[root(i)] = root(j)
    groups: dict[int, list[int]] = {}
    for i in range(len(placed)):
        groups.setdefault(root(i), []).append(i)
    for gid, members in groups.items():
        if len(members) == 1:
            c = placed[members[0]]
            c.update(cx=c["x"], cy=c["y"], cluster=None)
            continue
        cx = sum(placed[i]["x"] for i in members) / len(members)
        cy = sum(placed[i]["y"] for i in members) / len(members)
        radius = max(CREST * 1.25, CREST * 1.6 * len(members) / (2 * math.pi))  # room for the badges
        # Order around the ring by each club's bearing from the centre, so
        # leader lines do not cross.
        members.sort(key=lambda i: math.atan2(placed[i]["y"] - cy, placed[i]["x"] - cx))
        start = -math.pi / 2
        for k, i in enumerate(members):
            angle = start + 2 * math.pi * k / len(members)
            placed[i].update(cx=round(cx + radius * math.cos(angle), 1), cy=round(cy + radius * math.sin(angle), 1),
                             cluster=gid)
    relax(placed)
    return placed


MIN_GAP_X, MIN_GAP_Y = CREST * 1.5, CREST * 1.55   # crest plus its badge below


def relax(placed: list[dict], rounds: int = 80) -> None:
    """Push apart crests (with their badges) that still overlap after
    clustering, e.g. two clubs in neighbouring towns. A crest that moves off
    its stadium gets a leader line ("cluster" set to "moved")."""
    for _ in range(rounds):
        moved = False
        for i, a in enumerate(placed):
            for b in placed[i + 1:]:
                dx, dy = b["cx"] - a["cx"], b["cy"] - a["cy"]
                if abs(dx) >= MIN_GAP_X or abs(dy) >= MIN_GAP_Y:
                    continue
                # Separate along the cheaper axis (the smaller push).
                push_x, push_y = MIN_GAP_X - abs(dx), MIN_GAP_Y - abs(dy)
                if push_x <= push_y:
                    shift = (push_x / 2 + 0.5) * (1 if dx >= 0 else -1)
                    a["cx"], b["cx"] = round(a["cx"] - shift, 1), round(b["cx"] + shift, 1)
                else:
                    shift = (push_y / 2 + 0.5) * (1 if dy >= 0 else -1)
                    a["cy"], b["cy"] = round(a["cy"] - shift, 1), round(b["cy"] + shift, 1)
                moved = True
        if not moved:
            break
    for c in placed:
        if c["cluster"] is None and math.dist((c["cx"], c["cy"]), (c["x"], c["y"])) > 3:
            c["cluster"] = "moved"


def arc(x1: float, y1: float, x2: float, y2: float, bend: float = 0.22, trim: float = 0.0) -> str:
    """Quadratic curve from (x1, y1) to (x2, y2), bowed to the left of travel.
    ``trim`` pulls both ends in (towards the control point) so the line stops
    at the edge of the crests and its arrowhead is not hidden under one."""
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    dx, dy = x2 - x1, y2 - y1
    cx, cy = mx - dy * bend, my + dx * bend

    def pull(x, y):
        d = math.dist((x, y), (cx, cy))
        if not trim or d <= trim * 1.5:
            return x, y
        return x + (cx - x) * trim / d, y + (cy - y) * trim / d
    (x1, y1), (x2, y2) = pull(x1, y1), pull(x2, y2)
    return f"M{x1:.1f},{y1:.1f} Q{cx:.1f},{cy:.1f} {x2:.1f},{y2:.1f}"
