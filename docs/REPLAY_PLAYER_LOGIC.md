# Court replay: player and ball logic (the rulebook)

Status: **approved by the owner (2026-12-05)** with the additions in section 14. Building L1–L5 and L7 first; the referee and the SportVU templates (L6) come after the player movement is right.

This is the logic the "All ten" replay will follow: what every player and the ball do between and during the plays ESPN reports. It is built from two things:
- **what the play-by-play says** (the facts we must respect);
- **basic basketball practice** (spacing, transition, boxing out), backed by templates learned offline from the 2015–16 NBA tracking data (`REPLAY_MOVEMENT_PLAN.md`).

Worked examples come from SAS @ DAL (4 December) and PHI @ ATL.

---

## 1. The ground rules, in priority order

When rules disagree, the higher one wins:

1. **The facts.** Who did what, where ESPN puts it, when (game clock), the score and the ten on the floor are never changed.
2. **The ball is always somewhere real.** It is in a player's hands, in flight (pass or shot), loose on the floor (after a miss, block or deflection), or dead (out of bounds, through the net, with the referee). It never slides on its own.
3. **Time.** Everything between two plays has to fit in the real game-clock gap between them, plus the stoppage if the clock stopped. If something can't fit, the plan changes (a fast break instead of a set play); nobody teleports.
4. **Bodies.** Players have a top speed and need time to speed up, slow down and turn. They don't stand on top of each other.
5. **Basketball sense.** Spacing, lanes, boxing out, sprinting back: what a coach would expect.
6. **Templates.** Where a real 2015–16 situation matches, its positions and paths shape the details.

---

## 2. What we know about each play (inputs)

