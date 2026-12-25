# AI engine app + adapters: SOLID, architecture and speed review

## Verdict
The structure is sound. There are ports where they count (`Models`, `Driver`, `Pages`, `RoomPages`), table-driven words, and a model process that keeps the event loop free. I found one live bug: since Plan M1, FIND and EXPLORE are refused on the real tank. There is one real event-loop stall: the ROOM tab's GO THERE spots, measured up to 171 ms per name. The rest is knowledge kept in two places and classes that have grown too many jobs. Nothing weakens the brake, the deadman, the link-loss stop, the envelope or the keep-out. Speed numbers were measured on this laptop at load 7-13, so treat them as upper bounds.

## Findings (most important first)

**F1. FIND / EXPLORE refused on every live `cq-drive serve` run.** Category: architecture (correctness).
- **Where:** `app/word_session.py:125`.
- **Problem:** the check `spec.needs_depth and self.world.map_run.depth is None` is always true now. Since M1, `serve._build` (`serve.py:459`) passes `depth=None` and `depth_elsewhere=models.has_depth`. `MapRun.has_depth` (`world.py:130`) exists for exactly this case.
- **Scenario:**
  - With `logo_lib` off (the default), a child's `FIND ball` answers 7064 "stale" at once, and so does EXPLORE.
  - The library's FIND is not hit, because it is built from moves.
  - The sim hides the bug: `sim_serve.py:267` passes a `_no_depth` function, not None. `tests/test_serve.py:838` builds a World without `depth_elsewhere`.
  - This came in with commit 88c4f0f. The M1 floor check is still pending, which is why nobody has seen it.
- **Fix:** test `not self.world.map_run.has_depth`. Add a serve test with `depth_elsewhere=True`.
- **Size:** S. **Confidence:** confirmed by reading (not run on the tank).

**F2. GO THERE spots are worked out on the event loop and can stall it for hundreds of ms.** Category: speed.
- **Where:** `app/room_feed.py:194` (`_go_of`), `domain/places.py:152-182`.
- **Problem:** each name runs a pairwise `_min_dist` (floor cells × block cells, then × other blocks). The block can be up to `MAX_BLOCK` = 4000 cells. All names are recomputed every time a map frame goes out (up to 1 per second while driving) or the tank moves 0.2 m, as long as a page shows ROOM.
- **Measured on synthetic 160×160 snapshots:**

  | Name on… | Time per name |
  |---|---|
  | a small box | 0.26 ms |
  | a bed joined to a 5 m wall | 36 ms |
  | a block joined to the room's walls | 171 ms |

  LLD §23.4 assumed about 11 ms.
- **Scenario:** two names on walls, ROOM open, a word driving. The loop stalls for more than 300 ms, LeaseDriver's frames stop, and the bridge's deadman ends the word with 7052. The tank stops (fail-safe), but the word fails and the feed stutters.
- **Fix:**
  - Use `cv2.distanceTransform` on the window: one transform for the distance to the block, one for the distance to other blocks. That is O(window cells), well under 1 ms.
  - Also run it in `asyncio.to_thread` on the snapshot, and cache per (place, map seq).
- **Size:** S-M. **Confidence:** measured.

**F3. The speed table is ignored by the Logo words.** Category: architecture (duplicated knowledge).
- **Where:** `serve.py:458` and `sim_serve.py:263` (`lim, _ = load_drive(DRIVE)`); `adapters/skill_link.py:414` (`drive_msg(cmd)` uses the default `SPEED_TABLE`).
- **Scenario:** the owner re-measures `speed_table` in `config/drive.yaml`. `cq-drive` uses the new table; FIND, WANDER and the moves keep the old one. The values match today, so this is drift waiting to happen.
- **Fix:** hand the loaded table to `SkillLink` (or to LeaseDriver).
- **Size:** S. **Confidence:** confirmed.

**F4. Background tasks can die silently.** Category: architecture (robustness).
- **Where:**
  - `app/feed.py:178-195`: `FeedPublisher.run`, including `RoomFeed.tick`, has no try.
  - `app/page_hub.py` `_requests`: the `name` / `unname` branch has no try (the talk branch has one).
- **Scenario:** any exception there ends the task. The `/ai` status freezes, or teach and Talk stop answering for the rest of the session. It only surfaces at shutdown, through `gather(return_exceptions=True)`.
- **Fix:** use the per-iteration "say once, go on" pattern that Asker and PersonStream already use, or a small `supervised(name, coro)` helper.
- **Size:** S. **Confidence:** plausible (I found no concrete trigger).

**F5. Perception has too many jobs, and the sim copies its internals.** Category: SOLID / architecture.
- **Where:** `app/perception.py`, `serve.py:70` (`ServePerception`, 13 members), `sim_serve.py:137-205`.
- **Problem:**
  - Perception does six things: supervising the link, camera and telemetry tasks; the picture pipeline; the staleness rule; handing pictures to the reader; the feed hook; and teach pass-through. `prepare`, `switch` and `discard` only forward to `Models`.
  - `SimPerception` copies `_guarded` and the `_done/_read/_newest/_new` handshake line for line.
