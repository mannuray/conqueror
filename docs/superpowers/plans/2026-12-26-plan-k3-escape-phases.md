# Plan K3 — ESCAPE in phases (Spec 14 item 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `EscapeSkill` becomes a skill that hands each tick to one phase object owning its own fields, in its own
module, with typed state words for all four game skills - and drives exactly as before.

**Architecture:** A trace pin written first records ESCAPE's every tick (state, command, camera, result) over the
existing scenarios. Then the state words become StrEnums (same strings), ESCAPE moves to `domain/drive/escape.py`
unchanged, and its phases are cut out one by one into `Step` objects, the pin unchanged after each.

**Tech Stack:** Python 3.12 (uv), pytest, ruff, pyright strict; the pre-commit size check (≤ 4 parameters, `self`
not counted; complexity ≤ 10).

**Spec:** `docs/superpowers/specs/2026-12-25-14-structure-design.md` item 3, designed in AI engine LLD §39
(`docs/lld/ai-engine-lld.md`). Review source: `docs/reviews/2026-12-25-solid-arch-speed/engine-domain.md` A2
(and A5, left out - LLD §39.1).

## Global Constraints

- Pure refactor: no decision, number, order or command changes; the tank's safety rules for ESCAPE (S4 never
  towards them, the pass never under PASS_M, checked every tick; RUN_MAX_S forward time in the bridge's 3 s;
  never its route's backing recovery) stay exactly where they act. Spec 14 §1: no rewrite for style.
- The state strings stay (`"start"`, `"watch"`, `"back"`, `"turn"`, `"run"`, `"pass"`, `"search"`, `"done"`,
  `"failed"`; FACE `"look"` / `"watch"` / `"turn"`; ORBIT `"pass"`; FOLLOW `"near"` / `"watch"` / `"follow"`): the logs,
  `decisions.jsonl`, the replay and the tests read them.
- `tests/test_escape_pin.py` (Task 1) passes unchanged after every task.
- `RoamSkill` is not touched (LLD §39.1).
- No new `scripts/size_allow.txt` entries; every new method ≤ 4 parameters and complexity ≤ 10.
- Commits: Conventional Commits, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; never
  `--no-verify`.
- Worktree: link `ai-engine/models` to the main checkout's; never link main's `.venv`; `./tools/sim/build_runner.sh`.

## Review Focus

1. **A stale map in any phase:** the inner skill driving now (FACE while watching or searching, the route while
   running, the orbit while passing) still gets the stale ticks, so it stops and keeps time as today. Pinned in
   Task 4 (`test_a_stale_map_reaches_the_inner_skill_in_each_phase`).
2. **Same-tick chains:** backed far enough → the next run try → its first turn command, one tick; a dropped try
   → the next try's turn, one tick. The pin's per-tick trace catches an extra standing tick.
3. **What lasts across phases:** the forward time summed over tries, the options tried, the pass once per
   ESCAPE, the tries reset after a pass - in `Runs`, never in a phase. Pinned by
   `test_escape_run_max_counts_over_tries`, `test_escape_pass_happens_once`,
   `test_escape_pass_then_runs_and_searches` and the pin.
4. **Cancel in any phase** ends with STOP and `failed`. Pinned in Task 4 (`test_cancel_in_each_phase_stops`).
5. **The run's first camera** (ahead, `drive_tilt_deg`) is sent once with the first turn command of a try, as
   today. Pinned by `test_escape_camera_looks_ahead_on_the_run`, `test_escape_turns_its_back_itself` and the pin.

---

### Task 0: Baseline

- [ ] **Step 0:** `git worktree add ../wt/k3 -b plan-k3-escape-phases`; models link; `./tools/sim/build_runner.sh`.
- [ ] **Step 1:** `cd ai-engine && uv run pytest -q -p no:cacheprovider > ../.superpowers/k3-baseline.txt 2>&1` —
  Expected: `1662 passed, 1 skipped` (timing flakes named, re-run alone).

---

### Task 1: Pin ESCAPE's trace

