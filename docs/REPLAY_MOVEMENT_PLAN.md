# Court replay, movement v2: plan (and reuse for football)

Status: **direction approved (2026-12-05)**; the player logic is specified first in `docs/REPLAY_PLAYER_LOGIC.md`, then built.

## 1. Where we are

The "All ten (illustrative)" mode in `nba_replay_ten.py` and `static/nba_replay.js` places the nine players we don't know about with hand-written rules: attack spots by position, man defence, rebound crash, line-ups. The ball moves through carried steps (pickup, pass, dribble). After five rounds of fixes, measured on PHI @ ATL:

| Check | Now |
|---|---|
| Dribbling ball away from its player | 0 of ~360 samples |
| Shooter jumps on dunks and layups | at most 3 ft per 50 ms (was 31) |
| Player speeds | median 4.9 ft/s, 95th percentile 24.5, max 38 (a real sprint tops out near 30) |

What still looks wrong, and why rules alone won't fix it:

- **Spacing and timing are guesses.** Real offences move in patterns (cuts, screens, drift to the corners on drives); ours slide between fixed spots.
- **Motion is a tween, not a body.** Each marker glides from A to B on a timer. Real players accelerate, slow down, swerve round each other and react to the ball.
- **The time between plays isn't used.** Plays are about 2.5 game-seconds apart (median), up to 29. A real possession in that gap has phases (bring it up, set up, attack); ours mostly has one move.

## 2. What exists to learn from (researched 2026-12-05)

