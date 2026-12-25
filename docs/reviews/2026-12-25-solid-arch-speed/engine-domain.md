# Review: AI engine pure domain (`ai-engine/src/conqueror_ai/domain`, incl. `drive/`)

**Verdict.** The domain layer is in good shape. It is pure, the `Skill` protocol is one interface, the cost maps are memoised per snapshot, and the footprint and A* code are vectorised. Speed is not a problem at 10-20 Hz, apart from three spots: one per-picture inefficiency (about a third of `Seeing.see`), one cache key that defeats itself, and one ESCAPE tick that can stall for about 2 s. I found one gap at the safety layer: the game skills ignore `map_ok`. The SOLID debt sits in mode or state strings: the game words are missing on `/ai`, `EscapeSkill`'s phases are untyped, and `debug()` is an untyped dict contract.

All timings below were taken on this laptop while it was loaded (load average 4.5-13), so read them as upper bounds. Routes were timed on a map whose start is not boxed in.

## Findings

**S1 - safety (medium). Game skills drive on stale input.** `drive/game_skills.py:357, 482, 637, 959` (the `tick` of Face, Orbit, Escape and Follow): none of them reads `inp.map_ok`. `app/runner.py:84` still ticks when `perception.state` is not None and only passes `map_ok=False`.
- The other drive code stops at once (RouteFollower's `see()`, moves' `clock.seeing`, LLD §30.1: "stop at once, give up after 2 s").
- **Scenario:** telemetry freezes at the engine (the busy-laptop case behind 7066/7052).
  - `_back` keeps sending -30 cm/s against a frozen pose until `Progress.stuck` fires (`WALL_START_S`, 1 s).
  - Then a turn runs on the frozen heading for about another second.
  - `Sight`'s lost timer does not count while spinning.
- The result is about 2 s of blind commands, and the deadman never fires because commands keep flowing. The bridge's keep-out and the Uno's checks are still underneath.
- **Fix:** in `_Base._clock`, apply the same rule: halt on `not inp.map_ok` and end `STALE` after 2 s. Size S. Confirmed by reading.

**P1 - speed. `depth_tilt_deg` uses numpy's masked-array median.** `depth.py:63`: `np.nanmedian` on small rows drops into `ma.median` → full `argsort`.
- Measured with cProfile: about 8 ms of 20-24 ms per VGA picture.
- Other per-picture waste:
  - `cam.ray_norms()` (`camera.py:316`, 1.3-1.7 ms) is constant per calibration but recomputed on every call.
  - `DepthScaler.fit` (`depth.py:125-130`) masks all 307k pixels before thinning.
  - `unit_rays` (about 2 ms) is rebuilt every picture.
- **Fix:** sort the rows (NaN sorts last) and index the middle by the valid count. Slice by stride first. Cache `ray_norms` in `LensTables`.
- Expected: roughly 22 → about 10 ms per picture. At 15-20 pictures/s that frees about 0.2 of a core and reduces how long the worker thread holds the GIL. Size S. Measured.

**P2 - speed. The floor-depth cache is keyed on pan, which it does not depend on.** `camera.py:291`. The key is `(pan, tilt, tilt_fix)`.
- I checked that `_floor_depths` is the same at pan 0 and pan 47 with a different pose: maximum difference 1.8e-12 (measured). Only pitch matters (`right[2]=0`).
- Every new pan angle therefore misses and costs about 4-5 ms (measured: `see` takes 25-27 ms while panning against 20-22 ms still).
- The cache keeps 16 entries and evicts oldest-inserted first, not least-recently-used (`camera.py:62`). The games step the camera every 3° (`PERSON_PAN_STEP_DEG`) across ±90°, so the cache thrashes.
- **Fix:** key on `round(real_tilt_deg(), 2)` and make eviction least-recently-used. Size S. Measured.

