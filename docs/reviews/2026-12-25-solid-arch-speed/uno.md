# Uno body firmware review (Lite profile running, Full profile built but idle)

## Verdict
The Lite firmware is in good shape. The safety gate sits in one place, the domain code is pure and host-tested, and nothing uses floats or the heap. It is now at its ceiling. Measured on a fresh build in scratch: **30 512 B flash against a 30 720 B gate (208 B left), 1 500 B static RAM against 1 536 B (36 B left), about 548 B of stack gap.** The LLD expects about 285 B of worst-case stack. The 319 host tests all pass. The next Uno feature needs RAM back first.

I found one safety point that depends on settings (S1). I found one status flag whose meaning differs between the Uno, the bridge and the sim (A1). The rest is about structure and cost.

I did not repeat the 2026-12-24 standards review or the 2026-12-14 review (U1-U10). U9 is reported "done" but is only half done (A4).

## Findings (most important first)

**S1: safety. STOP, deadman and link-loss all slow down through the acceleration ramp, and nothing sets a fastest-allowed minimum.**
- Where: `domain/lite/drive_pipeline_lite.h:139-148` (`accelLite`, `outputStage`) and `drive_mix_lite.cpp:93-101` (`RampLite::step`).
- **Problem:** STOP (`lite_routes.cpp` kStop), the deadman and link loss (`lite_control.cpp` `ownershipStep`) only set the target to 0. The ramp then slows at 2 × min(`accel_limit`, envelope `accel_cap`). The envelope can only make that rate slower.
- **Effect:**
  - Default `accel_limit` 200 %/s: 100 % to 0 in about 250 ms. This is fine and matches spec 02's "stops within ~0.3 s".
  - `accel_limit` at its allowed minimum of 10 (settings.yaml): about **5 s**.
  - An ENVELOPE with `accel_cap` 1 (u8, any value accepted by `envelope.cpp`): about **10 s**. All the while, `toPwmLite` keeps PWM at or above `db_keep`.
  - The child-play envelope is meant to make play safer. A gentle acceleration cap there would also make STOP slower.
  - Today the game controller sends `accel_cap = 0`, so this is latent, not live.
  - The obstacle brake, lift, tilt and the latch are not affected. They cut output directly.
- **Fix:** give stopping its own minimum rate, e.g. at least 400 %/s, or "a zero target always slows at the default rate". Apply the caps only while accelerating. This makes things stricter, never weaker.
- Size S. Confidence: confirmed by reading (arithmetic, not measured).

**A1: architecture, safety-adjacent. "BLOCKED" on the Uno is a short pulse, but the bridge and the sim treat it as lasting.**
- Where: `safety_supervisor.cpp:24-30`, `drive_mix_lite.cpp:84-88`.
- **Problem:** the supervisor sets `blocked` only while the PWM it is asked for pushes forward (`forward > kBrakeMinForwardPwm`). Inside the stop distance, `capLite` has already set the target to 0. The ramp reaches 0 within a few ticks, then the flag clears and `EVENT UNBLOCKED` is sent. The wall is still there and the driver is still pushing forward.
- **Consequences:**
  - The bridge already works around this: `motion_service.cpp:189` notes "the Uno's slow-down stops the tank without its flag, floor 2026-10-17".
  - `MoveController::blockedTooLong` (needs the flag held for `kMoveBlockedMs`) can hardly ever fire on the real tank.
  - The sim's `HostBody::fast` (`esp32/src/host/host_body.cpp:115`) holds `blocked` for as long as `forward && dist <= stop`. So the sim tests a behaviour the tank does not have.
- **Fix:** define the flag by the driver's intent: brake on, too close, and the command asks forward (target or teleop v > 0). Keep the output cut exactly as it is. Then the sim, the bridge and the LED all agree.
- Size S (Uno) plus a sim check. Confidence: confirmed by reading; the ramp trace is reasoned.

