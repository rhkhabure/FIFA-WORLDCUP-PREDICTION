"""
utils.py  —  V4.2
==================
Team themes, default squads, formation-aware SVG pitch generation.

TEAM_THEMES: real kit colours for all 20 PL teams + Big 5 clubs.
             get_theme_for_team() falls back to a DETERMINISTIC hash
             (using hashlib, not Python's randomised built-in hash())
             so colours are always the same across restarts.

DEFAULT_SQUADS: typical starting XI for all 20 PL teams, in position
                order matching the formation (GK first, then DEF, MID, FWD).
                Labelled "typical XI" in the UI -- not confirmed lineups.
                Update manually when significant squad changes happen.

DEFAULT_FORMATIONS: each team's most commonly used shape this season.
"""

import hashlib
from html import escape
import json
from urllib.parse import quote

# ── League team lists ─────────────────────────────────────────────────────────
LEAGUE_TEAMS = {
    "Premier League": [
        "Arsenal", "Aston Villa", "Bournemouth", "Brentford", "Brighton",
        "Burnley", "Chelsea", "Crystal Palace", "Everton", "Fulham",
        "Ipswich", "Leeds", "Leicester", "Liverpool", "Manchester City",
        "Manchester United", "Newcastle United", "Nottingham Forest",
        "Southampton", "Sunderland", "Tottenham", "West Ham", "Wolverhampton Wanderers",
    ],
    "La Liga": [
        "Real Madrid", "Barcelona", "Atletico Madrid", "Athletic Club",
        "Real Sociedad", "Villarreal", "Real Betis", "Valencia", "Sevilla",
        "Osasuna", "Celta Vigo", "Girona", "Mallorca", "Getafe",
        "Las Palmas", "Rayo Vallecano", "Espanyol", "Alaves", "Valladolid", "Leganes",
    ],
    "Serie A": [
        "Inter Milan", "AC Milan", "Juventus", "Atalanta", "Bologna",
        "Roma", "Lazio", "Fiorentina", "Napoli", "Torino",
        "Genoa", "Monza", "Lecce", "Empoli", "Udinese",
        "Hellas Verona", "Cagliari", "Como", "Parma", "Venezia",
    ],
    "Bundesliga": [
        "Bayer Leverkusen", "Bayern Munich", "VfB Stuttgart", "RB Leipzig",
        "Borussia Dortmund", "Eintracht Frankfurt", "Hoffenheim", "Freiburg",
        "Heidenheim", "Augsburg", "Werder Bremen", "Wolfsburg",
        "Borussia Monchengladbach", "Bochum", "Union Berlin",
        "Mainz 05", "St. Pauli", "Holstein Kiel",
    ],
    "Ligue 1": [
        "Paris Saint Germain", "Monaco", "Marseille", "Lille", "Lens",
        "Nice", "Lyon", "Rennes", "Reims", "Toulouse",
        "Montpellier", "Strasbourg", "Nantes", "Le Havre", "Brest",
        "Auxerre", "Angers", "Saint-Etienne",
    ],
}

TEAM_MANAGERS = {
    "Arsenal"             : "Mikel Arteta",
    "Manchester City"     : "Pep Guardiola",
    "Liverpool"           : "Arne Slot",
    "Manchester United"   : "Ruben Amorim",
    "Chelsea"             : "Enzo Maresca",
    "Tottenham"           : "Ange Postecoglou",
    "Aston Villa"         : "Unai Emery",
    "Newcastle United"    : "Eddie Howe",
    "West Ham"            : "Julen Lopetegui",
    "Brighton"            : "Fabian Hurzeler",
    "Brentford"           : "Thomas Frank",
    "Fulham"              : "Marco Silva",
    "Wolverhampton Wanderers": "Gary O'Neil",
    "Crystal Palace"      : "Oliver Glasner",
    "Nottingham Forest"   : "Nuno Espirito Santo",
    "Everton"             : "Sean Dyche",
    "Bournemouth"         : "Andoni Iraola",
    "Ipswich"             : "Kieran McKenna",
    "Leicester"           : "Steve Cooper",
    "Southampton"         : "Russell Martin",
    "Real Madrid"         : "Carlo Ancelotti",
    "Barcelona"           : "Hansi Flick",
    "Atletico Madrid"     : "Diego Simeone",
    "Juventus"            : "Thiago Motta",
    "AC Milan"            : "Paulo Fonseca",
    "Inter Milan"         : "Simone Inzaghi",
    "Bayern Munich"       : "Vincent Kompany",
    "Borussia Dortmund"   : "Nuri Sahin",
    "Bayer Leverkusen"    : "Xabi Alonso",
    "Paris Saint Germain" : "Luis Enrique",
    "Marseille"           : "Roberto De Zerbi",
}

