# Spec 12 - The picture models in their own process

Status: approved by the owner (2026-12-23, design-notes §308); drafted 2026-12-16. Source: design-notes §295. A builder check (2026-12-16) asked four questions; each is settled below as my call (§4.2a, §4.2b, §4.3).

## 1. Why

`cq-drive serve` sends a `skill_drive` frame each tick; the bridge ends a move after 300 ms without one (the drive
lease's deadman, 7052). On the floor (2026-12-16) moves ended 7052 twice - a GOTO and a FIND after 46 s - and the
drive ticks' longest gaps sit near 300 ms on every build, main included.

Measured (design-notes §295): CoreML's `predict` holds Python's GIL for its whole run. `asyncio.to_thread` moves the
models off the event loop's *code* but not off its *lock*: YOLO-World (26 ms) keeps the loop waiting ~33 ms, Depth
Anything (41 ms plus its resize) ~100 ms. With seeing, the tick thread and decoding on top, the loop stalled
200-380 ms 133 times in one session. The loop is what sends the drive frames.

## 2. Goals, non-goals, anti-goals

- **Goal:** no picture model ever runs under the engine process's GIL, so the event loop (drive frames, telemetry,
  questions, the person stream) is never held up by one.
- **Goal:** the same results: the same boxes, the same depth, the same map, the same words; recordings and
  `--replay` unchanged.
- **Non-goal:** making the models faster, or changing which pictures get depth (`depth.every_n` stays).
- **Non-goal:** other GIL users (seeing, the planner tick). They are pure Python/numpy and yield the GIL every
  5 ms; measured separately after this lands (§7).
- **Anti-goal:** anything that keeps drive frames flowing while the engine is not thinking. The 300 ms deadman,
  link-loss stop and every safety rule stay exactly as they are.

## 3. Approaches considered

1. **The models in their own process (chosen by the owner, 2026-12-16).** A child process loads the detector and
   the depth model; the engine hands it each picture and gets the boxes and the depth back. Its own interpreter,
   its own GIL. Costs ~150 MB of memory, a few ms of hand-over per picture, and a reload message when a word is
   taught.
2. Use the models less (depth on fewer pictures, a smaller detector): only shortens the stalls, and worsens the
   map and seeing. Dropped.
3. A separate process that keeps sending drive frames when the engine is late: defeats the deadman, whose job is to
   catch an engine that stopped thinking. Ruled out by the safety rules.

## 4. The design

### 4.1 Parts

- **`ModelServer`** (new, `adapters/model_process.py`): runs in the child. Loads the detector (the same
  `detectors(model, vocab, balls)` the engine builds today) and the depth model (`load_depth`). Serves requests
  one at a time, in order.
