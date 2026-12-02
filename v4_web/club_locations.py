"""Map positions for the team-map pages (plan Phase 8, step 6).

The maps used to hard-code one season's clubs in the templates, so they went
stale each summer (the 2026/27 maps still showed relegated clubs and missed
the promoted ones). These tables keep every club we have a stadium position
for; the pages show only the clubs in the current season, taken from ESPN's
league list (``current_clubs``). Add a row when a new club is promoted.

PL rows: football-data.org team id (links to /team/<id>), stadium lat/lon,
colour. La Liga rows: abbreviation, colour and zoom cluster.
"""

from __future__ import annotations

PL_CLUBS = [
    {"name": "Arsenal", "city": "London (N)", "id": 57, "lat": 51.5549, "lon": -0.1084, "colour": "#EF0107"},
    {"name": "Aston Villa", "city": "Birmingham", "id": 58, "lat": 52.5092, "lon": -1.8847, "colour": "#670E36"},
    {"name": "Bournemouth", "city": "Bournemouth", "id": 1044, "lat": 50.7353, "lon": -1.8382, "colour": "#DA291C"},
    {"name": "Brentford", "city": "London (W)", "id": 402, "lat": 51.4882, "lon": -0.2886, "colour": "#D40000"},
    {"name": "Brighton", "city": "Brighton", "id": 397, "lat": 50.8617, "lon": -0.0836, "colour": "#0057B8"},
    {"name": "Burnley", "city": "Burnley", "id": 328, "lat": 53.789, "lon": -2.23, "colour": "#6C1D45"},
    {"name": "Chelsea", "city": "London (SW)", "id": 61, "lat": 51.4816, "lon": -0.191, "colour": "#034694"},
    {"name": "Coventry City", "city": "Coventry", "id": 1076, "lat": 52.4481, "lon": -1.4955, "colour": "#59CBE8"},
    {"name": "Crystal Palace", "city": "London (SE)", "id": 354, "lat": 51.3983, "lon": -0.0855, "colour": "#C4122E"},
    {"name": "Everton", "city": "Liverpool", "id": 62, "lat": 53.4388, "lon": -2.9609, "colour": "#003399"},
    {"name": "Fulham", "city": "London (SW)", "id": 63, "lat": 51.475, "lon": -0.2218, "colour": "#888888"},
    {"name": "Hull City", "city": "Hull", "id": 322, "lat": 53.7462, "lon": -0.3678, "colour": "#F5A12D"},
    {"name": "Ipswich", "city": "Ipswich", "id": 349, "lat": 52.055, "lon": 1.145, "colour": "#0044A9"},
    {"name": "Leeds", "city": "Leeds", "id": 341, "lat": 53.7775, "lon": -1.5722, "colour": "#CCAA00"},
    {"name": "Leicester", "city": "Leicester", "id": 338, "lat": 52.6204, "lon": -1.1421, "colour": "#003090"},
    {"name": "Liverpool", "city": "Liverpool", "id": 64, "lat": 53.4088, "lon": -2.9508, "colour": "#C8102E"},
    {"name": "Manchester City", "city": "Manchester", "id": 65, "lat": 53.4831, "lon": -2.2004, "colour": "#6CABDD"},
    {"name": "Manchester United", "city": "Manchester", "id": 66, "lat": 53.4631, "lon": -2.2913, "colour": "#8B0000"},
    {"name": "Newcastle United", "city": "Newcastle", "id": 67, "lat": 54.9756, "lon": -1.6216, "colour": "#4a5568"},
    {"name": "Nottingham Forest", "city": "Nottingham", "id": 351, "lat": 52.9399, "lon": -1.1323, "colour": "#DD0000"},
    {"name": "Southampton", "city": "Southampton", "id": 340, "lat": 50.9058, "lon": -1.3914, "colour": "#D71920"},
    {"name": "Sunderland", "city": "Sunderland", "id": 71, "lat": 54.9145, "lon": -1.3883, "colour": "#EB172B"},
    {"name": "Tottenham", "city": "London (N)", "id": 73, "lat": 51.6042, "lon": -0.0661, "colour": "#3355AA"},
    {"name": "West Ham", "city": "London (E)", "id": 563, "lat": 51.5388, "lon": 0.0169, "colour": "#7A263A"},
    {"name": "Wolverhampton Wanderers", "city": "Wolverhampton", "id": 76, "lat": 52.59, "lon": -2.1305, "colour": "#FDB913"},
]