# ── Team colours (real kit primaries) ─────────────────────────────────────────
# All 20 PL teams + major Big 5 clubs.
# primary = dominant kit colour shown on the pitch dots.
# secondary = accent / away colour.
# bg = subtle page tint when this team is active.
TEAM_THEMES = {
    # ── Premier League ─────────────────────────────────────────────────────────
    "Arsenal"                  : {"primary": "#EF0107", "secondary": "#023474", "bg": "#1A0505"},
    "Aston Villa"              : {"primary": "#670E36", "secondary": "#95BFE5", "bg": "#110209"},
    "Bournemouth"              : {"primary": "#DA291C", "secondary": "#000000", "bg": "#1A0505"},
    "Brentford"                : {"primary": "#D40000", "secondary": "#FBB800", "bg": "#1A0505"},
    "Brighton"                 : {"primary": "#0057B8", "secondary": "#FFFFFF", "bg": "#021529"},
    "Burnley"                  : {"primary": "#6C1D45", "secondary": "#99D6EA", "bg": "#120208"},
    "Chelsea"                  : {"primary": "#034694", "secondary": "#DBA111", "bg": "#04142B"},
    "Crystal Palace"           : {"primary": "#1B458F", "secondary": "#C4122E", "bg": "#030D1E"},
    "Everton"                  : {"primary": "#003399", "secondary": "#FFFFFF", "bg": "#00092B"},
    "Fulham"                   : {"primary": "#FFFFFF", "secondary": "#000000", "bg": "#111111"},
    "Ipswich"                  : {"primary": "#0044A9", "secondary": "#FFFFFF", "bg": "#001430"},
    "Leeds"                    : {"primary": "#FFFFFF", "secondary": "#FFCD00", "bg": "#111111"},
    "Leicester"                : {"primary": "#003090", "secondary": "#FDBE11", "bg": "#000C28"},
    "Liverpool"                : {"primary": "#C8102E", "secondary": "#00B2A9", "bg": "#180205"},
    "Manchester City"          : {"primary": "#6CABDD", "secondary": "#1C2C5B", "bg": "#0B1320"},
    "Manchester United"        : {"primary": "#DA291C", "secondary": "#FBE122", "bg": "#1C0A0A"},
    "Newcastle United"         : {"primary": "#241F20", "secondary": "#FFFFFF", "bg": "#111111"},
    "Nottingham Forest"        : {"primary": "#DD0000", "secondary": "#FFFFFF", "bg": "#1A0000"},
    "Southampton"              : {"primary": "#D71920", "secondary": "#130C0E", "bg": "#1A0000"},
    "Sunderland"               : {"primary": "#EB172B", "secondary": "#000000", "bg": "#1A0005"},
    "Tottenham"                : {"primary": "#132257", "secondary": "#FFFFFF", "bg": "#02040A"},
    "West Ham"                 : {"primary": "#7A263A", "secondary": "#1BB1E7", "bg": "#110005"},
    "Wolverhampton Wanderers"  : {"primary": "#FDB913", "secondary": "#231F20", "bg": "#1A1200"},

    # ── La Liga ────────────────────────────────────────────────────────────────
    "Real Madrid"              : {"primary": "#FFFFFF", "secondary": "#00529F", "bg": "#0F1626"},
    "Barcelona"                : {"primary": "#A50044", "secondary": "#004D98", "bg": "#0A1128"},
    "Atletico Madrid"          : {"primary": "#CB3524", "secondary": "#272E61", "bg": "#140503"},

    # ── Serie A ────────────────────────────────────────────────────────────────
    "Juventus"                 : {"primary": "#FFFFFF", "secondary": "#000000", "bg": "#111111"},
    "AC Milan"                 : {"primary": "#FB090B", "secondary": "#000000", "bg": "#1A0101"},
    "Inter"                    : {"primary": "#010E80", "secondary": "#FFFFFF", "bg": "#010214"},
    "Inter Milan"              : {"primary": "#010E80", "secondary": "#FFFFFF", "bg": "#010214"},
    "Napoli"                   : {"primary": "#12A0C3", "secondary": "#FFFFFF", "bg": "#031620"},

    # ── Bundesliga ─────────────────────────────────────────────────────────────
    "Bayern Munich"            : {"primary": "#DC052D", "secondary": "#0066B2", "bg": "#1C0005"},
    "Borussia Dortmund"        : {"primary": "#FDE100", "secondary": "#000000", "bg": "#1A1700"},
    "Bayer Leverkusen"         : {"primary": "#E32221", "secondary": "#000000", "bg": "#170303"},
    "RB Leipzig"               : {"primary": "#DD0741", "secondary": "#FFFFFF", "bg": "#170010"},

    # ── Ligue 1 ────────────────────────────────────────────────────────────────
    "Paris Saint Germain"      : {"primary": "#004170", "secondary": "#DA291C", "bg": "#020D1A"},
    "Marseille"                : {"primary": "#2FAEE0", "secondary": "#FFFFFF", "bg": "#05161C"},

    # ── Default fallback ───────────────────────────────────────────────────────
    "Default"                  : {"primary": "#14b8a6", "secondary": "#0f172a", "bg": "#0b0f19"},
}


def get_theme_for_team(team_name: str) -> dict:
    if team_name in TEAM_THEMES:
        return TEAM_THEMES[team_name]
    # Deterministic colour from team name -- uses hashlib (not Python's
    # randomised built-in hash()) so the same colour every restart.
    h = int(hashlib.md5(team_name.encode()).hexdigest(), 16)
    r = max(80, (h >> 16) & 0xFF)
    g = max(80, (h >> 8)  & 0xFF)
    b = max(80,  h        & 0xFF)
    return {
        "primary"  : f"#{r:02x}{g:02x}{b:02x}",
        "secondary": "#FFFFFF",
        "bg"       : f"#{r//8:02x}{g//8:02x}{b//8:02x}",
    }


# ── Team crest URLs (football-data.org static CDN, no auth needed) ────────────
_CREST_IDS: dict[str, int] = {
    # Verified from football-data.org /competitions/PL/teams?season=2025
    "Arsenal"                 : 57,
    "Aston Villa"             : 58,
    "Chelsea"                 : 61,
    "Everton"                 : 62,
    "Fulham"                  : 63,
    "Liverpool"               : 64,
    "Manchester City"         : 65,
    "Manchester United"       : 66,
    "Newcastle United"        : 67,
    "Sunderland"              : 71,
    "Tottenham"               : 73,
    "Wolverhampton Wanderers" : 76,
    "Burnley"                 : 328,
    "Leeds"                   : 341,
    "Nottingham Forest"       : 351,
    "Crystal Palace"          : 354,
    "Brighton"                : 397,
    "Brentford"               : 402,
    "West Ham"                : 563,
    # Bournemouth uses a name slug not an ID on the CDN
    # handled separately in get_crest_url below
    "Bournemouth"             : 1044,
    # Teams missing from 2025/26 API list -- use best known IDs
    "Ipswich"                 : 610,
    "Leicester"               : 338,
    "Southampton"             : 340,
    # Hull City and Coventry are Championship sides, no PL crest
    # Big 5 extras
    "Real Madrid"             : 86,
    "Barcelona"               : 81,
    "Atletico Madrid"         : 78,
    "Inter"                   : 108,
    "Inter Milan"             : 108,
    "Bayern Munich"           : 5,
    "Borussia Dortmund"       : 4,
    "Paris Saint Germain"     : 524,
}
_CREST_BASE = "https://crests.football-data.org"

# Special cases where the CDN uses a name slug instead of numeric ID
_CREST_SLUGS: dict[str, str] = {
    "Bournemouth": "bournemouth",
}


def get_crest_url(team_name: str, fallback_url: str = "") -> str:
    """
    Returns the football-data.org CDN crest URL for a team.
    Checks slug overrides first, then numeric IDs, then fallback_url.
    """
    if team_name in _CREST_SLUGS:
        return f"{_CREST_BASE}/{_CREST_SLUGS[team_name]}.png"
    tid = _CREST_IDS.get(team_name)
    if tid:
        return f"{_CREST_BASE}/{tid}.png"
    return fallback_url


def get_crest_proxy_url(team_name: str) -> str:
    """
    Returns the local proxy URL for a team crest.
    Use this in SVG <image> tags to avoid CORS issues.
    Returns "" if the team has no known crest.
    """
    if team_name in _CREST_SLUGS or team_name in _CREST_IDS:
        # URL-encode spaces
        safe_name = team_name.replace(" ", "%20")
        return f"/crest/{safe_name}"
    return ""
# Each team's most commonly used shape this season.
# Format: "DEF-MID-FWD" (GK always assumed as +1).
DEFAULT_FORMATIONS = {
    "Arsenal"                  : "4-3-3",
    "Aston Villa"              : "4-2-3-1",
    "Bournemouth"              : "4-2-3-1",
    "Brentford"                : "4-3-3",
    "Brighton"                 : "4-2-3-1",
    "Burnley"                  : "4-4-2",
    "Chelsea"                  : "4-2-3-1",
    "Crystal Palace"           : "4-3-3",
    "Everton"                  : "4-4-2",
    "Fulham"                   : "4-2-3-1",
    "Ipswich"                  : "4-2-3-1",
    "Leeds"                    : "4-3-3",
    "Leicester"                : "4-2-3-1",
    "Liverpool"                : "4-3-3",
    "Manchester City"          : "4-2-3-1",
    "Manchester United"        : "3-4-2-1",
    "Newcastle United"         : "4-3-3",
    "Nottingham Forest"        : "4-2-3-1",
    "Southampton"              : "4-4-2",
    "Sunderland"               : "4-2-3-1",
    "Tottenham"                : "4-3-3",
    "West Ham"                 : "4-2-3-1",
    "Wolverhampton Wanderers"  : "4-3-3",
    # Big 5 clubs
    "Real Madrid"              : "4-3-3",
    "Barcelona"                : "4-3-3",
    "Atletico Madrid"          : "4-4-2",
    "Inter"                    : "3-5-2",
    "Inter Milan"              : "3-5-2",
    "Bayern Munich"            : "4-2-3-1",
    "Borussia Dortmund"        : "4-2-3-1",
    "Bayer Leverkusen"         : "3-4-2-1",
    "Paris Saint Germain"      : "4-3-3",
}