| Fact | From | Example |
|---|---|---|
| Play type and its wording | ESPN | "driving layup", "pullup jump shot", "alley oop dunk", "bad pass turnover (X steals)" |
| Actor, assister, stealer, blocker, fouler | ESPN | Harper, assisted by Castle |
| Spot | ESPN (shots, fouls, turnovers; rebounds are copies of the shot's spot, so not used) | Harper's shot 1 ft from the rim |
| Game clock and gap since the last play | ESPN | 9:24 → 9:19: **5 seconds** |
| Whether the clock stopped in between | Play type (made basket in the last 2 minutes of a quarter, fouls, timeouts, violations, out of bounds) | — |
| The ten on the floor, their positions (G/F/C) | Lineups we already track | — |
| Score, quarter, time left | ESPN | — |

---

## 3. Possessions, not single plays

The engine plans **a whole possession at once**, from the moment a team gets the ball to the play that ends it. It looks ahead to the next play before animating, so players can start moving early. This is how Harper can already be running when Castle grabs the rebound.

### 3.1 How a possession starts

| Start | Comes from | What happens |
|---|---|---|
| **Live ball** | Defensive rebound, steal, blocked shot recovered | Can run: outlet or push straight away |
| **Made basket** | Made field goal, last free throw made | Inbound from the baseline (the inbounder walks to the ball under the net, picks it up, steps out, passes in) |
| **Dead ball, sideline/baseline** | Out of bounds, non-shooting foul (no bonus), violation, timeout | Inbound from the nearest sideline or baseline spot; the ball waits there with the inbounder |
| **Free throws** | Shooting foul, bonus | Free-throw line-up, then live ball (miss) or inbound (made last) |
| **Jump ball / quarter start** | Tip-off, held ball, start of quarters 2–4 | Centre-circle line-up, or a half-court sideline inbound |

### 3.2 What kind of possession it is (from the time available)

Let **T** = game seconds from the possession start to the play that ends it.

| T | Type | Shape |
|---|---|---|
| ≤ 4 s after a live ball | **Breakaway** | One or two attackers ahead of everyone; defenders chasing |
| ≤ 7 s after a live ball | **Fast break** | Three lanes: ball in the middle, wings wide, rim runner ahead; defence back-pedalling |
| 7–12 s | **Early offence** | Trailer arrives, quick action, defence not fully set |
| > 12 s (or any made-basket or dead-ball start) | **Half-court set** | Inbound or bring-up at walking or jogging pace, set-up, action |
| ~24 s used with a shot-clock violation | **Stalled possession** | Long set-up, ball swinging, late heave or violation |

**Check, SAS @ DAL:** Castle's defensive rebound at 9:24, Harper's basket at the rim at 9:19, so T = 5 s after a live ball: a **breakaway**. Castle rebounds near DAL's rim (about 83 ft from the other basket). Harper leaks out the moment the rebound is secured, and Castle throws the long pass ahead. Harper catches in stride and finishes at the rim, with DAL players trailing. Today's engine sends Harper to a half-court spot instead. That is the bug this rulebook removes.

---

## 4. The ball

### 4.1 States

| State | Looks like | Moves on |
|---|---|---|
| **Held** | Bouncing at the carrier's side (dribbling) or held still (catching, holding, inbounding) | Pass, shot, turnover, foul, dead ball |
| **In flight: pass** | Short arc; a lob is higher and slower | The receiver catches it at the end |
| **In flight: shot** | High arc to the rim; length and height by distance | Make (dead, through the net), miss (loose), block (loose) |
| **Loose** | Rolling or bouncing on the floor | The nearest player who reaches it first (the rebounder ESPN names) |
| **Dead** | Through the net, out of bounds, with the referee | Inbound or free throw |

### 4.2 Misses and rebounds

1. **The shot misses.** The ball hits the rim and bounces away. Bounce length by shot distance: about 6–10 ft off a layup or close shot, 10–18 ft off a three. Long shots give long rebounds. Direction: mostly opposite the shooter's side, some straight back. ESPN doesn't give a rebound spot, so ours is always an estimate within those ranges.
2. **The scramble.** On the shot, bigs on both teams step towards the rim. Defenders **box out**: turn, put a body between their man and the rim, then pursue the ball. Guards drift back for floor balance; one attacker stays back on defence.
3. **The rebound.** The rebounder ESPN names moves to where the ball comes down and **collects it**: bouncing or loose until his hands get there, then held.
4. **Then it carries on:**
   - **Defensive rebound:** chin it, outlet to the nearest guard (or push himself if he's a guard), and the possession starts (section 3).
   - **Offensive rebound:** put-back if the next play comes within ~2 s at the rim (tip, put-back layup, dunk), otherwise kick out and reset (shot clock 14).
   - **Team rebound** (no player named): the ball goes out of bounds or dead; it's an inbound.

### 4.3 Blocks, steals, deflections

- **Block:** the blocker leaps at the shooter, and the ball pops loose 5–10 ft away towards the sideline. Then the next play says who got it: a team rebound, a defensive rebound or a turnover.
- **Steal on a bad pass:** the ball leaves the passer towards an intended receiver; the stealer steps **into the lane in front of the receiver** and catches it.
- **Steal off the dribble (lost ball):** the stealer reaches in at the dribbler's side; the ball pops loose a few feet and he gathers it.
- **After a steal:** if the next play comes within ~5 s, it's a breakaway: the stealer, or a guard ahead of him, runs it out.

### 4.4 Passes

- **Speed:** chest/bounce passes travel about 40 ft/s; lobs about 25 ft/s (and higher); skip passes across the court are fast but take time to cover the distance.
- **Who passes:** the assister ESPN names always throws the last pass. Before that, the ball goes from the inbounder or rebounder to the point guard, then up the floor.
- **Where from:** we don't know, so it's based on the shot type (section 5.2).

---

## 5. The shooter and the assister

### 5.1 How the shooter gets to his spot (from the shot's wording)

| Wording | Movement into the spot |
|---|---|
| "driving" layup / dunk / floater | Starts on the perimeter with the ball, attacks the rim in a straight or curved line |
| "pullup" / "step back" jump shot | Dribbles into the spot, stops (step back: one step back from the defender), shoots |
| "cutting" layup / dunk | Without the ball, cuts from the wing or corner to the rim, catches the pass in stride |
| "alley oop" | Runs at the rim from the weak side; the lob is in the air while he's running |
| "putback" / "tip" | Already near the rim after the rebound; shoots straight away |
| "running" / "fade away" / "turnaround" / "hook" | Moving towards the spot (running), back to the basket then turns (turnaround/hook), drifting away (fade) |
| Catch-and-shoot jump shot or three (assisted, no other wording) | Relocates to the spot as the pass comes, catches, shoots |
| Unassisted three, no wording | Ball-handler dribbles into it (pull-up) |
| Free throws | At the line, everyone in the line-up |

### 5.2 Where the assister is (from the shot)

| Shot | Assister |
|---|---|
| Corner three | Drive-and-kick: the assister drives to the paint, the defence collapses, he kicks it out |
| Above-the-break three | Swing pass from the wing or top, or a kick-out |
| Cutting layup or dunk | Passer on the wing or top: bounce pass or lob into the cut |
| Alley-oop | Lob from the perimeter (top or wing) |
| Post shot / hook | Entry pass from the wing |
| Fast break | Ahead pass from behind the shooter (or the outlet passer) |

---

## 6. Everyone else on offence

- **Spacing:** keep 12–15 ft apart. Typical spots: the corners, the wings, the top, the dunker spot and the elbow. With one big, four out and one in; with two bigs, one at the dunker spot and one high.
- **Floor balance:** when a shot goes up, at least one attacker (usually the point guard) is back near half court.
- **Transition lanes:** in a fast break, the ball goes up the middle, two wings run wide (near the sidelines) and the rim runner sprints straight to the rim. The trailer (usually a big) comes last, to the top.
- **Off-ball while the ball moves:** cutters cut when their defender turns his head; shooters drift into open space on drives (corner to wing, wing to corner); bigs roll or pop after a screen.
- **Screens:** only drawn when the shot wording suggests them (a "pullup" after an action from the top: a big sets a high screen first). Marked as illustration.

## 7. Everyone on defence

- **Matching:** guard on guard, wing on wing, big on big. Assignments are kept through a possession and switch only if a screen is drawn.
- **On the ball:** 3–4 ft in front of the ball-handler, between him and the rim.
- **One pass away:** in the passing lane (denying). **Two passes away:** sagging into the paint to help.
- **Rim protection:** the defending big stays near the rim on drives.
- **Close-out:** on catch-and-shoot threes the man's defender runs at the shooter as the ball arrives. On made threes he's a step late; on misses he gets a hand up.
- **Transition defence:** on a change of possession, defenders sprint back. The first one back goes to the rim, the others pick up the nearest attacker. In a breakaway they're behind the play, chasing.
- **Boxing out:** on every shot (section 4.2).
- **Fouls:** the fouler is next to the player he fouls at the moment of the foul (shooting foul: contesting the shooter; take foul: grabbing the ball-handler in transition; loose-ball foul: in the scramble).

## 8. Stoppages

- **Free throws:** the real NBA line-up (shooter at the line, lane spots, everyone else behind the arc). After a made last free throw, an inbound; after a miss, a live rebound (lane players box out).
- **Fouls without free throws:** the referee's whistle, players walk to the inbound spot, the ball goes to the inbounder.
- **Timeouts and quarter ends:** both teams walk to their benches and huddle; substitutions walk on and off at half court.
- **Reviews:** players stand still, the ball is dead.
- **Jump ball:** the two players named jump at centre court (or the nearest circle); the others take their circle spots.

---

## 9. Bodies and time

| Movement | Speed |
|---|---|
| Walk | ~5 ft/s |
| Jog (setting up, after made baskets) | ~10–12 ft/s |
| Run (transition) | ~18–22 ft/s |
| Sprint (breakaway, chasing back) | up to ~28 ft/s, briefly |
| Dribbling | ~85% of the same player's running speed |

- **Acceleration:** about 2 s from standing to a sprint; turning slows players down.
- **Reaction:** the defence starts moving ~0.3 s after the offence (a defender never arrives first unless he's anticipating a steal).
- **Spacing between bodies:** players don't overlap, except in contact moments (box-outs, screens, fouls, huddles).
- **Time budget:** each phase of a possession gets a share of the real game-clock gap. Quick, 4× and 16× scale it; Quick may shorten long set-ups but never the time a run physically needs.
- **Not enough time:** if the facts need a player to cover more ground than he can in the gap, he **starts earlier**, during the previous play (anticipation). If even that isn't enough, he goes at top speed and arrives as soon as possible. The ball waits for him; it never jumps.

---

## 10. Where the 2015–16 templates fit

The rulebook decides **what kind of situation** it is (breakaway, kick-out three, put-back, inbound after a basket…). The templates, learned offline from real NBA movement, supply **how it looks**: exact spacing, the shape of cuts and runs, where defenders really stand. If no template fits well, the rules alone draw it. Every template's actor is moved onto ESPN's real spot.

---

## 11. Test scenes

Each must look right to the owner and pass the automatic checks (speeds, ball always held, in flight or loose, no overlaps, time fits):

| # | Scene | From |
|---|---|---|
| 1 | Breakaway layup 5 s after a defensive rebound | SAS @ DAL, Castle → Harper (9:24 → 9:19) |
| 2 | Inbound after a made basket, bring-up, trailing big's three | SAS @ DAL, Gafford three (9:07) |
| 3 | Miss → long rebound → outlet → fast-break dunk | PHI @ ATL, Edgecombe |
| 4 | Drive-and-kick corner three | to find in either game |
| 5 | Alley-oop from a lob | PHI @ ATL |
| 6 | Offensive rebound and put-back | either game |
| 7 | Blocked shot, loose ball | PHI @ ATL, Flemings block |
| 8 | Bad-pass steal and breakaway | PHI @ ATL, Maxey steal |
| 9 | Shooting foul and free throws, made and missed | either game |
| 10 | Timeout, substitutions, quarter start inbound | either game |
| 11 | Shot-clock violation (long possession) | PHI @ ATL |
| 12 | End-of-quarter heave and the horn | PHI @ ATL |

---

## 12. Build order (after approval)

| Step | What |
|---|---|
| L1 | Possession planner: starts, types, phases and time budgets (Python), with tests on the test scenes |
| L2 | The ball's states and the rebound, block and steal rules |
| L3 | Shooter and assister routes from the shot wording |
| L4 | Offence spacing, lanes and floor balance; defence matching, help, close-outs, boxing out, sprinting back |
| L5 | Motion in the page: speeds, acceleration, no overlaps, starting early |
| L6 | SportVU templates offline (`REPLAY_MOVEMENT_PLAN.md` V1–V2) plugged into L3–L4 |
| L7 | Checks on both games; owner review of the 12 scenes |

## 13. Decisions for the owner

- **R1 — Starting early.** May players start moving for the next play during the current one (anticipation, e.g. Harper leaking out as the rebound is secured)? Recommended: yes; it's what real players do and the only way the times fit.
- **R2 — Defence.** Man-to-man everywhere (recommended; the play-by-play can't tell us about zones), or try to guess zones?
- **R3 — Labels.** Show a small tag for the possession type ("FAST BREAK", "HALF COURT") on the court (recommended), or keep it clean?
- **R4 — Screens and cuts.** Draw illustrative screens and cuts only when the shot wording suggests them (recommended), or never?

## 14. Owner decisions and additions (2026-12-05)

- **R1–R4: yes.** Players may start moving early; man-to-man throughout; small possession tags on the court; screens and cuts only when the shot wording suggests them.
- **Jump shots:** the shooter visibly jumps on every shot (a hop on jump shots and threes, a rise on layups and dunks).
- **Referee (later):** a fifth ball state, "with the referee", for free throws and fouls, with the referee on court handing out the ball and his own movement. Built **after** the player movement is good.
- **Easter eggs:**
  - **Golden State, Stephen Curry makes a three:** the "elevator doors". Curry runs up from the paint between two teammates standing apart, and they close together behind him, shutting off his defender, as he catches and shoots. Tag: "ELEVATOR DOORS".
  - **Lakers, any made three:** the big pop says **KOBE** instead of **3**.

## 15. Progress

- **L1–L5 and L7 built (2026-12-05).** `v4_web/nba_replay_motion.py` plans every possession and writes a timed script for all ten players and the ball:
  - restarts and possession types (breakaway, fast break, early offence, half court);
  - the ball states (held, in flight, loose, dead);
  - shooter and assister routes from ESPN's wording;
  - spacing and transition lanes;
  - man-to-man with deny, help, close-outs and boxing out;
  - the rebound scramble, with the named rebounder going to the ball, and leak-outs;
  - free-throw, timeout and jump-ball line-ups, substitutions from the table;
  - walk, jog, run and sprint speeds with acceleration;
  - starting early;
  - jumps, tags and both easter eggs.

  `static/nba_replay.js` only plays the script back ("Players in the play" is unchanged).
- **Checks** (`scripts/check_replay_motion.py`, and `tests/test_nba_replay_motion.py` on two saved games): no run faster than 28 ft/s (max 26.5); no position jumps between plays; the ball never has gaps; every throw from the holder and every catch by the receiver; every shooter on ESPN's spot at release; every holder on the court. Scene tests: the Castle → Harper breakaway (Harper leaks out on Kyrie's miss and finishes ahead of every Dallas player), rebounders collect the ball, inbounds from behind the baseline, every shooter jumps, the elevator doors.
- **Next:** owner review of the test scenes; then the referee (section 14) and the SportVU templates (L6).
