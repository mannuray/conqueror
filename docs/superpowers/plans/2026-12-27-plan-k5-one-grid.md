# Plan K5 — One grid — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (owner's choice: plans run natively, one fresh reviewer at the end). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One `Grid` value object for the room map's cells, used by every module that turns a point into a cell or a cell into a point, with no change in what the engine decides.

**Architecture:** `domain/grid.py` holds `Grid` (`n`, `cell_m`, `half_m`; `cell`, `cells`, `centre`, `centres`, `corner`, `inside`, `coarsen`) and `cell_key` for the origin-0 key grids. `RoomMap`, `CostMap`, `RouteGrid` own a `grid`; `trusted`, `places`, `map_view` use one. Today's public names stay as delegates.

**Tech Stack:** Python 3.12, numpy, uv, pytest, ruff, pyright strict.

**Spec:** `docs/superpowers/specs/2026-12-25-14-structure-design.md` item 5; design `docs/lld/ai-engine-lld.md` §41; review `docs/reviews/2026-12-25-solid-arch-speed/engine-domain.md` A4.

## Global Constraints
- No decision changes: the sim pin (`tests/test_sim_pin.py`), the ESCAPE pin (`tests/test_escape_pin.py`) and Task 1's grid pin stay green after every task.
- `half_m` is stored, never recomputed differently from today: `RoomMap` passes `size_m / 2`, `CostMap` `n * cell_m / 2`, `RouteGrid` its cost map's.
- The key grids (`search_book.looked_key`, `SearchBook` visit cells, `goals` visited, `sim_world` visited) keep origin 0 and no offset.
- No hot path gets slower: the vectorised paths stay numpy (no per-point Python loop where there was none); `CostMap.cell_of` and `RouteGrid.of` stay plain arithmetic (they run per route step).
- The hook's checks on every commit (ruff 110, pyright strict, size check); never `--no-verify`.

## Review Focus
1. A point exactly on a cell edge or on the map's outer edge gets today's cell in `RoomMap`, `CostMap`, `RouteGrid`, `trusted` — Task 1 pin includes those points.
2. A point off the map (negative index, index n) is still refused where it was (`inside`, the bounds checks in `trusted` and `map_view`) — test in Task 2.
3. `RouteGrid`'s coarse cells (10 cm over 5 cm) match today's at the grid's far edge where `n % k != 0` would drop cells — test in Task 2 (`coarsen` keeps `n // k`).
4. The tap on the ROOM tab still names the same block and GO THERE spot for points off cell edges — `places` tests in Task 3, the edge case stated.
5. Route planning time does not grow — Task 3 times `tests/test_drive_route.py` before and after (no more than 10 % slower on the same laptop load).

---

### Task 1: The grid pin on today's code

**Files:** Create `ai-engine/tests/test_grid_pin.py`, `ai-engine/tests/grid_pins.py`.

- [ ] **Step 1:** Write `points()` - 5 000 seeded points: 3 000 uniform over the map ±0.2 m beyond its edges, 1 000 exactly on cell edges (`k * cell_m - half_m`), 1 000 near them (±1e-12).
- [ ] **Step 2:** Write `digest_today()` - sha256[:16] each of: `RoomMap` (`cells` on the points, the cell centres `_centres`-style output of its public methods, `is_blocked` on an empty and a one-box map), `CostMap.cell_of` / `centre` / `cells` / `marks_within` over boxes, `RouteGrid.of` / `centre`, `trusted._strip` for 50 poses, `looked_key`, the visit / visited keys; `places._block_at` / `map_view` pixel for the points that are not within 1e-9 of an edge.
- [ ] **Step 3:** Record the digests on the base into `grid_pins.py`; `test_the_grid_is_pinned` compares; run three times: PASS.
- [ ] **Step 4:** Commit `test(ai): pin today's grid maths (Plan K5)`.

### Task 2: `Grid` and the three map classes

**Files:** Create `ai-engine/src/conqueror_ai/domain/grid.py`, `ai-engine/tests/test_grid.py`; modify `domain/room_map.py`, `domain/drive/costmap.py`, `domain/drive/route.py`.

**Interfaces — Produces:**
- `@dataclass(frozen=True, slots=True) class Grid: n: int; cell_m: float; half_m: float`
- `Grid.of(n: int, cell_m: float) -> Grid`; `cell(x: float, y: float) -> tuple[int, int]`; `cells(xy: FloatArray) -> IntArray`; `centre(i: int, j: int) -> XY`; `centres(ij: IntArray) -> FloatArray`; `corner(i: int) -> float`; `inside(i: int, j: int) -> bool`; `coarsen(k: int) -> Grid`.
- `cell_key(p: XY, size_m: float) -> tuple[int, int]`.

- [ ] **Step 1:** `test_grid.py`: `test_cell_and_centre_round_trip`, `test_inside_at_the_edges` (0 and n-1 in, -1 and n out), `test_coarsen_keeps_whole_cells` (`Grid.of(161, 0.05).coarsen(2).n == 80`, half unchanged), `test_cells_matches_cell` (vectorised = scalar on 1 000 points), `test_cell_key_is_origin_zero`.
- [ ] **Step 2:** Run: FAIL (no module).
- [ ] **Step 3:** Write `grid.py`; give `RoomMap`, `CostMap`, `RouteGrid` a `grid` and route every copy listed in LLD §41.1 through it, keeping their public names as delegates.
- [ ] **Step 4:** Run `test_grid.py test_grid_pin.py test_sim_pin.py test_escape_pin.py test_room_map.py test_drive_costmap.py test_drive_costmaps.py test_drive_route.py test_route_follower.py`: PASS; pyright 0.
- [ ] **Step 5:** Commit `refactor(ai): one Grid for the room map, cost map and route grid (Plan K5)`.

### Task 3: The rest of the copies

**Files:** modify `domain/drive/trusted.py`, `domain/places.py`, `domain/map_view.py`, `domain/drive/search_book.py`, `domain/drive/goals.py`, `domain/sim_world.py`; tests in `test_places.py`, `test_drive_places.py`, `test_trusted.py`, `test_room_map.py`.

- [ ] **Step 1:** Add `test_a_tap_on_a_cell_edge_takes_the_shared_rule` to the places tests (a tap exactly on an edge names the cell `Grid.cell` gives) and keep every existing places test unchanged.
- [ ] **Step 2:** Run: the new test FAILS on today's formula (or record that it passes because the edge maps the same way, and say so).
- [ ] **Step 3:** `trusted._strip` uses `snap`'s `Grid` (`cells`, `inside`); `places` and `map_view` use `Grid.cell` / `centres`; the key grids use `cell_key`. Fix `trusted.py`'s docstring (5 cm cells; ESCAPE's backing no longer).
- [ ] **Step 4:** Run the grid pin, the sim and ESCAPE pins, the places / room-feed / map tests: PASS. Time `uv run pytest -q tests/test_drive_route.py tests/route_reference.py` before (base) and after: within 10 %.
- [ ] **Step 5:** Commit `refactor(ai): trusted, places, the map view and the key grids use the one grid (Plan K5)`.

### Task 4: Docs as built
- [ ] LLD §41.5 as built, design-notes §324 built line, CLAUDE.md; the full engine suite to a file, its tail read; commit `docs: Plan K5 as built (design-notes §324)`.

Then the final review (one fresh reviewer, opus) of the whole branch with this plan's Review Focus.
