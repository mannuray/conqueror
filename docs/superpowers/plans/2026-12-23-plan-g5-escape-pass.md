# Plan G5 — ESCAPE goes round the person Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When ESCAPE has no open run away and there is room, it drives an arc round the person (the person abeam, never under 50 cm pessimistic), checked every tick, then runs as today.

**Architecture:** `PersonWatch` learns the person's floor velocity; `SkillInput` carries it. `EscapeSkill` gains a `pass` state: a pure `pass_plan()` picks the radius, side and exit; a new `OrbitSkill` drives the arc with radius / bearing correction and the 1 s look-ahead abort; at the exit today's run and search follow. The bridge is unchanged.

**Tech Stack:** Python 3.12, uv, pytest, ruff, pyright strict (`ai-engine/`).

**Spec:** `docs/superpowers/specs/2026-11-08-10-people-games-design.md` (S4 correction 2026-12-23) and AI engine LLD §33 (approved 2026-12-23).

## Global Constraints

- `PASS_M` 0.50 m on the pessimistic measure (round `PersonWatch`'s spot, already at the reading less 2 sigma); `PASS_TOO_FAST` 0.20 m/s; `REACT_S` 1.0 s; `PASS_R_MAX` 1.2 m; `PASS_STEP_DEG` 15; `PASS_MAX_DEG` 180; `LOOK_S` 1.0 s; `PASS_AHEAD_DEG` 60; `PASS_MAX_S` 15 s; `VEL_US` 600 000.
- Abort when the predicted gap (centre distance − `body_half_w`) within `LOOK_S` is under `PASS_M` − 0.05, the bearing within 60° of ahead, the estimate's `d_m` under `PASS_M` − 0.10, unseen `LOST_S`, the wall rule, or `PASS_MAX_S`. An abort faces them and ends `NO_WAY` "no way past".
- One pass per ESCAPE. Every other word and every existing ESCAPE test unchanged. The bridge unchanged.
- Never weaken the keep-out, caught, the deadman or the child-play envelope.

## Review Focus

1. A person who walks into the arc mid-pass: the abort must come before the pessimistic gap goes under 40 cm (Task 3 test `test_escape_pass_aborts_when_they_step_into_the_arc`).
2. A pass whose arc runs into a wall or a box the map knows: never chosen (Task 2 `test_pass_plan_never_crosses_a_known_box`).
3. The camera pan clamp: with the person behind abeam, the pan saturates at 90° and the person can leave the view - it must abort as lost, not drive on blind (Task 3 `test_escape_pass_lost_aborts`).
4. Velocity from a still but noisy person must not read "too fast" (Task 1 `test_velocity_of_a_still_person_is_small`).
5. A pass that ends at the exit must clear the run's tried options so the run from the new pose is planned fresh (Task 3 `test_escape_pass_then_runs_and_searches`).

---

### Task 1: The person's velocity on the skill input

**Files:**
- Modify: `ai-engine/src/conqueror_ai/domain/person.py` (`PersonWatch`: `_spots` deque, `velocity`)
- Modify: `ai-engine/src/conqueror_ai/domain/drive/skill.py` (`SkillInput.person_vel`, `make_input(person_vel=None)`)
- Modify: `ai-engine/src/conqueror_ai/app/world.py` (fills `person_vel`)
- Test: `ai-engine/tests/test_person.py`, `ai-engine/tests/test_world.py`

**Interfaces:**
- Produces: `PersonWatch.velocity(now_us: int) -> tuple[float, float] | None` (m/s, room frame); `SkillInput.person_vel: XY | None = None`.

- [ ] **Step 1: failing tests** — `test_velocity_of_a_spot_moving_along_x` (spots from a pose at (0,0,0), a person box ranging 1.0 → 0.88 m straight ahead over 0.6 s in 0.1 s pictures: velocity ≈ (−0.2, 0) within 0.05); `test_velocity_needs_three_spots_over_0_3_s` (two spots → None); `test_velocity_of_a_still_person_is_small` (the distance reading alternating 1.00 / 1.02 m every picture: |v| < 0.05 m/s); `test_velocity_forgets_spots_older_than_0_6_s`; world: `test_the_input_carries_the_persons_velocity`.
- [ ] **Step 2: run, expect FAIL** (`uv run pytest tests/test_person.py tests/test_world.py -q`).
- [ ] **Step 3: implement** — `update` appends `(t_us, spot)` when a spot is set; `velocity` least-squares slope of x and y over spots within `VEL_US` of the newest, `None` under 3 spots or a time spread under 0.3 s; the restart rule clears `_spots`. World passes `person_vel=self.person.velocity(now)`.
- [ ] **Step 4: run, expect PASS**; ruff + pyright clean.
- [ ] **Step 5: commit** `feat(ai): the person's velocity on the skill input (Plan G5, AI engine LLD §33)`.

### Task 2: `pass_plan` — radius, side, exit

**Files:**
- Modify: `ai-engine/src/conqueror_ai/domain/drive/game_skills.py` (constants, `PassPlan`, `pass_plan`)
- Test: `ai-engine/tests/test_game_skills.py`

**Interfaces:**
- Consumes: Task 1's `person_vel`.
- Produces: `@dataclass(frozen=True) class PassPlan: centre: XY; r: float; side: int; arc_deg: float; exit: XYTh`; `pass_plan(lim: Limits, at: XYTh, centre: XY, vel: XY | None, costs: CostMaps, run_open: Callable[[XYTh], bool]) -> PassPlan | None`.

- [ ] **Step 1: failing tests** (cost maps from a `RoomMap` with seen marks, as `play` builds them):
  - `test_pass_plan_radius_keeps_50_cm_from_the_spot` (person spot 0.7 m ahead, still: `r - body_half_w >= 0.50`, `r == max(r_now, 0.50 + half_w)`);
  - `test_pass_plan_radius_grows_with_speed` (vel 0.15 m/s: r ≥ 0.50 + half_w + 0.15);
  - `test_pass_plan_too_fast_is_none` (0.25 m/s);
  - `test_pass_plan_too_wide_is_none` (r_now 1.3 m);
  - `test_pass_plan_left_first` (`run_open` true for any pose 45° round either side: side +1, arc_deg 45);
  - `test_pass_plan_goes_right_when_left_is_blocked` (a box on the left arc);
  - `test_pass_plan_never_crosses_a_known_box` (a box on both arcs before any exit: None);
  - `test_pass_plan_exit_is_the_first_open_point` (`run_open` only beyond 90° on the left: arc_deg 90).
- [ ] **Step 2: run, expect FAIL.**
- [ ] **Step 3: implement** `pass_plan` per LLD §33.2 steps 2-4: radius; for side in (+1, −1), k·15° up to 180°, arc points every 5 cm checked by `costs.base().dist_m ≥ body_half_w + keep_out_m`, inside the area, outline corners not lethal at the tangent heading; the exit pose's heading points away from the centre; pick the smaller arc (left on a tie).
- [ ] **Step 4: run, expect PASS**; lint.
- [ ] **Step 5: commit** `feat(ai): ESCAPE's pass plan - radius, side, exit (Plan G5, LLD §33)`.

### Task 3: `OrbitSkill` and the pass inside ESCAPE

**Files:**
- Modify: `ai-engine/src/conqueror_ai/domain/drive/game_skills.py` (`OrbitSkill`, `EscapeSkill` pass state)
- Modify: `ai-engine/tests/test_game_skills.py` (`play` passes `person_vel=walk` while the person exists)
- Test: `ai-engine/tests/test_game_skills.py`

**Interfaces:**
- Consumes: Task 2's `pass_plan`, `PassPlan`; Task 1's `person_vel`.
- Produces: `OrbitSkill(lim, plan: PassPlan)` with `tick(now_s, inp) -> SkillOut` (result DONE at the exit, NO_WAY on abort with `detail` naming why); `EscapeSkill.state == "pass"` while passing.

- [ ] **Step 1: failing tests** (`play`, `seen_marks` walls to corner the tank):
  - `test_escape_cornered_goes_round_them` (tank in a corner facing out, person 0.7 m ahead, open floor beside the person: some tick in state `pass`, the pessimistic gap never under 0.50 − 0.05 during it, then forward motion away, result DONE or LOST from the search - not NO_WAY "no way to run");
  - `test_escape_pass_keeps_them_abeam` (bearing within 90 ± 30° of the heading on every forward pass tick);
  - `test_escape_pass_then_runs_and_searches` (states go pass → run → search);
  - `test_escape_no_room_to_pass_is_no_way` (existing ring test variant with no gap: NO_WAY, never forward);
  - `test_escape_too_near_to_pass_is_no_way` (person 0.45 m pessimistic);
  - `test_escape_fast_crawler_no_pass` (walk 0.3 m/s sideways: NO_WAY, no `pass` state);
  - `test_escape_pass_aborts_when_they_step_into_the_arc` (person starts walking at 0.25 m/s into the arc 1 s into the pass: NO_WAY "no way past", the true front gap never under 0.40 + 0.20);
  - `test_escape_pass_aborts_when_they_move_ahead`;
  - `test_escape_pass_lost_aborts` (hidden from 1 s into the pass);
  - `test_escape_passes_once` (after an abort no second pass state);
  - existing ESCAPE tests unchanged and green.
- [ ] **Step 2: run, expect FAIL.**
- [ ] **Step 3: implement** — in `_start_run`, when no open option: `pass_plan(...)` with `run_open` = "`_run_spot` from that pose is not None" (a pure variant taking the pose); a plan → state `pass`: spin to the tangent (`_spin_to`), then `OrbitSkill` ticks: `v = lim.v_min_cms`, `w = deg(v/r) * side + k_r*(r_meas - r)*side + k_b*(side*90 - bearing)` capped at `lim.spin_dps`, camera `_cam_to(at, ESCAPE_PAN_DEG)`; abort checks per Global Constraints (prediction: tank on its arc at the commanded v/w, person straight at `person_vel`, sampled every 0.1 s over `LOOK_S`); DONE at `arc_deg` → `_tried.clear()`, `_start_run`; abort → halt, a `FaceSkill`, end NO_WAY "no way past". `_passed` set at the plan.
- [ ] **Step 4: run, expect PASS** (`uv run pytest tests/test_game_skills.py -q`); lint.
- [ ] **Step 5: commit** `feat(ai): ESCAPE goes round the person (Plan G5, AI engine LLD §33)`.

### Task 4: Docs and the full suite

- [ ] LLD §33.7 "As built" (files, tests, gains `k_r` / `k_b` chosen, rulings), design-notes §311 "built" line, CLAUDE.md (plan list, order section: "built; floor check with an adult pending").
- [ ] `cd ai-engine && uv run pytest -q -p no:cacheprovider` on a quiet laptop → all pass.
- [ ] commit `docs: Plan G5 as built (AI engine LLD §33.7, design-notes §311)`.

### Task 5: Floor check (owner, an adult as the person)

Ask "stand or floor?" first; memory and load check (§310). `ESCAPE "person 80` with the tank in a corner and the adult 70-80 cm out, then the adult stepping into the arc. Pass: goes round never nearer than ~70 cm real, the adult's step aborts it facing them, no 7052 / caught surprises.