**Files:** Create `ai-engine/tests/test_escape_pin.py`.

**Interfaces:** Consumes `play()` and the scenario helpers of `tests/test_game_skills.py` (`at_bearing`,
`AHEAD_06`, `CORNER`, `straight_away_only`, ...) and `EscapeSkill` from `domain/drive/game_skills.py` (Task 3
changes this one import to `domain/drive/escape.py`).

- [ ] **Step 1:** One parametrised test `test_the_escape_trace_is_pinned[name]`, one case per scenario of these
  `test_game_skills.py` tests (the same `play()` arguments and monkeypatches): backs_off_at_once, near_still_backs_off,
  wall_ends_the_back_off, runs_straight_away_when_open, runs_sideways_when_behind_is_blocked, search_lost,
  no_open_way_is_no_way, unseen_never_starts, watches_until_near, tries_a_shorter_run,
  drops_a_run_that_never_drives, three_tries_then_no_way, run_max_counts_over_tries,
  never_drives_forward_with_the_person_ahead, run_never_backs_in_its_route_recovery, cornered_goes_round_them,
  pass_lost_stops_driving, passes_a_long_way_round, run_try_interrupted_by_a_stale_gap_is_not_dropped. Each case
  asserts `(result, detail, groups(states), len(states), sha256(trace))` equal a literal in `PINS`, where the
  trace is every tick's `(state, round(v, 4), round(w, 4), cam rounded to 4 or None)`.
- [ ] **Step 2:** Fill `PINS` from the base commit; run three times — Expected: PASS each time (deterministic:
  `play()` is a pure sim). It passes on the base commit by design; the ledger says so.
- [ ] **Step 3: Commit** — `test(ai): pin ESCAPE's trace (Plan K3 guard)`

---

### Task 2: Typed state words for the game skills

**Files:** Modify `domain/drive/phases.py`, `domain/drive/game_skills.py` (every `self.state = "..."` and
`self.state == "..."`). Test: `ai-engine/tests/test_game_skills.py`.