**A2: architecture. The Lite's setting ranges are copied by hand from `protocol/defs/settings.yaml`, and the ordering rule is missing.**
- Where: `domain/lite/settings_lite.cpp:94-121`.
- **Problem:**
  - The Full profile reads the generated `kSettingDescriptors` and `kOrders` (obstacle_stop < obstacle_slow, strict).
  - The Lite hard-codes 13 ranges and defaults, and has no ordering check.
  - `test_lite_settings` spot-checks a few values. It never compares against the descriptors.
- **Effect:**
  - Changing a min or max in the YAML changes the bridge and the Full profile, but not the running Uno.
  - Setting `obstacle_slow` ≤ `obstacle_stop` is accepted and silently turns off the slow zone (`capLite` guards the division). The hard brake still works.
- **Fix:**
  - Have protogen emit `constexpr` min, max and default per setting id. This costs no flash.
  - Add the stop < slow check to `SettingsLite::set` (and `load`).
  - Add a host test that walks `kSettingDescriptors` against `SettingsLite`.
- Size S. Confidence: confirmed by reading.

**A3: architecture. The Full (Mega) profile is a fork that is drifting away.**
- Where: `src/app/` against `src/lite/` plus `domain/lite/`.
- **Problem:**
  - About 30 `*_lite` modules duplicate Full ones: RangeLite/UltrasonicFilter, HeadingHoldLite/HeadingController, SettingsLite/Settings, GyroZeroLite/GyroZeroTracker, CamLite/CameraHead.
  - Full does not have Plans I, J, S or W (the LLD's line-324 ruling).
  - Five commits are titled "…, Lite and full", so each fix is written twice.
- **Effect:** when the Mega board arrives, it will run October behaviour (no latch, no track sync, an older stall rule). It is still compiled with `-Werror` on every shared-domain change, so it costs effort without being tested on hardware.
- **Fix (owner decision):** either (a) freeze `app/` at the existing tag and drop it from the build, or (b) plan "Mega = the Lite pipeline + extras" so `domain/lite` becomes the one core.
- Size M/L (design first). Confidence: confirmed by reading and git log.

**A4: architecture/speed. The Lite reports no loop timing (review U9 half done).**
- Where: `lite/lite_app.cpp:78-84` and `lite_comms.cpp:130`.
- **Problem:**
  - The TELEM_SLOW fields `loop_load` and `loop_max_us` are always 0 on the Lite. `Scheduler::overruns()` is never read.
  - `EventQueue::dropped()` and `tx_dropped` are never reported either. `tx_dropped` also counts retries (a refused frame stays queued), not real drops.
  - The 2026-12-14 review asked for "overruns in TELEM_SLOW". Commit b15710e did only the divisions, yet §7 lists U9 as done.
- **Effect:** a timing regression on the only board that runs is invisible.
- **Fix:** feed `loop_max_us` and `overruns` into the existing fields. That is about 6 B RAM and roughly 100-150 B flash, so pay for it with A5.
- Size S. Confidence: confirmed by reading.

**A5: speed/RAM. The task table still sits in RAM.**
- Where: `lite/lite_app.cpp:32-48`.
- **Problem:** `g_tasks` is 150 B of `.data` (measured with `avr-nm`). Only `next_due_us` changes.
- **Fix:** put fn, period and phase in a PROGMEM table and keep `uint32_t next_due[15]` in RAM. That frees about 90 B RAM, which is 2.5 × the current headroom.
- **Further:** `Serial` uses 157 B RAM plus about 1 KB of HardwareSerial code, with a 64 B TX ring next to FrameTx's own 53 B buffer. A register-level UART like `twi_uno.cpp` could save perhaps 60-80 B RAM and about 500 B flash (estimate).
- Size S (tasks), M (UART). Confidence: measured sizes; the savings are reasoned.

**P1: speed. The encoder interrupt does work on edges it then throws away.**
- Where: `drivers/pcint_hub.cpp:94-102`.
- **Problem:**
  - PCINT1 fires on both edges of both channel-A lines, up to 2 × 2 × 2 500 = 10 000 interrupts/s at full speed.
  - Each one calls `micros()` (about 3-4 µs) before testing for a rising edge.
  - Estimated 6-8 % CPU at full speed, half of it spent on falling edges.
- **Effect:** this is harmless at today's load, but it adds to the 7 % blocking IMU read. It also delays the IR and echo timestamps (PCINT0).
- **Fix:** read PINC, compute `rising`, and return before `micros()` when it is 0.
- Size S. Confidence: reasoned.

**P2: speed. The WS2812 write turns interrupts off for about 35 µs on every colour change.**
- Where: `drivers/ws2812_uno.cpp:52-58`.
- **Problem:** while the LED breathes, the colour changes on almost every 20 ms UI tick. An interrupts-off window can delay the Servo library's Timer1 interrupt that ends a pulse. That makes the pulse up to about 35 µs longer, roughly 3° on an SG90.
- **Effect:** an occasional camera twitch (estimated well under 1 per second). It may contribute a little to the pan shake that design-notes §137 put down to the kit's mechanics.
- **Fix:** hold LED writes while the servos are attached and the camera is moving, or write right after a servo pulse ends.
- Size S. Confidence: plausible, not measured.

**T1: tooling. The size gate reads a fixed path.**
- Where: `scripts/size_gate.py:18`.
- **Problem:** it always reads `.pio/build/<env>/firmware.elf`. With `PLATFORMIO_BUILD_DIR` set, my build printed "OVER BUDGET 31 602 / 1 564" from the stale 14 Dec ELF, while the real image was under budget.
- **Effect:** a build in any other folder (CI, worktree) can pass or fail on the wrong file.
- **Fix:** pass `$BUILD_DIR/${PROGNAME}.elf` from `size_gate_post.py`.
- Size S. Confidence: confirmed by running it.

## Matters of taste (keep unless they start to hurt)
- **`LiteApp` / `LiteAppSet` hold all state, and every task reads and writes it** (one class with many reasons to change). The flash savings justify this, but two reads are implicit.
  - `encodersTask` (stall guard) and `uiTask` read `g_lite.fast.pwm_*`, the telemetry message, as "the applied motor output".
  - Storing the last `PwmOutput` in a named member costs nothing and stops telemetry from also being the shared state.
- **The drive inputs are listed three times** (`DriveValuesLite`, `DriveInLite`, the `LiteIn` in `lite_control.cpp`). This was chosen for −350 B flash; the compiler catches a missed field.
- **`RangeLite` copies the rules of `UltrasonicFilter`** (median3, fault after 3, pending > 5) with unnamed 3 and 5. The no-reading value 0xFFFE appears three times: `RangeLite::kFault`, `kDistNoReadingMm` in `drive_mix_lite.cpp:8`, and a bare literal in `safety_supervisor.cpp:25`. One named constant in `types/` would be cleaner.
- **`imuRetry` calls `imu::begin()` once a second while the IMU is down,** possibly while driving. That is 7 bus operations, each with a ≤0.4 ms timeout, so a few ms at worst. The 64 B UART RX ring covers it at today's traffic.

## Checked and fine
- **Settings side effects:**
  - `applySettings()` runs on every SETTING_SET.
  - `GyroZeroLite::seed` only re-seeds when the stored value changes.
  - `HeadingHoldLite::configure` only sets gains.
- **Inputs and routing:**
  - TONE's note count is bounded by the decoder (≤10, array 14).
  - DRIVE is not acked, so the 4-slot ACK queue is enough.
- **Arithmetic and stack:**
  - No float is linked.
  - The main frame is about 123 B and controlTask about 85 B, well inside the stack gap.

## What is good here
- `SafetySupervisor` is the only place that builds `PwmOutput`; lift, tilt, battery, self-test lock, stall mask and the obstacle brake are all handled in one small pure function.
- The drive pipeline is a host-tested template with its safety order written down.
- The domain code never touches ports.
- The scheduler has no catch-up bursts.
- Real flash and RAM work is backed by measurements (U1-U6), and the size gate now runs in every build.
- Keep this shape. Spend the next effort on S1, A1 and A2, and win back RAM (A5) before adding anything new to the Uno.