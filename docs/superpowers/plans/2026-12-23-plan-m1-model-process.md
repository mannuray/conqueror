# Plan M1 — The picture models in their own process — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The detector and the depth model run in a child process, so CoreML never holds the engine's GIL and the event loop that sends drive frames is never held up by a picture model.

**Architecture:** A `Models` port (`app/models.py`) with two adapters: `LocalModels` (in the process, as today; tests and offline tools) and `ModelClient` (`adapters/model_process.py`; a `spawn` child, pictures and depth over shared memory, messages over a pipe read with `add_reader`). Perception and the teach (PageHub) use only the port. The live tools build a `ModelClient`.

**Tech Stack:** Python 3.12 (uv), asyncio, `multiprocessing` (spawn, `Pipe`, `shared_memory`), numpy, OpenCV, CoreML (coremltools), pytest (asyncio auto), ruff, pyright strict.

**Spec:** `docs/superpowers/specs/2026-12-16-12-model-process-design.md` (Spec 12, approved 2026-12-23); design: AI engine LLD §32 (approved 2026-12-23); decisions: design-notes §295, §296, §308.

## Global Constraints

- Never weaken the 300 ms deadman, the link-loss stop, the obstacle brake, the child-play envelope or the game keep-out; no retry may hide a 7052. Nothing in this plan sends a drive frame.
- The same results: the same boxes, the same depth array (the picture's size, float64 as `load_depth` gives), the same map and words; recordings and `--replay` unchanged.
- One picture in flight (LLD §32.3): the next picture goes to the child only after the last one's reply.
- A picture with no model result never reaches `world.on_picture`, never sets `last_picture_s`, still reaches the feed (LLD §32.5).
- Limits: `PICTURE_LIMIT_S = 2.0`, `LOAD_LIMIT_S = 30.0`, `START_LIMIT_S = 60.0`, `RESTARTS = 3` in `RESTART_WINDOW_S = 60.0`, then DOWN; `DOWN_RETRY_S = 60.0`; the DOWN log line at most once a minute.
- Shared memory: pictures 2 slots x 480 x 640 x 3 `uint8`; depth 2 slots x 392 x 518 `float32` (`depth_coreml.SIZE` = (518, 392)). The engine creates and unlinks the blocks; the child only attaches.
- Offline tools (replays, `cq-map FOLDER`, `person_test`, `person_walk`, calibration) keep the models in the process.
- Python: type hints everywhere, ruff + pyright strict clean; asyncio never blocked. No test-only code in `src/` (the child's fakes come in through `ModelSpec.factory`, a `module:function` path).
- Commits: Conventional Commits ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Document every decision in the repo and push in the same turn.
- Run everything from `ai-engine/`: `uv run pytest -q`, `uv run ruff check`, `uv run pyright`.

## Review Focus

1. The child killed while the engine waits on `recv` in the reader callback (`EOFError` / `OSError`) — the waiting `run` must raise `ModelsDown(failed=True)`, not hang or crash the loop (Task 3 test `test_child_killed_mid_request_fails_then_recovers`).
2. A late reply after a timeout arriving while the next request waits — it must be dropped, never handed to the next picture (Task 3 test `test_a_late_reply_is_dropped`).
3. Shared memory left behind after `close()`, or the 3.12 resource tracker unlinking the engine's blocks when a child exits — `close` unlinks once; a child that dies leaves the blocks usable for the next child (Task 3 tests `test_close_unlinks_the_shared_memory`, `test_child_killed_mid_request_fails_then_recovers`).
4. A teach during DOWN or during a restart — `prepare` raises `ModelError` and nothing changes (Task 3 test `test_prepare_while_down_fails_and_changes_nothing`).
5. A picture that is not 480 x 640 x 3 — refused with `ModelsDown("size", failed=False)` before anything is written (Task 3 test `test_a_picture_of_another_size_is_skipped`).

---

### Task 1: The `Models` port and `LocalModels`; `floor_classes`; `DepthCoreml.infer_raw`

**Files:**
- Create: `ai-engine/src/conqueror_ai/app/models.py`
- Modify: `ai-engine/src/conqueror_ai/app/objects.py` (`detectors`, new `floor_classes`)
- Modify: `ai-engine/src/conqueror_ai/adapters/depth_coreml.py` (`infer_raw`, `infer` calls it)
- Test: `ai-engine/tests/test_models.py`, `ai-engine/tests/test_depth_coreml.py`

**Interfaces:**
- Produces (in `app/models.py`):
  - `class ModelsDown(Exception)`: `__init__(self, reason: str, failed: bool)`; `.reason`, `.failed` (True: this picture's request failed — the reader gets the error; False: skipped).
  - `class ModelError(Exception)` (a taught model that did not load; message = why).
  - `@dataclass(frozen=True) class ModelOut`: `dets: list[Detection]`, `inv: NDArray[np.float64] | None`.
  - `class Models(Protocol)`: `has_detector: bool`; `has_depth: bool`; `async def run(self, rgb: NDArray[np.uint8], cam: CameraModel | None, depth: bool) -> ModelOut`; `async def prepare(self, model: Path, vocab: Vocabulary) -> None`; `async def switch(self) -> None`; `async def discard(self) -> None`; `async def close(self) -> None`.
  - `MakeDetector = Callable[[Path, Vocabulary], Detector]` (moved here from `page_hub.py`, now without the floor classes).
  - `class LocalModels`: `__init__(self, det: Detector | None, depth: DepthFn | None, make_detector: MakeDetector | None = None)`.
- Produces (in `app/objects.py`): `floor_classes(vocab: Vocabulary, balls_path: Path) -> frozenset[str]` (today's second half of `detectors`; `detectors` keeps its signature and calls it).
- Produces (in `depth_coreml.py`): `DepthCoreml.infer_raw(rgb) -> NDArray[np.float32]` of shape (392, 518); `infer` = `cv2.resize(infer_raw(rgb), (w, h))`.

- [ ] **Step 1: Write the failing tests** in `tests/test_models.py`:

```python
async def test_local_models_run_detects_and_gives_depth_when_asked() -> None:
    det, depth = FakeDetector([Detection("ball", 0.9, (1, 2, 3, 4))]), lambda rgb: np.ones(rgb.shape[:2])
    m = LocalModels(det, depth)
    assert m.has_detector and m.has_depth
    out = await m.run(RGB, None, depth=True)
    assert out.dets == det.boxes and out.inv is not None and out.inv.shape == (480, 640)
    assert (await m.run(RGB, None, depth=False)).inv is None

async def test_local_models_without_models_give_nothing() -> None:
    m = LocalModels(None, None)
    assert not m.has_detector and not m.has_depth
    assert await m.run(RGB, None, depth=True) == ModelOut([], None)

async def test_local_models_prepare_switch_and_discard() -> None:
    old, new = FakeDetector([]), FakeDetector([Detection("cup", 0.8, (0, 0, 1, 1))])
    m = LocalModels(old, None, make_detector=lambda path, vocab: new)
    await m.prepare(Path("/m"), VOCAB)
    assert (await m.run(RGB, None, False)).dets == []          # not yet: the old one until switch
    await m.discard()
    await m.switch()                                           # nothing prepared: no change
    assert (await m.run(RGB, None, False)).dets == []
    await m.prepare(Path("/m"), VOCAB)
    await m.switch()
    assert (await m.run(RGB, None, False)).dets == new.boxes

async def test_local_models_prepare_failing_raises_model_error_and_keeps_the_old() -> None:
    def bad(path: Path, vocab: Vocabulary) -> Detector:
        raise ValueError("the model has no 'cup'")
    m = LocalModels(FakeDetector([]), None, make_detector=bad)
    with pytest.raises(ModelError, match="no 'cup'"):
        await m.prepare(Path("/m"), VOCAB)
    await m.switch()
    assert (await m.run(RGB, None, False)).dets == []

def test_floor_classes_are_the_vocabulary_floor_words_and_the_balls(tmp_path: Path) -> None:
    # a balls.yaml with one colour "red" (use the helper the ball tests use)
    assert floor_classes(VOCAB, balls) == VOCAB.floor_classes | frozenset({"ball:red"})
```

In `tests/test_depth_coreml.py` (same `skipif` as the file's existing test): `test_infer_is_infer_raw_resized` — `infer_raw(rgb).shape == (392, 518)` and `np.allclose(model.infer(rgb), cv2.resize(model.infer_raw(rgb), (640, 480)))`.

- [ ] **Step 2: Run** `uv run pytest tests/test_models.py tests/test_depth_coreml.py -q` — Expected: FAIL (`ModuleNotFoundError: conqueror_ai.app.models`, `floor_classes` not defined, no `infer_raw`).
- [ ] **Step 3: Implement** the Interfaces above. `LocalModels.run` keeps today's calls: `asyncio.gather(asyncio.to_thread(det.detect, rgb, cam), asyncio.to_thread(depth, rgb))` when both are wanted, one `to_thread` otherwise. `prepare` runs `make_detector` with `asyncio.to_thread`; any `Exception` from it becomes `ModelError(str(e))`; no `make_detector` → `ModelError("no detector maker")`. `close` does nothing.
- [ ] **Step 4: Run** `uv run pytest tests/test_models.py tests/test_depth_coreml.py tests/test_objects*.py -q && uv run ruff check && uv run pyright` — Expected: PASS, clean.
- [ ] **Step 5: Commit** `feat(ai): a Models port with in-process models; floor classes apart; the depth model's raw output (AI engine LLD §32)`.

---

### Task 2: Perception, the World and the teach on the `Models` port

**Files:**
- Modify: `ai-engine/src/conqueror_ai/app/perception.py` (`__init__`, `_picture`, remove `reload_detector`, add `prepare/switch/discard` delegating to `models`)
- Modify: `ai-engine/src/conqueror_ai/app/world.py` (`World` and `MapRun`: `depth_elsewhere: bool = False`)
- Modify: `ai-engine/src/conqueror_ai/app/page_hub.py` (`Detecting`, `apply_words`, `floor_of`)
- Modify: `ai-engine/src/conqueror_ai/app/serve.py` (`ServePerception`, `make_detector` → `floor_of`, composition root)
- Modify: `ai-engine/src/conqueror_ai/app/sim_serve.py` (`SimPerception`: the three steps do nothing)
- Modify: `ai-engine/src/conqueror_ai/app/drive.py`, `app/map.py`, `app/objects.py` (build `LocalModels(det, depth)` for now; behaviour unchanged)
- Test: `ai-engine/tests/test_perception.py`, `tests/test_world.py`, `tests/test_serve.py`

**Interfaces:**
- Consumes: Task 1's `Models`, `ModelOut`, `ModelsDown`, `ModelError`, `LocalModels`, `floor_classes`.
- Produces:
  - `Perception(link, cam, world, models: Models, rec, on_frame=None)` (replaces `det, depth`); `async prepare(model: Path, vocab: Vocabulary) -> None`, `async switch() -> None`, `async discard() -> None` (delegate to `models`).
  - `class Detecting(Protocol)` (page_hub.py) = those three coroutines. `ServePerception` lists them instead of `reload_detector`.
  - `PageHub.floor_of: Callable[[Vocabulary], frozenset[str]] | None` replaces `make_detector`; `ServeApp.floor_of` property likewise. The composition root sets `app.floor_of = lambda v: floor_classes(v, BALLS)` and builds the `LocalModels` with `make_detector=lambda m, v: detectors(m, v, BALLS)[0]`.
  - `World(..., depth: DepthFn | None, ..., depth_elsewhere: bool = False)` and `MapRun(..., depth_elsewhere: bool = False)`: `depth_due()` / `depth_due_next()` use `self.depth is not None or self.depth_elsewhere`. `World.around(run)` keeps the run's flag.
  - `PageHub.apply_words(vocab, model)` order: `await detecting.prepare(model, vocab)` (raises `ModelError` → the teach fails, nothing changed) → `floor = floor_of(vocab)` → `set_things` (refused `ThingsRefused` → `await detecting.discard()`, re-raise) → `await detecting.switch()` → names, `world.set_floor_classes(floor)`, the pages' list.

- [ ] **Step 1: Write the failing tests.**

In `tests/test_perception.py` (a `FakeModels` in the test file: settable `has_detector/has_depth`, `run` returning a queued `ModelOut` or raising a queued `ModelsDown`):
  - `test_a_skipped_picture_never_reaches_the_world_but_reaches_the_feed`: `run` raises `ModelsDown("loading", failed=False)`; after one picture `next_picture` returns `"no model"`, `world.map_run.used == 0`, `p.last_picture_s == 0.0`, and the `on_frame` hook got the picture with `dets == []` and `inv is None`.
  - `test_a_failed_model_request_is_the_readers_error_once`: first `run` raises `ModelsDown("died", failed=True)`, then `ModelOut([], None)`; the first `next_picture` raises `ModelsDown`, the next returns a camera or a reason string (not an error).
  - `test_depth_is_asked_only_when_due`: with `has_depth=True` and `depth_elsewhere=True` on the World (`depth=None`), `run` is called with `depth=True` exactly on the pictures `depth_due_next()` says (every_n from `CFG`).
  - Update the existing Perception tests to pass `LocalModels(det, depth)`.

In `tests/test_world.py`: `test_depth_elsewhere_is_due_like_a_depth_model` — a `World` with `depth=None, depth_elsewhere=True` and one with a `DepthFn` give the same `depth_due_next()` over 6 pictures; with neither, never due.

In `tests/test_serve.py` (the fake perception gets `prepared / switched / discarded` lists and an optional `prepare_error`):
  - Rewrite `test_apply_words_updates_names_floor_things_and_pages`: `s.app.floor_of = lambda v: frozenset({"toy", "cup"})`; assert `s.p.prepared == [(Path("/taught/model"), [words…])]`, `s.p.switched == 1`, `s.p.discarded == 0`, and the existing names / floor / things / pages asserts.
  - Rewrite `test_a_refused_things_list_fails_the_teach`: assert `s.p.discarded == 1`, `s.p.switched == 0`, names unchanged, things unchanged.
  - New `test_a_model_that_does_not_load_fails_the_teach_and_changes_nothing`: `prepare_error = ModelError("no 'cup'")`; `apply_words` raises `ModelError`; no `skill_things` sent, `switched == discarded == 0`, names and floor classes unchanged.

- [ ] **Step 2: Run** `uv run pytest tests/test_perception.py tests/test_world.py tests/test_serve.py -q` — Expected: FAIL (`Perception()` signature, no `depth_elsewhere`, no `floor_of`, fakes without `prepare`).
- [ ] **Step 3: Implement** per the Interfaces. In `Perception._picture`: `want = self.models.has_depth and not isinstance(cam_f, str) and run.depth_due_next()`; `out = await self.models.run(rgb, camera_of(cam_f), want)`; on `ModelsDown` with `failed=False`: send the raw picture to the feed (`self._to_feed(f.cap_us, rgb, [], None, None)`) and return `"no model"`; with `failed=True`: send it to the feed too, then re-raise (the picture loop's existing error path makes it the reader's error once). `self.rec.frame(f)` stays before the model call (a recording keeps every picture). The live tools build `World(..., depth=None, depth_elsewhere=models.has_depth)` only in Task 4; here they keep passing the `DepthFn` to the World and `LocalModels(det, depth)` to Perception. In `drive.py`, `refusal(m, has_depth)` keeps its meaning.
- [ ] **Step 4: Run** `uv run pytest -q && uv run ruff check && uv run pyright` — Expected: the whole suite passes (today 1372 passed, 4 skipped on main, plus the new tests); clean.
- [ ] **Step 5: Commit** `refactor(ai): Perception and the teach use the Models port (AI engine LLD §32.1)`.

---

### Task 3: `ModelClient` and the child (`adapters/model_process.py`)

**Files:**
- Create: `ai-engine/src/conqueror_ai/adapters/model_process.py`
- Create: `ai-engine/tests/model_fakes.py` (the child's fakes; importable in the child because `spawn` passes the parent's `sys.path`)
- Test: `ai-engine/tests/test_model_process.py`

**Interfaces:**
- Consumes: Task 1's `Models` protocol, `ModelOut`, `ModelsDown`, `ModelError`; `objects.detectors`, `objects.load_depth`'s model (`DepthCoreml.infer_raw`).
- Produces:
  - `@dataclass(frozen=True) class ModelSpec`: `model: Path`, `vocab: Vocabulary`, `balls: Path`, `depth_model: Path | None`, `factory: str = "conqueror_ai.adapters.model_process:load_models"`.
  - `Loaded = tuple[Detector | None, Callable[[NDArray[np.uint8]], NDArray[np.float32]] | None]` — the detector and the raw depth (392 x 518).
  - `def load_models(spec: ModelSpec) -> Loaded` — the real factory: `detectors(spec.model, spec.vocab, spec.balls)[0]`, and `DepthCoreml(spec.depth_model).infer_raw` when `depth_model` is given and exists (a load error: said, and `None`, as `load_depth` does).
  - `def serve_models(conn: Connection, spec: ModelSpec, pictures: str, depths: str) -> None` — the child's entry point (`ModelServer` inside it): attach the two blocks by name, then `resource_tracker.unregister(f"/{name}", "shared_memory")` for each (Python 3.12: otherwise the child's exit unlinks the engine's blocks); resolve `spec.factory`, load, send `Ready(has_detector, has_depth)`; then one message at a time until `EOFError`.
  - Messages (frozen dataclasses): `Ready(has_detector: bool, has_depth: bool)`, `Picture(id: int, slot: int, cam: CameraModel | None, depth: bool)`, `Result(id: int, slot: int, dets: list[Detection], has_inv: bool)`, `Failed(id: int, msg: str)`, `Prepare(id: int, model: Path, vocab: Vocabulary)`, `Switch(id: int)`, `Discard(id: int)`, `Done(id: int)`.
  - `class ModelClient` (implements `Models`): `ModelClient(spec: ModelSpec)`; `async start() -> None` (creates the blocks, spawns, awaits `Ready` up to `START_LIMIT_S`; a child that never says `Ready` → `RuntimeError`); `state: str` in `{"starting", "ready", "loading", "restarting", "down"}`; plus the `Models` methods. Constants as in Global Constraints, module level.
  - `Prepare` in the child: `factory(replace(spec, model=model, vocab=vocab, depth_model=None))[0]` beside the old detector; an exception → `Failed(id, str(e))`. `Switch`: the prepared one becomes the detector. `Discard`: dropped.

- [ ] **Step 1: Write `tests/model_fakes.py`** — factories taking a `ModelSpec` and returning `Loaded`, chosen by the spec's `model` path name so one factory serves `prepare` too:
  - `make(spec: ModelSpec) -> Loaded` dispatches on `spec.model.name`:
  - `boxes`: a detector giving `[Detection(<model path name>, 0.9, (1, 2, 3, 4))]`; depth = a (392, 518) `float32` ramp (`np.linspace` reshaped) — deterministic so the test compares it.
  - `slow`: detector sleeps 3 s.
  - `bad`: raises `ValueError("bad model")` (for `prepare`).
  - `nodepth`: detector only, `None` depth.
  A `make_local(spec)` helper builds a `LocalModels` from the same factory with the depth resized to the picture, for the equality test.
- [ ] **Step 2: Write the failing tests** in `tests/test_model_process.py` (a `client` fixture: `ModelClient(ModelSpec(Path("boxes"), VOCAB, BALLS, Path("x"), factory="tests.model_fakes:make"))`, `await start()`, `await close()` in `finally`):
  - `test_run_gives_what_the_models_give_in_the_process`: boxes equal `LocalModels`'s; `np.allclose(out.inv, local.inv)`; `out.inv.shape == (480, 640)` and dtype float64; `depth=False` → `inv is None`.
  - `test_ready_says_which_models_loaded`: the `nodepth` spec → `has_detector and not has_depth`.
  - `test_a_late_reply_is_dropped`: the `slowfirst` spec (its detector sleeps 3 s on its first call in each child, then answers at once; add it to the fakes with the call count in a module global); the first `run` raises `ModelsDown(failed=True)` within 2.2 s; once `state == "ready"` again (poll up to 10 s) the next `run` returns its own boxes within 1 s. A second check without a child: call `client._on_reply(Result(id=old, ...))` with no request waiting for `old` - nothing raised, nothing resolved.
  - `test_child_killed_mid_request_fails_then_recovers`: `os.kill(client.pid, SIGKILL)` while a `run` waits (a `slowfirst` child) → that `run` raises `ModelsDown(failed=True)`; pictures meanwhile raise `ModelsDown(failed=False)`; within 10 s `state == "ready"` and `run` works (same shared memory blocks).
  - `test_three_failures_in_a_minute_is_down`: the `slow` spec; 3 timed-out runs → `state == "down"`; `run` then raises `ModelsDown("down", failed=False)` at once (under 50 ms). (Patch `DOWN_RETRY_S` large so it stays down during the test.)
  - `test_prepare_then_switch_uses_the_new_detector_from_the_next_picture`: `prepare(Path("cup"), VOCAB)` → next `run` still boxes named `boxes`; `switch()` → boxes named `cup`.
  - `test_discard_keeps_the_old_detector` and `test_a_bad_model_fails_prepare_and_changes_nothing` (`prepare(Path("bad"), …)` raises `ModelError("bad model")`; `run` still gives `boxes`).
  - `test_prepare_while_down_fails_and_changes_nothing`: in DOWN, `prepare` raises `ModelError`.
  - `test_a_picture_during_prepare_is_skipped`: a `slowprepare` fake (prepare sleeps 1 s); a `run` while it loads raises `ModelsDown("loading", failed=False)` at once.
  - `test_a_picture_of_another_size_is_skipped`: a 240 x 320 picture → `ModelsDown("size", failed=False)`.
  - `test_close_unlinks_the_shared_memory`: after `close()`, `SharedMemory(name=…)` for both names raises `FileNotFoundError`; the child process is not alive.
  - `test_the_event_loop_is_free_while_the_child_works`: a `slow1` fake (detector busy-loops 0.3 s in pure Python — it holds the child's GIL); while one `run` waits, a 5 ms `asyncio.sleep` loop's max lateness stays under 20 ms.
- [ ] **Step 3: Run** `uv run pytest tests/test_model_process.py -q` — Expected: FAIL (`ModuleNotFoundError: conqueror_ai.adapters.model_process`).
- [ ] **Step 4: Implement** per the Interfaces and LLD §32.3-§32.5:
  - Replies: `loop.add_reader(conn.fileno(), self._on_readable)`; `_on_readable` does one `conn.recv()` and hands it to `_on_reply(msg)`; `EOFError`/`OSError` → the child died: fail the waiting future with `ModelsDown("died", failed=True)` and restart. A reply whose id is not the one waited → dropped.
  - `run`: state not `ready` → `ModelsDown(state, failed=False)`; size check; `np.copyto` into the free slot (alternate 0/1); send `Picture`; await the future with `asyncio.wait_for(..., PICTURE_LIMIT_S)`; timeout → `ModelsDown("timeout", failed=True)` and restart; `has_inv` → `cv2.resize(depth slot, (640, 480), interpolation=cv2.INTER_LINEAR).astype(np.float64)`.
  - Restart (a task): `remove_reader`, `terminate`, `join(1.0)`, `kill` if alive; record the time; 3 within 60 s → `down` (log `"the picture models are down - pictures skipped; trying again in 60 s"` at most once a minute; a task starts again after `DOWN_RETRY_S`); otherwise spawn a new child on the same blocks and await `Ready`.
  - `close`: cancel the restart task, close the pipe, `join(2.0)`, `kill`, `close()` + `unlink()` both blocks; safe to call twice.
- [ ] **Step 5: Run** `uv run pytest tests/test_model_process.py -q && uv run pytest -q && uv run ruff check && uv run pyright` — Expected: PASS; the whole suite passes; clean. Check no `leaked shared_memory` warning in the test output (`-W error::UserWarning` on this file if it appears).
- [ ] **Step 6: Commit** `feat(ai): the picture models in a child process - ModelClient over shared memory (AI engine LLD §32.2-§32.5)`.

---

### Task 4: The live tools use the child; the GIL check with the real models; as built

**Files:**
- Modify: `ai-engine/src/conqueror_ai/app/models.py` (`async start_models(spec: ModelSpec, use_depth: bool) -> Models`)
- Modify: `ai-engine/src/conqueror_ai/app/serve.py`, `app/drive.py`, `app/map.py` (`--live` only), `app/objects.py` (`--live` only)
- Test: `ai-engine/tests/test_model_process_real.py` (skipped without the model files)
- Docs: `docs/lld/ai-engine-lld.md` (§32.8 As built), `docs/design-notes.md` (§308 line), `CLAUDE.md` (Plan M1 in the plans list and the order section)

**Interfaces:**
- Consumes: Task 3's `ModelClient`, `ModelSpec`; Task 2's `World(depth_elsewhere=…)`, `Perception(models=…)`.
- Produces: `start_models(spec, use_depth)` — `ModelSpec(..., depth_model=DEPTH_MODEL if use_depth else None)`, `ModelClient(spec)`, `await start()`, returned. Each live tool: `models = await start_models(...)`; `World(..., depth=None, ..., depth_elsewhere=models.has_depth)`; `Perception(..., models, ...)`; `await models.close()` in the tool's `finally`. `drive.py`'s `refusal(m, models.has_depth)`. `cq-drive serve` says it is ready only after `start_models` returns (its existing ready line moves after it). The floor classes in the engine: `floor_classes(vocab, BALLS)` (no model loaded in the engine).

- [ ] **Step 1: Write the failing test** `tests/test_model_process_real.py` (`pytestmark = pytest.mark.skipif(not (MODEL.exists() and DEPTH_MODEL.exists()), reason="no model files")`):
  - `test_the_real_models_in_the_child_give_the_same_results_and_leave_the_loop_free`: 20 synthetic 640 x 480 pictures (seeded `np.random` noise with a red ball drawn by `cv2.circle`; the repo has no test JPEGs) through `start_models(spec, True)`, each with `depth=True`; meanwhile a 5 ms sleep loop records lateness. Assert: p95 lateness under 15 ms; for the first 3 pictures the boxes equal `LocalModels(*real models)`'s (same classes, boxes within 1 px) and `np.allclose(inv, local_inv, rtol=1e-3)`.
- [ ] **Step 2: Run** `uv run pytest tests/test_model_process_real.py -q` — Expected: FAIL (`start_models` not defined). (If the model files are missing on this machine the test is skipped: then run it on the Mac where they are.)
- [ ] **Step 3: Implement** `start_models` and the wiring of the four live tools per the Interfaces.
- [ ] **Step 4: Run** `uv run pytest tests/test_model_process_real.py -q && uv run pytest -q && uv run ruff check && uv run pyright` — Expected: PASS (the real test runs on the Mac, p95 under 15 ms); the suite passes; clean. Then a sim smoke on a quiet machine: `tools/sim/compare.py tools/sim/sets/today.yaml --library off --only room2-wander-s0 --runs 1 --out /tmp/m1-smoke` — Expected: the case runs as before (the sim uses no models; this proves `cq-drive serve --sim` still starts).
- [ ] **Step 5: Docs.** LLD §32.8 "As built (Plan M1)": the files, the test counts, the measured p95 lateness, any ruling. design-notes §308: one "built" line. CLAUDE.md: Plan M1 in the plans column and in the order section ("built on `spec12-model-process`; floor check pending").
- [ ] **Step 6: Commit** `feat(ai): the live tools run the picture models in their own process (Plan M1, AI engine LLD §32)` and the docs commit `docs: Plan M1 as built (AI engine LLD §32.8, design-notes §308)`; push.

---

### Task 5: The floor check (owner on the tank; LLD §32.7)

Not code. After the whole-branch review, with the owner: ask "stand or floor?" and say what moves before any drive. Quiet laptop (load under ~2, `uptime`). Runs from `/logo`: `GOTO.FOR [0 100] 10` with `EDGES` alongside, `WANDER 30`, `FIND "ball`, `follow_game`, with `cq-drive serve --record DIR` and `PYTHONASYNCIODEBUG=1`.

- [ ] **Step 1:** Record the four runs. Pass: no 7052; the drive ticks' longest gap well under 300 ms (target under 150 ms, from the recording's `skill_drive` times); asyncio slow steps under 100 ms; FIND reaches the ball.
- [ ] **Step 2:** Write the results in design-notes §308 and LLD §32.8; commit and push; ask the owner before merging `spec12-model-process`.