**Interfaces:** Produces `EscapePhase(StrEnum)`: START, WATCH, BACK, TURN, RUN, PASS, SEARCH, DONE, FAILED;
`FaceState`: START, LOOK, WATCH, TURN, DONE, FAILED; `OrbitState`: START, PASS, DONE, FAILED; `FollowState`:
START, NEAR, WATCH, FOLLOW, DONE, FAILED - each value the lower-case word. `_Base.state: str` stays typed `str` (each
skill assigns its own enum; `_Base._end` assigns the DONE / FAILED string, equal to every enum's).

- [ ] **Step 1:** `test_the_game_state_words_are_todays_strings` - each enum's values equal the literal list
  above. Run — Expected: FAIL (no `EscapePhase`).
- [ ] **Step 2:** Add the enums; replace the string literals in `game_skills.py`.
- [ ] **Step 3:** `uv run pytest -q tests/test_game_skills.py tests/test_escape_pin.py tests/test_serve_game.py`
  — Expected: PASS.
- [ ] **Step 4: Commit** — `refactor(ai): the game skills' state words as StrEnums`

---

### Task 3: ESCAPE in its own module, unchanged

**Files:** Create `domain/drive/escape.py` (move `EscapeSkill` and `Progress` - ESCAPE's only user of it -
verbatim); modify `game_skills.py` (remove them), `app/game_serve.py` (import), the tests' imports
(`test_game_skills.py`, `test_serve_game.py`, `test_escape_pin.py`).

- [ ] **Step 1:** `uv run pytest -q tests/test_game_skills.py tests/test_escape_pin.py tests/test_serve_game.py && uv run pyright`
  — Expected: PASS, 0 errors (a pure move; no RED step - the ledger says so).
- [ ] **Step 2: Commit** — `refactor(ai): ESCAPE in its own module (escape.py)`

---

### Task 4: The phase objects

**Files:** Modify `domain/drive/escape.py`. Test: `ai-engine/tests/test_escape.py` (new).

**Interfaces:** Produces, in `escape.py`:
- `@dataclass class Runs`: `tried: set[tuple[float, float]]`, `tries: int`, `ran: bool`, `fwd_used_s: float`,
  `run_prev_s: float | None`, `passed: bool`, `pass_failed: bool` (today's fields of those names).
- `class Step(Protocol)`: `name: EscapePhase`; `tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp:
  SkillInput) -> SkillOut`; `inner(self) -> list[_Ticks]`.
- Phase classes `Start(start_s)`, `Watch(face)`, `Back(origin)`, `RunTry(spot, cam, run, try_from, try_t0,
  try_s, try_fwd)` (name TURN while `run is None`, then RUN; `dropped(esc) -> bool`), `Pass(plan, pass_th,
  orbit)`, `Search(th, face)` - each `tick` is today's `_start` / `_watching` / `_back` / `_turning` + `_running`
  / `_passing` / `_search` body, reading its own fields and `esc.runs`.
- `EscapeSkill`: `runs: Runs`, `phase: Step`, `go(step: Step, now_s, at, inp) -> SkillOut` (sets `phase` and
  `state = step.name`, ticks it); `_inner()` returns `self.phase.inner()`; `tick` = `_clock`, the progress note
  (not in START), then `self.phase.tick(self, now_s, at, inp)`. The cross-phase decisions stay methods:
  `near`, `to_back`, `start_run`, `pass_plan`, `opens`, `run_spot`, `away_all_the_way`, `behind`, `to_search`.
  `debug()` keeps `{"state", "person", "unseen_s", "ran"}`.

- [ ] **Step 1: Failing tests** in `tests/test_escape.py`:
  `test_a_stale_map_reaches_the_inner_skill_in_each_phase` (drive ESCAPE into WATCH, RUN, PASS and SEARCH with the
  `test_game_skills.py` scenarios; at each, one tick with `map_ok=False` - the phase's inner skill's clock
  advanced, the out STOP), `test_cancel_in_each_phase_stops` (cancel at each of START, WATCH, BACK, TURN, RUN,
  PASS, SEARCH: STOP, `state == "failed"`), `test_no_unset_field_guards` (no `raise Broken("self._` in
  `escape.py`'s source). Run — Expected: the guard test FAILS (seven of them today); the others pass on today's
  code (they pin Focus 1 and 4 through the change; the ledger says so).
- [ ] **Step 2:** Cut out one phase per commit-sized step, in this order, running `tests/test_escape_pin.py
  tests/test_game_skills.py tests/test_escape.py` after each: SEARCH, PASS, RUN / TURN (`RunTry`), BACK, WATCH,
  START. `skill._tried` in `test_game_skills.py:462` becomes `skill.runs.tried`.
- [ ] **Step 3:** `uv run pytest -q tests/test_escape.py tests/test_escape_pin.py tests/test_game_skills.py tests/test_serve_game.py tests/test_runner.py && uv run pyright`
  — Expected: PASS; 0 errors.
- [ ] **Step 4: Commit(s)** — `refactor(ai): ESCAPE's phases own their fields (Step objects)`

---

### Task 5: Clean-up, full checks, as-built docs

**Files:** `scripts/size_allow.txt` (removals only), `docs/lld/ai-engine-lld.md` §39.6, `docs/design-notes.md`
§322, `CLAUDE.md`.

- [ ] **Step 1:** `python3 scripts/size_check.py` exits 0; the removal loop over the allow-list lines of
  `game_skills.py` and `escape.py` (K1's loop: remove, re-run, keep out if it still passes).
- [ ] **Step 2:** Full engine suite, ruff, ruff format, pyright — Expected: the baseline plus the new tests.
- [ ] **Step 3:** Write §39.6 As built and §322's as-built line; commit `docs: Plan K3 as built`.

---

**Tank check after merge:** none required (no decision, number or command changes; the pin shows the same ticks);
the pending ESCAPE floor check with an adult (Plan G5) runs the merged code.
