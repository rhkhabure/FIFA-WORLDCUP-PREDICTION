"""Find and (with approval) reclassify football rows logged under the wrong
competition, e.g. Copa del Rey ties logged as La Liga from the BBS feed.

Read-only by default: it writes a manifest of proposals. A proposal is a row
whose two clubs are not both in ESPN's current team list for the logged
league (espn_lineups.is_league_fixture). Applying needs --apply and the
reviewed manifest. Every row must still match the values captured in the
manifest, only the league field changes (to --new-league), and an audit row
(before/after) is written in the same transaction.

The reclassified row stays in the database and in "all leagues" history. It
leaves that league's accuracy, its tab and its rating updates, because the
model that produced it (the league's priors) did not apply to a cup tie.

    python v4_web/scripts/reclassify_fixture_competition.py --league laliga \\
        --new-league copadelrey --season 2026 --manifest-out <path>
    python v4_web/scripts/reclassify_fixture_competition.py --manifest <path> --apply
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

from db_paths import football_db_path  # noqa: E402

FIELDS = ("league", "home_team", "away_team", "kickoff_utc", "actual_result")


def propose(db: Path, league: str, new_league: str, season: int | None, teams: list[str]) -> dict:
    import espn_lineups

    query = f"SELECT match_id, {', '.join(FIELDS)} FROM predictions WHERE league=?"
    params: list = [league]
    if season is not None:
        query += " AND season=?"
        params.append(season)
    with closing(sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)) as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(query, params).fetchall()
    proposals = []
    for r in rows:
        if espn_lineups.is_league_fixture(r["home_team"], r["away_team"], league, teams) is False:
            unmatched = [side for side in (r["home_team"], r["away_team"])
                         if max(espn_lineups.team_score(side, t) for t in teams)
                         < espn_lineups.MIN_NAME_SCORE]
            proposals.append({
                "match_id": r["match_id"],
                "current": {f: r[f] for f in FIELDS},
                "proposed": {"league": new_league},
                "reason": f"not in ESPN's current {league} team list: {', '.join(unmatched)}",
            })
    return {
        "read_only": True, "approval_required": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": str(db), "league": league, "season": season,
        "rows_checked": len(rows),
        "evidence": {"source": "ESPN /teams (espn_lineups.league_teams)", "teams": teams,
                     "note": "BBS labels every match 'La Liga' and has no competition field"},
        "proposals": proposals,
    }


def apply(db: Path, manifest: dict, now: datetime | None = None) -> dict:
    if not manifest.get("read_only") or not manifest.get("approval_required"):
        raise ValueError("Not an approval-required reclassification manifest")
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    audit_id = stamp
    with closing(sqlite3.connect(db)) as c:
        c.row_factory = sqlite3.Row
        try:
            c.execute("""CREATE TABLE IF NOT EXISTS data_correction_audit (
                audit_id TEXT NOT NULL, table_name TEXT NOT NULL, record_id TEXT NOT NULL,
                before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT NOT NULL,
                applied_at TEXT NOT NULL)""")
            changed = 0
            for prop in manifest["proposals"]:
                row = c.execute(f"SELECT {', '.join(FIELDS)} FROM predictions WHERE match_id=?",
                                (prop["match_id"],)).fetchone()
                if row is None or {f: row[f] for f in FIELDS} != prop["current"]:
                    raise ValueError(f"Row {prop['match_id']} no longer matches the manifest")
                c.execute("UPDATE predictions SET league=? WHERE match_id=?",
                          (prop["proposed"]["league"], prop["match_id"]))
                c.execute("INSERT INTO data_correction_audit VALUES (?, 'predictions', ?, ?, ?, ?, ?)",
                          (audit_id, prop["match_id"], json.dumps({"league": prop["current"]["league"]}),
                           json.dumps(prop["proposed"]), prop["reason"], stamp))
                changed += 1
            c.commit()
        except Exception:
            c.rollback()
            raise
    return {"applied": changed, "audit_id": audit_id}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=Path(football_db_path()))
    ap.add_argument("--league", default="laliga")
    ap.add_argument("--new-league", default="copadelrey")
    ap.add_argument("--season", type=int)
    ap.add_argument("--manifest-out", type=Path)
    ap.add_argument("--manifest", type=Path, help="reviewed manifest to apply")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    if args.manifest:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        if not args.apply:
            print(f"Dry run: {len(manifest['proposals'])} proposal(s); add --apply to write.")
            return 0
        print(json.dumps(apply(args.db, manifest)))
        return 0
    import espn_lineups
    teams = espn_lineups.league_teams(args.league)
    if not teams:
        raise SystemExit(f"ESPN team list for {args.league} is unavailable; nothing proposed")
    manifest = propose(args.db, args.league, args.new_league, args.season, teams)
    text = json.dumps(manifest, indent=2)
    if args.manifest_out:
        args.manifest_out.parent.mkdir(parents=True, exist_ok=True)
        args.manifest_out.write_text(text, encoding="utf-8")
    print(f"{manifest['rows_checked']} rows checked, {len(manifest['proposals'])} proposal(s)")
    for p in manifest["proposals"]:
        print(f"  {p['match_id']}: {p['current']['home_team']} v {p['current']['away_team']} "
              f"({p['current']['kickoff_utc'][:10]}) — {p['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
