# Whole-code review: SOLID, structure and efficiency (2026-12-14)

Owner: "do a deep review of the code and check SOLID violations and efficiency and optimization."
Main at `4f0449c` (after the Plan N11 merge). Four read-only reviewers, one per part; the main claims spot-checked
against the code before writing this. Nothing changed in the code. Earlier reviews:
`2026-11-02-ai-engine-architecture-review.md`, `2026-11-04-web-architecture-review.md`.

Severity: **high** - a real cost or a design break that already causes bugs; **medium**; **low**.
Safety features (obstacle brake, deadman, link-loss stop, child-play envelope, game keep-out) were never on the table.

## 0. What is healthy
- **Layering holds** at the port level everywhere: the engine's `domain/` imports no app / adapter / I/O; the bridge's
  `app/ core/ logo/ ports/` include no Arduino / ESP-IDF header, and have no `String`, `std::string`, `std::vector`,
  `std::function` or run-time heap; the Uno's `domain/` never includes `ports/` or `Arduino.h`, only `SafetySupervisor`
  makes motor output, the ISRs only capture.
- **Bridge flash** 48 % (1.45 of 3.01 MB); static internal RAM 37 %.
- The engine's per-picture perception is fine (`Seeing.see` 3.3 ms, map update 0.3 ms).
- From the 2026-11-02 review: F1, F3, F6 (cost maps per snapshot), F8 (decisions log, replay), F9 done.

