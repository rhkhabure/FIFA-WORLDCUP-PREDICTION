"""Player page plan F4: our own expected-goals (xG) model from ESPN shots.

Every shot in the trimmed ESPN summaries (scripts/collect_espn_summaries.py)
becomes one row. ESPN's commentary is Opta-style, so the text gives the body
part, the zone ("from the centre of the box"), the assist type ("with a
cross") and set pieces; most shots also carry pitch coordinates.

Model: logistic regression (L2), goal or not, for open-play and set-piece
shots. Penalties get a fixed rate learned from the data. Own goals are not
shots and are excluded.

Fit on seasons before --test-season, evaluated on --test-season. Fail-closed
gates (plan section 6a), all on the held-out season:
  1. log loss beats a constant-rate baseline;
  2. calibration: no decile off by more than 0.05 when it holds 100+ shots;
  3. league totals: xG within 5% of goals (non-penalty) per league;
  4. external check: match-level xG correlates with cached Understat xG
     (r >= 0.75 on matches both sources have).
The model file is written only when every gate passes (or with --force for
inspection, marked as not passed):

  v4_web/football/xg_model.json   coefficients, features, metrics, gates

Run from v4_web:  python scripts/build_xg_model.py
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

WEB = Path(__file__).resolve().parents[1]
REPO = WEB.parent
DATA = REPO / "data" / "espn_summaries"
MODEL_PATH = WEB / "football" / "xg_model.json"
UNDERSTAT = Path.home() / "soccerdata" / "data" / "Understat"
UNDERSTAT_LEAGUES = {"eng.1": 1, "esp.1": 2, "ger.1": 3, "ita.1": 4, "fra.1": 5}
MODEL_VERSION = "melios-xg-v1"

ZONES = (  # (feature, phrase) checked in order; first match wins
    ("very_close", "from very close range"),
    ("six_yard", "six yard box"),
    ("difficult_angle", "difficult angle"),
    ("long_range", "long range"),
    ("very_long", "more than 35 yards"),
    ("very_long", "more than 40 yards"),
    ("centre_box", "from the centre of the box"),
    ("side_box", "side of the box"),
    ("outside_box", "from outside the box"),
)
ASSISTS = (("cross", "with a cross"), ("through_ball", "through ball"), ("headed_pass", "headed pass"),
           ("corner", "following a corner"), ("fast_break", "fast break"),
           ("set_piece", "following a set piece situation"))
FEATURES = ("very_close", "six_yard", "difficult_angle", "long_range", "very_long", "centre_box", "side_box",
            "outside_box", "header", "free_kick", "cross", "through_ball", "headed_pass", "corner",
            "fast_break", "set_piece", "assisted", "log_dist", "angle", "coords_missing")


def season_of(date_iso: str) -> int:
    when = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
    return when.year if when.month >= 7 else when.year - 1


def geometry(x, y):
    """Distance (m) and goal-mouth angle (rad) from ESPN coordinates.

    ESPN uses 0-1 in older matches and 0-100 in newer ones, and attacks
    towards x=0 or x=1 depending on the source; shots come from the
    attacking third, so the nearer end is the goal being attacked."""
    if x is None or y is None:
        return None
    x, y = float(x), float(y)
    if x > 1.5 or y > 1.5:
        x, y = x / 100, y / 100
    dx = min(x, 1 - x) * 105.0
    dy = (y - 0.5) * 68.0
    dist = math.hypot(dx, dy)
    angle = math.atan2(7.32 * dx, dx * dx + dy * dy - 3.66 ** 2)
    if angle < 0:
        angle += math.pi
    return max(dist, 0.5), angle


def shot_features(shot: dict) -> dict | None:
    """Feature dict for one non-penalty shot, or None for own goals and
    non-shots. Adds "penalty" and "goal" keys."""
    kind = shot.get("type") or ""
    if "own-goal" in kind or kind.startswith("var") or not kind:
        return None
    text = (shot.get("text") or "").lower()
    goal = kind.startswith("goal") or kind == "penalty---scored"
    penalty = kind.startswith("penalty") or "penalty" in text and "from the penalty spot" in text
    row = {f: 0.0 for f in FEATURES}
    for feature, phrase in ZONES:
        if phrase in text:
            row[feature] = 1.0
            break
    row["header"] = float("header" in text and "headed pass" not in text.split("header")[0][-30:])
    row["free_kick"] = float("direct free kick" in text or kind == "goal---free-kick")
    for feature, phrase in ASSISTS:
        if phrase in text:
            row[feature] = 1.0
    row["assisted"] = float("assisted by" in text)
    geo = geometry(shot.get("x"), shot.get("y"))
    if geo:
        row["log_dist"], row["angle"] = math.log(geo[0]), geo[1]
    else:
        row["coords_missing"] = 1.0
    row["penalty"] = float(penalty)
    row["goal"] = float(goal)
    return row


def load_shots() -> list[dict]:
    rows = []
    for slug_dir in sorted(DATA.iterdir()) if DATA.exists() else []:
        if not slug_dir.is_dir():
            continue
        for path in slug_dir.glob("*.json.gz"):
            try:
                data = json.load(gzip.open(path, "rt", encoding="utf-8"))
            except (OSError, ValueError):
                continue
            season = season_of(data["date"])
            teams = data.get("teams") or {}
            names = {(teams.get(side) or {}).get("name"): side for side in ("home", "away")}
            for shot in data.get("shots") or []:
                feats = shot_features(shot)
                if feats is None:
                    continue
                feats.update({"league": slug_dir.name, "season": season, "event": data["event_id"],
                              "date": data["date"], "side": names.get(shot.get("team")),
                              "home": (teams.get("home") or {}).get("name"),
                              "away": (teams.get("away") or {}).get("name")})
                rows.append(feats)
    return rows


# ── Logistic regression ────────────────────────────────────────────────────

def matrix(rows):
    return np.array([[r[f] for f in FEATURES] for r in rows]), np.array([r["goal"] for r in rows])


def fit(rows, l2=0.5):
    X, y = matrix(rows)
    means = X.mean(axis=0)
    means[FEATURES.index("log_dist")] = X[X[:, FEATURES.index("coords_missing")] == 0, FEATURES.index("log_dist")].mean()
    Xc = X - means

    def loss(w):
        z = w[0] + Xc @ w[1:]
        p = 1 / (1 + np.exp(-z))
        eps = 1e-9
        ll = -np.sum(y * np.log(p + eps) + (1 - y) * np.log(1 - p + eps))
        return ll + l2 * np.sum(w[1:] ** 2)

    def grad(w):
        z = w[0] + Xc @ w[1:]
        p = 1 / (1 + np.exp(-z))
        g0 = np.sum(p - y)
        g = Xc.T @ (p - y) + 2 * l2 * w[1:]
        return np.concatenate([[g0], g])

    result = minimize(loss, np.zeros(len(FEATURES) + 1), jac=grad, method="L-BFGS-B")
    return {"intercept": float(result.x[0]), "coef": dict(zip(FEATURES, map(float, result.x[1:]))),
            "means": dict(zip(FEATURES, map(float, means)))}


def predict(model, rows):
    X, _ = matrix(rows)
    means = np.array([model["means"][f] for f in FEATURES])
    coef = np.array([model["coef"][f] for f in FEATURES])
    z = model["intercept"] + (X - means) @ coef
    return 1 / (1 + np.exp(-z))


def shot_xg(model: dict, row: dict) -> float:
    if row.get("penalty"):
        return model["penalty_rate"]
    return float(predict(model, [row])[0])


# ── Checks ─────────────────────────────────────────────────────────────────

def log_loss(p, y):
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def calibration(p, y, bins=10):
    order = np.argsort(p)
    out = []
    for chunk in np.array_split(order, bins):
        out.append((float(p[chunk].mean()), float(y[chunk].mean()), int(len(chunk))))
    return out


def _canon(name: str) -> str:
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", text)


def understat_match_xg(slug: str, season: int) -> dict:
    """{(date, home_key, away_key): (home_xg, away_xg)} from the cached files."""
    path = UNDERSTAT / f"league_{UNDERSTAT_LEAGUES[slug]}_season_{season}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for m in data.get("dates") or []:
        if not m.get("isResult"):
            continue
        out[(m["datetime"][:10], _canon(m["h"]["title"]), _canon(m["a"]["title"]))] = (
            float(m["xG"]["h"]), float(m["xG"]["a"]))
    return out


def team_key_match(a: str, b: str) -> bool:
    a, b = _canon(a), _canon(b)
    return bool(a and b) and (a in b or b in a or a[:6] == b[:6])


def external_check(model, rows, seasons) -> dict:
    """Correlate our per-match team xG with Understat's on shared matches."""
    ours = defaultdict(lambda: [0.0, 0.0])
    meta = {}
    for r in rows:
        if r["season"] not in seasons or r["side"] not in ("home", "away"):
            continue
        ours[r["event"]][0 if r["side"] == "home" else 1] += shot_xg(model, r)
        meta[r["event"]] = (r["league"], r["season"], r["date"][:10], r["home"], r["away"])
    pairs = []
    cache = {}
    for event, (league, season, date, home, away) in meta.items():
        key = (league, season)
        if key not in cache:
            cache[key] = understat_match_xg(league, season)
        for (udate, uh, ua), xg in cache[key].items():
            if udate == date and team_key_match(home, uh) and team_key_match(away, ua):
                pairs.append((ours[event][0], xg[0]))
                pairs.append((ours[event][1], xg[1]))
                break
    if len(pairs) < 50:
        return {"pairs": len(pairs), "r": None}
    a = np.array(pairs)
    return {"pairs": len(pairs), "r": float(np.corrcoef(a[:, 0], a[:, 1])[0, 1]),
            "ours_mean": float(a[:, 0].mean()), "understat_mean": float(a[:, 1].mean())}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--test-season", type=int, default=2025)
    parser.add_argument("--force", action="store_true", help="write the model even if a gate fails")
    args = parser.parse_args()

    rows = load_shots()
    open_play = [r for r in rows if not r["penalty"]]
    train = [r for r in open_play if r["season"] < args.test_season]
    test = [r for r in open_play if r["season"] == args.test_season]
    pens = [r for r in rows if r["penalty"] and r["season"] < args.test_season]
    print(f"shots: {len(rows)} (non-penalty train {len(train)}, test {len(test)}, penalties {len(pens)})")
    if len(train) < 2000 or len(test) < 1000:
        print("not enough shots yet; collect more first")
        return 1

    model = fit(train)
    model["penalty_rate"] = float(np.mean([r["goal"] for r in pens])) if pens else 0.76
    p_test = predict(model, test)
    y_test = np.array([r["goal"] for r in test])
    base_rate = float(np.mean([r["goal"] for r in train]))
    ll, ll_base = log_loss(p_test, y_test), log_loss(np.full_like(p_test, base_rate), y_test)
    brier = float(np.mean((p_test - y_test) ** 2))
    calib = calibration(p_test, y_test)
    league_totals = {}
    for league in sorted({r["league"] for r in test}):
        idx = [i for i, r in enumerate(test) if r["league"] == league]
        league_totals[league] = (float(p_test[idx].sum()), float(y_test[idx].sum()))
    external = external_check(model, rows, {args.test_season, args.test_season - 1})

    gates = {
        "beats_constant_rate": ll < ll_base,
        "calibrated_deciles": all(abs(p - o) <= 0.05 for p, o, n in calib if n >= 100),
        "league_totals_within_5pct": all(abs(x - g) / max(g, 1) <= 0.05 for x, g in league_totals.values()),
        "understat_r_at_least_0_75": external.get("r") is not None and external["r"] >= 0.75,
    }
    passed = all(gates.values())
    print(f"log loss {ll:.4f} vs constant {ll_base:.4f}; Brier {brier:.4f}; penalty rate {model['penalty_rate']:.3f}")
    print("calibration (forecast -> observed, n):", [(round(p, 3), round(o, 3), n) for p, o, n in calib])
    print("league totals xG / goals:", {k: (round(x, 1), int(g)) for k, (x, g) in league_totals.items()})
    print("Understat check:", external)
    print("gates:", gates, "PASSED" if passed else "FAILED")
    print("largest coefficients:", sorted(model["coef"].items(), key=lambda kv: -abs(kv[1]))[:8])

    if passed or args.force:
        MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        MODEL_PATH.write_text(json.dumps({
            "version": MODEL_VERSION, "built_at": datetime.now().isoformat(timespec="seconds"),
            "test_season": args.test_season, "features": FEATURES, **model,
            "metrics": {"log_loss": ll, "log_loss_constant": ll_base, "brier": brier,
                        "calibration": calib, "league_totals": league_totals, "understat": external,
                        "train_shots": len(train), "test_shots": len(test)},
            "gates": gates, "passed": passed,
        }, indent=1), encoding="utf-8")
        print(f"wrote {MODEL_PATH} (passed={passed})")
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
