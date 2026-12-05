# NBA court replay: plan

Status: **approved by the owner (2026-12-05)**, building. Test game: PHI @ ATL (4 December).

The idea (owner, 2026-12-05): on the match page, animate what happened on the court from the play-by-play. A finished game can be played back; a live game shows each new play as it arrives. Player headshots move on the court, a big "3" pops on a made three, dunks, misses, fouls, timeouts, tip-off, quarter breaks and full time each have their own animation.

This reopens NBA development, which was closed on 2026-12-05 to watch the model. It changes nothing in the model or its predictions, so the record we are watching is not affected.

## 1. What the data gives us (checked on a full saved game, 524 plays)

ESPN's game summary, which the match page already loads, has for every play:

| Field | What it lets us do |
|---|---|
| **Type** (about 60 kinds) | Pick the animation: "Running Dunk Shot", "Alley Oop Layup Shot", "Step Back Jump Shot", "Tip Shot", "Shooting Foul", "Flagrant Foul Type 1", "Technical Foul", "Full Timeout", "Jumpball", "End Period", "Shot Clock Turnover", "Ref-Initiated Review (Overturned)", "Substitution" and more. |
| **Court position** (x, y in feet) | Place the action where it happened. Present on shots, rebounds, fouls, turnovers, travels and charges. Missing on free throws (we know where the line is), timeouts, substitutions and period ends. |
| **Players** (1–3 per play) | Shooter, assister, fouler, rebounder, the two players in a substitution. We already have their headshots from the box score. |
| **Game clock and period** | Show the clock and quarter. |
| **Real-world timestamp** | Replay at the game's real pace, or faster, with the gaps between plays kept in proportion. |
| **Score after the play, points, three or not** | The scoreboard and the "3!" moments. |
| **Substitutions** (95 in that game) and the box score's starters | Know the ten players on the floor at every moment. |

Positions are given for one half of the court, in feet from the basket's baseline (0–50 across, about 0–47 out). We put each play at the end the team was attacking. We already do this on the shot chart.

## 2. The limits, said plainly

- **No player tracking.** Nobody publishes where players are *between* plays, and that includes Google's game view. Any movement between two plays is our animation, not data. The page says so in one line under the court.
- **No shot clock.** Neither ESPN nor NBA.com publishes it in any feed we can read. An estimate (resetting on possession changes, offensive rebounds and fouls) would often be a few seconds off. **Recommendation: no shot clock.** We show the game clock instead, ticking down between plays, which is accurate. (Decision D3.)
- **Live runs behind TV.** ESPN's play-by-play arrives about 10–30 seconds after the play, so our animation of a three comes just after the broadcast, not with it.
- **Some plays have no position.** Free throws go to the line. Timeouts, substitutions and period ends are full-court moments, not spots.
- **Assist passes are drawn, not tracked.** For an assisted basket we know the passer but not where they passed from. The pass line starts from a sensible spot (top of the key, or the wing for a corner three) and is drawn faded, to show it is illustrative.

## 3. What it looks like

A **court stage** in the poster theme: the same wooden court and team-colour ends as "Every shot", in a dark frame with a yellow pill title. On it:

- **Scoreboard bar** across the top: crests, score, quarter, game clock, team fouls, timeouts left (counted from the play-by-play).
- **The two lineups:** five headshots per team along each sideline, swapping with a slide when a substitution comes in. The player in the current play lifts off the strip onto the court.
- **The ball:** a small orange dot that travels between the spots where the plays happened.
- **The caption:** under the court, the play's text in big type ("LeBron James makes 24-foot three point jumper"), with the player's face and the score change.
- **Controls:**
  - play/pause;
  - speeds 1× (real pace), 4×, 16×, and "skip the dead time" (each play gets the same short slot);
  - a scrubber with quarter marks and the scoring runs shaded;
  - jump to a quarter.
- **In step with the play-by-play list:** the list on the right highlights the play being shown, and clicking a play in the list jumps the replay there.

## 4. Animation for each kind of play

