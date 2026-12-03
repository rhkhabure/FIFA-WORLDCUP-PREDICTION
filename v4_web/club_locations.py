"""Season label helper.

The team-map club tables (PL_CLUBS, LALIGA_CLUBS) were retired with the old
maps (team map plan, 2026-12-03). Stadium positions now come from Wikipedia:
v4_web/football/maps/clubs.json, built by scripts/build_club_locations_wikipedia.py.
"""

from __future__ import annotations


def current_season_label(today=None) -> str:
    """"2026/27" from August to July (European football seasons)."""
    from datetime import date

    today = today or date.today()
    start = today.year if today.month >= 7 else today.year - 1
    return f"{start}/{str(start + 1)[2:]}"
