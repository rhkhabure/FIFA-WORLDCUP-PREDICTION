"""Country outlines for the league map (team map plan M1).

Source: Natural Earth 1:50m admin-0 map units (public domain),
ne_50m_admin_0_map_units.geojson from github.com/nvkelso/natural-earth-vector.
Map units keep England separate from the rest of the UK.

For each league's country this keeps the European polygons only (France's
overseas regions are dropped), removes islands too small to see, rounds to
3 decimals (~100 m) and writes v4_web/football/maps/{league}.json as
{"country", "bbox": [lon0, lat0, lon1, lat1], "polygons": [[[lon, lat], ...], ...]}.

Run once:  python scripts/build_map_outlines.py PATH/TO/ne_50m_admin_0_map_units.geojson
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
OUT = WEB / "football" / "maps"
COUNTRIES = {"pl": "England", "laliga": "Spain", "bundesliga": "Germany", "seriea": "Italy", "ligue1": "France"}
EUROPE = (-11.0, 35.0, 20.0, 56.5)   # lon/lat box: drops overseas territories and the Canaries
MIN_AREA = 0.004                      # square degrees: drops islets


def area(ring: list) -> float:
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]))) / 2


def inside_europe(ring: list) -> bool:
    lon = sum(p[0] for p in ring) / len(ring)
    lat = sum(p[1] for p in ring) / len(ring)
    return EUROPE[0] <= lon <= EUROPE[2] and EUROPE[1] <= lat <= EUROPE[3]


def main(path: str) -> int:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    for league, country in COUNTRIES.items():
        feature = next(f for f in data["features"] if f["properties"].get("NAME") == country)
        geometry = feature["geometry"]
        polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        rings = [[[round(x, 3), round(y, 3)] for x, y in poly[0]] for poly in polygons]  # outer rings only
        rings = [r for r in rings if inside_europe(r) and area(r) >= MIN_AREA]
        xs = [p[0] for r in rings for p in r]
        ys = [p[1] for r in rings for p in r]
        out = {"country": country, "bbox": [min(xs), min(ys), max(xs), max(ys)], "polygons": rings,
               "source": "Natural Earth 1:50m admin-0 map units (public domain)"}
        (OUT / f"{league}.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
        print(f"{league}: {country}, {len(rings)} polygons, {sum(len(r) for r in rings)} points, bbox {out['bbox']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
