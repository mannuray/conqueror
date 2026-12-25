# Whole-code review: SOLID, architecture and speed (2026-12-25)

Owner 2026-12-25: "did you do deep review for all the code for solid and optimization and arch" → "yes".
Seven read-only reviewers (one per area plus one on how the parts fit), each told not to repeat the 2026-12-24
standards review. Their full reports are in [`2026-12-25-solid-arch-speed/`](2026-12-25-solid-arch-speed/):
`uno.md`, `bridge-core.md`, `bridge-net-web.md`, `engine-domain.md`, `engine-app-adapters.md`,
`logo-protocol-tools.md`, `system-fit.md`. Speed numbers marked *measured* were taken on the laptop under load (load
average 4-13), so they are upper bounds.

**Overall:** the shape is right and worth keeping:
- The safety authority sits low: the Uno owns the deadman, brake and envelope, and the bridge owns the lease and
  keep-out.
- Every DRIVE leaves through one gated `sendDrive`.
- The deciders are pure and host-tested.
- The UART protocol and the Logo language are each generated from one source.
- The decision log is replayable.

The debts are:
- a live bug and a few safety gaps that are latent today (P1 below);
- a handful of speed spots, two of which can end a word with 7052;
- knowledge copied by hand across C++, JS and Python, mostly the WebSocket JSON and the bridge's limits;
- a few classes with too many jobs.

