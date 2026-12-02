"""Build nba/model/feature_elo_base_v4.json: the training-rule Elo replay's end
state after 2025-26 (plan P6.5 promotion).

The same replay produced the live network v4's training Elo inputs
(rebuild_nba_training_features.replay_elo with K 20, no home advantage in the
update, carry 0.67, no margin of victory). The serving module
nba_feature_elo.replay must reproduce it exactly; this script checks that on
the full 1996-97..2025-26 history before writing.

Run with the app Python:
    python v4_web/scripts/build_nba_feature_elo_base.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

import nba_feature_elo  # noqa: E402
from rebuild_nba_training_features import STATS_DB, load_results, replay_elo  # noqa: E402

LAST_SEASON_START_YEAR = 2025


def main() -> int:
    games = load_results()
    games = games[games["start_year"] <= LAST_SEASON_START_YEAR].reset_index(drop=True)
    _, _, final = replay_elo(games, k=20, hca=0, carry=0.67, mov=False)
    serving = nba_feature_elo.replay({}, "", [
        {"game_id": g.game_id, "home_team_id": g.team_id_home, "away_team_id": g.team_id_away,
         "home_score": g.pts_home, "away_score": g.pts_away}
        for g in games.itertuples(index=False)])
    worst = max(abs(serving[str(t)] - r) for t, r in final.items())
    if worst > 1e-9 or len(serving) != len(final):
        raise SystemExit(f"Serving replay differs from training replay (max {worst})")
    current = {str(t): r for t, r in final.items()
               if t in set(games[games.start_year == LAST_SEASON_START_YEAR].team_id_home)}
    digest = hashlib.sha256()
    with STATS_DB.open("rb") as fh:
        for chunk in iter(lambda: fh.read(8 << 20), b""):
            digest.update(chunk)
    out = {
        "season": "2025-26",
        "rule": {**nba_feature_elo.RULE, "mov": False},
        "ratings": dict(sorted(current.items())),
        "games_replayed": int(len(games)),
        "first_game_date": str(games.game_date.iloc[0])[:10],
        "last_game_date": str(games.game_date.iloc[-1])[:10],
        "source": "kaggle chevronronson/nba-stats-dataset v57 (games_index 002/004/005)",
        "nba_stats_sqlite_sha256": digest.hexdigest(),
        "serving_replay_max_abs_diff": worst,
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    nba_feature_elo.BASE_PATH.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"{len(current)} teams, {len(games):,} games replayed, "
          f"serving parity {worst:.1e} -> {nba_feature_elo.BASE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