| Play | Animation |
|---|---|
| **Tip-off** (Jumpball) | Both centres' faces meet at centre court, ball pops up, the winning side's colour floods its half. |
| **Made three** | Shooter's face at the spot, ball arcs to the rim, net swish, a huge **3** bursts out in team colour, score ticks up. |
| **Made two** (jumper, hook, floater) | Ball arcs in, **+2** pops, net swish. |
| **Layup / finger roll / putback** | Face drives to the rim, ball rolls in, **+2**. |
| **Dunk / alley-oop / tip dunk** | Rim shake, slam lines, **SLAM** stamp; alley-oops get the faded pass line and the passer's face. |
| **Assist** (any assisted basket) | Faded pass line from the passer, "AST" tag on the passer. |
| **Missed shot** | Ball clangs off the rim with a wobble, a small red ✗ at the spot. |
| **Rebound** | Rebounder's face pops at the rebound spot; "OREB" in the shooter's colour or "DREB" in the other team's. |
| **Block** (when ESPN names the blocker) | Big hand swat, **BLOCK** stamp. |
| **Turnover / steal** | Ball skids away, **TO** stamp; the stealer's face if named. |
| **Foul** (personal, shooting, loose ball, charge) | Whistle pop at the spot, fouler's face with the foul count ("3rd foul"); a shooting foul leads into the free throws. |
| **Flagrant / technical** | Red or yellow card-style flash, **FLAGRANT 1** or **TECH** stamp. |
| **Free throw** | Shooter at the line, ball arcs; made or missed as above; "1 of 2" counter. |
| **Review / overturned** | Screen-in-screen "UNDER REVIEW" with a spinning icon, then "OVERTURNED" or "STANDS". |
| **Shot clock violation** | "SHOT CLOCK" buzzer flash (we know it happened even without a shot clock). |
| **Timeout** | Court dims, team colour band, **TIMEOUT · ATL**, timeouts left. |
| **Substitution** | The two faces swap on the sideline strip. |
| **End of quarter** | Buzzer flash, a quarter card: score by quarter, leading scorer, biggest run. |
| **Full time** | Final scoreboard, confetti in the winner's colours, player of the game (we already compute it), our pre-game pick right or wrong. |

All animation is CSS and small SVG; no video and no extra libraries. People who set "reduce motion" on their device get the same moments as still cards with no movement.

## 5. Replay (finished games)

- Load all plays (already in the match page data), build a timeline in the browser, play it.
- Start at tip-off, or at a chosen quarter or play.
- At 1× a full game takes about as long as it really did (2½ hours with stoppages); "skip the dead time" plays a quarter in about 2–3 minutes. **Default: skip the dead time.**

## 6. Live

- Each new play from the existing live refresh animates as it arrives, then the stage waits for the next one. The game clock keeps ticking between plays and corrects itself on the next play.
- Timeouts and quarter breaks show their cards and hold.
- **During the break between quarters:** a "Watch Q2 back" button on the stage. (Decision D4: autoplay instead?)
- **Before tip-off:** both starting fives (once ESPN posts them) on the sidelines and a countdown, then the tip-off animation on the first play.
- If someone joins mid-game, the stage starts on the current play, with "Replay from tip-off" available.

## 7. Where it goes

On the match page, **the "Every shot" court gets a switch: Shot map / Replay**, keeping the same frame and the play-by-play list beside it. Live games open on Replay; finished games open on Shot map. (Decision D1.)

## 8. Build order

| Step | What | Check |
|---|---|---|
| **R1** | Data: a replay timeline from the plays (court positions mirrored to the right end, lineups from starters plus substitutions, team fouls and timeouts left, missing positions filled from known spots) passed to the page; tests on the saved games | Lineups always 5 a side; every play placed; tests pass |
| **R2** | The stage: court, scoreboard, lineups, ball, caption, controls, list sync; replay for finished games with plain dots and captions | A full game plays through at every speed; scrubber and list jump work |
| **R3** | The animations in section 4, plus reduced-motion still cards | Each play type checked by eye on a saved game; phone layout |
| **R4** | Live: new plays animate as they arrive, clock ticking, timeout/break cards, quarter replay button, pre-game countdown | Watched through a real live game |

## 9. Owner decisions (2026-12-05)

- **D1:** Replay lives on the "Every shot" court, as a Shot map / Replay switch.
- **D2:** Only the players in the current play go on the court; both fives stay on the sidelines.
- **D3:** No shot clock in live mode. **In replay the shot clock comes back, and it is the player:** a shot-clock-style unit whose buttons pause, rewind and fast-forward. Its number is our estimate (24 on a change of possession, 14 after an offensive rebound or a defensive foul late in the clock, anchored to 0 on shot-clock violations) and is labelled "est.".
- **D4:** Between quarters, a "Watch Q2 back" button (no autoplay).
- **D5:** Sound effects in replay (swish, rim clang, whistle, buzzer, crowd on a three or dunk), made in the browser with no audio files, with a mute button. They start when the user presses play (browsers need a tap first). Live animations stay silent unless the user unmutes.

## 10. Progress