- **Real NBA tracking data, 2015–16.** SportVU recorded every player and the ball 25 times a second. About 600 to 630 games were published and are mirrored for research, several already merged with that season's play-by-play: [linouk23/NBA-Player-Movements](https://github.com/linouk23/NBA-Player-Movements) (via the [Hugging Face loader](https://huggingface.co/datasets/dcayton/nba_tracking_data_15_16)), [sealneaward/nba-movement-data](https://github.com/sealneaward/nba-movement-data), [rajshah4/BasketballData](https://github.com/rajshah4/BasketballData). It is the last public season of tracking data ([CMU overview](https://www.stat.cmu.edu/cmsac/conference/2020/assets/pdf/nba_tracking_data.pdf)).
- **Research on generating movement from that data.** Hierarchical models that imitate real players ([Zheng, Yue & Lucey, NeurIPS 2016](https://ar5iv.arxiv.org/html/1706.07138)), multi-player generation ([Zhan et al.](https://arxiv.org/abs/1803.07612v5)), and multi-outcome prediction ([Hauri et al.](https://arxiv.org/pdf/2008.07870v1.pdf)). These are heavy machine-learning models; we only need what they show: the patterns are learnable from this data.
- **Games.** NBA 2K's movement comes from motion capture driving a "Motion Engine" ([2K25 ProPLAY](https://developer.microsoft.com/en-us/games/articles/2024/09/closer-look-at-nba-2k25-proplay-system/), [2K21 movement](https://blog.playstation.com/?p=342188)). How it decides where players go isn't published, so we don't copy it. The standard game-AI tool for this is **steering**: each player has a target, a top speed and an acceleration limit, and avoids the others.
- **Football.** [StatsBomb open data](https://www.vrwiki.cs.brown.edu/scientific-data/statsbomb-open-data) has free event data (passes included) and **360 freeze frames** (where every visible player stood at each event) for some tournaments, such as [Euro 2020](https://blogarchive.statsbomb.com/news/statsbomb-announce-the-release-of-free-statsbomb-360-data-euro-2020-available-now/). That's the football equivalent of SportVU for learning shapes, though only for those tournaments.

## 3. The plan

### V1 — Learn real situations from SportVU (offline)

A script (`scripts/build_movement_library.py`), run once on our machine, reads the 2015–16 tracking data merged with its play-by-play:

- For each kind of play we animate (jump shot, three by zone, layup/dunk, putback, offensive/defensive rebound, steal, turnover, free throw, inbound after a basket, sideline and baseline inbounds, timeout, quarter start), it takes the real positions of all ten players and the ball **at the play** and over **the few seconds before it**.
- It puts them in one frame: the play's team attacking left, the actor at his spot, players labelled by role (G/F/C, and actor, passer, defender of the actor).
- It groups similar situations (by play type and the actor's court zone) into **templates**: typical positions and paths. That's a few hundred templates, a few hundred KB, shipped with the app. **The raw tracking data is never shipped or served.**

### V2 — Use the templates at replay time (`nba_replay_ten.py`)

For each play: take the real facts (type, spot, actor, passer, lineups), find the closest template, mirror and shift it so the actor sits exactly on ESPN's spot, and map template roles onto our ten players by position. The current rules become the fallback when no template fits.

The result: spacing, cuts, the shooter's run into his spot and defenders' close-outs come from how NBA players actually moved, not from our guesses.

### V3 — Possession phases between plays

Use the game-clock gap between two plays to choreograph the possession in phases, timed to that gap and scaled by the replay speed:
- restart (inbound or outlet);
- bring-up;
- set-up (the template's earlier seconds);
- the action;
- the play.

Short gaps (put-backs, fast breaks) skip phases; long ones (a 20-second half-court possession) show the set-up.

### V4 — Steering motion in the page (`static/nba_replay.js`)

Replace "glide from A to B on a timer" with a small per-frame simulation, as games do:
- each player has a target (from V2/V3), a top speed (about 25 ft/s) and an acceleration limit, so starts and stops look human;
- players keep apart (no stacked markers) and slow on arrival;
- defenders shade towards the ball.

The ball stays carried exactly as now (pickup / pass / dribble), since that part works.

### V5 — Checks

Automated, in the browser, on several games, extending the probes used this week:

| Check | Target |
|---|---|
| Player speed (95th / 99th percentile) | ≤ 25 / ≤ 30 ft/s |
| Ball never away from a carrier unless in flight | 0 samples |
| Teammates closer than 4 ft, outside screens and huddles | rare |
| Our scene against the real SportVU scene on held-out 2015–16 games | average position error reported, and better than today's rules |

The last check is the honest measure: does the illustration look like real basketball? Then the owner watches PHI @ ATL and one more game.

### Order

| Step | What | Size |
|---|---|---|
| V1 | Download a SportVU subset (start with ~100 games), build and inspect templates | largest |
| V2 | Templates in `nba_replay_ten.py`, rules as fallback, tests | medium |
| V4 | Steering motion in the page | medium |
| V3 | Possession phases | medium |
| V5 | Checks, tuning, owner review | small |

Build V4 before V3: the motion engine makes every later step look better.

## 4. Reusing it for football

Yes. The engine should be built to be shared, and this plan is the moment to do it: split `nba_replay.js` into a **sport-neutral core** and a **basketball adapter**.

| Shared core (both sports) | Per-sport adapter |
|---|---|
| Timeline, play/pause/scrub/speeds, clock, quarter/half buttons | The surface (court or pitch), its size and markings |
| Carried-ball logic (pickup, pass, dribble) | Event types and their animations (three, dunk / goal, corner, card) |
| Steering motion, speeds, spacing | Formations and templates (SportVU / StatsBomb) |
| Cards, sound and mute, intro and walk-off | Rules: restarts, possession, set pieces |
| The "what's real, what's ours" note | Data parser (ESPN NBA / ESPN soccer) |

**What football data allows (checked on a Premier League match, ESPN):**
- About 114 events a match, about 80 of them with pitch positions: fouls (34 in that game), corners, shots (on target, off target, blocked, woodwork), goals, offsides, free kicks.
- Plus cards, substitutions, kick-off, half-time and full time.
- **No passes and no possession.** That's one positioned event a minute, against one every few seconds in basketball.

So a football replay is honestly a **"key moments on the pitch"** replay: each foul, corner, shot and goal at its real spot, with the run-up between them illustrated from team shapes (learned from StatsBomb 360 frames). It can't be a continuous match, and the page would say so. Our football xG archive (145,000 shots with pitch coordinates) gives each shot's real spot already.

## 5. Decisions for the owner

- **M1 — The 2015–16 tracking data.** It was published for public use in 2015–16 and is widely mirrored for research. Its terms today aren't clearly stated. Recommended: use it **offline only**, to derive aggregate templates, never ship or show the raw data, and credit "movement patterns learned from 2015–16 NBA tracking data". Or, if you'd rather avoid any doubt, skip V1 and do V3–V5 on rules alone (less realistic).
- **M2 — Shared engine now?** Split into core and adapters as part of this work (recommended; it costs a little now and saves a rebuild for football), or keep NBA-only and split later.
- **M3 — Football scope, later:** the "key moments on the pitch" replay described above (recommended), or wait until a richer football data source is available.

## 6. Owner decisions (2026-12-05)

- **M1:** Use the 2015–16 tracking data **offline only**, to build templates. **Also** keep our own rulebook for common, known interactions, written from what the play-by-play says and basic coaching practice (`docs/REPLAY_PLAYER_LOGIC.md`).
- **M2:** Split into a shared core **later**, once the NBA version is set up and running.
- **M3:** Football waits for richer football data.
- **Next:** plan the players' logic in full before any code (owner: "first need to plan out our logic of the players for the replay before we begin to code it out").