**P3 - speed. A route with no way searches the whole grid, and ESCAPE can ask for 120 of them in one tick.** `drive/route.py:106-178`; `game_skills.py:114` (`pass_plan`), `:757` (`_opens`), `:842` (`_run_spot`).
- Measured costs: a found route takes 0.4-0.8 ms. A "no way" route takes about 13 ms, while `reachable()` (connected components) takes 0.07 ms.
- `pass_plan` calls `run_open` (5 routes) at up to 12 exits on each side.
- Measured `pass_plan`:
  - 53-72 ms when the routes are found but rejected.
  - **1.8 s** when every run spot is open but walled off (contrived, but corners make it possible).
- During that tick, `runner` awaits the thread and no DRIVE goes out, so the bridge's 300 ms deadman stops the tank. That is safe, but the game freezes straight after the back-off.
- The same cost hits `RouteFollower._drive` every tick for `NO_ROUTE_S`, and `Candidates.next(limit=None)`. Each of those calls also builds an `ignoring` CostMap plus its grid (about 2 ms), and with more than 8 candidates the bounded cache (`costmaps.py:83`) evicts and rebuilds them.
- **Fix:** memoise the component labels on the cost map (`cost.memo`). Make `route()` return None at once when the goal's component (or every open cell within `near_m`) differs from the start's, keeping the start cell open as today. Size S-M. Measured.

**A1 - architecture/SOLID. `/ai` says "I'm exploring the room." during FACE, ESCAPE, FOLLOW and the engine moves.** `thinking.py:42-58` and `why_lines` `:101-140` switch only on `"find"` and `"setxy"`; everything else falls into `else`. `app/word_session.py:113` passes `call.skill` (`"escape"`, …) as the word.
- The engine-side fall-through is confirmed by reading; that the page shows it is plausible (I did not check the page).
- **Fix:** a table from word to (state, mood, sentence, phase sentences), with a neutral default ("I'm busy"). The game skills' phases would feed it once they are typed (A2). Size S-M.

**A2 - SOLID. `EscapeSkill` is a string state machine with about 25 fields, each valid in only one phase.** `game_skills.py:611-655`.
- States are raw strings (`"start"`, `"watch"`, `"back"`, `"turn"`, `"run"`, `"pass"`, `"search"`); `_Base.state` and FACE / ORBIT / FOLLOW use raw strings as well. Elsewhere the code uses the `Phase` / `RoamState` StrEnums (`phases.py`).
- The many `raise Broken("self._x unset")` guards show that fields belong to phases, not to the skill.
- **Fix:** phase objects that own their fields. For example, a `RunTry` holds `_spot`, `_run`, `_try_from`, `_try_t0`, `_try_s`, `_try_fwd`; a `Pass` holds `_plan`, `_pass_th`, `_orbit`. Each phase's `tick` returns (out, next phase), and an `EscapePhase` StrEnum goes in `phases.py` for thinking and the logs.
- This is a design split, not the file-size point already reported. Size M. Confirmed.

**A3 - architecture. `Skill.debug()` is an untyped contract with four readers.** `skill.py:84` returns `dict[str, object]`. Its keys (`route`, `dest`, `pending`, `ruled_out`, `check`, `looked`, `state`) are read by `map_view.py:89-107`, `thinking.py:110-135`, `decisions.jsonl` and replay.
- A renamed key silently blanks the ROOM tab or the Why? lines; pyright cannot see it.
- **Fix:** a frozen `SkillNotes` dataclass with optional fields, serialised once for the log. Size M. Confirmed.

**A4 - architecture. Grid geometry is copied about 10 times.** `floor((xy + half)/cell)` and the cell centres appear in:
- `RoomMap.cells` / `is_blocked` / `_near` / `body_over`;
- `CostMap.cell_of` / `cells` / `marks_within` / `centre`;
- `RouteGrid.of` / `centre`;
- `trusted._strip`.

On top of that, three more grids use origin 0 with no half-offset: `LookedFloor` (30 cm), `VisitLog`, `ExploreGoal`.
- **Consequence:** a bigger home or a map window that follows the tank touches every copy. The 30 cm cells do not line up with the 10 cm route cells.
- **Fix:** one `Grid` value object (`n`, `cell_m`, `origin`, `to_cell`, `centre`, `cells_of`, `coarsen(k)`). Size M. Confirmed.
- Nit: `trusted.py:17` says "cells are 10 cm" (they are 5 cm), and its docstring still claims to cover ESCAPE's backing.

