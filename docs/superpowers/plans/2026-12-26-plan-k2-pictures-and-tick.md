# Plan K2 — Pictures and the tick: `TickGate`, `PictureBoard`, one gated picture (Spec 14 item 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `Perception` keeps the picture loop; a `TickGate` owns the tick lock; the sim plugs in through the same
`PictureBoard`, `TickGate` and one `World.after_gate` entry instead of copies; teach goes to `Models` directly;
the run-book writes leave `World`.

**Architecture:** Two small shared classes (`TickGate`, `PictureBoard`) replace what `Perception` and
`SimPerception` each carry. `World` gets one entry for a gated picture (`GatedPicture`), built by `on_picture` for
real pictures and by a sim adapter for simulated ones; its run-book writes move into a `RunBookWriter`. A pin test
written first holds the sim path's numbers through every task.

**Tech Stack:** Python 3.12 (uv), pytest + pytest-asyncio, ruff, pyright strict; the pre-commit size check
(≤ 4 parameters, `self` not counted).

**Spec:** `docs/superpowers/specs/2026-12-25-14-structure-design.md` item 2, designed in AI engine LLD §38
(`docs/lld/ai-engine-lld.md`). Review sources: `docs/reviews/2026-12-25-solid-arch-speed/engine-app-adapters.md`
F5, F6; `docs/reviews/2026-12-25-solid-arch-speed/system-fit.md` F6.

## Global Constraints

- Pure refactor: no change to any safety rule, the wire, a timing constant (`GUARD_POLL_S`, `TICK_S`,
  `PICTURE_WAIT_S`, the staleness limits) or a skill's decisions. Spec 14 §1: no rewrite for style.