- **R1 done (2026-12-05).** `nba_replay.py` builds the timeline from ESPN's plays (play positions and timestamps are now kept when the summary is parsed; cache key `nba:summary6`). Checked on PHI @ ATL (444 plays): lineups are 5 against 5 at every play, and all 353 player actions involve a player we have on the floor. Every shot, rebound, foul and turnover has a spot. The shot clock estimate is pinned to 0 on shot-clock violations. Tests: `tests/test_nba_replay.py`.
- **R2–R3 done (2026-12-05).** `static/nba_replay.js` plus the replay styles in `theme.css`:
  - a Shot map / Replay switch on "Every shot";
  - scoreboard with team fouls (bonus), timeouts left and the game clock;
  - both fives on the sidelines;
  - the ball, the players in each play, and the faded assist pass line;
  - an animation for every play type in section 4: big **3**, SLAM and alley-oop, +2 and +1, misses, BLOCKED, OREB/DREB, steals and turnovers, shot clock, fouls with the player's foul count and foul trouble, technical, flagrant, review, timeout, goaltending, tip-off, quarter-end card with the quarter table and leading scorers, and the final card with confetti and our pick right or wrong;
  - the shot-clock player: previous/next quarter, back/forward one play, play/pause and the estimated shot clock, plus Quick/1×/4×/16× speeds, a scrubber with quarter marks and made threes, "Watch a quarter back" buttons, and sound with a mute button;
  - in step with the play-by-play list: tap a play to jump there.
  Checked at 1600 px and 390 px with no script errors; reduced-motion users get still frames.
- **R4 (live) built, waiting for a real live game.** New plays from the live refresh animate in order, then the replay waits. There is no shot clock live, sound is off until the user turns it on, and "Back to live" appears after looking back. A simulated live feed on PHI @ ATL played the four new plays in order and stopped on the newest. **Not built yet:** the pre-game countdown with both starting fives. The match page has no court section before tip-off, so this needs the section to show pre-game; left for a follow-up.

## 11. Addition: "All ten" mode (illustrative positions)

Status: **approved by the owner (2026-12-05)** with E1–E3 as recommended, plus the pre-game warm-up in section 12. Building.

The owner asked whether all ten players could be on the court, with their positions and the ball's movement worked out from the play-by-play. They can, as an **illustrative** mode: the replay stays the same, with nine of the ten positions at any moment placed by basketball rules rather than data.

### 11.1 What it can be based on (checked on PHI @ ATL)

| Fact | From | Used for |
|---|---|---|
| The ten on the floor at every play | Lineups (always 5 against 5) | Who to draw |
| Each player's position: G, F or C (11 G, 9 F, 4 C in that game) | ESPN box score | Where each one sets up |
| Which team has the ball | Every shot, rebound, turnover and steal | Which end everyone is at; who runs back |
| The real spot of 375 of the 444 plays | ESPN | The player in the play goes exactly there |
| The passer on assisted baskets | ESPN | Pass from assister to shooter |
| Plays are about 2.5 game-seconds apart (median), up to 29 | Clock | How long each movement takes |

What it **cannot** know: where the other nine were, any pass except the assist, screens, cuts and who guarded whom. Those are ours.

### 11.2 The rules

- **Half-court offence:** five spots at the attacking end. Guards at the top and wings, forwards on the wings and corners, centres at the dunker spot or elbow. With two centres it becomes four-out one-in, with none five-out. When the player in the play goes to his real spot, teammates take the nearest free spots, and each player keeps close to where he was so nobody jumps across the court.
- **Defence:** each defender matched to an attacker by position (guard on guard, big on big), kept for the whole possession. Each defender stands between his man and the rim, a little more than a third of the way back. The man guarding the ball is tighter, and a defender whose man is far from the ball sags towards the paint.
- **Transition:** after a defensive rebound, steal, turnover or made basket, all ten run to the other end over about three seconds. The point guard brings the ball up, and defenders get back ahead of the play.
- **Rebounds:** players converge near the rim; the rebounder goes to the real spot.
- **Free throws:** the real NBA line-up. Shooter at the line, two defenders and one attacker on each side of the lane, the rest behind the arc.
- **Jump ball:** the standard centre-circle alignment.
- **Timeouts and quarter breaks:** players walk to their bench side and come back out (decision E3).

### 11.3 The ball

- Defensive rebound → outlet pass to the point guard → dribbled up the court.
- Assisted basket → passed from the assister to the shooter, then shot. The pass line is real in who, invented in where.
- Unassisted basket → the ball-handler dribbles to the shooter's spot (or the ball goes to the shooter first if he isn't the handler).
- Steal → from the player who lost it to the stealer. Inbound after a made basket or a dead ball → from the baseline or sideline.

### 11.4 How it looks