## 1. Behaviour bugs found by the review (fix first)
| # | Sev | Where | Problem | Fix |
|---|---|---|---|---|
| B1 | high | `domain/drive/game_skills.py:629-632` | **FOLLOW's speed sawtooth:** every replan builds a new `RoamSkill` starting from STOP, so the speed falls 30 → 18 cm/s in one tick (ramp limit 2.5 per tick); measured average ~24 of 30 cm/s. Each replan also resets the progress watch / ways out, so a wedged FOLLOW never starts them. The remaining part of §247's "jerky". | Carry `cmd` and the progress watch into the new route (as `roam.py:446` does for the chase), or `RouteFollower.retarget()` (S-E1). |
| B2 | medium | `game_skills.py:156-158` | **The game skills ramp on a fixed 0.1 s** while ticks come per picture (12-19 /s): ESCAPE's back-off accelerates ~1.9× the owner's 25 cm/s² (§263) at full picture rate, half when pictures stop. | Ramp with the measured, clamped dt (already in `_clock`). |
| B3 | medium | `game_skills.py:475-482`, `631`; `roam.py:315-317` | **ESCAPE / FOLLOW drop the play area:** the inner `RoamSkill` gets no area, so it builds its own cost map without it; ESCAPE picks its spot inside the area but drives the route on a map with none (LLD §28.3: "inside the play area"). Only when AREA is set. | Pass the area from `inp.costs.area`; a sim test: AREA, ESCAPE near the edge. |
| B4 | high | `firmware/uno/scripts/size_gate.py`, `.githooks/pre-commit` | **The Uno is over its own budget and nothing checks it:** `size_gate.py uno` → flash 31 602 / 30 720 B, static RAM 1 564 / 1 536 B, OVER BUDGET; ~480 B left for the stack. The LLD says 28 672 B, the script 30 720 B. | Run the gate in the build (PlatformIO `post:` script) and agree one limit; U1-U6 below bring it back under. |
| B5 | medium | Lite `settings_lite.cpp:108-121` vs `protocol/defs/settings.yaml` | `pid_heading_kp` / `pid_rate_kp`: the YAML (and so the bridge's page) allow 0..100 000; the Lite stores uint16 and refuses > 60 000 with OUT_OF_RANGE. | Generated per-setting min / max / default constants, with a declared Lite narrowing. |

## 2. AI engine - efficiency
| # | Sev | Where | Problem (measured, laptop load 4-5) | Fix |
|---|---|---|---|---|
| E-E1 | high | `domain/drive/footprint.py:152-172` (`highest_cost`, `mean_cost`), callers `planner.py:81, 224` | The footprint cost is read one pose at a time in Python: `Planner.choose` is 89 % of a drive tick, `mean_cost` 57 %. Tick mean 13.0 / p95 15.5 ms (wander) - ~50 % slower than at the Z7 review. | Vectorise per move (all poses × outline points at once), one pass for mean and max. **Measured with E-E2: 4.9 / 5.8 ms, identical paths.** |
| E-E2 | medium | `footprint.py:111-117` (`turn_ok(seen=True)`), `planner.py:100, 141-146, 219` | 1.57 ms per call (vs 0.05 unseen), run every tick and often twice; `spin_ok` computed even when unused. | Vectorise; compute `spin_ok` lazily; memoise `can_spin` within one `choose`. |
| E-E3 | medium | `app/serve.py:645, 796, 810` → `adapters/home_store.py:46-61` | **The home save (`savez_compressed` + `fsync`) runs on the event loop**: 7.5-35 ms, unbounded on a busy disk - inside the `skill_run` handler just before the first word's lease frames (deadman 300 ms), and after words; it stalls telemetry and the game's person stream. | Build the home on the loop (a copy), save it with `asyncio.to_thread` through one coalescing task; await it at shutdown. |
| E-E4 | medium | `adapters/decisions.py:39-52, 158-164` | `decisions.jsonl` writes four full 160×160 map layers every tick: ~18.7 KB a line (real log `n11-floor-4/word-8-1050`: 1.31 MB in 5.7 s), ~0.8 GB per hour of word time with `--record`. | Write a layer only when it changed (a reference to the last), or a keyframe every N ticks; replay unchanged. |
| E-E5 | medium | `domain/sonar_model.py:56-64` | Sonar arcs built radius by radius on the event loop: 0.4 ms at 0.5 m, 4.3 ms at 3.9 m, up to 10 /s. | One numpy broadcast over radii × angles (< 0.5 ms). |
| E-E6 | medium-low | `domain/drive/goals.py:115, 140` | WANDER runs a full Dijkstra (8.7 ms, pure Python) only to test reachability; it sets the tick maximum (~30 ms). | A connected-component / flood fill on the finite cells (< 1 ms). |
| E-E7 | low-medium | `app/perception.py:157, 171`, `app/feed.py:95-101`, `adapters/depth_coreml.py:34`, `app/objects.py:106` | The `/ai` feed encodes every picture (~1.7 ms with depth, ~32 ms/s) even when no page will take it (newest wins); a float32→float64→float32 cast chain copies 2.4 MB per picture; two `np.percentile` calls. | Encode only when a page has room; drop the float64 cast; one percentile call. |
| E-E8 | low | `app/world.py:371`, `costmaps.py`, `route.py` | A new snapshot, cost map (0.3 ms) and route grid (0.9 ms) every tick even when the map did not change; `RoutePlanner` caches one grid, so switching maps in a find tick rebuilds it. | A map version counter; reuse the snapshot / cost maps while unchanged; the grid a lazy property of its cost map. |
| E-E9 | low | `app/room_feed.py:98`, `domain/memory.py:44`, `app/game_serve.py:114-117` | ROOM snapshots 10 /s though the map goes out 1 /s; live memory never pruned in a long session; the person stream polls every 20 ms with no game on. | Check the send gates first; prune after each save; await an event. |

## 3. AI engine - SOLID / structure
| # | Sev | Where | Problem | Fix |
|---|---|---|---|---|
| S-E1 | high | `domain/drive/roam.py` (724 lines, 17 constructor parameters) | Z7 review F4 unfixed and grown: GOTO, FOLLOW and ESCAPE each build a whole `RoamSkill("point")` (with a chase, a second planner, wander / explore / search goals) just to follow a route, and reach into its internals (`state == "recover"`, `_pan`, `planner`). B1 and B3 are bugs of this shape. | Extract a `RouteFollower` (plan, drive, progress watch / ways out, finish rule, `retarget()`, typed phase); GOTO / FOLLOW / ESCAPE use it; `RoamSkill` keeps wander / explore / find on top. |
| S-E2 | medium | `roam.py:351-357`, `chase.py:110-121`, `moves.py:93-103, 292`, `game_skills.py:156` | The tick clock, dt clamp, stale rule and ramp copied in 4-5 skill families - and diverged (B2). `PAN_STEP_DEG` is 8 in chase and 3 in the games: one name, two rules. Three different "slow planner" copies (chase drops `spin_from_deg`, `blind_spin`, `unknown_slows`). | One small `SkillClock` (dt, stale, ramp) used by all; `Planner.slowed()` copying every setting; two names for the two pan steps. |
| S-E3 | medium | `app/serve.py:389-953` | `ServeApp` (~565 lines) owns nine jobs: reconnect, dispatch, settings / notes, three kinds of questions, the word lifecycle, the picture pump, home load / save, teach, the `/ai` feed. | Split: `WordSession`, `Asker`, `HomeKeeper`, `PageHub`; `ServeApp` keeps the connection loop and dispatch. |
| S-E4 | medium | `serve.py:90-95, 98-330`, `adapters/skill_link.py` | A new word touches ~10 places (name tuples, `Start` / parse, `SkillCall`, `skill_call` branches, two factories, `sought`, log head, `call_of`, `_first_pan`, `_save_home_after`); `SkillCall` written to the log field by field and rebuilt by position (13 fields). | A `WORDS: dict[str, WordSpec]` data table; `head(call=asdict(call))` / `SkillCall(**head["call"])`. |
| S-E5 | medium | `app/world.py:15`, `app/objects.py:27-33, 94-118`, `app/drive.py:183, 388` ↔ `app/serve.py:906-1017` | The "pure" World imports the `cq-objects` CLI (which imports adapters and cv2) for `see` / `depth_due`; `drive` and `serve` import each other through function-local imports; two factories and two log heads build the same skills. | `see`, `depth_due`, `DepthFn` into `domain/`; `app/words.py` (one factory, one head), `app/home.py`, `app/paths.py`. |
| S-E6 | medium | `app/perception.py:117`, `serve.py:360-376, 875-886` | Perception is pulled, so serve needs `_OnePuller`, a lock held over a whole detect + depth pass, and a polling pump (Z7 F2 asked for a loop Perception owns). | Perception runs its own loop and publishes the newest picture; the runner awaits it. |
| S-E7 | low-medium | `serve.py:853`, `serve.py:857` + `world.py:194` | The app special-cases `CheckMove.found`; World has `start_word()` but its end and `look_for` swap are done from outside; 21 `.map_run.p.` reach-throughs. | `found` on `SkillOut`; `World.end_word()`, `World.load_home()`. |
| S-E8 | low-medium | `domain/camera.py:21-41`; `room_map.py:215-291`; `depth.py:13`; `thinking.py` | Module-level caches keyed by `id(cal)` (one unbounded, written without its lock); the map holds UI colours and parses skill debug keys; perception imports drive's cost settings; UI text keyed on roam's bare state strings. | A per-calibration `LensTables`; a view module; `StrEnum` phases; a neutral config-types module. |
| S-E9 | low | `questions.py:15` / `game_serve.py:28`; `runner.py:20-31` / `decisions.py:202`; `skill_link.py:24` | `SEEN_S` twice; three identical tick-sink protocols; the bridge link imports the page server for one constant. | Define each once. |

## 4. ESP32 bridge and web pages
| # | Sev | Where | Problem | Fix |
|---|---|---|---|---|
| S-B1 | high | `src/net/link_task.cpp` (395 / 400 lines; R15 said "composition root and loop only", 215 lines at R15.12) | Game policy and message building leaked back in: the in-game blocked → done rewrite (184-191), stall → caught (211-217), `gameCaught` / `gameAskBack` (300-314), the close fan-out (87-92), `announceAiPages` (101-107) - none of it host-tested. Neighbours near the 400 line guard: `run_controller.cpp` 389, `wifi_manager.cpp` 376, `settings_controller.cpp` 373. | Move the game rules into `GameController` (`filterPrimitiveEnd`, `onStall`), a small `ClientLifecycle` fan-out, `announceAiPages` into the AiPages owner. |
| S-B2 | medium | `app/command_router.cpp:53-127`, `core/skill_hub.h:52-136` | The router absorbed the skill-server protocol (hello, things staging, list answers, answer fan-out, person); `SkillHub` holds registration, things, the lease, questions, the page URL, the person and learning. | An `app/SkillServerController`; split `SkillHub` into `ThingsStore`, `DriveLease`, `AskSlot`. |
| S-B3 | medium | `app/settings_controller.cpp:232-273`, `motion_controller.h:66-68` | SettingsController writes MotionController's calibration (`cpm`, roll, coast) through raw pointers and saves it; MotionController saves some of it too ("until Plan P Tasks 9-11" - never done). | `MotionController::setCpm / resetCalib / setGyroScale`, each saving itself; drop the reference accessors. |
| S-B4 | medium | `logo/effects_ai.cpp:95-143`, `logo/effects_text.cpp:60-108`, `core/ws_json_skill.cpp:14-100` | Each engine word is hand-written in four places (parse, text, wire JSON, parallel name arrays kept in step by enum order). | `logogen` emits one descriptor table per word (wire name, text, args); the switches become one loop. |
| S-B5 | low-medium | `core/ws_codec.*`, `core/skill_hub.h`, `logo/*` | `core` and `logo` include each other (`core` needs `run_controller.h` only for `SkillEnd`). | A dependency-free `logo/wire_types.h` (or generated). |
| E-B1 | high | `.bss` / `.data` (`nm firmware.elf`) | ~50 KB of rarely used buffers in **internal** RAM (the RAM WiFi, lwIP, httpd and DMA need): `g_skills` 22.5 KB (two `ThingNames`), the big-reply chain ~18 KB, `g_log` 7.2 KB in `.data`, the out queue ~9.4 KB. | PSRAM via the `logo_worker` placement-new pattern; queues with `xQueueCreateWithCaps(..., MALLOC_CAP_SPIRAM)`; `g_log` zero-initialised. |
| E-B2 | medium | `net/http_server.cpp:166, 196-219`, `app/replies.cpp:20-23` | Every outgoing message is a fixed 392 B queue item copied three times (a 30 B ack moves ~1.2 KB); 40-60 a second; drops silently when full. | A FreeRTOS byte ring buffer in PSRAM, optionally one broadcast record. |
| E-B3 | medium | `net/web_routes.cpp:13-19`, `pack_web.py` | `no-cache` with no ETag: every page switch re-sends 25-34 KB gzipped over the radio that carries drive / STOP / camera. | An ETag per asset from `pack_web.py`; answer 304 on `If-None-Match`; keep `no-cache`. |
| E-B4 | medium | `web/logo.html:401, 414-450` | The path is redrawn on every `logo_pose` (10 Hz): two draws, a forced layout, canvas reallocated, colours from `getComputedStyle`, and `driven` never thinned (~6 000 points after 10 min). | Through the page's rAF `soon()`; resize only on change; cache colours; thin `driven`. |
| E-B5 | medium | `web/ai.html:471-516`, `room.js:58-66, 178-208` | Camera frames: no in-flight limit (an older frame can replace a newer one), colours per frame, a new `ImageData` per frame, headers decoded twice. ROOM map fully redrawn on every 10 Hz status (12 `getComputedStyle`, a flood fill), list rebuilt while hidden. | One frame in flight; cached colours; one ImageData; an offscreen map redrawn only on `map`; rAF. |
| E-B6 | low | `net/http_server.cpp:112, 146`; `main.cpp` `logStatus`; `logo_http.cpp:83-97`; `telemetry_publisher.cpp:19` | Every WS frame fully parsed twice; no heap / stack high-water figures at run time; one HTTP chunk per saved program; `tds` rebuilt per client. | A kind-only reader; log free internal heap, largest block, stack high-waters; batch the chunks; build `tds` once. |
| S-W1 | low | `basic_drive.html:349-356`, `pack_web.py:45` | Still from the 2026-11-04 web review: a second battery curve and RSSI mapping; page budgets raised each plan with no written policy; HTML pages outside the size check. | As that review. |

## 5. Uno firmware, generators, tools
| # | Sev | Where | Problem | Fix (measured in a scratch copy) |
|---|---|---|---|---|
| U1 | high | `lite/lite_comms.cpp:18`, `lite/lite_app.h:39-100` | `g_lite` puts 797 B of flash into `.data` for 52 non-zero bytes (one non-zero default moves the whole struct). | Split the ten members with non-zero defaults into a small `.data` struct; the rest `.bss`: **-560 B flash**, no default changed. (An out-of-line constructor is worse: +872 B.) |
| U2 | medium | `lite/lite_comms.cpp:24-46` (= `app/comms.cpp:62-86`) | `sendMsg` encodes, copies, CRCs - then checks for room, repeating it every loop while the UART is full. | Check room first, encode straight into the TX buffer: **-184 B flash**, -48 B stack per send. |
| U3 | medium | `domain/util/scheduler.h:8-13`, `lite/lite_app.cpp:32-48` | 15 tasks × 14 B in `.data`; only `next_due` changes; every period / phase is a multiple of 2.5 ms. | uint16 counts of 2.5 ms: **-60 B RAM, -28 B flash**; a PROGMEM table + RAM `next_due[]` ~-150 B RAM (estimate). |
| U4 | low | `domain/ui/annunciator.cpp:39-104` | Bump / Override / parking / calibrating branches compiled into the Lite, inputs always 0. | Compile-time feature parameter: **-240 B flash, -10 B RAM**. |
| U5 | low | `drivers/motor_uno.cpp:14-25` | `analogWrite` linked only for D5 / D6 (Timer0). | Write `OCR0x` directly (Uno only, clear `COM0x1` at 0): **-146 B**. |
| U6 | low | `lite_ui.cpp:47-51`, `annunciator.cpp:8-12`, `lite_routes.cpp:146-149`; `setFast` ×2 | The same sound helper three times; small duplicates. | One `playCatalogue()`: **-114 B**; one `setFast`. |
| | | **U1-U6 together** | | **measured 30 426 B flash (-1 176), 1 494 B RAM (-70)**: under both limits. |
| U7 | medium | `lite_comms.cpp` ≈ `app/comms.cpp`; `lite_frames.cpp:25-33` + `app/routes.cpp:73-75` | The comms layer copied between Lite and Mega; the YAML `ack:` flag loaded by protogen but never emitted, so ack rules are hand copies in two firmwares; the Lite frame list in three switches. | One shared TX helper (U2); protogen emits `kAck`; one PROGMEM route table. |
| U8 | medium | `lite/lite_control.cpp:132-169` | The safety-relevant drive pipeline order (latch → ramp reset → degraded cap → soft-stop) lives in `lite/`, which the native tests never compile: only its parts are tested. | A pure `domain/lite` function on a plain input struct; `lite/` keeps the globals and ports. |
| U9 | low | `encoder_lite.cpp:17`, `yaw_lite.h:13`, `heading_hold_lite.cpp:57`, `lite_app.cpp:77-83` | 32-bit divisions in the 10 ms tick that can be 16-bit or done once; no overrun / load figure on the Lite. | As listed; overruns in TELEM_SLOW. |
| U10 | low | `tools/smoke/bridge_echo.py:26, 72`, `ask_time.py:26`, `logogen/cli.py:28` | A hand-rolled WS client (recurses, never answers pings) beside `websockets` elsewhere; a private `logo._check` import; logogen writes without `encoding="utf-8"` (words.h has non-ASCII). | One client; a public check; the encoding. |

## 6. Recommended order
1. **Bugs:** B1-B3 (engine, small, with sim tests), B4 + U1-U6 (Uno back under budget, gate in the build), B5.
2. **Cheap, large wins:** E-E1/E-E2 (2.7× faster ticks), E-E3 (home save off the loop), E-B1 (~50 KB internal RAM), E-E4 (log size).
3. **Structure, as their own plans (design first):** S-E1 `RouteFollower` + S-E2 `SkillClock`; S-E3..S-E6 the serve split and word table; S-B1..S-B4 the bridge's game / skill-server controllers and the generated word table; U7/U8.
4. The rest as they come up.

## 7. Status (2026-12-14, branch `fix-review-bugs`, design-notes §286-§289)
- **Done:** B1-B5; E-E1..E-E5, E-E6, E-E7, E-E8, E-E9; S-E2, S-E3, S-E4, S-E5, S-E7, S-E8, S-E9; E-B1..E-B6; S-B1,
  S-B2, S-B3, S-B5; S-W1 (two of three points); U1-U10.
- **Partly:** S-E1 (`RouteFollower` used by SETXY, GOTO, FOLLOW, ESCAPE; WANDER / EXPLORE / FIND still their own drive).
- **Not done, with reasons:** S-E6 (Perception's own loop - timing against the deadman, needs the tank); S-B4 (needs a
  schema in `words.yaml`; a golden wire test guards it); S-W1's "HTML pages in the size check"; the generators' shared
  write/check loop (U10, separate packages).
- **Tank test pending** for all of it.
