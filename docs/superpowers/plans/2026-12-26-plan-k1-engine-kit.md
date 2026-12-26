# Plan K1 — One assembly: `EngineKit` (Spec 14 item 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The AI engine loads what it knows in one place (`EngineKit.load`) and builds its `World` in one place
(`kit.world`), so `cq-drive serve`, the sim, `cq-drive find / wander / explore` and `cq-objects --live` differ only in
their links; the loaded speed table reaches the Logo words (review F3).

**Architecture:** A new `app/engine_kit.py` with three frozen dataclasses: `KitPaths` (the files), `EngineKit` (what
is read from them, plus `names()` and `world()`), `RunStart` (what one `cq-drive` run adds). Each root calls
`EngineKit.load`, starts its models (or the sim) from the kit, and asks the kit for the `World`. `SkillLink` gets a
`table` attribute set before connect.

**Tech Stack:** Python 3.12 (uv), pytest + pytest-asyncio, ruff, pyright strict; the pre-commit size check
(≤ 4 parameters, `self` not counted).

**Spec:** `docs/superpowers/specs/2026-12-25-14-structure-design.md` item 1, designed in AI engine LLD §37
(`docs/lld/ai-engine-lld.md`). Review source: `docs/reviews/2026-12-25-solid-arch-speed/engine-app-adapters.md` F3, F8.

## Global Constraints