- **`ModelClient`** (new, same module): in the engine. Starts the child (`multiprocessing`, `spawn`), and offers
  the two calls Perception already uses, as coroutines:
  - `async detect(rgb, cam) -> list[Detection]`
  - `async depth(rgb) -> inverse depth` (the same array `DepthFn` returns today)
  - `async detect_and_depth(rgb, cam)` - both in one round trip (Perception's usual case)
  - `async prepare(model_path, vocab)`, `async switch()`, `async discard()` - a taught word's detector (§22.4, §4.2b)
  - `close()`
- **Perception** keeps its shape: where it calls `asyncio.to_thread(detect, ...)` / `asyncio.to_thread(depth, ...)`
  it awaits the client instead. `reload_detector` becomes the prepare / switch / discard steps of §4.2b.

### 4.2 What crosses between them

- **In:** the decoded picture (`uint8`, 640 x 480 x 3, ~0.9 MB) through a shared-memory block written by the
  engine, plus a small message: request id, which models, the `CameraModel` the detector needs (its few numbers),
  the shared block's slot.
- **Out:** the boxes (a short list of `Detection`s, pickled) and the depth (`float32`, at the model's own 518 x 392,
  ~0.8 MB) in a second shared-memory block. The engine resizes the depth to the picture's size with
  `cv2.resize` - that call releases the GIL - so the depth it hands on is the same array as today.
- Two slots each way (buffers only, §4.2a). Messages over a
  `multiprocessing` pipe, read with the event loop's `add_reader` (no thread blocked on it).

### 4.2a One picture in flight (my call, from the builder check)

Perception stays one picture at a time: the next picture goes to the child only after the last one's results are
back, so `depth_due_next()` and every result stay exactly as today. The second slot each way is only so a buffer is
never rewritten while it is still being read - not pipelining.

### 4.2b Teaching a word (my call, keeps review M7)

`PageHub.apply_words` keeps its order, in two steps on the child:
1. `ModelClient.prepare(model_path, vocab)`: the child loads the new detector **beside** the old one (its
   `vocab.check_model` error, if any, comes back as the reply - the teach fails, nothing changed). The floor classes
   are computed in the engine from the vocabulary and the balls file (`vocab.floor_classes` and the ball names, as
   `detectors()` does now) - no model loaded in the engine.
2. `set_things` to the tank; refused: `ModelClient.discard()` - the old detector stays (M7).
3. `ModelClient.switch()`: the child uses the new detector from the next picture.

A load has its own time limit (30 s), not the pictures' 2 s. While the child loads, pictures are skipped as in
§4.3 (teach is refused while a word runs; between words the person estimate just ages).

### 4.3 Failure and timing

- **The child dies or a request takes over 2 s:** Perception treats it as a failed picture, as today's
  `picture_failed` path does (the word gets its error, design-notes §291); the client starts a new child, which
  reloads the models (~3 s). Pictures meanwhile are skipped (`no model`), so a move ends `stale` on its own
  rules - the tank never drives on a stale map.
- **Skipped means skipped (my call, safety):** a picture with no model result never reaches `world.on_picture`,
  never pokes the person stream, and does not count for `last_picture_s` - so the person estimate only ages (the
  bridge's hold on an old estimate covers the games) and any moving word ends `stale`. The `/ai` page's camera picture
  still shows it (the feed's raw picture), so the owner sees the camera is alive.
- **A child that keeps failing (my call):** restarted at most 3 times in 60 s; then the engine runs with no models -
  every picture skipped, moves end `stale`, questions that need sightings answer "not seen" - and says so in its log
  once a minute. A restart is tried again after 60 s. No new page or feed field now; making it visible on `/ai` is a
  later change if wanted.
- **Start-up:** `cq-drive serve` waits for the child's "ready" before it says it is ready, as it waits for the models
  now.
- **Stop:** `close()` on Ctrl-C and at the end; the child also exits when its pipe closes (the engine died).
- **Order:** one request at a time per child; replies carry the request id and stale ones are dropped.

### 4.4 Who uses it

`cq-drive serve` (the reason). `cq-drive`, `cq-map --live` and `cq-objects --live` build the same Perception, so
they get it too - one code path. Offline tools (replays, `person_test`, `person_walk`, calibration) keep calling
the models in-process: no event loop to protect.

### 4.5 Replay and recordings

Unchanged. The recordings hold the pictures and telemetry; `--replay` re-runs the decisions log, which never calls
a model.

## 5. Tests

- `ModelClient` against a fake model in a real child process: results equal the in-process call; a request id
  mismatch is dropped; the child killed mid-request gives a failed picture, then a working child again; `prepare` +
  `switch` takes effect on the next picture, `discard` keeps the old detector, a bad model's `prepare` fails and
  changes nothing; a picture skipped while the models are down never reaches the World.
- The GIL probe of §295 as a test (marked slow, needs the models): while 20 pictures go through the client, the
  event loop's lateness stays under 15 ms at p95 (today: ~100 ms).
- Perception's tests run with an in-process fake client (no child), so the suite stays fast.

## 6. Floor check

The §292/§295 runs again: `GOTO.FOR [0 100] 10` with `EDGES` alongside, `WANDER 30`, `FIND "ball`, `follow_game`.
Pass: no 7052; drive ticks' longest gap well under 300 ms (target under 150 ms); `PYTHONASYNCIODEBUG` slow steps
under 100 ms; FIND reaches the ball.

## 7. Left to the builder

- The exact shared-memory layout, slot handling and message format.
- Whether `decode` (JPEG to RGB) also moves to the child (the JPEG is smaller to send; the engine needs the RGB for
  the feed and the map anyway) - measure, then choose.
- After it lands: measure the remaining loop stalls (seeing, the tick) with the same probe; anything over 100 ms is
  its own design.