- **Fix:**
  - Extract a `PictureBoard` (`next_picture` / `begin` and its bookkeeping) and a `TickGate` (the async non-blocking acquire). Share both.
  - Give PageHub the `Models` port directly and drop teach from Perception.
  - Split `ServePerception` into the runner's `Pictures`, a `BridgeClock` and a supervision check.
- **Size:** M. **Confidence:** confirmed.

**F6. Code on the event loop blocks on `tick_lock`.** Category: speed / architecture.
- **Where:** `app/asker.py:193`, `app/word_questions.py:95` (`copy_book` with `deepcopy` under the lock), `app/home.py:137`.
- **Problem:** this breaks the rule Perception's own docstring states: wait without blocking the event loop. Normally the cost is one tick (6-21 ms) plus the deepcopy.
  - Measured: 24 ms for an oversized book (6400 looked cells, 1600 visits).
  - Reasoned: about 5 ms for an 8 m room.
- **Scenario:** a tick that hangs (a planner bug) freezes the whole loop. The deadman stops the tank, which is safe, but the feed dies and Ctrl-C cannot shut down cleanly.
- **Fix:** use F5's `TickGate`. For questions, let the runner publish a book snapshot after each tick in its thread, so the loop never copies.
- **Size:** S-M. **Confidence:** confirmed (cost partly measured).

**F7. Frame pacing is written twice and has already diverged.** Category: architecture.
- **Where:** `adapters/drive_link.py:27-130` and `adapters/lease_driver.py:21-108`.
- **Problem:** `MIN_GAP_S`, `FRESH_FOR_S` and the keep-alive loop appear in both. After the fresh window, LeaseDriver sends STOP frames and has `STOP_GAP_S`; DriveLink goes silent and sends STOP at once without a gap.
- **Fix:** a pure `FramePacer.decide(now) -> Command | None`, tested once. The adapters keep only the sending.
- **Size:** M. **Confidence:** confirmed.

**F8. The engine is put together in four places.** Category: architecture.
- **Where:** `serve._build`, `sim_serve.build_sim`, `drive.py:208/316`, `objects.py:224`.
- **Problem:** each builds World, Names, calibration and limits its own way. F1 (depth wiring) and F3 (the table) both come from this.
- **Fix:** one `EngineKit.load(paths, models)` returning world, names, limits and table. The roots differ only in their links.
- **Size:** M. **Confidence:** confirmed.

**F9. Two-step construction and a string switch in PageHub / ServeApp.** Category: SOLID.
- **Where:** `page_hub.py:28-50` and `_requests`; `serve.py:156-182`; `feed.py:make_feed`.
- **Problem:**
  - `teacher`, `talk`, `floor_of` and `ball_names` are set after construction. ServeApp mirrors them with pass-through setters, and `make_feed` needs a holder-list trick.
  - `_requests` switches on `t`, with Talk as the catch-all, so the next page message lands in Talk.
  - `apply_words` changes the link, the detector, the names, the World and the publisher. That is a second reason for PageHub to change.
- **Fix:** constructor injection through a `PageServices` dataclass; a handler table keyed by message kind; move `apply_words` into a `WordList` class.
- **Size:** M. **Confidence:** confirmed.

**F10. The battery flag on `/ai` is never set.** Category: architecture (minor).
- **Where:** `serve.py:331`.
- **Problem:** `_telemetry` hard-codes `battery_low=False`, so Thinking's battery mood can never show. Check whether this is intended (the strip may show the battery from the bridge).
- **Size:** S. **Confidence:** confirmed.

## Speed checked and not worth acting on (measured, upper bounds)
Per picture on the loop:
- copy into shared memory: 0.04 ms
- depth resize and float64 copy: 0.5 ms
- feed JPEGs (camera and depth): 1.6 ms, only while a page takes the frame

Off the loop: decode 1.6 ms, in a thread.

That totals 2-4 ms per picture, which is irrelevant at 10-20 pictures/s. The child running detector then depth one after the other matches LLD §5 (they share the Neural Engine). Pipelining would not help while the camera runs no faster than the models. The decision log (keyframes, bit-packed) and the MJPEG parser (bytearray, Content-Length) are efficient.

## Matters of taste
- `SimLink` subclasses the concrete `SkillLink`; a decorator around the Driver and events would be cleaner.
- `words.py` still compares `c.skill == "goto_near"` / `"goto_for"`, and `first_pan` switches on skill names. Both could be `WordSpec` fields.
- `FRESH_FOR_S` 0.5 s is longer than the 300 ms deadman. It is documented (LLD table at line 1206), and STOP frames follow, so I am not reporting it.

## What is good here
- The `Models` port with two implementations: in this process for tests, and in a child process with `add_reader`, a restart / down state machine and a clean shared-memory owner.
- The feed's newest-wins outbox with lazy, encode-once frames.
- The `WORDS` table and the question tables.
- LeaseDriver's fail-safe rules: STOP frames when stale, silence after the lease ends.
- Keep the replayable decision log.
