# Plan S3 — the library's speed: an edge looked for, not fought for

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the library's EXPLORE no longer spends 21-30 s fighting toward an edge it cannot reach, and the sim judges
each case on three runs.

**Architecture:** `GotoMove` hooks its `RouteFollower`'s `on_stuck`; a GOTO.NEAR to an edge ends `no_route` there.
`tools/sim/compare.py` gains `--runs N` and judges per-side summaries with the existing `verdict`.

**Tech Stack:** Python 3.12, uv, pytest, ruff, pyright strict.

**Spec:** design-notes §306-§307; AI engine LLD §31.8 ("Speed: an edge looked for"); Tank Logo LLD §31.9
("Three runs per case").

## Global Constraints
- The stop rules (sonar `clear_m`, person, stale map, deadman) are not touched.
- GOTO and GOTO.FOR, and GOTO.NEAR to a spot that is not an edge, keep the ways out.
- `compare.py --runs 1` writes the old layout (`DIR/CASE/VERSION`), so old results still read.

## Review Focus
- A GOTO.NEAR to an edge that never gets stuck still ends `done` (the hook must not fire on the stand at the start).
- A GOTO.NEAR to an edge blocked by the sonar ends `blocked` as before, not `no_route`.
- A summary where one run is stalled and two are not judges the two.

### Task 1: a stuck GOTO.NEAR to an edge ends no_route

**Files:** Modify `ai-engine/src/conqueror_ai/domain/drive/moves.py` (`GotoMove`); Test `ai-engine/tests/test_moves.py`.

- [ ] Test `test_goto_near_to_an_edge_stuck_ends_no_route_without_the_ways_out`: a wall of high marks between the
  tank and a frontier spot beyond it, the tank's sim not moving (stuck); GOTO.NEAR ends `no_route` within
  `stuck_s` + 1 s, with no backing command; the spot is in `book.looked` and `book.edges_reached`.
- [ ] Test `test_goto_to_an_edge_stuck_keeps_the_ways_out`: the same with plain GOTO: not ended at `stuck_s` + 1 s
  (the follower is in its ways out).
- [ ] RED, then: `GotoMove.__init__` passes `on_stuck=self._stuck` (sets `self._was_stuck = True`); in `tick`, after
  the follower's tick, `if self._was_stuck and self.near_m is not None and self._target_edge is not None:` end
  `no_route` with the end camera. GREEN; the engine suite, ruff, pyright.
- [ ] Commit `fix(ai): a GOTO.NEAR to an edge ends no_route when stuck (design-notes §307)`.

### Task 2: three runs per case in the sim

**Files:** Modify `tools/sim/compare.py`; Test `ai-engine/tests/test_sim_compare.py`.

- [ ] Tests: `test_summary_takes_medians_the_common_code_and_the_most_touches`,
  `test_summary_leaves_out_stalled_runs_and_is_again_when_all_are`,
  `test_runs_go_in_their_own_folders` (`run_case(..., run=2)` with `--runs` > 1 writes `CASE/VERSION/r2`).
- [ ] RED, then `summary(rows: list[dict]) -> dict` (code: most common; seconds / visited / edges_left: median;
  touches: max; `why` "stalled" only if every run stalled; `runs`: count), `run_case(..., run: int | None = None)`,
  `--runs` (default 3); `table` and `verdict` read summaries per (case, version). GREEN; suite, ruff, pyright.
- [ ] Commit `feat(sim): three runs per case, judged on medians (design-notes §307)`.

### Task 3: the sim round
- [ ] On Ubuntu (quiet laptop), `--library both --runs 3` for the six repeat cases, then the full set; results
  into `ai-engine/sim/results/`, the outcome into design-notes §307 and LLD §31.8.

### Task 4: a floor spot looked at ends GOTO.NEAR (after the owner approves, design-notes §307)

**Files:** Modify `ai-engine/src/conqueror_ai/domain/drive/moves.py` (`GotoMove`), `ai-engine/src/conqueror_ai/app/words.py`
(`_goto`); Test `ai-engine/tests/test_moves.py`.

- [ ] Tests (each RED first): `test_goto_near_looking_for_ends_done_once_its_floor_spot_is_looked_at` (open room,
  spot 2 m ahead, LOOKFOR on: ends `done` with the lens > 0.6 m from the spot); `..._without_lookfor_drives_to_near_m`;
  `..._to_an_edge_drives_to_near_m` (`_edge_room`); `..._to_a_maybe_drives_to_near_m` (a pending candidate at the
  spot); `..._to_a_remembered_thing_drives_to_near_m` (`keep_near=[spot]`); `..._already_looked_at_drives_to_near_m`.
- [ ] `GotoMove.__init__(..., keep_near: Sequence[XY] = ())`; `_note_edge` sets `_floor_spot`; the end in `tick` after
  the person / time checks; `_goto` passes the memory's spots of `call.look_for`'s kind.
- [ ] Engine suite, ruff, pyright; commit `feat(ai): a GOTO.NEAR looking for a thing ends once its floor spot is
  looked at (design-notes §307)`; sim round 2 (6 cases x 3).