# ── Default squads (typical XI, position order: GK, DEF..., MID..., FWD...) ──
# Ordered to match the formation in DEFAULT_FORMATIONS.
# Update manually when major squad changes happen.
DEFAULT_SQUADS = {
    "Arsenal"        : ["Raya", "White", "Saliba", "Gabriel", "Timber",
                        "Partey", "Rice", "Odegaard",
                        "Saka", "Havertz", "Martinelli"],
    "Aston Villa"    : ["Martinez", "Cash", "Konsa", "Torres", "Digne",
                        "Onana", "Tielemans",
                        "McGinn", "Bailey", "Watkins", "Rogers"],
    "Bournemouth"    : ["Flekken", "Smith", "Zabarnyi", "Senesi", "Kerkez",
                        "Cook", "Lerma",
                        "Semenyo", "Kluivert", "Ouattara", "Evanilson"],
    "Brentford"      : ["Flekken", "Roerslev", "Collins", "Pinnock", "Henry",
                        "Norgaard", "Janelt", "Jensen",
                        "Schade", "Wissa", "Mbeumo"],
    "Brighton"       : ["Verbruggen", "Veltman", "Dunk", "van Hecke", "Estupinan",
                        "Gross", "Gilmour",
                        "Minteh", "Joao Pedro", "Adingra", "Welbeck"],
    "Burnley"        : ["Trafford", "Roberts", "Beyer", "Taylor", "Maatsen",
                        "Brownhill", "Cork", "Cullen", "Berge",
                        "Rodriguez", "Weghorst"],
    "Chelsea"        : ["Sanchez", "Gusto", "Fofana", "Colwill", "Cucurella",
                        "Caicedo", "Fernandez",
                        "Madueke", "Palmer", "Nkunku", "Jackson"],
    "Crystal Palace" : ["Henderson", "Clyne", "Guehi", "Andersen", "Mitchell",
                        "Eze", "Hughes", "Wharton",
                        "Schlupp", "Mateta", "Olise"],
    "Everton"        : ["Pickford", "Coleman", "Tarkowski", "Branthwaite", "Mykolenko",
                        "Gueye", "Onana", "Doucoure", "McNeil",
                        "Calvert-Lewin", "Beto"],
    "Fulham"         : ["Leno", "Tete", "Diop", "Ream", "Robinson",
                        "Lukic", "Reed",
                        "Andreas", "Wilson", "Vinicius", "Iwobi"],
    "Ipswich"        : ["Flaherty", "Walton", "Woolfenden", "O'Shea", "Davis",
                        "Morsy", "Luongo",
                        "Hutchinson", "Chaplin", "Hirst", "Broadhead"],
    "Leeds"          : ["Meslier", "Ayling", "Cooper", "Struijk", "Firpo",
                        "Adams", "Roca", "Gruev",
                        "Gnonto", "Bamford", "Rodriguez"],
    "Leicester"      : ["Ward", "Justin", "Faes", "Evans", "Thomas",
                        "Ndidi", "Winks",
                        "Daka", "Tielemans", "Vardy", "Iheanacho"],
    "Liverpool"      : ["Alisson", "Alexander-Arnold", "Konate", "Van Dijk", "Robertson",
                        "Gravenberch", "Mac Allister", "Szoboszlai",
                        "Salah", "Nunez", "Diaz"],
    "Manchester City": ["Ederson", "Walker", "Dias", "Akanji", "Gvardiol",
                        "Rodri", "De Bruyne",
                        "Bernardo", "Doku", "Haaland", "Foden"],
    "Manchester United": ["Onana", "Dalot", "Maguire", "Martinez", "Shaw",
                          "Casemiro", "Mainoo",
                          "Fernandes", "Rashford",
                          "Garnacho", "Hojlund"],
    "Newcastle United": ["Pope", "Trippier", "Schar", "Botman", "Hall",
                         "Guimaraes", "Longstaff", "Tonali",
                         "Murphy", "Isak", "Gordon"],
    "Nottingham Forest": ["Turner", "Aina", "Murillo", "Milenkovic", "Williams",
                          "Yates", "Mangala",
                          "Elanga", "Gibbs-White", "Hudson-Odoi", "Awoniyi"],
    "Southampton"    : ["Bazunu", "Walker-Peters", "Harwood-Bellis", "Bednarek", "Manning",
                        "Ward-Prowse", "Romeo", "Ugochukwu", "Smallbone",
                        "Armstrong", "Archer"],
    "Sunderland"     : ["Patterson", "Hume", "Batth", "O'Nien", "Cirkin",
                        "Neil", "Evans",
                        "Amad", "Clarke", "Stewart", "Roberts"],
    "Tottenham"      : ["Vicario", "Pedro Porro", "Romero", "Van de Ven", "Udogie",
                        "Bissouma", "Sarr", "Maddison",
                        "Son", "Johnson", "Kulusevski"],
    "West Ham"       : ["Fabianski", "Coufal", "Zouma", "Aguerd", "Emerson",
                        "Soucek", "Rice",
                        "Paqueta", "Bowen", "Antonio", "Kudus"],
    "Wolverhampton Wanderers": ["Sa", "Semedo", "Dawson", "Toti", "Ait-Nouri",
                                "Lemina", "Joao Gomes", "Neves",
                                "Hwang", "Cunha", "Sarabia"],
    # Big 5
    "Real Madrid"    : ["Courtois", "Carvajal", "Militao", "Rudiger", "Mendy",
                        "Valverde", "Tchouameni", "Bellingham",
                        "Rodrygo", "Vinicius Jr", "Mbappe"],
    "Barcelona"      : ["Ter Stegen", "Kounde", "Cubarsi", "Inigo Martinez", "Balde",
                        "Casado", "Pedri", "De Jong",
                        "Yamal", "Lewandowski", "Raphinha"],
    "Atletico Madrid": ["Oblak", "Molina", "Gimenez", "Witsel", "Reinildo",
                        "Koke", "De Paul", "Saul", "Llorente",
                        "Griezmann", "Morata"],
    "Inter":          ["Sommer", "Pavard", "Acerbi", "Bastoni",
                       "Dumfries", "Barella", "Calhanoglu", "Mkhitaryan",
                       "Dimarco", "Thuram", "Lautaro Martinez"],
    "Inter Milan":    ["Sommer", "Pavard", "Acerbi", "Bastoni",
                       "Dumfries", "Barella", "Calhanoglu", "Mkhitaryan",
                       "Dimarco", "Thuram", "Lautaro Martinez"],
    "Bayern Munich"  : ["Neuer", "Kimmich", "Upamecano", "De Ligt", "Davies",
                        "Goretzka", "Laimer",
                        "Muller", "Sane", "Kane", "Gnabry"],
    "Borussia Dortmund": ["Kobel", "Ryerson", "Hummels", "Schlotterbeck", "Maatsen",
                          "Can", "Kramer",
                          "Brandt", "Reus", "Adeyemi", "Fullkrug"],
    "Paris Saint Germain": ["Donnarumma", "Hakimi", "Marquinhos", "Skriniar", "Hernandez",
                            "Ugarte", "Fabian", "Vitinha",
                            "Dembele", "Mbappe", "Barcola"],
}