- A switch in the replay controls: **Players in the play** (today's view) / **All ten (illustrative)**.
- In "All ten", the player in the play stays as he is now: full size, name, gold ring. The other nine are smaller, slightly see-through and without names, so it's obvious they're placed by us. (Decision E2.)
- The line under the court changes to: "All ten: positions other than the player in each play are our illustration, not tracking data."
- Possession changes get a little extra time in Quick mode, so the run to the other end is visible.

### 11.5 Where it is worked out

In Python (`nba_replay.py`), next to the timeline, so the rules can be tested like the rest of the site. Positions are sent compactly (half-feet, only when they change), adding roughly 80–100 KB to a finished game's replay. The page animates between them. Live games get the same, play by play.

### 11.6 Build order

| Step | What | Check |
|---|---|---|
| **T1** | Possession and phase for every play, the formations, spot assignment, defence matching, free-throw and jump-ball line-ups, bench walk-offs | Tests: always five per side on court; the player in the play at his real spot; everyone at the right end after a change of possession; nobody moves impossibly far between two plays |
| **T2** | Animation of all ten and the ball path (outlets, assist passes, dribbles, steals), the switch, the illustrative look | PHI @ ATL watched at Quick and 4×, desktop and phone |
| **T3** | Tuning: spacing, transition timing, crowded paint on rebounds, overtime, live | A second game checked, and a live game |

### 11.7 Decisions for the owner

- **E1 — Default view:** "Players in the play" stays the default with "All ten" as a switch (recommended), or "All ten" by default?
- **E2 — Look:** the nine placed players smaller and see-through without names (recommended), or drawn the same as the real one?
- **E3 — Timeouts and quarter breaks:** players walk to their bench side (recommended), or stay frozen on court?

### 11.8 Owner decisions (2026-12-05)

- **E1:** "Players in the play" stays the default; "All ten" is a switch.
- **E2:** The nine placed players are smaller and see-through.
- **E3:** Players walk to their bench side at timeouts and quarter breaks.
- No shot clock in live mode (as D3).

## 12. Addition: pre-game warm-up and tip-off (owner, 2026-12-05)

The court shows before the game too, in Replay's place (there is nothing to replay yet):

- **Until 5 minutes before tip-off:** the empty court with both crests, a countdown, and the two fives on the sidelines.
- **From 5 minutes before:** warm-up. Players wander around their half, some sit on the bench side, and some take practice shots that go in or miss at random. A line under the court says it's a warm-up animation, not real.
- **About 30 seconds before tip-off:** everyone takes their tip-off positions around the centre circle, and the referee walks to the centre with the ball.
- **At tip-off time:** the referee tosses the ball up, the centres jump, and the game starts. From then on the live replay takes over as each play arrives. ESPN's feed is 10–30 seconds behind TV, so the first real play shows a little after that.
- **Who:** the announced starters from NBA.com when it lists them (usually close to tip-off); until then each team's likely five, meaning the top five by minutes this season, leaving out injured players, labelled "likely starters".
- No shot clock and no sound unless the user turns sound on (as live).

Build step **W**, after T1–T2.

### Progress on sections 11–12 (2026-12-05)

- **Found while building T1:** ESPN copies the missed shot's coordinates onto almost every rebound (91 of 93 in PHI @ ATL, 90 of 90 in the saved test game), so rebound spots are not real data. Section 1 was wrong to list them as real. They are now our estimate, between the rim and the shot and nearer the rim, marked `est` and named in the note under the court, in both views.
- **T1 done.** `nba_replay_ten.py` places all ten at every play: attack spots by position, man defence, rebound crash, free-throw and jump-ball line-ups, bench huddles at timeouts and quarter ends, and the ball's path into shots and turnovers. On PHI @ ATL: ten players in every scene; the player in the play at his real spot in all 309 plays with a spot; attackers at the right end in all 192 shots and turnovers; one large move left (a player following his own half-court heave). It takes 0.014 s for a full game. Tests in `tests/test_nba_replay.py`.
- **T2 done.** The switch "Players in the play" (default) / "All ten (illustrative)". The placed nine are small and see-through, the assist line starts from the passer's placed spot, possession changes get extra time, and the note changes to say what is illustrative. Checked on desktop and phone.
- **W done.** A pre-game "On the court" section with `/nba/warmup/{game_id}`, confirmed starters from NBA.com, else the likely five by minutes without injured players (`nba_warmup.py`, `static/nba_warmup.js`):
  - on the bench until 5 minutes before tip-off;
  - warm-ups (wander, sit, practice shots that go in or miss at random);
  - line-up and the referee at 30 seconds;
  - the toss at tip-off, after which the page reloads into the live replay when NBA.com reports the game live.
  Test any upcoming game with `?warmup_in=36` (seconds to a pretend tip-off). Tests in `tests/test_nba_warmup.py`.
- **Still to see on a real game:** T3 tuning on a live game, and the switch from warm-up into live.
