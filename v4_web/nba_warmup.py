"""Pre-game warm-up players (NBA replay plan section 12, step W).

Before tip-off the court shows each team's five warming up. Who:
  confirmed  the starters NBA.com lists in its box score, usually close
             to tip-off
  likely     until then, the five who play the most minutes a game this
             season, leaving out anyone listed out, doubtful or suspended

Pure functions; routes/nba.py gathers the inputs.
"""

from __future__ import annotations

from espn_nba_league import name_key

UNAVAILABLE = ("out", "doubtful", "suspension", "suspended", "inactive")


def _pos(text) -> str:
    t = (text or "").strip().upper()
    if t.startswith(("PG", "SG", "G")):
        return "G"
    if t.startswith("C"):
        return "C"
    return "F"


def confirmed_five(box_team: dict) -> list[dict]:
    """NBA.com's listed starters (live box score shape), or [] if not posted."""
    out = []
    for p in (box_team or {}).get("players") or []:
        if not isinstance(p, dict):
            continue
        starter = p.get("starter", p.get("isStarter"))
        if starter is True or str(starter).strip().lower() in ("1", "true", "yes"):
            out.append({"id": str(p.get("personId") or ""), "name": p.get("name") or p.get("nameI") or "",
                        "jersey": p.get("jerseyNum"), "pos": _pos(p.get("position"))})
    return out[:5] if len(out) >= 5 else []


def likely_five(stats_rows: list[dict], roster_players: list[dict], injured: list[dict]) -> list[dict]:
    """The five most-used available players by minutes a game."""
    out_names = {name_key(i.get("name")) for i in injured or []
                 if any(word in (i.get("status") or "").lower() for word in UNAVAILABLE)}
    positions = {str(r.get("PLAYER_ID")): r.get("POSITION") for r in roster_players or []}
    jerseys = {str(r.get("PLAYER_ID")): r.get("NUM") for r in roster_players or []}
    rows = [r for r in stats_rows or [] if name_key(r.get("PLAYER_NAME")) not in out_names and (r.get("GP") or 0) > 0]
    rows.sort(key=lambda r: -(r.get("MIN") or 0))
    out = []
    for r in rows:
        pid = str(r.get("PLAYER_ID"))
        out.append({"id": pid, "name": r.get("PLAYER_NAME") or "", "jersey": jerseys.get(pid), "pos": _pos(positions.get(pid))})
        if len(out) == 5:
            break
    return out


def lineup_json(side_players: dict, headshots: dict, teams: dict, confirmed: bool, tip_utc: str | None) -> dict:
    """The page's warm-up data: same player shape as the replay (n, f, h, j, sd, pos)."""
    players, five = {}, {}
    for side, plist in side_players.items():
        five[side] = []
        for p in plist:
            full = p["name"]
            parts = full.split()
            short = f"{parts[0][0]}. {' '.join(parts[1:])}" if len(parts) > 1 else full
            players[p["id"]] = {"n": short, "f": full, "h": (headshots.get(side) or {}).get(name_key(full)),
                                "j": p.get("jersey"), "sd": side, "pos": p.get("pos") or "F"}
            five[side].append(p["id"])
    return {"teams": teams, "players": players, "five": five, "confirmed": confirmed, "tip": tip_utc}
