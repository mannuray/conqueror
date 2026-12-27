# Plan K7 — The bridge's controllers — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (owner's choice: plans run natively, one fresh reviewer at the end). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The bridge's lease, motion-word traits, Logo-Game calls and settings each live in one place, with every call kept in its order and its loop pass, so the next lease, motion word or setting is added once.

**Architecture:** a `constexpr` `logo::ActTraits` table replaces six hand lists; `app::LeaseSession` becomes the only code that starts or ends a skill lease; Logo and Game talk through two small structs of captureless hooks (`GamePort`, `RunPort`), still synchronous; `SettingsController` splits into WiFi / calibration / settings around one `ConfirmDesk`. F8 (one set of question limits), F11 (one camera conversion) and F12 (a doc note) ride along.

**Tech Stack:** C++17 on the ESP32-S3 (Arduino / ESP-IDF, no `virtual`, no heap in the controllers), PlatformIO `native` and `esp32s3`, `host_runner` for the sim, Python 3.12 (`tools/sim/compare.py`).

**Spec:** `docs/superpowers/specs/2026-12-25-14-structure-design.md` item 7; design bridge LLD R41; review `docs/reviews/2026-12-25-solid-arch-speed/bridge-core.md` F5-F8, F11-F13.

## Global Constraints
- Behaviour stays: every hook is called in today's order and in the same loop pass; no frame, code, timing or decision changes. The obstacle brake, the 300 ms deadman (the Uno's and the lease's), link loss, the child-play envelope and the game keep-out are not touched.
- The lease ends in today's order: the id cleared first, then ESCAPE off, the hub (and `skill_end` when told), then the drive and the holder (`end_drive`).
- Game calls stay synchronous: caught, kept away and held end the move in the pass they happen (no polling).
- One `ConfirmGate` and one `ButtonRouter` for all three settings controllers.
- A game program on a bridge with any game pointer missing still ends 7060 (`gameWired()` covers every pointer).
- Each split is its own commit that builds and could be flashed alone.
- Firmware rules: no `virtual`, no heap in the controllers, link task only; the hook's checks (size: ≤ 4 parameters, ccn ≤ 10, files ≤ 400 lines unless allow-listed); generated files never edited by hand; never `--no-verify`.

## Review Focus
1. A lease that ends while its own drive's end calls back in (the re-entry `m_skill_id = -1` exists for) ends once, with one `skill_end` - Task 3 test `test_a_lease_ends_once_when_its_drive_calls_back`.
2. A skill sends a HOLD before its drive; the sim must not end it as a body word (HOLD is `carried`, not `sim_body`) - Task 2 test `test_hold_is_carried_but_not_a_sim_body_word`.
3. A game program with one game pointer unwired ends 7060 at its start, never runs without the keep-out - Task 4 test `test_a_game_program_needs_every_game_pointer`.
4. One button press with a WiFi change and nothing else waiting confirms that change only; a double press switches the WiFi and confirms nothing - Task 5 test `test_one_press_confirms_what_it_did_before_the_split`.
5. A camera angle beyond the servo's range: the page still refuses it, Logo still clamps it - Task 2 test `test_cam_angles_keep_their_refuse_and_clamp`.

---

### Task 1: Pins on today's code

**Files:**
- Create: `firmware/esp32/test/test_k7_pins/test_main.cpp`
- Test: the same

**Interfaces:**
- Consumes: today's `LogoController`, `GameController`, `SettingsController`, `logo::waitsForMotion`, `RunController::mainOnly`, the test doubles already in `test_logo_controller` / `test_settings_controller` (copy what is needed; no production change).
- Produces: the recorded traces the later tasks keep unchanged.

