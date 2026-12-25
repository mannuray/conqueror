# Review: ESP32 bridge core / app / ports / logo (SOLID, architecture, speed)

**Verdict.** The core is sound. Deciders are pure and host-tested, STOP has its own fast path, and the game gate sits at the one place every DRIVE leaves (`BodyLink::sendDrive`). The main design debts are elsewhere:
- Two places decide things that matter for safety, and both fail open: the game flag comes from a hand-written list of word names, and game safety switches off silently when a hook is not wired.
- The VM's budget limits instructions, not the work they do.
- The hook wiring is kept twice, once for the tank and once for the sim.

Nothing below repeats the 2026-12-24 review or design-notes §313-§314.

## Findings, most important first

**F1 · safety · `logo/checker.cpp:119, 172-174`**
- **Problem:** whether a program is a game run (which turns on the child-play envelope and the keep-out) comes from a literal list in C++: FACE / ESCAPE / FOLLOW / CAUGHT?. `words.yaml` (around line 601) says the rule ("a person input makes the program a game run"), but nothing is generated from it. `checkPerson` accepts any word with a `type: person` input, and `RunController` (`run_controller.cpp:312`) reuses the same list.
- **Scenario:** someone adds `HIDE "person` to `words.yaml`. It passes the checker, and the program runs with `game = false`: no envelope, no keep-out, while driving relative to a person.
- **Change:** generate a `game` flag per word. The generator either derives it ("any `person` input, or flagged") or refuses a word that has a person input without the flag. Then `isGameWord` reads `gen::kWords[i].game`.
- **Size:** S. **Confidence:** confirmed by reading (a latent hazard, not a live bug). Computed person things in non-game runs are already refused at run time (`effects_ai.cpp:39`), so that path is fine.

**F2 · safety / architecture · `app/logo_controller.cpp:61`, `core/body_link.cpp:187`**
- **Problem:** `game_start == nullptr` means "start the run as a non-game", and a null drive gate means "allow". Other hooks are called with no null check at all (`m_h.ota()` in `motion_controller.cpp:121`, `m_h.claim`). Because the wiring is hand-written in two places (F4), one missed line removes game safety without any error.
- **Change:** add an `allWired()` check per Hooks struct, asserted at `linkTaskStart` / `bridgeBegin` (the tank logs and refuses game runs if it fails). Make the game hooks fail closed: no `game_start` means a game program is refused with 7060.
- **Size:** S. **Confidence:** confirmed.