**A5 - architecture. `RoamSkill` switches on the `mode` string.** `roam.py:156` plus about 12 `self.mode == "find"` branches; the `follower` constructor argument is valid only for `"point"`.
- LLD §31.5 already plans to delete find / wander / explore once the Logo library is accepted, and to keep `"point"`.
- **Recommendation:** do not split now. When §31.5 lands, give SETXY / GOTO their own small class (RouteFollower plus the edge-candidate note) instead of a `RoamSkill` with one mode. Until then, every FIND fix runs through the wander path. Size M at deletion time.

**A6 - architecture (small). The same knowledge is written in several places.**
- The `"ball:"` rule appears in 5 modules (`balls.py:171`, `objects.py:328-333`, `drive/goal.py:22-24`, `feed.py:27`, `detectors.py:40-44`) with two meanings: `objects._is_ball` excludes YOLO-World's "ball", `goal.is_ball` includes it. One `thing_names` module would fix it.
- The bridge's game numbers are hand copies: `RUN_GAP_S`=`kRunGapMs`, `BLIND_TURN_M`=`kBlindTurnCm`, `TURN_FROM_M`=`kTurnCm`, `PASS_AHEAD_DEG`=`kAheadDeg`, `CONFIRM_PICS`=`kConfirmPics`. They all match today, but no test pins them. Add a test that parses `game_mode.h` / `keep_out.h`.
- `RouteFollower.end(result: str | Result)` (`route_follower.py:168`) and `_Move._end(word: str)` take string literals and convert with `Result(result)`, so a typo raises during a run instead of failing pyright. Type them as `Result`.
- Size S. Confirmed.

## Matters of taste (not defects)
- `SkillInput` mixes find-only fields (`fix`, `maybes`, `fresh`, `glimpses`) and game-only fields (`person`, `person_vel`). Optional `FindView` / `PersonView` sub-records would make each skill's needs clear.
- Five near-copies of the skill "core" (cmd, ramp clock, halt/end, camera pan stepping): `_Base`, `_Move`, `RouteFollower`, `ChaseSkill`, `RoamSkill`. There are also three no-progress rules (`Progress`, `ProgressWatch`, the patience in `RouteFollower`). One composed `SkillCore` would help.
- `domain/` also holds wire and presentation code: `http.py`, `mjpeg.py`, `feed.py`, `map_view.py`, `thinking.py`. It is pure, but a `codecs` / `presentation` subpackage would keep `domain` meaning the model.
- The chase builds a new `ignoring` CostMap and grid every tick (cache key at 1 cm), about 6 ms a tick with `choose`. Rounding the key to the 5 cm cell would reuse it. This does not matter today.

## What does not matter at these rates (measured)
CostMap build 0.4 ms, RouteGrid 1.2 ms, snapshot 0.1 ms, `same_layers` 0.03 ms, `update_picture` 1.5 ms, `planner.choose` 2.7-4.8 ms. The tracker and PersonWatch handle only a handful of things. Leave all of these alone.

## What is good here
- Cost maps are built once per snapshot and reused while the map layers are unchanged. The flat, padded A* code and the vectorised footprint `gaps` / `world_all` are the right design.
- There is one `Skill` protocol with fixed `Result`s, and `make_input` feeds both the run and the sims; together with `decisions.jsonl` / replay, everything can be replayed.
- `LensTables` is a thread-safe cache tied to the calibration it belongs to.
- The safety rules hold in code: FOLLOW never nearer than 30 cm; ESCAPE's pass is checked every tick (`_room`, `_closing`, `PASS_CONFIRM`); the sonar `clear_m` end; skills stop in `finally`.

Scratch timing scripts: `/private/tmp/claude-501/s/542561350626/scratchpad/bench.py`, `/private/tmp/claude-501/s/542561350626/scratchpad/bench2.py`, `/private/tmp/claude-501/s/542561350626/scratchpad/bench3.py`, `/private/tmp/claude-501/s/542561350626/scratchpad/bench4.py`.