- [ ] **Step 1: Write the pins** - a call recorder (each hook appends its name and arguments to a list):
  - `test_lease_end_traces`: for each of done, failed, deadman (300 ms without `skill_drive`), the server's close, STOP (owner change), a stall / brake end, caught, kept away, held (7066) and the program's end, the ordered hook calls and the frames sent equal a recorded list (`kLeaseTraces[]` in the test, filled from today's run).
  - `test_act_kind_traits_today`: for every `ActKind`, today's `waitsForMotion`, `isMotion` (logo_actions), `counted` (motion_controller), `mainOnly`, the sim's body test and `waits` equal a recorded row.
  - `test_settings_button_today`: one press confirms a waiting WiFi change, a calibration change, a setting; a double press switches the WiFi and confirms nothing; a press with nothing waiting does nothing.
- [ ] **Step 2: Run** `cd firmware/esp32 && pio test -e native -f test_k7_pins` - Expected: PASS (they record today).
- [ ] **Step 3: The sim's base round:** `./tools/sim/build_runner.sh && ai-engine/.venv/bin/python tools/sim/compare.py tools/sim/sets/today.yaml --library both -j 4 --out <scratch>/k7-base` - keep its `results.jsonl` and each case's `decisions.jsonl`.
- [ ] **Step 4: The firmware's base:** `pio run -e esp32s3` - record flash and RAM.
- [ ] **Step 5: Commit** `test(bridge): pins for the lease ends, the motion traits and the settings button (Plan K7)`

### Task 2: One trait table, one set of question limits, one camera conversion

**Files:**
- Modify: `firmware/esp32/src/logo/effects.h`, `logo/run_parts.cpp:145`, `logo/run_controller.{h,cpp}`, `app/logo_actions.cpp:12,45`, `app/motion_controller.cpp:144`, `host/host_bridge.cpp:102`, `core/ask_slot.h`, `core/ws_codec.cpp:117`
- Create: `firmware/esp32/src/logo/ask_limits.h`, `firmware/esp32/src/core/cam_angle.h`
- Test: `test/test_k7_pins`, `test/test_logo_running` (unchanged), a new case in `test/test_ws_codec`

**Interfaces:**
- Produces: `struct ActTraits { bool body, carried, counted, main_only, sim_body, timed; };` `constexpr const ActTraits& traits(ActKind k);` `waitsForMotion(k)` stays as `traits(k).body`. `logo::kAskMs = 300`, `logo::kMapAskMs = 1000` in `ask_limits.h`. `core::camServoDd(int32_t tenths) -> int32_t` (900 − tenths).

- [ ] **Step 1: Write** `test_hold_is_carried_but_not_a_sim_body_word` (`traits(kHold).carried && !traits(kHold).sim_body`, `traits(kGo).sim_body`) and `test_cam_angles_keep_their_refuse_and_clamp` (a page `cam_set` at 95° is refused; Logo LOOK 95 clamps to 0 dd). Run: FAIL (no `traits`, no `camServoDd`).
- [ ] **Step 2: Add the table** with a `static_assert(sizeof(kActTraits)/sizeof(kActTraits[0]) == kActKindCount)`, a row for every kind; point the six places at it; `mainOnly` keeps its ASK RULEOUT / MISSED line; `drive_controller.cpp`'s `isMotion` (another enum) stays.
- [ ] **Step 3: F8 and F11:** `RunController` and `AskSlot` read `ask_limits.h`; `ws_codec.cpp` and `logo_actions.cpp` call `camServoDd` (the page still refuses, Logo still clamps).
- [ ] **Step 4: Run** `pio test -e native` - Expected: all pass, `test_k7_pins` unchanged; `pio run -e esp32s3` builds.
- [ ] **Step 5: The sim round** (rebuild the runner first): every case's row and decisions equal the base (`wall_s`, `slow` aside).
- [ ] **Step 6: Commit** `refactor(bridge): one motion-trait table, one set of question limits, one camera conversion (Plan K7)`

### Task 3: The lease session

**Files:**
- Create: `firmware/esp32/src/app/lease_session.{h,cpp}`
- Modify: `app/logo_controller.{h,cpp}`, `app/logo_skills.cpp`, `app/bridge_wiring.cpp`, `host/host_bridge.cpp`
- Test: `test/test_k7_pins`, `test/test_logo_controller`, a new `test/test_lease_session`

**Interfaces:**
- Consumes: `core::SkillHub` (start, endLease, leaseId, server), `Replies` (skill_start / skill_end frames).
- Produces: `struct LeasePort { bool (*start_drive)(int fd, int32_t id, uint32_t now, core::BridgeReason& why); void (*end_drive)(core::EndReason why, uint32_t now); void (*escaping)(bool on); };` `class LeaseSession { bool start(const LeaseStart& s, uint32_t now, core::BridgeReason& why); void end(const LeaseEndCall& e, uint32_t now); int32_t id() const; bool live() const; }` - `LeaseStart` {fd, id, escape, run, action}, `LeaseEndCall` {tell, why, motion} (structs keep the 4-parameter rule).

- [ ] **Step 1: Write** `test_a_lease_ends_once_when_its_drive_calls_back` (the `end_drive` double calls `end` again from inside: one `skill_end`, one `end_drive`) and `test_lease_session_order` (the end's calls: escaping(false), hub ended, skill_end, end_drive - in that order). Run: FAIL (no `LeaseSession`).
- [ ] **Step 2: Implement** `LeaseSession` with today's steps from `startSkill` (after the HOLD, which stays in Logo) and `endLease`; `LogoController` owns one and calls it; the `start_skill` / `end_skill` / `game_escaping` hooks become the `LeasePort`.
- [ ] **Step 3: Run** `pio test -e native` - Expected: all pass, the lease traces in `test_k7_pins` unchanged; build `esp32s3`.
- [ ] **Step 4: The sim round:** the same rows and decisions as the base.
- [ ] **Step 5: Commit** `refactor(bridge): one lease session starts and ends every skill lease (Plan K7)`

### Task 4: Logo and Game through two ports

**Files:**
- Create: `firmware/esp32/src/app/game_ports.h`
- Modify: `app/logo_controller.{h,cpp}`, `app/game_controller.{h,cpp}`, `app/bridge_wiring.cpp`, the R39.2 pin tests in `test/test_logo_controller` and `test/test_game_controller`
- Test: those, `test/test_game_link`, `test/test_k7_pins`

**Interfaces:**
- Produces: `struct GamePort { uint16_t (*start)(bool game, uint32_t now); bool (*ready)(); bool (*caught)(); void (*end)(uint32_t now); void (*backing)(int16_t cm); uint8_t (*cap)(); bool wired() const; };` (ESCAPE's escaping is the `LeasePort`'s from Task 3) and `struct RunPort { void (*caught)(uint32_t now); void (*kept_away)(uint32_t now); void (*end_run)(uint16_t code, uint32_t now); bool wired() const; };`

- [ ] **Step 1: Write** `test_a_game_program_needs_every_game_pointer` (for each `GamePort` pointer and the `LeasePort.escaping`: unset → a game program ends 7060 at its start) and extend the wiring pin tests to every pointer of `GamePort`, `RunPort` and `LeasePort`. Run: FAIL (no ports).
- [ ] **Step 2: Implement** the two structs; `LogoController::gameWired()` = `m_game.wired() && m_lease_port.escaping != nullptr`; Game calls `RunPort` where it called the three hooks - same place, same pass.
- [ ] **Step 3: Run** `pio test -e native` - Expected: all pass, the caught / kept away / held traces unchanged; build `esp32s3`.
- [ ] **Step 4: The sim round:** the same rows and decisions as the base.
- [ ] **Step 5: Commit** `refactor(bridge): Logo and Game talk through GamePort and RunPort (Plan K7)`

### Task 5: Settings in three, one confirm desk

**Files:**
- Create: `firmware/esp32/src/app/confirm_desk.{h,cpp}`, `app/wifi_controller.{h,cpp}`, `app/calibration_controller.{h,cpp}`
- Modify: `app/settings_controller.{h,cpp}`, `app/command_router.cpp`, `app/bridge_wiring.cpp`, `scripts/size_allow.txt` (stale entries out)
- Test: `test/test_settings_controller` (split into `test_wifi_controller` / `test_calibration_controller` where the code moves), `test/test_k7_pins`

**Interfaces:**
- Produces: `class ConfirmDesk { void ask(const core::PendingChange& c, uint32_t now); bool take(core::PendingChange& out); core::ButtonAction press(uint32_t now); void dropClient(int fd); void tick(uint32_t now); }`; `WifiController { onCommand(fd, id, c, now); onResult(res, now); apply(change); toggle(); tick(now); }`; `CalibrationController { onCalib(fd, id, c, now); apply(change); }` with today's MotionController hooks; `SettingsController` keeps settings / trims / try / developer switch / restart and routes a confirmed change by kind.

- [ ] **Step 1: Write** `test_one_press_confirms_what_it_did_before_the_split` (the three controllers share one desk: a WiFi change waiting, one press applies it and nothing else; a double press toggles and confirms nothing). Run: FAIL (no desk).
- [ ] **Step 2: Implement** the desk and the two controllers by moving today's code; the command router sends wifi_* / ap_password to WiFi, calib_* to calibration, the rest to settings.
- [ ] **Step 3: Run** `pio test -e native` - Expected: all pass, the settings pins unchanged; build `esp32s3`; flash and RAM within a few hundred bytes of the base.
- [ ] **Step 4: Commit** `refactor(bridge): WiFi, calibration and settings in three controllers around one confirm desk (Plan K7)`

### Task 6: Docs as built

**Files:**
- Modify: `docs/lld/esp32-bridge-lld.md` (R41.7 as built; the F12 note in R15.12), `docs/design-notes.md` §326, `CLAUDE.md`

- [ ] **Step 1: Write** R41.7 (what was built, any ruling, the sim rounds' results, flash / RAM before and after) and the R15.12 note (DRIVE and STOP bypass `UnoChannel` on purpose).
- [ ] **Step 2: Run** `pio test -e native` and `pio run -e esp32s3` to files - Expected: all pass, builds.
- [ ] **Step 3: Commit** `docs: Plan K7 as built (design-notes §326)`

## After the plan
- **The merge waits for a stand check of today's main** (owner to approve): main already holds bridge changes never flashed (STOP retries, page workers, deferred saves, one wiring, the game fail-safe). K7 on top of them would make a failed stand check impossible to trace.
- Then K7 is flashed and stand-checked split by split (bridge LLD R41.6).