def get_squad_for_team(team_name: str) -> list[str]:
    # Try direct match first, then common aliases
    if team_name in DEFAULT_SQUADS:
        return DEFAULT_SQUADS[team_name]
    # Common API name -> short name mappings
    _SQUAD_ALIASES = {
        "FC Internazionale Milano": "Inter",
        "Inter Milan"             : "Inter",
        "West Ham United"        : "West Ham",
        "Leeds United"           : "Leeds",
        "Newcastle United"       : "Newcastle United",
        "Nottingham Forest"      : "Nottingham Forest",
        "Wolverhampton Wanderers": "Wolverhampton Wanderers",
        "Tottenham Hotspur"      : "Tottenham",
        "Leicester City"         : "Leicester",
        "Manchester United"      : "Manchester United",
        "Manchester City"        : "Manchester City",
        "Nott'm Forest"          : "Nottingham Forest",
        "Ipswich Town"           : "Ipswich",
    }
    canonical = _SQUAD_ALIASES.get(team_name, team_name)
    return DEFAULT_SQUADS.get(canonical, [f"P{i+1}" for i in range(11)])


def get_formation_for_team(team_name: str) -> str:
    if team_name in DEFAULT_FORMATIONS:
        return DEFAULT_FORMATIONS[team_name]
    _FORMATION_ALIASES = {
        "Inter Milan": "Inter",
        "West Ham United"        : "West Ham",
        "Leeds United"           : "Leeds",
        "Tottenham Hotspur"      : "Tottenham",
        "Leicester City"         : "Leicester",
        "Nott'm Forest"          : "Nottingham Forest",
        "Ipswich Town"           : "Ipswich",
    }
    canonical = _FORMATION_ALIASES.get(team_name, team_name)
    return DEFAULT_FORMATIONS.get(canonical, "4-3-3")


# ── SVG pitch generators ──────────────────────────────────────────────────────

def generate_pitch_svg_vertical(formation="4-3-3", team_color="#14b8a6",
                                players=None, team_name="Default",
                                league="pl", team_id=None):
    """
    Attacking half-pitch for the Team Profile page.
    Shows GK → halfway line only (top half of pitch).
    Green turf, white markings, faded crest watermark.
    """
    if players is None:
        players = get_squad_for_team(team_name)

    def parse_formation(fmt_str):
        if not fmt_str or fmt_str == "0-0": return [1, 4, 3, 3]
        return [1] + [int(x) for x in fmt_str.split("-")]

    lines = parse_formation(formation)
    W, H = 300, 320   # wider viewBox gives player labels room across the pitch

    crest_url = get_crest_proxy_url(team_name)

    svg = (
        f'<svg class="team-profile-pitch" width="100%" style="display:block;margin:0 auto;"'
        f' viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg">'
        '<defs>'
        f'<pattern id="grass-v" x="0" y="0" width="20" height="{H}"'
        ' patternUnits="userSpaceOnUse">'
        f'<rect width="10" height="{H}" fill="#1a6b2e"/>'
        f'<rect x="10" width="10" height="{H}" fill="#1d7533"/>'
        '</pattern>'
        '<clipPath id="pitch-clip-v">'
        f'<rect x="8" y="8" width="{W-16}" height="{H-8}" rx="4"/>'
        '</clipPath>'
        '</defs>'

        # Background + grass
        f'<rect width="{W}" height="{H}" fill="#1a6b2e" rx="6" ry="6"/>'
        f'<rect x="8" y="8" width="{W-16}" height="{H}"'
        f' fill="url(#grass-v)" clip-path="url(#pitch-clip-v)"/>'
    )

    # Faded crest — larger, centred in the half
    if crest_url:
        svg += (
            f'<image href="{crest_url}"'
            f' x="{W//2 - 36}" y="{H//2 - 30}" width="72" height="72"'
            f' opacity="0.18" clip-path="url(#pitch-clip-v)"/>'
        )

    # Pitch markings (white)
    svg += (
        # Side and top boundary (no bottom line — open at halfway)
        f'<line x1="8" y1="8" x2="8" y2="{H}" stroke="white" stroke-width="1.2"/>'
        f'<line x1="{W-8}" y1="8" x2="{W-8}" y2="{H}" stroke="white" stroke-width="1.2"/>'
        f'<line x1="8" y1="8" x2="{W-8}" y2="8" stroke="white" stroke-width="1.2"/>'
        # Penalty area
        f'<rect x="{W//2 - 40}" y="8" width="80" height="44"'
        f' fill="none" stroke="white" stroke-width="1"/>'
        # Goal area
        f'<rect x="{W//2 - 18}" y="8" width="36" height="16"'
        f' fill="none" stroke="white" stroke-width="1"/>'
        # Penalty spot
        f'<circle cx="{W//2}" cy="34" r="2" fill="white"/>'
        # Goal
        f'<rect x="{W//2 - 18}" y="2" width="36" height="6"'
        f' fill="none" stroke="white" stroke-width="1"/>'
        # Halfway line (bottom of visible area)
        f'<line x1="8" y1="{H}" x2="{W-8}" y2="{H}"'
        f' stroke="white" stroke-width="1" stroke-dasharray="4,3"/>'
        # Centre circle arc (only the top half visible)
        f'<path d="M {W//2 - 28} {H} A 28 28 0 0 1 {W//2 + 28} {H}"'
        f' fill="none" stroke="white" stroke-width="1"/>'
        f'<circle cx="{W//2}" cy="{H}" r="2" fill="white"/>'
    )

    # Players — spread across the half-pitch
    if lines:
        y_steps = len(lines)
        p_idx = 0
        for row_idx, num_players in enumerate(lines):
            # GK near top (y=20), last row near halfway (y=H-14)
            y = 20 + ((H - 34) / max(1, y_steps - 1)) * row_idx
            for col_idx in range(num_players):
                x = 14 + ((W - 28) / (num_players + 1)) * (col_idx + 1)
                if p_idx >= len(players):
                    p_idx += 1
                    continue
                name = players[p_idx]
                name_parts = name.split()
                label = name_parts[-1] if name_parts else name
                player_query = (
                    f"name={quote(name, safe='')}"
                    f"&team={quote(team_name, safe='')}"
                    f"&league={quote(league, safe='')}"
                )
                if team_id:
                    player_query += f"&team_id={quote(str(team_id), safe='')}"
                svg += (
                    f'<a href="/player?{escape(player_query, quote=True)}"'
                    f' style="cursor:pointer;">'
                    f'<title>{escape(name)}</title>'
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7"'
                    f' fill="{team_color}" stroke="white" stroke-width="1.5"/>'
                    f'<text x="{x:.1f}" y="{y + 13:.1f}" fill="white"'
                    f' font-family="\'JetBrains Mono\',monospace"'
                    f' font-size="6px" text-anchor="middle"'
                    f' style="text-shadow:0 0 3px rgba(0,0,0,0.9)">{escape(label)}</text>'
                    f'</a>'
                )
                p_idx += 1

    svg += "</svg>"
    return svg