**F3 · speed (with a STOP-latency side) · `logo/vm_lists.cpp:169`, `logo/list_pool.cpp:110-117`**
- **Problem:** every list word computes `count()` by walking the whole list first, including FIRST, EMPTY? and FPUT. BUTLAST and LPUT also copy O(n). `Vm::run` charges one budget unit per instruction whatever the walk costs. Building a list with FPUT in a tail-recursive loop is therefore O(n²), and one 500-instruction slice can walk 500 × n cells.
- **Cost (derived, not measured):** the measured collection was 18.2 ms for 50 000 cells, about 0.36 µs per cell. With a 10 000-item list, one slice could take about 1-2 s on the link task.
- **Consequence:** while the slice runs, a phone STOP waits in the queue, the 100 ms heartbeat is late (the Uno's link-loss stop then stops the tank, so it fails safe), the motion service misses frames, and around 30 000 items the 3 s task watchdog restarts the bridge.
- **Change:**
  - Count lazily, only for COUNT / ITEM / LAST / BUTLAST.
  - Charge the budget by cells walked (for example 1 unit per 32 cells), or end a slice by time (`now_us` after 1 ms).
  - Add a host test that bounds the cells walked per slice.
- **Size:** S-M. **Confidence:** O(n) per word confirmed by reading; the timing is reasoned.

**F4 · architecture · `net/link_task.cpp:164-381` and `host/host_bridge.cpp:93-270`**
- **Problem:** about 150 lines of hook wiring are identical apart from `g_x` versus `P->x`. That covers wireViews, wireEvents, wireSettingsAndTank, wireLogo, wireGame (including `filterEnd`, the stall routing to the game, and the order of the body-offline steps) and wireClients. The step order is also hand-copied (`bridgeStep` against `step()`); it matches today.
- **Real differences (5):** `take`, `start_motion` (the sim refuses body motion), the library switch, the clock, and the UART read.
- **Note:** LLD R37.2 shares this wiring between the tests and the runner, not with the tank. The sim exists to prove the tank's behaviour, so a fix made on one side only silently invalidates the comparison.
- **Change:** one `app/wiring.{h,cpp}` that does `wireAll(Parts&)` and `stepAll(Parts&, now)`. The captureless lambdas reach the parts through one static `Parts*`. The 5 differences become hook arguments. This also gives F2's check a single home.
- **Size:** M. **Confidence:** confirmed with a diff of both copies.

**F5 · SOLID · `app/logo_controller.h` (19 hooks), `app/game_controller.h` (13 hooks)**
- **Problem:** `LogoController` has five reasons to change:
  - the run lifecycle and slices;
  - Uno actions (LED, sound, LOOK, splitting tunes into 10-note TONE frames, SAY pauses);
  - the skill lease (`m_skill_id` plus SkillHub plus the end_skill / start_skill hooks);
  - seven game hooks;
  - pose and odometry.

  Logo and Game also call each other through hooks: Logo calls `game_*`, and Game calls `skill_caught`, `skill_kept_away` and `end_run`. That is a dependency cycle the includes do not show.
- **Change:**
  - Split out an `UnoActionCarrier` (logo_actions.cpp plus the tune state, which only needs `uno_request` and `Replies`).
  - Split out a `LeaseSession` that owns the lease end to end (F6).
  - Turn the game into one `GamePort` struct the Logo side reads. GameController already has the one-shot `justCaught()`, so Logo can poll game state each tick and Game stops calling into Logo.
- **Size:** M. **Confidence:** confirmed by reading; the split is a judgement call.

**F6 · architecture · lease state spread across five objects**
- **Where:** `SkillHub::m_lease`, `MotionService` (kSkill plus `m_id`), `LogoController::m_skill_id`, `LinkOwner::m_lease_holder` and `RunController` (skill state).
- **Problem:** they stay in step only because of call order. `logo_skills.cpp:93-103` clears `m_skill_id` first ("the skill's own end calls back into onPrimitiveEnd"), then touches game, then the hub, then the motion service and owner through `end_skill`.
- **Consequence:** the next lease feature (two leases, a lease without a program) has to keep the same re-entrancy order across five classes.
- **Change:** one `LeaseSession` (in `app/`) with `start` / `refresh` / `end(why)` that calls the others in a fixed order and is the only writer of all five.
- **Size:** M. **Confidence:** plausible as a future cost; no bug found.

**F7 · architecture (knowledge duplicated) · ActKind traits in 6 places**
- **Where:** `effects.h:35` `waitsForMotion`, `logo_actions.cpp:44` `isMotion` (adds Go / Hold), `motion_controller.cpp:133` `counted`, `run_controller.cpp:74` `waits`, `run_parts.cpp:145` `kMain`, `host_bridge.cpp:44`.
- **Consequence:** a new motion word must be added to every list. Missing `counted` means a move without encoders is not refused; missing `kMain` means a LAUNCH part could drive.
- **Change:** one `constexpr ActTraits kActTraits[]` (motion, counted, waits, main-only) in `effects.h`, with a `static_assert` on its size.
- **Size:** S. **Confidence:** confirmed.

**F8 · architecture · question timeouts defined twice**
- **Where:** `kAskMs = 300` and `kMapAskMs = 1000` in both `core/ask_slot.h:13-14` and `logo/run_controller.h:87-88`.
- **Problem:** the runner's deadline and the hub's acceptance window are separate clocks for one question. If one changes, the runner gives up (FALSE, or 7052) while the hub still accepts the answer, or the other way round.
- **Change:** `RunController` takes the values from `AskSlot`, or both read a generated constant from `words.yaml`.
- **Size:** S. **Confidence:** confirmed.

**F9 · speed · flash writes on the link task while moving · `app/motion_controller.cpp:110-112, 323`**
- **Problem:** after a turn or pivot, `learnFrom` calls `ports::saveCoast`, a synchronous `Preferences` open / put / end, whenever the 3:1 average changes. That happens on most turns, because the integer average keeps moving by 1 ms. The move roll-on is saved the same way.
- **Timing:** `run()` calls `logo_end` before `learnFrom`, so the next Logo primitive has already started when the NVS write blocks.
- **Cost (reasoned):** a few ms per write, tens of ms when NVS erases a page; the flash operation also stalls the cache. A Logo square does 4 writes. This is not a safety issue (the Uno's 300 ms deadman still applies), but it costs 50 Hz motion frames and adds flash wear.
- **Change:** mark the value dirty and save when idle (no primitive active) or at run end, and only for a change of at least 5 ms.
- **Size:** S. **Confidence:** synchronous write confirmed; cost reasoned.

**F10 · SOLID · `core/motion_service.{h,cpp}`**
- **Problem:** eight `PrimKind`s are switched in `onTelemetry`, `tick`, `finish` and `progressPct`. Turn, move and arc have their own controllers, but GO, RATE and SKILL state lives as loose members, and SKILL borrows `m_go_cpm` and all of `m_rate_*`. `stepSkill` repeats `stepRate` (dt clamp, saturation, diverged / stalled), and `stepPivot` repeats `stepTurn`.
- **Change:** add a `RateDrive` (setRateTarget, rateDiverged, rateStalled, the deadman) used by RATE and SKILL, and a `GoDrive` (progress reference, SlipWatch), so MotionService only routes. Keep it without `virtual` (standard §1.1): a switch over member controllers is fine.
- **Size:** M. **Confidence:** confirmed.

**F11 · architecture · camera angle convention in two places**
- **Where:** `ws_codec.cpp:117` and `logo_actions.cpp:12` both do `900 − deg×10`. The page path refuses out-of-range angles; the Logo path clamps 0..1800.
- **Change:** one `core::camServoDd()`.
- **Size:** S. **Confidence:** confirmed.

**F12 · architecture · the code drifted from LLD R15.4**
- The LLD shows every controller sending through `UnoChannel`. As built, `MotionController` and `LogoController` take `BodyLink&`, `DriveController` uses `m_uno.link().sendDrive`, and STOP leaves from four places (OTA, owner actions, MotionLink, the `stop_tank` hook).
- STOP going everywhere is right. Either add an R15.12 note that DRIVE and STOP bypass UnoChannel on purpose, or route DRIVE through it.
- **Size:** S (docs). **Confidence:** confirmed.

**F13 · SOLID · `app/settings_controller.h`**
- **Problem:** it covers WiFi (scan, save, mode, AP password), the Uno settings and trims, calibration (cpm, roll, gyro, game cap), the developer switch and restart, all through one 13-hook struct.
- **Change:** split into `WifiController` and `CalibrationController` sharing the `ConfirmGate`, when next touched.
- **Size:** M. **Confidence:** confirmed.

## Matters of taste, or no real cost at these rates
- `core::Move::yaw_rate_dps` is filled with a w percentage (`game_controller.cpp:146`). Only its sign is read today, but the name is a trap for a future check on its size.
- `WsCommand` is about 350 B, built for every message (20-50 Hz); the route table lookup is linear; `RunOut` is returned by value. All negligible.
- `GameController::allows` changes state (back permission, hold, keep-away) inside what reads like a query. It works, but a pure gate plus a separate `note()` would be clearer.
- The 16-slot `BodyLink` event ring drops the oldest event when full. Events are rare, and the 2 KB UART buffer covers an 80 ms stall, so this is fine. If it ever overflows, never drop `kBodyOffline`.
- The 18 ms list-pool collection on the link task was measured and accepted (§272). Fixing F3 matters more.
- `LockPort` and `Shared<T>` live in `things_store.h`; a small `core/concurrency.h` would be their natural home.

## What is good here
- Pure deciders (`LinkOwner`, `MotionService`, `GameMode`, `KeepOut`, `BodyLink`) with the time passed in. They are easy to host-test and replay; keep that.
- One gate at `sendDrive` for every DRIVE; the STOP fast path and barrier; deadmen that share `kRateDeadmanMs`.
- The table-driven `CommandRouter`, and `SkillHub` already split into `ThingsStore` / `DriveLease` / `AskSlot`.
- The VM has no heap, uses a slice budget and fixed frames, and runs the same code on the tank and in the sim. That design is right; fix the budget accounting (F3) and the shared wiring (F4).