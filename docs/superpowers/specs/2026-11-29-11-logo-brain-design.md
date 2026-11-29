# Spec 11 - The brain in Logo: lists, a word per engine capability, FIND / WANDER / EXPLORE as built-in procedures

Status: **DRAFT** for owner review · Date: 2026-11-29 · Decision record: `docs/design-notes.md` §264, §271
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
- A **spot** is a two-number list `[x y]` in cm on the tank's floor frame (the frame `SETXY` sets; x ahead at the
  start, y left).
- The editor, the checker (`logogen`, the conformance cases) and the simulator learn lists; the level-3 words show
  in the editor at the Expert level.
- Builder's choice: the exact garbage collector and pool layout (the LLD).

## 4. Part 2 - the engine words

Every word below runs in the engine through the skill server (Spec 8 §4.4), `needs: [ai]`, and answers in cm and
spots. Existing: `SEE? "thing`, `HOWFAR "thing`, `SETXY x y`, `AREA m`, `FACE` / `FOLLOW` / `ESCAPE` / `CAUGHT?`.

| Word | Gives / does | Notes |
|---|---|---|
| `POS` | the tank's spot `[x y]` | new; with `HEADING` (exists) |
| `WHERE "thing` | the thing's spot `[x y]` if seen now, else `[]` | new |
| `REMEMBER "thing` | the remembered spot (this run, or the home's memory, Plan Z8), else `[]` | new |
| `MAYBES "thing` | the "might be here" spots, nearest first (sightings and glimpses not yet confirmed, Z9 / Z10) | new |
| `UNSEEN` | the nearest reachable floor not looked at yet, else `[]` | new; inside `AREA` |
| `EDGES` | the reachable edges of unseen floor (for exploring), nearest first | new |
| `FREE? spot` | true when the tank can stand there (the body rule on the map) | new |
| `GOTO spot` / `GOTO "name` | goes there by a safe route (the planner, the fan, the cost map, recovery); ends done, or with why not | new (owner §271.5); a named place from the ROOM tab |
| `GOTO.NEAR spot cm` | goes until the lens is `cm` from the spot (looking at a thing from close) | new; FIND checks from ~50 cm (Z9) |
| `LOOK pan` | turns the camera to `pan` degrees (left +), the tank still | exists for the core (Spec 5 §3.2); the AI runner keeps the camera where a word put it |
| `CHECK "thing` | looks at the spot ahead for up to 2 s: true when 2 close pictures confirm it (Z9's rule), and it is remembered | new |
| `RULEOUT spot` | marks a maybe spot as checked and empty (it may reopen twice, Z9) | new |
| `APPROACH "thing cm` | drives up to a thing it can see, live steering, until the lens is `cm` from it (today's chase, Z1 / Z6); ends done, or lost (it keeps a maybe, Z9) | new; an engine move like FOLLOW (10 Hz steering) |

Why-not results for `GOTO`: blocked, outside the area, no route, stopped (STOP / caught / page). They follow the
existing skill results so a program can test them (the word's error number when not handled, or a reporter form -
builder's choice, the LLD).

### 4.1 How the words behave (my calls, from the builder check)
- **They block like today's skill words** (`FIND` today): the main program waits; STOP, caught and a lost engine end
  them as today (7040 / 7052); only the main program moves the tank (`LAUNCH` parts may ask, not move).
- **The engine keeps the memory; Logo keeps the decisions.** The looked-at floor, the remembered things, the maybes
  with their reopen count, the glimpses (sightings while the camera moves, Z10: they land in `MAYBES`) live in the
  engine's map and memory - that is "memory" in eyes / memory / legs. Logo decides what to ask and where to go next.
- **Ordering:** "nearest" is by route (the planner's cost), as today; all inside `AREA`; the memory is this run's
  plus the home's (Plan Z8). `CHECK` and `RULEOUT` change what later `MAYBES` / `REMEMBER` give.
- **Round trips:** each word is one call to the engine (~0.1-0.2 s on a quiet laptop); a search makes tens of
  calls, so the decisions add seconds, not minutes - measured in the replay (§6).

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
  - FIND: look round (body turns and `LOOK`), then the remembered spot, then the maybes nearest first (`GOTO.NEAR`
    50 cm, `CHECK`, `RULEOUT`), then the unseen floor and its edges, until found (drive to ~30 cm from it) or
    nothing is left (`not_found`).
  - WANDER n: for n seconds, go to free spots in the area, preferring floor not visited lately.
  - EXPLORE: go to `EDGES` until none are left, then stop.
- A sketch (not final wording):

```
TO FIND :thing
  IF LOOKROUND :thing [OUTPUT CLOSEIN :thing]
  IF NOT EMPTY? REMEMBER :thing [IF TRYSPOT REMEMBER :thing :thing [OUTPUT "found]]
  OUTPUT SEARCH :thing MAYBES :thing
END
```

## 6. When the Logo versions replace the engine skills

- **Replay:** `cq-drive --replay DIR` re-runs the recorded floor runs of FIND / WANDER / EXPLORE (Plans Z6-Z10) with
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

## 9. Open for the owner

1. **How the replay runs a Logo FIND (§6):** the tank's own Logo runner built for the laptop (recommended - one
   Logo, and the replay tests exactly what the tank runs) or replays only on the floor (no replay check).
2. The "+20 %" time allowance for the first Logo FIND (§6).
3. Anything in §4 to rename (the names follow the current words' style).

## 10. My calls (for the owner to check)
- The built-in procedures are protected; a child edits a copy (§5).
- `APPROACH "thing cm` as a new engine move for the close-in chase (§4).
- The words block like `FIND` today; the engine keeps the memory, Logo the decisions (§4.1).
- FIND keeps ending 7050 when not found; a `FIND?` form for programs that carry on (§5).
- The library is kept beside the child's program and does not use its limits (§5).
