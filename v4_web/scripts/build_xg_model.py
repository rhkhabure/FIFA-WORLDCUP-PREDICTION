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
  3. league totals, restated by the owner on 2026-12-03: per league, our
     season total (non-penalty xG + penalties x the learned rate) is no
     further from the actual goals (final scores) than Understat's season
     xG is from its goals, on the same season. The original "within 5% of
     non-penalty goals" failed in 2025/26, a poor finishing season, where
     Understat itself was 5-15% above goals. Non-penalty totals are still
     printed and stored;
  4. external check: match-level xG correlates with cached Understat xG
     (r >= 0.75 on matches both sources have);
  5. input stability on the current season (after --test-season): per
     league with 1,000+ non-penalty shots, the mean xG per shot is within
     10% of the test season's. Added 2026-12-03 after v1 passed gates 1-4
     but doubled this season's xG: ESPN changed its coordinate format in
     2026/27 and v1 read the old one at the wrong scale. It tests the
     inputs, not finishing: a first version (xG within 15% of goals) also
     flagged the Premier League's real 9.2% conversion this season, so
     current-season xG v goals is printed and stored as information only.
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
MODEL_VERSION = "melios-xg-v2"  # v2: both ESPN coordinate formats in metres

sys.path.insert(0, str(REPO))
sys.path.insert(0, str(WEB))
from football_xg import FEATURES, matrix, predict, shot_features, shot_xg  # noqa: E402  (shared with the app)

def season_of(date_iso: str) -> int:
    when = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
    return when.year if when.month >= 7 else when.year - 1


def _match_goals(teams: dict) -> int | None:
    try:
        return int(float(teams["home"]["score"])) + int(float(teams["away"]["score"]))
    except (KeyError, TypeError, ValueError):
        return None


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
                              "match_goals": _match_goals(teams),
                              "date": data["date"], "side": names.get(shot.get("team")),
                              "home": (teams.get("home") or {}).get("name"),
                              "away": (teams.get("away") or {}).get("name")})
                rows.append(feats)
    return rows


# ── Logistic regression ────────────────────────────────────────────────────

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


def understat_season_totals(slug: str, season: int) -> tuple[float, int] | None:
    """(xG, goals) summed over Understat's finished matches, or None."""
    path = UNDERSTAT / f"league_{UNDERSTAT_LEAGUES[slug]}_season_{season}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    matches = [m for m in data.get("dates") or [] if m.get("isResult")]
    if not matches:
        return None
    return (sum(float(m["xG"]["h"]) + float(m["xG"]["a"]) for m in matches),
            sum(int(m["goals"]["h"]) + int(m["goals"]["a"]) for m in matches))


def season_totals(model: dict, rows: list[dict], season: int) -> dict:
    """Per league: our total xG (penalties at the learned rate), actual
    goals from final scores, and Understat's xG and goals for the season."""
    out = {}
    for league in sorted({r["league"] for r in rows if r["season"] == season}):
        subset = [r for r in rows if r["league"] == league and r["season"] == season]
        open_play = [r for r in subset if not r["penalty"]]
        xg = float(predict(model, open_play).sum()) + model["penalty_rate"] * sum(r["penalty"] for r in subset)
        goals = sum(g for g in {r["event"]: r["match_goals"] for r in subset}.values() if g is not None)
        ours_gap = (xg - goals) / max(goals, 1)
        us = understat_season_totals(league, season)
        us_gap = (us[0] - us[1]) / max(us[1], 1) if us else None
        out[league] = {"xg": xg, "goals": goals, "gap": ours_gap,
                       "understat_xg": us[0] if us else None, "understat_goals": us[1] if us else None,
                       "understat_gap": us_gap,
                       "passes": us_gap is not None and abs(ours_gap) <= abs(us_gap)}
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
    totals = season_totals(model, rows, args.test_season)
    current = {}
    for league in sorted({r["league"] for r in open_play if r["season"] > args.test_season}):
        subset = [r for r in open_play if r["league"] == league and r["season"] > args.test_season]
        held = [r for r in test if r["league"] == league]
        x, g = float(predict(model, subset).sum()), float(sum(r["goal"] for r in subset))
        per_shot, held_per_shot = x / len(subset), float(predict(model, held).mean()) if held else None
        shift = (per_shot / held_per_shot - 1) if held_per_shot else None
        current[league] = {"shots": len(subset), "xg": x, "goals": g, "xg_per_shot": per_shot,
                           "test_xg_per_shot": held_per_shot, "shift": shift,
                           "passes": len(subset) < 1000 or (shift is not None and abs(shift) <= 0.10)}

    gates = {
        "beats_constant_rate": ll < ll_base,
        "calibrated_deciles": all(abs(p - o) <= 0.05 for p, o, n in calib if n >= 100),
        "league_totals_no_further_than_understat": bool(totals) and all(t["passes"] for t in totals.values()),
        "understat_r_at_least_0_75": external.get("r") is not None and external["r"] >= 0.75,
        "current_season_inputs_stable": all(c["passes"] for c in current.values()),
    }
    passed = all(gates.values())
    print(f"log loss {ll:.4f} vs constant {ll_base:.4f}; Brier {brier:.4f}; penalty rate {model['penalty_rate']:.3f}")
    print("calibration (forecast -> observed, n):", [(round(p, 3), round(o, 3), n) for p, o, n in calib])
    print("league totals xG / goals:", {k: (round(x, 1), int(g)) for k, (x, g) in league_totals.items()})
    print("season totals (ours incl. penalties vs final scores; Understat xG vs its goals):")
    for league, t in totals.items():
        us = f"{100 * t['understat_gap']:+.1f}%" if t["understat_gap"] is not None else "missing"
        print(f"  {league}: ours {t['xg']:.0f} vs {t['goals']} goals ({100 * t['gap']:+.1f}%), "
              f"Understat {us} -> {'pass' if t['passes'] else 'FAIL'}")
    print("Understat check:", external)
    print("current season (shots, xG per shot v test season, non-penalty xG v goals):")
    for k, c in current.items():
        print(f"  {k}: {c['shots']} shots, {c['xg_per_shot']:.3f} v {c['test_xg_per_shot']:.3f} "
              f"({100 * c['shift']:+.1f}%) -> {'pass' if c['passes'] else 'FAIL'}; "
              f"xG {c['xg']:.0f} v {int(c['goals'])} goals (information)")
    print("gates:", gates, "PASSED" if passed else "FAILED")
    print("largest coefficients:", sorted(model["coef"].items(), key=lambda kv: -abs(kv[1]))[:8])

    if passed or args.force:
        MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        MODEL_PATH.write_text(json.dumps({
            "version": MODEL_VERSION, "built_at": datetime.now().isoformat(timespec="seconds"),
            "test_season": args.test_season, "features": FEATURES, **model,
            "metrics": {"log_loss": ll, "log_loss_constant": ll_base, "brier": brier,
                        "calibration": calib, "league_totals_non_penalty": league_totals,
                        "season_totals": totals, "current_season": current, "understat": external,
                        "train_shots": len(train), "test_shots": len(test)},
            "gates": gates, "passed": passed,
        }, indent=1), encoding="utf-8")
        print(f"wrote {MODEL_PATH} (passed={passed})")
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