_NAME_PARTICLES = {"van", "von", "de", "den", "der", "da", "das", "dos", "di", "del", "della",
                   "le", "la", "du", "mac", "st", "st.", "ter", "ten", "el", "al", "bin", "ben"}
PITCH_LABEL_MAX = 13
PITCH_FONT = 6.0
PITCH_CHAR_W = 0.6 * PITCH_FONT   # monospace advance width


def pitch_label(name: str) -> str:
    """Short pitch label: the surname with its particles ("van Dijk",
    "Mac Allister", "De Bruyne"), at most PITCH_LABEL_MAX characters."""
    parts = (name or "").split()
    if len(parts) <= 1:
        label = name or ""
    else:
        start = len(parts) - 1
        while start > 1 and parts[start - 1].lower() in _NAME_PARTICLES:
            start -= 1
        label = " ".join(parts[start:])
    if len(label) > PITCH_LABEL_MAX:
        label = label[:PITCH_LABEL_MAX - 1].rstrip() + "…"
    return label


def _place_pitch_labels(people: list[tuple]) -> list[str]:
    """Shirts with labels below them, moved above when a label would overlap
    one already placed (e.g. the two strikers at the centre line, or an
    attacking midfielder and the striker on the same row)."""
    placed: list[tuple[float, float, float, float]] = []
    out = []

    def box(x, label_y, text):
        half = len(text) * PITCH_CHAR_W / 2 + 1
        return (x - half, label_y - PITCH_FONT, x + half, label_y + 1.5)

    def clashes(b):
        return any(b[0] < o[2] and o[0] < b[2] and b[1] < o[3] and o[1] < b[3] for o in placed)

    for jersey, x, y, name, href in people:
        text = pitch_label(name)
        label_y = y + 11
        for candidate in (y + 11, y - 8):
            if not clashes(box(x, candidate, text)):
                label_y = candidate
                break
        placed.append(box(x, label_y, text))
        out.append(_pitch_player(jersey, x, y, name, href, label_y))
    return out


def _pitch_player(jersey_svg: str, x: float, y: float, name: str, href: str,
                  label_y: float | None = None) -> str:
    """One linked shirt with a short, escaped label and the full name as tooltip."""
    return (
        f'<a href="{escape(href)}" style="cursor:pointer;">'
        f'<title>{escape(name)}</title>'
        f'{jersey_svg}'
        f'<text x="{x:.1f}" y="{(y + 11 if label_y is None else label_y):.1f}" fill="white"'
        f' font-family="\'JetBrains Mono\',monospace"'
        f' font-size="{PITCH_FONT:g}px" text-anchor="middle"'
        f' style="text-shadow:0 0 3px rgba(0,0,0,0.8)">{escape(pitch_label(name))}</text>'
        f'</a>'
    )