Checked by me against the code (not only the reviewers' word): P1.1, P1.2, P1.3, P1.4 and the mechanism of P1.5.

## P1. Safety and live bugs (small, fix first)

| # | Finding | Where | Size |
|---|---|---|---|
| 1 | **Live bug: FIND and EXPLORE are refused on the real tank** (7064) since Spec 12. `word_session` checks `map_run.depth is None`, and `serve` now always passes `depth=None` (the models run in their own process); it should check `has_depth`. The sim passes a depth function, so it hides the bug. | engine-app F1, `app/word_session.py:124` | S |
| 2 | **The Uno's STOP, deadman and link loss slow down through the acceleration ramp.** At `accel_limit` 10 (allowed) a stop from full takes ~5 s; with an envelope `accel_cap` of 1, ~10 s, with PWM held at `db_keep` meanwhile. Latent: defaults give ~0.25 s, and the game sends `accel_cap` 0. Fix: stopping gets its own fastest rate; the caps apply only when speeding up. | uno S1, `drive_mix_lite.cpp:93`, `drive_pipeline_lite.h:130` | S |
| 3 | **FACE / ORBIT / ESCAPE / FOLLOW ignore `map_ok`**: on frozen telemetry they keep commanding ~2 s on a stale pose; the deadman never fires because frames keep flowing. Every other skill halts at once and ends STALE after 2 s. | engine-domain S1, `drive/game_skills.py` | S |
| 4 | **A game run is detected from a hand list** (`CAUGHT?` / `FACE` / `ESCAPE` / `FOLLOW` in `checker.cpp`). A new word with a person input would run with no envelope and no keep-out. Also: an unwired `game_start` / drive-gate hook fails open. Fix: a generated `game` flag per word (refuse a person input without it) and hooks that fail closed. | bridge-core F1, F2 | S |
| 5 | **The help-page STOP may stop the tank yet say "Couldn't reach the tank"**: `bar.js` sends hello, stop, logo_stop at once; STOP jumps the queue ahead of the socket's open, so the STOP is applied but never acked. Check on the tank. | bridge-net F1, `drive_controller.cpp:87` | S |
| 6 | **Logo list words walk the whole list, but the slice budget counts instructions.** A big list can hold the link task for 1-2 s (STOP waits, the heartbeat is late, the watchdog can restart the bridge). | bridge-core F3, `vm_lists.cpp:169` | S-M |
| 7 | **Whether a word may move (refused inside LAUNCH) is guessed from its editor colour group.** Correct for all 99 words today; a new skill in another group would slip through. Fix: an explicit `moves:` field. | logo A2, `logogen/emit.py:62` | S |
| 8 | **Link timing (100 ms heartbeat, 300 ms link loss / deadman) is hand-copied in both firmwares.** No generated constant, no check that one fits the other. | logo A1 | S |
| 9 | **The keep-out covers DRIVE frames only.** TURN / MOVE / DRIVE_RATE forwarded to a body that runs them itself would bypass it. Not wired today. Pin with a test and refuse non-DRIVE motion in game mode. | system F1, `motion_router.cpp` | S |
| 10 | **BLOCKED on the Uno is a short pulse; the bridge and the sim treat it as lasting.** `MoveController::blockedTooLong` can hardly fire on the tank, and the sim tests behaviour the tank doesn't have. | uno A1 | S |
| 11 | **The Lite's setting ranges are hand copies of `settings.yaml`, with no stop < slow order check.** `obstacle_slow` ≤ `obstacle_stop` silently turns off the slow zone. | uno A2 | S |

## P2. Speed (each measured or reasoned in the area report)

| # | Finding | Effect | Size |
|---|---|---|---|
| 1 | GO THERE spots for the ROOM tab computed pairwise on the event loop. *Measured* 36-171 ms per name on walls. | A loop stall over 300 ms ends a driving word with 7052 | S-M |
| 2 | ESCAPE's `pass_plan` asks for up to 120 routes; a "no way" route searches the whole grid. *Measured* 1.8 s in one walled-in case (53-72 ms usually). Fix: check connected components first. | The game freezes after the back-off; the deadman stops the tank | S-M |
| 3 | `depth_tilt_deg` drops into numpy's masked median. *Measured* ~8 of 22 ms per picture, plus recomputed ray tables. The floor-depth cache is keyed on pan, which it does not depend on (misses while panning). | ~22 → ~10 ms per picture; less GIL time | S |
| 4 | Coast and roll-on saved to flash (NVS) on the link task after most turns and moves, while the next primitive runs. | A few to tens of ms each; flash wear | S |
| 5 | Engine drive pacing: an 80 ms minimum gap and a 20 ms poll delay most commands by 20-100 ms. Picture-to-track ~200-330 ms against the engine's 0.3 s person lead. The pacing is copied (and already different) in `DriveLink` / `LeaseDriver`. | A tighter game reaction; one pacer | S |
| 6 | Event-loop code blocks on `tick_lock` (asker, questions' `deepcopy`, home). *Measured* up to 24 ms. | A hung tick freezes the whole loop | S-M |
| 7 | One httpd task receives every STOP and also does blocking sends (up to 1 s per stuck phone). | A laptop STOP can wait behind a phone's stuck send during a run | M |
| 8 | Two camera viewers probably split the frames instead of sharing them (engine + phone each get about half). Check on the tank. | Fewer pictures for the map and the person watch | M |
| 9 | Uno RAM: 36 B free. The task table (150 B) can move to PROGMEM (~90 B back). Loop timing and drops are not reported. | Room for the next Uno feature; timing visible | S |

## P3. Architecture and SOLID (design first; when next touched unless noted)

- **One source for the WebSocket JSON** (pages ↔ bridge ↔ engine), written by hand in C++, JS and Python.
  - It has already drifted: one engine failure shows 7064 on `/logo` but 7052's text on `/ai`.
  - The steps:
    - extend `test_words_wire.py` to cover asks, end words and reasons (S);
    - logogen writes a Python module of wire names and the reason → code → text table (M);
    - later, an optional `ws.yaml` (L).
  - system F2-F3, logo A4.
- **The bridge's limits are copied into the engine by comment:** game timings, deadman, frame sizes. Use one
  `limits.yaml`, or the bridge sends them in `welcome`. (system F4, engine-domain A6)
- **The bridge's wiring exists twice, tank and sim:** ~150-200 identical lines of hooks, safety-relevant. Use one
  `wireAll()` plus five platform hooks. (bridge-core F4, bridge-net F4)
- **Bridge controllers:**
  - `LogoController` (5 jobs) and `GameController` call each other through hooks.
  - The lease state is spread across 5 objects.
  - The motion word traits are listed in 6 places.
  - `MotionService` switches over 8 kinds.
  - The question timeouts are defined twice.
  - `SettingsController` covers WiFi, settings and calibration.
  - (bridge-core F5-F13)
- **Engine:**
  - `World` and `Perception` each have several jobs, and the sim copies their insides.
  - The engine is assembled in four places, which is what caused P1.1 (one `EngineKit`).
  - `PageHub` uses two-step construction and a string switch.
  - Background tasks can die silently.
  - The speed table is ignored by the Logo words.
  - (engine-app F3-F9)
- **Engine domain:**
  - `EscapeSkill` is a string state machine with ~25 phase fields (phase objects).
  - `Skill.debug()` is an untyped dict with four readers (`SkillNotes`).
  - The grid geometry is copied ~10 times (one `Grid`).
  - `/ai` says "exploring" during the game words.
  - The `ball:` rule is written in 5 modules with 2 meanings.
  - (engine-domain A1-A6)
- **The next robot type** (spec 0: the words carry over): body facts are spread over C++, Python and YAML, and the
  tank actions are fixed in the language core. Use a robot profile plus capability packs of words. (system F5, L)
- **The Mega Full profile is a drifting fork** of the Lite (~30 duplicated modules, missing Plans I/J/S/W). It
  needs the owner's decision: freeze it, or make the Lite pipeline the one core. (uno A3)
- **Tools:**
  - The sim runs on wall-clock time (a virtual clock would make it deterministic and parallel; L).
  - It judges runs by regex over log lines.
  - A stale `cq-logo-run` binary is not detected.
  - The sounds are mapped by position.
  - The ESP32 borrows the Uno's generated header.
  - (logo S1, S2, A3, A5)

## Not worth acting on (measured)

- **Per picture on the loop: 2-4 ms in all:** the copy into shared memory, the depth resize and the feed JPEGs.
- **The cost maps:**

  | Step | Time |
  |---|---|
  | CostMap build | 0.4 ms |
  | RouteGrid | 1.2 ms |
  | A found route | 0.4-0.8 ms |
  | `planner.choose` | 3-5 ms |

- **Generators, `words.json` (3.6 KB served) and the page drive latency (20-60 ms, mostly WiFi):** all fine.