- `tests/test_sim_pin.py` (Task 1) passes unchanged after every task.
- Out of scope (LLD §38.1): the virtual clock (item 6), a runner-published book snapshot (F6's second half),
  PageHub's two-step construction (F9), splitting the goal / cost cache / person watch out of `World`,
  `ObjectPipeline.on_sim`.
- No new entries in `scripts/size_allow.txt`; every new method ≤ 4 parameters.
- Names: "gate" alone is the picture gate (`map_run.gate`); the tick's is `TickGate`; `BridgeClock` stays the
  bridge's (`adapters/bridge_ws.py`).
- Commits: Conventional Commits, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; never `--no-verify`.
- Worktree: link `ai-engine/models` to the main checkout's; never link main's `.venv` (the package is installed from
  its own path - the worktree builds its own, ~800 MB); run `./tools/sim/build_runner.sh` once.
- A test that starts a root (serve, the sim, cq-drive) stubs the model start or the sim run to raise from its first
  RED run (K1: unstubbed, the run before the change loads the real models or runs the sim for ever).

## Review Focus

1. **The game's person stream timing:** listeners fire right after the World took a picture, before seeing - never
   after `post`. Pinned in Task 3 (`test_went_in_calls_the_listeners_without_waking_the_reader`) and by
   `tests/test_perception.py` as it stands.
2. **The sim's person estimate:** the sim updates the person only on a used picture, with no boxes; a turning or
   camera-moving sim picture must leave it untouched. Pinned in Task 5
   (`test_a_turning_sim_picture_leaves_the_person_alone`) and by the pin test.
3. **A hung tick:** loop code waiting at `TickGate.between()` never blocks the loop; the home's last save does not
   wait for a hung tick. Pinned by `tests/test_tick_gate.py` (moved to the class in Task 2), especially
   `test_the_last_save_does_not_wait_for_a_hung_tick`.
4. **A teach in the sim and on the tank:** the tank's teach prepares / switches / discards on the `Models`; the
   sim's teach completes with the no-op. Pinned in Task 4.
5. **Late-swapped references:** `World.around` swaps `map_run`, `load_home` swaps `room` and `memory`,
   `skill_clock` is set after construction - the writer and the sim adapter read them per call. Pinned in Task 6
   (`test_the_writer_follows_a_clock_set_later`) and by `tests/test_map_app.py` (cq-map uses `World.around`).

---

### Task 0: Baseline

**Files:** none.

- [ ] **Step 0: Worktree** — `git worktree add ../wt/k2 -b plan-k2-pictures-and-tick` from main;
  `ln -s <main checkout>/ai-engine/models ../wt/k2/ai-engine/models`; `./tools/sim/build_runner.sh`;
  `mkdir -p .superpowers`.
- [ ] **Step 1: K1's pending sim round, on main, if the laptop is quiet** — `uptime`; with the load under 2 run the
  `tools/sim/compare.py` round as `docs/superpowers/plans/2026-12-08-plan-s1-sim.md` gives it and keep the result
  in `.superpowers/k2-compare-main.txt`. Busy laptop: write "pending (load N)" in the ledger and go on; Task 1's pin
  is this plan's gate.
- [ ] **Step 2: Full engine suite on the base commit**

Run: `cd ai-engine && uv run pytest -q -p no:cacheprovider > ../.superpowers/k2-baseline.txt 2>&1; tail -3 ../.superpowers/k2-baseline.txt`
Expected: `1644 passed, 1 skipped` (timing tests that fail under load are named in the ledger and re-run alone).

---

### Task 1: Pin the sim path

**Files:**
- Create: `ai-engine/tests/test_sim_pin.py`

**Interfaces:**
- Consumes: `SimWorld(spec, start, thing, seed)`, `SimWorld.set_cmd(cmd, now_s)`, `set_cam(pan_right_deg, tilt_deg,
  now_s)`, `step(now_s) -> SimPicture`; `World.on_sim(pic)` today (Task 5 changes the call to
  `sim_picture_in(world, pic)` - the only edit this file ever gets); the helpers `world()` / `sim()` style of
  `tests/test_world_sim.py`.

- [ ] **Step 1: Write the pin** — `test_the_sim_path_is_pinned`: a room with one box and the ball
  (`RoomSpec("pin", [Box(0.8, -0.3, 1.0, 0.3, 0.0, 0.08)], (-2.5, -2.5, 2.5, 2.5), [Thing("ball", 1.2, 0.6)],
  [Start(0.0, 0.0, 0.0)], None)`), `w.skill_clock` on a list the test advances, `w.book.start(1)`,
  `w.book.look_for = "ball"`, `w.book.area = (0.0, 0.0, 1.0)`; 40 steps of 0.1 s: steps 0-9 still, 10-14 a turn
  (`set_cmd(Command(0.0, 60.0), t)`), 15-19 a camera sweep (`set_cam(30.0, 0.0, t)`), 20-29 between words driving
  slowly, then `w.start_word("ball")` and 30-39 during the word. After the run, a `digest(w)` dict of: sorted
  rounded maybe spots, glimpse count, sorted visit values, looked cell count, `outside` record, recent sightings
  count at the last `t_us`, `room.low.sum()`, `room.high.sum()`, `room.seen.sum()` (rounded to 6 places),
  `_person_us`, the person estimate (rounded) or None, and `w.input(4.0, 4.0, True).fix` (rounded) or None. Assert it
  equals a literal dict (`PIN`) in the file.
- [ ] **Step 2: Fill `PIN` from the base commit** — run once printing `digest(w)`, paste it as `PIN`. It passes on the
  base commit by design (a pin, not a RED); the ledger says so.
- [ ] **Step 3: Run it three times** — `uv run pytest -q tests/test_sim_pin.py --count 3` or three plain runs.
  Expected: PASS each time (no clock is read: `SimWorld` is deterministic).
- [ ] **Step 4: Commit** — `test(ai): pin the sim path's numbers (Plan K2 guard)`

---

### Task 2: `TickGate` owns the tick lock

**Files:**
- Modify: `ai-engine/src/conqueror_ai/app/tick_gate.py` (function `tick_gate` → class `TickGate`)
- Modify: `app/serve.py:138-160`, `app/drive.py:223-251`, `app/runner.py:53-80`, `app/word_session.py:76-87, 209`,
  `app/asker.py:80-88, 194, 204`, `app/word_questions.py:92-99`, `app/home.py:89-94, 148`, `app/perception.py:110-128`,
  `app/sim_serve.py:139-153`
- Test: `ai-engine/tests/test_tick_gate.py`, and the lock users in `tests/test_perception.py`, `tests/test_runner.py`,
  `tests/test_home_keeper.py`, `tests/test_word_questions.py`, `tests/test_serve.py`

**Interfaces:**
- Produces: `class TickGate` with `between(self) -> AbstractAsyncContextManager[None]` (today's `tick_gate` body,
  `GUARD_POLL_S` unchanged) and `ticking(self) -> AbstractContextManager[None]` (a plain `with` on the lock, for the
  runner's worker thread). Every `tick_lock: threading.Lock` parameter becomes `gate: TickGate`;
  `Perception.guard(gate: TickGate)`, `SimPerception.guard(gate: TickGate)`; `copy_book(book, gate)`. Perception
  and SimPerception start with their own `TickGate()` (the `None` case goes).

- [ ] **Step 1: Failing tests** — in `tests/test_tick_gate.py`: `test_ticking_in_a_thread_holds_between_off_without_blocking_the_loop`
  (a thread in `gate.ticking()` for 0.2 s; on the loop `async with gate.between()` waits; a loop task meanwhile
  counts ≥ 50 sleeps of 0.002 s) and `test_no_app_file_but_tick_gate_makes_a_lock` (no `threading.Lock(` in
  `src/conqueror_ai/app/*.py` except `tick_gate.py`). Move the file's existing tests onto `TickGate` (their names
  stay).
- [ ] **Step 2: Run** `uv run pytest -q tests/test_tick_gate.py` — Expected: FAIL (`TickGate` missing).
- [ ] **Step 3: Write `TickGate`; replace every raw lock and `tick_gate(...)` call; `SkillRunner._tick` uses
  `with self.gate.ticking():`.**
- [ ] **Step 4: Run** `uv run pytest -q tests/test_tick_gate.py tests/test_perception.py tests/test_runner.py tests/test_home_keeper.py tests/test_word_questions.py tests/test_serve.py tests/test_sim_pin.py`
  — Expected: PASS.
- [ ] **Step 5: Commit** — `refactor(ai): TickGate owns the tick lock (Spec 14 item 2)`

---

### Task 3: `PictureBoard`

**Files:**
- Create: `ai-engine/src/conqueror_ai/app/picture_board.py`
- Modify: `app/perception.py:108-190, 217-221` (the handshake, the listeners), `app/sim_serve.py:137-180`
- Test: `ai-engine/tests/test_picture_board.py`

**Interfaces:**
- Produces: `class PictureBoard` with `listen(fn: Callable[[], None]) -> None`, `went_in() -> None` (calls the
  listeners; does not wake the reader), `post(used: CameraModel | str | Exception) -> None`, `begin() -> None`,
  `async next_picture(timeout_s: float) -> CameraModel | str | None` (Perception's rules, unchanged), `done: int`
  (property). `Perception` and `SimPerception` each hold `self.board` and delegate `listen` / `begin` /
  `next_picture` to it; the sim's `state()` reads `board.done == 0` for "waiting".

- [ ] **Step 1: Failing tests** — `test_a_picture_finished_since_the_last_call_counts`,
  `test_none_when_no_picture_comes_in_time`, `test_begin_drops_an_error_from_before_the_word`,
  `test_an_error_is_raised_once`, `test_went_in_calls_the_listeners_without_waking_the_reader` (after `went_in()`,
  `next_picture(0.05)` gives None).
- [ ] **Step 2: Run** `uv run pytest -q tests/test_picture_board.py` — Expected: FAIL (no module).
- [ ] **Step 3: Write `PictureBoard`; `Perception._pictures` posts, `_picture` calls `board.went_in()` where the
  listeners run today; `SimPerception._ticks` likewise (went_in after the World, then post).** Keep the two calls
  apart (Review Focus 1).
- [ ] **Step 4: Run** `uv run pytest -q tests/test_picture_board.py tests/test_perception.py tests/test_sim_serve.py tests/test_serve_game.py tests/test_sim_pin.py`
  — Expected: PASS.
- [ ] **Step 5: Commit** — `refactor(ai): one PictureBoard for the real and the sim picture loops`

---

### Task 4: Teach to `Models`; `ServePerception` from the ports

**Files:**
- Modify: `app/perception.py:253-262` (delete `prepare / switch / discard`), `app/sim_serve.py:198-205` (likewise),
  `app/serve.py:73-100` (`ServePerception`), `app/serve.py` `ServeApp.__init__` (keyword `models: Detecting`) and
  `_build` (pass `models`), `app/sim_serve.py` `build_sim` (pass `NoTeach()`), `app/runner.py` (`Clock` moved here
  from `app/asker.py`, which imports it back)
- Test: `ai-engine/tests/test_serve.py`, `ai-engine/tests/test_sim_serve.py`

**Interfaces:**
- Produces: `class NoTeach` (`app/sim_serve.py`): `prepare(model, vocab)`, `switch()`, `discard()` - each does
  nothing. `ServeApp(..., models: Detecting)` hands it to `PageHub(..., detecting=models)`.
  `class ServePerception(Pictures, Clock, Protocol)` adding `start(stop)`, `close()`, `listen(fn)`,
  `guard(gate: TickGate)`. `Clock` (`t0`, `bridge_now_s()`) lives in `app/runner.py`.

- [ ] **Step 1: Failing tests** — `test_a_teach_prepares_on_the_models_not_the_perception` (`serving()` with a
  `FakeModels` recording `prepared / switched / discarded`; `apply_words` records on it; the `FakePerception` has no
  `prepare`), `test_a_teach_in_the_sim_completes` (`build_sim(...)`; `await sim.app.apply_words(vocab, Path("m"))`;
  `sim.app.names` has the new word); move `test_apply_words_updates_names_floor_things_and_pages`'s `fp.prepared`
  checks onto the `FakeModels`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_serve.py tests/test_sim_serve.py -k "teach or apply_words"` —
  Expected: FAIL (`ServeApp` has no `models`).
- [ ] **Step 3: Wire it; delete the forwarding methods; compose `ServePerception`.** pyright strict is the check that
  `Perception` and `SimPerception` still satisfy it (`_build` and `build_sim` pass them as `ServePerception`).
- [ ] **Step 4: Run** `uv run pytest -q tests/test_serve.py tests/test_serve_game.py tests/test_sim_serve.py tests/test_sim_pin.py && uv run pyright`
  — Expected: PASS; `0 errors`.
- [ ] **Step 5: Commit** — `refactor(ai): a teach goes to the Models; ServePerception from the ports`

---

### Task 5: One gated-picture entry on `World`

**Files:**
- Modify: `app/world.py:300-398` (`on_picture` builds a `GatedPicture`; `after_gate`; `on_sim` leaves; the
  `domain.sim_world` import goes)
- Modify: `app/sim_serve.py` (`sim_picture_in`; `SimPerception._ticks` calls it)
- Modify: `tests/test_world_sim.py`, `tests/test_sim_pin.py` (calls `on_sim` → `sim_picture_in`)
- Test: `ai-engine/tests/test_world.py`, `ai-engine/tests/test_world_sim.py`

**Interfaces:**
- Produces: in `app/world.py`, frozen dataclasses `PersonSight(boxes: list[tuple[float, float, float, float]], cam:
  CameraModel | tuple[CameraModel, CameraModel], taken: XYTh)` (`XYTh` from `domain/drive/curves.py`; a sweep's
  `cam` is its two ends, as `PersonWatch.update` takes today) and
  `GatedPicture(t_us: int, used: CameraModel | str, pan_left_deg: float | None, person: PersonSight | None,
  sized: list[Detection])`; `World.after_gate(self, g: GatedPicture) -> None` = `_after_gate(g.t_us, g.used,
  g.pan_left_deg)`, then `_by_size = size_positions(g.sized, self.sizes, g.used)` if used else `{}`, then
  `person.update(g.person.boxes, g.person.cam, self.sonar_m, g.t_us, g.person.taken)` and `_person_us = g.t_us` when
  `g.person` is not None. `sim_picture_in(world: World, pic: SimPicture) -> None` in `app/sim_serve.py`: today's
  `on_sim` body up to `_after_gate`, in the same order, then `world.after_gate(GatedPicture(pic.t_us, used,
  pic.pan_left_deg, PersonSight([], used, taken_at(used)) if used is a camera else None, []))`.

- [ ] **Step 1: Failing tests** — `test_a_turning_sim_picture_leaves_the_person_alone` (a sim turning picture after a
  used one: `w._person_us` unchanged), `test_a_real_turning_picture_with_a_person_uses_the_gyro_camera` (as today's
  real path; read `tests/test_world.py` for the person-box helpers), `test_world_does_not_import_the_sim`
  (`"sim_world" not in Path(world.__file__).read_text()`).
- [ ] **Step 2: Run** `uv run pytest -q tests/test_world.py tests/test_world_sim.py -k "person_alone or gyro_camera or import_the_sim"`
  — Expected: FAIL (`world.py` imports `sim_world`; `sim_picture_in` missing).
- [ ] **Step 3: Write `GatedPicture` / `PersonSight` / `after_gate`; `on_picture` builds one per branch (turning:
  `PersonSight(person boxes, rough, taken_at(rough))` when `rough` is not None; camera moving:
  `PersonSight(person boxes, ends, taken_at(ends[1]))` when `ends` is not None; used: the picture's camera; skipped otherwise: `person=None`); move `on_sim` to `sim_picture_in`.** The
  sim's map writes stay before `after_gate`, all inside the one `TickGate.between()` block in `SimPerception._ticks`.
- [ ] **Step 4: Run** `uv run pytest -q tests/test_world.py tests/test_world_sim.py tests/test_sim_world.py tests/test_sim_serve.py tests/test_map_app.py tests/test_sim_pin.py`
  — Expected: PASS (the pin unchanged).
- [ ] **Step 5: Commit** — `refactor(ai): one gated-picture entry on World; the sim's map writes in the sim adapter`

---

### Task 6: `RunBookWriter`

**Files:**
- Create: `ai-engine/src/conqueror_ai/app/book_writer.py`
- Modify: `app/world.py` (`_into_book`, `_visit`, `_visit_s`, the looked-floor mark leave; `_after_gate` calls the
  writer)
- Test: `ai-engine/tests/test_book_writer.py`

**Interfaces:**
- Produces: `class RunBookWriter(book: RunBook, lim: Limits)` with `into_book(self, word: str, goal: Goal, p:
  ObjectPipeline, now: float) -> None` (today's `_into_book`; `objects` from `p.objects()`), `visit(self, at: XY |
  None, now: float | None) -> None` (skips when either is None; once every `VISIT_EVERY_S`, `-1e-9` slack as today),
  `looked(self, taken: XYTh, pan_left_deg: float | None) -> None` (today's mark, `0.0` when no pan). `World`
  creates it in `__init__` (`self.book` is never replaced) and passes the pipeline, goal, time and pose per call;
  `into_book` gets `0.0` when `skill_clock` is None, `visit` gets None (Review Focus 5).

- [ ] **Step 1: Failing tests** — `test_a_maybe_inside_the_area_goes_into_the_book`,
  `test_a_maybe_outside_the_area_is_kept_as_outside`, `test_a_visit_once_a_second_and_none_without_a_clock`,
  `test_a_looked_cell_only_for_a_still_used_picture`, `test_the_writer_follows_a_clock_set_later` (through
  `World`: `skill_clock` set after construction; a visit is recorded).
- [ ] **Step 2: Run** `uv run pytest -q tests/test_book_writer.py` — Expected: FAIL (no module).
- [ ] **Step 3: Write `RunBookWriter`; `World._after_gate` calls it; delete the moved methods.**
- [ ] **Step 4: Run** `uv run pytest -q tests/test_book_writer.py tests/test_world.py tests/test_world_sim.py tests/test_word_questions.py tests/test_drive_goals.py tests/test_moves.py tests/test_sim_pin.py`
  — Expected: PASS.
- [ ] **Step 5: Commit** — `refactor(ai): the run-book writes leave World (RunBookWriter)`

---

### Task 7: Clean-up, full checks, as-built docs

**Files:**
- Modify: `scripts/size_allow.txt` (only removals), `docs/lld/ai-engine-lld.md` (§38.6 "As built"),
  `docs/design-notes.md` (§321 as built), `CLAUDE.md` (Plan K2 line).

- [ ] **Step 1: Size check and stale entries** — `python3 scripts/size_check.py` exits 0; it does not report stale
  entries, so for each allow-list line of a changed function remove it, re-run, and keep it out if the check
  still passes (K1's loop).
- [ ] **Step 2: Full engine suite** —
  `cd ai-engine && uv run pytest -q -p no:cacheprovider > ../.superpowers/k2-full.txt 2>&1; tail -3 ../.superpowers/k2-full.txt`
  — Expected: the baseline plus the new tests, no new failures (a timing test that fails is re-run alone on the
  branch and on main and named).
- [ ] **Step 3: `uv run ruff check . && uv run ruff format --check . && uv run pyright`** — Expected: clean.
- [ ] **Step 4: Sim round** — with the load under 2, the `compare.py` round on the branch; compare with Task 0's.
  Busy laptop: reported as pending, the pin is the gate.
- [ ] **Step 5: Write §38.6 As built (rulings, the test count), design-notes §321's as-built line; commit** —
  `docs: Plan K2 as built (AI engine LLD §38.6, design-notes §321)`

---

**Tank check after merge:** none (no wire, timing or skill change); the next floor run of FIND or a game confirms the
pictures and the person stream as before.