def generate_pitch_svg_horizontal(home_formation="4-3-3", away_formation="4-3-3",
                                  home_color="#14b8a6", away_color="#f43f5e",
                                  home_players=None, away_players=None,
                                  home_team="Home", away_team="Away",
                                  home_crest_url: str = "",
                                  away_crest_url: str = "",
                                  h_score: int | None = None,
                                  a_score: int | None = None,
                                  status: str = "",
                                  league: str = "pl",
                                  player_hrefs: dict | None = None):
    """
    Full horizontal pitch for the Live Match page.

    Labels show the surname only (pitch_label) with the full name as a
    tooltip; ``player_hrefs`` maps a full name to its player page (ESPN ids
    from the confirmed lineup), else the older /player?name= link is used.

    Changes from original:
    - Grass green pitch (#1a6b2e) instead of dark background
    - White pitch markings instead of slate
    - Translucent home-team crest watermarked at centre circle
      (only when home_crest_url is supplied -- graceful no-op otherwise)
    - Player dots now have a subtle drop-shadow glow
    - Player name text is white-on-dark for legibility on green
    """
    if home_players is None or len(home_players) == 0:
        home_players = get_squad_for_team(home_team)
    if away_players is None or len(away_players) == 0:
        away_players = get_squad_for_team(away_team)

    W, H = 320, 200   # viewBox scales with the full width of the lineup card

    svg = (
        f'<svg width="100%" style="max-width:100%;display:block;margin:0 auto;"'
        f' viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg"'
        f' xmlns:xlink="http://www.w3.org/1999/xlink">'

        # ── Defs ──────────────────────────────────────────────────────────────
        '<defs>'
        # Subtle grass stripe pattern (alternating shades)
        '<pattern id="grass" x="0" y="0" width="20" height="200"'
        ' patternUnits="userSpaceOnUse">'
        '<rect width="10" height="200" fill="#1a6b2e"/>'
        '<rect x="10" width="10" height="200" fill="#1d7533"/>'
        '</pattern>'
        # Clip path for rounded pitch boundary
        '<clipPath id="pitch-clip">'
        '<rect x="8" y="8" width="304" height="184" rx="4"/>'
        '</clipPath>'
        '</defs>'

        # ── Pitch surface ──────────────────────────────────────────────────────
        '<rect width="320" height="200" fill="#1a6b2e" rx="6" ry="6"/>'
        '<rect x="8" y="8" width="304" height="184" fill="url(#grass)" clip-path="url(#pitch-clip)"/>'

        # ── Home crest watermark (translucent, centred on pitch) ────────────
    )

    if home_crest_url:
        # Semi-transparent crest at the centre circle -- opacity 0.07 gives
        # a barely-there watermark visible enough to read, not so loud it
        # competes with the players
        svg += (
            f'<image href="{home_crest_url}" '
            f'x="{W//2 - 24}" y="{H//2 - 24}" width="48" height="48" '
            f'opacity="0.22" clip-path="url(#pitch-clip)"/>'
        )

    # ── Pitch markings (white) ────────────────────────────────────────────────
    svg += (
        # Outer boundary
        '<rect x="8" y="8" width="304" height="184" fill="none"'
        ' stroke="white" stroke-width="1.2" rx="4"/>'
        # Halfway line
        '<line x1="160" y1="8" x2="160" y2="192" stroke="white" stroke-width="1"/>'
        # Centre circle
        '<circle cx="160" cy="100" r="28" fill="none" stroke="white" stroke-width="1"/>'
        '<circle cx="160" cy="100" r="2" fill="white"/>'
        # Home penalty area (left)
        '<rect x="8" y="44" width="44" height="112" fill="none" stroke="white" stroke-width="1"/>'
        # Home goal area (left)
        '<rect x="8" y="72" width="16" height="56" fill="none" stroke="white" stroke-width="1"/>'
        # Home penalty spot
        '<circle cx="36" cy="100" r="2" fill="white"/>'
        # Home penalty arc (the "D" outside the box)
        '<path d="M52 72 A32 32 0 0 1 52 128" fill="none"'
        ' stroke="white" stroke-width="1"/>'
        # Home goal
        '<rect x="2" y="82" width="6" height="36" fill="none" stroke="white" stroke-width="1"/>'
        # Away penalty area (right)
        '<rect x="268" y="44" width="44" height="112" fill="none" stroke="white" stroke-width="1"/>'
        # Away goal area (right)
        '<rect x="296" y="72" width="16" height="56" fill="none" stroke="white" stroke-width="1"/>'
        # Away penalty spot
        '<circle cx="284" cy="100" r="2" fill="white"/>'
        # Away penalty arc (the "D" outside the box)
        '<path d="M268 72 A32 32 0 0 0 268 128" fill="none"'
        ' stroke="white" stroke-width="1"/>'
        # Away goal
        '<rect x="312" y="82" width="6" height="36" fill="none" stroke="white" stroke-width="1"/>'
    )

    # ── Kit definitions — jersey colours + initials ──────────────────────────
    # Keyed by normalised team name. Each entry: (fill, stroke, initials)
    # fill   = main jersey colour
    # stroke = border / trim colour
    # stripes = optional list of (x_offset, width, colour) for vertical stripes
    # sash   = optional (x1,y1,x2,y2 polygon points) for diagonal sash
    # The jersey path viewBox is 0 0 40 44; player dots map to r=6 circles
    # so jersey is drawn at 12×13.2 in SVG coords (scaled from 40×44)

    _KITS: dict[str, dict] = {
        # ── Premier League ──────────────────────────────────────────────────
        "Arsenal"          : {"fill":"#EF0107","stroke":"#fff","abbr":"ARS"},
        "Aston Villa"      : {"fill":"#670E36","stroke":"#94BEE5","abbr":"AVL"},
        "Brentford"        : {"fill":"#e00000","stroke":"#fff","abbr":"BRE",
                               "stripes":[(15,5,"#fff"),(25,5,"#fff")]},
        "Brighton"         : {"fill":"#0057B8","stroke":"#fff","abbr":"BHA",
                               "stripes":[(10,5,"#fff"),(20,5,"#fff"),(30,5,"#fff")]},
        "Bournemouth"      : {"fill":"#DA291C","stroke":"#000","abbr":"BOU",
                               "stripes":[(14,5,"#000"),(24,5,"#000")]},
        "Chelsea"          : {"fill":"#034694","stroke":"#fff","abbr":"CHE"},
        "Crystal Palace"   : {"fill":"#C4122E","stroke":"#1B458F","abbr":"CRY",
                               "stripes":[(19,11,"#1B458F")]},
        "Everton"          : {"fill":"#003399","stroke":"#fff","abbr":"EVE"},
        "Fulham"           : {"fill":"#fff","stroke":"#222","abbr":"FUL"},
        "Ipswich Town"     : {"fill":"#0044A0","stroke":"#fff","abbr":"IPS"},
        "Ipswich"          : {"fill":"#0044A0","stroke":"#fff","abbr":"IPS"},
        "Leeds United"     : {"fill":"#fff","stroke":"#1D428A","abbr":"LEE"},
        "Leeds"            : {"fill":"#fff","stroke":"#1D428A","abbr":"LEE"},
        "Liverpool"        : {"fill":"#C8102E","stroke":"#fff","abbr":"LIV"},
        "Manchester City"  : {"fill":"#6CABDD","stroke":"#fff","abbr":"MCI"},
        "Man City"         : {"fill":"#6CABDD","stroke":"#fff","abbr":"MCI"},
        "Manchester United": {"fill":"#DA291C","stroke":"#000","abbr":"MUN"},
        "Man Utd"          : {"fill":"#DA291C","stroke":"#000","abbr":"MUN"},
        "Newcastle United" : {"fill":"#000","stroke":"#000","abbr":"NEW",
                               "stripes":[(19,11,"#fff")]},
        "Newcastle"        : {"fill":"#000","stroke":"#000","abbr":"NEW",
                               "stripes":[(19,11,"#fff")]},
        "Nottingham Forest": {"fill":"#DD0000","stroke":"#fff","abbr":"NFO"},
        "Nott'm Forest"    : {"fill":"#DD0000","stroke":"#fff","abbr":"NFO"},
        "Sunderland"       : {"fill":"#EB172B","stroke":"#fff","abbr":"SUN",
                               "stripes":[(8,8,"#fff"),(24,8,"#fff")]},
        "Tottenham Hotspur": {"fill":"#fff","stroke":"#132257","abbr":"TOT"},
        "Spurs"            : {"fill":"#fff","stroke":"#132257","abbr":"TOT"},
        "West Ham United"  : {"fill":"#7A263A","stroke":"#1BB1E7","abbr":"WHU",
                               "sleeves":"#1BB1E7"},
        "West Ham"         : {"fill":"#7A263A","stroke":"#1BB1E7","abbr":"WHU",
                               "sleeves":"#1BB1E7"},
        "Wolverhampton Wanderers":{"fill":"#FDB913","stroke":"#231F20","abbr":"WOL"},
        "Wolves"           : {"fill":"#FDB913","stroke":"#231F20","abbr":"WOL"},
        "Coventry City"    : {"fill":"#66CCFF","stroke":"#003BA4","abbr":"COV",
                               "stripes":[(19,11,"#003BA4")]},
        "Hull City"        : {"fill":"#F5A12D","stroke":"#000","abbr":"HUL",
                               "stripes":[(19,11,"#000")]},
        # ── La Liga ─────────────────────────────────────────────────────────
        "Real Madrid"      : {"fill":"#fff","stroke":"#D4AF37","abbr":"RMA"},
        "Barcelona"        : {"fill":"#A50044","stroke":"#A50044","abbr":"BAR",
                               "stripes":[(8,6,"#004D98"),(20,6,"#004D98"),(32,6,"#004D98")]},
        "Atletico Madrid"  : {"fill":"#CB3524","stroke":"#CB3524","abbr":"ATM",
                               "stripes":[(14,6,"#fff"),(26,6,"#fff")]},
        "Sevilla"          : {"fill":"#fff","stroke":"#C00","abbr":"SEV"},
        "Real Betis"       : {"fill":"#007A2F","stroke":"#007A2F","abbr":"BET",
                               "stripes":[(14,6,"#fff"),(26,6,"#fff")]},
        "Athletic Club"    : {"fill":"#E40000","stroke":"#E40000","abbr":"ATH",
                               "stripes":[(8,7,"#fff"),(25,7,"#fff")]},
        "Real Sociedad"    : {"fill":"#fff","stroke":"#0064A8","abbr":"RSO",
                               "stripes":[(14,6,"#0064A8"),(26,6,"#0064A8")]},
        "Valencia"         : {"fill":"#fff","stroke":"#000","abbr":"VAL"},
        "Villarreal"       : {"fill":"#FFD700","stroke":"#004D98","abbr":"VIL"},
        "Celta Vigo"       : {"fill":"#6ECAD4","stroke":"#6ECAD4","abbr":"CEL",
                               "stripes":[(14,6,"#fff"),(26,6,"#fff")]},
        "Getafe"           : {"fill":"#1B4F9C","stroke":"#fff","abbr":"GET"},
        "Alaves"           : {"fill":"#1B4F9C","stroke":"#1B4F9C","abbr":"ALA",
                               "stripes":[(14,6,"#fff"),(26,6,"#fff")]},
        "Girona"           : {"fill":"#B22222","stroke":"#B22222","abbr":"GIR",
                               "stripes":[(19,11,"#fff")]},
        "Mallorca"         : {"fill":"#E40000","stroke":"#000","abbr":"MLL"},
        "Osasuna"          : {"fill":"#B22222","stroke":"#000","abbr":"OSA"},
        "Espanyol"         : {"fill":"#fff","stroke":"#005499","abbr":"ESP",
                               "stripes":[(0,20,"#005499")]},
        "Rayo Vallecano"   : {"fill":"#fff","stroke":"#E00","abbr":"RAY","sash":True},
        "Levante"          : {"fill":"#003B8B","stroke":"#003B8B","abbr":"LEV",
                               "stripes":[(19,21,"#C00")]},
        "Oviedo"           : {"fill":"#003B8B","stroke":"#fff","abbr":"OVI"},
        "Elche"            : {"fill":"#2E7D32","stroke":"#2E7D32","abbr":"ELC",
                               "stripes":[(19,11,"#fff")]},
        "Racing Santander" : {"fill":"#006400","stroke":"#fff","abbr":"RAC",
                               "stripes":[(14,6,"#fff"),(26,6,"#fff")]},
        "Deportivo La Coruna":{"fill":"#fff","stroke":"#003DA5","abbr":"DEP"},
    }

    def _luma(hex_col: str) -> int:
        """Approximate luminance 0-255 from hex colour."""
        try:
            h = hex_col.lstrip("#")
            if len(h) == 3: h = "".join(c*2 for c in h)
            r, g, b = int(h[0:2],16), int(h[2:4],16), int(h[4:6],16)
            return int(0.299*r + 0.587*g + 0.114*b)
        except Exception:
            return 128

    def _get_kit(team_name: str, fallback_color: str) -> dict:
        """Look up kit, falling back to solid colour + 3-letter abbr."""
        k = _KITS.get(team_name)
        if k:
            return k
        # Generate 3-letter abbr from team name
        words = team_name.split()
        if len(words) >= 2:
            abbr = (words[0][0] + words[1][0] + (words[2][0] if len(words) > 2 else words[1][-1])).upper()
        else:
            abbr = team_name[:3].upper()
        return {"fill": fallback_color, "stroke": "#fff", "abbr": abbr}

    def _jersey_svg(cx: float, cy: float, kit: dict, is_home: bool, clip_defs: list) -> str:
        """
        Draw a jersey shape centred at (cx, cy) in the 320×200 pitch viewBox.
        Jersey path drawn in a local 40×44 space, scaled to ~15×17 on pitch.
        clip_defs: list to append <clipPath> definitions into (for global <defs>)
        """
        S = 0.38
        tx = cx - 20 * S
        ty = cy - 22 * S

        fill   = kit["fill"]
        stroke = kit.get("stroke", "#fff")
        abbr   = kit.get("abbr", "?")
        stripes= kit.get("stripes", [])
        sash   = kit.get("sash", False)
        sleeves= kit.get("sleeves", None)

        jpath = "M14,2 L2,10 L8,14 L8,38 L32,38 L32,14 L38,10 L26,2 C24,5 20,7 20,7 C20,7 16,5 14,2Z"

        uid     = f"{int(cx*10)}_{int(cy*10)}"
        clip_id = f"jc_{uid}"

        # Register clip path for global defs
        clip_defs.append(f'<clipPath id="{clip_id}"><path d="{jpath}"/></clipPath>')

        out = f'<g transform="translate({tx:.2f},{ty:.2f}) scale({S})">'
        out += f'<path d="{jpath}" fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>'

        for sx, sw, sc in stripes:
            out += f'<rect x="{sx}" y="0" width="{sw}" height="44" fill="{sc}" clip-path="url(#{clip_id})"/>'

        if sleeves:
            out += f'<rect x="0" y="14" width="9" height="11" fill="{sleeves}" clip-path="url(#{clip_id})"/>'
            out += f'<rect x="31" y="14" width="9" height="11" fill="{sleeves}" clip-path="url(#{clip_id})"/>'

        if sash:
            out += f'<polygon points="8,18 32,8 32,22 8,32" fill="#E00" clip-path="url(#{clip_id})"/>'

        luma = _luma(fill)
        txt_col     = "#fff" if luma < 160 else "#222"
        circle_fill = "rgba(0,0,0,0.25)" if luma > 120 else "rgba(255,255,255,0.20)"
        out += f'<circle cx="20" cy="26" r="9" fill="{circle_fill}"/>'
        out += (f'<text x="20" y="29.5" text-anchor="middle" font-size="7.5"'
                f' font-weight="700" fill="{txt_col}" font-family="Inter,sans-serif"'
                f'>{abbr}</text>')
        out += '</g>'
        return out

    # Collect jersey SVG fragments and clip defs separately
    def parse_formation(fmt_str):
        if not fmt_str or fmt_str == "0-0": return [1, 4, 3, 3]
        return [1] + [int(x) for x in fmt_str.split("-")]

    h_lines = parse_formation(home_formation)
    a_lines = parse_formation(away_formation)

    jersey_clip_defs: list[str] = []
    jersey_svgs: list[str] = []
    pitch_people: list[tuple] = []

    h_kit = _get_kit(home_team, home_color)
    a_kit = _get_kit(away_team, away_color)

    # Home team
    if h_lines and home_players:
        x_steps = len(h_lines)
        p_idx = 0
        for col_idx, num_players in enumerate(h_lines):
            x = 24 + (116 / max(1, x_steps - 1)) * col_idx
            for row_idx in range(num_players):
                y = 14 + (172 / (num_players + 1)) * (row_idx + 1)
                name = home_players[p_idx] if p_idx < len(home_players) else f"H{p_idx+1}"
                player_href = (player_hrefs or {}).get(name) or (
                    f"/player?name={quote(name, safe='')}"
                    f"&team={quote(home_team, safe='')}"
                    f"&league={quote(league, safe='')}"
                )
                j = _jersey_svg(x, y, h_kit, True, jersey_clip_defs)
                pitch_people.append((j, x, y, name, player_href))
                p_idx += 1

    # Away team
    if a_lines and away_players:
        x_steps = len(a_lines)
        p_idx = 0
        for col_idx, num_players in enumerate(a_lines):
            x = 296 - (116 / max(1, x_steps - 1)) * col_idx
            for row_idx in range(num_players):
                y = 14 + (172 / (num_players + 1)) * (row_idx + 1)
                name = away_players[p_idx] if p_idx < len(away_players) else f"A{p_idx+1}"
                player_href = (player_hrefs or {}).get(name) or (
                    f"/player?name={quote(name, safe='')}"
                    f"&team={quote(away_team, safe='')}"
                    f"&league={quote(league, safe='')}"
                )
                j = _jersey_svg(x, y, a_kit, False, jersey_clip_defs)
                pitch_people.append((j, x, y, name, player_href))
                p_idx += 1

    # Inject jersey clip paths into <defs> then append player jerseys
    defs_inject = "".join(jersey_clip_defs)
    svg = svg.replace("</defs>", defs_inject + "</defs>", 1)
    jersey_svgs.extend(_place_pitch_labels(pitch_people))
    svg += "".join(jersey_svgs)
    if h_score is not None and a_score is not None:
        svg += (
            '<rect x="118" y="8" width="84" height="22"'
            ' fill="rgba(0,0,0,0.60)" rx="11"/>'
        )
        if home_crest_url:
            svg += (
                f'<image href="{home_crest_url}"'
                f' x="120" y="9" width="18" height="18"'
                f' preserveAspectRatio="xMidYMid meet" opacity="0.95"/>'
            )
        if away_crest_url:
            svg += (
                f'<image href="{away_crest_url}"'
                f' x="182" y="9" width="18" height="18"'
                f' preserveAspectRatio="xMidYMid meet" opacity="0.95"/>'
            )
        svg += (
            f'<text id="live-score" x="160" y="23" fill="white"'
            f' font-family="\'JetBrains Mono\',monospace"'
            f' font-size="11" font-weight="bold" text-anchor="middle"'
            f' style="text-shadow:0 1px 4px rgba(0,0,0,0.9)">'
            f'{h_score}  –  {a_score}</text>'
        )
        if status:
            badge = {"Finished": "FT", "Half Time": "HT"}.get(status, status)
            svg += (
                f'<text id="live-status-badge" x="160" y="31" fill="#94a3b8"'
                f' font-family="\'JetBrains Mono\',monospace"'
                f' font-size="4.5" text-anchor="middle">{badge}</text>'
            )

    svg += "</svg>"
    return svg