- Not goals (Spec 14 §1): no change to any safety rule, the wire or the protocol version; no rewrite for style.
- Pure refactor except F3 (the words' speed table from `drive.yaml`); today's `drive.yaml` table equals `SPEED_TABLE`
  and its limits equal `Limits()`, so no number changes on the tank.
- `SeeingPass(PASS_FILE, MODEL.name, cal.date)` in `serve._build` stays exactly as it is (the games' lock, LLD §28.6).
- `EngineKit` holds start values only; `PageHub.apply_words` keeps changing the live names / floor / detector.
- No new entries in `scripts/size_allow.txt`; a root whose signature changes keeps or lowers its parameter count.
- Out of scope: `TickGate` / `Perception` (item 2), frame pacing (F7), `PageHub` construction (F9), `cq-map`,
  `cq-person-test`, `cq-calibrate` (they build no `World`).
- Commits: Conventional Commits, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; never `--no-verify`.
- Engine tests need `ai-engine/models` linked to the main checkout's models and `./tools/sim/build_runner.sh` run once.

## Review Focus

1. **A teach after start:** after `apply_words`, the served names, floor words and detector are the new ones, not the
   kit's start values. Pinned in Task 4 (`test_a_teach_after_start_uses_the_new_words_not_the_kit`).
2. **`cq-drive --no-depth` and `serve --no-depth`:** FIND / EXPLORE refused `stale`, WANDER still runs. Pinned in
   Task 4 (`test_the_serve_root_without_depth_refuses_find`) and Task 5 (`test_run_drive_without_depth_refuses_find`).
3. **`cq-objects --model X --vocabulary Y`:** the live view uses X with Y's words, not the picked taught words. Pinned
   in Task 2 (`test_a_given_model_uses_its_own_vocabulary`) and Task 7 (`test_the_live_view_uses_the_given_model_and_words`).
4. **A bad config file** (missing calibration, a wrong-size calibration, an unknown `drive.yaml` key) ends each
   root with one plain line, not a traceback. Today `serve` and `cq-drive` miss `KeyError` and the sim catches none.
   Pinned in Task 2 (`test_a_missing_calibration_raises`), Task 4 (`test_serve_main_says_a_bad_config_plainly`),
   Task 5 (`test_drive_main_says_a_bad_config_plainly`), Task 6 (`test_the_sim_says_a_bad_config_plainly`).
5. **The sim's results** stay the same with the kit's floor words and sizes and `_no_depth` gone. Pinned by
   `tests/test_sim_serve.py`, `tests/test_world_sim.py`, `tests/test_sim_world.py` in Task 6; a `tools/sim/compare.py`
   round on a quiet laptop (load under 2) is a pending check, reported as such if the laptop is busy.

---

### Task 0: Baseline

**Files:** none.

- [ ] **Step 0: Worktree** — `git worktree add ../wt/k1 -b plan-k1-engine-kit` from main;
  `ln -s <main checkout>/ai-engine/models ../wt/k1/ai-engine/models`; `./tools/sim/build_runner.sh`;
  `mkdir -p .superpowers`.
- [ ] **Step 1: Run the full engine suite on the base commit and keep the result**

Run: `cd ai-engine && uv run pytest -q -p no:cacheprovider > ../.superpowers/k1-baseline.txt 2>&1; tail -3 ../.superpowers/k1-baseline.txt`
Expected: `1615 passed, 1 skipped` (or the failures named, each a known timing test under load; write them in the ledger
so later runs are judged against them).

---

### Task 1: The speed table on `SkillLink` (F3)

**Files:**
- Modify: `ai-engine/src/conqueror_ai/adapters/drive_link.py` (name `SpeedTable`)
- Modify: `ai-engine/src/conqueror_ai/adapters/skill_link.py:270-290, 414-416`
- Test: `ai-engine/tests/test_skill_link.py`

**Interfaces:**
- Produces: `SpeedTable = tuple[tuple[float, float], ...]` in `adapters/drive_link.py`; `SkillLink.table: SpeedTable`
  (default `SPEED_TABLE`), used by `SkillLink.drive` (and so by `SimLink`).

- [ ] **Step 1: Write the failing test**

```python
async def test_drive_frames_use_the_links_speed_table(...) -> None:
    """Review F3: the table loaded from drive.yaml reaches the words' frames."""
    link = SkillLink(url, [])          # as the file's other tests build one, against the fake bridge
    link.table = ((0.0, 0.0), (10.0, 50.0), (20.0, 100.0))
    ...connect, await link.drive(7, Command(10.0, 0.0))...
    assert last skill_drive == {"t": "skill_drive", "id": 7, "v": 50, "yaw_rate": 0.0}
```
Plus `test_the_default_table_is_speed_table`: `SkillLink(url, []).table == SPEED_TABLE`.

- [ ] **Step 2: Run it to see it fail**

Run: `cd ai-engine && uv run pytest -q tests/test_skill_link.py -k "speed_table"`
Expected: FAIL (`v` is the default table's value, not 50; `table` attribute missing).

- [ ] **Step 3: Add `self.table: SpeedTable = SPEED_TABLE` in `SkillLink.__init__`; `drive` calls `drive_msg(cmd, self.table)`.**
Use `SpeedTable` in `to_percent`, `drive_msg`, `DriveLink.__init__` and `load_drive`'s return type.

- [ ] **Step 4: Run it to see it pass, plus the drive-link tests**

Run: `cd ai-engine && uv run pytest -q tests/test_skill_link.py tests/test_drive_link.py`
Expected: PASS.

- [ ] **Step 5: Commit** — `fix(ai): the words' drive frames use the loaded speed table (review F3)`

---

### Task 2: `EngineKit`, `KitPaths`, `RunStart`

**Files:**
- Create: `ai-engine/src/conqueror_ai/app/engine_kit.py`
- Test: `ai-engine/tests/test_engine_kit.py`

**Interfaces:**
- Consumes: `SpeedTable` (Task 1); `calibration_store.load(path, VGA)`, `load_map_config`, `load_drive`, `load_balls`,
  `load_ball_names`, `load_vocabulary`, `pick_words` (today's loaders).
- **Moves here (no import cycle):** `floor_classes(vocab, balls_path)` and `detector_words()` move from `app/objects.py`
  into `app/engine_kit.py`; `objects.py` imports them back from `engine_kit` (so `from conqueror_ai.app.objects import
  floor_classes` in `tests/test_models.py` and the callers in `serve.py` / `drive.py` keep working; point the callers at
  `engine_kit` in their own tasks). `engine_kit.py` never imports `app.objects`.
- Produces:
  - `KitPaths` (frozen): `calibration`, `map_config`, `drive`, `balls`, `vocabulary`, `models_dir`, `taught` (defaults:
    `paths.CALIBRATION`, `MAP_CONFIG`, `DRIVE`, `BALLS`, `VOCABULARY`, `MODELS`, `TAUGHT`), `model: Path | None = None`.
  - `EngineKit` (frozen): `cal`, `cfg`, `lim`, `table`, `model: Path`, `vocab: Vocabulary`, `ball_names: list[str]`,
    `floor: frozenset[str]`, `sizes: dict[str, float]`, `balls: Path` (the ball file `start_models` also reads);
    `EngineKit.load(paths: KitPaths | None = None) -> EngineKit` (classmethod);
    `names(self) -> Names`;
    `world(self, has_depth: bool, start: RunStart | None = None) -> World` (depth always in the model process or
    the sim: `World(..., depth=None, ..., depth_elsewhere=has_depth)`).
  - `RunStart` (frozen): `kind: Callable[[str], bool] | None = None`, `room: RoomMap | None = None`,
    `memory: ThingMemory | None = None`, `area_m: float | None = None`, `run_id: str = ""`.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_kit_equals_the_loaders_one_by_one() -> None:
    kit = EngineKit.load()
    lim, table = load_drive(DRIVE)
    model, vocab = pick_words(VOCABULARY, MODELS, TAUGHT)
    assert (kit.lim, kit.table, kit.model) == (lim, table, model)
    assert kit.floor == floor_classes(vocab, BALLS)
    assert kit.sizes == {f"ball:{b.name}": b.size_cm for b in load_balls(BALLS) if b.size_cm is not None}
    assert kit.names().wire() == Names(vocab, load_ball_names(BALLS)).wire()

def test_world_with_depth_elsewhere() -> None:      # world(True).map_run.has_depth is True, .depth is None
def test_world_without_depth() -> None:             # world(False).map_run.has_depth is False
def test_run_start_reaches_the_world() -> None:     # RunStart(area_m=1.5, run_id="r1", room=r) -> world.area_m / run_id / map_run.room is r
def test_the_world_carries_the_kits_limits_and_sizes() -> None:   # world.lim is kit.lim, world.sizes == kit.sizes
def test_names_follow_the_vocab() -> None:          # replace(kit, vocab=other).names() uses other
def test_a_given_model_uses_its_own_vocabulary(tmp_path) -> None:   # KitPaths(model=p, vocabulary=v): kit.model == p, kit.vocab == load_vocabulary(v)
def test_a_missing_calibration_raises(tmp_path) -> None:  # KitPaths(calibration=tmp_path/"none.yaml") -> FileNotFoundError
```
(Use the `World` attribute names the file already has; read `app/world.py:165-200` for where `area_m` and `run_id` land.)

- [ ] **Step 2: Run them to see them fail**

Run: `cd ai-engine && uv run pytest -q tests/test_engine_kit.py`
Expected: FAIL (`ModuleNotFoundError: conqueror_ai.app.engine_kit`).

- [ ] **Step 3: Write `app/engine_kit.py`** as LLD §37.2 and move `floor_classes` / `detector_words` in (above).

- [ ] **Step 4: Run them to see them pass**

Run: `cd ai-engine && uv run pytest -q tests/test_engine_kit.py && uv run pyright src/conqueror_ai/app/engine_kit.py`
Expected: PASS; `0 errors`.

- [ ] **Step 5: Commit** — `feat(ai): EngineKit - one place that loads what the engine knows (Spec 14 item 1)`

---

### Task 3: A test kit for the tests

**Files:**
- Create: `ai-engine/tests/kit.py`
- Test: `ai-engine/tests/test_engine_kit.py`

**Interfaces:**
- Produces: `make_kit(**over: object) -> EngineKit` (not named `test_*`, so pytest never collects it) — `EngineKit(CAL, CFG, Limits(), SPEED_TABLE, Path("none"),
  <the tests' vocab>, [], frozenset(), {}, BALLS)` with `dataclasses.replace(kit, **over)`; `CAL`, `CFG` from `tests.test_world`.

- [ ] **Step 1: Failing test** — `test_the_test_kit_builds_a_world`: `make_kit().world(True).map_run.has_depth is True`
  and `make_kit(lim=Limits(v_cap_cms=10.0)).world(False).lim.v_cap_cms == 10.0`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_engine_kit.py -k test_kit` — Expected: FAIL (no `tests.kit`).
- [ ] **Step 3: Write `tests/kit.py`.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `test(ai): a test EngineKit`

---

### Task 4: The serve root

**Files:**
- Modify: `ai-engine/src/conqueror_ai/app/serve.py:346-495` (`main.serve_live`, `_build`)
- Test: `ai-engine/tests/test_serve.py`

**Interfaces:**
- Consumes: `EngineKit.load`, `kit.world`, `kit.names`, `kit.table`, `kit.ball_names`, `SkillLink.table`.
- Produces: `_build(host: str, home: str | None, record: Path | None, view: bool, page_port: int, kit: EngineKit,
  models: Models) -> tuple[ServeApp, SessionRecorder | None]` (`vocab` replaced by `kit`; same count).

- [ ] **Step 1: Write the failing tests**

```python
def test_the_serve_root_takes_everything_from_the_kit() -> None:
    kit = make_kit(table=((0.0, 0.0), (10.0, 50.0), (20.0, 100.0)))
    app, rec = serve._build("127.0.0.1:9", None, None, False, 0, kit, LocalModels(None, lambda rgb: ...))  # has_depth True
    assert app.world.map_run.has_depth and app.world.lim is kit.lim
    assert app.link.table == kit.table and rec is None

async def test_the_serve_root_without_depth_refuses_find(bridge: FakeBridge) -> None:
    # serve._build("127.0.0.1:<bridge.ws_port>", ..., make_kit(), LocalModels(None, None)); run the app against the
    # FakeBridge as `serving()` does; skill_start find "toy" -> skill_failed reason "stale"; wander still runs

async def test_a_teach_after_start_uses_the_new_words_not_the_kit(bridge: FakeBridge) -> None:
    # build with make_kit() and LocalModels(det, None, make_detector=lambda p, v: new_det) against the FakeBridge
    # (as tests/test_serve.py:380-400 does); await app.apply_words(new_vocab, Path("m")); the bridge's things list and
    # app.pages.names.wire() have the new word and w.map_run.p.floor_classes() == floor_classes(new_vocab, BALLS)

@pytest.mark.parametrize("err", [FileNotFoundError("no calibration at X"), KeyError("words"), ValueError("bad")])
def test_serve_main_says_a_bad_config_plainly(monkeypatch, err) -> None:
    # monkeypatch EngineKit.load to raise err; serve.main(["--page-port", "0"]) raises SystemExit with str(err)
```
Building `_build` must open no socket (no `connect` until `app.run`); if a constructor connects, that is a finding -
stop and rule.

- [ ] **Step 2: Run them to see them fail**

Run: `cd ai-engine && uv run pytest -q tests/test_serve.py -k "serve_root or teach_after_start or bad_config"`
Expected: FAIL (`_build` takes `vocab`; `link.table` is the default).

- [ ] **Step 3: Change `serve_live`:** `kit = EngineKit.load()`, `start_models(kit.model, kit.vocab, kit.balls, ...)`,
  `_build(..., kit, models)`, with `kit = EngineKit.load()` as the first line of `serve_live` (so its errors reach
  `main`'s outer `except`); add `KeyError` to that `except (FileNotFoundError, ValueError, RuntimeError)`.
  **Change `_build`:** `world = kit.world(models.has_depth)`, `names = kit.names()`, `link.table = kit.table`,
  `app.pages.ball_names = kit.ball_names`, `SeeingPass(PASS_FILE, MODEL.name, kit.cal.date)` (`MODEL.name`
  unchanged - the games' lock); drop its own loaders. `floor_of`, the teacher and Talk stay; `installed()` and
  `floor_of` use `engine_kit.detector_words` / `floor_classes`.

- [ ] **Step 4: Run the serve tests**

Run: `cd ai-engine && uv run pytest -q tests/test_serve.py tests/test_serve_game.py tests/test_engine_kit.py`
Expected: PASS.

- [ ] **Step 5: Commit** — `refactor(ai): cq-drive serve is built from the EngineKit`

---

### Task 5: The `cq-drive` root

**Files:**
- Modify: `ai-engine/src/conqueror_ai/app/drive.py:184-330` (`Kit` → `DriveKit`, `drive_session`, `run_drive`)
- Modify: `ai-engine/tests/test_drive_app.py:185, 230-240`
- Test: `ai-engine/tests/test_drive_app.py`

**Interfaces:**
- Consumes: `EngineKit`, `RunStart`, `make_kit`.
- Produces: `DriveKit(engine: EngineKit, models: Models, rec: SessionRecorder | None = None, home: tuple[HomeStore, str]
  | None = None, view: TickView | None = None)`; `drive_session(link, cam, drive, m, kit: DriveKit)` unchanged otherwise.

- [ ] **Step 1: Write the failing test** — `test_a_drive_run_builds_its_world_from_the_kit`: run `drive_session`
  against the `FakeBridge` as `test_drive_app.py:175-190` does, with
  `DriveKit(make_kit(lim=Limits(v_cap_cms=10.0)), LocalModels(NoDetector(), None))` and
  `Mission("wander", None, 0.5, 0.8)`, wrapping `EngineKit.world` with a `monkeypatch` that records its `RunStart` and
  the `World` it returns; assert
  `start.area_m == 0.8`, `start.run_id != ""` and the world's `lim.v_cap_cms == 10.0`. Change the two existing `Kit(...)`
  calls to `DriveKit(make_kit(), LocalModels(NoDetector(), None), ...)`.
  Also `test_run_drive_takes_the_kit_table` (patch `drive.start_models` to return `LocalModels(None, fn)` and
  `drive.drive_session` to record its `DriveLink`; `run_drive(...)` gives `drive.table == EngineKit.load().table`),
  `test_run_drive_without_depth_refuses_find` (`use_depth=False`, `LocalModels(None, None)`: `run_drive` with
  `Mission("find", "ball", None)` returns `"refused - ..."` and never calls `drive_session`), and
  `test_drive_main_says_a_bad_config_plainly` (`EngineKit.load` raising `KeyError("words")` ends `main` with
  `SystemExit`).
- [ ] **Step 2: Run** `uv run pytest -q tests/test_drive_app.py` — Expected: FAIL (`DriveKit` missing).
- [ ] **Step 3: Replace `Kit` by `DriveKit`;** `drive_session` builds
  `kit.engine.world(kit.models.has_depth, RunStart(kind, room, memory, m.area_m, run_id))`; `_session` reads `lim` and
  `cfg` from `kit.engine`; `run_drive` does `engine = EngineKit.load()`, `start_models(engine.model, engine.vocab, engine.balls,
  ...)`, `DriveLink(host, table=engine.table)`. `refusal(m, models.has_depth)` stays. Add `KeyError` to `main`'s
  config `except` tuples.
- [ ] **Step 4: Run** `uv run pytest -q tests/test_drive_app.py tests/test_drive*.py` — Expected: PASS.
- [ ] **Step 5: Commit** — `refactor(ai): cq-drive's runs are built from the EngineKit`

---

### Task 6: The sim root

**Files:**
- Modify: `ai-engine/src/conqueror_ai/app/sim_serve.py:61-64, 237-292` (delete `_no_depth`; `build_sim`)
- Test: `ai-engine/tests/test_sim_serve.py`

**Interfaces:**
- Consumes: `EngineKit.load`, `kit.world(True)`, `kit.names()`, `SkillLink.table`.
- Produces: `build_sim(...)` same signature.

- [ ] **Step 1: Write the failing tests** — `test_the_sim_takes_the_kits_table_and_limits`: `sim = build_sim(...)` as
  `tests/test_sim_serve.py:69`; assert `sim.link.table == EngineKit.load().table`, `sim.world.lim ==
  EngineKit.load().lim`, `sim.world.map_run.depth is None and sim.world.map_run.has_depth`.
  `test_the_sim_finds_through_has_depth`: the existing find case in this file passes unchanged (name it in the ledger).
  `test_the_sim_says_a_bad_config_plainly`: `EngineKit.load` raising `FileNotFoundError("x")` makes `serve.main(["--sim",
  "empty"])` end with `SystemExit("x")`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_sim_serve.py -k kit` — Expected: FAIL (`depth` is `_no_depth`).
- [ ] **Step 3: `build_sim`:** `kit = EngineKit.load()`, `names = kit.names()`, `world = kit.world(True)`, after making
  `SimLink` set `link.table = kit.table`; delete `_no_depth` and the loaders it no longer needs. In `serve._sim`
  catch `(FileNotFoundError, ValueError, KeyError)` → `SystemExit(str(err))` beside `RoomError`.
- [ ] **Step 4: Run the sim tests**

Run: `cd ai-engine && uv run pytest -q tests/test_sim_serve.py tests/test_world_sim.py tests/test_sim_world.py`
Expected: PASS (the same results as the baseline).

- [ ] **Step 5: Commit** — `refactor(ai): the sim is built from the EngineKit; _no_depth goes`

---

### Task 7: The `cq-objects` root and the one-place check

**Files:**
- Modify: `ai-engine/src/conqueror_ai/app/objects.py:100-110, 200-230, 298-330` (`run_live`, `main`)
- Test: `ai-engine/tests/test_objects_app.py`, `ai-engine/tests/test_engine_kit.py`

**Interfaces:**
- Produces: `run_live(host: str, kit: EngineKit, depth_model: Path | None) -> None` (was 7 parameters; remove its
  `size_allow.txt` line if the count drops to ≤ 4).

- [ ] **Step 1: Write the failing tests**

```python
def test_world_is_built_only_in_the_kit() -> None:
    """Spec 14 item 1: one place builds the engine's World."""
    hits = [p for p in SRC.rglob("*.py") if re.search(r"(?<![A-Za-z_])World\(", p.read_text())]
    assert [p.relative_to(SRC).as_posix() for p in hits] == ["app/engine_kit.py"]
```
and `test_the_live_view_uses_the_given_model_and_words`: `objects.main` with `--live --model M --vocabulary V`
(monkeypatch `run_live` to record its `kit`) gives `kit.model == M`, `kit.vocab == load_vocabulary(V)`; and
`test_the_live_view_world_comes_from_the_kit`: `run_live` against the `FakeBridge` with `start_models` patched to
`LocalModels(None, None)` and `EngineKit.world` wrapped to record its call - it is called once with `has_depth=False`
(stop the run with the bridge closing, as `tests/test_objects_app.py` does).
- [ ] **Step 2: Run** `uv run pytest -q tests/test_engine_kit.py tests/test_objects_app.py -k "only_in_the_kit or given_model"`
  — Expected: FAIL (`app/objects.py` still calls `World(`).
- [ ] **Step 3: `main`:** `kit = EngineKit.load(KitPaths(calibration=a.calibration, vocabulary=a.vocabulary,
  balls=a.balls, model=a.model))` inside its existing `try`; `run_live(a.host, kit, None if a.no_depth else
  a.depth_model)`; `run_live` builds `kit.world(models.has_depth)` and starts `start_models(kit.model, kit.vocab,
  kit.balls, depth_model)`.
- [ ] **Step 4: Run** `uv run pytest -q tests/test_objects_app.py tests/test_engine_kit.py` — Expected: PASS.
- [ ] **Step 5: Commit** — `refactor(ai): cq-objects' live view from the EngineKit; World built in one place`

---

### Task 8: Clean-up, full checks, as-built docs

**Files:**
- Modify: `scripts/size_allow.txt` (only removals), `docs/lld/ai-engine-lld.md` §37 (add §37.6 "As built"),
  `docs/design-notes.md` (§320 as built), `CLAUDE.md` (Plan K1 line).

- [ ] **Step 1: Run the size check** — `python3 scripts/size_check.py` — Expected: exit 0; remove allow-list lines for
  functions that are now within the limits (the check names stale entries).
- [ ] **Step 2: Run the full engine suite** —
  `cd ai-engine && uv run pytest -q -p no:cacheprovider > ../.superpowers/k1-full.txt 2>&1; tail -3 ../.superpowers/k1-full.txt`
  — Expected: the baseline count plus the new tests, no new failures (a timing test that failed in the baseline is
  re-run alone and named).
- [ ] **Step 3: `uv run ruff check . && uv run ruff format --check . && uv run pyright`** — Expected: clean.
- [ ] **Step 4: Write §37.6 As built** (rulings, the test count) and design-notes §320's as-built line.
- [ ] **Step 5: Commit** — `docs: Plan K1 as built (AI engine LLD §37.6, design-notes §320)`

---

**Tank check after merge:** none needed for the code paths (no wire change); the next floor run of FIND confirms the
words drive as before (same table values).
