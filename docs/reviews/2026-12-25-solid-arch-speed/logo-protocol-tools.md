# Review: Logo spec and generator, protocol generator, tools, scripts

## Verdict
The generated/hand-written split is mostly right. `protogen` owns the UART frames, with vectors and a breaking-change diff. `logogen` owns words, limits, errors, the engine-word wire table, the library image and the conformance cases. Both share one write/check loop (`gencheck`), and the pre-commit hook runs both. Where the engine side is still hand-written, tests read `words.yaml` to catch drift (`ai-engine/tests/test_words_wire.py`, `test_moves.py`, `test_serve_game.py`).

The remaining hand copies fall into two groups:
- A few small facts that cross from one generator's domain into another: link timing, sounds, and the "moves" flag.
- One large gap: the JSON WebSocket protocol has no single source.

Nothing in this area is hot at the robot's rates. The biggest cost is the sim's wall-clock design, which makes a full round take about 3 hours. I found no safety weakening. A1 and A2 are safety-adjacent: the numbers and flags behind safety behaviour live as hand literals or as guesses.

## Findings (most important first)

**A1 - architecture (safety-adjacent): link timing is hand-copied in both firmwares**
- **Where:** `firmware/uno/src/domain/comms/link_session.h:12` (`kLinkTimeoutMs = 300`), `firmware/uno/src/lite/lite_control.cpp:15` (`kDeadmanMs = 300 // full default (setting 15)`), `firmware/esp32/src/core/body_link.h:20` (`kHeartbeatMs = 100`).
- **Problem:** The protocol has `meta.yaml` and the setting-15 default (300 in the generated `kSettingDescriptors`). But the heartbeat-to-link-loss contract exists only as prose in `body_frames.yaml` (HEARTBEAT doc: "100 ms ... 300 ms"). There is no named generated constant and no check of the ratio.
- **Scenario:** Someone retunes one side, for example raising the Lite deadman by hand to 1000 while chasing a flapping link. Link-loss quietly loosens and no generator or test notices. Or the ESP32 heartbeat drifts to 250 ms and the link flaps. That fails safe, but it is confusing.
- **Fix:** Add `heartbeat_ms` and `link_timeout_ms` to `meta.yaml`. Have protogen emit `kHeartbeatMs` / `kLinkTimeoutMs` and named setting defaults (`kSettingDefaultDeadman`). Add a validator rule such as `2 * heartbeat < link_timeout`. Both firmwares then use the generated names.
- **Size:** S. **Confidence:** confirmed by reading.

**A2 - architecture (safety-adjacent): the safety flag "moves" is guessed from the editor's colour group**
- **Where:** `logo/generator/logogen/emit.py:62` `_moves()` returns `group in ("move","turn") or name == "LOOK"`. Its only reader is `firmware/esp32/src/logo/checker_launch.cpp:38` (7057: no motion inside LAUNCH).
- **Problem:** A UI choice (the colour a word gets in the editor) decides a run-time rule (which words may move the tank). Every moving word is flagged correctly today (checked: all 99 words). But a future skill in group `sense`, or another camera word like LOOK, would silently be allowed inside a LAUNCH part. RULEOUT and MISSED (asks, group `move`) are refused for no reason.
- **Fix:** Add an explicit `moves:` field to `words.yaml`. In `model.py`, require `moves: true` for every `wire.skill` and every word that needs encoders. Drop the group heuristic.
- **Size:** S. **Confidence:** confirmed.

**A3 - architecture: Logo's sound list is a hand copy of protocol `SoundId`, mapped by position**
- **Where:** `logo/spec/words.yaml:46` (its comment says "protocol SoundId 1-24") vs `protocol/defs/enums.yaml:31`. The firmware maps by index: `effects.cpp:186` `sound_id = i + 1` and `effects_text.cpp:51` `kSounds[a.sound_id - 1]`. The only guard is `TEST_ASSERT_EQUAL(24, kSoundsCount)`.
- **Scenario:** A sound is inserted or renumbered in `enums.yaml`. `SOUND FANFARE` then plays a different sound, and no check fails unless the count changes.
- **Fix:** Have logogen read `enums.yaml` `SoundId` and emit names paired with ids. If you want to keep the generators separate, add a gencheck-time assertion that names and order match.
- **Size:** S. **Confidence:** confirmed.

**A4 - architecture: the JSON WebSocket protocol has no single source**
- **Problem:** About 45 distinct `"t"` message types (hello, drive, drive_rate, stop, calib, logo_run, skill_start/ask/drive/done/failed/answer/..., person, ...) are written by hand in:
  - C++: `ws_codec*.cpp`, `ws_json_skill.cpp`
  - JS: `link.js` and the pages
  - Python: `skill_link.py`, `bridge_ws.py`, `drive_link.py`, `feed_server.py`
  - smoke tools: `bridge_echo.py`, `fake_person.py`, `game_cap.py`, ...

  `"proto": 1` appears literally in four engine adapters. The message shapes are documented only as prose spread across bridge LLD revisions (for example lines 2766 and 4310). `test_engine_word_golden` freezes the bridge's bytes, but the engine never reads that golden file.