# Module-level kit lookup for use by player route and other modules
# Mirrors the _KITS dict defined inside generate_pitch_svg_horizontal
_KITS_PUBLIC: dict = {
    "Arsenal": {"fill":"#EF0107","stroke":"#fff","abbr":"ARS"},
    "Aston Villa": {"fill":"#670E36","stroke":"#94BEE5","abbr":"AVL"},
    "Brentford": {"fill":"#e00000","stroke":"#fff","abbr":"BRE"},
    "Brighton": {"fill":"#0057B8","stroke":"#fff","abbr":"BHA"},
    "Bournemouth": {"fill":"#DA291C","stroke":"#000","abbr":"BOU"},
    "Chelsea": {"fill":"#034694","stroke":"#fff","abbr":"CHE"},
    "Crystal Palace": {"fill":"#C4122E","stroke":"#1B458F","abbr":"CRY"},
    "Everton": {"fill":"#003399","stroke":"#fff","abbr":"EVE"},
    "Fulham": {"fill":"#fff","stroke":"#222","abbr":"FUL"},
    "Ipswich Town": {"fill":"#0044A0","stroke":"#fff","abbr":"IPS"},
    "Ipswich": {"fill":"#0044A0","stroke":"#fff","abbr":"IPS"},
    "Leeds United": {"fill":"#fff","stroke":"#1D428A","abbr":"LEE"},
    "Leeds": {"fill":"#fff","stroke":"#1D428A","abbr":"LEE"},
    "Liverpool": {"fill":"#C8102E","stroke":"#fff","abbr":"LIV"},
    "Manchester City": {"fill":"#6CABDD","stroke":"#fff","abbr":"MCI"},
    "Man City": {"fill":"#6CABDD","stroke":"#fff","abbr":"MCI"},
    "Manchester United": {"fill":"#DA291C","stroke":"#000","abbr":"MUN"},
    "Man Utd": {"fill":"#DA291C","stroke":"#000","abbr":"MUN"},
    "Newcastle United": {"fill":"#000","stroke":"#000","abbr":"NEW"},
    "Newcastle": {"fill":"#000","stroke":"#000","abbr":"NEW"},
    "Nottingham Forest": {"fill":"#DD0000","stroke":"#fff","abbr":"NFO"},
    "Nott'm Forest": {"fill":"#DD0000","stroke":"#fff","abbr":"NFO"},
    "Sunderland": {"fill":"#EB172B","stroke":"#fff","abbr":"SUN"},
    "Tottenham Hotspur": {"fill":"#fff","stroke":"#132257","abbr":"TOT"},
    "Spurs": {"fill":"#fff","stroke":"#132257","abbr":"TOT"},
    "West Ham United": {"fill":"#7A263A","stroke":"#1BB1E7","abbr":"WHU"},
    "West Ham": {"fill":"#7A263A","stroke":"#1BB1E7","abbr":"WHU"},
    "Wolverhampton Wanderers": {"fill":"#FDB913","stroke":"#231F20","abbr":"WOL"},
    "Wolves": {"fill":"#FDB913","stroke":"#231F20","abbr":"WOL"},
    "Coventry City": {"fill":"#66CCFF","stroke":"#003BA4","abbr":"COV"},
    "Hull City": {"fill":"#F5A12D","stroke":"#000","abbr":"HUL"},
    "Real Madrid": {"fill":"#fff","stroke":"#D4AF37","abbr":"RMA"},
    "Barcelona": {"fill":"#A50044","stroke":"#A50044","abbr":"BAR"},
    "Atletico Madrid": {"fill":"#CB3524","stroke":"#CB3524","abbr":"ATM"},
    "Club Atlético de Madrid": {"fill":"#CB3524","stroke":"#CB3524","abbr":"ATM"},
    "Sevilla": {"fill":"#fff","stroke":"#C00","abbr":"SEV"},
    "Sevilla FC": {"fill":"#fff","stroke":"#C00","abbr":"SEV"},
    "Real Betis": {"fill":"#007A2F","stroke":"#007A2F","abbr":"BET"},
    "Athletic Club": {"fill":"#E40000","stroke":"#E40000","abbr":"ATH"},
    "Real Sociedad": {"fill":"#fff","stroke":"#0064A8","abbr":"RSO"},
    "Valencia": {"fill":"#fff","stroke":"#000","abbr":"VAL"},
    "Villarreal": {"fill":"#FFD700","stroke":"#004D98","abbr":"VIL"},
    "Celta Vigo": {"fill":"#6ECAD4","stroke":"#6ECAD4","abbr":"CEL"},
    "Getafe": {"fill":"#1B4F9C","stroke":"#fff","abbr":"GET"},
    "Alaves": {"fill":"#1B4F9C","stroke":"#1B4F9C","abbr":"ALA"},
    "Girona": {"fill":"#B22222","stroke":"#B22222","abbr":"GIR"},
    "Mallorca": {"fill":"#E40000","stroke":"#000","abbr":"MLL"},
    "Osasuna": {"fill":"#B22222","stroke":"#000","abbr":"OSA"},
    "Espanyol": {"fill":"#fff","stroke":"#005499","abbr":"ESP"},
    "Rayo Vallecano": {"fill":"#fff","stroke":"#E00","abbr":"RAY"},
    "Levante": {"fill":"#003B8B","stroke":"#003B8B","abbr":"LEV"},
    "Oviedo": {"fill":"#003B8B","stroke":"#fff","abbr":"OVI"},
    "Elche": {"fill":"#2E7D32","stroke":"#2E7D32","abbr":"ELC"},
    "Racing Santander": {"fill":"#006400","stroke":"#fff","abbr":"RAC"},
    "Deportivo La Coruna": {"fill":"#fff","stroke":"#003DA5","abbr":"DEP"},
    "RC Deportivo La Coruña": {"fill":"#fff","stroke":"#003DA5","abbr":"DEP"},
}
