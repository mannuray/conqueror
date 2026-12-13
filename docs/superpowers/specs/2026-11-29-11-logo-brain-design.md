# Spec 11 - The brain in Logo: lists, a word per engine capability, FIND / WANDER / EXPLORE as built-in procedures

Status: **APPROVED** (owner 2026-11-29, after its review; §9 answered; §4 amended 2026-12-07, design-notes §274) · Date: 2026-11-29 · Decision record: `docs/design-notes.md` §264, §271
Builds on: Spec 5 (Tank Logo, Revisions 2-3), Spec 8 §4.3-§4.5 (the AI words, the skill server), Spec 9 (explore
without bumping), Spec 10 (people games; G5 and §6 "FIND, WANDER and EXPLORE later as prebuilt Logo programs").

## 1. Why

The owner's rule since Spec 10: **the thinking lives in the Logo program**; the engine gives eyes, memory and safe
legs. FIND, WANDER and EXPLORE were built before that rule, as large engine skills (`RoamSkill`, Plans Z5 / Z6 / Z2a /
Z9 / Z10), so they are the last exceptions: a child cannot read how FIND searches, and "talk to it" (the end goal, a
large or small language model turning a request into the tank's words) could only call them whole. This spec makes
them Logo, built from small words, so a child can read and copy them and a language model can compose new searches
from the same words. It is the step before "talk to it" (§264).

## 2. Goals, non-goals, anti-goals

Goals
- G1. **Tank Logo v1.1 - lists** as designed in Revision 2 (the level-3 words reserved since then), so spots `[x y]`
  and lists of spots are ordinary values (owner, §271.3: lists first).
- G2. **A Logo word for every engine capability** a search needs (§4).
- G3. **FIND, WANDER and EXPLORE as built-in Logo procedures** (`TO FIND :thing ... END`), called exactly as today,
  listed on `/logo`, readable and copyable (§5).
- G4. **They replace the engine skills only once they match** them on the floor and in `cq-drive --replay`; then the
  engine skills are deleted, not kept (§6).

Non-goals
- Talk to it (its own spec, next). Going round a person (§262). Changing FACE / FOLLOW / ESCAPE (they stay engine
  moves; ESCAPE's direction choice may move to Logo later).
- New perception: the detector, depth, the map and the cost map stay as they are.

Anti-goals (a failure even if it works)
- A program, a child's or a model's, able to weaken safety: the keep-out, the obstacle brake, the deadman, caught,
  STOP, the play area (S1-S12) stay under every program, unchanged.
- Words that expose the engine's internals (cells, costs, scores) - words speak in cm, spots and things.
- A FIND that is slower or finds less than today's.

## 3. Part 1 - Tank Logo v1.1: lists

As already designed (Spec 5 Revision 2 item 2, `logo/spec/words.yaml` level 3): lists are values that never change,
in a PSRAM pool (`list_cells` 50 000) with garbage collection; no `MAKE`, no globals (values flow through inputs and
`OUTPUT`); tail calls use no stack. The words: `FIRST LAST BUTFIRST BUTLAST ITEM COUNT EMPTY? MEMBER? LIST FPUT LPUT
SENTENCE MAP FILTER REDUCE FOREACH WORD? NUMBER? LIST?` and the list literal `[1 2 3]`.
- A **spot** is a two-number list `[x y]` in cm in the frame `SETXY` already uses: **x cm right, y cm ahead of
  where the program started** (review C2). Turns and the camera keep their v1 signs (right +).
- The editor, the checker (`logogen`, the conformance cases) and the simulator learn lists; the level-3 words show
  in the editor at the Expert level.
- Builder's choice: the exact garbage collector and pool layout (the LLD).

## 4. Part 2 - the engine words

Every word below runs in the engine through the skill server (Spec 8 §4.4), `needs: [ai]`, and speaks in cm, degrees
(right +) and spots. Existing: `SEE? "thing`, `HOWFAR "thing`, `SETXY x y`, `AREA m` (metres, as today),
`FACE` / `FOLLOW` / `ESCAPE` / `CAUGHT?`, `LOOK` (v1 form, `[pan tilt]` or a preset).

**Asking (reporters, nothing moves):**

| Word | Gives |
|---|---|
| `POS` | the tank's spot `[x y]` (`HEADING` exists) |
| `WHERE "thing` | its spot if seen now, else `[]` |
| `INAREA? spot` | true when the spot is inside `AREA` (a thing seen outside it is never chased, Spec 9) |
| `REMEMBER "thing` | the remembered spot (this run, or the home's memory, Plan Z8), else `[]` |
| `MAYBES "thing` | the reachable "might be here" spots, nearest by route first: sightings not confirmed (from 0.15), the candidate just inside the area's edge for a thing seen outside it, a lost chase's spot (Z9 / Z10) |
| `GLIMPSES "thing` | the glimpses not looked at again yet: `[from-spot lo hi]` (a bearing range in degrees, Z10) |
| `UNSEEN` | the nearest reachable floor not looked at yet, else `[]` |
| `EDGES` | the reachable edges of unseen floor, nearest first |
| `FREE? spot` | true when the tank can stand there (the body rule on the map) |
| `WANDERSPOT` | a free spot in the area, weighted away from recently visited floor (today's WANDER choice) |

**Doing (they move the tank or the camera; the main program only, §4.1):**

| Word | Does; ends |
|---|---|
| `GOTO spot` / `GOTO "name` | goes by a safe route (planner, fan, cost map, recovery, as SETXY / today); with a `LOOKFOR` thing it **ends early** with `seen`, `glimpse` or `nearer` when the engine gets a sighting, a glimpse, or a much nearer maybe of it (today's interrupts, review C1); else `done` or why not: `blocked`, `outside_area`, `no_route`, `time` (in `ENDED`, §274) |
| `GOTO.NEAR spot cm` | as GOTO, until the lens is `cm` from the spot, the camera on the spot (a check from ~50 cm, Z9) |
| `GOTO.FOR spot s` | as GOTO, ending `time` after s seconds (WANDER's clock) |
| `APPROACH "thing cm` | drives up to a thing it can see, live steering, until the lens is `cm` (28-100) from it (today's chase); ends `done` or `lost` (it leaves a maybe) |
| `SPIN deg` | turns on the spot where the map allows (`can_spin`), else ends `no_room` (core `RIGHT` / `LEFT` do not look at the map) |
| `LOOKSTILL pan s` | turns the camera to pan, waits for still pictures (up to s seconds), true when the thing asked for last was seen - the look round's step |
| `CHECK "thing spot` | looks at the spot from where it is (hits count only with the lens within 50 cm, as `GOTO.NEAR` measures - design-notes §277.1; up to 2 s, 2 close pictures confirm it, Z9): true = found and remembered |
| `RULEOUT spot` | looked at from near and empty: a remembered thing there is marked gone (home memory) |
| `MISSED spot` | could not get near: counts a try; the third ruling-out leaves memory as it is (Z9) |

**Settings and the end of a move (owner 2026-12-07, design-notes §274):**
- `LOOKFOR "thing` - a setting like `AREA`: every following move ends early on the thing (`seen` / `glimpse` /
  `nearer`); `LOOKSTILL` reports on it; `LOOKFOR "` clears it. A person word is refused (7053).
- `ENDED` - a reporter: how the last move ended, a word: `done`, `seen`, `glimpse`, `nearer`, `blocked`,
  `outside_area`, `no_route`, `time`, `no_room`, `lost` (`"` before the first). Not getting there never ends the
  program; the safety ends (STOP, caught, the helper lost, the Uno's faults) still do.

`LOOK AHEAD` (a new preset): the camera ahead at the driving tilt from the calibration (15 deg today).

### 4.1 How the words behave (my calls, from the builder check and the spec review)
- **One frame, owned by the engine** (review C3): the run frame is fixed when the program starts (`logo_run` tells
  the engine); every spot word answers and takes spots in it; the bridge passes them through. `SETXY` uses the same
  frame (today it goes from the bridge's odometry - the plan moves it).
- **The doing words block like `FIND` today**; STOP, caught and a lost engine end them as today (7040 / 7052); the
  sonar's stop and a map gone stale for 2 s stay on every move (a new move reports the sonar's stop in `ENDED` as `"blocked`; a stale map ends 7064, as built - design-notes §274).
- **The camera while moving belongs to the engine** (review I8): along the route for `GOTO`, on the spot for
  `GOTO.NEAR` and `CHECK`, back to `LOOK AHEAD` at the end; looked-at floor is marked from every still picture by
  the engine.
- **The engine keeps the memory; Logo keeps the decisions:** looked-at floor, remembered things, maybes with their
  try counts, glimpses live in the engine; the search order, the second-look rate (one look every 3 s at most, the
  same bearing skipped for 15 s), when to give up live in the library.
- **Ordering:** "nearest" is by route (the planner's cost); everything inside `AREA`; the memory is this run's plus
  the home's (Z8).
- **People (Spec 10 S4, review I9):** `WHERE`, `MAYBES`, `GLIMPSES`, `APPROACH` and `CHECK` refuse a person word with
  7053 (people are the game words' job); `GOTO` never ends within 30 cm of a seen person.
- **LAUNCH (LLD §26):** every word in "Doing" is a moving word (7057 in a launched part), followed through your own
  words and the library; the "Asking" words may be used anywhere.
- **Round trips:** each word is one call to the engine (~0.1-0.2 s on a quiet laptop); a search makes tens of
  calls - seconds, not minutes, measured in the replay (§6).

## 5. Part 3 - the built-in procedures

`FIND`, `WANDER` and `EXPLORE` become Logo procedures in a **built-in library** on the tank:
- Listed on `/logo` beside the lessons, **protected**: a child opens and reads them, and edits a copy under another
  name (`MYFIND`) (my call, §271.4).
- Called exactly as today (`FIND "ball`, `WANDER 30`, `EXPLORE`), so lessons and saved programs keep working:
  FIND not finding still ends the program with 7050 "I couldn't find the ball" (and a `FIND?` reporter form gives
  true / false for programs that want to carry on - my call).
- **The library does not use the child's budget** (the program limits, 2048 instructions / 64 procedures): it is
  compiled once on the tank and kept beside the child's program; the run limit counts it as today's FIND does
  (my call; sizes measured in the LLD - flash, RAM, the `logo` partition).
- Their behaviour is today's, written in Logo:
  - FIND: the remembered spot first (Z8 skips the look round), then stand 1 s at `LOOK AHEAD`, look round
    (`LOOKSTILL` at 0, -45, 45, -90, 90; then `SPIN` where there is room), then the maybes and glimpses nearest
    first (`GOTO.NEAR` 50 cm, `CHECK`, `RULEOUT` / `MISSED`), then `UNSEEN` and `EDGES`, with `LOOKFOR :thing` set
    so it ends early on a sighting; seen: `APPROACH` to ~30 cm. Ends 7050 when `UNSEEN`, `EDGES` and `MAYBES` are
    all empty on two calls 1 s apart; 7054 when the thing was seen only outside the area; 7051 when an `APPROACH`
    lost it and nothing is left.
  - WANDER n: `GOTO.FOR WANDERSPOT` until n seconds are used.
  - EXPLORE: `GOTO` the first of `EDGES` until there are none, then stop.
  - The library ends a program with a number through `FAIL code "thing` - a word only the library may use (7008 in
    a child's program). Its helper words start with `$` (`$LOOKROUND`), a name the reader accepts only in the
    library, so no child's saved program loses a name (review M1).
  - `FIND?` is a reporter that moves: LAUNCH, the simulator and `IF` treat it like `FIND`.
- A sketch (not final wording):

```
TO FIND :thing
  IF NOT EMPTY? REMEMBER :thing [IF $TRYSPOT REMEMBER :thing :thing [STOP]]
  IF $LOOKROUND :thing [$CLOSEIN :thing STOP]
  $SEARCH :thing
END
```

## 6. When the Logo versions replace the engine skills

- **Amended (owner 2026-12-08, design-notes §277.2): simulated rooms instead of the replay.** The replay feeds back
  recorded inputs and stops at the first different decision, so it cannot judge a FIND that drives differently. The
  test simulator becomes a sim mode of the engine; the tank's Logo runner, built for the laptop, drives it as the
  tank does; the old FIND and the Logo FIND run from the same starts in the same rooms: the same result, time within
  +20 %, no touches. Until the replacement both exist behind a developer switch (§277.3). The text below is the
  original wording.
- **Replay (superseded):** `cq-drive --replay DIR` re-runs the recorded floor runs of FIND / WANDER / EXPLORE (Plans Z6-Z10) with
  the Logo procedure driving the same words - run by the tank's own Logo runner built for the laptop (the host build
  the tests and the simulator already use), talking to the replayed engine as the tank talks to the live one (no
  second Logo in Python, Spec 5 Revision 2 item 6; owner to confirm, §9); it must reach the same result (found / not found, explored) and no
  route may touch (the same safety checks).
- **Floor:** the floor checks of Plans Z6, Z8, Z9 and Z10 again with the Logo versions: things found from the same
  starts in no more time than today's (+20 % allowed for the first version, owner to confirm), wander and explore
  without touches.
- Then the engine skills are deleted (owner §271.1) and the old words point at the library.

## 7. Safety

Unchanged and under everything: the bridge's keep-out and game mode (R34), the Uno's brake, the deadman, link loss,
the play area (`AREA`) enforced by the engine words (a `GOTO` outside it ends "outside the area"), STOP from any
page. A program can only ask for spots; only `GOTO` moves, through the same planner and safety as today.

## 8. Order of work

1. Tank Logo v1.1 lists (own LLD + plan).
2. The engine words of §4 (AI engine LLD + Tank Logo LLD for the words; own plan).
3. The library and the replacement checks (§5-§6; own plan).

## 9. Owner's answers (2026-11-29)

1. **The replay runs a Logo FIND with the tank's own Logo runner built for the laptop** (one Logo; the replay tests
   what the tank runs).
2. **+20 %** time allowance for the first Logo FIND.
3. The word names stay as in §4.

## 10. My calls (for the owner to check)
- The built-in procedures are protected; a child edits a copy (§5).
- `APPROACH "thing cm` as a new engine move for the close-in chase (§4).
- The spec review's additions (§4): `GOTO` ends early on the thing, `GOTO.NEAR` / `GOTO.FOR`, `SPIN`, `LOOKSTILL`,
  `GLIMPSES`, `INAREA?`, `MISSED`, `WANDERSPOT`, `LOOK AHEAD`, the library-only `FAIL` and `$` helpers; one run frame
  owned by the engine (`SETXY` moves to it); the camera belongs to the engine while it moves; person words refused.
- The words block like `FIND` today; the engine keeps the memory, Logo the decisions (§4.1).
- FIND keeps ending 7050 when not found; a `FIND?` form for programs that carry on (§5).
- The library is kept beside the child's program and does not use its limits (§5).