- **Consequence:** These messages carry the drive lease and `skill_drive`, the path the 300 ms lease deadman watches. A renamed key passes each side's own tests and fails only on the floor, typically as 7052.
- **Fix (incremental):** Add `protocol/defs/ws.yaml` with message names, keys, types and the proto version, starting with the `skill_*` set. Generate C++ key constants or a parse table, a JS constants module, and Python `TypedDict` / `Literal` definitions. Write golden JSON vectors that both the Unity tests and pytest consume, as `protocol/vectors/frames.json` already does for UART.
- **Size:** L (M for the skill subset). **Confidence:** confirmed by reading.

**S1 - speed / architecture: the sim runs on wall-clock time**
- **Where:** `tools/sim/compare.py`, `ai-engine/.../sim_serve.py:65` (`SimClock` = `time.monotonic`).
- **Cost (from the README, not measured by me):** One `today` set takes about 45 minutes and a full `both` round about 3 hours. The noise forces 3 runs per case, a canary process, and "stalled" bookkeeping. Cases run one after another, and a laptop load above 2 produced 13 out of 42 false 7052s.
- **Fix:** `SimClock` is already a seam. Make it a lock-step virtual clock: `host_link` sends tick frames to `cq-logo-run`, and the runner's lease and deadman timers read the same virtual time. Runs become deterministic (one run per case), faster than real time, and parallel across cases. The real-time path stays for soak tests. The 300 ms deadman logic is unchanged; only the clock source moves.
- **Size:** L. **Confidence:** reasoned.

**S2 - architecture: the sim judges runs by scraping log lines with regexes**
- **Where:** `tools/sim/compare.py:38-39` (`RESULT` / `TOTAL` regexes over `engine.log`).
- **Problem:** Rewording a log line silently turns touches or visited cells into `None`, and the verdict treats that as a pass or a skip.
- **Fix:** Have the engine emit one JSON result line, as the runner's `{"fd":0,"end":...}` line already is.
- **Size:** S. **Confidence:** confirmed.

**A5 - architecture: nothing checks whether the `cq-logo-run` binary is stale**
- **Where:** `tools/sim/build_runner.sh` copies the binary into git-ignored `tools/sim/bin/`. `compare.py` and `tools/talk/measure.py:33` only check that it exists.
- **Scenario:** After a Logo or library change, the sim and Talk measuring checks run the old checker and library. The billed Talk run would then score against stale rules.
- **Fix:** Stamp the build with a hash of the logo, firmware Logo and generated sources, and refuse a mismatch.
- **Size:** S. **Confidence:** plausible (a workflow risk, not observed).

**Small items (real, S each)**
- **uint8_t counts without generator checks:** `emit.py` writes `uint8_t kWordCount` (99 today), `kErrorCount` (67), and uint8 word indexes in `Alias` / `EngineWord` without asserting below 256. Count assignments would truncate with only a warning (reasoned). Add asserts in `model.load`.
- **Error texts restate limits:** 7041 "(5 minutes)" and 7063 "(15 minutes)" in `words.yaml` repeat `run_time_s` and `game_run_time_s`. Fill them from `limits` in the generator.
- **The bridge borrows the Uno's generated header:** the ESP32 reaches it through `-I ../uno/src/generated` (`platformio.ini:23,58,66`). The protocol header should live in a neutral generated folder, for example `protocol/generated/cpp/`.

**Taste (not defects)**
- **Parallel lookup tables:** `emit_cpp.py` keeps `CTYPE` / `UTYPE` / `SUFFIX` / `WIRE_ENUM` keyed by wire type, and `wire.py` has its own `FMT`. One `WireType` record in the model would do. Likewise `emit.TYPE_ENUM` repeats `model.TYPES`.
- **A second Logo parser in Python:** `model.check_library` re-parses TO/END/OUTPUT by hand. It is acceptable because the firmware's native image test compiles the real library, but it can disagree with the C++ reader.
- **Engine wire names are hand-written but test-guarded:** generating a small Python `wire_words.py` (skill / ask names, keys, end words) from `words.yaml` would replace compare-tests with imports. This is optional while the tests exist.
- **`render_words_h` is one large function:** about 120 lines that know words, presets, errors, limits and the library. Split it per section if it grows again.

## Speed: nothing to fix
- `words.json` (measured): 29.7 KB raw, 3.6 KB gzipped as served. Minifying would save about 0.2 KB gzipped, which is not worth doing.
- `findWord` (reasoned): about 107 string compares per name token, only when compiling or checking. An 8 KB program costs a few milliseconds on the ESP32.
- The Python frame parser runs byte by byte with resync replay (reasoned). Only `uno_smoke.py` uses it, so it does not matter.
- The generators run only at commit time.

## What is good here
- `words.yaml` is the one source for the reader, checker, editor (`words.json`), engine-word wire table, library image and both conformance suites. The engine side is pinned by tests that read the same YAML.
- `protogen` (validator, vectors, `diff`), the shared `gencheck`, and the pre-commit hook that runs both checks are the right shape; extend them rather than replace them.
- `host_link.py` keeps the sim to loopback and uses the tank's own Logo runner, so the sim exercises real firmware code.
