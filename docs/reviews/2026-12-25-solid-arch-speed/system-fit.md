# System-fit review: how the pieces fit together (read-only, 2026-12-25)

## Verdict

The split of jobs between the parts is right for safety. The Uno has the last word on the deadman, the obstacle brake, the envelope and stall. The bridge has the last word on the lease, the game keep-out and stopping a run. The engine only proposes moves. Two things are already single-sourced and work well: the UART protocol (protogen produces C++, Python, test vectors and docs) and the Logo language (one C++ implementation, reused by the bridge, `cq-logo-run` and Talk's `--check`).

The weak seam is the **second protocol**: the WebSocket JSON between pages, bridge and engine. It is written by hand in C++, JS and Python. The engine also copies about a dozen bridge limits, linked only by comments. That is where drift is already happening (F3), and it is what will hurt most when a second robot type arrives (F5).

## Findings, most important first

**F1. Safety, latent. The game keep-out only covers DRIVE frames.**
- Where: `firmware/esp32/src/core/body_link.h:99-104` (`sendDrive` + `DriveGateFn`) and `core/motion_router.cpp:13-24`.
- Problem: the keep-out sits on the one exit every DRIVE takes, which is right for today. But `routeTurn`, `routeMove` and `routeDriveRate` already return `Route::kForward` when a body reports `CapBit::kMove`, `kTurn` or `kDriveRate`. A body that runs TURN/MOVE itself (the Mega Full profile, or the next robot) would move the tracks through frames the game gate never sees.
- Today: the bridge answers `kForward` with `kUnavailable`, and nothing on the bridge encodes TURN/MOVE frames (checked with grep). So this is not live.
- Fix: before `kForward` is ever wired, make the gate refuse every non-DRIVE motion route while game mode is not Off. Pin this with a host test now. Better still, move the rule into one "motion leaves the bridge" choke point that covers every motion frame.
- Size S. Confirmed by reading (latent).

**F2. Architecture. The WebSocket protocol is hand-written in three languages.**
- Where: `core/ws_codec.cpp:22-40` (about 40 command kinds), `ws_json_*.cpp` (`snprintf` builders), the pages (about 45 `t:` names in `web/*.js` / `*.html`), and the engine (about 30 `"t":` dicts and `parse_event` in `adapters/skill_link.py:200-245`).
- Some of it is already generated: `logogen` emits the engine-word wire keys for C++ (the outcome of the 12-14 review's S-B4), and `ai-engine/tests/test_words_wire.py` checks `WORDS` against the `skill:` blocks in words.yaml.
- Not checked anywhere:
  - `ask:` names against `word_questions.QUESTIONS`.
  - `end_words` (generated for C++ only) against the literals in `domain/drive/moves.py:382-442`.
  - `skill_failed` reasons in `kSkillReasons` (`ws_codec.cpp:133-139`) against `lease_driver._WIRE` and the `Result` enum.
  - The 70xx codes against their texts.
- Consequence: an `ended` word the bridge doesn't know makes `readEnded` fail (`ws_codec_keys.cpp:273`), so the whole `skill_done` is refused. The word is then likely to end as a false 7052 (plausible, last step not traced).
- Fix, in three steps:
  - (a) S: extend `test_words_wire.py` to cover asks, end words and reasons.
  - (b) M: have `logogen` also write a Python module (wire names, keys, end words, reason→code→text) and the C++ reason table.
  - (c) L, optional: a `messages.yaml` for the skill and feed messages that generates the codec tables.
- Confidence: confirmed by reading.

**F3. Architecture. A confirmed drift: the same failure shows two different messages.**
- Where: `ai-engine/src/conqueror_ai/domain/thinking.py:23-32` and `ws_codec.cpp:138`.
- Problem: a skill that breaks sends `skill_failed "stale"`. The bridge maps that to `kRefused`, which is **7064** ("The AI helper couldn't do that just then"). The engine's `/ai` thought bubble shows `FAILED_SAY["stale"]` = "The AI helper stopped answering", which is **7052**'s text. The path is `word_session.py:167-171`, `publisher.ended(reason)`.
- Consequence: `/logo` and `/ai` tell the child two different things about one event.
- Also: `no_place` and `no_frame` are missing from `FAILED_SAY` (they show "I stopped."), and `web/logo.js:273` has its own 7046 text.
- Fix: build `FAILED_SAY` from the words.yaml `errors:` table through the code mapping in F2(b).
- Size S. Confirmed by reading.

**F4. Architecture. Bridge limits are copied into the engine by comment.**
- Engine side:
  - `domain/drive/game_skills.py:37,40,65,70`: `BLIND_TURN_M` = `kBlindTurnCm`, `TURN_FROM_M` = `kTurnCm`, `RUN_MAX_S` 2.8 "in the bridge's 3 s", `RUN_GAP_S` = `kRunGapMs`.
  - `domain/person.py:34`: `CONFIRM_PICS` = `kConfirmPics`.
  - `adapters/skill_link.py:27-29`: `FRAME_MAX` 190 for the bridge's 200-byte path, `THING_MAX_BYTES`.
  - `lease_driver.py:21-24` and `drive_link.py:28-29`: 25 frames/s and the 300 ms deadman.
  - `domain/sim_world.py:27`: `DEADMAN_S`.
- Which way it fails: the bridge decides, so drift produces held moves (7065/7066), refused frames or run-away ends. It does not produce unsafe moves. It is still the kind of change that costs a floor session.
- Fix: one `limits.yaml` that generates `game_mode.h` / `keep_out.h` / `motion_config.h` constants and a Python module, or the bridge sends its limits in `welcome` and the engine reads them.
- Size M. Confirmed by reading.

**F5. Architecture. Nothing is ready for a second robot type (spec 0 §1, point 6: "the robot type can change, the words stay").**
- Body facts are spread across:
  - `domain/drive/limits.py:36-38` (body front and half-width)
  - `core/motion_config.h:69` (`kTrackWidthCm`)
  - `domain/drive/sim.py:32-40` (camera position, height, reach)
  - `keep_out.h` (`kReachCm`)
  - words.yaml `look_deg AHEAD`, which must equal the engine's `DRIVE_TILT_DEG` (one test checks this)
  - `config/calibration.yaml`
- Tank actions are fixed in the language core:
  - `logo::ActKind` `kMove/kTurn/kArc/kPivot/kGo`
  - `LogoController::carry` / `isMotion` (`app/logo_actions.cpp:46-66`)
  - one words.yaml mixing core language, tank body words and engine words
- Consequence: adding `REACH` / `GRAB` means touching words.yaml, the Vm's `Action`, `LogoController`, the motion service and the engine's `Limits`.
- Fix (design first):
  - A robot profile (geometry, capabilities, limits) that generates C++ and Python, which also absorbs F4.
  - Split words.yaml into a core plus capability packs (`mobile`, `camera`, `ai`, later `arm`), extending `needs:` to cover capabilities.
  - `carry` dispatches through one port per capability.
- Size L. Confirmed by reading.

**F6. SOLID. `World` has several reasons to change, and the sim lives inside it.**
- Where: `ai-engine/src/conqueror_ai/app/world.py:160-450`.
- Problem: one class holds the map run, the person watch, sonar, the run book's writes between words (glimpses, maybes, outside, visits), the goal and LOOKFOR, home memory and the cost-map cache. `on_sim` (`:373-410`) repeats `on_picture`'s steps for simulated pictures, so every change to the picture path has to be made twice.
- Fix:
  - Move the run-book writes into a `RunBookWriter` (`_into_book`, `_visit`, `saw_outside`).
  - Keep `World` as a thin facade that hands out `SkillInput`.
  - Turn `SimPicture` into the same "gated picture" input inside the sim adapter, so `World` has one entry point.
- The 12-24 review noted file size only, not this split. Size M. Confirmed by reading.

**F7. Speed. The engine's drive pacing adds avoidable delay.**
- Where: `adapters/lease_driver.py:21-23, 55-60`.
- Problem: `MIN_GAP_S` is 80 ms and the keep-alive loop polls every 20 ms. Pictures arrive every 53-85 ms, so about half of the picture-driven commands wait 20-100 ms before they are sent. The bridge would accept one every 40 ms (25/s).
- Picture to track, step by step (m = measured, r = reasoned):

| Step | Time |
|---|---|
| Picture age on arrival | 94-96 ms (m, design-notes §110) |
| Decode | ~4 ms (r) |
| Models | ~53 ms (m, from 18.8 pictures/s) |
| World + seeing | ~5-10 ms (r) |
| Skill tick | 10-30 ms (r) |
| Pacing | 0-100 ms (r) |
| WiFi | 5-20 ms (r) |
| Wait for the next TELEM_FAST, when the motion service sends the DRIVE | up to 20 ms (r) |
| Uno control tick | up to 10 ms (r) |
| **Total** | **about 200-330 ms** |

- That total is close to the engine's `PERSON_LEAD_S = 0.3` (`moves.py:66`). The bridge keep-out still protects (it adds 300 ms of reaction time), but the engine's plan may be optimistic.
- Fix:
  - `MIN_GAP_S` about 45 ms, still under 25/s.
  - Wake at the exact end of the gap (a timer or `asyncio.Event`) instead of polling every 20 ms.
  - Leave `KEEP_S`, `FRESH_FOR_S` and the bridge's 300 ms deadman unchanged.
  - Log the time from picture capture to frame sent in `decisions.jsonl`, and check that against 0.3 s.
- `DriveLink` repeats the same pacing constants: one shared pacer class would serve both.
- Size S. Confidence: plausible (the latency chain is reasoned; the inputs are measured).

**F8. Speed, minor. The feed's JPEGs are made on the event loop.**
- Where: `adapters/feed_server.py:147-168` (`_bytes` → `item()`).
- Measured: `cam_jpeg` 0.5 ms, `depth_jpeg` 1.6-6 ms at 640×480. The laptop's load average was 5-58 during the runs, so these are upper bounds. It only happens while a page watches, about 20 times a second.
- The earlier p95 lateness of 1.3 ms says it is acceptable today. When a game runs alongside a watching page, `await asyncio.to_thread(item)` would be cheap insurance.
- Size S. Measured.

### Drive latency from a page (reasoned)

Each stage of a stick drive and its delay:

| Stage | Delay |
|---|---|
| Page resend (`basic_drive.html:248`, `DRIVE_MS` 50) | up to 50 ms |
| WiFi | 5-30 ms |
| HTTP task to the link task's 2 ms loop | up to 2 ms |
| UART DRIVE frame (about 15 B at 25 B/ms) | about 0.6 ms |
| Uno link watch and control (10 ms ticks, `scheduler.h:10`) | up to 20 ms |
| **Total** | **about 20-60 ms, mostly WiFi and the resend period** |

A `drive_rate` stream also waits up to 20 ms for the 50 Hz TELEM_FAST step. Nothing here needs changing.

### State machines that exist twice

- The engine doesn't copy the game state machine. It gets `game on/off` and copies the *rules* (F4), and the bridge stays the one authority.
- The lease is two cooperating halves, which is fine: `SkillHub`/`DriveLease` on the bridge and `LeaseDriver.refused` in the engine.
- The deadman exists four times (Uno, bridge rate deadman, engine keep-alive, the sim's `DEADMAN_S`). Only the first two are safety; the others should take the generated value (F4).
- The sound list exists three times (protocol `SoundId`, `ws_codec.cpp` `kSoundNames`, words.yaml presets, plus `basic_drive.html`). Only the C++ copy is checked by count.

## Matters of taste, not defects

- The 200-byte cap on WebSocket messages forces lists to be sent in parts. That is a fair trade for fixed buffers.
- `FRESH_FOR_S` 0.5 s repeats the last moving command through a short picture gap. It is a deliberate choice, and the Uno's brake and the game's 300 ms stale rule sit under it.

## What is good here

- The UART protocol is generated end to end, with vectors in both languages.
- There is one Logo implementation, built for the tank, the laptop sim and Talk's check, so the sim really runs the tank's code.
- Every DRIVE leaves through one gated `sendDrive`. The engine can only ask; the bridge and the Uno decide.
- Where generation has started (the logogen engine-word table, `test_words_wire.py`, `words.json` for the pages), drift has stopped. Extend that pattern rather than adding new mechanisms.