LALIGA_CLUBS = [
    {"name": "Real Madrid", "city": "Madrid", "lat": 40.4531, "lon": -3.6883, "color": "#FEBE10", "abbr": "RMA", "cluster": "madrid"},
    {"name": "Atletico Madrid", "city": "Madrid", "lat": 40.4361, "lon": -3.5996, "color": "#CB3524", "abbr": "ATM", "cluster": "madrid"},
    {"name": "Rayo Vallecano", "city": "Madrid", "lat": 40.3919, "lon": -3.661, "color": "#E40000", "abbr": "RAY", "cluster": "madrid"},
    {"name": "Getafe", "city": "Getafe", "lat": 40.3258, "lon": -3.7144, "color": "#1B4F9C", "abbr": "GET", "cluster": "madrid"},
    {"name": "Barcelona", "city": "Barcelona", "lat": 41.3809, "lon": 2.1228, "color": "#A50044", "abbr": "BAR", "cluster": "barcelona"},
    {"name": "Espanyol", "city": "Barcelona", "lat": 41.3475, "lon": 2.0754, "color": "#005499", "abbr": "ESP", "cluster": "barcelona"},
    {"name": "Sevilla", "city": "Seville", "lat": 37.3841, "lon": -5.9705, "color": "#E40000", "abbr": "SEV", "cluster": "seville"},
    {"name": "Real Betis", "city": "Seville", "lat": 37.3564, "lon": -5.9813, "color": "#007A2F", "abbr": "BET", "cluster": "seville"},
    {"name": "Valencia", "city": "Valencia", "lat": 39.475, "lon": -0.3585, "color": "#FF6900", "abbr": "VAL", "cluster": "valencia"},
    {"name": "Levante", "city": "Valencia", "lat": 39.4929, "lon": -0.3406, "color": "#003B8B", "abbr": "LEV", "cluster": "valencia"},
    {"name": "Villarreal", "city": "Villarreal", "lat": 39.9451, "lon": -0.104, "color": "#FFD700", "abbr": "VIL", "cluster": "none"},
    {"name": "Elche", "city": "Elche", "lat": 38.267, "lon": -0.6979, "color": "#2E7D32", "abbr": "ELC", "cluster": "none"},
    {"name": "Athletic Bilbao", "city": "Bilbao", "lat": 43.2642, "lon": -2.9493, "color": "#E40000", "abbr": "ATH", "cluster": "none"},
    {"name": "Real Sociedad", "city": "San Seb.", "lat": 43.3014, "lon": -1.9731, "color": "#0064A8", "abbr": "RSO", "cluster": "none"},
    {"name": "Alaves", "city": "Vitoria", "lat": 42.8459, "lon": -2.6742, "color": "#1B4F9C", "abbr": "ALA", "cluster": "none"},
    {"name": "Celta Vigo", "city": "Vigo", "lat": 42.2118, "lon": -8.7392, "color": "#6ECAD4", "abbr": "CEL", "cluster": "none"},
    {"name": "Oviedo", "city": "Oviedo", "lat": 43.362, "lon": -5.849, "color": "#003B8B", "abbr": "OVI", "cluster": "none"},
    {"name": "Girona", "city": "Girona", "lat": 41.9654, "lon": 2.8203, "color": "#B22222", "abbr": "GIR", "cluster": "none"},
    {"name": "Mallorca", "city": "Mallorca", "lat": 39.5908, "lon": 2.6966, "color": "#E40000", "abbr": "MLL", "cluster": "none"},
    {"name": "Osasuna", "city": "Pamplona", "lat": 42.7974, "lon": -1.6368, "color": "#B22222", "abbr": "OSA", "cluster": "none"},
    {"name": "Deportivo", "city": "A Coruña", "lat": 43.3687, "lon": -8.4174, "color": "#1E4FA3", "abbr": "DEP", "cluster": "none"},
    {"name": "Malaga", "city": "Málaga", "lat": 36.7342, "lon": -4.4266, "color": "#1C9FD6", "abbr": "MAL", "cluster": "none"},
    {"name": "Racing Santander", "city": "Santander", "lat": 43.4764, "lon": -3.7934, "color": "#00843D", "abbr": "RAC", "cluster": "none"},
]


def current_clubs(league: str, clubs: list[dict]) -> list[dict]:
    """Clubs in this season's league (ESPN team list); all rows if unavailable."""
    import espn_lineups

    teams = espn_lineups.league_teams(league)
    if not teams:
        return clubs
    return [c for c in clubs
            if max(espn_lineups.team_score(c["name"], t) for t in teams) >= espn_lineups.MIN_NAME_SCORE]


def current_season_label(today=None) -> str:
    """"2026/27" from August to July (European football seasons)."""
    from datetime import date

    today = today or date.today()
    start = today.year if today.month >= 7 else today.year - 1
    return f"{start}/{str(start + 1)[2:]}"
