# Plan K6 — The sim on its own clock — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (owner's choice: plans run natively, one fresh reviewer at the end). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A sim run in virtual time - the engine owns the clock and steps the laptop Logo runner - so a run is repeatable, independent of the laptop's load, and cases can run in parallel; results read from a JSON file, not log lines.

**Architecture:** `app/clock.py` `now_s()` (the running loop's time) replaces the direct `time.monotonic()` reads on the sim's path; `app/virtual_loop.py` `VirtualClockLoop` + `StepSelector` move asyncio's clock only when the loop would wait, stepping `cq-logo-run --step` through `adapters/runner_pipe.py` `RunnerPipe`; `SkillLink` gets a connector; the engine writes `result.json`; `compare.py --clock virtual` runs one run per case in parallel.

**Tech Stack:** Python 3.12 asyncio (public `selectors` / `SelectorEventLoop` API only), C++17 (`firmware/esp32/src/host/` only), uv, pytest, ruff, pyright strict, PlatformIO `host_runner`.

**Spec:** `docs/superpowers/specs/2026-12-25-14-structure-design.md` item 6; design AI engine LLD §42, bridge LLD R37.6; review `docs/reviews/2026-12-25-solid-arch-speed/logo-protocol-tools.md` S1, S2.

## Global Constraints
- The tank's own code is untouched: no change in `firmware/esp32/src/core/`, `app/`, `logo/`, `net/`; the 300 ms lease deadman, the brake and the keep-out are never changed or raised; nothing is flashed.
- The real-time path behaves as today: `now_s()` is `time.monotonic()` on the normal loop; `host_link.py`, `--clock real` and the existing pacer / lease / link / host_link tests pass without edits.
- Only the public asyncio API: `SelectorEventLoop(selector)`, a `selectors.BaseSelector` subclass, `loop.set_default_executor`; no private loop internals.
- A runner that stops answering is a harness failure (`runner_stuck`), never reported as 7052.
- A result value missing from `result.json` is an `error` case, never a pass or a skip.
- The hook's checks on every commit (ruff 110, pyright strict, size check); never `--no-verify`.

## Review Focus
1. A frame the engine sends while the runner is mid-step is taken at the runner's current time, not lost or reordered - Task 3 test `test_a_frame_during_a_step_is_taken_at_that_time`.
2. A skill tick or answer running inline cannot let virtual time pass while it works, and a slow tick is counted in `slow_ticks` - Task 4 test `test_time_does_not_move_during_a_tick`.
3. Ctrl-C, an engine exception, or a runner that exits early leaves no runner process behind - Task 4 test `test_the_runner_is_gone_after_the_engine_ends`.
4. A word the bridge ends (STOP, 7052, caught) still appears in `result.json` with its code - Task 1 test `test_a_bridge_ended_word_is_in_the_result`.
5. Two cases run in parallel do not share a folder, a port or a seed - Task 5 test `test_parallel_cases_keep_their_own_folders`.

---

### Task 1: Results as data (S2)

**Files:** Modify `ai-engine/src/conqueror_ai/app/sim_serve.py`; create `ai-engine/src/conqueror_ai/app/sim_result.py`, `ai-engine/tests/test_sim_result.py`; modify `tools/sim/compare.py`, `ai-engine/tests/test_sim_compare.py`.

**Interfaces - Produces:** `SimResult(end: dict[str, object] | None, totals: dict[str, int], words: list[dict[str, object]], slow_ticks: dict[str, float])`, `SimResult.write(folder: Path) -> None` (`folder/result.json`), `read_result(folder: Path) -> SimResult | None`.

- [ ] **Step 1:** Tests: `test_a_bridge_ended_word_is_in_the_result` (a skill_end 7040 reaches `words` with its code), `test_result_json_has_the_totals`, and in `test_sim_compare.py` `test_a_missing_result_is_an_error` (no `result.json`, or a key missing -> the row's `why` is `error`).
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** `sim_serve` keeps a `SimResult` (each word end, the runner's end line, totals at exit) and writes it under `--record`; `compare.py` reads `result.json` instead of the `RESULT` / `TOTAL` regexes (the regexes removed).
- [ ] **Step 4:** Run the new tests and `tests/test_sim_compare.py`: PASS.
- [ ] **Step 5:** Commit `feat(sim): results as data in result.json (Plan K6)`.

### Task 2: The clock seam (no behaviour change)

**Files:** Create `ai-engine/src/conqueror_ai/app/clock.py`, `ai-engine/tests/test_clock_seam.py`; modify `adapters/lease_driver.py`, `adapters/frame_pacer.py`, `adapters/skill_link.py`, `app/runner.py`, `app/game_serve.py`, `app/asker.py`, `app/serve.py`, `app/feed.py`, `app/home.py`, `app/sim_serve.py` (`SimClock`).

**Interfaces - Produces:** `now_s() -> float` - `asyncio.get_running_loop().time()`, `time.monotonic()` when no loop runs.

- [ ] **Step 1:** `test_clock_seam.py`: `test_the_sim_path_reads_the_loops_clock` - in a loop subclass whose `time()` is `monotonic() + 1000`, each listed module's time (lease frame time, pacer, link heard time, runner tick time, asker deadline, `skill_clock`) is within 1 s of the loop's; `test_now_s_without_a_loop_is_monotonic`.
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** Replace the listed `time.monotonic()` calls with `now_s()`.
- [ ] **Step 4:** Run `test_clock_seam.py` and the existing `test_frame_pacer.py`, `test_lease_driver.py`, `test_skill_link.py`, `test_runner.py`, `test_serve.py`, `test_serve_game.py`, `test_tick_gate.py` unchanged: PASS.
- [ ] **Step 5:** Commit `refactor(ai): the engine reads the event loop's clock (Plan K6)`.

### Task 3: The runner's step mode

**Files:** Modify `firmware/esp32/src/host/runner_main.cpp`, `host_bridge.cpp`; create `ai-engine/src/conqueror_ai/adapters/runner_pipe.py`, `ai-engine/tests/test_runner_pipe.py` (skips without the built runner).

**Interfaces - Produces:** `cq-logo-run --step` (bridge LLD R37.6); `RunnerPipe.start(program: Path, library: str, stop_cm: int) -> None`, `RunnerPipe.step_to(ms: int) -> tuple[int, list[str]]` (time reached, the engine's frames), `RunnerPipe.send(text: str) -> None`, `RunnerPipe.end() -> dict[str, object] | None`, `RunnerPipe.close() -> None`.

- [ ] **Step 1:** Tests: `test_a_stale_runner_is_refused` (a fake runner script without the `step` line -> `RunnerError`), `test_step_stops_at_the_first_frame` (after a hello the runner's welcome comes back before `to_ms`), `test_a_frame_during_a_step_is_taken_at_that_time`, `test_the_deadman_ends_7052_at_300_virtual_ms` (a drive word, then no frames: the end is 7052 and the runner's `s` is 0.3 virtual s after the last drive, +-20 ms).
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** `--step` in `runner_main.cpp`: a step clock replacing `steady_clock` in `nowMs()` and `host_bridge.cpp` `nowUs()`; blocking stdin; `to_ms` / `at_ms` as R37.6. `RunnerPipe` with `subprocess.Popen` (pipes, `start_new_session=True`).
- [ ] **Step 4:** `./tools/sim/build_runner.sh`; run the tests and `test_sim_host_link.py` (real path): PASS; `pio test -e native` for the bridge unchanged.
- [ ] **Step 5:** Commit `feat(sim): the laptop runner's step mode and RunnerPipe (Plan K6)`.

### Task 4: The virtual clock loop and the direct link

**Files:** Create `ai-engine/src/conqueror_ai/app/virtual_loop.py`, `ai-engine/tests/test_virtual_loop.py`, `ai-engine/tests/test_sim_virtual.py`; modify `adapters/skill_link.py` (connector), `app/sim_serve.py`, `app/serve.py` (`--clock`, `--sim-program`, `--sim-library`).

**Interfaces - Consumes:** `RunnerPipe` (Task 3), `now_s` (Task 2), `SimResult` (Task 1). **Produces:** `VirtualClockLoop(selector: StepSelector)`, `StepSelector(runner: RunnerPipe | None, step_ms: int = 10, watchdog_s: float = 10.0)`, `run_virtual(main: Coroutine[Any, Any, T], runner: RunnerPipe | None) -> T`; `SkillLink(..., connector=...)`.

- [ ] **Step 1:** Tests: `test_sleep_takes_no_real_time` (`asyncio.sleep(60)` in the loop with no runner takes < 1 real s and the loop's time moved 60 s), `test_time_does_not_move_during_a_tick` (an inline `to_thread` job reading `now_s()` before and after a 50 ms real sleep sees no change), `test_the_watchdog_ends_runner_stuck`, `test_the_runner_is_gone_after_the_engine_ends`; `test_sim_virtual.py`: `test_the_same_case_twice_is_the_same` (FIND in the `open` room, seed 0, run twice - the second with a CPU-busy process beside it: `decisions.jsonl` and `result.json` equal with wall-time fields left out), `test_no_real_clock_in_a_virtual_run` (the engine modules' `time.monotonic` patched to raise: the run still ends `code 0`).
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** Write `virtual_loop.py` (LLD §42.2 / §42.4: the selector steps the runner when the loop would wait, a wake `socketpair`, an inline default executor, the wall watchdog, each tick's wall time to `SimResult.slow_ticks`); `serve.py --clock virtual --sim-program FILE [--sim-library on|off]` builds the `RunnerPipe` and runs `run_virtual`.
- [ ] **Step 4:** Run the tests, `test_sim_host_link.py` with `CQ_SIM_E2E=1` (real path), the full engine suite: PASS.
- [ ] **Step 5:** Commit `feat(sim): the virtual clock loop - the engine steps the runner (Plan K6)`.

### Task 5: compare.py in virtual time

**Files:** Modify `tools/sim/compare.py`, `tools/sim/README.md`, `ai-engine/tests/test_sim_compare.py`.

- [ ] **Step 1:** Tests: `test_parallel_cases_keep_their_own_folders`, `test_virtual_is_one_run_per_case_without_a_canary`, `test_real_clock_keeps_three_runs_and_the_canary`.
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** `--clock virtual` (default) / `real`, `-j N`; virtual: `cq-drive serve --sim ROOM --clock virtual --sim-program FILE`, one run, no canary, no `stalled`; `table.md` gains `slow ticks`. README: the virtual path first, the real path for soak runs.
- [ ] **Step 4:** Run the tests; measure a `today` round in virtual time once (`-j 4`) and record its wall time and results beside the last real-time results (differences expected: a different engine and clock).
- [ ] **Step 5:** Commit `feat(sim): compare.py in virtual time, cases in parallel (Plan K6)`.

### Task 6: Docs as built
- [ ] AI engine LLD §42.6 as built, bridge LLD R37.6 as built, design-notes §325 built line, CLAUDE.md; the full engine suite and the bridge native tests to files, their tails read; commit `docs: Plan K6 as built (design-notes §325)`.

Then the final review (one fresh reviewer, opus) of the whole branch with this plan's Review Focus.
