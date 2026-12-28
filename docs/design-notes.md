# NewConquerorTank — Design Notes (living document)

> **Superseded by the specs in `docs/superpowers/specs/2026-10-10-0*-design.md`.** This file is the raw brainstorming record;
> where it conflicts with the specs (e.g. old "v1/v2" wording, compass auto-detect in §6, the single `conqueror.local` name), **the specs win**.

Running record of every decision and open question while we brainstorm.
Nothing here is implemented yet. Once complete, this becomes the design spec.

Last updated: 2026-10-10

---

## 0. Process status
- Rule (user): **complete ALL design (tank firmware + hub server) before any code.**
- Tank firmware design sections: §20 Uno architecture APPROVED. §25 ESP32 architecture APPROVED. §26 safety/calibration/self-test APPROVED. Testing deferred (§29). Still to present: repo layout; protocol message catalogue goes in the spec.
- AI engine design: §28 architecture APPROVED.
- Hub server design: §24 architecture APPROVED.

## 1. Goal

Rewrite the ELEGOO Conqueror tank (original firmware: `../ELEGOO-Conqueror-Robot-Tank-Kit/ConquerorCar_Driver_20210104`)
into a layered robot platform where intelligence lives off-board.

## 2. Architecture (DECIDED)

Three tiers:

| Tier | Hardware | Role |
|---|---|---|
| Body | Arduino Uno | Executes commands and reports telemetry. Contains only control loops and safety reflexes, no "intelligence". |
| Gateway | ESP32-WROVER camera board | Communication board: WiFi, camera stream, relays commands to the Uno and telemetry back. Controls the Uno. |
| Brain | Separate server on the WiFi network (AI engine), web page, mobile app | Sends high-level commands, consumes video and telemetry. Out of scope for now; we only design the interface it uses. |

### Uno responsibilities
- Move the tank (closed-loop where possible; see §5).
- Aim the camera with the pan/tilt servos (the ESP32 camera is mounted on them).
- RGB LED: colours and blink patterns.
- Buzzer: different sounds and tones.
- Report telemetry: battery voltage/level, pan/tilt angles, ultrasonic distance, IMU (heading, tilt), motor state, faults.
- **Local safety reflexes (DECIDED):**
  - Stop if commands stop arriving (deadman timeout, e.g. on WiFi loss).
  - Stop if the tank is lifted or tipped (IMU-based; the line sensor used for this is gone).
  - Refuse to drive on critically low battery.
- **Local manual override (DECIDED):** the IR remote drives the tank directly through the Uno, even with no WiFi or ESP32.

### ESP32 responsibilities
- **Two network modes (DECIDED):**
  - Direct: the ESP32 runs its own access point and a phone or laptop connects straight to the tank.
  - Network: the ESP32 joins existing WiFi (station mode) and any server, app or web page on the LAN can reach it.
- Serve the camera stream.
- Expose one control and telemetry API used by all clients (AI server, web UI, mobile app).
- Bridge to the Uno over UART.

### Control arbitration (DECIDED: priority levels)
- Priority, highest first: **IR remote > human (web/mobile app) > AI server**.
- A higher-priority source takes control immediately when it sends a motion command.
- Handback timing (DECIDED, adjustable settings):
  - IR → app/AI: 3 s after the last IR press, or immediately on IR **OK**.
  - Human → AI: 5 s after the last human input, or immediately via an app "release to AI" button.
  - On regaining control the AI gets a "control returned" event and must send a fresh command; the tank never resumes stale commands.
  - The tank **stops on every control change** (no surprise motion).
- **STOP / e-stop is accepted from any source at any time.**
- All clients can always view video and telemetry.

## 3. Protocol (DECIDED: new protocol)
- Drop the ELEGOO JSON `{"N":..}` protocol. The stock ELEGOO app will no longer work.
- The ESP32 firmware must be rewritten (it is currently an AP-only transparent relay with a `{Heartbeat}` keepalive).
- Uno to ESP32 link format: to be defined.
- Client to ESP32 API (e.g. WebSocket for control and telemetry, HTTP MJPEG for the camera): to be defined.

## 4. Hardware inventory and pin map

Pin assignments come from the original firmware and still need to be confirmed on the actual board.

| Function | Uno pin | Notes |
|---|---|---|
| Serial to ESP32 | D0/D1 | Shared with USB |
| Mode button | D2 | INT0 |
| (free) | D3 | INT1 — encoder candidate |
| RGB LED (WS2812) | D4 | 1 LED in firmware (needs verifying) |
| Motor A PWM (right) | D5 | Timer0 |
| Motor B PWM (left) | D6 | Timer0 |
| Motor B dir | D7 | DRV8835 |
| Motor A dir | D8 | DRV8835 |
| IR receiver | D9 | |
| Servo pan (z) | D10 | Moves the camera |
| Servo tilt (y) | D11 | Moves the camera |
| Ultrasonic echo | D12 | Fixed facing forward (no pan/tilt) |
| Ultrasonic trig | D13 | |
| Old line-sensor port | A0, A1, A2 | Line sensor removed; **buzzer now plugged into this port** |
| Battery voltage | A3 | Divider; original scale = ADC * 0.0375 * 1.08 |
| I2C (MPU6050) | A4/A5 | Additional I2C devices need no new pins |

Sensors: MPU6050 (3-axis gyro + 3-axis accelerometer; **no magnetometer**), HC-SR04-style ultrasonic.
Motor driver: DRV8835.
Motors: stock **TT-format** gear motors **without encoders**; upgrade to DFRobot FIT0458 TT encoder motors (see §6d).

## 5. Motor control (DECIDED direction, details open)

No "dumb PWM". Layers, bottom to top:

1. **Deadband / minimum PWM compensation.** Below a threshold the motor only hums (e.g. PWM 10 does nothing).
   - Per motor, per direction: a *start* threshold (static friction) and a lower *keep-moving* threshold.
   - Map every non-zero command onto `[threshold .. 255]`.
   - A short "kick" pulse to break static friction when starting.
2. **Auto-calibration.** Ramp PWM until the gyro detects motion; store thresholds in EEPROM; re-run on demand (e.g. after a surface change).
3. **Slew-rate limiting / acceleration ramps.** Avoid jerk, gearbox shock and current spikes that brown-out and reset the Uno.
4. **Battery-voltage compensation.** Scale PWM by V_nominal / V_battery so a given % speed stays consistent as the battery drains.
5. **Closed-loop PID on what we can measure (gyro):**
   - Turn-rate control (deg/s).
   - Heading hold while driving straight.
   - Turn to an exact angle (e.g. 90°).
6. **Command interface:** `speed (-100..100 %)` + `turn rate (deg/s)`, not raw PWM. Raw PWM only as a debug/calibration command.

Linear speed is **open-loop** with stock motors: there is no way to measure track speed, so per-track speed PID is impossible.

## 6. Heading sensing and future encoder upgrade

The user wants both: use heading sensing ("compass") now, and keep an option for encoder motors later.

- The motor layer must be designed so encoders can be added later **without changing the command interface**:
  - Without encoders, `speed %` is open-loop plus compensation.
  - With encoders, `speed %` becomes a true per-track speed PID, and distance commands are added.
- Constraint from the user: adding sensors is physically hard, and the old line-sensor port is now used by the buzzer.

### Heading sensing options
| Option | Gives | Pins | Caveat |
|---|---|---|---|
| MPU6050 gyro (fitted) | Precise turns, heading hold, tilt/lift detection | 0 | Heading drifts slowly over minutes |
| + magnetometer (QMC5883L/HMC5883L), optional | Absolute heading, corrects gyro drift | 0 (shared I2C) | Must be mounted away from motors and battery |

Recommendation: the gyro now; the magnetometer is auto-detected at boot if fitted later.

### Encoder upgrade (future)
- Free pins with the buzzer fitted: **2 line-port pins (A0–A2 minus the buzzer pin) + D3 = 3 pins**.
- **2 pins = one channel per motor: viable.** Direction is inferred from the commanded direction; counts are trusted only while the motor is driven.
- 4 pins = full quadrature: requires freeing D2 (move mode switching to IR/app). Optional.
- Alternative: an I2C encoder-counter co-processor (0 Uno pins).
- Motor options: encoder gear motors (e.g. JGA25-370 Hall), encoder disc + optical sensor on the stock motors, or the I2C counter board. The choice depends on the stock motor size (still unknown).

### Sensor fusion roles (target end state)
- **Encoders:** per-track speed PID, distance travelled (straight lines).
- **Gyro:** heading/turn source of truth, because skid-steer tracks slip heavily when turning.
- **Magnetometer (optional):** slow drift correction of the gyro heading.
- **Slip detection:** encoders say moving but the IMU says not moving → raise a "stalled/slipping" fault.
- The firmware has a "speed source" abstraction: open-loop + compensation now, encoder PID later, with the same command interface.

### Capability by hardware configuration (DECIDED: firmware supports all four)
The MPU6050 gyro is always fitted (stock), so every configuration includes it.
The firmware runs in whichever configuration it detects or is set to (see 6a).

| Capability | 1. Gyro only (stock) | 2. Gyro + encoders | 3. Gyro + compass | 4. Gyro + encoders + compass |
|---|---|---|---|---|
| Drive with deadband compensation and smooth ramps | ✅ | ✅ | ✅ | ✅ |
| Precise turns (90°), heading hold | ✅ | ✅ | ✅ | ✅ |
| Lift, tilt and bump detection | ✅ | ✅ | ✅ | ✅ |
| Constant track speed on any surface, load or battery | ≈ estimate (battery-compensated) | ✅ true speed PID | ≈ estimate | ✅ true speed PID |
| Smooth slow crawl | ≈ | ✅ | ≈ | ✅ |
| "Drive 50 cm" | ❌ time-based guess | ✅ | ❌ time-based guess | ✅ |
| Stall / track-slip detection | ❌ | ✅ | ❌ | ✅ |
| Heading stays correct over long runs | ❌ drifts (minutes) | ❌ drifts (minutes) | ✅ | ✅ |
| "Face north / go east" (absolute heading) | ❌ | ❌ | ✅ | ✅ |
| Position tracking (x, y) relative to start | ❌ | ≈ good over short runs; degrades as gyro heading drifts | ❌ | ✅ |
| Go to a point, return home, follow waypoints | ❌ | ≈ short missions | ❌ | ✅ |
| Rough obstacle map (ultrasonic + position) for the AI server | ❌ | ≈ short missions | ❌ | ✅ |

Notes:
- Config 2 (gyro + encoders) is real odometry: encoder distance + gyro heading. Accuracy is limited by gyro heading drift (minutes) and track slip.
- Config 4 adds the compass to bound heading drift, so position stays usable over longer missions.
- The stock motors are TT format, so the FIT0458 (also TT) is a drop-in fit.

Limits: odometry drifts with track slip (cm to tens of cm over metres; the AI server can correct it with the camera).
The magnetometer is unreliable indoors near steel or motors; mount it high and use it only for slow drift correction.

## 6.0 TARGET HARDWARE (DECIDED, supersedes compass plans below)
- **Final hardware: MPU6050 (already fitted) + 2x FIT0458 encoder motors.** No separate compass, no 9-axis IMU.
- Reason: mounting and wiring a compass (standoff, I2C address pins) is too much hassle for the user.
- Firmware configurations supported in v1:
  - Config 1: gyro only (stock motors).
  - Config 2: gyro + encoders (user's target).
- Compass support (configs 3/4, 9-axis IMUs such as ICM-20948/GY-87/BNO055) is **deferred and not in v1**.
  The interface (heading source abstraction) keeps the door open; §6c/6e are kept for reference only.

## 6.1 FUTURE OPTION: compass + gyro (recorded for later consideration)
Not in v1. Revisit if absolute heading or long-mission position accuracy is needed.
- **Option F1: separate compass + existing MPU6050.** GY-271 / "HMC5883L" board (almost always a QMC5883L clone; HMC vs QMC is effectively a tie; QMC: 16-bit, 200 Hz).
  Same I2C bus (A4/A5), 0 extra Uno pins; auto-detect 0x0D (QMC) / 0x1E (HMC). Must be mounted high (≥10 cm from motors/battery).
- **Option F2: one 9-axis board replacing the MPU6050** (gyro + accel + compass together, mount the whole board high):
  - ICM-20948 (Adafruit, 5 V-safe): best raw quality, current production.
  - GY-87 (MPU6050 + HMC/QMC5883L): easiest, since it reuses the MPU6050 driver.
  - BNO055: on-chip fusion, outputs a drift-corrected heading; tiny driver.
  - Avoid GY-9250/MPU-9250 (discontinued, fakes without a magnetometer). BNO085 is the best sensor but too heavy for the Uno.
  - If the onboard MPU6050 is soldered to the shield, the new board must use I2C address 0x69 (AD0 high).
- Compass can never replace the MPU6050 (no gyro means no turn PID; no accelerometer means no lift/tilt/bump safety and no tilt compensation).
- Gains: long-run heading accuracy, absolute heading, long-mission odometry (configs 3/4 in the capability table).
- Interference handling, self-calibration and fusion rules: see §6c.

## 6a. Hardware configurability (DECIDED)
The user has ordered an encoder motor and a compass. The firmware must still work on a stock tank (no upgrade required).

| Hardware | Detection | Fallback if absent |
|---|---|---|
| Compass | DEFERRED (not in v1) | Gyro-only heading |
| Encoders | EEPROM setting, changeable from the web UI (floating pins cannot be auto-detected) | Open-loop speed + compensation |
| Encoder sanity check | Enabled, but no pulses while the motor is driven → fault + automatic fallback to open-loop | — |

## 6d. Encoder motor: DFRobot FIT0458 (ORDERED)
"TT Geared Motor with Encoder (6V 160RPM 120:1 L Shape)" — https://wiki.dfrobot.com/fit0458/
- Rated 6 V, 160 RPM no-load @6V, 120:1 gearbox, TT form factor (L-shape, double-flat ~5.5 mm shaft).
- Quadrature Hall encoder (A/B), 4.5–7.5 V supply → powered from the Uno 5 V.
- Resolution: DFRobot wiki says 8 PPR motor shaft → **960 pulses per output rev per channel**; some retailers say 16 PPR / 1920.
  → `counts_per_rev` is an EEPROM setting (default 960), verified by turning the shaft one revolution by hand while watching the live count.
- **Voltage cap:** battery is 2S Li-ion 7.4–8.4 V → limit effective drive voltage to 6 V (max duty = 6 / Vbat, ~71% on a full battery). Applies to the stock motors too (configurable max voltage).
- Wiring (single channel per motor, direction from command): left A → D3 (INT1), right A → a free line-port pin (PCINT1). Channel B unconnected (optional later via freed D2).
- Interrupt load: ~2560 pulses/s per motor at full speed, single edge → fine on the Uno.
- Speed estimation: pulse counting per 20 ms cycle at high speed; pulse-period timing at low speed; auto-switch.
- Distance calibration routine: drive N counts, the user enters the measured cm → counts_per_cm stored in EEPROM (absorbs sprocket and track size).
- Fit: the stock motors are TT format, so the FIT0458 is a drop-in replacement (confirmed by the user).

## 6e. Compass module selection
| Module | Chip | ~Price (INR) | Notes | Verdict |
|---|---|---|---|---|
| GY-271 | QMC5883L (I2C 0x0D) | 150–300 | 5 V-tolerant board, 0 extra pins, tiny driver; often mislabelled HMC5883L | **Recommended** |
| GY-273 / genuine | HMC5883L (I2C 0x1E) | 300+ | Discontinued; mostly clones | Supported via auto-detect |
| BNO055 | 9-axis with on-chip fusion | 2000–3500 | Outputs a drift-corrected absolute heading; self-calibrating; offloads the Uno | Premium option (would need its own driver) |
| LIS3MDL / MMC5603 | High-grade magnetometers | 1000+ | Usually 3.3 V boards, scarce in India | Not needed |

Wiring: same I2C bus as the MPU6050 (A4 SDA, A5 SCL, 5V, GND). Mount on a standoff ≥10 cm from the motors and battery.

## 6c. Compass interference strategy (DECIDED)
- Why the MPU6050 is fine near the motors but the compass is not: the gyro and accelerometer measure rotation and gravity (unaffected by motor fields); the magnetometer measures the magnetic field (affected).
- Interference: hard-iron (constant offset, calibratable), soft-iron (distortion, calibratable), dynamic (motor current, NOT calibratable; only distance helps).
- Mounting: high, at least ~10 cm from the motors and battery, on a fixed standoff, **not on the pan/tilt**.
- Self-calibration: the tank spins 360° slowly by itself and fits hard/soft-iron offsets, stored in EEPROM, triggered from the web UI.
- Fusion: the gyro is primary; the compass is a slow drift correction only.
  - Reject compass readings when the compass heading changes but the gyro says no rotation.
  - Lower compass trust at high motor current; higher when stationary.
  - Field-magnitude check: abnormal field → flag "compass unreliable" in telemetry and ignore it.

## 6b. Buzzer (DECIDED: passive)
- Plays tones and melodies on one of the old line-port pins.
- Implementation constraint: Arduino `tone()` and the IRremote library both use Timer2 (duplicate ISR, link error).
  Plan: replace IRremote with a small custom pin-change NEC decoder so `tone()` can own Timer2.
- Sounds must be non-blocking (sequencer), never `delay()`.

## 8. Sounds and LED (DECIDED: catalogue accepted, 1 LED)
Hardware: **1 RGB LED** (WS2812 on D4). The original firmware wrote leds[1], an out-of-bounds bug; it must not be repeated.
Both outputs use **priority layers**: a higher priority interrupts a lower one, and the lower one resumes after. Everything is non-blocking.

### Sounds (passive buzzer)
| Pri | Event | Sound | Repeat |
|---|---|---|---|
| 1 | Tilt danger / tipping | fast two-tone siren | while tilted |
| 1 | Lifted off the ground | rising whoop | once + every 3 s while lifted |
| 1 | Battery critical (motors disabled) | three long low tones | every 10 s |
| 2 | Battery low | double beep | every 30 s |
| 2 | Collision / bump | short falling "ouch" | once |
| 2 | Stall / track slip | low buzz | once per event |
| 2 | Command link lost (deadman) | falling three-note | once |
| 3 | Reversing | truck beep… beep… | while reversing |
| 3 | Moving forward | short chirp on start | once per start |
| 3 | Obstacle ahead (optional, toggle) | parking-sensor beeps, faster when closer | while closing |
| 4 | Startup | rising boot melody | once |
| 4 | Ready (self-test OK) | two rising chirps | once |
| 4 | Self-test failed | low error tone | once |
| 4 | Client connected / disconnected | up-chirp / down-chirp | once |
| 4 | Control owner changed | two-note blip | once |
| 4 | Calibration start / done | tick / success jingle | once |
| 4 | Custom | tone sequence from server/app | on request |

Settings: **Mute** (only priority-1 alarms) and **Quiet** (alarms + warnings). No volume control (passive buzzer).

### LED (single RGB)
| Pri | Event | Pattern |
|---|---|---|
| 1 | Tilt danger / lifted | fast red/blue alternate |
| 1 | Battery critical | red slow pulse |
| 2 | Battery low | amber blink every 2 s over the base colour |
| 2 | Collision / stall | short white flash |
| 2 | Link lost | orange blink |
| 3 | Reversing | white/red blink |
| 3 | Turning | amber blink (single LED, so no left/right) |
| 4 | Startup | rainbow sweep |
| 4 | Idle, no client | blue breathing |
| 4 | Controlled by human (app/web) | solid green |
| 4 | Controlled by AI server | solid cyan |
| 4 | Controlled by IR remote | solid purple |
| 4 | Calibrating | yellow pulse |
| 4 | Custom | colour/blink/pulse from server/app |

Implementation note: only call FastLED.show() when the colour actually changes (it briefly disables interrupts, which can jitter the servos and encoder timing).

## 9. Pan/tilt camera servos (DECIDED)
Servos: pan D10, tilt D11; the ESP32 camera is mounted on them.

Motion:
- Always smooth: trapezoidal profile (accelerate, cruise, decelerate) with configurable max speed and acceleration.
- Updated at 50 Hz using writeMicroseconds (sub-degree steps), never instant jumps.
- Soft limits per axis (the original tilt limit was 30°–110°) and home trim offsets, both stored in EEPROM.

Control modes:
- **Joystick mode (human app/web):** absolute mapping. Stick position = camera angle within the limits.
  Holds while the stick is held; on release, after a configurable delay (~0.5 s), returns smoothly to home.
  Optional **lock** toggle: keep the current view and skip return-to-home; unlock → return home.
  (NOT mouse/rate mode.)
- **AI server / API mode:** separate commands. Absolute angle targets that **hold** (no auto-return),
  plus other control styles as the AI needs (e.g. relative nudges, speed-limited moves). Defined in the protocol section.
- `home` command available to any client.
- Telemetry: current pan/tilt angles and a moving flag.

Power:
- Servos stay powered while moving/holding (no droop).
- Optional detach at home when idle (stops buzz, saves power), only if the tilt holds without power (test on hardware).

## 10. Control inputs (DECIDED)

### Phone app / web (primary controller) — app is a separate future project
- Touch-based, analog; no hard buttons for motion.
- Left virtual joystick: drive. Y = speed, X = turn, combined (smooth arcs). Release → smooth stop.
- Right virtual joystick: camera pan/tilt (absolute, springs home on release; see §9).
- **Optional phone-tilt steering (app-side only):** the app converts phone tilt into the same speed/turn values.
  The tank boards are unaware and need nothing extra.
- Touch toggles for settings (camera lock, mute, quiet, obstacle beeps, etc.).

### Requirements on the tank side
- Continuous drive input: speed −100..100 %, turn −100..100 %, streamed ~20 Hz while the stick is touched.
- **Deadman:** no drive update for ~300 ms → smooth stop (thumb lifted, WiFi drop, app crash).
- All input passes through smoothing, deadband compensation, gyro/encoder PID; jittery input still gives smooth motion.

### IR remote (backup, hard buttons, highest priority, works without WiFi)
| Button | Action |
|---|---|
| ▲ / ▼ | forward / backward while held (stop ~200 ms after release) |
| ◀ / ▶ | spin left / right while held |
| OK | STOP + release control back to app/AI |
| 1 / 3 | camera pan left / right while held |
| 2 / 8 | camera tilt up / down while held |
| 5 | camera home |
| 4 / 6 | speed −/+ 10 % (beep pitch confirms) |
| 7 | mute toggle |
| 9 | battery check (LED colour + 3/2/1 beeps) |
| 0 | gyro turn 180° |
| * | obstacle beeps on/off |
| # (hold 3 s) | start motor calibration |
- IR driving also uses gyro heading hold; the ultrasonic sensor stops it before obstacles.
- Only remote "A" (NEC codes from the original firmware) is supported; remote "B" used IRremote hash codes and is dropped unless needed.

## 11. Obstacle braking (DECIDED: option B)
- Uno-side safety reflex using the forward ultrasonic sensor, applies to **all** controllers (IR, app, AI).
- Forward speed is limited progressively as the obstacle gets closer; full stop at ~15 cm (configurable).
- Reverse and turning remain allowed so the tank can escape.
- Telemetry flag `blocked`; parking-sensor beeps if enabled.
- **Can be disabled by a client (app or AI)** for intentional contact (pushing objects, docking).
  Re-enabled automatically at reboot (never persisted as off).
- Ultrasonic limits: fixed forward-facing, narrow cone; it misses low/thin objects and angled surfaces → best-effort, not a guarantee.

## 12. Telemetry (DECIDED: all items)
Every message carries a **sequence number + timestamp**.

### Fast stream (~20 Hz, motion)
- Heading (gyro yaw), turn rate, pitch/roll
- Left/right track speed: commanded vs actual (actual = encoders, if fitted)
- **Actual motor PWM output** (after deadband, battery cap, PID)
- Distance ahead (ultrasonic) + **time-to-collision** (distance ÷ closing speed)
- Pan/tilt angles + moving flag
- Encoder counts L/R
- Pose x, y and distance from home are computed and published by the **ESP32** (§17)

### Slow stream (~1 Hz, health/status)
- Battery voltage, %, **estimated runtime remaining**, **voltage sag under load**
- Control owner: app / AI / IR / none
- Flags: blocked, lifted, tilted, stalled, low battery, critical battery, link lost, obstacle brake off, muted, quiet
- Hardware config: encoders on/off, gyro OK
- **Temperature** (MPU6050 internal sensor)
- **Surface roughness** (accelerometer vibration variance)
- **Track slip %** (encoders vs gyro; encoders required)
- Uptime, loop health (load / max loop time), **free RAM**
- Error counters: bad commands, I2C errors; last reset reason
- **Firmware version + settings checksum**
- **Last command ID acknowledged** (also sent as an immediate ack/nack per command)

### Events (immediate)
bump (**with g-force**), lifted, tilted, stall, control changed, link lost/restored, calibration done,
battery low/critical, obstacle brake engaged, self-test result.

### Lifetime stats (EEPROM, saved every few minutes to limit wear)
Total distance, total run time, power-on count.

### ESP32-side telemetry (added by the ESP32, not the Uno)
WiFi RSSI, camera FPS, connected clients, ESP32 temperature, ESP32↔Uno link latency.

## 14. ESP32 WiFi setup (DECIDED: option A)
- First boot / no saved network → own AP `Conqueror-XXXX` + captive setup page (also at 192.168.4.1).
  The page scans networks; the user picks one and enters the password; saved in ESP32 flash (NVS).
- Up to 3 saved networks. At boot: try them for ~15 s → join (station mode); otherwise fall back to the own AP (direct mode).
- mDNS name `conqueror-XXXX.local` (unique per tank, see §23) for app, web and hub discovery.
- The setup page stays reachable later (add/remove networks, force direct mode).
- Credential reset: hold the Uno mode button (D2, otherwise unused now) for ~5 s at boot → Uno tells the ESP32 to clear saved networks.
  (Alternative if the ESP32 board has a usable button: TBD on hardware.)

## 15. Client API (DECIDED)
| Channel | Purpose |
|---|---|
| WebSocket `ws://conqueror-XXXX.local/ws` | Live control in (joystick, commands), telemetry + events out. JSON messages. |
| HTTP MJPEG `http://conqueror-XXXX.local:81/stream` + `/capture` snapshot | Camera video for app/web/AI. |
| HTTP REST `/api/...` | Settings, calibration, WiFi setup, keys, firmware info. |
- JSON is used only between clients and the ESP32. **The ESP32↔Uno link is compact** (the Uno never parses JSON).

### Security (DECIDED: option C, per-client keys with roles)
- Each client authenticates with its own key; **the key carries the role**, so priority is enforced by the key, not by a client claim.
- Roles: `admin` (settings, calibration, WiFi, key management, can also drive as human), `human` (drive, camera, LED/sound),
  `ai` (drive at AI priority, camera, LED/sound), `viewer` (video + telemetry only).
- Key management from the setup page (admin): create, name, revoke keys.
- First boot: the AP is open **only until setup completes**; setup forces creating the admin password and a WPA2 password for the tank's own AP.
- Limitation: plain HTTP/WS on the LAN, so keys can be sniffed by someone on the same network. Acceptable for home use; TLS on the ESP32 is a future option.
- Video stream access: requires a key (viewer or above).

## 17. Scope and navigation split (DECIDED)
- **Single release: all functions work**, including position tracking, drive-distance, go-to-point, return-home, waypoints.
  (Implementation is still built and tested in incremental steps.)
- Split by capability:
  - **Uno:** motion primitives (drive distance at heading, turn to heading/by angle, velocity drive), speed PID, heading PID,
    safety (obstacle brake applies to every primitive), encoder counts + yaw in fast telemetry.
  - **ESP32:** odometry/pose (x, y, θ) integration from Uno telemetry; go-to-point, return-home, waypoint missions
    (computes heading and distance → sends primitives); exposes pose and missions in the client API.
- Link loss mid-mission: the Uno completes or safely stops the current primitive; it never continues blindly.
- Requires encoders (config 2). With stock motors (config 1), navigation is time-based/unavailable and the API reports it.

## 19. Web control: standalone hub server (DECIDED: option B)
- **No rich UI on the ESP32.** The ESP32 keeps only a minimal captive page: WiFi setup, passwords, OTA upload.
- A **standalone hub server** on the LAN is the rich web control:
  - Holds **one** connection to the tank (1 video stream + 1 WebSocket) and fans out to any number of browsers.
  - Holds the tank keys; browsers log in to the hub with user accounts (browsers never see tank keys).
    The hub maps user roles to tank roles (e.g. hub user → `human` key, hub admin → `admin` key).
  - Features: live video + touch joysticks (incl. phone tilt), telemetry dashboard, **telemetry history + graphs**,
    **video recording + snapshots**, **pose map**, **mission/waypoint editor**, logs, **calibration wizards**,
    settings, key management, WiFi/OTA links.
  - The AI engine may run inside the hub or connect to it, sharing the video feed.
- **Direct mode still works without the hub:** the ESP32 API stays directly usable (future mobile app on the tank hotspot).
- ESP32 load: at most a couple of direct clients (hub, maybe AI/mobile app); MJPEG to >2 viewers is avoided by design.
- The hub is a **separate project** (own spec), after the tank firmware.
- **Host (DECIDED): runs anywhere** → packaged with Docker (multi-arch: amd64 + arm64), so Mac/Linux/Windows/Raspberry Pi all work; also runnable without Docker for development.

## 22. Hub + AI stack (DECIDED: hybrid)
```
Browsers / App ──► Node hub (TypeScript) ──► Tank (ESP32)
                         ▲
                         │ hub client API (AI role) + video frames
                   Python AI engine (main product offering)
```
- **Hub:** Node.js + TypeScript (real-time WebSocket fan-out, auth, UI serving, recording, history).
- **Web UI:** React + TypeScript (served by the hub).
- **AI engine:** Python, a **separate service and client of the hub API** with the `ai` role; gets video via the hub's re-stream.
- Rationale: isolation (AI load/crash never stalls driving or telemetry), AI independently versioned/swappable,
  can run on a separate GPU machine, best ecosystem per job.
- Message formats defined once (JSON Schema / OpenAPI) → generated TypeScript + Python types.
- Deployment: Docker Compose (hub + AI engine), multi-arch.
- Rejected: all-Python hub — its only gain (single deployment) is neutralised by Docker Compose; AI load would share the control process.
- Extended safety principle: **driving never depends on the AI (or hub) being healthy.**

## 23. Hub scale (DECIDED: multiple tanks, one site, hobby)
- Hobby project exploiting AI developments. User first chose one tank, then switched to **B: many tanks on one local site** since it is little extra work (~10–15% hub effort, near-zero tank effort) if designed in from day one.
- Tank identity: unique ID from the ESP32 MAC; mDNS name `conqueror-XXXX.local` (renameable); advertised as mDNS service `_conqueror._tcp`.
  (Supersedes the single `conqueror.local` name in §14/§15.)
- Hub: discovers all tanks, add/forget tanks, one connection per tank; **all data keyed by tank ID** (telemetry, recordings, missions, keys, settings).
- UI: tank picker + fleet overview (battery/status for all tanks).
- AI engine: addresses tanks by ID; may control one or several (e.g. cooperative exploring, follow-the-leader later).
- Still out of scope (YAGNI): cloud / internet remote access / multi-site / multi-user accounts.
- Users: one admin login (+ optional view-only guest).

## 24. Hub architecture (APPROVED)
Node/TypeScript modules:
| Module | Job |
|---|---|
| Tank manager | mDNS discovery, 1 WS + 1 video connection per tank, auto-reconnect, online/offline |
| Fan-out | re-share telemetry + video to any number of browsers and the AI engine |
| Control gateway | forward browser/AI commands with the matching tank key (human/ai role); the tank arbitrates |
| Auth | admin login (+ optional view-only guest), session cookies; tank keys server-side only |
| History | telemetry at full rate 7 days, downsampled to 1 Hz for 90 days; graphs |
| Recording | per-session video + telemetry, snapshots, disk cap, oldest-first deletion |
| Missions | saved waypoint routes per tank, sent to the tank's ESP32 |
| Events/logs | timeline: bumps, control changes, alarms, AI decisions |
| AI API | same commands as the app + video frames + event stream |

Storage: SQLite (single file) for settings, tanks, missions, events, telemetry history; video as MP4 (ffmpeg) on disk.

Web UI (React/TS) screens: Fleet overview · Drive (video, 2 joysticks, tilt, gauges) · Map (track + mission editor) ·
History (graphs, timeline) · Recordings (playback + synced telemetry) · Tank settings (calibration wizards, limits, sounds, keys, WiFi/OTA links) · AI (status, controlled tanks, decision log).

Deployment: Docker Compose (hub + AI engine), data in a mounted volume.

## 25. ESP32 firmware architecture (APPROVED, design section 2)
FreeRTOS tasks (Arduino-ESP32 core, PlatformIO; reuse ELEGOO camera code), PSRAM frame buffers:
| Task | Priority | Job |
|---|---|---|
| Uno link | highest | binary frames @115200, 100 ms heartbeat, latency measurement |
| Control/WS server | high | `/ws` clients, key auth, JSON ⇄ binary |
| Navigation | high | pose (x, y, θ) from Uno telemetry; return-home, waypoints, go-to-point |
| Camera | medium | MJPEG :81 (max 2 viewers), `/capture`; camera settings via API |
| WiFi manager | low | saved networks → AP fallback, captive setup page, mDNS `conqueror-XXXX` |
| OTA + REST | low | `/api/...`, firmware upload, info |

Arbitration split: **ESP32** arbitrates network clients (human vs AI by key role, handback timers) and forwards ONE command stream tagged with its source;
**Uno** arbitrates IR vs network and applies safety last (IR + safety survive an ESP32 freeze).
NVS storage: WiFi networks, tank name, keys (hashed), camera settings, saved missions.
Failures: Uno link lost → camera continues, "body offline", drive rejected · WiFi lost → Uno deadman stops, ESP32 reconnects/falls back to AP · ESP32 crash → watchdog restart; Uno already stopped; IR works.

## 26. Safety, calibration, self-test (APPROVED, design section 3)
Safety thresholds (all settings):
| Check | Trigger | Action |
|---|---|---|
| Tilt danger | pitch/roll > 35° | stop + alarm; locked until level for 1 s |
| Lifted | accel magnitude departs from 1 g (sustained) + free-spinning encoders | stop + alarm |
| Bump | accel spike > 1.5 g | brief stop + event with g-force |
| Stall | driven but no encoder motion 0.5 s | cut that motor + stall fault |
| Obstacle | < 15 cm | brake; proportional slowdown from 50 cm |
| Deadman | no command 300 ms | smooth stop |
| Battery (2S) | < 7.0 V low, < 6.6 V critical (under load) | warn / disable motors |

Calibration (from app/hub, stored): 1) gyro bias (2 s still; also auto when idle-still) · 2) motor deadband ramp (~20 s, needs floor space) ·
3) encoder distance (drive N counts, user enters measured cm) · 4) turn check (spin 360°, gyro vs encoders → slip) · 5) servo home trim.

Self-test at boot (~2 s; result reported + beep/LED): IMU alive/not saturated, battery plausible, ultrasonic echo, encoders clean (if enabled),
settings checksum, last reset reason. Critical (IMU, battery read) → driving locked. Non-critical (ultrasonic) → warning, obstacle brake disabled.

## 27. AI engine (IN PROGRESS)
### Requirements (user)
- **All** capability groups wanted: natural-language commands, vision perception, autonomy/mapping, watch & alert, personality & fun.
- **First priority: natural-language commands** (LLM agent with tank tools).
- Fun headline: **"don't let the baby catch you"** chase game.
- Add **depth perception** (Depth Anything or newer) and other recent AI capabilities.

### Child-play mode safety envelope (DECIDED principle; enforced below the AI)
- Speed cap (~20 %), gentle acceleration; never drives toward the child (retreat/circle only).
- Any bump / grab / lift → immediate stop, motors off.
- No cliff sensor: flat, user-chosen floor area only; camera depth helps but is NOT trusted for stairs.
- Requires track guards (pinch hazard) and adult supervision; the app asks "adult present?" before starting.
- Limits enforced by the Uno/ESP32 (reflex layer), so the AI cannot exceed them.

### Candidate technology (state as of 2026-10, verify versions at implementation time)
- Monocular depth: Depth Anything V3 (Nov 2025), V2 Small (proven, light), YOLO26 depth (fast; vendor claims) → "virtual laser scan", obstacle avoidance beyond the ultrasonic, partial drop-off cues.
- Open-vocabulary detect/segment/track: SAM 3 (Meta, Nov 2025, text-prompted concepts) + fast YOLO-family trackers; body pose for posture/gestures.
- Mapping: MASt3R-SLAM (~15 fps), VGGT-based SLAM, MAGiSt3R (Jul 2026) fused with encoder odometry; **semantic object memory** ("where did you see my keys?").
- Language: LLM agent (Claude) with tank tools; vision-language scene understanding; daily exploration diary; voice in/out via phone/hub (tank has only a buzzer).
- Fun modes: baby chase, follow-me, hide-and-seek, pet play, photographer mode, guard/patrol with alerts, personality engine.
- VLAs (SmolVLA, NORA, OpenVLA, π0): arm-oriented, need demos → **not now**; watch the space.

### Layered control (PROPOSED)
| Layer | Latency | Where | Examples |
|---|---|---|---|
| Reflexes | 1–20 ms | Uno (+ESP32) | obstacle brake, bump stop, child-mode limits |
| Skills | ~100 ms (5–15 fps) | AI engine, fast local models | follow, flee, track, depth avoidance |
| Planner | seconds | LLM agent | "play chase 5 min", "find the keys" |
The LLM never drives the motors directly; it selects and supervises skills.

### LLM provider strategy (DECIDED: switchable local ⇄ cloud, must be fast; all options on the table)
- Speed by architecture: the LLM is planner-only; skills run fast loops; a slow LLM never makes driving slow/unsafe.
- Instant "got it, thinking" feedback (sound/LED) on every command.
- Hard per-call time budget (e.g. 3 s for commands) → fallback cloud⇄local, or safe hold + "not sure, try again". Never waits indefinitely.
- Compact world-state text summary in prompts; camera images only when the LLM needs to look.
- **LLM router with profiles** (each user-configurable: provider, model, time budget):
  | Profile | Job | Target |
  |---|---|---|
  | Fast | everyday commands, reactions, chat | < 1–2 s |
  | Smart | multi-step missions | < 5 s |
  | Vision | scene questions | < 3 s |
- Cloud candidates (Anthropic SDK, current as of 2026-10): Claude Haiku 5.5 `claude-haiku-5-5` (fastest/cheapest; thinking can be disabled),
  Claude Sonnet 5.5 `claude-sonnet-5-5` (balanced; effort low or `between_tools`), Claude Opus 5.5 `claude-opus-5-5` (best planning; thinking can't be disabled → effort low; optional fast mode, Claude API only).
  Latency levers: streaming + eager tool-input streaming, prompt caching of system prompt + tools, low effort.
- Local candidates: SLMs with tool calling via Ollama / llama.cpp / MLX (Mac) / vLLM (NVIDIA); choose by benchmark at implementation time.
- Offline mode: fully local when there is no internet.

### Vision-first, hardware-agnostic engine (DECIDED principles)
User: "vision is the main input; the rest are just outputs." The whole engine (not only the LLM) is configurable to whatever hardware people have.

Camera bottleneck: stock OV3660 on ESP32 (3 MP sensor, but MJPEG, ~10–20 fps @ VGA, ~100–300 ms latency, narrow FOV (lens-dependent), low light limited).
Upgrade options: wide-angle OV2640 (120–160°, same connector, ~₹300, biggest win) · OV5640 (5 MP AF; may need ESP32-S3) ·
Pi Zero 2 W + camera (H.264, much better) · mounted phone.

Design:
1. **Camera source abstraction:** ESP32 MJPEG / H.264-RTSP / phone / USB.
2. **Pose-tagged frames:** every frame carries tank pose, heading, pan/tilt at capture time → image bearings become world bearings/positions.
3. **Metric depth:** relative monocular depth scaled to cm using the ultrasonic reading as an anchor; one-time checkerboard camera calibration (intrinsics).
4. **Active vision:** the AI steers pan/tilt (scan, keep target in view, glance toward turns).
5. **Configurable perception pipeline** (per stage: local/cloud/off, model, fps, resolution):
   detect+track (YOLO family, SAM 3) · depth (DA V2/V3, YOLO26-depth) · pose/gestures · 3D mapping (MASt3R/VGGT-SLAM) · scene understanding (Claude vision or local VLM).

Hardware tiers (auto-detected + benchmarked at first start; overridable):
| Tier | Hardware | Runs |
|---|---|---|
| 0 Cloud | any laptop, no GPU | tiny local detector; VLM/LLM via cloud |
| 1 CPU/Pi | Pi 5, old PC | + YOLO-nano tracking, low-res depth 2–5 fps |
| 2 Apple Silicon | M1–M4 | + real-time depth, SAM 3 on demand, local SLM (MLX) |
| 3 NVIDIA | RTX-class | everything local: real-time SAM 3, 3D mapping, bigger local LLM/VLM |
- Features declare requirements; unavailable ones are greyed out with the reason (never half-working).
- One config file + hub settings page; presets `cloud`, `pi`, `mac`, `nvidia`.

### Stock camera (CONFIRMED by user: OV3660)
- Sensor: **OV3660**, 3 MP (2048×1536), better low light and image quality than the OV2640.
  (My earlier OV2640 inference from schematic voltages was wrong; the ELEGOO code special-cases OV3660_PID in app_httpd.cpp:697.)
- Board: ESP32-WROVER-Camera-V1.2, 24-pin 0.5 mm FPC; code pin map = CAMERA_MODEL_M5STACK_WIDE; original default stream SVGA 800×600.
- Usage plan: stream ~640×480–800×600 for real-time vision (WiFi-bound); **full-res 3 MP snapshots on demand** for detail (labels, small objects).
- Firmware reads the sensor PID at boot and applies per-sensor settings (OV2640 / OV3660 / OV5640).
- Upgrades: wide-angle OV3660 (exists, less common) · wide-angle OV2640 (drop-in, lower quality) · OV5640 compatibility unknown until tested · Pi Zero 2 W = board replacement.
- Fisheye distortion (if a wide lens is fitted) is corrected by checkerboard calibration.
- ESP32↔Uno UART: ESP32 IO33 = RX, IO4 = TX on the 4-pin XH2.54 connector P1 (matches the original firmware's Serial2).

### Open
- [x] Camera: **keep stock OV3660**; user may upgrade later after comparing results.
  → Add a **camera benchmark tool** (hub/AI): records fps, end-to-end latency, low-light noise, detection confidence/recall on a fixed test scene, depth quality, FOV coverage → side-by-side report to compare cameras before/after an upgrade.
- [x] AI compute: **auto-detect** (Mac / NVIDIA / CPU) + cloud fallback; tiers per §27.

## 28. AI engine architecture (APPROVED, design section 5)
Pipeline: Hub (video + telemetry) → 1 Frame ingest → 2 Perception pipeline → 3 World model ← queries ← 5 Agent/LLM planner → picks/supervises 4 Skills → commands to hub (AI key) → tank (safety always applies).
1. **Frame ingest:** frames matched to telemetry (pose, heading, pan/tilt) via the ESP32 capture timestamp per frame.
2. **Perception pipeline:** configurable stages (§27); a budget scheduler runs cheap stages every frame, heavy ones on keyframes/on demand.
3. **World model:** tank state/pose; tracked objects with world positions + last-seen (persistent semantic memory); occupancy map (depth + ultrasonic + pose); people tracks (e.g. baby position/approach speed).
4. **Skills** (5–15 Hz loops; start/stop/status; declare requirements): look_around, track(target), follow(target, distance), keep_away(target),
   find(object), go_to(x,y) (delegates to ESP32 navigation), explore, patrol, photograph, avoid_with_depth.
5. **Agent/planner:** LLM router (fast/smart/vision profiles, time budgets, fallback); tools = skills + queries (what do you see, where is X, snapshot, say/beep/LED); runs on commands and events, not continuously.
Also: personality engine (mood → sounds/LED/motion style) · mode envelopes (child-play etc., duplicated here; tank enforces hard limits) ·
voice STT/TTS via the hub (local or cloud) · **replay mode** (re-run recorded sessions offline) · model registry (download/cache per tier) ·
observability (decision log, per-stage timing, shown on the hub AI page).

## 29. Testing (DEFERRED by user)
- Design section 6 (simulator, layered test strategy) was rejected as not useful for now. Testing is decided per task during implementation planning.
- Kept minimal: a short **real-tank safety checklist** (deadman, obstacle brake, lift, tilt, battery, child-play limits) run before trusting new firmware.

## 30. Repository (DECIDED)
Monorepo, remote `https://github.com/mannuray/conqueror.git`, branch `main`:
```
docs/            design notes, specs, wiring guide
protocol/        single message definitions → generated Uno C, ESP32 C++, TypeScript, Python
firmware/uno/    Arduino Uno body firmware (PlatformIO)
firmware/esp32/  ESP32 camera/comms firmware (PlatformIO)
hub/             Node/TypeScript server + React UI
ai-engine/       Python AI engine
docker-compose.yml
```

## 21. Operating modes: standalone vs hub (DECIDED by user requirement)
- **The tank must be fully controllable by the app without any server** ("standalone"). The hub is an optional add-on for rich features.
- Standalone (app ↔ ESP32 directly, tank AP or home WiFi): driving (joysticks, tilt), video, pan/tilt, all safety, LED/sound,
  live telemetry, gyro turns, drive-distance, **pose / return-home / waypoints (on the ESP32, §17)**, calibration and settings, IR remote.
- With hub: everything above + user accounts, multi-viewer fan-out, telemetry history/graphs, recording, map view, mission editor, logs, AI engine.
- **The tank is always the server**; the hub is a client that auto-discovers tanks via mDNS (`_conqueror._tcp`, §23) and connects.
- The app has two connection targets: "Tank (direct)" or "Hub"; same command set, so the app code is shared.
- App and hub may be connected simultaneously; priority arbitration decides control.
- ESP32 video budget ≈ 2 MJPEG viewers (e.g. app + hub); extra viewers go through the hub.
- **Design rule: the tank never depends on the hub.** Hub failure changes nothing for app/IR control.

## 18. Firmware updates (DECIDED: option A)
- ESP32: OTA over WiFi (upload from the setup page by admin; can also be pushed by an admin-key client).
- Uno: USB only, with the ESP32 serial link disconnected during upload (shared D0/D1), as in the original kit.
- The ESP32 checks the Uno firmware version at boot and warns in telemetry/UI if it is incompatible with the ESP32 protocol version.

## 16. ESP32↔Uno link (PROPOSED, internal)
- UART (Uno D0/D1 ↔ ESP32 Serial2), **115200 baud** (the old firmware used 9600; too slow for 20 Hz telemetry).
- **Binary frames:** `0xAA | len | type | seq | payload | CRC-8`. Small, fast to parse on the Uno, detects corruption.
- The ESP32 translates JSON (clients) ⇄ binary frames (Uno). Unknown/corrupt frames are counted and dropped.
- Link heartbeat both ways (~100 ms); the Uno treats link loss as a deadman stop.
- USB debugging shares D0/D1 → the debug console on the Uno uses the same framed protocol (a small PC tool decodes it), or the ESP32 is unplugged while debugging.

## 20. Uno firmware architecture (APPROVED, design section 1)
Cooperative, non-blocking scheduler (no delay()):
| Task | Rate | Job |
|---|---|---|
| Link | every loop | RX/validate frames, TX telemetry |
| IMU | 200 Hz | gyro/accel, heading, tilt, bump |
| Motor control | 100 Hz | speed PID (encoders) or open-loop comp, heading PID, ramps, deadband |
| Safety supervisor | 50 Hz | lift, tilt, obstacle brake, deadman, battery, stall; overrides everything |
| Servos | 50 Hz | smooth pan/tilt profiles |
| Ultrasonic | 20 Hz | non-blocking, interrupt-timed echo |
| LED/buzzer | 50 Hz | priority-layered patterns/tones |
| Battery / telemetry | 10 Hz / 1 Hz | filtering, health stats |

Modules: drivers (motors, encoders, IMU, ultrasonic, servos, buzzer, LED, IR decoder, battery);
control (speed controller interface with open-loop/encoder-PID implementations, heading controller, motion primitives);
arbitration (IR/human/AI, handback timers); safety supervisor (final gate); comms (binary frames); settings (EEPROM + checksum, defaults on corruption).

Data flow: source (link/IR) → arbitration → primitive → heading/speed controllers → **safety supervisor** → motor driver.
Watchdog reset with the reset reason reported at boot.
Timers: T0 motor PWM + timekeeping, T1 servos, T2 buzzer; IR + ultrasonic via pin-change interrupts.

## 13. Risks
- **Uno flash/RAM budget** (32 KB / 2 KB) with the full feature set. Mitigations: no ArduinoJson/IRremote/I2Cdev libraries;
  tiny single-LED WS2812 driver instead of FastLED; compact protocol; build a skeleton first and measure.
  Overflow plan: move derived metrics (runtime estimate, roughness, time-to-collision, lifetime stats) to the ESP32.

## 7. Open questions
- [x] Encoder motor: DFRobot FIT0458 (see 6d).
- [x] Compass: user is buying a cheap "HMC5883L" board (likely a QMC5883L clone). The firmware auto-detects 0x0D (QMC) / 0x1E (HMC) and reports which one at boot. Chip marking "DA 5883" = QMC, "L883" = genuine HMC.
- [x] FIT0458 fit: stock motors are TT format, so it is a drop-in.
- [ ] Battery pack voltage confirmation (assumed 2S Li-ion 7.4–8.4 V).
- [x] Stock motor: TT format (exact RPM unknown; not needed, since calibration measures it).
- [ ] "Compass": does this mean the MPU6050 gyro heading, or adding a real magnetometer? (See discussion.)
- [x] Buzzer: **passive** (tones and melodies possible).
- [ ] Buzzer pin: which of A0/A1/A2 (confirm during wiring).
- [x] LEDs: 1.
- [x] Control handback timing (§2).
- [x] Client API (§15).
- [x] Hub host: anywhere (Docker, multi-arch).
- [x] Hub stack (§19).
- [ ] Uno↔ESP32 link format.
- [x] Telemetry contents and rate (§12).
- [x] Sound and LED catalogue (§8).

## 20. Tank Logo — a Logo-like language to program the tank (DECIDED 2026-10-11)
- **Who:** all three — children learning to code, the owner, and the AI engine (which writes programs).
- **Authoring:** a small built-in code editor (IDE) in the web app (hub and standalone Cockpit-lite); no block editor for now.
- **Language:** turtle commands map onto existing primitives — `FORWARD`/`BACK` → MOVE (cm, needs encoders), `RIGHT`/`LEFT` → TURN, `ARC` → arc turn; plus `REPEAT`, `TO … END` procedures, variables, `IF`, `WAIT`, sensor values (`DISTANCE`, `TILT`, `BATTERY`), `BEEP`/`PLAY`, `LED`, `LOOK` (camera). No pen: the app draws the turtle path from odometry.
- **Split across tiers:**
  - **ESP32 gateway — program runner:** receives a validated, compiled step list; runs it on the tank, waits for each primitive, evaluates simple sensor conditions, enforces loop/time limits, aborts on STOP / IR / owner change, reports the current line. Works standalone (no hub, no AI).
  - **Hub / web app — IDE:** editor, syntax highlighting, child-friendly errors, path preview before running, step mode, live turtle path, saved-program library per child. Parses and compiles; uploads the step list.
  - **AI engine:** natural language → Logo program (shown and previewed before it runs), explains code, **vision words** (`FIND`, `FOLLOW`, `WAIT UNTIL SEE …`). Programs using vision words run in the AI engine, which sends core steps to the tank.
  - **Bench tool:** `bench logo run file.logo` — first runnable version, executes client-side command by command.
  - **Uno:** no change.
- **Two program kinds:** core programs run on the ESP32 standalone; AI programs (any vision word) run in the AI engine.
- **One language, two parsers** (Python for bench/AI, TypeScript for the IDE), kept identical by a shared grammar spec + shared conformance test programs with expected step lists (same approach as the protocol vectors).
- **Safety:** every step is an ordinary command, so obstacle brake, child-play envelope, deadman, tilt/lift all apply; STOP or IR aborts the whole program; loops have step and time limits; a program runs under its sender's priority (IR > human > AI).
- **Roadmap:** spec now (design only; Plans B–D unchanged) → after Plan D: Python package + `bench logo run` → phase 4: ESP32 runner + program API → phase 5: IDE in Cockpit-lite → phase 6: library, natural language → code, explanations, vision words.
- Next: language spec `docs/superpowers/specs/2026-10-11-05-tank-logo-design.md`.
- Spec approved 2026-10-11 (`docs/superpowers/specs/2026-10-11-05-tank-logo-design.md` §12): English keywords only; events later (v2); no timed fallback without encoders (clear error); saved programs on the tank run from IR keys 1–9 in v2; `STOP` ends the whole program.

## 21. Home deployment topology (DECIDED 2026-10-11)
| Device | Role |
|---|---|
| Raspberry Pi 3 Model B (1 GB, owner's, 2017) | **Hub**: NestJS backend + SQLite + serves the web app; always on |
| PC | **AI engine**; switched on when AI is wanted; connects to the hub as a client and may come and go |
| Phone (Redmi Note 8 Pro) | **Controller**: Cockpit/IDE in the browser, phone-tilt steering, IR blaster as backup NEC remote, optional overhead camera for path checks |
| Tank | Works standalone with the phone when the Pi and PC are off |
- The phone is not used as the AI engine (CPU-only Python in Termux, no GPU — too weak for vision-first) nor as the primary hub host (no Docker, MIUI background killing, battery wear when always charging).
- Hub on the Pi: arm64 Docker image if the Pi runs a 64-bit OS (Pi 3/4/5); armv7 (Pi 2 / 32-bit OS) would need an extra image or native install; armv6 (Pi 1/Zero) cannot run Node 24. **Confirmed: Pi 3 Model B (1 GB)** → 64-bit Raspberry Pi OS Lite + the arm64 hub Docker image as specced; prefer Ethernet (WiFi is 2.4 GHz only); hub budget ~200–300 MB RAM.
- Hub LLD notes for the Pi: never re-encode video on the Pi (store the MJPEG stream / remux only); recordings on a USB disk/SSD, not the SD card; `docker-compose` splits hub (Pi) and AI engine (PC) instead of one compose file.

## 22. Hardware correction: the ESP32 board is an ESP32-S3 (2026-10-12)
- Photo of the board: silkscreen **ESP32S3-Camera-V1.0**, module **ESP32-S3-WROOM-1**, USB-C connector, test points T1–T14. The tank joins the home network (owner-modified firmware) as `esp32s3-9e74b4.lan`.
- Every earlier statement "ESP32-WROVER camera board V1.0" (specs 00/02, ESP32 LLD, bridge LLD, Plan C, CLAUDE.md) is **superseded**.
- Impact: Uno and Plan B unchanged. Plan C and the ESP32 gateway LLD must change build target to `esp32s3`, the UART pins to the Uno and the camera pin map (WROVER pins IO33/IO4 do not apply), and check PSRAM size/mode (WROOM-1 Nx Ry variant, octal PSRAM if R8).
- Open: pin map source — owner's modified firmware source, ELEGOO's ESP32-S3 kit code, or a read-only esptool flash dump. Plan C's first step must verify the chip with esptool before flashing.

## 23. Uno read-back (2026-10-12, read-only, from the Linux dev machine)
- Board answers as **ATmega328P** with **Optiboot v4.4** at **115200** baud through a **CH340** USB chip (`/dev/ttyUSB0` on Linux). Plan B upload settings fit; Optiboot 4.4 does not pass MCUSR → Plan B ruling R16 (reset reason "unknown" unless plausible) applies to this board.
- Installed firmware: 31.9 KB of 32 KB, ArduinoJson-based ELEGOO-style JSON commands (`D1`/`D2` keys) but not byte-identical to the 2021 ELEGOO source (no `_ok}` replies) — a newer/modified build. Replaced by Plan B.
- The ESP32-S3 camera board is not detected over USB-C on either machine with cables that work for the Uno → suspect the board's USB-C power/data path; chip and pins to be confirmed another way (ELEGOO's current S3 code, or a different cable/adapter).

## 24. ESP32-S3 pin map and old-firmware interface (recovered 2026-10-12)
Source: read-only flash dump of the owner's board (source code lost) + disassembly of the running app. Chip via esptool: ESP32-S3 (QFN56) rev v0.2, 8 MB flash (GigaDevice), 8 MB embedded octal PSRAM, MAC 48:ca:43:9e:74:b4. Built as Arduino `esp32:esp32:esp32s3:CDCOnBoot=cdc,PSRAM=opi`.
| Function | Pins / values | Confidence |
|---|---|---|
| UART to Uno (`Serial1`) | **RX GPIO3, TX GPIO40**, old firmware at 115200 8N1 | high |
| Camera (= ESP32-S3-EYE map) | PWDN −1, RESET −1, XCLK 15, SDA 4, SCL 5, D7..D0 = 16, 17, 18, 12, 10, 8, 9, 11, VSYNC 6, HREF 7, PCLK 13; XCLK 20 MHz, JPEG | high |
| USB | native USB-Serial/JTAG (GPIO19/20), enumerates as 303a:1001 → `/dev/ttyACM0` | confirmed |
- GPIO3 is a strapping pin (JTAG source select, sampled at reset) — fine for UART RX after boot; note for the gateway LLD. GPIO 26–37 are taken by flash/octal PSRAM.
- Old firmware interface: `/stream` (port 80), `/control` + `/cam_status` (port 81, camera settings only: res, quality, fps); **motion = raw UDP bridge on port 8888** (each datagram forwarded unchanged to the Uno, Uno lines returned to the sender); no STOP, no timeout on the ESP32 side. AP mode only: open setup portal on 8080 + DNS 53.
- Old Uno protocol (ELEGOO JSON): `{"N":100}` = stop/standby; `{"N":2,"D1":dir,"D2":speed0-255,"T":ms}` = timed move (dir 1 left, 2 right, 3 forward, 4 backward).
- Impact: Plan C and the ESP32 LLDs switch to target `esp32s3`, UART RX 3 / TX 40 at 250000, S3-EYE camera map, octal PSRAM; flashing via USB-CDC (`/dev/ttyACM0`). Revise when polishing Plan C.

## 25. Catalogue update from the old firmware (DECIDED 2026-10-12)
Compared the decoded old LED/buzzer behaviour (`docs/legacy/uno-old-led-buzzer.md`) with §8. Changes to §8:
- **LED:** add *obstacle brake stop* → fast red blink (pri 2). Idle colours **breathe**; while driving, **brightness rises with speed**. Toggle confirmation: **3 quick blinks, green = on, red = off** (mute, quiet, parking beeps, override). Brightness cap setting **`led_max` default 50/255**. Startup stays rainbow; collision stays a short white flash (old never-clearing white flicker was a bug — discarded).
- **Sounds:** startup = the old **rising sweep** (200, 500, 1000, 1500, 2000, 2500, 3000 Hz, then 1500/2000 Hz). Tilt siren is built on the old **2500/3000/2500 Hz chirp**; the same chirp plays **once** when the obstacle brake stops the tank. The old **13 melodies** become named catalogue sounds (≈0.5 KB flash) usable by the app, AI and Tank Logo `SOUND`. Low/critical battery sounds stay as in §8. Old blocking player discarded (new player is non-blocking).
- **Battery:** low warning **7.2 V**, critical **6.6 V**, **0.2 V hysteresis** on both.

## 26. Safety Override mode (DECIDED 2026-10-12)
The old firmware could switch the safety stops off (`N=11`); the owner wants human full-control, but bounded:
- **Relaxes:** obstacle brake and bump stop **off**; tilt cut-off raised to **65°** (tank tips at ~75°; wide, low centre of gravity).
- **Never relaxed:** deadman / link-loss stop, battery critical, motor stall cut, lift detection, STOP.
- **Who:** human only — IR remote (hold a key 2 s) or app/web with a human/admin key and a confirmation. **Never the AI, never a Tank Logo program, never while the child-play envelope is active.**
- **Indication:** LED amber-red pulse over the base colour, chirp on enter/exit, telemetry flag, hub timeline entry.
- **Ends:** after **60 s without driving** or **5 min** maximum, and on STOP, owner change, link loss or reboot. Never persistent.
- CLAUDE.md safety rule reworded: never weakened **except through this designed Override**.
- Follow-up (design-first): protocol additions (override command/event/flag, settings), spec 02 + Uno LLD sections, then Plan B tasks.
- 2026-10-12 owner decisions on the Override design (Uno LLD §10.8): (1) flag in `flags2` bit 8 + event — accepted; (2) IR `*` held 2 s — accepted, code 0x42 confirmed at bring-up; (3) refused while a hard fault is latched — accepted; (4) **only the child-play envelope blocks Override** (marked by `ENVELOPE.lock_brake` bit 1 `CHILD_PLAY`); adult envelopes keep their speed/accel caps under Override; (5) Plan B only detects bumps — Override bump relaxation is a no-op until a bump stop exists; (6) **critical self-test failure (IMU missing/failed, battery reading implausible) locks all motion** until a passing `SELF_TEST` re-run or reboot, Override cannot lift it (LLD §10.9); (7) **EEPROM save staged per block** so the writer queue (128 → 80 B) can never overflow (LLD §10.10).
- 2026-10-12 owner: a self-test lock caused **only** by the battery-range check clears **automatically** once the battery reading has been 5-9 V continuously for 1 s (USB-only boot unlocks when the battery is switched on; event/LED/sound as for a passing re-run). An IMU failure still needs an explicit self-test re-run or reboot; Override still cannot unlock (Uno LLD §10.9).

## 27. Self-describing firmware (DECIDED 2026-10-12)
Lesson from the lost old firmware source: every board must be able to tell how to talk to it and where its code is.
- **ESP32 read-only pages:** `/help` (human page) and `/info` (JSON) — firmware name, version, **git commit**, build date, repo URL; WiFi mode, IP, mDNS, ports, Uno link baud; protocol cheat-sheet **generated from `protocol/defs`** (frame format, main commands with example bytes, STOP, error codes); hardware facts (board, chip, pin map, flash/PSRAM); reflash commands (esptool/pio; Uno: Optiboot 115200, S1 switch); Uno firmware version/commit from HELLO.
- **Embedded source:** the ESP32 build packs `git archive` of the whole repo (incl. Uno source; compressed, ~1–2 MB) into a separate flash partition, served read-only at `/source.tar.gz`.
- **Rules:** read-only (no control, no settings — the dev bridge has no auth); **no secrets** (`secrets.h` is git-ignored and never packed); static, small.
- **Habits:** embed the git commit + version in both firmwares (HELLO, `/info`, bench tool); tag every flashed release on GitHub with its binaries.
- **Where:** Plan C bridge gets `/info` + `/help`; phase 4 gateway gets the full page + `/source.tar.gz`; Plan B reports version + commit in HELLO. Applied when polishing Plan C and in the gateway LLD revision.
- 2026-10-13 applied: HELLO (0x80) carries `commit: u32` (first 8 hex digits of the git commit as a number, 0 = unknown); HELLO payload 5 → 9 bytes; **protocol_version 1 → 2** (breaking, nothing deployed). Uno build sets it via `scripts/git_commit.py` (PlatformIO pre-script, `-DCQ_GIT_COMMIT`); see Uno LLD §10.11.
- 2026-10-12 owner: Tank Logo **program runner stays on the ESP32** (confirmed); the `/help` page also carries a Tank Logo quick reference (words, limits, how to upload/run/stop a program).
- 2026-10-12 owner: motion must keep the old firmware's **gyro PID** behaviour and run on a **stock tank without encoders**; encoders only add features. Confirmed already in the design: setting `encoders_enabled` (default 0) — without encoders: gyro heading hold/turn-rate PID + open-loop speed with deadband compensation; with encoders: per-track speed PID, MOVE distance, stall/slip, odometry. Encoders enabled but silent while driving → fault + fallback to the gyro-only mode.

## 28. Basic Drive page on the ESP32 (DECIDED 2026-10-12)
A small phone/web driving page served by the ESP32, so the tank can be driven from a phone right after Plan C (no laptop/hub/Pi). It complements, not replaces, the rich hub/Cockpit UI (§ hub decisions stand).
- **Page:** touch joystick (release = stop) + optional **phone-tilt steering**; big **STOP**; speed slider; **camera view** + **camera pan/tilt** (returns home on release, as designed); live telemetry: battery, distance ahead, tilt, heading, current owner. **No** horn/LED buttons (sounds/colours stay in Cockpit and Tank Logo).
- **Under the hood:** phone → WebSocket (small JSON) → ESP32 → binary body-link frames (Plan A's `cq_protocol.h` compiled for ESP32) → Uno. The ESP32 performs the handshake and sends heartbeats while the page is connected; page gone/phone asleep → Uno deadman stops the tank (0.3 s). The WebSocket API is shaped as the **first slice of the phase-4 gateway API** (ESP32 LLD) so Cockpit-lite/hub reuse it.
- **Owner choices:** **no PIN/auth** ("keep it fun"; home network only, like the dev bridge); **one driver at a time** (first to drive owns control; others get BUSY; STOP accepted from anyone; IR remote beats all); **no extra speed cap** on the page (full capability; Uno safety — obstacle brake, tilt, deadman, envelope when set — still applies).
- **Where:** Plan C (bridge + Basic Drive page). Plan B unchanged. Order: ESP32 bridge LLD update (classes + diagrams) → Plan C polish (also ESP32-S3 pins, OTA, chip check, `/help` + `/info` + Logo quick reference).
- 2026-10-12 owner — Basic Drive page shape: **one HTML file**, inline CSS + **plain JS** (no framework, no npm, no build step), ~15–25 KB gzipped in flash, served at `/`; **responsive** (portrait: camera above joystick; landscape: camera centre, controls at the sides); styling borrowed from the Stitch mobile Cockpit (Phosphor) as plain CSS; the future phone app shows the same page in a WebView. Transport: one WebSocket `/ws` (drive ~20 Hz while held, STOP on release; telemetry ~10 Hz), camera as `<img>` on the MJPEG stream, pan/tilt via a small second joystick/arrows (returns home on release), pointer events for touch + mouse.
- Phone-tilt steering: browsers expose motion sensors only on https, so on `http://` the **toggle is shown only when the browser provides the sensor** (feature detection); full tilt steering comes with the phone app's WebView. No self-signed https.
- **Add to home screen:** tiny web manifest + icon so the page opens fullscreen like an app.
- 2026-10-12: designed in **`docs/lld/esp32-bridge-lld.md` Revision 2** (ESP32-S3 pins/partitions, build + chip check, `/info` `/help` `/source.tar.gz`, ArduinoOTA, link owner bench-vs-phone, frame-aligned UART writer, WS API slice); its R2.14 lists the pending owner confirmations.
- 2026-10-12 owner: **all 9 confirmations of ESP32 bridge LLD Revision 2 (R2.14) accepted** — link-owner rules (bench owns from TCP connect; phone owns from first drive until 5 s idle; STOP from anyone; master change re-handshakes; IR beats all), BUSY vs NOT_OWNER wording, **ArduinoOTA for the ESP32** with a password in `secrets.h`, only while nobody drives (Uno stays USB-only), source archive excludes the Stitch PNGs, no envelope sent by the bridge (full capability; child play set from hub/Cockpit later), max 2 camera viewers, telemetry 10 Hz + 1 Hz to the page, `drive{v,w}` with the speed slider on the page, protogen generates the `/help` protocol cheat-sheet.
- 2026-10-12: **buzzer confirmed passive** from the decoded old Uno firmware — Arduino `tone()` on A0 (Timer2 COMPA ISR) playing melodies of different frequencies; an active buzzer could only beep at one fixed pitch. Matches spec 0 (A0, passive).
- 2026-10-13 owner — Plan C rewrite confirmations accepted: calibration shown as owner "human" on the page; anyone may move the camera while nobody drives (only the driver while driving); Uno reset/admin requests answered UNAVAILABLE by the bridge (gateway feature); welcome carries `you`/`owner_client`; rate limits ≈25 drive msgs/s per client, max 4 WS clients; socket split 6 page/camera + 2 bench (lwIP 16). Controller ruling: STOP from the page jumps the TX queue (fast path), not FIFO.
- 2026-10-13 owner: bridge keeps the **1 s bench-silence drop**; Plan D's simulated WiFi-stall test uses **0.6 s** (still well above the Uno's 0.3 s link-loss stop). Plan D also reports "bridge busy" when the bridge closes the socket during the handshake.

## 29. Board switch: Arduino Mega 2560 now; Uno "Lite" profile for stock tanks (DECIDED 2026-10-13)
- **Why:** after Plan B Tasks 1–6 the Uno build used 24.2 KB of 30 KB flash and 1357 of 1750 B RAM, with Tasks 7–15 (encoders, calibration, PID, primitives, pipeline, servos, catalogue, IR driving) estimated at +12–18 KB. Compiler options saved only ~0.6 KB.
- **Decision (owner):** the body board becomes the **Mega 2560** (owner has one; SmartCar Shield V1.1 fits) — 256 KB flash, 8 KB RAM. Firmware stays board-agnostic (`BOARD_*`); domain code and Tasks 1–6 tests unchanged.
- **Hardware rework (Mega):** I2C jumpers **20→A4 (SDA), 21→A5 (SCL)** (shield wires the MPU6050 to A4/A5; firmware keeps A4/A5 as inputs); encoder signal wires moved from A1/A2 to **A8 (left) / A9 (right)** (PCINT2; A0–A7 have no pin-change interrupts on the Mega); IR receiver: jumper **D9→A10** (D9 has no PCINT on the Mega; D9 stays a high-impedance input). LED on D4 is PG5 on the Mega (driver change only). Motors D5/D6/D7/D8/D3, servos D10/D11, buzzer A0, ultrasonic D12/D13, battery A3, button D2 unchanged.
- **Stock tanks (owner question):** one codebase, two build profiles — **Full** (Mega: everything) and **Lite** (Uno: safety core, gyro heading/turn PID, DRIVE/TURN, sensors, IR, servos, basic sounds/LED; no encoder-only features — a stock tank has no encoders). HELLO `caps` is extended so clients hide/refuse unavailable features (as Tank Logo already does for `FORWARD` without encoders). Lite is designed and sized after Plan B is finished on the Mega.
- Next: Uno LLD "Mega 2560 board support" section → Plan B revision (Mega build env + board-support task before Task 7; Mega-aware drivers in Tasks 7, 12, 13) → continue execution.

- 2026-10-13 owner — Mega pins revised (LLD §11.1): IR jumper **D9→A14** (PK6); **buzzer moved off the shield to D24**; encoders (to be fitted later) **left A/B → A8/A9, right A/B → A10/A11** (channel A used now, B wired for quadrature later). Firmware starts with encoders disabled (stock gyro-only mode).
- 2026-10-13 owner: **buzzer stays on the shield A0 port** (its ground is already there); only IR (A14) and the encoder pins change on the Mega.

## 30. No hardware rework: the shield plugs onto the Mega as-is (DECIDED 2026-10-13)
- **Principle (owner):** users must never need jumpers, soldering or rewiring to make the project work — "no messy hardware changes that make or break the project". The SmartCar Shield V1.1 plugs onto the Mega exactly as onto the Uno; every pin difference is handled in firmware.
- **Supersedes** the jumper plan of §29 / LLD §11.1 (D20→A4, D21→A5, D9→A14, encoders on A8–A11): no jumpers at all.
- **IMU (I2C on A4/A5):** on the Mega, A4/A5 are not the I2C pins → a small **software I2C master** (bit-banged, open-drain via DDR) on A4 (PF4) / A5 (PF5). The Uno keeps the hardware TWI.
- **IR (D9):** on the Mega D9 has no pin-change interrupt → a **20 kHz timer sampler** (Timer1, free on the Mega) reads PH6 every 50 µs and reports falling edges to the NEC decoder. The Uno keeps its PCINT ISR. Echo (D12 = PB6) keeps PCINT0 on the Mega.
- **Encoders (owner, 2026-10-13):** encoder cables are independent wires, not shield rework, so on the Mega they plug **directly into the Mega header**: left A/B → **A8/A9**, right A/B → **A10/A11** (PCINT2, channel A used now, B reserved for quadrature). Uno: A1/A2 on the shield as before.
- Buzzer A0, motors, servos, LED, button, battery: unchanged (already worked).
- Costs: ~3–5 % CPU for the IR sampler; IMU burst read ≈ 0.5–0.7 ms (vs 0.38 ms) — inside the 5 ms IMU period; both documented in LLD §11.4.
- Order: LLD §11.4 → Plan B Task 6c (drivers + host test of the edge sampler) → code → hardware check (IMU answers, IR codes, encoders later).

## 31. Scheduler phases fix the once-a-second 6.8 ms pass (DECIDED 2026-10-13)
- On the Mega, max loop pass was 6.8 ms (limit 4 ms) while load was ~51 %. Cause: all tasks started at phase 0, so once a second all 14 tasks ran in one pass.
- Fix: each task has a start phase (IMU 0, control 2.5 ms, slow telemetry/camera 7.5 ms, UI 17.5 ms). Measured max pass 3.3 ms, load 52 %. Details: LLD §11.5.
- Investigated and rejected: removing the soft-I2C delays (breaks I2C timing), faster SCL polling (no gain).

## 32. Servo ports on the shield (CONFIRMED on the bench 2026-10-13)
- The SmartCar Shield V1.1 servo ports are labelled 1 and 2. Bench test (pan command only, then tilt only): **port 2 = D10 = pan (left/right)**, **port 1 = D11 = tilt (up/down)**.
- Plug the pan servo into port 2 and the tilt servo into port 1; brown/black wire to G/−. Swapping plugs is the fix if they are mixed up; firmware keeps D10 pan / D11 tilt (no software swap).

## 33. Ultrasonic: accept slow clone modules (DECIDED 2026-10-13)
- The owner's ultrasonic answers 2.2 ms after the trigger; the firmware only waited 2 ms, so it reported a fault although the sensor works (25 cm measured).
- The answer window is now 10 ms (still fits the 50 ms ping period). An unplugged or dead sensor still faults. LLD §11.6.

## 34. Shield probe on the owner's tank: both tracks forward = direction pin HIGH (CONFIRMED 2026-10-13)
- Probe on the stand (PWM ramp to 120 per track and direction): left forward/reverse correct; right ran backward with the ELEGOO starting guess (right forward = LOW).
- Fix in firmware only (`board_config.h`: `kDirRightForwardHigh = true`); motor wiring stays stock. Re-probe: all four cases PASS.
- Bench note: a calibration request sent right after boot was refused (`CAL_PRECONDITION`). Cause: "moving" read true for the first 300 ms after boot; fixed with `MotionTimer` (LLD §11.7). An IR key press during a script cancels it (by design: IR takes ownership).

## 35. Phase 2 floor tests run wirelessly after Plan C (DECIDED 2026-10-13)
- The owner has no USB cable long enough for floor driving, and on the stand the gyro cannot see the tank turn (tracks in the air), so turn/heading/MOVE accuracy can only be proved on the floor.
- Plan B is signed off on **Phase 1 (stand)** alone. **Phase 2 (floor)** runs after Plan C over WiFi: the ESP32 bridge passes TCP 3333 frame-aligned to the Mega, so the smoke tool only needs a TCP transport (pyserial `serial_for_url("socket://conqueror-bridge.local:3333")`) — or the Plan D bench tool. Shield switch S1 on the ESP32 side for these runs.

## 36. Plan B final-review minor items — what we did (DECIDED 2026-10-13)
| # | Item | Decision |
|---|---|---|
| 1 | Settings loader buffer was a hand-written 64 B | **Fixed:** sized from the settings structs (can never be too small) |
| 2 | "clearDirty after save can hide a change made mid-save" | **No change needed:** the dirty flag is not read anywhere; saving is explicit (SETTINGS_SAVE saves the values at that moment, a second SAVE during a save gets BUSY), so nothing is silently lost |
| 3 | Smoke tool termios2 also needs the input speed (CIBAUD/BOTHER<<16) | **Plan D:** the bench tool's `SerialTransport` does it right (Plan D Global Constraints) |
| 4 | Smoke tool's exit STOP is dropped while paused | **Leave:** firmware link-loss stops the tank anyway |
| 5 | Encoder interrupt duration not measured | **When the encoders are fitted** (GPIO toggle + scope or micros) |
| 6 | WS2812 low-time margin for some clone LEDs | **Leave** unless an LED misbehaves |
| 7 | IMU check accepted only MPU-6050 (0x68) | **Fixed:** also MPU-6500 (0x70) and MPU-9250 (0x71), same register map; host test `test_imu_id_accepts_mpu6050_family` |
| 8 | DRIVE_RATE UNAVAILABLE sends no REJECTED event | **Leave:** the ACK already says it |

## 37. Plan C review follow-ups (DECIDED 2026-10-13)
- **Deferred (owner):** moving `/source.tar.gz` off the port-80 control server (review I2 part c) — not urgent; revisit when the project is finished. *(Done 2026-10-15 after Plan C check 9 — bridge LLD R3.11.)* Parts a, b, d of I2 are done (1 s socket timeouts, a stuck client is closed, the page skips drives while its send buffer is full).
- **Fix now (owner):** all 12 minor review findings (M1–M12) of the Plan C final review.
- **USB stays plugged in** until the first OTA update has worked on the board and the hardware checklist has passed; after that the ESP32 is updated over WiFi (the Mega stays USB-only).

## 38. The ESP32 must run on tank power alone (REQUIREMENT, defect found 2026-10-13)
- Found on the bench: with the USB cable removed (it broke), the ESP32 shows its red LED and a **dim green LED** but never joins WiFi and never opens the `conqueror-bridge` fallback AP — it does not get through start-up. With USB power it runs fine. The old ELEGOO firmware ran on tank power with the same camera settings (`docs/legacy/esp32s3-old-firmware.md`), so this is our defect.
- Likely cause: brown-out resets — the 3.3 V supply sags when WiFi and the camera start; our bridge also keeps the radio fully on (`WiFi.setSleep(false)`), unlike the old firmware.
- Fix build (needs a USB-C data cable once): (1) boot diagnostics — boot counter and last reset reasons kept in NVS, shown in the boot log and `/info`; (2) staged start — camera only after WiFi is up (or after 10 s); (3) WiFi TX power capped at 15 dBm. If brown-outs remain: re-enable modem sleep and measure the drive latency.
- Side note from the old firmware: it set `vflip` and `hmirror` on the sensor — ours does not yet (picture may be upside down / mirrored); check on the page.

- **Camera image inverted (owner, 2026-10-15):** upside down and mirrored. Fix: OV3660 → vflip + hmirror at camera start, as ELEGOO did (ESP32 LLD decision note). Updated over WiFi (OTA).
- **Camera, correction (2026-10-15):** vflip + hmirror left the image mirrored → **vflip only** (the raw image was only flipped vertically).
- **Cockpit-lite (owner, 2026-10-15):** the ESP32 phone page follows the phone Cockpit design (hub-ux Screen 7b) within what the bridge can do; bridge adds sound / cam_lock / caps / yaw_rate / :81/capture (bridge LLD R3); Plan F written for approval. No new mock-up (owner).
## 39. IR driving and motor power fixes (DECIDED 2026-10-13, owner)
- **IR style stays hold-to-drive** (option A): the tank moves only while a key is held. The release window grows from 200 ms to **350 ms** (NEC repeats come every ~108 ms; one missed repeat already exceeded 200 ms and stopped the tank while the key was still held). A repeat after a short dropout resumes driving. Cruise/tap-to-go is not used (maybe later, adults only, never in child play).
- **Motor voltage cap removed** (owner): `motor_v_max` default 12000 mV (above any 2S pack) — the motors get the full battery like the old ELEGOO firmware. The setting stays for anyone who wants a cap.
- **Deadband defaults from the old firmware and the owner's tests** (old: below 80 off, lowest real PWM 110 — `docs/legacy/uno-old-protocol.md`; owner measured 80–110): `deadband_start` **110**, `deadband_keep` **90** (all four). Settings, so they can be tuned on the floor without reflashing.
- **Bug fixed — reverse heading hold spun the tank:** the mixer's car-style reverse flip (`reverse_steer` 0) also inverted the gyro heading-hold correction, turning it into positive feedback. Only the driver's steering is flipped now; the correction never is. `carSteer()` flips the teleop steering before heading hold; the mixer never flips. Side effect: DRIVE_RATE and primitives (MOVE backwards) are now always physical turn rates in reverse too (they were flipped before — the same bug).
- A tank that already saved settings keeps its old values: set the new values with SETTING + SETTINGS_SAVE once (defaults only apply to fresh boards).

## 40. Product idea: own base board + off-the-shelf camera head — requirements (IN DISCUSSION 2026-10-14)
Owner's goal: a cheaper, better local (India) replacement for the Uno/Mega + shield in kits like the ELEGOO Conqueror. Agreed so far:
- **Two boards.** **Head:** an existing ESP32-S3 camera board (WiFi, camera, phone page) on the pan-tilt gimbal, linked to the base over UART — any ESP32 pin can be the UART, so a board only needs 2 free GPIOs + GND + 5 V input exposed (candidates: Seeed XIAO ESP32S3 Sense with U.FL antenna, Freenove ESP32-S3 CAM; the AI-Thinker ESP32-CAM is not recommended). **Base:** one board replacing Uno/Mega + shield (MCU, motor drivers, sensor connectors, power).
- **Form factor:** Uno size (68.6 x 53.3 mm) and the Uno mounting holes only — the base does **not** need to accept Arduino shields.
- **Servos:** 2 servo outputs on the base **and** on the head (clean wiring: the camera board sits on the gimbal). A setting picks the servo host (`base` or `head`) — never both at once; camera behaviour and the protocol stay the same. Servo power should not come through the ESP32's supply (bursts of 0.5-1 A cause brown-outs): recommended 6-wire harness (VCC, GND, TX, RX + separate servo 5 V/GND) or at least a large capacitor at the head's servo pins — to be decided.
- Base must cover what the Mega does today: 2 motor channels with A/B encoder inputs, IMU (I2C), ultrasonic, IR receiver, WS2812, buzzer, battery sense, mode button, UART + 5 V to the head, USB-C programming, 2 servo outputs.
- Open questions: base MCU (CH32V003 and STM32F030K6 are too small for the current body firmware — RP2040 or STM32G0/CH32V203 class suggested), charging on board (TP4056/MCP73831 are single-cell, the pack is 2S), 2 or 4 motor channels, harness (4 or 6 wires), certification for sale in India (BIS toys/Li-ion, WPC, EPR).
- **Decided (owner, 2026-10-14):**
  - **6-wire harness** to the head: VCC 5 V + GND (ESP32 logic), TX, RX, servo 5 V + servo GND straight from the base regulator (servo bursts never reach the ESP32 supply). Connector e.g. 6-pin JST-PH/XH.
  - **Base MCU: RP2040** (the smaller chips cannot hold the body firmware). PIO for the 2 quadrature encoders, WS2812 and IR; needs external QSPI flash (e.g. W25Q16) + 12 MHz crystal; 3.3 V I/O → level shifting for the ultrasonic echo and the WS2812 data line (e.g. 74AHCT1G125). RP2350 noted as a same-class alternative.
  - **Charging on the board through the same USB-C** that programs the RP2040; Li-ion 2S. 5 V USB → 2S needs a boost charger (IP2326/CS5090E class, or TI BQ25887 with cell balancing); USB-C PD input (IP2368 class) would be faster. Needs: cell balancing (in the charger or a 2S protection board), pack protection, NTC temperature sensing, fuse.
  - **Fixed 2S Li-ion pack** with its own protection (not loose 18650 cells), **5 V USB-C boost charger** (works with any phone charger, ~3 h for 2500 mAh), **2 motor channels**.
- **"No voltage thinking" for users** is a board-design rule, not only an MCU choice: every connector is 5 V-safe (5 V power on each, 5 V-tolerant inputs, outputs that 5 V parts accept; the WS2812 data line gets a 74AHCT1G125 buffer).
- **MCU under discussion:** RP2040 (decided earlier) vs **RP2350A** (recommended: Cortex-M33 with FPU for the IMU/PID float maths, 520 KB RAM, 3 PIO blocks, 5 V-tolerant GPIO inputs; ~INR 20-30 more; use A4 stepping - erratum E9 on internal pull-downs) vs Renesas RA4M1 (true 5 V, FPU, official Arduino core, but ~3x the price, no PIO, 32 KB RAM).
- **Decided (owner, 2026-10-14): MCU = RP2350A** (A4 stepping).
- **Charging and cables (owner, 2026-10-14, supersedes the on-board charger above): USB-C everywhere, one cable type.** Today a user needs three cables (mini-USB battery charger, USB-B Uno/Mega, USB-C camera). New: the **2S Li-ion pack has its own USB-C charging port** and protection inside the pack; the **base board has no charger** (USB-C for programming only); the **camera board** keeps its USB-C (rarely needed - it updates over WiFi). Any phone charger charges the pack. Battery connector on the base: a common one (e.g. JST-XH 2-pin) because packs come from different suppliers. If USB is connected while the base is powered from the battery, the firmware blocks the motors.
- **Motor channels (owner): 2 channels standard + an unfitted footprint for a second driver** (4-channel mecanum variant from the same PCB).

### 40.1 Base board - requirement summary (2026-10-14)
| Group | Requirement |
|---|---|
| Size | Uno outline 68.6 x 53.3 mm, Uno mounting holes; not shield-compatible |
| MCU | RP2354B (RP2350B + 2 MB flash inside), USB-C (programming) |
| Motors | 4 channels (2x TB6612), MOTOR C/D ⇄ SERVO 3-6 switch |
| Encoders | 4 connectors (one per motor), A/B each |
| Servos | 2 dedicated + 4 shared with motors C/D = 6; dedicated servo buck, jumpers 5 V / 6 V / BATT; >6 via PCA9685 on Qwiic |
| Sensors | Ultrasonic (HC-SR04), IR receiver, gyro breakout socket (GY-521), battery voltage sense |
| Optional sensors | Compass breakout socket (GY-271) at the board edge; Qwiic port for any other I2C sensor (ToF, newer IMUs, remote compass) |
| Output | Passive buzzer, 1 RGB LED (WS2812, buffered data line) |
| Buttons | No extra user buttons (owner). RESET, MODE (5 s WiFi reset, 15 s admin reset) and BOOT (recovery only, recessed pinhole) - all right-angle, side-pressed, on the board edge |
| Status LEDs | GPIO status LEDs (owner, 2026-10-14 - idea from the Cytron Maker Pi RP2040: shows pin activity, helps learning and debugging) |
| Head link | 4-wire harness: 5 V, GND, TX, RX |
| RC input | One small connector (5 V, GND, 2 signal pins, 5 V-tolerant): hobby 2.4 GHz receivers (PPM/SBUS) or a toy 27 MHz decoder's on/off outputs (owner, 2026-10-14: no built-in 27 MHz receiver; Bluetooth gamepad via the ESP32 is a possible later firmware feature) |
| Power | 2S Li-ion pack (USB-C charging in the pack) or 7-12 V adapter (barrel jack); main switch, reverse-polarity protection, TVS, fuse; 5 V logic buck, servo buck, 3.3 V LDO |
| 5 V-safe | Every connector 5 V-safe for the user (5 V power, 5 V-tolerant inputs, WS2812 buffer) |
| Head | Off-the-shelf ESP32-S3 camera board on the gimbal (UART + servo pins, WiFi OTA) |

- **Compared with the Cytron Maker Pi RP2040** (2026-10-14): a general education board - 1S/3.6-6 V motors (cannot run a 2S pack), no encoders/IMU/IR/camera link, not Uno-sized. Borrowed: GPIO status LEDs. **No Python on the board** (owner): Tank Logo is the beginner language. **Goal (owner, 2026-10-14): a good general-purpose robot board** - ELEGOO kits are one reference, not a compatibility target. **Connectors (owner): JST-XH 2.54 mm for the robot connectors, no Grove** (Grove's bigger footprint brings no real advantage; XH is compact, latching, cheap, easy to crimp and widely sold). **I2C (owner, 2026-10-14): a Qwiic port for expansion + sockets for a gyro breakout and a compass breakout.** Sockets fixed to the common modules - gyro GY-521 (MPU6050, 8 pins: VCC GND SCL SDA XDA XCL AD0 INT), compass GY-271 (QMC5883L/HMC5883L, 5 pins: VCC GND SCL SDA DRDY); any other I2C sensor (newer IMUs, ToF) on Qwiic. Compass socket at the board edge, far from the motor connectors (motor magnets/current disturb it); for a reliable heading use a Qwiic compass on a short cable mounted high (e.g. the camera mast). Addresses do not clash: MPU6050 0x68, QMC5883L 0x0D / HMC5883L 0x1E, VL53L0X 0x29.
- **Enclosure rule (owner, 2026-10-14):** anything the user must reach or see sits on a board edge, facing out - the top is covered once the board is in a robot or box. Buttons are right-angle side-press switches; proposed "service edge" with USB-C, power switch, RESET and MODE (one cut-out in an enclosure). Proposed: IR receiver at the front edge plus a connector for an off-board receiver; RGB LED at an edge or on a connector (headlight); status LEDs along an edge or side-view so they show through a slot - settle in the layout stage.
- **Market research (2026-10-14):** `docs/research/2026-10-14-base-board-market-india.md` - verdict: unlikely as a mass-market cheap Uno+shield replacement (clone stacks ~INR 500); plausible as a feature-rich robotics controller for hobbyists/colleges and white-label for STEM/ATL companies (estimate: hundreds to low thousands of units a year). Suggested prices (estimates): board INR 1,999-2,499, board + camera head INR 2,999-3,499, tank kit INR 4,999-6,499. Launch as a 14+ electronics board without cells to defer BIS toys/Li-ion work (to confirm with a consultant).
- **Market (owner, 2026-10-14): worldwide, not only India.** Pitch: ELEGOO/DFRobot-class tracked mechanics are good, their electronics weak (Devastator chassis alone ~US$85; Conqueror kit US$91-130) - same class of mechanics + our electronics (closed loop, IMU, camera head, phone driving, Tank Logo) at a lower price. Certification then also CE (RED), FCC, UKCA, RoHS, EN 71 if sold for children.
- **Tracks (owner wants the ELEGOO Conqueror / DFRobot Devastator style:** plastic track shoes joined by pins, toothed sprocket, sprung road wheels; Devastator: 43 mm drive wheel, ~225 x 220 x 108 mm, 780 g). No public supplier found. Plan: image search on 1688/Alibaba, a sourcing agent with photos + measurements (shoe width and pitch, sprocket teeth, road-wheel diameter), DFRobot B2B, ELEGOO support for samples; at volume, own injection-moulded track shoe.
- Still open: certification for sale in India (BIS toys/Li-ion, WPC, EPR) - research task; optional wired ESP32 update through the base (RP2350 USB-to-UART bridge, ESP32-S3 software-forced download mode) - nice-to-have, OTA is the normal path.
- **Superseded (owner, 2026-10-14): no servo pins on the camera head and no 6-wire harness** - little use, more complication. Servos (pan/tilt) only on the base; head link is a **4-wire harness** (5 V, GND, TX, RX). The servo-host setting is dropped. The entries above about head servos / 6-wire harness are kept as history.
- **Outputs and power input (owner, 2026-10-14):** **both motor drivers fitted on every board**; a 2-pole **MOTOR C/D ⇄ SERVO 3-6 switch** (pole 1 disables driver 2 in hardware, pole 2 tells the firmware on GPIO29) → 4 motors + 2 servos, or 2 motors + 6 servos (car/tank, mecanum, arm); more than 6 servos via a PCA9685 on Qwiic. **Dedicated servo buck** (~5 A) with jumpers **5 V / 6 V / BATT** (BATT = HV servos on a 2S pack only). **Barrel jack** for a 7-12 V adapter (switched jack disconnects the battery when plugged) - input range 6-12 V, TVS, 25 V capacitors. Supersedes "2 channels + unfitted second driver".
- **Parked (owner, 2026-10-14):** the base board stays at spec 06 + LLD for now; the schematic (KiCad 10, starting from the Raspberry Pi minimal design) comes later. Back to the tank.
- **MCU changed to RP2354B (owner, 2026-10-14):** RP2350B package (QFN-80, 48 GPIO, ADC on GPIO 40-47) with 2 MB flash inside; only US$0.10 more than the A package; LCSC C39843328 in stock (~3,240, ~US$1.35 at volume, checked 2026-10-14; India: Hubtronics ~INR 130, stock varies). Gives encoders on all 4 motors and an expansion header (6 GPIO + 4 ADC). Supersedes RP2350A/RP2354A below.
- **LLD drafted (2026-10-14):** `docs/lld/base-board-lld.md` - RP2354A (A4, 2 MB internal flash; fallback RP2350A0A4 + W25Q16JV), MCU core copied from the Raspberry Pi reference design, final pin map (5 V signals only on GPIO 0-25 with 1 kOhm series; ADC pins 26-29 not 5 V-tolerant), P-FET reverse protection doubling as the main switch, TPS563201-class 5 V 3 A buck with a separate servo trace, diode-OR USB/5 V into the 3.3 V LDO, TB6612FNG IN/IN drive, SN74AHCT2G125 for WS2812 + ultrasonic trig, SN74LVC244 status LEDs, 4-layer layout rules, BOM estimate ~US$9-13. Part numbers are MPNs; LCSC numbers checked when the schematic is drawn. KiCad not installed yet (owner to approve install).
- **Spec written (2026-10-14):** `docs/superpowers/specs/2026-10-14-06-base-board-design.md` (draft for review) - next: LLD (exact parts, final pin map, layout rules), then a plan. The current tank development (Mega + shield + ESP32 bridge) stays unchanged.

## 41. IR turning: open bug and plan (PARKED 2026-10-14 until the ESP32 USB-C is repaired)
- **Bug (owner, floor):** a single tap of the IR left/right key turns the tank for several seconds, in steps. Expected: at most ~0.35 s (the release window), then a ~0.25 s ramp-down. Reading the code (IR release → `stopTeleop()`, heading controller resets at v = w = 0) does not explain it — must be measured.
- **Plan:** (1) recording with the Mega on USB, tank on the floor: one tap of ◀, then ◀ held 2 s; log PWM, yaw rate, flags and events every 50 ms → find what keeps the motors on; (2) fix with a host test; (3) proposed: **tap = nudge** — no NEC repeat within ~130 ms → a short ~0.15 s move, repeats → continuous hold (owner to confirm); (4) then tune the turn-rate gains (start kp 0.3, ki 0.2, kd 0) to remove the stepping.

## 42. Own tank chassis: acrylic plates + sourced running gear (PLAN, owner 2026-10-14)
- **Chassis:** replace ELEGOO's folded aluminium plates with **laser-cut acrylic**, flat plates joined by brackets (cheaper). Guidance: 3 mm acrylic for top/cover plates, 5 mm for side plates; holes ≥ 2x their diameter from edges; metal bushings or shoulder screws at suspension pivots and sprocket axles; metal or printed L-brackets + brass standoffs. Option: side plates in FR4 (JLCPCB "PCB" plate) or 1.5-2 mm aluminium, acrylic only for the deck (hybrid).
- **Source from China (running gear only, per tank, from the kit photo):** 2 pinned link track belts with tread, 2 drive sprockets (TT shaft), 8 road wheels, ~8 suspension swing arms, ~6 tension springs, wheel caps, shoulder screws/axles, 2 TT gear motors (encoder TT motors preferred). Supplier research: `docs/research/2026-10-14-track-suppliers-china.md` (no exact Conqueror-style set found; closest: Sinoning parts; RFQ text in EN/ZH inside). Before asking for quotes: measure the owner's tank (shoe width and pitch, sprocket teeth and diameter, road wheel diameter, axle spacing, motor shaft).
- **Recordings 2026-10-14 (Mega on USB, floor, IR):** every single tap (forward, reverse, spin left/right) drove **0.45-0.55 s** and stopped — the multi-second turn did not reproduce. Owner: a single signal should not drive for half a second. Cause: the 350 ms hold window (needed to survive lost repeats while a key is held) also applied to taps.
- **Decided (owner, 2026-10-14): tap = nudge.** NEC repeats arrive ~108 ms apart (the first decoded ~50 ms after the code). Drive keys: if **no repeat follows the code within 150 ms**, it was a tap → stop after a **0.15 s nudge** (at the current IR speed; a spin of roughly 10-15°). Once a repeat arrives it is a hold → continuous, released 350 ms after the last repeat (unchanged). Camera jog and `#`/`*` keys keep their current behaviour.
- **How ELEGOO's own Conqueror code does it** (`ELEGOO-Conqueror-Robot-Tank-Kit/ConquerorCar_Driver_20210104`, `ApplicationFunctionSet_IRrecv` + `DeviceDriverSet_IRrecv_Get`): every decoded IR signal, **including NEC repeats**, refreshes a timestamp; a direction key keeps the last direction until **300 ms pass with no IR signal**, then stops. **No tap/hold distinction** — a tap drives ~0.3 s. **Left/Right are open-loop spins** (one track forward, the other back, at the IR speed; **no gyro**); Forward/Backward use a gyro heading-hold loop. Default IR speed **250 PWM** (near full); speed keys step **±5 PWM** (50-255), so one press is barely noticeable.
- **Decided (owner, 2026-10-14): IR is "plain fun".** IR left/right = **open-loop spin** (one track forward, one back, at the IR speed — no gyro rate loop, like ELEGOO); IR forward/back keep gyro heading hold. **Default IR speed 80 %**, keys 6/4 step **10 %** (range 20-100 %). The gyro turn-rate tuning (option B) is done later for phone and AI turns; the AI never drives through IR.

- **Decided (owner, 2026-10-14): the gyro is only for driving straight.** "Gyro should be used only for forward or backward so tank stay straight for PID control." So:
  - **Hand driving (IR, phone, bench):** `HeadingController::teleop` holds the heading with the gyro only while there is **no steering input** (w = 0). Any steering (|w| ≥ 1 %) is passed through **open-loop** (no rate loop), and the held heading is reset. After steering stops, the controller outputs no correction while the tank is still turning faster than the capture rate (no "rate braking" back toward zero), then captures the new heading and holds it.
  - **TURN by angle (Tank Logo / AI)** — later step: open-loop power; the gyro only **measures** the angle turned and the turn slows down near the target.
  - **DRIVE_RATE** (closed-loop turn rate) is kept for the AI and tuned later (option B).
  - Host tests: `test_teleop_steering_is_open_loop`, `test_teleop_no_rate_braking_after_steering`; IR tests updated for the 80 % default.
- **Floor test 2026-10-14 (firmware `94b82a5`, IR, USB attached):** one held ▲ run of 7.1 s, about **3 m (118 in, owner)**, at 80 %. The heading stayed within **−4.3…0°** and ended at **−2.4°**; the owner saw it drift and correct, fairly straight. To hold the heading the gyro gave the right track a steady **~12 % more** than the left (command about 73 / 85 %, PWM about 210 / 232): the tank pulls to one side by itself (track drag, motor difference or the USB cable). A fixed left/right motor trim could take this load off the gyro later — not needed now. Taps (earlier recording): 0.14-0.26 s, about 7° each; held spins had no braking back after release. Encoder counts read 0 with `encoders_enabled` off. The battery reported **BATT_LOW at 7.14 V** during the run.
- **Branch review fix (2026-10-14):** after steering ends, the controller waits for the rotation to fall below 5 °/s before it captures the heading. A track that pulls the tank round (the floor test needed ~12 % difference to hold straight, which is roughly 15-20 °/s uncorrected) could keep the rate above 5 °/s and **keep heading hold off for good** — mainly after a phone curve while still driving. Fix: wait at most **0.3 s** (`HeadingController::kSettleS`), then capture anyway (`test_teleop_captures_after_settle_time_despite_pull`). The child-play / envelope speed and acceleration caps are applied after the mixer on track %, so open-loop steering still respects them; `turn_rate_max` no longer caps hand turns (only primitives and DRIVE_RATE).
- **How ELEGOO's code uses the gyro** (`ApplicationFunctionSet_ConquerorCarLinearMotionControl`, `MPU6050_getdata`): only the **Z gyro** (±250 °/s), bias averaged from 100 samples at boot, integrated to a yaw angle with a small dead zone. **Only Forward/Backward** use it: the yaw is stored when the direction changes (and again whenever the tank is lifted), then each track gets `speed ± Kp × (yaw − stored yaw)`, clamped to 10…upper limit. It is **P-only**: Kp = 10 PWM/° with upper limit 255 for the remote/joystick, Kp = 2 with limit 180 for obstacle-avoid, follow and app commands. No rate loop, no I or D term (so a steady pull leaves a small steady angle error, about 1.5° for a 30-PWM pull at Kp 10), no encoders. Left/Right and the diagonal moves (one track at half speed) are open-loop. Line tracking does not use it. Our controller does the same job as a cascade: heading PID → turn-rate target → rate PID, which removes the steady error and damps the wobble; encoders (per-track speed loops) are the next improvement.
- **Gain comparison with ELEGOO (2026-10-14).** Converted to the same unit, PWM per track per degree of heading error (PWM here = 90 + % × 1.65 while moving, deadband keep 90):

  | | ELEGOO (IR / joystick) | ELEGOO (auto modes) | Ours (defaults) |
  |---|---|---|---|
  | Loop | P on heading only | P only | heading PID (Kp 3.0 °/s per °, Kd 0.1) → turn-rate PID (Kp 1.2, Ki 0.4, Kd 0.02 %/(°/s)) + feed-forward |
  | P: PWM per track per ° | **±10** | ±2 | **±4.5 at 80 % speed**, ±8.7 when slow (the mixer's turn authority falls to 52 % at 80 % speed and also scales the gyro's correction) |
  | Damping (per °/s of rotation) | none | none | ≈ ±1.0 PWM |
  | Integral (removes steady error) | none | none | ≈ ±1.0 PWM per °·s (slow) |
  | Steady error for the 12 % pull seen on the floor | ≈ 1.0° | ≈ 5° | ≈ 2.2° from P alone (2.4° measured), shrinking slowly through the integral |

  So ELEGOO's remote mode is about 2× stiffer than ours at 80 % speed, with no damping. Ours is softer but damped, with an integral. The ~2-4° wobble seen on the floor fits the softer P. Tuning options (not decided): raise `pid_heading_kp` (3.0 → ~5), add a little `pid_heading_ki` (~0.5), and/or stop the mixer's turn authority from scaling the gyro's own correction (only the driver's steering should be scaled).
- **Decided (owner, 2026-10-14): stiffer heading hold, ELEGOO's ±10 PWM/° as the target** (branch `heading-stiffness`). ELEGOO's remote gain was tuned on this tank, so it shows how hard the hold can push without going unstable; we keep our full gyro (no 4 °/s dead zone), damping and integral. Their gyro drops any sample below 0.05° (read every ~12 ms), so rotation below about **4 °/s is never corrected** — the "1°" estimate above is optimistic; slow curving goes unseen.
  1. **Code:** `mix(v, w_steer, w_ctrl, …)` — the turn authority (less turning at speed, `turn_rate_full_speed`) now reduces only the **driver's open-loop steering**. Closed-loop outputs (heading hold, DRIVE_RATE's rate loop, MOVE/TURN primitives) go in unscaled. Heading hold at 80 % speed: ±4.5 → **±8.7 PWM per track per °**. Test `test_mixer_gyro_correction_not_scaled_by_authority`.
  2. **Setting only:** `pid_heading_kp` 3.0 → **3.5** on the owner's Mega (saved; the default in `settings.yaml` stays 3.0 until the floor test). Gives about **±10 PWM/°**, like ELEGOO.
  3. **Floor test** next: the same ~3 m held ▲ run, recorded, compared with the 2.4° / wobble of the earlier run. If it shakes, raise `pid_heading_kd`.
- **Floor test 2026-10-14, stiffer hold (firmware `f4f98f8`, `pid_heading_kp` 3.5, IR ▲ held, USB attached):** 6.9 s run at 80 %. Heading range **−0.7…+0.6°**, end **−0.6°** (before: −4.3…0°, end −2.4°). Turn-rate wobble rms **2.7 °/s**, max 8 °/s (before: 4.3 rms, max 16). The left/right command difference swung −16…+23 % around an average of +5.7 %. No BATT_LOW (battery charged). Better than ELEGOO's estimated ~1° and with no slow unseen curve.
- **Left drift, cause found (2026-10-14).** Owner, cable-free tape run with the stiffer hold: smooth, but **~5 cm left over 3 m (118 in)**. The gyro read **−0.20 °/s at rest** in every recording (telemetry `yaw_rate` is bias-corrected gz, not clamped). While moving the yaw integrator counts it, so heading hold really turns the tank left at ~0.2 °/s: ~1.4° over a 7 s run ≈ 4 cm sideways over 3 m — matches. The owner's Mega had **never been bias-calibrated** (`gyro_bias_x/y/z`, `level_pitch/roll` all 0). Ran `uno_smoke bias` (3 s still sample, saved): gyro_bias_x −86, y −57, **z −17 raw** (65.5 LSB per °/s), level_pitch 276 (2.76°), level_roll 26. Afterwards the rate at rest reads **0.0 °/s**. ELEGOO measures the gyro zero at every power-on; ours used a stored value. **Proposed permanent fix (not decided yet):** re-estimate the gyro zero automatically whenever the tank is stationary, so temperature drift is followed without a calibration step.
- **After bias calibration (owner tape runs, no cable, 2026-10-14):** left drift over ~3 m down from **~10 cm or more** (owner's revised estimate of the earlier runs) to **~4 cm** (≈ 0.75° path angle, about 1.3 % of the distance). Remaining causes, in order of likelihood: lining up at the start (1° of aim ≈ 5 cm over 3 m), sideways track slip (the gyro cannot see it), residual gyro zero (≤ 0.06 °/s ≈ 1 cm).
- **Decided (owner, 2026-10-14):** `pid_heading_kp` default **3.5** (was 3.0) in `protocol/defs/settings.yaml`; `heading-stiffness` merged into main. Next: automatic gyro zero (design first, Mega LLD).
- **Automatic gyro zero — design proposed (2026-10-14):** Mega LLD §11.8 (branch `gyro-auto-zero`). When the tank has stood still 1 s, measure the gyro over 2 s windows; two calm windows that agree within 0.3 °/s set the new zero (RAM only, starts from the stored calibration). Waiting for owner approval before code.
- **Automatic gyro zero built and bench-checked (2026-10-14, firmware `7533705`, branch `gyro-auto-zero`):** 7 host tests (179/179 total). On the owner's Mega, standing still, the stored `gyro_bias_z` was set to 0 (not saved): the rest reading went to **−0.22 °/s**, and **~5 s later read 0.00 °/s** (1 s settle + two 2 s windows) and stayed there. After a reset the saved calibration (−17) is back. Next: owner floor tape run.
- **ESP32 back (2026-10-14):** USB-C socket repaired. On USB it ran the old `985bb2b`, joined home WiFi (192.168.31.167, −45 dBm), camera capturing. Flashed the tank-power fix build **`bb7a619`** (branch `plan-c-exec`) over USB: app at 0x10000, `boot_app0.bin` at 0xE000 (resets otadata, the board had last booted app1 after the OTA test), source image at 0x610000 (no `secrets.h` inside). `/info` after boot: fw `bb7a619`, `matches_fw` true, boot diagnostics working (count 1, reason `usb`). Next: the tank-power test (S1 to ESP32, USB unplugged) and the rest of the Plan C hardware checklist.
- **ESP32 on tank power — brownout confirmed (2026-10-14, fw `bb7a619`).** Tank on, ESP32 on the shield, USB unplugged: only the red LED, not on WiFi. With USB then plugged into the Linux machine it started at once (WiFi up, **Mega link synced at 250000 baud**, Mega commit `75337057`, 0 CRC errors). Boot history in `/info`: `usb` (the flash) → **`power_on`** (tank power: our code started) → **`brownout`** (the following start was a brownout reset). So on tank power the ESP32 starts, then the supply dips below the brownout threshold during start-up (WiFi and/or camera current), and it cannot come back until USB adds power. Hardware rework is ruled out (§30), so the fix has to cut start-up current in firmware, or the cause is the shield's 5 V supply.
- **ELEGOO firmware on tank power, and the power cause (2026-10-14).** Option A: flashed the board's original image back (from `~/tank-dump`, never printed or copied). On USB it joined home WiFi and talked to the Mega; on tank power alone it **also did not come online**. With the ESP32 attached, the tank's WS2812 went **solid red** (critical self-test lock: IMU or battery check) and driving stopped; without the ESP32 it breathes amber (no ESP32) and IR works. Owner: with **USB plugged into the Mega** (extra 5 V) everything works. Conclusion: the tank's own supply (battery / shield 5 V) cannot carry the ESP32-S3 board; not our firmware. **Open item:** fix the tank power (battery health, shield 5 V regulator) — workaround for now: Mega on USB.
- **Our bridge restored and OTA verified (2026-10-14).** Full USB flash of `bb7a619` (bootloader 0x0, partitions 0x8000, otadata 0xE000, app 0x10000, source 0x610000) after erasing NVS 0x9000-0xDFFF (ELEGOO's saved data). Then `scripts/ota.sh` over WiFi only (app + source archive, password from `secrets.h`, never printed, log checked and deleted): both uploads OK; `/info` shows the new build time, boot history `usb → software → software`, `matches_fw` true. From now on the ESP32 is updated over WiFi; USB only for recovery.
- **Shield power path (from ELEGOO's `ConquerorCar-Shield-V1.0.pdf`, 2026-10-14):** the shield has **no 5 V regulator of its own**. Battery → POWER_IN → diode D1 (SS34, ~0.4 V drop) → `Vin` → Arduino `Vin` pin and the motor driver. **Every 5 V load** — ESP32 camera board (header P8), both servos, ultrasonic, IR, MPU6050, WS2812, buzzer — runs from the **Arduino board's own 5 V linear regulator** (a 1 A SOT-223 type on Uno/Mega boards; clones often use AMS1117). So swapping Uno → Mega swapped the regulator that feeds the ESP32. The Mega itself also draws a little more (~30-50 mA more than an Uno). A linear regulator also needs ~1.1-1.3 V headroom: battery − 0.4 V (diode) must stay above ~6.4 V under load, so a low pack (7.14 V seen earlier, sagging further under load) can drop the 5 V rail. Owner reports the ESP32 worked on the Uno. Test order: (1) fully charged pack; (2) multimeter on 5 V with/without the ESP32; (3) then decide (regulator vs. battery).
- **Mega board is the power problem — A/B test (2026-10-14).** Same shield, same ESP32-S3 (fw `bb7a619`), battery only, no USB anywhere:
  - **Mega:** ESP32 never comes online; its boot history shows brownout after brownout. With USB on the Mega only (battery off) it took 7 brownouts before one start survived.
  - **Uno (the kit's original):** ESP32 started **first time** (`power_on`, no brownout), still up 52 s later.
  - The ESP32's own USB-C always starts it first time.
  So the **Mega board's 5 V route** (regulator on battery, USB fuse/switch on USB, plus the Mega's own draw) cannot carry the ESP32-S3's start-up surge; the Uno's can. Options to decide: a Mega board with a stronger 5 V route; power the ESP32 from its own USB-C (power bank, no rework); soften the ESP32 start-up in firmware (WiFi start delay, 160 MHz CPU, camera on demand); long term the base board's own 5 V supply.

## 43. Back to the ELEGOO Uno, Lite profile (DECIDED 2026-10-14, owner)
- **Why:** the Mega clone's 5 V route cannot start the ESP32-S3 camera board (A/B test above: Mega = brownout loop on battery, 7 brownouts on USB; ELEGOO Uno = clean start first time). Owner: "go with elegoo uno and lite profile"; the Mega (and the full feature set) waits for our own base board (spec 06).
- **Board:** the ELEGOO Uno R3 that came with the kit (ATmega328P, 32 KB flash, 2 KB RAM, 1 KB EEPROM). The owner's other Uno R3 (FM-radio project) has the same chip; not used.
- **Firmware:** one codebase, two profiles as planned in §29: **Lite** (Uno) and **Full** (Mega, kept building and tested). The Lite feature list, sizes and HELLO `caps` are designed next (Uno LLD section) and approved before any code.
- Full build today: ~61 KB code, 2.4 KB RAM; Uno budget (size gate): 30 KB flash, 1750 B static RAM.
- **Uno firmware approach (owner, 2026-10-14): option B** — a new, small Uno app in the same project, reusing only small proven pieces, whole-number maths, same protocol to the ESP32; the full firmware stays (tag `full-firmware-2026-10-14`, Mega env keeps building). Spec 02 Part D (proposed) lists the features; owner to approve before the Uno Lite LLD.
- **Spec 02 Part D approved (owner, 2026-10-14), incl. one beep, small settings set, no TURN.** Uno Lite LLD written: `docs/lld/uno-lite-lld.md` (PROPOSED) — reuse the integer safety/protocol/IR code as-is, new integer classes for gyro zero, yaw, heading hold, mixing, tilt/lift, range, encoders, settings; HELLO caps bits (protocol change); budget ≈ 24 KB / 1.24 KB estimated against 28 KB / 1.5 KB; extras by space: smooth camera first, then encoder balance.
- **Uno Lite LLD approved (owner, 2026-10-14); Plan E written** (`docs/superpowers/plans/2026-10-14-plan-e-uno-lite.md`, 16 tasks: build split + skeleton measurement with a stop rule, 9 integer domain classes with host tests, HELLO CapBit protocol change, Lite app routes/sensors/control/UI, extras by space, hardware bring-up). Plan rulings: gyro zero Z only; motor trim deferred (no protocol setting; gyro hold absorbs the pull); heading gains reuse ids 58/55; lift thresholds copied from the full LiftDetector; host tests grouped in five suites.
- **LED states back to the spec (owner, 2026-10-14):** "no ESP32" amber pulse and "battery low" orange pulse were too alike — both had drifted from spec 02. Now: no ESP32 link = **blue breathing**; battery low = **short amber flash (150 ms) every 2 s** over the normal colour (pattern differs, not just colour). Mega LLD §11.9.
- **Uno Lite follow-ups (owner, 2026-10-15):** (1) Uno IMU on a register-level **hardware TWI** driver instead of software I2C (A4/A5 are the Uno's TWI pins; no Wire buffers) — done, Uno LLD §11; (2) coding-standard tidy-up (functions ≤ 40 lines, tilt table in PROGMEM, VARIANT POINT) — done; Uno Lite now 24,462 B flash / 1,403 B RAM; (3) alarm/status sounds + phone SOUND/TONE/AUDIO_MODE/LED — **proposed** in spec 02 §D4 / Uno Lite LLD §12, waiting for approval.
- **Uno Lite sounds/LED decided (owner, 2026-10-15): option A** — reuse the full firmware's `Annunciator` + `SoundSequencer` + melody table (spec 02 §A9), not a new mapping; IR sounds as the full input task; **owner addition: a click on every new IR key press**; phone SOUND/TONE/AUDIO_MODE/LED if RAM allows (≤ 1,500 B). Spec 02 §D4, Uno Lite LLD §12.
- **Uno Lite second review → owner decisions (2026-10-15):** fix mute/quiet reporting, boot-button feedback, stack high-water `free_ram`, `err_i2c`, camera return cancel; add stall detection (shared `EncoderHealth`, encoders single-channel on A1/A2 — speed only, direction from the motor command), 500 ms joystick timeout, servo idle detach after 2 s. Spec 02 §D5, Uno Lite LLD §13.
- **Owner, 2026-10-15:** camera wake-up bug fix (IR jog 1/3/2/8 did nothing after the 2 s servo detach); **IR keys: speed on 1/3, camera pan on 4/6** (both firmwares); **USB power shown as the normal colour + white flash every 2 s** (USB = < 5 V only while no battery seen since boot, so a sagging pack still triggers battery critical); Uno flash budget raised to **30 KB**. Spec 02 §A8, §D6; Uno Lite LLD §14.
- **Field bug (owner, 2026-10-15): periodic error tone + red LED on USB.** Moving a servo on USB made the back-fed battery reading jump to 5.07 V, which latched "battery seen" (threshold 5.0 V); every later reading < 5 V was then battery critical (tone every 30 s) until a restart. The earlier "chirp every few seconds" on the old build was the same tone (old rule: USB 4.7 V = critical). Fix: USB < 5.5 V, pack seen ≥ 6.0 V (spec 02 §D6.3).
- **Owner, 2026-10-15 (Uno Lite on the tank):** camera jog (4/6, 2/8) works; camera picture upright and correct (vflip only); self-test battery lower limit stays 5.0 V (owner: fine as is); 3 m floor run on the Uno later.

## 44. Plan F tank check fixes (DECIDED 2026-10-15, owner)
First tank check of the Cockpit-lite page (tank on the stand): drive, deadman (0.32 s), STOP (ack 22 ms), heading (real rotation), LOCK, SOUNDS (after unmute), MOVES hidden — all good. Found: SNAP and a second video viewer hung while one viewer watched (port 81 served one request at a time), and a sound on a muted tank answered only "Busy". Owner decisions: **B** — each video viewer gets its own task so the server stays free; the page shows the tank's audio state with a **speaker chip** that toggles mute ↔ normal (`audio_mode`, quiet stays IR/hub). Details: bridge LLD R3.1, hub-ux Screen 7b, Plan F Tasks 6–8.
Results after the fixes (2026-10-15, bridge `b4316f7`, tank on the stand): SNAP from the page while it streams → 200, 15.8 KB JPEG; second viewer streams (76 frames in 6 s) alongside the first; third viewer not accepted (socket budget, as designed); 10 viewer open/close cycles → viewer count back to 0, free heap steady (~150 KB). Speaker chip: mute/unmute in 0.3 s (on the ack), sound while muted → "Tank is muted - tap 🔊", sound after unmute plays. Open: range bar with a hand in front of the sensor (owner).

## 45. Camera tilt direction (DECIDED 2026-10-15, owner option A)
The Cockpit-lite camera ring showed the camera looking up while it looked down: stick up and IR 2 moved the tilt servo to a larger angle, which on this tank points the camera **down**. Pan was correct. Fix in the Uno camera layer (Lite and full): "up" = smaller tilt angle; servo-degree commands, limits and telemetry unchanged; the page ring uses up = smaller angle. A `tilt_reverse` setting only if another mount appears. Defaults 30–110 then give 60° up / 20° down — to tune on the tank. Details: Uno Lite LLD §15.
Result (2026-10-15, Uno `83982b1` code, bridge `4bdaa77`): stick up → camera looks up (video shows the ceiling side), ring ↑36° with the dot above centre; pan unchanged (stick left = camera left, owner confirmed). Cockpit-lite checks all pass, including range (owner: "working perfectly").

## 46. Page display filters (DECIDED 2026-10-15, owner)
Range and turn rate jumped on the Cockpit-lite page. Owner chose all filters: range median-of-5 + closer-at-once, battery 10 s average, turn rate 0.3 s average with a 2 °/s dead band, vitals text 4×/s, latency mean of 5; heading unfiltered. Display only — the Uno's safety logic keeps raw values. Details: bridge LLD R3.3.

## 47. Stick steering by angle (DECIDED 2026-10-15, owner)
A 45° stick push spun the tank: the arcade mix ran the inner track backwards from ~35°. Owner: design from the user's expectation — push the stick where you want to go; spin only when fully sideways; IR keeps its fixed-key behaviour. One new rule for everyone (no source branch): on the pure axes it gives exactly the old tracks, so IR is unchanged by construction (pinned by a test). Spin speed is limited by the phone's MAX slider for now; a Uno spin cap only if the floor test needs it; gyro turn-rate control (same turn on every floor) is the next step. Details: spec 02 §A4.1, hub-ux "Drive stick", Uno Lite LLD §16.
Stand result (2026-10-15, Uno `567c54d`): stick 45° half push → tracks 24/68 (both forward), fully sideways → −50/50 spin, straight 50/50, reversing 45° → −24/−68 (both backwards). Open: IR ▲◀▶ feel (owner), floor test (arcs, spin speed at MAX 60 %).

## 48. RC two-hand controls on the phone page (DECIDED 2026-10-15, owner)
Optional mode next to the single stick: left vertical throttle, right horizontal steering (car-like: steering = curve at any speed, zero throttle + steering = spin), camera by dragging the video (game style, stays where left, double-tap = home). Page only — Uno, bridge and IR unchanged. Details: hub-ux "Drive controls — RC two-hand mode", bridge LLD R3.4.
Stand result (2026-10-15, bridge `2503830`, Uno `567c54d`, MAX 60 %, real touch input): throttle 70 % → 36/30 straight; + full steering right → 36/0 (pivot, same curve at any throttle); steering only → half 22/−22, full 60/−60 (spin); release → STOP sent 16 ms after lift, tracks 0 within 0.23 s; drag on the video right+up → pan 57.6°, tilt 81.9° (looks right and up) and stays after lift; double-tap → home 90/90. Note: once, with a second page tab open (3 WebSocket clients + 2 video streams), a test monitor connection stopped receiving telemetry for a few seconds; not seen again with one tab — watch for it in the Plan C multi-client checks.

## 49. Phone page polish (DECIDED 2026-10-15, owner)
Sticks ~40 % larger; battery / range bars full height along the screen edges (sticks moved in); speaker and mode chips left of STOP, mode chip is the only mode switch; gauge values on top of the bars (voltage / cm); icons from Lucide, built into the page (no internet needed). Details: bridge LLD R3.5–R3.7.

## 50. Code review of the session's changes (DONE 2026-10-15, owner: "fix all", RC option A)
Fresh review of 38 commits (page, bridge, Uno): 0 critical, 5 important (stream sockets not closed → frozen video; camera input not ended on owner change; RC throttle lift sped the tank up; camera lock lost after a Uno reboot; faulted range sensor shown as CLEAR), 24 minor. All important and most minor fixed with tests (bridge 110, Uno 252 host tests; page checked on a recorded fake connection); deferred items listed in bridge LLD R3.10.

## 51. Plan C hardware checks (2026-10-15, bridge `9e9987d`, Uno `567c54d`, owner present)
| # | Check | Result |
|---|---|---|
| 1 | Phone lock while driving | n/a (owner: cannot lock while driving); the same page-hidden path is check 10, deadman behind it |
| 2 | Second phone while one drives | ✅ second phone's drive nacked NOT_OWNER (reported once); its STOP accepted (any viewer may stop, spec 01) |
| 3 | IR takeover | ✅ IR owner at once, phone NOT_OWNER; hand-back ~3.3 s after the last key, the holding phone resumes |
| 4 | Uno link cut (S1 to upload) | ✅ page "Tank body offline" (owner saw it); recovers by itself |
| 5 | Third video viewer | ✅ two viewers stream, the third is not served (2 stream sockets) |
| 6 | Bench TCP + second bench | ✅ heartbeating bench owns the link; second bench closed in 0.01 s, `/info` tcp_refused 1 "bench connected"; hand-back to web on close (a bench that sends nothing is dropped after 1 s, as designed) |
| 7 | OTA while driving | ✅ not accepted while driving (espota kept retrying); went through after the STOP |
| 8 | Bench killed mid-drive (RST, no STOP) | ✅ bridge noticed in 17 ms, injected STOP: tracks 0/0 within 95 ms |
| 9 | Source download while driving | ⚠️ download correct (954,502 B, 455 files, 1.8 s) but driving disturbed: the download and the page's WebSocket share the port-80 server, drives were delayed → 3 deadman stops (safe) and one RATE_LIMITED burst. Fixed the same day (owner): moved to port 81, port 80 redirects (bridge LLD R3.11); re-test below |
| 10 | Phone sleeps while driving (power button) | ✅ tank stopped (owner observed) |
| 9b | Source download while driving, after R3.11 (bridge `ad9e6c9`) | ✅ two downloads via the port-80 link (302 → :81), 956,548 B each, valid; driving: no deadman stop, no RATE_LIMITED |
| 11 | Wrong WiFi password → fallback AP | not run on the tank (owner, 2026-10-15: router cannot be switched off); covered by the WifiPolicy host tests (30 s → AP, home retry only without clients) |
Notes: during check 7 the tank drove into a wall on the floor and the owner lifted it; the logged −100/100 track targets were heading hold reacting to the lift (targets are before the lift cut-off). Review in the floor tests whether the heading-hold correction should be capped to the driver's speed.

## 52. Floor tests on the Uno Lite (2026-10-15, Uno `567c54d`, bridge `ad9e6c9`, owner placing / measuring)
| # | Test | Result |
|---|---|---|
| 12 | Straight line (Plan E Task 16), MAX/v 60 % | Run 1 (owner on the phone): 19 cm over 3.35 m, two obstacle-brake slow-downs mid-run; runs 2–3 (scripted v=60, w=0): **0 cm over ~3.1 m**, ~2 cm over 1.2 m (stopped by the obstacle brake 16 cm from a wall). Gyro heading held within ±1° in every run; heading hold ran the right track ~3–4 % faster on average (this tank pulls right). Passed — run 1 treated as a one-off. |
| 13 | Stick steering feel (scripted left turns, MAX 60 %, two runs) | Angle rule works as designed (arcs keep both tracks forward, spin only sideways): 25° → 37/63 ≈ 10 °/s; 45° → ≈ 10 °/s (both runs slowed by the obstacle brake near a wall); 70° → 4/59 ≈ 28 °/s; spin −60/60 → **110–137 °/s**; fast 45° (71/71) → 35/97 ≈ 14–19 °/s. Response very uneven on the floor (skid-steer scrub: arcs gentle, spin fast). **Parked (owner, 2026-10-15)** until encoders give real speed / radius measurements: candidates A (pivot point 75° → ~60°, spin limit) and B (gyro turn-rate control). Also parked for design: near an obstacle the brake stops a 70° turn entirely — idea: remove only the forward part and keep the turn (forward stays fully blocked); safety feature, design and tests first. |

## 53. Encoder wiring on the Uno (DECIDED 2026-10-15, owner: mini breadboard)
FIT0458 encoder motors: the two motor wires go to the shield's **Left / Right** motor connectors as now; the encoder has four more wires — **5 V, GND, A, B**. The Uno (and a later Uno R4) uses **channel A only** (one pulse train per side; direction from the motor command); **B is not connected** (end insulated).

**Shield port P7** (white 5-pin socket labelled **LineTrack**; the line-tracking module is dropped) — pins **GND, 5V, A2, A1, A0** (owner read the labels). The buzzer already uses **A0 and GND**. Two encoders need 2× 5 V and 2× GND, so P7's power is shared through a **mini breadboard** (170-point, self-adhesive, on the chassis) used as a power strip — no soldering, no board rework (§30):

| From | To |
|---|---|
| P7 **GND** | breadboard − rail |
| P7 **5V** | breadboard + rail |
| buzzer leg 1 | P7 **A0** (passive buzzer: either way round) |
| buzzer leg 2 | − rail |
| left encoder **5V** / **GND** | + rail / − rail |
| left encoder **A** | P7 **A1** |
| right encoder **5V** / **GND** | + rail / − rail |
| right encoder **A** | P7 **A2** |
| both encoders **B** | not connected (insulate) |

Parts: 1 mini breadboard; 1 × 5-pin **JST-XH 2.54 mm to Dupont** cable for P7 (or female–male Dupont jumpers if the socket grips them firmly); a few male–male jumpers. Load: two Hall encoders ≈ 10–20 mA each — no concern for the 5 V rail.

Rules:
- **Never take encoder power from the spare motor connectors** next to Left / Right: they are motor-driver outputs (battery voltage, PWM-switched, polarity reversing — wired in parallel with Left / Right on this 4WD shield); they would destroy an encoder.
- **Check each encoder cable's colours** (DFRobot FIT0458 page / motor label) before connecting 5 V and GND; swapped polarity can kill the encoder.
- The shield's right-edge Vin / GND / +5V pins are short stubs — only usable if a female Dupont really grips them; the breadboard avoids them.
- **Mega** (full profile): unchanged — A/B straight into the Mega's **A8–A11**, power from the Mega's spare 5V/GND pins (§29).

Bring-up after fitting: battery off while wiring; then turn each wheel by hand and watch the live counts (`counts_per_rev` default 960 — confirmed by the datasheet, §56), set `encoders_enabled`, check stall detection on the stand, then the parked steering tuning (§52) with real speed / radius data.

## 54. Uno R4 Minima — discussed, not decided (2026-10-15)
Owner raised the Arduino **Uno R4 Minima** as the next body board (the ESP32 brownout was the Mega clone's 5 V route, the ELEGOO Uno is fine). Points noted: same Uno shape and 5 V I/O (the shield fits, §30 kept); 256 KB flash / 32 KB RAM → the **full firmware** instead of Lite; USB separate from D0/D1 → no S1 flipping for uploads; switching 5 V regulator (current capacity to verify). Cost: port the hardware layer (PWM, encoder interrupts — R4 interrupt pins for A1/A2 to check, IR timing, I2C, WS2812, EEPROM emulation, servos); domain code and host tests carry over. If pursued: power test first (R4 + shield + ESP32 + servos on the battery), then spec / LLD / plan. Owner: discussion only for now.
R4 Minima pinout findings (lastminuteengineers.com pinout page, read 2026-10-15): 5 V from VIN by an ISL854102 buck, ~1.2 A (6–24 V in) — better than the R3 linear regulator, still bench-test ESP32 + servos; `Serial1` on D0/D1 independent of USB (no S1 flipping); PWM D3/D5/D6/D9/D10/D11; **attachInterrupt mainly D2/D3** (both taken: mode button, STBY) → encoders on A1/A2 via **timer sampling** (as the Mega's IR), no rework; **8 mA per pin, 60 mA total** → the passive buzzer driven directly from A0 may exceed it — check the buzzer type, or a series resistor on the breadboard; A0 DAC / A1–A3 op-amp / D4–D5 CAN only when enabled (no conflict as plain pins); I2C on A4/A5 without on-board pull-ups (the MPU6050 module has its own); 3.3 V only 50–100 mA (unused); EEPROM size not stated (emulated in data flash — verify).

## 55. Where features live: Uno = body + reflexes, ESP32 = everything WiFi-driven (2026-10-15)
**Decided (owner):** the IR remote will **never** do turn-by-angle or other measured moves — IR stays plain driving (keys = direct drive). So nothing forces TURN / MOVE / DRIVE_RATE onto the Uno: every user of them (phone, hub, AI engine, Tank Logo) arrives over WiFi through the ESP32; without WiFi none of them exists, and a WiFi loss mid-move ends in the Uno's deadman stop.
**Approved (owner, 2026-10-15) — written into spec 02 Part E and spec 01 §4 / §6.1 / §8:** the split below, capability routing (forward to the body when its HELLO caps report the feature, else the ESP32 runs it), and TELEM_FAST at 50 Hz. TURN (spin) and DRIVE_RATE need only the gyro and come first; MOVE, arcs with radius and pose follow the encoders.
- **Stays on the Uno** (must work with no ESP32 / no WiFi): safety gate and motor output, deadman / link-loss, IR driving, fast sensors (gyro, encoders, ultrasonic), heading hold for straight driving, servo / LED / buzzer timing, alarm sounds and LEDs, the small settings set needed at power-on.
- **On the ESP32:** TURN by angle, MOVE by distance, DRIVE_RATE (closed loop on `TELEM_FAST` at 20 Hz, slowing near the target; expected ±2–3°, to be floor-tested); position tracking and return-home; calibration routines and surface profiles (push results to the Uno); Tank Logo interpreter; full settings store / profiles / backup; fun melodies and LED shows sent as custom tones (alarm / status sounds stay on the Uno); telemetry recording.
- Why: the Uno is at 28.9 / 30.7 KB flash and 21 B spare RAM; moving these keeps the Uno Lite viable as the body board (the Uno R4 Minima becomes optional, §54).
- Open: the bench tool's TCP passthrough relays raw frames — measured moves from the bench would go through the ESP32 service instead (design detail).

## 56. Encoder motor datasheet facts (DFRobot FIT0458, recorded 2026-10-16)
Our motors: **DFRobot "TT Geared Motor with Encoder (6V 160RPM 120:1 L Shape)"**, sold also as "Micro DC Motor with Encoder-SJ02", SKU **FIT0458**. Datasheet saved in the repo: [`docs/hardware/datasheets/dfrobot-fit0458-tt-encoder-motor.pdf`](hardware/datasheets/dfrobot-fit0458-tt-encoder-motor.pdf) (source: DFRobot via DigiKey, https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/5786/FIT0458.pdf; product page https://www.dfrobot.com/product-1458.html).

| Item | Value |
|---|---|
| Gear ratio | 120:1 |
| No-load speed | 160 rpm @ 6 V, 60 rpm @ 3 V (output shaft) |
| No-load current | 0.17 A @ 6 V, 0.14 A @ 3 V |
| **Stall current** | **2.8 A** (max) |
| Stall / rated torque | 0.8 / 0.2 kgf·cm |
| Motor voltage | 3–7.5 V (rated 6 V) |
| Encoder | Hall, **quadrature A/B**, **8 pulses per motor-shaft turn on one channel → 960 per output-shaft turn** |
| Encoder voltage | **4.5–7.5 V** (Uno 5 V is fine; not 3.3 V) |
| Connectors | **2-pin motor plug** (+, −) and a separate **4-pin encoder plug** (A, B, GND, VCC — labels printed on the encoder board; go by the labels, colours vary) |
| Weight | 50 g |

Counts per output (wheel) turn by counting method:

| Counting | Per motor turn | Per wheel turn |
|---|---|---|
| A rising edges only (**Uno Lite `EncoderLite`, default `counts_per_rev` = 960**) | 8 | **960** |
| A both edges | 16 | 1920 |
| A + B all edges (quadrature ×4) | 32 | 3840 |

- **Bench check (2026-10-16, spare Uno, throw-away sketch):** turning the motor shaft one turn by hand gave 29 and 34 quadrature counts (datasheet: 32) — consistent; direction decoded correctly; no counts at rest.
- **Pulse rate at the rated 160 rpm:** 960 × 160 / 60 ≈ **2 560 rising edges / s per motor** (≈ 5 100 / s both motors) — light load for the Uno's pin-change interrupt.
- **Driver current:** 2.8 A stall is above the TB6612FNG's 1.2 A continuous (3.2 A peak) per channel → the Uno's stall detection must cut power quickly (it is designed to); never hold a stalled track.
- The datasheet's example wiring uses D2/D3 interrupts and an L298; on the tank we keep §53 (A only on A1 / A2 via P7).

## 57. WiFi lost to the camera — camera off for now; fallback AP after 10 s (owner, 2026-10-16)
- **Symptom (from 2026-10-15):** bridge on the home WiFi with a strong signal (−35…−53 dBm) but 90–100 % ping loss, 1–2 s delays, phones dropped after 3–7 s; the same on the bridge's own AP with the phone next to it, on battery and on USB, with the unchanged main firmware that had passed the Plan C checks. The Uno link was fine (the blue LED = not synced only because no phone stayed connected).
- **Bisected over USB** (throw-away sketches, bridge LLD R4.14): WiFi alone clean (19.5 and 15 dBm); **camera running → bad on most boots** in every mode (QVGA–SVGA, 10/20 MHz, PSRAM/DRAM, continuous or on request); bridge with the camera not started → clean on every boot. Bridge-feature leads (Uno link task, TCP poll, link tick) did not hold up across boots. Conclusion: an electrical / RF coupling problem of the camera hardware; reseating the ribbon did not help.
- **Decisions (owner):** run **without the camera** until the module is replaced — the camera returns with the AI work (`board::kCameraEnabled = false`, LLD R4.15); camera XCLK **10 MHz** kept for when it returns (R4.14); the bridge opens its own network `conqueror-bridge` **10 s** (was 30 s) after the home WiFi is unreachable (R4.13). With the camera off: 45/45 pings at ~9–23 ms, page in 0.05 s, also after a restart.
- **AP password** changed by the owner to an easy one in the local `secrets.h` (never committed).

## 58. Plan H Task 7 — floor results, marble (2026-10-16)
Firmware: Uno and bridge `6cdf7c3` / bridge `ddfc17f` (branch `small-fixes` on `plan-h-motion`), camera off.
- **Stand checks:** body frames **51.0/s** (50 TELEM_FAST + 1 slow), `tf` to the page 10.1/s; a second (non-owner) client's `turn` and `drive_rate` refused `NOT_OWNER`; bad CRC 0. IR-mid-turn check not run separately (IR ownership is covered by host tests and the earlier IR checks).
- **First floor run found hunting:** `turn by 90` reached 90° in 1.1 s, then shook left-right until the 7.5 s timeout (momentary gyro ±55 °/s on target; phantom latency corrections). Fixed the same day — heading-only window, w = 0 inside, done on the heading's average rate (bridge LLD R4.16).
- **10 × 90° at speed 40 (5 left, 5 right), gyro-measured:** all **done** in 1.5–2.0 s; errors −1.96, −1.69, +0.44, +1.99, −1.94 (left), −0.57, +0.28, +0.33, −0.07, −0.88 (right); **mean |error| 1.0°, max 2.0°**; net heading after the 10 turns −4.1°; **`turn to` the start heading: 1.07° off** in 0.93 s. Owner: smooth turns, **a single small jerk at the end** of each (w drops from w_min 12 % to 0, then STOP) — accepted for now; easing w to 0 over 100–200 ms is a later tuning option (with encoders, to measure the coasting). Tape check of the final heading not recorded.
- **drive_rate, v = 0:** 30 °/s → average 29.5 (gyro) / 30.2 °/s (heading) but **uneven (gyro sd ±25 °/s, stick-slip on marble at ~4–5 % command)**; 60 °/s → 61.8 / 61.7 °/s, **smooth (sd ±3.3)**; 90 % of the rate within 0.1–0.2 s; ended by STOP, no diverged / stalled. Open: a minimum drive_rate command (like the turn's 12 %) or accept rough low rates on slippery floors. No rug available: second surface not tested.
- **Extra checks (owner asked, not in the plan's list):** slow `turn by 90` at speed 12 → **89.03°, done in 2.20 s**; `drive_rate` straight forward (v 30, rate 0, 3 s) → heading drift 2.6° (avg 1.2 °/s); **straight reverse (v −30, rate 0) → drift −1.7°, peak 6 °/s: no runaway — the review C1 fix (DRIVE src AUTO) confirmed on the tank**; arc (v 30, +20 °/s, 3 s) → **32.9° instead of ~60° (avg 10.4 °/s, about half)**.
- **Arc shortfall — cause and decision:** the bridge's AUTO frames go through the Uno's driver steering mix (stick by angle, spec 02 §A4.1), which at forward speed turns much less for a small w than the plain mix (L = v − w, R = v + w); the rate loop's gains (tuned for spins) do not make up the difference in 3 s. Spins and straight lines are unaffected. **Owner decision: fix it in the arcs / encoders plan** (planned fix: the Uno uses the plain mix for src AUTO, the angle mix stays for humans; then re-test arcs). Nothing uses drive_rate arcs yet.
- `motion_config.h` unchanged by the floor test except the R4.16 settling constants.

## 59. Encoder bring-up on the Uno Lite (2026-10-16)
- **Wiring as §53** (P7 LineTrack, breadboard power rails, A only). The new FIT0458 motors' power leads come as a 2-pin cable with the **small motor-side plug and a bare end**; the shield takes **JST-XH 2.54 mm 2-pin**. Owner: soldered each new lead to the XH-plug end of an old motor cable (red–red, black–black, heat-shrink); crimped XH housings + XH terminals (not Dupont) later — the Dupont crimper (SN-28B type) normally does XH too.
- **No test sketch needed:** the Lite firmware counts both encoders (A1 / A2, rising edges) and sends them in `TELEM_FAST` `enc` at 50 Hz whatever `encoders_enabled` says (that setting only switches on stall / fault use). Checked over the Uno USB (S1 in the upload position, ESP32, ultrasonic and servos unplugged during the rebuild — the US_FAULT / self-test 10 at that time are expected).
- **Motors unmounted, 30 % for 2 s:** forward L 2393 / R 2337 counts, backward 2331 / 2636, spin 2492 / 2554 → **~1200 counts/s ≈ 75 rpm at the wheel (960 counts/rev, §56), no load**; steady, no dropouts.
- **Side check by a curve (v 30, w 30 → L 15 %, R 42 %):** first L 4029 > R 3063 → **encoder A wires were swapped**; after swapping A1 ↔ A2 at P7: **L 3002 < R 4081 — correct**. Rule: the motor in the shield's **left** socket has its encoder A on **A1**, right on **A2** (label both cables per side before mounting). Direction comes from the command (single channel).
- Next (stand, motors mounted): `encoders_enabled` = 1, stall detection check, then the parked steering tuning (§52) and the MOVE / arcs plan.

## 60. FIT0458 motors reversed in firmware (owner, 2026-10-17)
After mounting the encoder motors, every command ran backwards (forward → backward, spin left → spin right): the new motors' power leads have the opposite polarity to the old motors, and the motor-end plug cannot be re-pinned. Symptom on the stand: the heading hold's corrections turned the tank the wrong way and grew to a **full-power spin (−100 / +100, 111 °/s)** within ~0.6 s — stopped by the test script's safety stop.
- **Owner decision: fix it in software,** not by re-soldering: `board_config.h` `kDirLeftForwardHigh = kDirRightForwardHigh = false` (was `true`, §39 probe). Only the direction-pin level flips in `motor_uno.cpp`; safety, deadman, heading hold and all domain code are unchanged. Applies to Lite and full builds (same shield, same motors).
- If the motors are ever re-wired (e.g. when crimping the XH plugs with the pins swapped), flip both back to `true`.
- Check after any motor or wiring change: a gentle forward and a spin-left on the stand must move the right way **before** any closed-loop test.
- **Gap found (to decide):** a reversed motor turns the Uno's heading hold into positive feedback with nothing to stop it. Proposed guard: heading error growing while the correction is saturated → stop + fault event.

## 61. After the encoder bring-up: encoder plan next, gyro tuning after it (owner, 2026-10-17)
- **Straight driving drifts** with the new motors (owner's IR straight run). Today the encoders only count — straight driving is the gyro heading hold (tuned on the old motors, §52); the settings were also running on defaults (self-test bit 3) until the 2026-10-17 save, gyro zero offset included. **Owner: leave the gyro for now; do the encoder plan first, then fine-tune the gyro.**
- **Stall detection with these encoders (found 2026-10-17):** `EncoderHealth` needs *no edge at all* for 500 ms on a driven side; at 960 counts / wheel turn a hand-held track still creeps, so no stall is declared; on a stand a stopped side with the other moving and no yaw is classified as an *encoder fault*. → **Into the encoder plan:** a speed-based stall (measured speed < ~15 % of the speed expected for the applied power for 0.5 s).
- **Also into the encoder plan:** encoder straight driving (track-speed matching), MOVE by distance and arcs, the plain mix for src AUTO (arc shortfall, §58), the minimum drive_rate command on slippery floors (§58), and a **heading-hold runaway guard** (error growing while the correction is saturated → stop + fault, §60).
- **Debug metrics over WiFi** requested by the owner (no USB for floor tests) — design proposed (bridge-only opt-in `td` / `tds` stream + a recorder tool), awaiting approval.

## 62. Encoder features approved (owner, 2026-10-17)
Spec 02 Part F approved with: straight driving by **encoders plus gyro** (encoder distance sync inner, gyro heading hold outer); on a stall **stop both tracks** until the driver commands again; heading-hold runaway guard **30° / 0.5 s**, no motion until STOP or a new command; **phase 1 = Uno** (F1.1 straight sync, F1.2 speed-based stall, F1.3 runaway guard, F1.4 plain mix for src AUTO) as one plan, **phase 2 = ESP32** (MOVE, arcs, minimum drive_rate command, calibration) as a second plan, phase 3 pose / go-to / gyro tuning. Next: Uno Lite LLD section for phase 1.

## 63. Plan I floor results so far (2026-10-17)
Uno `d4994e0f` / bridge `f9068cc`, encoders on, marble floor.
- **Straight, 40 % × 8 s (two runs, recorded over WiFi with `td_record.py`):** no events; heading change −0.8° / −0.4°; encoder counts L/R 12 028 / 12 174 (1.2 %) and 11 973 / 12 213 (2.0 %). Owner measured **160 cm (63 in) travelled, 2.5 cm (1 in) drift to the left** (≈ 0.9°, matching the gyro). → **~75.6 counts / cm, ~12.7 cm per wheel turn** (for phase 2 MOVE). The remaining drift is heading capture / gyro zero: **gyro tuning** (owner: after the encoder plan).
- **Held track, 25 %:** first run missed a stuck left track while the heading hold flipped its PWM → fixed (stall time adds up, LLD §19.6). Then right held: `stall` right, left held: `stall` left — **both tracks cut and held while the stick stayed on, STOP freed them**. A held track keeps slipping at ~40 % of its expected speed, so at 15 % it took 3–4.5 s → **owner: threshold 30 %** (`kSlowPct`).
- The heading hold reverses the free track when one is held (pivoting the tank) until the stall trips — to revisit in gyro tuning.
- **Deferred (owner):** the unplugged-encoder fault test — needs the tank opened; do it next time it is open.
- **Arc (F1.4 plain mix), drive_rate v 30 / +20 °/s, 3 s:** heading 44.7° (was 32.9°), mean rate 14.6 °/s after 0.7 s (was 10.4) — better; the rest is the bridge rate loop's gains (tuned for spins) → **phase 2 arcs (F2.2)**.
- **Runaway guard (F1.3), wrong-direction test build, forward 25 %:** full-power spin; **`heading_fault` cut both tracks ~0.5 s after the error passed 30°** (≈ −100°, coasted to −110°). **Found:** after the STOP the motors ran again at −249 / 249 for 0.3 s — the ramps kept their full-spin targets while the latch cut the output and ramped down from them on release. **Fixed** (ramps + heading hold reset while latched); re-test: after the STOP the PWM stayed 0 / 0.
- **Normal build `7b11e8a7`** (correct directions, stall 30 %, ramp fix): forward 25 % × 10 s straight, PWM ~125 / 130, counts equal. The faster 30 % held-track trip was not re-run (owner: skip; covered by `test_stall_slipping_track_at_25_pct_trips`).

## 64. Encoders-only straight runs: the tank is mechanically biased right (owner experiment, 2026-10-17)
Question (owner): with both tracks turning exactly the same amount, does the tank go straight? Method: heading hold gains set to 0 in RAM over the bench port (`pid_heading_kp`, `pid_rate_kp`; restored to 3500 / 1200 after each run, never saved), only the encoder sync (§F1.1) active; 40 % × 8 s on marble, recorded with `td_record.py`, owner measured the drift.

| Run | Counts L / R | End heading | Heading through the run (25 / 50 / 75 / 100 %) | Drift (owner) |
|---|---|---|---|---|
| 1 | 12 521 / 12 555 | −6.4° | — | — |
| 2 | 12 500 / 12 556 | −3.9° | — | 1 cm right (168 cm) |
| 3 | 12 487 / 12 521 | −3.6° | +0.7 / +1.6 / −0.8 / −3.4 | ≈ same, right |
| 4 | 12 537 / 12 581 | −5.3° | −0.4 / −2.6 / −4.4 / −5.3 | 3 cm right |
| 5 | 12 585 / 12 602 | −6.8° | −0.1 / −2.2 / −4.8 / −6.8 | 5 cm right |
| gyro on (§63) | 12 028 / 12 174 | −0.8° / −0.4° | — | 2.5 cm **left** (160 cm) |

- Equal track turns (0.1–0.3 %) still curve **right 4–7° per ~1.6 m** — a repeatable mechanical bias (the left track carries the tank further per turn: tension, sprocket or grip). The encoders cannot see it (they count turns, not ground distance).
- The gyro hold keeps the heading within 1° but settles slightly off (2.5 cm left): zero offset / heading captured after the start.
- **Next (proposed):** a left/right **balance factor** learned from encoder runs (cancels the steady right bias at the source) plus **gyro tuning** (zero recalibration, capture the heading at the start, gain), each change checked with the tape and the recorder; target ≤ 1 cm per 1.6 m.

## 65. Plan J floor results — straight driving to ~1 cm over 2.5 m (2026-10-17)
Uno `38ee2380` (Plan J: heading-hold integral, `track_balance`, plus the Plan I review fixes), bridge `f9068cc`, encoders on, 40 % × 14 s on marble, recorded with `td_record.py`, reported with `straight_report.py`.
- **Gyro checks first:** stillness 65 s → heading 0.000° (by design: below 0.5 °/s is ignored while not driven, so resting drift is hidden); **hand rotations:** back to the line −0.24° / −0.29°, 90° → 90.56°, **180° → 179.97°**, full 360° → 357.85° (2.15° short: hand placement or ~0.6 % scale — matters for `turn by` / pose, not for straight lines). Right turns read negative (correct).
- **Measurement lesson:** placing the tank "on the tape" by eye varied by ~2.4° between placements (part placement, part slow nudges below the 0.5 °/s rest filter) — worth ±6 cm over 2.8 m, more than the drift being measured; the tape itself was straight (start / end 0.3–0.7°). Starting against a wall guided the tank (it rubbed and turned back) — fixed by a **5 cm spacer start**: parallel to the wall, spacers removed, gap measured at the end.
- **Integral only (balance 0):** heading within ±0.5…0.7° of the start, small steady right lean; spacer run ≈ 2 cm right over 248 cm (within line-up accuracy).
- **Integral + `track_balance` = +19 ‰** (from the count ratio of normal runs, `straight_report.py`): runs 1, 2, 4 — heading within **±0.2…0.3°** (one brief +1.1°), end vs start direction −0.06° / +0.01° / −0.11°, estimated sideways 0.0 / 0.2 / 0.2 cm; **owner: ~1 cm right, ~1 cm right, "almost straight"** over ~2.5 m. Run 3 hit the wall at the end (discarded). **Target met.**
- Saved on the Uno (SETTINGS_SAVE): `track_balance` 19, `encoders_enabled` 1, heading gains 3500 / 1200.
- Before / after (≈ 2.5–3 m): encoders only ~30 cm → gyro P-only 4 cm → **integral + balance ~1 cm**.
- **Held-track recheck (Plan I review fixes on the tank):** 25 %, right track held → `stall` right ~0.5 s after the hold (30 % threshold), both tracks 0 / 0 while the stick stayed on; a 0.6 s stream gap fired `deadman_stop` and the resumed stick still found 0 / 0 (review I1 fixed — before, the deadman released the latch); STOP released it.

## 66. Do the encoders help straight driving? A/B test (owner, 2026-10-17)
Same set-up as §65 (5 cm spacer start along a wall, 40 % × 14 s, ~246–249 cm, integral + `track_balance` 19 ‰); `encoders_enabled` switched to 0 in RAM for B (restored to 1 afterwards; stall detection is off while it is 0).
| | A: encoders on (sync + balance + integral) | B: encoders off (balance + integral) |
|---|---|---|
| Owner gap | ~1, ~1, "almost straight" cm right (≈ 0.8 avg) | ~1 R, 2.5 R, **0.5 L** cm (≈ 1.3 avg size) |
| Heading range | ±0.2–0.3° around 0 (one brief +1.1°) | steady right lean −0.2…−0.4° (run 3: −0.83° at the stop) |
| Estimated sideways (`straight_report.py`) | 0.0 / 0.2 / 0.2 cm | 0.8 / 0.8 / 0.9 cm |
| Count ratio R/L | 1.7–1.8 % | 1.8–1.9 % (counted, not used) |
- **Reading (3 runs each):** both ≈ 1 cm over 2.5 m — the gyro hold + integral + balance do the work (30 cm → ~1 cm); the difference (0.8 vs 1.3 cm) is within the ±1 cm measurement noise. The heading logs show the sync's effect more clearly: with it the heading centres on 0, without it a small steady right lean the integral works off. On a known floor the encoder sync is a modest extra; its value is stall detection, distance / speed (phase 2) and learning the balance on new floors.
- Why encoders alone cannot hold a line: they measure sprocket turns, not ground travel (slip, track tension / effective size, skid) — equal turns still curved 30 cm (§64); the gyro measures the actual heading.
- Weak spot of the current design: the sync enforces a **fixed** ratio (1 + balance); on another floor / battery level the right ratio changes and the sync then pushes against the gyro until the integral catches up. **Candidate improvement (owner to decide):** learn `track_balance` automatically from the count ratio the gyro needs while holding a straight line (slow, bounded), so sync and gyro agree on any floor.


## 67. Phone page shows stall / fault stops (owner, 2026-10-17)
- Deferred Plan I minor done first: on a Uno stall / encoder fault / steering runaway stop the phone page shows a **slim red line in the middle of the screen** (owner: "show the banner in the middle", "let it be slim") until the driver releases — bridge LLD R6. Page only; no Uno or protocol change.
- **Idea parked for later (owner):** use the shield's mode button (D2), unused on the Lite, to switch the bridge between home WiFi and its own access point. Open points to discuss: which press (short press ignored while driving vs long press) and whether the choice is remembered after a restart.
- **Held-track check on the stand (bridge `2ad6ed8`, 2026-10-17):** banner in the middle, cleared on release — works. First try: a **firmly held** track was classed as an **encoder fault**, not a stall (on the stand: held side 0 counts, other track turning, straight, no rotation = the fault rule of spec 02 §F1). The fault is sticky until a restart and that side is then ignored, so a second hold gave no stop and no banner. After a restart, slowing the track hard (not dead-stopping it) gave "track stuck" every time — "working perfectly" (owner). Stand artefact, no code change; for stand stall tests slow the track, do not stop it. Optional later: a page note while an encoder is switched off ("restart to re-arm").
- **All banners in the middle (owner):** the S1 / offline / protocol / busy banners use the same slim centred line as the stall banner — one banner style (bridge LLD R6.1).
- **Encoder fault stays until a restart (owner: "keep restart")**, and the page now shows a small amber "Right encoder off - restart the tank to re-arm" line while it is set (bridge LLD R6.5).

## 68. Encoder phase 2 split; Plan K = MOVE + counts-per-cm calibration (owner, 2026-10-17)
- **Generic "straight tracking" advice reviewed (owner pasted it):** (1) gyro steers, encoders only stabilise — already our structure (gyro hold + integral; encoders hold a ratio, not tick-for-tick); the one real point is §66's weak spot (fixed ratio vs changing floor) → later auto-learned balance / softer sync. (2) ±0.5–1° heading deadband — **rejected**: 1° uncorrected ≈ 4.4 cm over 2.5 m, we are at ±0.3° / ~1 cm without zig-zag. (3) Kd — not needed (no oscillation straight; turn hunting fixed in the bridge turn controller). (4) PWM ramp — already there (`accel_limit`). Phase 2 proceeds unchanged.
- **Phase 2 split:** Plan K = MOVE + counts-per-cm calibration; Plan L = arcs, minimum drive_rate, `max_cps` calibration.
- Owner choices: moves from a **laptop script** only in Plan K (no phone control yet); stop by **slowing to a crawl over the last 10 cm** (early stop by learned roll-on only if needed); calibration by **measuring a real `move 100`** on a tape, averaged over 2–3 runs, saved on the bridge.
- Design agreed section by section → spec 02 **Part G** (written for owner review).

## 69. Plan K floor results — MOVE by distance to ±1 cm (2026-10-17)
Bridge only (Uno unchanged). Back edge of the tank on a floor mark, tape read at the back edge.
- **Stand / first checks:** `move 50` ends `done`; STOP mid-move ends `stop`; `counts_per_m` survives a restart (NVS).
- **Review C1 (before the floor runs):** the Uno counts rising edges only, so the counts rise in reverse too — reverse moves would never have ended `done`; fixed in the bridge (raw deltas) and the tool. Reverse then: `move -50` → `done`.
- **Calibration:** three tape readings of "113 cm" were a misread **103** (owner); with that, every run fits **75.1 counts/cm → `counts_per_m` 7514** (two clean runs 7528 / 7501). The old 75.6 (§63) was close.
- **Roll-on:** the count stop was accurate (100.0–100.3 cm counted) but the tracks rolled on **2.4–2.8 cm** after the STOP: the 15 % crawl is lifted by the Uno's dead-band compensation to PWM ~116 (~19 cm/s), it cannot go slower → **spec §G6 learned early stop** (owner): stop by the learned roll-on (start 25 mm). Floor fix on the way: the learner first discarded every reading (TELEM_FAST frames sent before the STOP took effect still show the old PWM) → "driven again" only after the PWM dropped to 0. Learned: 32 mm reading at 70 % → average 27 mm.
- **Accuracy with the early stop (owner tape):**

| Run | Asked | Tape | Sideways |
|---|---|---|---|
| 3 × 40 % | 100 cm | 101, 101, 101 | none |
| 40 % | 200 cm | 201 | 2 cm left |
| 2 × reverse 40 % | −50 cm | 50, 49.5 | none |
| 3 × 70 % | 100 cm | 100, 101, 101 (1 unmeasured) | none |

  **Pass:** ±1 cm at 40 % and at 70 %; heading within ±0.6° at every end.
- **Held track:** dead-stopped → `encoder_fault` (on the floor too: the held tank barely rotated, −3.7°; sticky until restart, the phone shows "encoder off"); slowed hard → **`stalled`** at 51.5 cm. Pass.
- **Box ahead:** the Uno's obstacle slow-down glided the tank to a stop ~15 cm short **without its blocked flag**, so the move first ended `stalled` → bridge rule: no progress on a forward move with the ultrasonic < 25 cm = **`blocked`** (spec G3). Then: `blocked` at 43.6 cm. Pass.
- **Open:** the 200 cm run drifted 2 cm left (stick driving ~1 cm / 2.5 m) — AUTO frames skip the Uno's `track_balance` feed-forward (review I2; owner: test as is first). Watch it; the fix is one Uno line (apply the balance to straight AUTO frames). Review minors deferred (ledger).
- **Likely cause of the right-hand pull (owner, 2026-10-17):** a broken **left middle road wheel** (drag on the left side) — probably the source of the ~1.9 % count difference behind `track_balance` 19 ‰ (§64–§65). Owner will repair it. **After the repair:** re-measure with `td_record.py` + `straight_report.py` and reset `track_balance` (may drop to ~0), then re-check `move 200`; the one-line Uno change (track balance for straight AUTO frames, Plan K review I2) only if moves still drift.

## 70. Plan L design discussion — arcs (owner, 2026-10-17)
- Arc maths: ω = v / R; outer / inner track v·(1 ± B/2R). Real tank: skid (effective B 1.3–1.6× geometric, floor-dependent) and the inner track cannot run slowly — from the recorded run the dead-band lift gives ~17.7 cm/s at 15 % vs ~22 cm/s at 40 % (0 or ≥ ~17.7 cm/s) → tightest smooth radius R_min = (B/2)·v/(v − v_min) (~38 cm at 40 % for B = 15 cm).
- **Owner: option 1 — gyro-closed arcs:** v measured by the encoders (counts_per_m), target ω = v / R, the bridge's drive_rate loop tracks it on the gyro, end at the target heading. **Later: a learned head start** (feed-forward "steering per turn rate" learned from driven arcs, like the roll-on learning).
- Track width B is not in the control; needed only for the R_min check — one ruler measurement (centre to centre of the tracks), stored as a constant.
- **Turn kinds (owner):** spin (done, Plan H), arc, **pivot** (inner track stopped, outer drives: radius B/2 — smooth, 0 is a speed the Uno does well), and the offset spin (tracks opposite at different speeds, 0 < R < B/2 — left out: no practical use on this tank). One formula: R = (B/2)(v_R + v_L)/(v_R − v_L). Radii in the gap (B/2 < R < R_min) or under B/2 → refused with a helpful message (use pivot / faster / wider).
- **Plan L scope (owner, agreed):** arcs (gyro-closed) + pivots + the "too tight" refusal + minimum turn rate for `drive_rate` (F2.3) + top-speed (`max_cps`) calibration (F2.4). Learned head start: a later plan.
- **Top-speed calibration (owner: measure first, decide after — option 3):** the Uno Lite uses a fixed `kMaxCps` 4000 counts/s at PWM 255 for stall detection and `spd_act`; protocol settings `max_cps_l/_r` (ids 48/49) exist but the Lite does not implement them. Next session (tank on the stand): run each track at full power ~2 s, measure counts/s; within ~15 % of 4000 → bridge-only use; far off → small Uno change (accept ids 48/49, ~150–250 B flash) + USB flash.
- **Also next session:** owner measures the track width **B** (centre to centre) for the R_min check. Then continue the Plan L design (arc command fields, refusal message, minimum drive_rate, tests) → spec → LLD → plan.
- **Top speed measured (stand, 2026-10-17):** a straight 100 % run is distorted (stand vibration reads as turn rate, the heading hold pulls a track back); a **full-power spin** (heading hold off) gives PWM 255 on both: **left 2535, right 2490 counts/s** (~33.5 cm/s, battery 7.84 V under load). The Uno's `kMaxCps` 4000 was ~37 % high (false stalls on hard-working tracks more likely, `spd_act` reading ~60 % at full power) → **owner: option 1, constant 4000 → 2500** (one value, no flash cost), USB flash.
- **Track width (owner):** tracks 3.5 cm wide, 15.5 cm inside gap → **B = 19 cm** centre to centre (pivot radius 9.5 cm).
- **After the Uno flash (kMaxCps 2500, floor):** full-power spin `spd_act` ≈ ±100 % (was ~60 %); held track at 25 %: slipping through the hand → no stall (the motor still turns at speed, correct), firm grip → **`stall` right** at 3.3 s, both tracks stopped. Pass.
- **Arc command (owner):** follows the robotics conventions (ROS REP 103/105: + = counter-clockwise / left, reference point = the robot's centre; continuous driving = velocity command, our `drive_rate`). Arc primitive = `{"t":"turn","by"|"to":deg,"radius_cm":R,"speed":%}` (radius to the tank's centre, speed = centre speed, forward only), pivot = `"pivot":true`; JSON to the bridge, the Uno keeps getting binary DRIVE frames (protocol 3 unchanged). Units stay cm / degrees / % (friendly for Tank Logo; a ROS layer could convert later).
- **Minimum drive_rate (owner: option 1):** asked rates below the slowest smooth turn rate are **clamped to it** and flagged `turn_limited`; the minimum is measured on the floor (spins at low steering, gyro + encoders).
- **Minimum spin measured (floor, owner present):** steering 8/10/12/15/20/25 % → 65 / 68 / 68 / 74 / 76 / 87 °/s, all smooth (owner) → slowest smooth spin **≈ 65 °/s**. With B = 19 cm, v_min 17.7 and v_max 33.5 cm/s every radius has a usable **speed band**, and **arcs under ~31 cm are impossible smoothly at any speed** → spec 02 **Part H** written for owner review.

## 71. Plan L floor results — arcs, pivots, minimum spin (2026-10-18)
Bridge only (Uno unchanged since kMaxCps 2500). Owner measured with marks: S (tank centre at the start) and C (arc centre 60 cm to the side; ~51 cm from the outer edge of the track on that side).
- **Refusals:** `turn 90 radius 20` → "radius 20 cm too tight (min 31): use pivot"; `radius 40` at 40 % → "radius 40 cm: use speed 43-64 %, or pivot". Pass.
- **Arc 1 (R 60, 40 %, left):** w ≈ 20 % gave only 16–18 °/s (target 21.7) → **1 % of steering ≈ 0.85 °/s in an arc** (both tracks forward; a spin gets ~2.2) — the spin's feed-forward 0.45 left the arc too straight (review I1); also ended `blocked` at 66° (an obstacle). → **arc feed-forward 1.15 %/(°/s)**.
- **Arcs with the fix (90°, R 60, 40 %):** heading ~90° by eye (gyro 93.6–97.1°, the stop leads ~3–7° — gyro scale and spin-down); path: **left ended 6 cm outside** (C → left edge 51 → 57 cm), **right 10 cm inside** (51 → 41 cm). Opposite errors = the tank slides **right** while arcing — matches the right pull / suspected broken **left middle road wheel** (§69). **Arc path acceptance (±5 cm) deferred until the wheel is repaired** (owner); then repeat 90° L/R at R 60 and R 100 and add a correction only if still needed. The encoder + gyro estimate (turn.py) said ±2–4 cm — it cannot see a sideways slide.
- **Pivots (90°, 40 %):** first run: the inside track moved 6.6 cm when the controller corrected back past the target (it swung round the other track, review M5) → fix v = ±w by pivot side. Then: **left +87.7°, right −87.7°, inside track 0 counts / PWM 0**. Pass (±3°).
- **Slow-spin clamp:** `drive_rate` 10 °/s → `tf.primitive.limited` in 30 / 30 frames, spun ~75 °/s smooth. Pass.

## 72. WiFi mode switch + settings page — design discussion (owner, 2026-10-18)
- Existing: the Uno reports a short press of D2 as `EVENT button_press`; a 5 s / 15 s hold at boot sends `WIFI_RESET_REQ` / `ADMIN_RESET_REQ` (the bridge ignores them today); the bridge's WiFi comes from `secrets.h` (home, else own AP after 10 s); the full-firmware design (spec 02 / spec 01) plans ≤ 3 saved networks, a captive setup page and a physical button confirmation.
- **Use cases (owner):** switch between **home WiFi and the tank's own AP** deliberately — outside without home WiFi, and **also at home** (phone straight to the tank). In AP mode the bridge stays on its AP until switched back.
- **Switch:** **double press** of the tank's button (two short presses within ~1 s) — detected on the bridge from the Uno's existing events, no Uno change. Proposed default (to confirm): the mode is remembered across restarts.
- **Settings page `/settings` (owner):** first version = **WiFi** (status, switch mode, **up to 3 home networks** with name + password, scan, own-AP password) + **tank info** (versions, battery, uptime, restart reasons, encoder status) + **motion calibration** (`counts_per_m`, learned roll-on: view / reset; `track_balance` view / edit; arc model view) + **maintenance** (restart bridge, forget WiFi networks, download a short telemetry CSV). **Second step:** driving feel (max speed, `accel_limit`, heading gain, reverse steering, sound mode). Safety distances (`obstacle_stop` / `obstacle_slow`) read-only. Not now: OTA from the page, accounts, camera.
- **Who may change settings (owner: option 1):** viewing is open; a change (save a network, AP password, calibration reset, forget networks) waits for a **single press of the tank's button within ~30 s** as physical confirmation. While a confirmation waits, a single press confirms; the double press switches WiFi only when nothing waits.
- **Mode after a restart (owner: option 2, not remembered):** every boot starts with home WiFi (fallback AP after 10 s, as now); a double-press switch lasts until power-off. A switch plays a sound and sets the LED (blue = home, white = own AP).
- **Settings page UX (owner):** phone = **tabs** (WiFi · Tank · Calib · Maint, option B of the browser mock-ups); desktop = the same sections as a left navigation, Stitch screen "Conqueror Bridge WiFi Settings" (project "Conqueror Hub", design system Phosphor Cockpit) → `docs/design/stitch/12-bridge-settings-desktop-v1.png` (as generated) and **`…-v2.png`** (owner fixes: no "Apply changes" / "Factory reset" — every change is confirmed on its own by the tank's button; no captive DNS; real bridge / Uno values; restart bridge only; **the Emergency STOP stays** on the settings page). v2 HTML kept in `docs/design/stitch/html/` (Stitch's edit did not reach its stored file, the fixes were applied to the HTML by hand).
- **Design approved (owner):** WebSocket commands (not REST), ≤ 3 networks in NVS seeded from `secrets.h`, strongest-visible join, 30 s button confirmation, the page records the CSV itself → **spec 02 Part I** written for owner review.
- **Settings page tabs (owner, first look on the tank):** four tabs were too thin → **two tabs: WiFi, and Tank** (info + calibration + maintenance on one tab). Page only.
- **Safety finding (Plan M floor check, 2026-10-18):** the settings page's STOP while another client drives stopped the tank for only one frame — `LinkOwner::onStop` sends STOP but keeps the driver, whose next DRIVE (≤ 50 ms) restarts the tank. Pre-existing (Plans C/H: "STOP from anyone" never said the stop holds); the drive page's own STOP works only because that driver stops sending. Owner to choose the fix (recommended: the bridge holds the stop until the driver releases its stick, as the Uno's stall latch).
- **Owner: remove the STOP from the settings page** (a STOP from a non-driving device makes no sense there). **Open item:** the same gap between two drive pages — a second phone's STOP is undone by the driving phone's next DRIVE (≤ 50 ms); fix later (recommended: the bridge holds a STOP until the driver releases its stick).

## 73. Plan M results on the tank (2026-10-18)
- First boot of the new bridge: the `secrets.h` network seeded into slot 1, rejoined home WiFi in ~5 s.
- **Double press:** home → own AP (white LED, phone joined `conqueror-bridge`, page showed OWN WIFI) → home (blue LED). Pass.
- **Add a network + button confirmation:** phone hotspot saved as slot 2 after one press ("Done ✓"). Found on the way: scan results were hidden in the name field's suggestions → a visible tappable list; the Scan button could stay disabled when the page lost its connection (a phone running a hotspot drops its own WiFi) → 10 s timeout + re-enable on reconnect; the tank sees **2.4 GHz only** (hotspot must use 2.4 GHz). Router-off failover test skipped (owner).
- **Unconfirmed change expires** (track_balance 18 without a press → "Not confirmed", stayed 19). **Confirmed edits** 18 → 19 read back from the Uno. Pass.
- **CSV download**, **restart** (software reset, uptime reset) — restart had no feedback → "Restarting … / back online ✓". Pass.
- **Tabs:** four were too thin → two (WiFi, Tank).
- **STOP on the settings page removed** (owner) after the safety finding in §72; the cross-device STOP-hold remains an open item.
- **STOP hold fixed and floor-checked (2026-10-18, bridge a045935):** a script drove at 20 % streaming DRIVE at 20 Hz; the owner pressed STOP on the phone's drive page at 1.08 s → `nack STOPPED`, tracks stopped at 1.09 s and stayed stopped for the remaining ~5 s (0 of 246 telemetry frames moving) although the script kept sending. Open item §72 closed (bridge LLD R9.6).
- **Settings page restyled (owner, 2026-10-18)** to the Stitch Phosphor phone designs (`docs/design/stitch/13-…wifi-mobile-v1.png`, `14-…tank-mobile-v1.png`): inline Lucide icons, bracketed card headings, signal bars, CONNECTED / STANDBY / OPEN / ON AIR badges, battery bar, big-number distance cards with reset buttons, a −/+ stepper for track_balance, a confirm box with a countdown bar, footer "PHYSICAL CONFIRMATION". Made-up details in the Stitch screens (port, channel, UART rate, battery %) left out. Same commands as before; still no STOP on this page. /settings is 10.4 KB gzipped (budget 24 KB).

## 74. Plan D (bench tool) retired; TCP 3333 passthrough removed (owner, 2026-10-18)
- **Decision:** Plan D is retired without being executed. Written 2026-10-11, before the phone page, the motion service and the encoders; everything it was for now exists elsewhere — driving: phone drive page; straight / turn / spin tests with numbers: `tools/smoke/move.py`, `turn.py`, `straight_report.py`; calibration and tuning: on the bridge (counts_per_m, learned roll-on, track_balance) and `/settings`; recording: `td_record.py` and the CSV button; a simulated Uno: the bridge's native tests. The plan files stay for history, marked retired.
- **Also removed (owner):** the bridge's TCP 3333 passthrough (raw protocol frames straight to the Uno, bypassing the motion service), its `_cqbridge._tcp` mDNS entry and `tools/smoke/bridge_echo.py`. Reason: an unused, unauthenticated second way to the motors. Design and results: bridge LLD R10.
- **Tank Logo (spec 05):** was to run inside the bench tool; its runner's home (hub or AI engine) is decided when Logo work starts.
- **Checked on the tank (2026-10-18, bridge 8361f00, stand):** `bridge_echo.py no-tcp` → port 3333 refused; `/info` lists ports http / ws / stream / ota only; drive page drives and stops on stick release; a STOP from the laptop while the phone kept pushing held the tracks ("Stopped by another device") until the stick was released. Fresh review of the removal: nothing Critical / Important; minors (stale comments, dev-setup, help text) fixed.

## 75. 24th sound `horn` (owner, 2026-10-18)
- The phone's sound sheet showed 23 buttons in a 3-column grid (one gap); owner: add one more sound so the grid is even. Options: (A) a real new sound, (B) a page-only "random" button. **Owner: A, a horn.**
- `SoundId` gains **`HORN: 24`** (not breaking: enum additions need no protocol version bump, protocol-generator LLD). Melody: two short honks, 450 Hz 150 ms · rest 70 ms · 450 Hz 300 ms; +15 B Uno flash (Uno Lite had ~1.2 KB left).
- The same change gives the sound buttons their green outline (they showed the browser's default grey).
- Flash the Uno (USB) and the bridge (OTA); an old Uno answers an unknown sound id with an ACK error, nothing else breaks.
- **Checked on the tank (2026-10-18, stand):** Uno flashed (31 044 B, 96.2 %), sound sheet shows 8 × 3 buttons with the green outline, `horn` plays two short honks.

## 76. Camera re-check with ELEGOO's original firmware (owner, 2026-10-18)
- **Why:** before calling the camera off for good, compare with the firmware it came with. Differences from ours (`docs/legacy/esp32s3-old-firmware.md`): camera started **before** WiFi, WiFi power save left on, default TX power, XCLK 20 MHz, arduino-esp32 3.3.7 (ours 3.3.11). Web: arduino-esp32 issue #11846 (camera streaming + network broken after 3.3.x, closed as stale); an old Espressif forum thread blaming a 20 MHz camera clock coupling into the antenna.
- **Test:** full 8 MB backup of the board (`~/tank-dump/bridge-backup-2026-10-18.bin` on the Linux machine, never copied off it), then the original ELEGOO flash image written back.
- **Result:** ELEGOO's firmware prints **"Camera OK"**, then **fails to join the home network on 3 of 3 boots** (10 s, then its setup AP), with the network name confirmed by hash to be the same 2.4 GHz network (channel 6, signal 100 %) our bridge joins in ~5 s with the camera off. A password typo cannot be fully excluded, but the owner re-entered it carefully.
- **Conclusion:** ELEGOO's own firmware has the same trouble on this board → the cause is the camera hardware (module / ribbon / coupling into the antenna), not our firmware. Our firmware restored from the backup (bridge 8361f00, settings and calibration intact).

## 77. LED white ↔ blue + beep every 4 s with no phone in use — a background browser tab (2026-10-18)
- **Symptom (owner):** with nobody driving, the tank's LED kept going white then blue with a beep; "the ESP–Uno connection is fluctuating".
- **Cause:** the UART link was fine (≈ 55 frames/s, 0 bad CRC). The bridge log showed a WebSocket client connecting every ~4 s and being reaped "silent for 3 s"; `lsof` found Google Chrome on the Mac holding the connections — the drive page left open in a background tab after the STOP-hold check. Chrome throttles repeating timers in hidden tabs to once a minute, so the 1 s ping stopped → reaped after 3 s → the page's one-shot 1 s reconnect timer (not throttled) reconnected. Each connect = Uno synced (white LED + "ready" sound), each reap = link lost (blue).
- **Fix (owner: "investigate and fix"):** a hidden page holds no link. The drive page, when hidden, still releases the controls and sends STOP, then closes its WebSocket and the MJPEG stream and does not reconnect; when shown again it reconnects at once. `/settings` the same (a pending button confirmation is lost if the page is hidden — open it again). Bridge LLD R11.
- **Follow-up tests the same day (throw-away sketches over USB, Linux host pinging 70× per phase):**
  - Camera alone (radio off): OV3660 healthy — 13.5 fps at XCLK 10 MHz, 27.5 fps at 20 MHz, 0 bad frames, a clear photo. WiFi scan (listen only) with the camera off / on: same signal (±2 dB) → reception is not drowned.
  - Joined to the home WiFi: **just starting the camera** (no frames fetched) → 47–100 % ping loss; frames in internal RAM, WiFi power save on, TX 19.5 dBm: no fix; the bad state can outlast stopping the camera.
  - **Only the 10 MHz XCLK square wave** on GPIO15 (sensor not configured) → 70–100 % loss; **with the camera unplugged** still 16–54 % → the clock signal on the ESP32 board itself reaches the antenna; the camera / ribbon makes it worse.
  - **GPIO15 drive strength** (camera unplugged): drive 3 (strongest) 74–100 % loss; **drive 0 (weakest) 0 %**; drive 1 ≈ 0–4 % but ~1 s delays. The camera driver leaves the pin at drive 2.
  - **Camera plugged in and streaming, fresh boot:** driver default drive 2 → 83–100 % loss; **drive 0 → 0 % loss, 6–8 ms, 20–25 fps, 0 failed frames, clean picture** (2 of 2 boots); drive 0 also cleared the bad state left by drive 2.
- **Revised conclusion:** the sharp edges of the camera clock (XCLK) couple into the antenna on this board; **gentler edges (GPIO15 drive 0) fix it in firmware** — no new camera or board needed. Proposed bridge change (owner to approve): set GPIO15 to drive 0 right after `esp_camera_init`, then turn the camera back on and re-test on the tank. Test photos deleted (they showed a person).

## 78. RC mode: camera HOME button did nothing (owner, 2026-10-18)
- **Cause:** in RC mode the LOCK / HOME column is moved (absolute position) over the camera stick's box; the stick box sat on top, so a tap on HOME hit the box and sent nothing (page test: `elementFromPoint` = `.stick` at 844×390 and 1200×700).
- **Fix:** `body.rc .right .col { z-index: 2 }`. Page test at 844×390, 667×375, 932×430, 1200×700: HOME sends `cam_home` in single-stick and RC; the steering slider still gets its taps.
- Found during the camera-back-on stand check (bridge LLD R12): driving, release, STOP and turning with live video all fine.

## 79. Single tank, no separate hub (owner, 2026-10-18)
- **Decision (owner):** "let's cut it — no multi tank, it's overkill"; with that the separate hub (Spec 3: NestJS + React + SQLite + Docker; fleet, fan-out, logins, history, recordings, missions, AI API) goes away. Spec 3 is **parked**, not deleted.
- **Where things live now:**
  - **ESP32 bridge:** every web page — drive, `/settings`, `/help`, the **Tank Logo editor** (new page), later a small AI-status panel — and the **Logo runner** (as Spec 5 already planned); short telemetry history in PSRAM (minutes, CSV download). Room: the bridge app uses ~35 % of its 3 MB slot, pages are 10–20 KB gzipped, 8 MB PSRAM mostly free.
  - **AI engine (Python, laptop / PC):** the only off-tank piece; connects **directly** to the bridge (WebSocket + MJPEG) and has its own small local page (status, decision log, voice). Owner asked why not run it on the ESP32 too: vision models and a language model need far more compute than a 240 MHz microcontroller (it can run only tiny detectors at a few fps at low resolution, no LLM), and heavy work there would compete with the WiFi and the drive link that keep driving safe. A small on-tank detector for one simple job (e.g. "person right ahead → slow down") stays a possible later extra.
- **Consequences:** Spec 0 / 4 / 5 headers note the change; Spec 4 is revised when the AI engine design is reopened (direct bridge link, who wins between phone and AI, the 2-viewer MJPEG limit: phone + AI engine). Open question to the owner: Python-only off the tank (FastAPI in the AI engine) instead of the NestJS house standard for any web server.

## 80. The tank app: 5 screens, Settings with 4 tabs (owner, 2026-10-18)
- **Function list (owner):** live sensors — already on Drive, deeper ones on Settings; graphs — Settings; calibration wizard — Settings; event log — Settings; firmware upload from the browser — not needed; camera options — Settings; child-play mode — Settings; moves panel — not needed, Logo does it; AI — the only big new page.
- **Structure:** one tank app on the bridge, Drive as home, a ☰ MENU (replacing ⚙ SET) to **Logo** (new), **Settings** (tabs **WiFi · Tank · Tune · Log**; graphs on Tune — owner OK), **AI** (served by the AI engine on the laptop, the app links to it — owner OK), **Help**. Plain HTML/CSS/JS, no React (the React plan went with the hub).
- Document: `docs/design/bridge-ux.md` (supersedes `hub-ux.md` for one tank). Next: Stitch screens for Logo.

## 81. Tank Logo screens — two decisions (owner, 2026-10-18)
- Screens v2 (laptop + phone): `docs/design/stitch/15-tank-logo-desktop-v2.png`, `16-tank-logo-mobile-v2.png` (Stitch, corrected by hand).
- **Programs are saved on the tank** — one list for every device (already in v1; Spec 5 §12 item 7).
- **A running program stops** when its page is hidden or disconnects, or when another device takes control — like driving by hand; STOP from anywhere ends it at once (Spec 5 §12 item 8).

## 82. Tank Logo language — first decisions for spec 05 v2 (owner, 2026-10-18/19)
Before the grammar, the word table and the test cases are written (owner: "the CFG, spec and grammar first"):
- **(a)** `WAIT UNTIL cond` for every program (≤ 60 s), not only AI programs.
- **(b)** No `FOR` loop in v1 (`REPEAT` + `REPCOUNT`).
- **(d)** Recursion allowed — "recursion is Logo's main feature".
- **(e)** Procedures can **optionally** give back a value (`OUTPUT`).
- **(f)** New reporter `OBSTACLE?` — something closer than the obstacle-stop distance.
- **(g)** New reporter `TIMER` — seconds since the program started.
- **(h) Option C:** when a move is stopped by an obstacle (the Uno brake, unchanged), a program that uses `BLOCKED?` anywhere carries on (`BLOCKED?` = the last move was cut short); a program that does not ends with "Something is in the way on line n". Stall, tilt, low battery and STOP still end every program.
- **Style: functional at the core (owner: option B).** No `MAKE`: values come in as procedure inputs and go out with `OUTPUT`; lists are values (list words and higher-order words such as `MAP`, `FILTER`); motion / light / sound stay commands executed in order. This reverses **(c)** (values were to be numbers only) and brings `OUTPUT` into v1. Follow-on choices (lambda form, tail calls, memory on the ESP32, which list words) are being decided next.
- Still open from 2026-10-18: turn sign (classic right = positive), `ARC LEFT/RIGHT a r` with the 31 cm limit, `PIVOT LEFT/RIGHT a`, real `SOUND` names, parse / check / compile on the ESP32.

## 83. Tank Logo v2 — three levels, functional core settled (owner, 2026-10-19)
- **Owner worry:** "will this not be too much for a kid?" → **one language, three levels** (owner: yes): **1 Starter** (about 5–7: `FD BK LT RT`, `REPEAT`, `LED`, `BEEP`, `SOUND`, `WAIT`, `LOOK` — no values needed), **2 Explorer** (about 8–10: own words with inputs, `IF`/`IFELSE`, sensors incl. `OBSTACLE?` `BLOCKED?` `TIMER`, `WHILE`, `WAIT UNTIL`, recursion), **3 Expert** (older children, owner, AI: `OUTPUT`, lists, `MAP` `FILTER` `REDUCE` `FOREACH`). The editor shows words by level; the language is the same at every level.
- **Build order:** grammar, word table and tests for all three levels now; **levels 1–2 in v1** (no lists → no memory pool / garbage collection on the ESP32), **level 3 in v1.1**.
- **Functional core (all recommendations accepted):** values = number, `TRUE`/`FALSE`, word, list (nested); code passed to `MAP`/`FILTER`/`REDUCE`/`FOREACH` as a procedure name (`"DOUBLE`) or a `?` template (`[? * 2]`); list words `FIRST LAST BUTFIRST/BF BUTLAST/BL ITEM COUNT EMPTY? MEMBER? LIST FPUT LPUT SENTENCE/SE`; no `RUN`; `REPEAT FOREVER WHILE WAIT UNTIL` stay; **tail calls use no stack**, other recursion ≤ 100 levels; lists in a fixed PSRAM pool (≈ 50 000 cells) with garbage collection; dynamic types with friendly run-time messages, everything checkable checked before anything moves; `=` compares numbers, words and whole lists; no global variables (constants are no-input procedures: `TO SIDE OUTPUT 50 END`).
- **The five points of 2026-10-18 (recommendations accepted):** turning right is positive in Logo (`RIGHT 90` → `HEADING 90`; converted to the tank's left-positive inside); `ARC LEFT a r` / `ARC RIGHT a r` (smallest circle 31 cm, speed moved into the radius's band with a note); `PIVOT LEFT a` / `PIVOT RIGHT a`; `SOUND` uses the tank's real 24 sound names; the **ESP32 parses, checks and compiles** the program (C++, host-tested) — the page sends text and gets back errors and the planned path; the AI engine sends text too.
- Written down in `logo/spec/grammar.md`, `logo/spec/words.yaml`, `logo/spec/tests/` and spec 05 Revision 2.

## 84. Tank Logo grammar — review fixes (owner, 2026-10-19)
A review of the v2 grammar (pasted by the owner) raised four points; all applied (owner: yes):
1. **Minus:** any error right after a complete value followed by a negative number (`-5` with a space before, none after) carries the hint "to subtract, write 10 - 5", whatever its code; new `PROGRAM_7028` for `(10 -5)`; `[ 10 -5 ]` in a data list is two numbers (grammar.md §9.1).
2. **List literals are in v1** (constants stored with the program: `LED [255 128 0]`, `LOOK`, `PLAY`, `SAY`, inputs to your own words, `=`); only building / taking lists apart at run time waits for v1.1 → v1 has no list pool and no garbage collector (grammar.md §1).
3. **Tail position defined exactly** (grammar.md §8): last statement of a word; the last statement of each block of an `IF`/`IFELSE` in tail position; `OUTPUT` of a single call; never inside a loop or template body (the review's suggestion to count loop bodies was wrong — the loop goes round again); any of your words, not only self-calls (two words calling each other).
4. **Every refusal has exactly one code** (grammar.md §11); new `PROGRAM_7029` for an unknown preset (`LED PINK`); malformed templates map to 7005 / 7004. Tests added for each.

## 85. UI closed except the AI screen (owner, 2026-10-19)
- **STOP in the Tune wizard: OK (owner).** The calibration step drives the tank, so it has its own red STOP next to DRIVE 1 m — the only STOP on Settings; the rule "no STOP on Settings" (§72) stays for everything that cannot move the tank.
- **Close the UI completely except the AI screen (owner):** the Settings → Tank additions (live sensors, self-test, camera options, child-play card) are designed now; the AI screen comes with the AI work.
- **Done (2026-10-19):** Settings → Tank v2 designed on the real page (`docs/design/stitch/20-bridge-settings-tank-mobile-v2.png`): new cards Live sensors, Self-test, Camera, Child play; the Distance and Straight-driving cards move to Tune (Tank = what the tank is and does, Tune = what you adjust). **The UI is designed except the AI screen**: Drive (+ ☰ menu), Logo, Settings (WiFi · Tank · Tune · Log), Help. Child-play limits and rules are placeholders until its own safety design.

## 86. Tank Logo LLD drafted (2026-10-19)
`docs/lld/tank-logo-lld.md`: reader on the ESP32 (lexer, two-pass iterative parser — the firmware rules forbid recursion, checker, compiler to a small instruction set with tail calls), runner in the link task in ≤ 500-instruction slices, effects mapped onto the existing motion service and Uno commands (no new safety rules; new BodyLink `sendTone` / `sendCamSet` for frames that already exist), planned path by simulation and driven path by odometry, saved programs in a new 256 KB LittleFS partition (app slots 3.0 → 2.875 MB; needs one USB flash), WebSocket `logo_*` commands and events, the `/logo` page, code generated from `words.yaml`. Open for the owner: the partition change, compiling on a separate task, a plain textarea editor.

## 87. Tank Logo LLD decisions (owner, 2026-10-19)
- **Partition change: yes** (256 KB LittleFS `logo`, app slots 2.875 MB, one USB flash).
- **Editor: colouring, easy for children** (owner: "it's for the kids so it should be easy for them"): colour by kind of word (moves, turns, loops/choices, light/sound/look, numbers, your own words, comments, unknown words underlined), big text, word buttons that insert the word with its example value selected, errors under the line with a ▲ under the word (LLD §14).
- Compile on a separate task: recommendation kept (not objected to). LLD marked approved.

## 88. Plan N1 — Tank Logo reader (2026-10-19)
- Generator `logogen` (logo/), reader in `firmware/esp32/src/logo/` (lexer, two-pass iterative parser, checker, reads printer); host tests incl. every v1 case of `logo/spec/tests` (count: 67 — 35 reading + 32 errors; the 2 v1.1 cases are skipped by design). Whole native suite 423 / 423; the bridge builds with the reader compiled in (nothing calls it yet).
- Spec fixes found while planning: the "unknown word" case now defines SQUARE; the SEE? reading case is reading-only (`check: false`); IFELSE has a `missing` text; a too-big number stays a NUMBER token (clamped) so 7015 is the first error.
- Size limits (coding standards §3.1) applied to the plan's code: the parser is split into four files and the checker into small helpers; precedence, operator names and node brackets are tables. Each split was checked against a golden record (every conformance case plus ~50 broken texts, both capability sets): output byte-identical before and after.
- Two small fixes beyond the plan: a too-deep operator stack (more than 128 waiting operators) is now 7010 "too deeply nested" like the operand stack (before: silent, or an overrun for NOT); the minus-hint buffer is 112 bytes (a compiler truncation warning).
- Final review fixes: the checker walks the tree one level per stack entry, so a long program is checked to its last line (before: past ~256 waiting statements the rest was skipped, and e.g. FD with encoders off passed); a tree deeper than 256 levels (a 300-term sum) is 7010, never passed unchecked. Columns count characters, not bytes (LLD §4), so an accent or emoji earlier on the line no longer shifts the error mark. A non-ASCII character outside quotes (a curly quote from the phone keyboard, ✓) is one 7016 showing the whole character, not one per byte.
- Deferred minors (review): `FD - 5` says "( ) needs a value"; the reads printer cuts trees deeper than 128 without a mark; messages can cut a UTF-8 character at 32 / 40 bytes; `Node::count` is 8-bit (make it 16-bit before N2 uses it); one more nesting / next-line test each; `static char pex` in `Parser::inputSpec` (one parser at a time); a hint for curly quotes. Owner to rule: `TO A :x :x` (same input name twice) is accepted.

## 89. Build order: the tank app first, then Logo (owner, 2026-10-19)
- Owner: "first build the tank app, then Logo, and then the Logo UI." Order: **Plan O — the tank app** (☰ menu on Drive; Settings in 4 tabs WiFi · Tank · Tune · Log with the new cards — live sensors, self-test, camera, child-play card, Tune graphs + calibration wizard, the event log; bridge work behind them) → **Plans N1–N3 — the Logo engine** (reader, runner, on the tank) → **Plan N4 — the Logo page** inside the finished app.
- Plan N1 (`docs/superpowers/plans/2026-10-19-plan-n1-logo-reader.md`) stays written; it runs after Plan O. Next: bridge LLD Revision 13 (the tank app), then Plan O.

## 90. Tank app — facts that change the designed screens (2026-10-19)
From the code (research for bridge LLD R13):
- **No IMU temperature and no tilt angles on the Uno Lite** (TELEM_SLOW `temp` and TELEM_FAST `pitch`/`roll` are always 0). The Live sensors card drops temperature and shows the *tilted / lifted* alarms instead of angles. (Logo's `TILT` word needs a decision in Plan N2: give 0 / refuse on the Lite.)
- **The self-test cannot be re-run on the Lite** (CALIBRATE → UNAVAILABLE): the card shows the last start-up result and says a restart runs the checks again; no button.
- **Camera settings are compile-time constants today** → new run-time setters + NVS `cq_cam`.
- **The bridge keeps no event history** (logs go to USB only) → new `EventLog` ring (200 entries) feeding the Log tab; several Uno events are dropped today (SELFTEST, IMU/US fault, envelope changed …) and will be logged.
- **Child play:** the Uno Lite supports ENVELOPE (incl. the CHILD_PLAY bit) but the bridge never sends it; the Tank card stays read-only until the child-play safety design.
- Live graphs use the existing `debug` stream (`td` 10 Hz: encoder counts) — no new telemetry.

## 91. Tank app decisions (owner, 2026-10-19)
- **Child-play card read-only** for now (the turn-on flow with its own safety design). **Calibration saves need the tank's button** (also `move.py`). **The AI address is saved on the bridge.**
- Owner questioned §90: "do we have a temperature sensor, I think we have tilt, why can't the self-test run". Answer: the MPU6050 has a die thermometer the Uno already reads but never sends; tilt is measured but only as an alarm (the Lite has no float `atan2`); the self-test exists but the Lite dropped the CALIBRATE family to save flash. **Owner: yes — add all three to the Uno Lite** (board temperature, pitch/roll with integer maths, CALIBRATE SELF_TEST re-runs the boot self-test; ≤ 400 B of the ~1.2 KB left, one USB flash; Uno Lite LLD §21).
- **Camera settings (owner: yes):** picture size QVGA / VGA / SVGA / HD, quality 10–40, frame-rate limit max / 15 / 10 / 5, brightness and contrast −2…+2, low-light mode, flip, mirror, reset to defaults; the page shows the frame rate and data rate next to them; the WiFi is re-checked on the tank at the larger settings.
- LLD R13 approved.

## 92. Uno Lite: self-test on request only (owner, 2026-10-19)
- Built in Plan O Task 1: board temperature, integer pitch/roll and the self-test on request cost **+632 B** even with 16-bit-only maths (angles 470, self-test 120, temperature 40) → 580 B left. Owner: "it's getting too tight — use only what is useful".
- Usefulness: tilt angles low (safety already has the tilted/lifted alarms; flat floors read 0–2°), temperature low (the chip's own), self-test medium (re-check after a fix without a power cycle). **Owner: self-test only** → **31 144 / 32 256 B** (1 112 B free).
- Consequences: the Tank tab's Live sensors card shows the tilted / lifted alarms, no angles or temperature; `ts.temp_c` is not added; Logo's `TILT` becomes **`TILTED?`** (true while tilted past the limit or lifted). Angles return with a bigger body board.

## 93. Settings → Tank → Camera shows the live picture (owner, 2026-10-19)
On the stand check of Plan O the owner asked to see the camera feed next to the camera settings, so a change (size, quality, brightness, flip …) is seen at once.
- Options discussed: **A** live preview always on while the Tank tab is open; B a PREVIEW button (on demand); C a still picture after each change.
- **Owner: A.** The settings page does the important work; seeing the effect matters more than saving one viewer place and some WiFi.
- How: the Camera card shows the MJPEG stream (`:81/stream`) under its title while the Tank tab is open and the page is visible; it stops when the tab changes or the page is hidden. It counts as one of the 2 viewers — with the Drive page also streaming the limit is reached and the card says so. Page-only change, no bridge code.

## 94. Camera chip and sheet on the Drive page (owner, 2026-10-19)
Asked during the Plan O stand checks: show the camera's state while driving and let the driver change it there.
- **Chip** in the bottom row next to SNAP / MAX: `▣ VGA · 14 fps`, amber below 8 fps (the WiFi is struggling). The Drive page asks `{"t":"tank"}` every 2 s while it is visible — page only, no bridge change (also keeps the bridge's fps / kbit/s window short, review M3).
- **CAMERA sheet** on a tap: picture size QVGA · VGA · SVGA · HD and frame-rate limit MAX · 15 · 10 · 5 (`camera_set`), plus a link to Settings → Tank → Camera. Brightness, contrast, low light, flip and mirror stay in Settings (set once).
- Anyone on the Drive page may change it (as in Settings); saved on the tank, so it applies for every viewer. Locked like the other adult settings when child play comes.
- Measured on the stand, one viewer (Plan O): QVGA 13.9 fps 0.3 Mbit/s · VGA 13.9 fps 1.0 · SVGA 13.9 fps 1.4 · HD 8.7 fps 1.6; the limits 5 / 10 give 5.0 / 10.1 fps; at HD 40 pings 0 % loss, 7 ms average, 15 ms worst.

## 95. One master of the Uno link, always on (owner, 2026-10-19)
Found on the Plan O stand check: the WiFi double press switched the network but often gave no jingle / blink. Cause: the bridge was the Uno link's master **only while a phone or page was connected** (bridge LLD R2.7 "Idle", made so the bench tool on TCP 3333 could take over). With no client the bridge stopped its heartbeats: the Uno reported *link lost*, the bridge no longer heard the button, and feedback frames were dropped as *body offline*. A WiFi switch drops every phone, so the feedback depended on timing; every page connect / leave also caused a *link lost → link restored* blink and beep and two Log rows.
- The bench tool and port 3333 are retired (§74), so the reason for Idle is gone.
- **Owner: the bridge is the only master and is always connected.** It starts the handshake at boot and keeps its heartbeats with or without phones. Phones are clients of the bridge only.
- A phone leaving: if it was driving → STOP + driver released (as before); otherwise nothing happens to the link.
- Safety unchanged: driving still needs a connected phone holding the stick; the Uno's deadman (no DRIVE for 300 ms) and link-loss stop (no heartbeat for 300 ms — ESP32 hung / restarting) stay; the IR remote still overrides.
- **OTA (owner: yes):** the bridge still stops being master during a WiFi firmware update; the Uno sees *link lost* while standing still (harmless) and the bridge takes over again after its restart.
- **No extra LED for "no phone connected"** (owner: no).
- No Uno firmware change. Bridge LLD Revision 14.

## 96. Camera low-light mode does more than raise the gain limit (owner, 2026-10-19)
Stand check: switching *low light* showed no change. It only raised the sensor's gain ceiling (4× → 32×), which matters only in real darkness.
- Options: A night mode + 32× gain ceiling + one step brighter exposure; B gain ceiling only (as built); C remove the switch.
- **Owner: A.** Low light on = `set_aec2(1)` (night mode: the sensor may use longer exposures, so the frame rate drops in the dark), `set_gainceiling(32X)`, `set_ae_level(+1)`; off = `set_aec2(0)`, `4X`, `set_ae_level(0)`. Saved with the other camera settings.

## 97. Firmware review: small fixes now, bridge refactor before anything new (owner, 2026-10-19)
A fresh SOLID / coding-standards review of the bridge (and the Uno Lite change) after the Plan O stand checks: `core/` fits the standard (pure, host-tested, no heap / virtual); `net/link_task.cpp` does not — 34 globals, 53 functions, 6 over ~40 lines; it is composition root, application logic and I/O glue at once (standard S and D rules), and none of its rules are host-tested. No safety or hard-rule break; nothing blocks the tank tests.
- **Fix on `plan-o` now:** (1) errors no longer dropped silently (big replies, WiFi mode result queue, NVS saves), (2) a size guard in the log reply, (3) the dead `kStopMaster` path after R14 removed, (4) compile-time checks on the event / log name tables, (5) LLD drift corrected.
- **Owner: refactor before any new feature or work.** One "bridge structure" plan next: split `link_task.cpp` into host-tested `core/` controllers, one owner of the shared acked slot, table-driven command parsing, `ws_json` by page, the task watchdog, generated event names. Logo N2–N4 and the AI phase wait for it.
- **Camera low light (§96) showed no visible change on the stand** — parked until the AI phase (owner): check then whether the OV3660 driver accepts night mode / exposure level.

## 98. Bridge structure refactor — design (owner, 2026-10-19)
Follows §97. Branch `plan-p-bridge-structure`, started from `plan-o` (owner) and merged after it.
- **Why it got messy despite the rules:** the rules fixed the order of work (design → plan → code) but not the shape of the code. Every bridge LLD revision since R3 said "link_task handles X", so each plan approved adding there; the standard's size limits were never checked by a tool; per-plan reviews read diffs, not whole files; and the implementer took the convenient path (globals reachable from one file).
- **Approach (owner: "A with B"):** application controllers in a new `app/` layer, reaching the outside only through small port headers with link-time implementations (as the Uno; standard §1.1); the pure deciders (`LinkOwner`, `ConfirmGate`, `AckedOps`, `EventLog`, …) stay in `core/`. `link_task.cpp` becomes the composition root and loop only.
- **Controllers:** CommandRouter, UnoChannel (one owner of the Uno answer slot), DriveController, MotionController, SettingsController, TankAppController, UnoEventRouter, TelemetryPublisher. Ports: ClientOut, MotionStore, AppStore, WifiControl, CameraControl, SystemControl.
- **Order (owner: ok):** size guard first, `ws_json` by page, generated name tables, ports, command parser by table, then controllers from low to high risk (tank app, settings, telemetry / events, motion, UnoChannel, drive), root + task watchdog last, then stand + floor checks. Drive / STOP rules are pinned by host tests before the drive code moves.
- **Guards:** pre-commit size check (file ≤ 400 lines, function ≤ 40, complexity ≤ 10, allow-list emptied for the bridge by this plan); LLD rule "new behaviour names its controller"; whole-file numbers in every final review (coding standard §3, §3.1).
- Design: bridge LLD Revision 15.

## 99. Plan P built: bridge structure refactor (2026-10-19)
- Done on branch `plan-p-bridge-structure` (Tasks 1–12 + 12a; bridge LLD R15.12 as built): `net/link_task.cpp` 1176 → 215 lines; eight `app/` controllers behind link-time ports; 324 host tests (was 246); the pre-commit size check passes with no bridge exceptions (it blocked three of the executor's own commits during the work).
- Final review: 0 critical, 1 important fixed (a confirmed setting could be half applied when the phones' requests filled the shared queue - now it needs 3 free slots), minors listed in the plan ledger (STOP-waiter TIMEOUT during OTA, reply codes in rare cases, queued requests outliving their phone, docs drift fixed in R15.12).
- **Watchdog (owner: on):** besides the link task and the loop (3 s), core 0's idle-task check stays on, as before Plan P.
- **Tank checks (owner): after the Logo work and the road-wheel fix,** when the motor power is adjusted anyway: R15.11 stand + floor lists and the `CQ_WDT_TEST` restart check. The tank already runs the refactored bridge (`f60fdd5`): `/info` has the same 59 fields, the Uno syncs at boot, the Log works.
- Merge order unchanged: `plan-o` first, then `plan-p-bridge-structure`.
- **Merged (owner, 2026-10-19):** `plan-o` and `plan-p-bridge-structure` merged into `main` before their tank checks (all host suites green on `main`); Plan N1 (Tank Logo reader) starts from `main`.

## 100. Tank Logo after N1: the split of N2-N4, run tests, duplicate inputs (owner, 2026-10-19)
- **Plan N1 merged into `main`** (owner: yes, 2026-10-19).
- **N2 = everything testable on the laptop:** compiler, runner (VM), effect mapping, run states and endings (RunController with a fake motion layer), planned-path simulator — all pure C++ in `src/logo/`, host-tested; no tank needed. **N3 = on the tank:** the logo worker task, saved programs (the `logo` partition, one USB flash), the WebSocket `logo_*` commands, BodyLink `sendTone` / `sendCamSet`, odometry, link-task wiring, stand + floor checks. **N4 = the `/logo` page.**
- **Run tests in the spec:** new `logo/spec/tests/running.yaml` — a program → the list of things the tank is asked to do and how the program ends; generated into C++ tests by `logogen` like the reading cases, so any later runner (the Python one for the AI engine) must pass the same file.
- **The same input name twice (`TO A :x :x`) is refused** with a new code **7032** "{word} has two inputs called :{name} — give each its own name.", at the second one (grammar.md §11: one code per kind of mistake). Done in N2.
- `TILT` needs no decision: the word table already has `TILTED?` (the Uno's tilted / lifted alarm, §92).

## 101. Plan N2 — the Tank Logo runner (2026-10-19)
- Built on the laptop, nothing on the tank yet (§100): compiler, Vm, effect mapping, RunController, simulator (Tank Logo LLD §19). Run tests in `logo/spec/tests/running.yaml` (count: 27), generated into `test_logo_running`.
- **Rules decided while planning (owner reviewed the plan):**
  - `REPCOUNT` is the round of the innermost REPEAT / FOREVER that is running, also from inside a word it calls; 0 outside any loop.
  - `BLOCKED?` is true after a move cut short by the obstacle brake, until the next move, turn, arc or pivot ends.
  - `REPEAT 2.5` runs 2 rounds (the whole part); a negative count is 7025.
  - Moves are whole centimetres (`FD 2.5` → 3 cm); turns keep 0.01°.
  - `=` compares words without regard to case and lists by their items.
  - New codes: **7033** "A number got too big on line n (more than 1000000)." (any result past ±1 000 000); **7034** "The tank's body stopped answering." (link lost, deadman, OTA, body offline). A move that times out or diverges is 7044 (stuck).
  - LED colours (r g b): RED 255 0 0, GREEN 0 255 0, BLUE 0 0 255, YELLOW 255 200 0, PURPLE 160 0 255, WHITE 255 255 255, ORANGE 255 100 0, OFF 0 0 0. LOOK presets (degrees from the centre, right / up = +): LEFT −60 0, RIGHT 60 0, UP 0 30, DOWN 0 −30; HOME = the camera's home. Both in `words.yaml` (`colour_rgb`, `look_deg`).
  - Notes: C4–B6 (equal temperament, A4 440 Hz), lengths 0.25–16 quarter beats (1 = 250 ms), at most 64 notes; a `PLAY` list is checked before anything moves (7029 / 7025). The runner waits for the whole tune; N3 sends it in TONE frames of up to 10 notes.
  - `LED`, `BEEP`, `SOUND`, `LOOK`, `SAY` do not wait; `WAIT`, `PLAY` and every motion do.
- **Reader fixes found on the way:** 7025 for a word without a unit (`REPEAT 20000`, `RANDOM 0`) gave an empty message — templates now have optional placeholders `{unit?}`; IFELSE's inputs were read by YAML as `True` / `False` (now `"yes"` / `"no"`, so its message says "steps in [ ]"); a block can hold more than 255 statements (`Node::count` 16-bit); the same input name twice is 7032 (§100).
- **Final review fix:** a word that gives back a value but ends with a call of a command word crashed the runner (the call was treated as a tail call and left without a value). A tail call now needs both words of the same kind; that program ends with 7031. Second guard: taking a value from an empty stack ends the run with 7014. Deferred to N3: Program "ok" flag (never run a failed compile), stack sizes on the tasks, rate-limiting effects that do not wait (`FOREVER [ LED RED ]`), a deeper value stack (so 100 calls of a 3-input word reach 7011, not 7014), one WAIT UNTIL deadline per wait.

## 102. Tank Logo N3: program text over HTTP, control over the WebSocket (owner, 2026-10-19)
- **Owner: option A.** `POST /logo/check` carries the program text; a low-priority worker task reads, checks, compiles and plans the path, and the one reply carries the errors, your words, the planned path and a **program number**. `logo_run {prog}` on the WebSocket runs exactly that compiled program (if another check replaced it: "check again"). STOP, step, the line, the pose, SAY and the ending stay on the WebSocket; saved programs are plain HTTP (list / load / save / delete).
- Why: the link task (2 ms loop, STOP path) never handles program text and its messages stay ≤ 200 B; the tank runs what the child saw checked; big replies need no splitting. Changes Tank Logo LLD §13 (was WebSocket only) - the N3 LLD revision says how.
- **Owner: pacing option A.** A program's LED / BEEP / SOUND / LOOK / PLAY (TONE) waits for the Uno's ACK before it goes on (paces itself, about 30-50 a second at most; no flooding of the 8-slot request queue); no ACK within the request queue's 0.6 s backstop ends the program with 7034; a refusal (e.g. camera locked) is logged and the program goes on. SAY goes to the page and is followed by a fixed 0.2 s pause.
- **Tank Logo LLD §20 approved (owner, "write the plan"),** including: the driver's own `drive` / `turn` / `move` during a program ends it (7045); `BEEP` = SOUND BLIP; no saving / deleting while a program runs; OTA never starts during a program (it ends it first, 7034); encoders from the Uno's HELLO caps.

## 103. The tank's source archive was nearly full (2026-10-19)
- The bridge packs `git archive HEAD` (gzip) into the 1.875 MB `source` partition (bridge LLD R2.3). On `main` it reached 1,952,601 of 1,966,016 bytes; the N3 plan or N3's code would have broken the bridge build ("pack_source: does not fit").
- Fix: `docs/hardware/datasheets/**` is `export-ignore` (third-party PDFs, available online; they stay in git). The archive drops to about 1.5 MB. Nothing of our own work leaves it.

## 104. Plan N3 confirmed (owner, 2026-10-19)
- Owner: "confirm and native" — Plan N3 (`docs/superpowers/plans/2026-10-19-plan-n3-logo-on-tank.md`) and its ten rules are confirmed: async `/logo/*` jobs on the worker; the program keeps the drive with `keepDriving`; the ending's STOP only while it still owns the drive; bridge codes 3016 CHECK_AGAIN / 3017 NOT_RUNNING; LOOK → servo angles (900 centre, right / up smaller), BEEP = BLIP; PLAY in timed TONE chunks; batt_critical → 7042, tilted / lifted → 7043; memory as built; source offset from the partition table, flash partitions first; Log kind `logo`, the smoke tool pings. Executed natively; stand checks (Task 12) with the owner; floor checks (Task 13) after the road-wheel fix.

## 105. Plan N3 stand checks (owner present, 2026-10-19)
- **USB flash** of `plan-n3` (dca8fe3) with the new layout: bootloader, partitions (app0 / app1 2.875 MB, source 0x5D0000, logo 0x7B0000), boot_app0, app, source — every hash verified; boots from app0; `logo: worker ready (319 KB PSRAM)`, `logo: program store mounted`; NVS kept (WiFi, counts per metre 7514, roll-on 27 mm); Uno synced. The boot line `nvs_open failed: NOT_FOUND` is the Plan O AI-address load (namespace `cq_app` never written) - harmless, not N3. Note: opening the bridge's USB serial port resets it - the Log tab (WebSocket `log`) is used during runs instead.
- **Checks:** examples listed; the square checks OK (9 points back at the start); errors 7001 / 7025 with line and column. **An ~8 KB `FOREVER` check takes 41-43 ms** on the bridge (≈ 0.3 s round trip with its 1332-point reply) - far below the 3 s core-0 watchdog (Review Focus 5).
- **STOP during checks (owner):** the phone's STOP stayed **instant** while 202 heavy checks ran back to back (all answered OK) - Review Focus 1.
- **Runs on the stand:** `REPEAT 2 [ FD 30 BK 30 ]` finished; LED / BEEP / SOUND / PLAY / LOOK / SAY all done (owner saw and heard each); a saved program run by name finished. The square ended 7024 once (something in front of the sensor) and 7044 once (a spin cannot turn the body on the stand - the gyro sees no turn, the motion service ends it "stuck" after 1.5 s, as a page's turn does there): **turns are floor checks** (Task 13).
- **Endings:** a waiting program kept the drive for over a minute (no 5 s handback); `logo_stop` from a second connection → 7040; the phone's STOP → 7040 (Log: stop_hold); the smoke tool killed → 7046 within ~3 s; the 5-minute limit → 7041 (twice). A second phone could not take the drive while a program ran (tracks stayed still) - by design, only the IR remote can override; **the IR takeover check (7045, no STOP) is still to do** (no remote at hand).
- **Saved programs:** save / list / load / run by name / delete ok; save while running → RUNNING; delete an example → EXAMPLE; `../x` → NAME.
- Left for the floor (Task 13, after the road-wheel fix): the 50 cm square back to its start, turns, `avoid_walls` with a box, a program without `BLOCKED?` meeting a box (7024), the IR takeover.

## 106. Tank Logo N4 — the `/logo` page: first decisions (owner, 2026-10-19)
- **Why our own language (owner question):** Tank Logo is a Logo dialect (Logo, 1967), not a new language; ready-made relatives exist (UCBLogo / FMSLogo / Turtle Academy draw on a screen; Scratch / Blockly; MicroPython / Lua on an ESP32). We built our own version because each word must become an existing tank move under the Uno's safety rules (no new Uno firmware, no new safety rules, §20); the program is checked, explained in a child's words and its path drawn **before** anything moves, and words the tank cannot do are refused clearly; it must fit the bridge's firmware rules (fixed memory, time limit, step mode, never blocking STOP); and the owner chose no Python on the board, one language in three levels (§83, §915). Cost: we maintain the language ourselves.
- **No design spec for N4:** the page is already designed (screens 15 / 16, bridge UX §2, Tank Logo LLD §14); N4 gets an LLD revision §21 that fits §14 to the N3 transport (§102), then a plan.
- **No speed-limit control on the run bar in v1 (owner: option A):** programs set their own speed with `SPEED`; no bridge change in N4.
- **Unsaved changes are kept as a draft on the device (owner: option A):** the page keeps what is typed in that browser (phone or laptop) and restores it when the page opens again; a dot by the program name shows "not saved on the tank". No warning dialog, no automatic writes to the tank's flash.
- **No PAUSE button in v1 (owner: option A):** the run bar keeps RUN (straight through), STEP (starts the program in step mode; each press runs the next line) and the big STOP. A program cannot switch into step mode while it runs, so PAUSE would need a bridge change; N4 stays page-only. The SPD control of screens 15 / 16 is gone too (above). The screens' heading `-90°` after a right turn is superseded by §83 (right = positive: `RIGHT 90` → heading 90).
- **Design approved in three parts (owner, 2026-10-19):** (1) one page `/logo`, words built in, HTTP check 600 ms after the last key, run by check number over the WebSocket, programs on the tank (rename = save + delete, examples read-only), "a program is running" from another device; (2) the child-friendly editor (colour by group, tap-to-insert with the value selected, levels, mistakes under the line, locked while running) and the path view (planned dashed after a sensor read, driven on top, fits itself); a `group` per word in `words.yaml`; (3) tests: the page's deciding code in `web/logo.js` with Node's built-in test runner, generator test, budget 24 KB, Playwright browser check, stand checks. Written down as Tank Logo LLD §21.

## 107. AI engine reopened: smooth navigation, sensors (owner, 2026-10-20)
- **Research first (owner):** what hobby / open-source robots do with LLMs and VLMs, and what runs on the laptop (Apple M1, 16 GB): `docs/research/2026-10-20-ai-landscape.md`. Spec 04 will change — the robot changed a lot (closed-loop moves, Tank Logo, no hub).
- **Goal (owner):** the tank must **drive smoothly and navigate a room**, aware of its surroundings — not "drive, stop, take a picture, think, drive" (the owner built that earlier: slow and boring). So the language model is not in the driving loop; a fast loop on the laptop (camera → objects + depth → a local map → steering → continuous drive commands) drives, and the model only sets goals.
- **Sensors (owner):** design with **today's sensors** — camera (OV3660, pan/tilt), forward ultrasonic, gyro (MPU6050), track encoders. If a ToF is added later (single beam or 8×8 multizone), **the ultrasonic is removed** (no pin for both). Noted for that day: the Uno's obstacle brake must keep a sensor of its own that does not depend on WiFi or the laptop; an I2C ToF shares the gyro's I2C pins on the Uno, but the Uno has ~1.2 KB flash left and an 8×8 ToF loads ~84 KB of firmware at start (so it would sit on the ESP32 or a future body board).
- **Today's facts for the design:** telemetry 50 Hz (encoders, heading, rates), ultrasonic 20 Hz, camera MJPEG ~10-20 fps, 0.1-0.3 s old on arrival; **frames carry no time stamp yet** (needed to pair each picture with the tank's pose).
- **Three modules (owner, 2026-10-20):** (1) sensor fusion + space map (where am I, what's around me), (2) drive the tank (a local planner sending speed + turn to DRIVE_RATE 10-20 times a second; the Uno's rules underneath), (3) plan (A* path, behaviour tree, frontier exploration; a language model only on top, turning words into goals). **Built as our own small Python engine on the laptop** using the industry methods (filter, occupancy grid, DWA, A*, behaviour tree, frontiers) — not ROS 2 / Nav2 (owner: option A). Module 1 is designed first.
- **Module 1 approach approved (owner, 2026-10-20):** a pose filter (encoders + gyro, 50 Hz) with a short pose history; YOLO + tracker with the **floor trick** (an object's floor contact row → distance from camera height / tilt / lens); free floor from Depth Anything + a fitted floor plane; the ultrasonic as "free up to d, blocked at d" and as a depth scale anchor; a 3 × 3 m grid around the tank (5 cm cells, old marks fade) plus a list of objects with room positions; one-time calibrations (lens checkerboard, camera mount, servo → angle); **the bridge adds a time stamp to each camera frame** (small bridge change). Optical flow (stuck detection) second; wall markers and room memory later. Next: one more research pass on doing it better, then the module 1 spec.
- **Research changes accepted (owner, 2026-10-20):** the bridge stamps Uno telemetry with the ESP32 timer on UART arrival (same clock as the camera's frame stamp) — replaces the plain "time stamp per frame"; the floor is the main depth scale anchor (ultrasonic = cross-check + "blocked at d"); obstacles by the expected-floor-depth test; the ultrasonic never marks free on "no echo"; mark to ~1.5-2 m, clear to ~3 m, fade only in view; gyro bias re-learned at standstill; blurred frames skipped while turning fast; objects tracked in room coordinates; record and replay (Rerun) from day one; YOLOE and a metric indoor depth model as experiments; thin / low obstacles need the later ToF or a line laser (`docs/research/2026-10-20-module1-mapping.md`). Written as **Spec 7** (`docs/superpowers/specs/2026-10-20-07-ai-module1-map-design.md`, draft for owner review).
- **Spec 7 approved (owner, 2026-10-20).** Module 1 has no product screen (only the Rerun live view for us), so no UX step; next the LLD `docs/lld/ai-engine-lld.md` (draft): `ai-engine/` project layout, bridge revision R17 (`bus_us` on `td` / `tf` stamped on UART arrival, `X-Frame-Us` / `X-Frame-Seq` on MJPEG parts, `bridge_us` in `pong`), classes and diagrams, the algorithms with their parameters, concurrency (one inference worker, latest frame wins), calibration tool, recording / replay, tests, phase 0 tools. The engine reads only `td` at 50 Hz (it already carries encoders, heading, rate, distance, pan / tilt, command, flags).
- **AI engine LLD approved (owner, 2026-10-20: "write the plan").** First plan: **Plan Q0 — phase 0 measurements** (`docs/superpowers/plans/2026-10-20-plan-q0-ai-measure.md`). Drafting it measured the Neural Engine budget on the owner's M1 (16 GB): YOLO26n via CoreML 4.4 ms at 320 px / 10.6 ms at 640 px; Apple's CoreML Depth Anything V2 Small 32.7 ms; both one after the other 41 ms (320) / 46 ms (640) → 22-24 maps per second possible (target ≥ 10). Tooling facts: coremltools 9 needs torch 2.7 and numpy < 2.3 for the YOLO CoreML export.

## 108. Plan N4 — the `/logo` page (2026-10-20)
- **Rules confirmed by the owner at plan review ("native"):** the thirteen rules of `docs/superpowers/plans/2026-10-19-plan-n4-logo-page.md` — mistakes under the editor, one `/logo` request at a time, the step-mode pause rule, drafts never hidden, SAVE AS asks before replacing, level-3 words "later", sense / maths colours, the short ☰ MENU, Help's Logo section for v1, `hello` client `logo` and `?name=`, `pack_web` loadable, the hook fix, no `http_server.cpp` change.
- **Built:** `web/logo.html` + `web/logo.js` (46 Node tests); `/logo` 20.0 KB gzipped. The final review (fresh reviewer) found STOP could scroll off a phone's screen or sit under a sheet (critical), a CHECK_AGAIN rerun surviving an edit, SAVE dropping text typed while it waited, opening a program before its text arrived, DELETE clearing a new program without asking, per-key work, and no request timeout — all fixed test-first (browser checks kept in `web/test/`).
- **Tank checks (owner present, mostly on the floor):** the OTA flash; the page from the Drive menu; a mistake shown and fixed, the planned path; RUN, STEP (NEXT stays greyed while the tank moves), STOP mid-move (7040); a hidden page ends the run (7046); a second device sees "a program is running", its STOP ends it; save / rename / draft after a reload / an example asks for a new name / delete asks / the list matches on a second device; an 8 KB program types smoothly. **All pass.**
- **Bug found on the floor and fixed (N3 code):** `FD 30 BK 30` × 2 was drawn as 120 cm forward — the Uno counts rising encoder edges only (counts rise in reverse too) and the Logo odometry assumed falling counts. The direction now comes from each track's motor command; re-run on the floor: drawn up and back to the start (owner: "ran perfectly"). Tank Logo LLD §21.10.
- **Seen on the floor, separate issue:** a square ran FD / RT three times, then the third turn wobbled around its target and ended "A track got stuck" (7044). The page was right (heading −90° = 270° after three right turns). The turn controller needs a recorded diagnosis — likely the left road wheel / motor power (both pending).
- **Owner feedback:** SAVE + RENAME are fine (SAVE asks for a name only for a new program or an example — examples are read-only); undo (Cmd-Z) is fine.

## 109. Plan Q0 — phase 0 measurements (owner present, 2026-10-20)
- **Neural Engine budget (owner's M1 16 GB, CoreML):** YOLO26n 4.1-4.4 ms at 320 px, 10.6-12.3 ms at 640 px; Depth Anything V2 Small 31-33 ms; both one after the other 39-46 ms → **22-26 maps per second** possible (target ≥ 10). Tooling: coremltools 9 needs torch 2.7 and numpy < 2.3.
- **Camera mount:** lens **17.8 cm** above the floor (7 in), about 2.5 cm behind the front of the tracks; **blind zone 25.4 cm** from the front of the tracks (27.9 cm from the lens; the floor strip as the marker); the bottom edge of the picture looks 32.5° below level → the camera points about 4-9° down (the lens calibration fixes it). Bright daylight gives a **pink / magenta cast** (no IR filter or white balance) — noted for the camera settings; a dark room is a low-light case.
- **Picture age on arrival** (screen-flash method, lights on, 20 flashes each): **QVGA 11.8 pictures/s, median 131 ms** (91-227); **VGA 6.9 pictures/s, median 156 ms** (108-245). → `camera.size` **QVGA for driving**; VGA only for "look closely". (The owner's camera stays on VGA otherwise.) These ages are **upper estimates** (review): they include the laptop screen's own delay (~16-50 ms) and up to one frame of waiting; the minimums (91 / 108 ms) are nearer the fixed latency — Plan Q1's engine clock measured a median of 94-96 ms.
- **Depth vs tape (wood, a ~10 cm box, distances from the lens):** Apple's CoreML output is **inverse depth** (plain-depth fit far worse). One fit across the four pictures: 0.3 m −0.7 %, 0.6 m +2.3 %, 1.0 m +8.8 %, 2.0 m −16 %. Pessimistic: without the 2.0 m picture (a different view) the fit is 1/d = 2.877 r + 0.503 with +0.1 / −0.4 / +0.5 % (review re-fit); Depth Anything scales each picture on its own and the 2.0 m picture was a different view — the engine fits the scale per frame on the floor (Spec 7). Measured with `depth_point.py` (the depth at the box's own pixel: the middle of the picture is above a low box). Rug skipped (owner).
- **Ultrasonic:** on the box 296 / 570 / 963 / 1985 mm at 0.3 / 0.6 / 1.0 / 2.0 m (−1 to −5 %, every reading valid). At ~50 cm: hard wall 490 mm (no echo 0 %, spread 4 mm), wall at 45° 402 mm (0 %, the nearest part of the beam), curtain 438 mm (0 %, spread 69 mm), chair leg 484 mm (0 %), soft toy 501 mm (0 %, spread 9 mm). Sofa skipped (none). Every surface seen at 50 cm **after the Uno's filter** (median of 3, a missing echo keeps the last distance until 3 misses in a row; `td` repeats each 20 Hz ping) — single misses are hidden, which is also what the engine gets; the "never clear on no echo" rule stays as a safety net. The tape was laid from the lens; the sensor sits a few cm further forward, so part of the −1 to −5 % is that offset.
- **Gyro at rest (5 min, 15 008 samples):** heading constant (rate 0.0): **the Uno's GyroZeroLite re-learns the bias at rest and holds the heading** → the AI engine's pose filter can rely on it (its own bias state is optional). Drift while moving needs a drive-and-return test after the turn fix.
- **Engine parameters set:** `camera.size` QVGA; `depth.every_n` 1 (the budget allows it); `gate_dps` 45 (kept); sonar beam half-angle 12° (kept); `readout_us` measured with Plan Q1's frame stamps. Spec 7 §7 targets stand.
- **Not measured:** the OV3660 readout time (needs Q1's stamps), the rug, the sofa, drift while moving.
- **Explanations (owner questions, 2026-10-20):**
  - **QVGA** = 320 × 240 pixels ("quarter VGA"); **VGA** = 640 × 480. Same view, a quarter of the pixels: quicker to send and to process.
  - **How the camera tilt was worked out:** the bottom edge of the picture meets the floor 27.9 cm ahead of the lens, 17.8 cm high → it looks atan(17.8 / 27.9) = **32.5° below level**. The bottom edge is half the picture's height below the camera's centre line; for an OV3660 lens 60-72° wide that half is 23-29°, so the centre line points **4-9° down**. The spread is only the unknown lens width — the lens calibration (checkerboard, Spec 7 phase 2) makes it one exact number.
  - **The gimbal:** the camera sits on the pan / tilt servos. **The design already uses them** (the engine reads `pan` / `tilt` from telemetry with every picture; the camera model and the servo → angle calibration, AI engine LLD §5.3 / §8). **Q0 measured only at the tilt's centre:** the 25 cm blind zone is for that position.
  - **Tilting further down while driving** shrinks the blind zone and still sees the room (rough, for a 66° lens): centre (~7° down) ~25 cm from the tracks; ~15° down ~18 cm (far walls still in view); ~25° down ~12 cm (the horizon near the top edge). **Open decision** for after the lens calibration: the driving tilt (recommendation then: about 15° down).
## 110. Plan Q1 — one clock, recording and the live view (owner present, 2026-10-20)
- **Built:** bridge R17 (one ESP32 clock: `bus_us` on `td` / `tf`, `X-Frame-Us` / `X-Frame-Seq` on camera parts, `bridge_us` in `pong`) and the AI engine's base (`ai-engine/`: `cq-record`, `cq-replay`, the Rerun live view; read only). The plan's nine rules were confirmed by the owner at plan review ("nativ").
- **Final review (fresh reviewer):** the camera stream is HTTP chunked and the engine did not remove it (every picture would have been broken — critical); Ctrl-C lost the summary; a stale clock after a restart; a cut-off recording could crash replay — all fixed test-first; the six minors fixed at the owner's request ("fix the minor one").
- **On the tank:** OTA flash (the owner switched the tank off right after; it booted fine); stamps on the wire on one clock; the phone's camera unaffected; recording standing still 13.8 pictures/s, 50 telemetry/s, all whole JPEGs, picture age median **96 ms** by the engine's clock; recording while driving **8.2 pictures/s** (phone also viewing); replay OK. **Bug found and fixed:** after a bridge restart the camera came back 1.5 s before the WebSocket and pictures got 12.7 s ages — a capture time jumping back now drops the clock at once; re-run: max 336 ms.
- Notes for the map plans: the Uno already re-learns the gyro bias at rest (§109); pictures come slower while driving; the live view's viewer holds the terminal pipe until closed.

## 111. Two lasers for calibration and testing (owner, 2026-10-20)
- **Owner bought:** a **laser pointer** (single dot) and a **laser level** (projects straight lines / a cross on the floor and walls).
- **Planned uses:**
  - **Laser level, straight driving:** a line along the floor as a 3 m straight reference — sideways drift visible to the millimetre (the camera can measure the offset too).
  - **Laser level, squares and turns:** its cross as an exact 90° reference on the floor.
  - **Laser level, camera tilt:** a horizontal line on a wall **at exactly the lens height (17.8 cm)** is the horizon in the picture — its pixel row gives the camera's tilt directly (with the lens calibration's focal length) and checks the servo → angle table. Goes into the lens-calibration plan (Spec 7 phase 2).
  - **Pointer on the tank (taped, pointing forward), heading checker:** the dot on a wall 2-3 m away magnifies heading errors (1° ≈ 5 cm at 3 m) — 360° spins back to a mark, the turn wobble seen directly next to a 50 Hz recording, drift after a lap. Goes into the turn-wobble diagnosis.
- **Not covered:** a structured-light obstacle sensor (cables, chair legs) needs a small **line-laser module** on the tank — a cheap later add-on if the camera alone struggles with thin obstacles (research `2026-10-20-module1-mapping.md`).
- **Safety:** low-power lasers only (class 2, < 1 mW); never at eyes or faces; dot and lines at floor / wall height — especially with the child around.

## 112. The turn wobble - recorded diagnosis (owner on the floor, 2026-10-21)
- **Recorded:** three 90° spins (`tools/smoke/turn.py`, speed 40) with `td_record.py` at 50 Hz alongside: right, right, left.
- **Results:** right −87.6°, right −87.5°, left +91.0°. Each turn: the approach takes ~0.9 s to about 72-73° at ~90 °/s; the command then falls to the minimum (12 %), which is still **PWM ≈ 109 (the motor deadband)**, so the tracks keep **~50 % of their speed** and the tank **coasts past the target by 3.5-3.8°**; then it **wobbles** — every correction is again the minimum power, which swings the tank 4-6°, more than the done window (enter ±1.5° while nearly still, stay ±2.5°) — for **1.9-6.6 s** before it settles 1-2.5° off. In the floor square one wobble lasted long enough to end "a track got stuck" (7044).
- **Not the cause:** the left road wheel (left and right tracks equal: 56-57 % mean speed in all three turns; left and right turns overshoot alike), nor the gyro (smooth, steady readings).
- **Cause:** the turn controller's ending — the smallest correction it can make is bigger than the accuracy it asks for. **Fix (owner: "do the two turns then write R18"):** bridge LLD revision R18 — stop early by the learned coast, at most one correction, done when stopped and within ±3°.
- Pushes per turn (direction changes + 1): right 10, right 8, left 25. **R18 approved (owner, 2026-10-21) with the owner's addition: slow down smoothly as the target nears — as far as the motors allow (the slowest smooth spin, 65 °/s, under rate control) — then the learned cut** (bridge LLD): approach, cut at the predicted stop (learned `T_coast`, default 60 ms, NVS `cq_motion/coast_ms`), coast, at most one nudge, done when stopped; spin TURN and PIVOT (arcs unchanged).
- `tools/smoke/turn.py` prints a wrong end position for spins (both encoders count up — the same blind spot as the Logo odometry, §108); its heading is right.

## 113. Plan R1 smooth turns - floor results (owner on the floor, 2026-10-21)
- **Method:** the bridge was flashed over WiFi with Plan R1 (bridge LLD R18). The learned coast started at its default, 60 ms. Each turn was sent with `tools/smoke/turn.py` (speed 40) while `td_record.py` recorded at 50 Hz. Pushes = times the Uno's command went from 0 to turning; a wobble = a change of turn direction faster than 15 °/s; the ends are `turn.py`'s gyro heading change. The square was `REPEAT 4 [FORWARD 30 RIGHT 90]`, run with `tools/smoke/logo.py run`, the same recording alongside.
- **Turns in order** (the coast learning a quarter of the way after each done turn):

  | Turn | End | Pushes |
  |---|---|---|
  | R90 | −80.4° | 2 |
  | R90 | −82.9° | 2 |
  | R90 | −85.7° | 2 |
  | L90 | +84.4° | 2 |
  | L90 | +91.3° | 2 |
  | L90 | +92.3° | 1 |
  | 360° | +362.0° | 1 |

  From the sixth turn on: **one push, no nudge, no wobble.** Before R1 (§112), every turn made 8–25 pushes over 1.9–6.6 s.
- **Logo square:** finished with **no 7044**. Each corner turned with one push and no wobble: 91.7°, 91.7°, 91.5°, 91.6°. The program ended 7.1° off its start heading (4 × ~1.7°).
- **Why the first turns overshot (read from the recording):**
  - The Uno ramps its command down about 4–8 % per 20 ms frame, so after the bridge's w = 0 the motors still drive for ~60–80 ms; then there is the 40 ms link delay and the glide itself.
  - Turn 1 was cut at −86.6° turning 81 °/s and glided on to −98.4° (11.7° ≈ 144 ms of turning). Its nudge back was cut at 66 °/s and glided 10.8° (≈ 164 ms).
  - So this floor's real coast is **~150 ms**, not the 60 ms default. The nudge, cut with the same short coast, overshot back the other way: that is why the first turns ended *short*.
  - The learning closed the gap in about five turns, as designed.
- **Slow zone:** the rate loop held ~80 °/s, not 65. The command needed for 65 °/s is lower than the feed-forward assumes, and the integral pulls it down only slowly. Harmless: the cut works at any rate.
- **Left over:** a steady ~1.5–2.3° overshoot once learned. This is the cut-timing bias the final review noted (R18.5 / ledger minor 1): the cut fires only after the predicted stop has passed the target (0–1.3° at 50 Hz), and the Uno's ramp adds a little more.
- **Open for the owner:**
  - (a) Default coast 150 ms instead of 60, so a fresh bridge or a reset does not start with five long turns.
  - (b) Cut half a frame earlier (or subtract a learned bias) to centre the ~1.7°.

## 114. R18.7 on the floor - a 150 ms default coast and a half-frame cut lead (owner on the floor, 2026-10-21)
- **Method:** the same as §113. The bridge was flashed with R18.7; then the owner reset the roll-on in Settings → Tune, confirmed with the tank's button, which put the learned coast back to its new 150 ms default and the roll-on to 25 mm. Each turn was sent with `tools/smoke/turn.py` (speed 40) and recorded at 50 Hz with `td_record.py`; the square was `REPEAT 4 [FORWARD 30 RIGHT 90]` with `tools/smoke/logo.py run`.
- **Turns, straight after the reset:** R90 −90.3°, R90 −90.7°, L90 +90.1°, L90 +91.0°. **Every one took one push, with no nudge and no wobble**, including the very first turn. (Before R18.7 the first five turns overshot and nudged: −80.4° … +91.3°, §113.)
- **Logo square:** finished; the heading at the start of each side: 0.0°, −89.4°, −179.4°, +90.3°; the program ended **0.9°** off its start heading. Before R18.7 it was 7.1° (§113).
- **How the numbers were read:** the turn ends are `turn.py`'s gyro heading change; pushes = times the Uno's command went from 0 to turning in the recording; the square's corners are the yaw (`td` column `yaw`, relative to the first row) on the first frame of each forward side; its end is `td_record.py`'s heading change.
- **Conclusion:** the turn ending is solved for the floor tried. The 1.5-2.3° overshoot of §113 came mostly from the 60 ms default still being learned, plus the half-frame cut delay.

## 115. The pending tank checks no longer wait for the road wheel (owner, 2026-10-21)
- **Owner:** "wheel fix will take time so let go that way, assume the wheel will not get fixed." The broken left middle road wheel (§64, §69) stays as it is. Every check that waited for it is done now, on the tank as it is.
- **What changes:**
  - **Straight driving:** `track_balance` 19 ‰ stays. It is the correction for the wheel's drag, not a stopgap. Re-check `move 200` for ±1 cm instead of re-measuring a repaired tank.
  - **Arcs (Plan L):** re-test 90° L/R at R 60 and R 100 now. If they are still outside ±5 cm (§71: left 6 cm outside, right 10 cm inside, the tank sliding right), an arc correction for the sideways slide becomes a design item, with options for the owner. It is not a reason to wait.
  - **Plan O wizard:** calibrate counts per metre on the tank as it is (it is the tank that drives).
  - **Plan P** (R15.11 stand + floor lists, the `CQ_WDT_TEST` watchdog check) and **Plan N3** floor checks (the square back to its start, `avoid_walls`, a box stop → 7024, the IR takeover): now.
  - **Motor power** stays a separate, open item.
- **Order:**
  1. Plan P stand list + the watchdog (stand).
  2. N3 safety: the IR takeover and the box stop (floor).
  3. `move 200` and the Plan O wizard (floor).
  4. The arc re-test (floor).
  5. The N3 square and `avoid_walls` (floor).

## 116. Pending tank checks on the floor (owner, 2026-10-21; the order of §115)
- **N3 IR takeover:** skipped. The remote could not be found; it stays pending.
- **N3 box stop - pass:** `FORWARD 100` with a box ~60 cm ahead, run with `tools/smoke/logo.py run` and recorded with `td_record.py` at 50 Hz. The program ended **7024 "Something is in the way on line 1"**. The tank drove 45.8 cm (the encoders: the mean of the left and right counts / 75.14 counts per cm) and stopped **12.9 cm from the box** (the ultrasonic `dist_mm` at the end: 128-129 mm), without touching it.
- **`move 200` with the wheel as it is - pass:** `tools/smoke/move.py 200 --speed 40`. The bridge counted 198.0 cm at the stop and 200.2 cm after the roll-on, heading change 0.0° (15040 counts at `counts_per_m` 7514). **Measured by the owner with a tape, from the start mark to the front edge: 200 cm, 1 cm to the right of the line.** So `track_balance` 19 ‰ and `counts_per_m` 7514 stay as they are (§115).
- **Plan O wizard - pass:** Settings → Tune → DRIVE 1 m on the phone; the owner measured 100 cm with a tape, the wizard showed **7514**, SAVE asked for the tank's button, and the bridge's `calib` reply afterwards: `counts_per_m` 7514 (read with `move.py`'s `Session` over WebSocket). The learned roll-on, reset in §114, now reads 22 mm (2 readings from 6 moves watched).
- **Plan L arc re-test with the wheel as it is - pass, all four within ±5 cm** (closes the deferred arc acceptance of §71):
  - **Method as §71:** the owner marked C, the arc centre, 51 cm out from the outer edge of the track on the arc's side (60 cm from the tank's centre; 91 cm / 100 cm for R 100). They measured C → that track's outer edge before and after each 90° arc. Each arc was sent with `tools/smoke/turn.py ±90 --radius R --speed 40`.
  - **Results:**

    | Arc | C → track edge | Heading (owner) | Gyro | Encoder estimate |
    |---|---|---|---|---|
    | Right R 60 | 51 → **51 cm** | ~90° | −95.8° | x 60.7 y −60.9 |
    | Left R 60 | 51 → **54 cm** (3 out) | ~90° | +92.5° | x 62.4 y 62.4 |
    | Right R 100 | 91 → **88 cm** (3 in) | ~90° | −92.1° | x 100.8 y −101.1 |
    | Left R 100 | 91 → **92 cm** (1 out) | — | +90.9° | x 108.2 y 108.2 |

  - **Before (§71, R 60):** left 6 cm outside, right 10 cm inside.
  - **The encoder estimate is not a path measure:** it said 8 cm outside for the left R 100 where the tape said 1 cm. It cannot see sideways slide (§71); the tape is the judge. No arc correction is needed (§115).
- **N3 square back to its start (`REPEAT 4 [FORWARD 50 RIGHT 90]`):** finished.
  - **The gyro** (`td` yaw, 50 Hz, relative to the first row) turned the four corners −90.4°, −90.5°, −89.7°, −89.9° and ended at **+0.1°**.
  - **The owner's tape:** the front edge 3 cm ahead of its mark, the left track's edge 4 cm right of its mark, and the tank visibly **facing right**.
  - **From the owner's photo:** the tracks against the floor's straight inlay strip are about 20 px closer at the rear than the front over a ~330 px track, so **~3–4° to the tank's right** (estimate; the photo is slightly oblique).
  - **Finding: the gyro under-reads by about 1 %.** The tank really turns ~91° when the gyro says 90°. The turn controller stops where the gyro says, so the error is the gyro's scale, not the turn ending; the MPU6050's factory scale tolerance is about ±3 %. The R18.7 square's "0.9°" (§114) was gyro-measured, so it was probably about 4° in reality.
  - **Next (owner: go):** measure the scale with 4 full spins (1440° by the gyro) against the strip, left and right. Then a bridge-side gyro scale setting (LLD revision first; the Uno is 96 % full).
- **Gyro scale measured with 4-turn spins (the owner's photos, straight down, the tank lined up with the floor's inlay strip):**
  - **Method:**
    - The owner lined the tank's right track along the strip, its rear against the crossing strip, and took a start photo.
    - Two 720° spins were sent with `tools/smoke/turn.py ±720 --speed 40`; 720° is the protocol's limit per turn, and a 1440° turn is refused unanswered.
    - The owner took an end photo; the tank's angle to the same strip was read from the photo.
    - The phone was held at a different angle for the end photos, so the angle was always read against the strip, never the picture's edges.
  - **Left:** the gyro summed 719.9° + 720.2° = 1440.1°. The end photo: the strip at ~33° from the picture's vertical, the tracks ~6-7° the other way, so **~39° further left**: really ~1479°, **the gyro ~2.7 % short**. The owner's eye said ~45°.
  - **Right:** the gyro summed 719.7° + 719.4° = 1439.1°. The end photo: the strip at ~34° below the horizontal, the tank ~6° below, so **~28° further right**: really ~1467°, **~1.9 % short**.
  - **Reading:** both directions under-read, so this is the gyro's scale: **~2.3 % on average, scale ≈ 1.023**, inside the MPU6050's ±3 % tolerance. The left / right gap (39° vs 28°) is within the photo-reading error (about ±5° each, slanted photos); a small motion offset cannot be ruled out. The square's 3-4° estimate above was rougher still.
  - **Effects:** a Logo `RIGHT 90` really turns ~92°, a square ends ~8° off, and the AI map would bend.
  - **Decision (owner: "yes write R19 for option a"):** correct it on the bridge, where the Uno's heading arrives (bridge LLD R19), not in the Uno (96 % full, USB-only updates).

## 117. Plan R2 - the gyro scale on the floor (owner, 2026-10-22)
- **Method:** the bridge was flashed with R19 over WiFi. The scale was saved with `tools/smoke/move.py --gyro-scale N`, confirmed with the tank's button, and read back from the `calib` reply. Then, as in §116: the tank was lined up with the floor's inlay strip, two `turn.py ±720 --speed 40` spins were run, and the owner took start / end photos from straight above. The angle was read against the strip and the owner judged it by eye.
- **Scale steps** (degrees too far over 4 turns):

  | gyro_scale | Left | Right | Notes |
  |---|---|---|---|
  | 10000 (none, §116) | ~39° | ~28° | |
  | 10230 | ~15° | ~10–15° | both still too far: the scale was too low |
  | 10330 | slightly too little | — | owner: "almost there, reduce by half percent" |
  | 10280 | — | ~3–5° too far | owner: the first 720 almost perfect, the second a bit over |
  | **10310** | — | — | **kept**: between left (wants < 10330) and right (wants > 10280) |

  - At 10280 / 10330 left and right differ by about 0.1-0.3 %, a small fixed gyro error while turning that one scale cannot remove. It is below the ±1° a single turn ending varies by.
  - The scale that fits this tank (**×1.031**) is above §116's photo estimate (×1.023): the first photos were read at changing phone angles. A higher scale makes the tank turn less, because the bridge counts the turn as bigger and stops sooner.
- **Logo square** (`REPEAT 4 [FORWARD 50 RIGHT 90]`, 10310, recorded at 50 Hz): finished.
  - The corrected gyro turned the corners 91.3°, 90.9°, 90.5°, 91.6° and ended 4.3° right. The ~1° per corner is the R18 turn coast re-learning after the scale change (the corrected rate reads ~3 % higher), shrinking corner by corner.
  - **The owner: "almost straight", the end 1.5 cm to the right of the start mark.** Before R19 (§116) it ended 3 cm ahead, 4 cm right, visibly facing right.
- **Saved on the tank:** `gyro_scale` 10310 (`cq_motion` NVS).
- **Owner (2026-10-22): skip the N3 IR takeover check** (no remote at hand). Still to do from §115: `avoid_walls` with a box (floor), Plan P's R15.11 stand list and the `CQ_WDT_TEST` watchdog check.

## 118. `GO` and `HOLD` - driving on until something happens (owner, 2026-10-22)
- **Seen on the floor:** `avoid_walls` drove around without bumping and turned away from every wall (the closest the sensor read was 3.2 cm; two obstacle turns in 40 s). But "power delivery was not smooth and it seemed in a cycle" (owner). Each `FORWARD 20` is a separate move: it speeds up, drives 20 cm, stops, then the program checks `BLOCKED?`. Tank Logo v1 has no word that keeps driving.
- **Options discussed:**
  - (a) a longer step in the example;
  - (b) a continuous-drive word;
  - (c) leave smooth driving to the AI drive module.
- **Owner: (b)** — "a go word is a good addition for the tank".
- **Decisions:**
  - `GO` drives straight forward only (no `GO BACK`: the sensor looks forward).
  - A new **`HOLD`** stops the tank while the program goes on; `STOP` still ends everything. The owner chose the name HOLD over HALT.
- **Owner's direction for the AI words:** "drive forward till you find a ball or see people". `GO … WAIT UNTIL SEE? "ball … HOLD` covers this without a motion word per thing; AI words stay questions (`SEE?`, `HOWMANY`).
- **Safety:** `GO` is refreshed at least every 0.3 s by whoever runs the program (the tank's runner, or the AI engine over WiFi), else the tank stops. That is the manual-driving rule; no new rule.
- **Written as Spec 5 Revision 3** (owner: "yes", 2026-10-22). Next: the Tank Logo LLD revision, then the plan.
- **LLD approved (owner: "yes", 2026-10-22):** Tank Logo LLD §22 and bridge LLD R20.
  - A GO ends at once when the obstacle brake stops it.
  - The Uno's heading hold keeps it straight (as MOVE does).
  - The AI engine's `go` / `hold` messages wait for its Logo runner.

## 119. Plan N5 - `GO` and `HOLD` on the floor (owner, 2026-10-22)
- **Method:** the bridge was flashed with Plan N5 over WiFi. Programs were run with `tools/smoke/logo.py run` and recorded with `td_record.py` at 50 Hz. The distances are the encoders' mean count / 75.17 counts per cm; the distance ahead is the ultrasonic `dist_mm`.
- **`GO  WAIT UNTIL DISTANCE < 30  HOLD  BEEP`**, box ~1 m ahead: **pass.** The tank drove 72.3 cm in 3.4 s in one smooth run, the power went off at 28.8 cm from the box, and it glided to a stop at 25.0 cm, beeped and finished. The owner confirmed.
- **`FOREVER [ GO  WAIT UNTIL BLOCKED?  BACK 10  RIGHT 90 ]`**, 40 s in the `avoid_walls` room (§118): **the smooth drive works.**
  - 5 rounds, with straight runs of 2.3 s, 4.3 s and 10.1 s without stopping, and pauses only at the walls. The 20 cm stop-start cycle of §118 is gone.
  - Around 25 s the Uno's own slow-down (obstacle within 50 cm) briefly lowered the power, as designed.
- **Found: stuck against a table leg the sensor could not see** (owner: "a track hit the table leg and the tank stayed straight"). From 26.8 s to 31.5 s:
  - the heading stayed at −176.5° and the distance ahead at ~43 cm;
  - the left encoder ran ~1750 counts/s (the track slipping) while the right one barely moved;
  - the Uno's heading hold drove the left track at ~60 % (PWM ~195) and the right one at 0.
  - **Nothing noticed:** the no-progress rule averages the two tracks (the slipping one looks like progress), and the Uno's stall check sees a turning track. The tank got free only when the leg came into view at 3.9 cm.
  - `FORWARD` has the same gap. **To design** (owner: "do it"): "pushing but not moving" (no turn on the gyro, no change in the distance ahead, the tracks disagreeing) for ~1.5 s → blocked.
- **The `/logo` page check** (the word help and the dashed preview) is still to do by the owner.
- **Owner: "yes" (2026-10-22)** — the stuck-against-the-side fix is written as bridge LLD R21 (draft): "pushing but not moving". The tracks' speed difference should turn the tank; if the gyro does not see it for 1.5 s, the drive ends blocked.

## 120. Camera servos re-mounted at 90° (owner, 2026-10-23)
- **Found by the owner:** the pan and tilt servo horns had been mounted wrong. The angles in firmware were right: home = 90° for both (`CamLite::kHome` 900, a 1.47 ms pulse).
- **Re-mounted** with both servos driven to 90° first; the Uno's telemetry read `pan 90.0, tilt 90.0`.
- **Notes:**
  - A hobby servo has no spring and no "natural" middle: unpowered, it stays where it was last driven, held only by gear friction. The Uno releases both servos 2 s after they stop (spec 02 §D5.4), so a shaft turned by hand after that is no longer at the commanded angle.
  - The Q0 tilt estimate at home (4-9° down, §109) may have included this mounting error. The laser-level horizon check of the map work will measure it again.

## 121. Plan R3 - pushing but not moving, on the floor (owner, 2026-10-23)
- **Method:** the bridge was flashed with Plan R3 (bridge LLD R21). Runs used `tools/smoke/logo.py run` / `move.py` with `td_record.py` at 50 Hz. Track speeds are encoder counts per s over 0.5 s windows; the expected turn is (right − left) ÷ 75.17 counts/cm ÷ 19 cm × 57.3; the gyro is the `td` `rate` column.
- **Table leg beside a track, out of the sensor's view** (`FOREVER [ GO WAIT UNTIL BLOCKED? BACK 10 RIGHT 90 ]`): **pass.**
  - The first try met obstacles in front instead (stops at 15.7 and 15.3 cm by the existing near-obstacle rule; the tracks stayed equal).
  - The second try caught the leg with a track at ~4.3 s: the left track ran 1300-1900 counts/s, the right 175-620, the gyro −17…+5 °/s against 60-66 °/s expected.
  - **The GO ended blocked at 6.3 s, ~2 s after contact.** The distance ahead stayed ~44 cm and there was no obstacle flag, so only R21 could end it. Then it backed off 10 cm and turned right. Before R21 (§119) it pushed for 4.7 s.
  - It then drove 8.8 s on open floor with no false stop.
- **`move.py 200` on open floor:** done (198.0 cm at the stop, 200.4 cm after the roll-on, heading −0.1°). Owner's tape: 2 m, ~1.5 cm right. Unchanged from §116; no false "blocked".
- **Split surface** (the right track climbing onto a rug, `GO WAIT 3 HOLD`; the final review's risk I1): **finished, no false blocked.** 63 cm in 3 s; the tracks stayed within 2 % (≤ 1.1 °/s expected). The guard I1 suggested is not needed for this rug.

## 122. Plan P's tank checks, done (owner, 2026-10-23)
- **Watchdog (`CQ_WDT_TEST`), nothing moves:** pass.
  - A test build (`PLATFORMIO_BUILD_FLAGS="-DCQ_WDT_TEST"`, OTA) blocks the loop for 4 s once, 60 s after boot.
  - `/info` before: boot count 273, reason `software`. The bridge went silent at ~60 s and came back as **boot 274, reason `task_wdt`**.
  - The normal build was flashed back (boot 275, `software`). There was no restart afterwards: still boot 275 at 441 s and at the 10-minute check (below).
- **Stand list (bridge LLD R15.11; the owner on the phone, tracks off the ground):** all **pass**.
  1. drive stick;
  2. STOP;
  3. STOP from a second device (held until the stick is released, with its Log row);
  4. camera stick, HOME, LOCK;
  5. a sound while a camera HOME waits (both answered, no BUSY);
  6. a tank-button confirmation of a setting;
  7. the WiFi double press with and without a phone (jingle and blink);
  8. the Settings tabs (live sensors, self-test, camera, Log paging).
- **Floor list (a 1 m move, a 90° turn):** covered many times since, e.g. `move 200` at ±1.5 cm (§121) and the turns of §114 / §117.
- **`/logo` page for `GO` / `HOLD`** (Plan N5 Task 4 Step 4): pass. Both are in the word help, and the preview of `GO WAIT 1 HOLD RIGHT 90` draws a dashed 1 m line.
- **Plan P's tank checks are complete.** Still open from the old list: the N3 IR takeover (no remote at hand, §117).
- **Motor power: parked (owner, 2026-10-23).**
  - The motors' low-speed weakness (deadband PWM ~90-110; the slowest smooth spin ~65 °/s) no longer limits the tank: turns end within ~1°, the 4-turn spins within a few degrees, the Logo square closes within 1.5 cm.
  - Revisit only if the AI drive module needs slow, precise approaches. The options then: a higher gear ratio, less track friction, start-up kick pulses on the Uno (little room left).

## 123. The calibration plan (Spec 7 phase 2) - decisions (owner, 2026-10-23)
- **Lens:** a 9 × 6 checkerboard shown full-screen on the laptop; the owner measures one square with a ruler and types it in, and holds the tank's camera toward the screen in ~20 poses. No printout needed; the screen is flat.
- **Mount:** measured again after the servo re-mounting (§120): the lens height and its position on the tank, typed in, then checked by tape marks at 50 / 100 cm on the floor (within 2 cm). **Plus the laser level:** a horizontal line on a wall at exactly the lens height is the horizon; its pixel row gives the tilt at the servo's centre directly (§111).
- **Picture size:** QVGA (320 × 240), the driving size (§109). VGA only if needed later.
- **Driving tilt:** once the lens is calibrated, the tool measures the blind zone and what is in view at a few tilts. The owner decides the driving tilt from those numbers (the §109 open decision).

## 124. A camera-angle command on the bridge (owner, 2026-10-23)
- **Need:** the calibration tool (servo step, tilt study) and later module 2 must set exact camera angles. Pages could only move the camera with the stick or send it home; exact angles existed only inside the bridge for Logo's `LOOK`.
- **Options:**
  - (a) the tool runs tiny `LOOK` programs (no firmware change);
  - (b) a real bridge command.
- **Owner: "b is the correct solution — discuss before any implementation."**
- **Agreed (owner: "yes all three as recommended"):**
  1. degrees from the centre, right / up = +, like `LOOK`;
  2. the camera stick's permission rule (only the driver while someone drives, anyone when nobody does; never takes ownership);
  3. **a tilt outside −20…+60° is refused at the bridge** ("so one knows the limit"), as is a pan outside ±90°, with the limits in the message.
- **Written as bridge LLD R22 (draft).** The calibration plan (Spec 7 phase 2, §123) builds on it.
- **R22 approved (owner: "yes, fold it into the calibration plan", 2026-10-23):** `cam_set` becomes the first task of the calibration plan (Plan Q2).

## 125. The camera's pan is 5° off centre (owner, 2026-10-23)
- **Found during the calibration session:** at `cam_set` pan 0 (servo 90°) the camera did not look dead ahead. The owner steered it with `cam_set` +2°, +4°, +5° and judged **+5° (servo 85°) dead ahead.**
- **Why not re-seat the horn:** the servo's splines step about 14° per tooth, so 5° cannot be fixed by moving the horn.
- **Owner: "do d now then we will do b":**
  - **now (d):** the AI calibration carries it. The servo step fits `pan_map` from the laser level's vertical line straight ahead, so the offset is in `pan_map`'s offset. No firmware change. The phone driver's view at HOME stays 5° off until (b).
  - **next (b):** a pan trim on the Uno (a saved "camera centre" setting), so HOME, the stick, `LOOK` and `cam_set` all treat the true centre as 0. Design first; the Uno's flash is at 96 %.

## 126. The driving tilt: 15° down (owner, 2026-10-23)
- **The §109 open decision.** After the lens and mount calibration (§125, Plan Q2), the tilt study (`cq-calibrate study`, with the saved `config/calibration.yaml`) gave, for each tilt from the centre:

  | Tilt | Blind ahead | Blind at the picture's edge | Floor reaches | Walls in view |
  |---|---|---|---|---|
  | 0° | 21.5 cm | 23.0 cm | the horizon | yes |
  | −5° | 17.2 cm | 18.1 cm | the horizon | yes |
  | −10° | 13.7 cm | 14.3 cm | the horizon | yes |
  | −15° | 10.8 cm | 11.2 cm | the horizon | yes |
  | −20° | 8.3 cm | 8.5 cm | the horizon | yes |
  | −25° | 6.0 cm | 6.2 cm | the horizon | yes |
  | −30° | 4.0 cm | 4.1 cm | the horizon | yes |

- **How it was worked out:**
  - "Blind" is the nearest floor point in view, measured from the tracks' front (13 cm ahead of the tank's centre). It comes from the calibrated camera (fx 182.5, distortion, height 17.8 cm, lens 8.5 cm ahead, mount tilt −0.15°), with no servo map yet (`tilt_map` 1, 0).
  - "Floor reaches the horizon" means the top of the picture is still above level, so the floor runs to the far walls.
  - The height the camera sees at 2 m (rough, from the vertical half-view of about 33°): 0° ~1.5 m, −10° ~1.0 m, −15° ~0.8 m, −20° ~0.6 m, −30° ~0.3 m.
- **Options discussed:**
  - −10° keeps people in view;
  - −15° gives more floor;
  - −20° and below gain only a few centimetres. The ultrasonic covers that close range, and the top of the view falls to a few degrees above level.
- **Owner: "chose what will be best for navigation" → −15°.**
  - The map is built from the floor, and −15° gives the most floor pixels near and mid-range while the horizon stays in view, so far obstacles are still seen.
  - Anything low enough to block the ~20 cm tall tank is in view at any of these tilts.
- **Not fixed for ever.** Module 2 can look up with `cam_set` when a task needs it, e.g. a later "see people" word.

## 127. Camera calibration results (Plan Q2 tank session, 2026-10-23)
**What calibration means here:** the AI turns a pixel into a point on the floor. To do that it needs:
- the lens (how wide it sees and how it bends straight lines);
- where the camera sits on the tank;
- which way the servos point it.

All the numbers below are for QVGA (320 × 240), the picture size the map uses.

- **Lens:**
  - **How:** a 9 × 6 checkerboard filled the laptop screen. The owner measured one square: 20 mm. The laptop stayed still in front of the tank, and the tool swept the camera with `cam_set` (pan 5 ± 12°, tilt ± 9°), so every view came at a different angle. Corners were found in **35 of 35 views**. OpenCV `calibrateCamera` gave the fit.
  - **Fit error:** 0.170 px rms (accept < 0.5).
  - **Result:** fx 182.5, fy 181.8 px, so the camera sees **about 82° across**. That is wider than the 66° assumed in §109.
  - **Check:** OpenCV `solvePnP` put the screen 42.9 cm from the lens; the owner's tape said 42.5 cm.
- **Mount (owner's tape):**
  - lens 17.8 cm above the floor;
  - lens 8.5 cm ahead of the tank's centre, on the centre line;
  - tracks' front 13 cm ahead of the centre, so the tracks reach 4.5 cm past the lens.
- **Mount tilt (`tilt0_deg` −0.15°):**
  - **Planned:** a laser line on the wall at lens height. There is no laser level yet.
  - **Instead:** tape marks on the floor straight ahead at 50 cm and 100 cm. The owner clicked them on a VGA picture shown large (VGA halved matches QVGA, correlation 0.995). The tilt was fitted to those two marks.
  - **Result:** the marks come out at 48.9 cm and 98.8 cm. Sideways they were 8-10 cm off; the owner said the clicks were not on the marks' centres, so that was accepted as click error.
  - **The tilt is about 0°:** the re-mounted servo at 90° holds the camera level.
- **Pan:** −5° offset in `pan_map`, judged by eye at `cam_set` +5° (§125).
- **Tilt map:** 1:1 with no offset, assumed. **Still to do:** the servo step with the laser level (`pan_map` / `tilt_map` from the line) when the laser turns up.
- **Fixes found on the tank:**
  - the checkerboard picture was not written when its folder was missing;
  - the corners of the picture had no floor point (the undistortion did not settle) → Newton's method.
  - Both were test-first (AI engine LLD §13).
- **Tilt study and the driving tilt:** §126 (15° down).
- **Session notes:**
  - the tool refuses a VGA picture. `camera_set` needs `"QVGA"` in upper case; a lower-case value is refused as `INVALID_COMMAND`.
  - The camera was set back to VGA afterwards.
  - The pictures were deleted after the numbers were taken (they show the home).

## 128. Camera centre on the Uno: the design (owner, 2026-10-23)
- **The §125 (b) follow-up.** The owner approved the design ("yes"):
  1. **The trim lives on the Uno.** The Uno sends the camera home by itself (HOME, the IR HOME key, the stick let go), so a bridge-only trim would miss those. It uses the protocol's existing `pan_trim` / `tilt_trim` settings (ids 27 and 28). The Mega firmware already uses them; the Uno Lite gains them. No protocol change.
  2. **Pan and tilt both.** Tilt measures about 0 today; the laser may say otherwise.
  3. **The tank reports the corrected angle.** Telemetry 90° = truly straight ahead, so the AI calibration's `pan_map` goes back to (1, 0) once the trim is saved.
  4. **Set by eye on the Settings page,** Camera card: ◀ ▶ ▲ ▼ in 0.5° steps over the live picture, then Save.
  5. **Limits:** ±30°, the setting's range. The servo's 0–180° stop takes up to the trim off one end.
- **Detail settled while writing the LLDs:**
  - a **step is a "try"**: it changes the Uno's RAM only and needs no button, because it only moves the camera and a restart forgets it;
  - **Save** is button-confirmed like `track_balance`, and the Uno then saves its whole block, tilt trim included.
- **Uno flash:** budget ≤ 200 B (31 144 B / 96.6 % before).
- **Written as:** Uno Lite LLD §22 and bridge LLD R23 — **approved (owner: "seems good", 2026-10-23).** Next: the plan (Plan S).

## 129. Camera centre on the tank (Plan S, 2026-10-23)
- **What was done:** the Uno Lite now keeps a saved camera centre (`pan_trim` / `tilt_trim`, Uno Lite LLD §22), and the Settings page's Camera card sets it by eye (bridge LLD R23). This closes §125 (b).
- **How it was set:**
  - The bridge was flashed over WiFi. The Uno was flashed over USB from the Linux machine (avrdude, `/dev/ttyUSB0`). The first try failed with "not in sync" while S1 was in the run position; the second wrote and verified 31 376 B.
  - The owner stepped ▶ on the phone until the picture looked dead ahead: **pan −5.0°**, the same as the `cam_set` +5° found in §125. Tilt stayed 0. Saved with the tank's button.
- **How it was checked:**
  - after a power cycle the Uno reads back −50 / 0 (saved in EEPROM);
  - the owner saw no jump at power-on;
  - dead ahead at rest, after HOME, after the stick is let go, and after `cam_set 30 0` → `cam_set 0 0` from the laptop.
  - Telemetry reports 90° for dead ahead, the logical angle.
- **Skipped on the tank (owner: "skip it"):** a try refused while another client drives. Holding the drive stick can move the tracks; the bridge host test covers it.
- **The AI calibration:** `pan_map` back to (1, 0), because the trim now carries the 5° (AI engine LLD §13). `tilt_map` (1, 0) and `tilt0_deg` −0.15 are unchanged (no tilt trim).
- **Final review:** no Critical. One Important (on the page, quick refused steps) and six Minor findings, all fixed test-first (bridge LLD R23.5, Uno Lite LLD §22.1). The Uno costs +232 B (budget 200 B; 880 B free).

## 130. Servo gains from a laser cross line (owner, 2026-10-23)
- **Why:** the map needs the camera's real angle for each commanded angle. Cheap servos often turn 5–10 % more or less than asked. Until now `tilt_map` / `pan_map` were assumed 1:1.
- **Why not the planned laser step (AI engine LLD §8):** it needs the horizontal line at exactly the lens height. The owner has no stand for that ("too complicated"). **Settled:** a line a few cm off is fine, because a gain only uses the *change* between pictures. The line's height and direction shift only the offset, which is taken from elsewhere: tilt0 −0.15° from the tape marks (§127), the pan centre by eye (§129).
- **Setup:** the owner's laser level (a **green** cross line) on a wall in front of the tank, the horizontal line roughly at lens height, the vertical line ~22° right of straight ahead (the laser stood off to one side).
  - The green line is so bright it burns out to near-white (1–2 px), so the tool's red finder saw nothing. A session script found the lines by **brightness** instead: line ~128 against the wall's ~55.
- **How it was measured** (session script `laser_sweep.py`, QVGA, `cam_set`, 1.5 s settle, the 3rd picture):
  - tilt 8 commands, +15…−20° at pan 0: the horizontal line's row → angle (`horizon_tilt_deg`);
  - pan 11 commands, −10…+40° at tilt 0: the vertical line's column → angle (`pan_from_col_deg`);
  - a straight-line fit for each;
  - run twice, sweeping in both directions.

  | | sweep down / right | sweep up / left | result |
  |---|---|---|---|
  | tilt gain (real ° per commanded °) | 0.919 | 0.903 | **0.91** |
  | tilt offset | +1.07° | −0.57° | slack **±0.8°** |
  | pan gain | 0.940 | 0.945 | **0.94** |
  | pan offset (only where the laser stood) | −21.08° | −21.83° | slack **±0.4°** |

  - Largest leftover error per fit: 0.7–1.2°, mostly the slack.
- **Saved** in `ai-engine/config/calibration.yaml`: `tilt_map` (0.91, 0), `pan_map` (0.94, 0); `tilt0_deg` −0.15 unchanged.
- **What it changes:** a commanded −15° (the driving tilt, §126) is really −13.8°, so the blind zone ahead is 11.5 cm (was 10.8 cm with 1:1). At 0°: 21.6 cm.
- **Open for module 2 (drive) — the servo slack:** the tilt lands ~0.8° higher when it arrives from above than from below (pan ~0.4°). No gain fixes that.
  - Possible fixes: always reach the driving tilt from the same side (e.g. a small overshoot down, then back up), or use the measured direction.
  - At −15° tilt, 0.8° is ~8 % of the distance to a floor point 1 m away.
- **Next (small plan):** make `cq-calibrate servos` do this itself: find a line of any colour (brightness), keep the saved tilt0 and centre (gains only), sweep both ways, and prompt "the line roughly at lens height, ±5 cm". The session scripts stay local (scratchpad).
- The picture taken to find the lines was deleted after the numbers were written down. The camera was set back to VGA.

## 131. `cq-calibrate servos` does the §130 measurement itself (Plan T, 2026-10-23)
- **What:** the tool's servo step now works the way the session script did (AI engine LLD §8 amendment):
  - a laser cross line of **any colour**, burnt-out white included;
  - placed **roughly** at lens height (±5 cm) and roughly straight ahead;
  - **both ways**, **gains only**: tilt0 and the camera centre are kept;
  - the slack printed with its direction.
- **Final review:** no Critical. Three Important, all in the line finder:
  - the floor hid the line at low tilts;
  - a 1-px burnt-out line barely passed;
  - a bright strip could be taken for the line.
  - These and the eight Minors were fixed test-first (LLD §8 "As built"). AI engine 83/83 tests.
- **Not run on the tank:** the owner skipped it, because the calibration is already done (§130: tilt 0.91, pan 0.94, saved). If the servos are changed or re-mounted, run `cq-calibrate servos` with the laser.

## 132. The pose filter: the tank's heading plus the encoders (owner, 2026-10-23)
- **Map phase 3 (Spec 7 §9).** The filter answers about 50 times a second where the tank is, which way it faces and how fast it moves. It only watches; it never drives.
- **Owner: "yes all as recommended":**
  1. **Heading:** the tank's corrected heading from `td`. The Uno already re-learns the gyro bias at rest, and the bridge already applies the gyro scale (×1.031), so a second bias estimate would fight them. The engine unwraps it and starts the room at 0°.
  2. **Distance:** the mean of the two encoders ÷ `counts_per_m` (7514, read from the bridge at connect). The direction comes from each track's PWM output; while coasting, the last direction is kept. A pivot gives about zero.
  3. **A stalled track adds no distance.** Pushing without a stall flag can still over-count; that's accepted until the camera map gives a second opinion.
  4. **Uncertainty:** a simple "how far off could we be" number: 3 % of the distance and 1° per 360°. A full Kalman filter comes with a second position source (wall markers, later).
  5. **Restarts:** an Uno or bridge restart, or a gap over 0.5 s, re-anchors the counts and the heading. The pose keeps x, y and θ and doesn't jump.
  6. **Check:** host tests, then the 50 cm Logo square and a 2 m out-and-back, recorded and replayed, against the tape. Targets: ≤ 3 % of the distance, ≤ 3° per 360°.
- **Written as AI engine LLD §14** (draft; replaces §5.2).

## 133. The pose filter is built (Plan U, 2026-10-23)
- **What:** AI engine LLD §14 as built.
  - The laptop knows where the tank is, which way it faces and how fast it moves, 50 times a second, from the tank's corrected heading and the encoders.
  - **`cq-pose <recording>`** replays a recording and says where the tank ended, for the floor check.
  - It only watches and never drives.
- **Found while drafting:** a sample's encoder counts happened under the *previous* sample's motor output. With the new one's, every change of direction (a square's corner) lost a step.
- **Final review:** no Critical. Two Important, both fixed test-first:
  - a bridge restart broke the speed and the 2 s history;
  - a WiFi pause over 0.5 s threw away the turn made in it.
  - **Ruling:** the heading is kept across such a pause, because the tank's heading is absolute; only the distance is unknown. This changes LLD §14's "re-anchor" wording for gaps.
  - Five Minors also fixed or noted. AI engine 110 tests.
- **Floor check postponed to 2026-10-24** (owner: "we will test tomorrow"):
  - the Logo 50 cm square and `FORWARD 200 RIGHT 180 FORWARD 200`, recorded with `cq-record` and replayed with `cq-pose`, against the tape;
  - targets: square ≤ 6 cm, out-and-back ≤ 12 cm, heading ≤ 3° per 360°.

## 134. Phase 4 design: things in the room (owner, 2026-10-23)
- **What:** for each picture the AI finds things (person, ball, chair, cat, …) and works out where each one stands in the room. It keeps a list that the camera can look away from (a ball stays ≥ 10 s). Later the drive module and Logo words ("drive until you see a ball") read it.
- **Owner: "yes all as recommended":**
  1. **Detector:** YOLO26n at QVGA on the Neural Engine (CoreML, ~4 ms, §109). The model is exported once by a setup script and kept out of git. At run time only Apple's CoreML runtime and our own pre- and post-processing are used (the model needs no extra filtering step).
  2. **Where a thing is:** the bottom middle of its box is where it touches the floor (the floor trick).
     - Only for things that stand on the floor; table things (cup, bottle) are left out.
     - A box cut by the picture's bottom edge gets a direction but no distance.
  3. **Tracking:** matched in room positions (the same class, near the prediction). No image tracker unless recordings show swaps.
  4. **Pictures skipped:** turning faster than 45°/s, the camera moving, or no pose at the capture time. Pan and tilt come from the telemetry at the capture time.
  5. **Shown and printed:** the live view (the picture with boxes; a top-down plan with the path and the things) and `cq-objects <recording>`.
  6. **Checked:** host tests with a fake detector; on the floor, a ball at 50 cm, 1 m and 2 m (≤ 5 cm to 1 m, ≤ 15 cm at 2 m), and the ball remembered after 12 s away.
- **Written as AI engine LLD §15** (draft).

## 135. Arduino UNO R4 Minima reviewed - not used (owner, 2026-10-23)
- **Why it came up:** the Uno Lite is at 97 % flash (31 376 / 32 256 B, 880 B free) and its settings buffer is full (31 / 32 B). The R4 Minima has the same shape, 256 KB flash, 32 KB RAM, a 48 MHz Cortex-M4 and USB separate from D0 / D1 (no S1 flipping), so it could run the full firmware.
- **Owner's condition:** every pin the shield uses must do the same job, because the shield's mapping can't change (no rework, §30). Otherwise stay as is.
- **The research** (Arduino's MINIMA pin file `variants/MINIMA/pinmux.inc` + `variant.cpp`, the RA4M1 datasheet, Arduino's docs and forum):
  - ✓ D1 → ESP32 (`Serial1` on SCI2), D5 / D6 hardware PWM, D3 / D7 / D8 / D13 digital, D12 its own interrupt (IRQ3), A2 its own interrupt (IRQ7), D10 / D11 servos (Servo library), A3 analog, A4 / A5 I2C (IIC1).
  - ❌ **D0 ← ESP32 TX:** an RA4M1 input needs ≥ 0.8 × VCC = **4.0 V** for a "high" on a 5 V board; the ESP32 sends 3.3 V. The ATmega328P needs only 0.6 × VCC = 3.0 V, which is why the Uno works. A forum report says the shield has no level shifting on that line. The fix (a level shifter) is shield rework, which is not allowed. Running out of spec on the safety link is not acceptable.
  - ⚠ D9 (IR) has no interrupt (timer sampling, as the Mega build does); A1 shares IRQ6 with D0 (a forum user saw D15 count by itself; timer sampling); the WS2812 library failed Arduino's own R4 hardware test; GPIO is limited to **8 mA per pin** (Uno 20 mA), a risk if the shield drives the buzzer straight from A0.
  - ⚠ Power: VIN 6–24 V vs the 2S battery's 6.0–8.4 V; the 5 V regulator's current is not published.
- **Decision (owner, on the research): stay with the Uno R3 as is.** The bigger board remains the planned Mega 2560 full firmware on our own base board (§30, §43).

## 136. The camera's motion is not smooth: measured, and the fix goes on the Uno (owner, 2026-10-23)
- **Owner:** "it's not jitter, just the movement doesn't feel smooth like what we got from an RC transmitter."
- **Measured on the stand:**
  - `servo_record.py` (session script) recorded `td.pan` / `tilt` at 50 Hz for 30 s while the owner moved the phone's camera stick slowly, then quickly: 1350 of 1500 samples.
  - **Slow moves are stop-and-go** (`M..M..M.M.M.....M`): 151 pauses of 1–4 ticks inside the motion. Steps come in 0.9° multiples, the stick's whole percents, arriving ~15–25 times a second.
  - **Fast moves are capped at 2.4° per tick** with hard starts and stops: 155 of the 389 moving steps.
- **Options discussed:**
  - (a) the phone sends faster and finer (a protocol change; WiFi bunching remains);
  - (b) the bridge smooths and re-sends at 50 Hz (more serial traffic, bridge code; the IR remote and HOME don't benefit);
  - (c) **the Uno smooths at its 50 Hz servo loop:** a target follow (a quarter of the gap per tick) plus a speed cap and an acceleration limit. That's the standard method, as RC "servo speed" settings and our full firmware's `servo_speed` / `servo_accel` do.
- **Owner: "let's do uno"** → Uno Lite LLD §23 (draft).
- **Also found (open):** while the phone was using the stick and its video, **the recorder's WebSocket was dropped 9 times in 30 s** (none with the phone idle). The AI engine is such a second client, so the cause (the bridge closing a slow client? WiFi load from the video) must be looked at before phase 4's live tests.

## 137. Smooth camera motion, as built (Plan W, 2026-10-24)
- **First stand check (one stage, Uno Lite LLD §23):**
  - The 30 s stick recording (`servo_record.py`, `td.pan` at 50 Hz): **pauses inside the motion 145 → 14**, median step 1.8° → 0.5°. The stop-and-go was gone.
  - Owner: "it is good but i see jitter on pan" → "the whole setup shakes while panning".
- **How it was traced:**
  - The commanded pan never reversed tick to tick and was exactly constant whenever the stick was still, so the Uno wasn't asking for a wobble.
  - Sweeps from the laptop (`pan_sweep.py`: ±60° at 120 / 60 / 30°/s, targets sent 20 times a second) → the owner saw **the most shaking at 60°/s**.
  - The 60°/s recording showed the speed **pulsing every 5 ticks** (0.9 / 1.2 / 1.2 / 1.5 / 1.2° per tick): the target updates (every 50 ms; the phone's stick is similar) passed through the one-stage follow as a 10 Hz push. The owner said the mount screws are tight.
- **Options simulated** (pulsing / coasting on a full-speed reversal / time to 90 % of a 30° move):
  - one stage: 1.9 / 0° / 320 ms;
  - two follow stages ¼ + ¼: 0 / 13° / 340 ms;
  - **a 5-tick average + follow: 0 / 9.6° / 320 ms**;
  - ½ + ¼: 0.9 / 5.8° / 320 ms.
  - The physics: any smoothing that hides the steps delays the camera, so a quick reversal coasts. The root is the stick's 15–25 updates a second in 0.9° steps.
- **Owner: "add a second stage" → the 5-tick average** (budget 300 B approved): 31 602 B, +226 B.
- **Second stand check:** the 60°/s cruise is a steady +1.2° per tick (spread **0.19° → 0.07°**). Owner: **"it's as good as it could get, i think it's due to the weight."**
- **Why the rest is mechanical** (from the owner's photo of the head, the common SG90 pan/tilt kit):
  - the pan servo turns the whole head (itself, the cradle, the tilt servo, the camera) on its own output shaft, with no bearing;
  - the shaft is near one end of the servo, so the rotating mass (~45–60 g, estimated) sits ~1–2 cm off the axis, on a ~5–6 cm tall lever;
  - each start and stop rocks it through the plastic gears' play (±0.4° on pan, §130).
  - **Later, if wanted (hardware, not the shield):** MG90S metal-gear servos (the same size and plugs), a pan base with a bearing, or balancing the camera over the pan shaft.
- **Still open:** the bridge dropped the recorder's second WebSocket 9–12 times per 30–40 s while the phone or the sweeps were busy (§136).

## 138. A better pan / tilt mechanism (owner, 2026-10-24) - open
- **Owner: "we need better pan and tilt mechanism."** The SG90 kit's pan servo carries the whole tall head on its own plastic-geared shaft (§137), and software smoothing has gone as far as it can.
- **To discuss and design later** (hardware; the shield and its servo ports stay as they are, §30):
  - an MG90S for pan only, keeping the SG90 for tilt (metal gears, a ball-bearing shaft; +4–5 g near the pan axis);
  - a pan base with its own bearing, so the servo shaft only turns the head;
  - a lower, balanced head with the camera's weight over the pan axis;
  - or a ready-made bearing pan / tilt kit for 9 g servos.
- After any change: re-check the camera centre (§129) and the servo gains (`cq-calibrate servos`, §131).

## 139. Camera improvement (parked, owner 2026-10-24) and what the phase 4 night test showed
- **Parked earlier (camera discussion, 2026-10-23):**
  - a **white-balance** setting on the Settings page's Camera card (the picture has a colour cast; §109 noted magenta in daylight, green under the room lights);
  - a **camera-clock test** (XCLK 16 or 20 MHz instead of 10 MHz, with a WiFi ping check, §57 / §76) for more pictures per second.
- **Added by the night test (Plan V Task 4):** exposure and low-light settings for dim rooms.
  - With the room lights on, the QVGA picture's median brightness was **44 / 255**.
  - YOLO's "person" score had a median of 0.0–0.08, with only 9 of 140 pictures at or above 0.35.
  - A plush (Pikachu) was seen as "fire hydrant" (0.77–0.92) up close and not at all at 2 m.
- **Also found that night:**
  - **The mount tilt was 2.7° off:** −0.15° (clicked tape marks) → **+2.55°**, fitted from the plush's box bottom at 50 cm and 1 m with the camera arriving at −15° from above (49.6 / 99.9 cm; the height fitted free came out 18.1 cm against the measured 17.8). Saved on the Plan V branch.
  - With it, a person's feet were placed at 99.5 cm from the lens against the 100 cm mark.
  - **The tilt servo's slack near 0° is larger** than the laser's ±0.8°: commanded 0 → −5 moved only 1.4° when arriving from below. The drive module must reach the driving tilt from above (§130); a better mechanism is §138.
  - **The camera doesn't sag** when its servos are released: < 0.3° over 6 s (phase correlation).
- **Order (owner): the camera improvement first** (design, then a plan), then Plan V's floor check again, in daylight.

## 140. Camera improvement: the design (owner, 2026-10-24)
- **Found while designing:** the bridge's gain limit has been wrong since §96. The OV3660 driver takes a **raw** gain (16 = 1×, up to ≈ 64×), but we sent the library's names, 1 for "4×" and 4 for "32×". So the auto gain could barely raise the picture in a dim room, which explains §139's 44 / 255.
- **Owner: "yes all as recommended, carry over old settings":**
  1. **The gain limit fixed:** normal 8× (raw 128), low light 32× (raw 512).
  2. **Low light for driving:** the higher gain plus one step brighter, **without** the sensor's night mode. Night mode (longer exposures, fewer pictures) becomes its own "Night (slow)" switch for looking around, not for driving.
  3. **White balance:** Auto / Sunny / Cloudy / Office / Home (the OV3660's presets) on the Camera card, saved on the tank.
  4. **The camera-clock test** (10 / 16 / 20 MHz: pictures per second and WiFi loss) is a measurement session in daylight; the result becomes a firmware constant.
  5. **The saved camera settings are carried over** into the new format (not reset).
- **Written as bridge LLD R24** (draft).

## 141. Camera improvement on the tank (Plan X, 2026-10-24, night)
- **How it was measured:**
  - a session script (`cam_bright.py`) set QVGA and took 20 pictures with low light off, then 20 with it on (3 s settle each);
  - it reports the median grey-level brightness (0–255) and the pictures per second from the capture stamps;
  - the same room light before and after the flash.

  | | Before (old firmware) | After (Plan X) |
  |---|---|---|
  | low light off | 87 / 255, 13.9 / s | **201 / 255, 13.9 / s** |
  | low light on | 87 / 255, 12.6 / s | **207 / 255, 13.9 / s** |

  - Before, low light changed nothing: the gain ceiling was near zero in both modes (the §96 bug).
  - After, the picture is more than twice as bright in the same light, and low light no longer costs frame rate.
  - **Night** on (the owner tried it from the card): 4.6 pictures / s, longer exposures, as designed (for looking, not driving).
- **The saved settings were carried over** across the flash: QVGA, quality 12, brightness +1, contrast +2, vflip; plus white balance auto and night off. The owner's +1 / +2 were set while the picture was too dark; they may want 0 now.
- **YOLO with the owner as the subject** (2 m; standing, then sitting with a laptop): no person found.
  - Not the light: the picture was 170–178 / 255 and sharp.
  - **Standing:** at the driving tilt the top of the view reaches only ~1 m high at 2 m (knees to waist), and legs alone aren't a "person" to YOLO from that low angle.
  - **Sitting:** ~55 × 55 px at QVGA, partly behind the laptop; YOLO26n-320's best guess was "suitcase" at 0.16.
  - **For phase 4 / module 2:** people need **a look up** (a tilt-up scan when a task needs them), or more pixels (Spec 7 §10's open QVGA / VGA question: VGA would make a person at 2 m about 110 px tall, at ~7 pictures / s, with a VGA calibration). To try in Plan V's floor check (Task 4).
- **Still to do:**
  - the white balance by eye **in daylight** (owner), a choice on the Camera card with no code;
  - the camera-clock test (§140 item 4).
- The camera was set back to VGA; the pictures and recordings were deleted.

## 142. The "dropped second WebSocket" (§136) was our scripts, not the bridge (2026-10-24)
- **Symptom (§136, §137, §141):** the session recorders' WebSocket closed 9–12 times per 30–40 s.
- **Cause:** the bridge closes any client silent for 3 s (`WsClients::silent`, `kWsSilentMs`; a deliberate rule, bridge LLD: a silent driver means a lost phone). The pages and the AI engine's `BridgeLink` ping every 1 s. The session scripts (`servo_record.py`, `cam_bright.py`) only listened, so they were closed every ~3.3 s. The phone's activity played no part: the earlier "idle phone: 0 drops" was a 2–3 s probe, shorter than the 3 s rule.
- **Measured** (`ping_test.py`, a listening client with `debug` 50 Hz):
  - never sending: **4 drops in 15 s**, 703 `td` samples;
  - pinging every 1 s: **0 drops**, 749 samples.
- **Decision:** no firmware change. The AI engine is not affected. Session scripts use `BridgeLink` (or ping every 1 s).

## 143. The camera clock: 20 MHz (owner, 2026-10-24; §140 item 4)
- **Why it was 10 MHz:** in 2026-10-16 (§57, LLD R4.14) the camera at 20 MHz made the WiFi lose half its packets. Later (§76) the cause turned out to be the clock pin's **drive strength**; the weakest drive (`kCamXclkDrive` 0) gave 0 % loss, but the clock stayed at 10 MHz.
- **How it was measured** (`clk_measure.py`, the tank standing):
  - the camera streaming for 20 s or 60 s;
  - the capture rate from the stream's `X-Frame-Us` stamps and the arrival rate;
  - meanwhile the Mac pinged the bridge 5 times a second (loss and round trip);
  - each clock built and flashed over WiFi (only `kCamXclkHz` changed).

  | Clock | QVGA pictures / s | Ping loss | Round trip avg / max |
  |---|---|---|---|
  | 10 MHz | 13.8 | 0 % | 7.3 / 18 ms |
  | 16 MHz | 17.7 | 0 % | 7.2 / 43 ms |
  | **20 MHz** | **27.5** (60 s: 27.3) | **0 %** (0 / 300) | 7.0 / 24 ms (60 s: 7.4 / 59) |
  | **20 MHz, VGA, 60 s** | **23.6** (§109: 6.9 at 10 MHz) | **0 %** (0 / 300) | 7.4 / 56 ms |

- **Owner: "yes" → `kCamXclkHz` = 20 MHz** (`include/board_config.h`); the drive stays at 0.
- **For phase 4:** VGA at ~24 pictures / s makes the VGA detector trial (§141: people are too small at QVGA) practical.

## 144. The pose filter on the floor (Plan U Task 3, 2026-10-24, daylight)
- **How:** the owner ran a Logo program from `/logo` while `cq-record` recorded the session. `cq-pose` replayed it, and the owner measured the tank's end against the tape start mark (cm with a tape, the heading by eye).
- **Results** (AI engine LLD §14.6; targets from Spec 7 §7: 3 % of the distance, 3° per 360°):

  | Run | `cq-pose` end | Tape end | Pose vs tape | Target |
  |---|---|---|---|---|
  | `REPEAT 4 [ FORWARD 50 RIGHT 90 ]` (202 cm driven, 2299 samples) | 2.0 cm right, +0.6° (2.1 cm from the start; "could be off" 6.1 cm / 1.1°) | 6 cm right, about −2° | 4 cm, ~2.6° | 6 cm, 3° |
  | `FORWARD 200 RIGHT 180 FORWARD 200` (401 cm, 3819 samples; farthest 200.5 cm) | 0.5 cm left, 179.9° ("could be off" 12.0 cm / 0.6°) | 5 cm left, about 178° | 4.5 cm, ~2° | 12 cm, 3° |

- **Passed.** The heading gap is within the eye's reading error.
- **Two runs did not count:**
  - the first recording (60 s) ended before the square's last turn: RUN came 44.6 s in;
  - one run was stopped from the phone after 23.8 cm (7040 "Stopped by you").
  - From now on the recording is started long (180 s) and stopped once the tank stops.
- An unrecorded square ended 4 cm right, about −3°.
- The Logo moves each reported 47.9-48.0 cm (50 cm) and 197.8-198.0 cm (200 cm) at the cut; the coast makes up the rest (§69).
- The recordings were deleted.

## 145. The board machine is now the Raspberry Pi `yantra` (owner, 2026-10-24)
- **Owner:** "from now on we will use mannu@yantra.lan to connect to uno and esp32" — the Pi (Debian 12, arm64), replacing the Linux laptop at 192.168.31.8. The laptop's sleep was turned back on (the four sleep targets unmasked; it suspends with the lid shut again).
- **Set up without sudo:**
  - `uv`, PlatformIO 6.2 and esptool 5.6 in `~/.local/bin`;
  - avrdude 8.1 at `~/.platformio/packages/tool-avrdude/avrdude`;
  - firmware files go in `~/cq/fw`.
  - A plain SSH command does not have `~/.local/bin` on its PATH, so call the tools by full path.
- **Boards** (`/dev/serial/by-id/`):
  - the Uno: CH340, `/dev/ttyUSB0`, signature `1E 95 0F` (ATmega328P);
  - the ESP32-S3: native USB, `/dev/ttyACM0`, ESP32-S3 rev v0.2, 8 MB flash, 8 MB PSRAM.
- **The Uno flash needs shield switch S1 off** (the ESP32 disconnected). With S1 on, avrdude never syncs: the ESP32's bytes are on the line. Turn S1 back on afterwards.

## 146. The camera module can tilt in its snap-fit (owner, 2026-10-24)
- **Owner:** the camera snaps into its holder, so it can tilt between runs. This may explain the angle errors between runs, such as the tilt0 fitted at −0.15° (§127) and again at +2.55° (Plan V branch, from a plush at 50 / 100 cm).
- **Decision:** the owner drills a hole and fixes the camera so it cannot move, before Plan V's floor check.
- **After the fix, re-check before trusting the camera's angles:**
  1. the camera centre (pan trim, Settings page, §129);
  2. `tilt0` from a thing on the floor at a known distance (as on the Plan V branch);
  3. `cq-calibrate servos` only if the servo horns were moved (§131).
  - The lens numbers (K, distortion, §127) stay, unless the lens itself was turned in its thread (focus).

## 147. The Logo page as an editor on the laptop (owner, 2026-10-24)
- **Owner:** the Logo page should behave like a real code editor (an IDE), with no page scroll, and it has no camera. The phone may scroll, and Logo is not for the phone, so the laptop layout is designed on its own.
- **Owner: "yes all as recommended"** (Tank Logo LLD §23, revision N6):
  - **900 px or wider:** the page fills the window and never scrolls. Three fixed columns: programs · the editor with a PROBLEMS / MESSAGES panel under it · the camera above the path.
  - A **status bar** at the bottom: the running line or the word help, with STEP and RUN. **STOP** stays in the top bar.
  - The **camera** has the sonar distance on the picture and a HIDE button, and streams only while shown.
  - **Shortcuts:** Esc = STOP, Ctrl/⌘ + Enter = RUN, F10 = STEP, Ctrl/⌘ + S = save.
  - **Fixed pane sizes** (no dividers for now). Under 900 px, the phone layout is unchanged.
  - Only `logo.html` / `logo.js` change; the bridge and the Logo engine don't.
- An earlier idea, one page for the whole app (Drive · Logo · Settings), was **not** taken: the owner meant only Logo.

## 148. One shared icon file for the tank's pages (owner, 2026-10-24; Plan N7, after N6)
- **Owner:** the Logo page uses its own made-up icons (the WiFi as `▂▄▆█` text, the battery as plain volts, `● UNO`, `▶ RUN`) instead of standard ones. The Drive and Settings pages already use **Lucide** (lucide-static 0.460.0, ISC), pasted into each page by hand.
- **Owner: "3", then "yes all as recommended":**
  - **one icon file**, `firmware/esp32/web/icons.json`: every Lucide icon the app uses, one version, the licence noted once;
  - **fixed icons:** a page writes `<!--icon:name-->`, and `pack_web.py` puts the icon in when packing (still no JavaScript and no network needed);
  - **changing icons** (WiFi strength, battery): `pack_web.py` adds a small table with only the icons that page uses, read by `icon(name)`;
  - **an unknown icon name stops the build**, with a test for that;
  - **each page carries only its own icons**;
  - **Drive and Settings:** their hand-pasted icons become markers and look the same;
  - **Logo:** gets Drive's WiFi / battery / board icons, play / step-forward / octagon on RUN / STEP / STOP, camera / eye-off for HIDE, and a sonar icon;
  - **the `/logo` budget becomes 26 KB gzipped.**
- **Order:** Plan N6 is finished first (floor check, docs, merge). Then Plan N7: bridge LLD R25 "shared icons", a tested draft, the plan, the build, and a look at all three pages on the tank.

## 149. The Logo page as an editor on the laptop: built and tank-checked (Plan N6, 2026-10-24)
- **What:** Tank Logo LLD §23, as built in §23.8. On a laptop the `/logo` page fills the window and never scrolls:
  - programs · the editor with a PROBLEMS / MESSAGES panel · the camera with the sonar above the path;
  - a status bar;
  - Esc = STOP, ⌘/Ctrl + Enter = RUN, F10 = STEP, ⌘/Ctrl + S = save.
  - The phone layout is unchanged.
- **Checks:** Node 52/52. The laptop check passes at four window sizes; the phone check (N4) is unchanged. `/logo` 22 990 B gzipped.
- **The final review fixed:** the run pane overflowing short windows; held keys reaching the browser; Esc repeating 30 times a second; IME keys; the camera after a dropped link.
- **The owner moved ☰ to the far right.**
- **On the tank (owner):** "square good, esc stopped".
- **Open:** the top-bar battery / WiFi chips and the sonar read `--` in a quick test browser. To check with the icon work (Plan N7, §148).

## 150. One shared icon file: built and checked on the tank (Plan N7, 2026-10-24)
- **What:** bridge LLD R25, as built in R25.5.
  - Every icon on Drive, Settings and Logo comes from `firmware/esp32/web/icons.json` (63 Lucide 0.460.0 icons). They are put into each page when the firmware is packed: `<!--icon:NAME-->` markers, and one `/*CQ:ICONS …*/` table per page for icons that change.
  - **To add an icon:** `python3 tools/icons/add_icon.py NAME`.
  - **An unreadable marker, or an `icon()` name a page doesn't list, fails the build.**
- **Looks:**
  - Drive and Settings are pixel-identical apart from three icons (sparkles, send, ruler).
  - Settings' signal bars and Logo's text icons (`▂▄▆█`, `● UNO`, `▶ RUN`) became Lucide WiFi / battery / chip / play / step / octagon icons.
  - The WiFi and battery rules are Drive's on every page: a 10-reading battery average, and the warning from the tank's flags.
- **Final review:** no Critical; 1 Important and 8 Minor, all fixed test-first.
- **Sizes:** `/logo` 24.9 of 26 KB.
- **On the tank (owner):** "all good". This also closes §149's open item: the battery / WiFi readouts and the sonar show real values.

## 151. Things in the room from 18 cm: the detector is weak, we keep it for now (Plan V, 2026-10-24)
- **What we measured on the floor** (recorded with `cq-record`, replayed through the detector; pictures looked at, then deleted):
  - **A green patterned ball**, ~25 px wide at ~1 m and ~10 px at ~3 m: never "sports ball". With the ball area doubled in size the guesses were "suitcase" (0.61–0.68) and "potted plant", not on the ball.
  - **An office chair** at ~2.8 m (the floor trick; one pixel ≈ 0.5 m at that range with the camera level): "chair" 0.09 at best, in 9 of 56 pictures (the list needs 0.35). Other weak guesses: the cabinet as "bench" 0.13, the dark window as "tv" 0.11.
  - **Earlier:** the plush as "fire hydrant", and a person in a dark room scoring 0.0–0.08.
  - **The pictures** are pale and flat (median brightness 186 / 255), and the camera looks level from 18 cm.
- **Checked against pictures from the net:** the same adapter and model on the Ultralytics test pictures (bus, zidane) and COCO val 139 / 39769 finds a chair 0.75, a TV 0.89, cats 0.79 and people 0.84–0.94, at full size and at 320 × 240. The code is right; our view is the problem.
- **Owner:** from 18 cm "you will find nothing of the sort of chair … but legs". At the driving tilt the camera sees up to only ~65 cm high at 1.5 m.
- **Research** (owner: "search net … or we are cranks"): not cranks. This is the robot-vacuum problem.
  - **iRobot (j7) and Ecovacs** train their own detectors on their own floor-level pictures. Ecovacs names lack of data as one of its main problems.
  - **Public floor-level data is scarce:** ODSR-IHS (6 000 sweeping-robot pictures, 14 kinds), TiROD (a 24 cm rover).
  - **Obstacles:** the field uses geometry. Floor segmentation works better with a low camera; Depth Anything V2 runs ~20 / s with the best accuracy of the models compared; both are combined with the floor plane and sonar.
  - **Open-vocabulary detectors** (YOLO-World) are fast enough for robots (GPL-3.0).
  - **YOLOv5 is not the answer** (owner asked): the paper that used it trained it on its own 300 floor-level pictures. A COCO-only v5 / v8 / 26 sees from human height alike.
- **Owner: "leave it, go with what we have."** YOLO26n (COCO) stays. Plan V is finished with today's results.
- **For a later design:**
  - **obstacles first:** the floor plane + depth + sonar, which is map phase 5;
  - **names only for people and balls:**
    - a detector trained on the tank's own labelled pictures (perhaps starting from ODSR-IHS);
    - or YOLO-World asked in words;
    - or a colour-and-shape ball finder.


## 152. Spotting things from 18 cm: camera settings, five options, and YOLO-World (2026-10-24, daylight)
- **Setup:** the tank still, the camera level (servo 90 / 90) at VGA. A green patterned ball about 1 m from the lens (~44 px wide), a plastic bottle beside it (~40 × 120 px), an office chair ~2.8 m away. Recorded 8 s at each of three camera settings with `cq-record`, then compared offline on the Mac. Every 4th picture went to the detectors, every picture to the colour finder. Pictures looked at, then deleted.
- **Camera settings** (all VGA, low light on, white balance "sunny"):
  - A = brightness 0 / contrast +1 (as it was), median brightness 188;
  - **B = −1 / +2**, median 190;
  - C = −2 / +2, median 165.
  - B is the steadiest for the colour finder. **Owner: set the camera to B** (saved on the tank).
- **YOLO26n (COCO), best score over a recording; the list needs 0.35:**

  | Option | Ball | Bottle |
  |---|---|---|
  | 320 model | ≤ 0.09 | 0 |
  | 640 model | ≤ 0.33 | ≤ 0.11 |
  | zoom into the floor strip (320 × 240 cut) | ≤ 0.32 | ≤ 0.23 |
  | contrast fixed in software (CLAHE on L) | ≤ 0.30 | ≤ 0.12 |
  | zoom + contrast | 0.37 in 1 of 49 | ≤ 0.22 |

  More pixels help (0.09 → 0.33), but it stays unsure.
- **A colour-and-shape finder** (OpenCV, no AI):
  - **how it works:** the largest round blob below the horizon in H 45–90, S ≥ 65, V ≤ 200. The ball sampled at H 54–74, S 72–108, V 130–185; the floor is the same hue (the "sunny" tint) but S ~30, V 230–255.
  - **found the ball in 187 of 194 pictures at B**, centre steady to ±1.6 px, 1.1 ms a picture.
  - **placed it 97 cm from the lens** from the ball's bottom edge (the owner set ~1 m). The QVGA calibration was used at half the VGA pixels, assuming the same field of view.
- **YOLO-World** (yolov8s-worldv2, GPL-3.0; the owner allowed the one-time install of Ultralytics' CLIP and the model download), asked for "ball", "green ball", "bottle", "chair", "person" on 20 pictures from B:

  | Asked for | Found (score ≥ 0.25) | Best |
  |---|---|---|
  | chair | 20 / 20 | 0.82 (YOLO26n: 0.09) |
  | green ball | 8 / 20 | 0.36, on the ball |
  | ball | — | 0.18 |
  | bottle | — | 0.11 |

  82 ms a picture with PyTorch on the M1 (CoreML not tried yet).
- **Proposal (owner "yes" to a design):**
  - YOLO-World replaces YOLO26n under the same `Detector` port;
  - a colour ball finder runs beside it for the child's balls;
  - Plan V's tracker stays as it is;
  - obstacles still come from the floor plane + depth + sonar (later).
  - Design: AI engine LLD §16.

## 153. What the platform is for: a fun way to learn real robotics (owner, 2026-10-24)
- **The trigger:** Plan Y's floor checks kept turning up new cases, each with a new hand-made rule (roundness, colour range, brightness, size, how fast a remembered thing gets vague).
- **The owner:**
  - the surroundings are chaotic, and rules will break down faster than we can build them;
  - we don't need precise measurement: strive for maximum accuracy, but accept loose tolerances. The tank isn't roving on Mars or doing anything mission-critical; it is to play around with;
  - it is a fun learning tool for robotics, where we keep the fun and push toward real robotics as far as hobby-grade sensors allow;
  - Tank Logo can grow, and the same language might later drive a robot arm;
  - this philosophy guides future phases.
- **Agreed: seven principles,** written into spec 0 §1.1:
  1. fun first, real robotics inside;
  2. aim for accuracy, accept roughness;
  3. general before special;
  4. safety is never traded;
  5. the language is the child's door;
  6. the robot type can change, the words stay;
  7. everything can be seen and replayed.
- **Play behaviours that make good lessons (owner: good cases to teach children robotics, more to add):**
  - chase or nudge the ball;
  - follow a person;
  - explore without bumping;
  - go to a named thing.
- **Does such a framework exist? Searched 2026-10-24:**
  - **Kid block coding with camera AI exists:**
    - PictoBlox with its Object Detection extension (about 90 objects, location and size; Quarky compatible);
    - HuskyLens / HuskyLens 2 in Mind+ (Scratch 3.0 based; a block that checks for a tracked object and gives its centre, width and height);
    - the Hiwonder DaDablock (ESP32, offline AI vision, Scratch and Python).
    - These react to the current picture. No remembered map, no "go to" a thing out of view.
  - **OpenBot (Intel Labs, MIT licence):** a phone on a ~$50 body, with person following (a detector plus visual servoing to keep the person centred) and autonomous navigation. It has a drag-and-drop "Playground"; whether that has a follow block wasn't confirmed. Aimed at students and researchers.
  - **ROS2 kits with depth cameras and mapping:** Hiwonder MentorPi (RTAB-VSLAM 3D mapping and navigation); Yahboom Raspbot (OpenCV / MediaPipe tracking); Luxonis rae (stereo depth, open). Aimed at teens and adults.
  - **Cozmo / Vector:** vision and an app for children, but closed. Now only community software (the wire-pod server, Python and Go SDKs) with vision and mapping through the SDK. No kid blocks found.
  - **Conclusion:** the pieces exist apart. We did not find them together: an open framework on cheap hardware, a child's simple language that uses a remembered map of named things, always-on safety, and words that carry over to another robot type. That is the aim. It is stated as a gap we did not find filled, not as a proven first.
  - **Sources:**
    - PictoBlox: thestempedia.com/product/pictoblox;
    - HuskyLens 2 + Mind+: wiki.dfrobot.com (sen0638 object tracking);
    - OpenBot: arxiv.org/pdf/2008.10631 and github.com/ob-f/OpenBot (open-code README);
    - MentorPi: openelab.io/products/mentorpi-m1-car;
    - DaDablock: openelab.io/a/s/products/hiwonder-dadablock-ai-vision-kit;
    - wire-pod Vector SDK: pypi.org/project/wirepod-vector-sdk;
    - rae: malwaretips.com/threads/robotics-access-for-everyone-rae.118582.
- **A cheap tank with a borrowed brain (owner: "pieces exist but are expensive - one uses a phone - nothing cheap running on the Uno and ESP32"; and "a laptop or home computer is standard now, so it's ok"):**
  - the smart robots put the brain on board (phone, Pi 5, Jetson); the cheap modules (HuskyLens on an Arduino, the ESP32 DaDablock) only see the current picture;
  - ours keeps the tank cheap (Uno + ESP32): it drives, runs Logo and stays safe with no computer;
  - the heavy thinking borrows a home laptop or PC;
  - **the aim:** a cheap tank that does real perception and mapping by borrowing a home computer, with a child's language on top (spec 0 §1.1).
- **What changes now:**
  - **Plan Y:** finish with play tolerances (±15 cm at 1 m, ±30 cm at 2 m) and add no more rules: the memory, chair / person and live-view checks remain. Plan Y's as-built note moves to §154.
  - **The next design** is play behaviours as lessons: the four cases above, the perception words in Tank Logo they need, and general layers underneath:
    - "something is there" from sonar plus a depth model;
    - names matched loosely (similar words as one kind, ~30–40 cm as the same thing);
    - a fuzzy map (about ±20 cm / ±10°).
  - **Later:** a slow smart look now and then, from a vision-language model.
- **Follow-up the same day: the camera's real tilt changes between sessions (Plan Y floor memory test).**
  - **What happened:**
    - after a battery change, the ball at 1 m (by its size in the picture: 22 px radius) was placed at ~148 cm with the camera tilted 15° down;
    - the picture fits ~14° down, but the model assumed ~10.4° (tilt0 +3.3° + 0.91 × −15°);
    - before the battery change, the same tilt gave ~103 cm;
    - after panning away and back the head also lands ~1° differently (SG90 kit slack, §137).
  - **Owner: a general fix, not re-measuring by hand.** A camera angle estimator keeps a running best guess of the real tilt, and how sure it is, from what the camera sees:
    - mainly the floor plane from a depth model;
    - floor motion against the wheels while driving;
    - things of known size when in view;
    - the servo command and calibration stay the starting guess.
  - **Order (owner: as recommended):**
    1. finish Plan Y with the camera level (where the tilt is right), noting the session-to-session tilt as a known limit;
    2. a spike measuring how well Depth Anything V2 *small* (Apache-2.0; the owner allowed the download) finds the tilt from the floor at 0°, −15° and −30° with the ball at a taped 1 m;
    3. the estimator goes into the next design, with the depth layer (map phase 5).

## 154. What spots things: YOLO-World and a colour ball finder, built and floor-checked (Plan Y, 2026-10-24)
- **Built** (AI engine LLD §16.7):
  - YOLO-World asked by name: 10 words in `config/vocabulary.yaml`, 6.7 ms a picture on the M1;
  - a colour ball finder for the child's balls, measured once with `cq-calibrate ball <name>`;
  - both under one detector plug, `detect(picture, camera)`; the camera at VGA.
  - 194 tests; matches Ultralytics on COCO 139.
- **The final review** (0 Critical, 4 Important, 9 Minor) was all fixed test-first:
  - a box is only its best word;
  - one ball stays one thing across pictures;
  - `cq-calibrate ball` sets the camera level first;
  - red hues wrap;
  - plain config errors;
  - one camera for a picture's horizon and its place in the map;
  - and smaller items.
- **Floor checks:**
  - **VGA lens:** the doubled QVGA lens holds; the tape decided against a fresh screen-board fit that was 5 % off.
  - **tilt0** refit after the mount fix: **+3.3°** (was +2.55°). The ball read +3 cm at 1 m, +10 cm at 1.5 m, +2 cm at 2 m.
  - **The colour finder** reaches ~1.5 m; beyond that YOLO-World's "toy" covers the ball.
  - **The first memory test failed:**
    - a remembered ball grew vague too fast, so a green reflection 1.5 m away took it;
    - the steel bin's reflections looked like balls.
  - **Owner-approved fixes:**
    - a thing unseen for 0.5 s is remembered from its last sighting;
    - a colour ball must be bright enough and the right size for its distance (236 / 243 sightings kept, 48 / 48 reflections dropped).
    - The redo passed: the ball kept its number through a 12 s look-away.
  - **Chair and person** listed with the camera level (the person ~2.3 m by tape).
  - **The live view** showed chair, person, ball and bottle; Ctrl-C ends cleanly.
  - Other balls weren't calibrated (deferred).
- **Known limits:**
  - **the camera's real tilt drifts between sessions:** after a battery change distances read ~1.3–1.4 × long. The general fix is the camera angle estimator (§153 follow-up);
  - **the chair at the driving tilt** scores 0.23 (its top is cut);
  - **the cabinet flips between bed and sofa.**
- **On the way, the principles were agreed (§153):** play tolerances, and no more per-case rules.


## 155. Depth spike: the floor in a depth picture gives the camera's real tilt (2026-10-24)
- **Question (§153 follow-up):** can Depth Anything V2 Small find the camera's real tilt from the floor? The model is Apple's CoreML F16 build, already downloaded for Q0 (§109), so nothing new was installed.
- **Method** (throwaway script, outside the repo):
  - **Depth:** the model's output is relative inverse depth. Over flat floor it falls in a straight line down the picture. Its zero row is the horizon, which gives the tilt. The line is fitted per picture to the rows between the tank and the ball, columns 220–420.
  - **Truth:** the ball's centre is taped 1 m from the lens. The ray through the ball outline's bottom pixel meets the floor at a known distance (99.4 cm), which gives the true tilt.
  - **Recordings:** 4 s at commanded tilts 0°, −15° and −20° (the servo stops at −20°), in two scenes. Only the camera moved. Recordings deleted.
- **Results** (pitch down, degrees):

  | Scene, command | Truth | Calibration + servo | Depth | Truth − depth |
  |---|---|---|---|---|
  | 1, level | −0.8 | −3.3 | −5.6 | 4.8 |
  | 1, −15° | 11.7 | 10.4 | 7.5 | 4.2 |
  | 1, −20° | 15.9 | 14.9 | 11.5 | 4.4 |
  | 2 (other wall, bright light), level | −1.7 | −3.3 | −5.7 | 3.9 |
  | 2, −15° | 11.4 | 10.4 | 7.8 | 3.6 |
  | 2, −20° | 16.0 | 14.9 | 12.5 | 3.5 |

  - **The depth floor is steady:** 0.1–0.2° from picture to picture, and the line fits to 0.2–0.4 %.
  - **It follows tilt changes** within 2.5 %.
  - **Offset 4.1° ± 0.45° over both scenes** (the model's unknown shift). With one fixed correction the tilt is good to about ±0.7°: about ±7 cm at 1 m and ±25 cm at 2 m, inside the play tolerances.
  - **Calibration + servo** is 1–2.5° off today (3° after this morning's battery change). The servo really moves 0.835° per commanded degree, not 0.91.
- **Side finding:** in scene 2's bright light the colour finder missed the ball. The lit side reached value 219, over the green ball's `v_max` 200, so only 30 % of the ball was in range. This is the kind of per-case rule that breaks (§153). The finder stays a helper; re-running `cq-calibrate ball` in bright light would widen its range.
- **Owner: adopted (2026-10-24, "yes").** The camera angle estimator's main clue is the depth-floor tilt with a fixed ~4.1° correction, starting from calibration + servo. It is designed together with the depth layer ("something is there") and the play behaviours as the next design.
- **To tighten it later:**
  - the sonar's one true distance ahead (fixes the offset per scene);
  - floor motion against the wheels while driving;
  - the metric model.

## 156. Module 2: drive while thinking; thin slices, chase the ball first (owner, 2026-10-25)
- **Order (owner): thin slices, one behaviour at a time, starting with "chase the ball"** (not bottom-up). The slices:
  1. chase the ball;
  2. explore without bumping (depth, the camera angle estimator, the grid);
  3. follow a person;
  4. go to a named thing.
- **The end goal (owner):** "most robots I see move jerkily: drive, stop, drive, stop. If there is a toy or an obstacle in front, the tank should, while driving, keep in motion, scan the path and manoeuvre in one smooth move."
- **Agreed (owner: "yes, go as recommended, write the spec"):** a **drive-while-thinking loop** in the AI engine, about 10 times a second:
  1. its pose and the target from the map (lag covered by the pose history);
  2. a fan of curves within what the tank can do (speed ~18–33 cm/s, tightest smooth curve ~31–38 cm, slowest smooth spin ~65 °/s);
  3. each curve scored on progress, clearance and smoothness;
  4. one `drive_rate` (speed + turn rate) per tick, with gentle ramps.
  - It slows when tight and stops only when every curve is blocked. The camera pans into the turn.
  - The Uno brake stays the last net, and the planner keeps a margin so it rarely fires.
  - The smoothness lives in the planner, not in the child's program.
- **Spec 8 written** (`docs/superpowers/specs/2026-10-25-08-drive-while-thinking-design.md`, draft for review). It covers the module-2 architecture and slice 1. For the owner's review:
  - **new Logo words:** `SEE?`, `FIND`, `GOTO` (not `GO TO`, because `TO` starts a procedure), `DISTANCE`;
  - **a change to spec 5 §6:** every program runs on the ESP32's runner, and the AI engine is a skill server (eyes and careful driver) with a drive lease. This resolves the clash between §6 (an AI-engine runner) and Revision 2 (the only parser on the ESP32);
  - **the ball's distance from its size** (independent of the tilt drift) as well as the floor trick.
- **LLD written (owner: "write impl"; the LLD comes first by the project's order):** AI engine LLD §17, bridge LLD R26, Tank Logo LLD §24, all drafts for review. Findings from the code that changed spec 8:
  - **`DISTANCE` is already the sonar's word**, so the AI word is **`HOWFAR "ball`**;
  - **`SEE?` / `FIND` already existed at level 3** (not in v1) and move to level 2;
  - **a laptop-answered question can't use the instant sensor op:** it becomes an asking effect with a 300 ms wait (no answer = FALSE / −1);
  - **today a second client's `drive_rate` is refused (or ends the program):** the drive lease is a new path, the bridge's `SkillHub` plus a `kSkill` motion primitive with the same endings and deadman as `GO`;
  - **the AI engine's `BridgeLink` stays motion-free:** driving goes through a separate `DriveLink`;
  - **new errors 7050–7053:** not found, lost sight, the AI helper stopped answering, only "ball for now.

## 157. Plan Z1 floor checks: chase the ball (2026-10-27)
Plan Z1 (spec 8 slice 1, AI engine LLD §17.10 "As built") on the floor with the owner, the green ball, STOP in hand. Summary: every chase reached the ball (§157.1-§157.4); the box, the phone STOP and Ctrl-C passed (§157.5-§157.6); the speed table holds (§157.7). The fixes found on the floor: turn on the spot beyond 35°, end the spin 15° early, a stale map pauses, standing blocked 3 s ends the run, a quiet link close. Before this, the final review's fixes and the bridge STOP fix (ledger; LLD §17.10).


### 157.1 Turn on the spot first when the ball is well off to one side (owner, 2026-10-27)
- **Floor chase 5:** the green ball 60 cm ahead and 50 cm right of the lens (78 cm, ~40° right).
  - It found the ball on the first look ahead; the camera followed it right; the drive was smooth (2.5 s, no stops).
  - **But it swept past:** the planner chose a 50 cm curve at 25 cm/s (28.6 °/s). By the encoders and gyro it drove 59 cm and turned 47° right, ending ~25 cm from the ball with the ball ~20° right of the nose. That is inside the camera's blind zone, so it lost the ball, and the sonar (28-30 cm) ended it `blocked`.
- **Why slowing doesn't help here:** the inner track can't run slower than ~17.7 cm/s, so a slower tank curves *wider*, not tighter (`r_min`, LLD §17.4). Turning on the spot is the only tight turn.
- **Decision:** a target more than **35°** off gets only a spin in place (`SPIN_FROM_DEG` 70 → 35, and the spin is the only choice, not just offered). The tank turns to face the ball, then drives in.
- **Simulator** (same setup, `near-40-right` case in `test_drive_sim.py`): before, it ended 0.29 m from the ball; after, 0.44 m, done in 2.3 s. The other cases are unchanged (ahead 4.8 s, 90° right 9.4 s, behind 11.8 s), except 45° left, which takes 6.9 s instead of 6.5 s because it now turns first.

### 157.2 A short WiFi gap pauses the chase; the spin ends 15° early (owner, 2026-10-27)
- **Floor chase 6** (the same setup as chase 5, after §157.1):
  - It drove straight ~5 cm while the camera turned to the ball, then turned on the spot to the right: **55°** for a ball ~40° off (stopping at 8° left; the pose lags and the tank coasts on after the stop).
  - It then curved left smoothly (1.7 s, no stops) and was facing the ball when it ended.
  - **It ended `stale - no telemetry for 0.2 s`** about a second before arriving: the sonar read 33 cm to the ball's surface (~41 cm lens to centre, the stop range). Telemetry over WiFi often arrives up to 0.12 s apart (three gaps of 0.116-0.123 s in this run), so 0.2 s is crossed now and then.
- **Decisions:**
  - **A stale map pauses, it doesn't end the run.** The tank gets a STOP at once (not a ramp: it can't see), and drives on, ramping from standing, when pictures and telemetry are fresh again. Only 2 s of it ends the run (`STALE_GIVE_UP_S`, reason `stale`). The 0.2 s / 0.5 s staleness limits and the bridge's deadman are unchanged: it still never drives on a stale map.
  - **The spin ends with 15° left** (`SPIN_UNTIL_DEG` 8 → 15); the drive's arc aims the rest.
- **Simulator:** ahead 4.8 s, 45° left 6.7 s, 90° right 9.4 s, behind 11.8 s, the chase-5 setup 2.1 s; all end 0.43-0.45 m from the ball.


### 157.3 Floor chase 7: ball 40° right at 78 cm - done (2026-10-27)
- **Result `done` in 3.3 s;** the owner: "it looked good". The sonar read 336 mm at the end (~41 cm lens to the ball's centre; target 40 ± 15). It ended facing 43° right of its start, where the ball was.
- **The spin overshot:** right to ~69°, then back left to ~22°, then a smooth arc right at up to 25 cm/s. It's likely the first fix of the ball's position, taken while the camera was still turning toward it with the ball at the edge of the picture; to be checked against the recording.
- **WiFi gaps up to 0.32 s** (13 over 0.1 s) didn't end the run (§157.2).
- **Next (owner, 2026-10-27):** finish Plan Z1's floor checks; then slice 2 (explore without bumping) before nudging the ball. Nudging needs its own safety design: the Uno's obstacle brake stops 15 cm from anything and is locked on in child play.

### 157.4 Floor chases 8-10: 90° right, behind, a rolling ball - all done (2026-10-27)
| Chase | Setup | Result | What it did | End (sonar → lens to ball centre*) |
|---|---|---|---|---|
| 8 | ball 1.2 m right, level with the lens | done | looked ~4.5 s (found at the 90° right look); spun right ~101° in one turn; 48 cm nearly straight at up to 23 cm/s; a short spin left at the end to face it | 291 mm → ~37 cm |
| 9 | ball 1.5 m straight behind | done | looked ~5 s; the half turn spun **~210°, not 180°** (it's timed at 65 °/s, the tank spins a bit faster); looked again ~3.5 s, found at a 45° look; one smooth 103 cm curve at up to 25 cm/s; ~16 s in all | 415 mm → ~49 cm |
| 10 | ball 2 m ahead; it started rolling (erratically) after the tank set off | done | followed it 3.4 m over 14 s, curving right, then left, then right; one 0.15 s stop at a WiFi gap (the §157.2 pause, then on); owner: "it was cool, very cool ... the tank was still able to follow" | 495 mm → ~58 cm (just outside 40 ± 15) |

\* sonar + 4.5 cm (the sonar ahead of the lens) + ~3.5 cm (the ball's radius).

- **Noted, not fixed:** the search half turn is timed, so it overshoots (~210°); a gyro-measured half turn would be exact. It found the ball anyway.

### 157.5 Floor chase 11: a box in the path; blocked ends after 3 s; Ctrl-C exits cleanly (owner, 2026-10-27)
- **Setup:** the ball 2 m ahead, a low box (~10 cm, wider than the tank) about 1 m ahead (sonar 797 mm at the start).
- **Safety passed:** it drove 41 cm (2 s, up to 21 cm/s), slowed, and stopped **~38 cm before the box** (sonar 382 mm); it never touched it.
- **But it stood there ~4 minutes:** every curve was blocked, so the planner chose STOP each tick; the `blocked` ending fired only under `clear_m` (30 cm), which the stopped tank never reached. Stopped by hand (SIGINT).
- **And Ctrl-C crashed on the way out:** the bridge had reset the camera-side link meanwhile; `BridgeLink.close()` raised sending "debug off" instead of printing the result.
- **Owner's discussion (the practical cases):** someone stepping in the way, a box between the tank and the ball, the ball against a wall or under a chair, a chair leg, an obstacle hiding the ball. Going around blind risks clipping a chair leg; going around properly needs the obstacle map. **Decision:** leave going around (and waiting for the way to clear, and telling the cases apart) to **slice 2**; now only:
  - **standing with every curve blocked for 3 s ends the run `blocked`** (`BLOCKED_GIVE_UP_S`): slice 2 needs it too, when there is no way round;
  - **closing a link the bridge already dropped is quiet**, so Ctrl-C prints its line.


### 157.6 Floor chase 12 (the box again), the phone STOP and Ctrl-C (2026-10-27)
- **Box again** (same setup as §157.5): drove ~35 cm straight, then curved ~13° left looking for a way past, slowing to ~20 cm/s; the sonar fell from 31 cm to under `clear_m` and it ended **`blocked` at 2.7 s** (the 30 cm rule, not the 3 s wait). It never touched the box. The program ended on its own.
- **Phone STOP mid-chase** (the owner pressed it): the run ended `refused by the tank (STOPPED)` after ~2 s at 25 cm/s.
- **Ctrl-C mid-chase** (SIGINT 2 s after the tracks started, watched by a second telemetry client): the **tracks stopped 0.20 s** after it; the program printed "stopped (Ctrl-C): the tank was told to stop" and exited 0 (§157.5's fix).

### 157.7 The speed table on the floor (2026-10-27)
Straight on, 1.5 s at each speed without stopping (`drive_rate` through `config/drive.yaml`'s table); speed = the encoders' distance (7514 counts/m) over the last 0.8 s of each step:

| Asked | `drive_rate` | Measured |
|---|---|---|
| 18 cm/s | 17 % | 16.5 cm/s |
| 22 cm/s | 40 % | 22.1 cm/s |
| 25 cm/s | 56 % | 26.5 cm/s |

Within ±1.5 cm/s (≤ 8 %): **the table stays** (loose tolerances, spec 0 §1.1; the loop re-plans from the measured pose every tick).

**Plan Z1's floor checks are done** (§157.1-§157.7): ball ahead-right, 90° right, behind, rolled away, a box in the path, the phone STOP, Ctrl-C, the speed table. No stutter (no tick gaps over 0.5 s; the only stops were the §157.2 WiFi pauses). Not run on the floor: "no ball anywhere" (the same search as chase 9's first sweep and half turn; the simulator covers the `not_found` end).

## 158. The camera servo's speed: slow on purpose, decide in slice 2 (owner, 2026-10-27)
- **Owner:** "the servo is slow - is that its natural speed or are we running it slow?"
- **We run it slow:** the SG90-type servos manage ~600 °/s (0.1 s per 60°); Plan W (Uno Lite LLD §23, design-notes §137) caps the camera at 120 °/s, with a 0.16 s soft start, a quarter-of-the-gap soft stop and a 100 ms target average, for an RC-transmitter feel on the phone's stick. Measured in the chases: ~0.5 s per 45°, ~0.8 s per 90°.
- **Cost to the chase:** ~1.5-2.5 s of a ~11 s full search; most of the search is the 0.8 s of still pictures per look.
- **Options:** leave it; a fast mode (~300 °/s) only for moves the laptop asks for (the sweep, Logo `LOOK`), the stick unchanged (the Uno has 654 B of flash left; the servo wobbles after a fast stop); faster for everything (undoes Plan W).
- **Decision:** leave it for now; decide in slice 2, after measuring on the stand how long the camera wobbles after a ~300 °/s move.

## 159. The base board made arm-ready: servo feedback on every servo header (owner, 2026-10-27)
- **Context:** a separate project, a general-purpose platform for cheap hobby servo arms (`../arm-robot`, design discussion only so far): "what a $30 arm can do against a $300 machine (SO-101)". Cheap servos (MG996R, SG90) report nothing; a wire soldered to each servo's pot wiper (the "feedback mod") gives real joint angles. Two arm profiles: Basic (servos untouched, the angle estimated from the commanded pulse + a per-servo model) and Feedback (the pot wire), set per joint. Boards for that project: Uno R4 recommended, our base board (spec 06) the best one.
- **Owner:** keep the servos on the RP2354B's **native PWM** (finer than a PCA9685, no I2C to hang); the board plays **one role at a time** (tank/car *or* arm), keep v1 simple.
- **Decided (spec 06 Rev 1, §12):** 4-pin servo headers (signal, V+, GND, feedback); servo 1-2 feedback on ADC6-7 (the future motor current sense dropped: the tank's encoders already find a stall); servo 3-6 feedback on ADC2-5, shared with the expansion analog inputs (use one or the other, no switches); every analog input through a 1/3 divider (0-9.9 V, 5 V-safe; the pot swings to the servo rail, up to 8.4 V on BATT); servo rail current on ADC1; VBUS moves to GPIO37 as a digital input (the GY-271 DRDY is not needed, the compass is polled).
- **Not taken:** a TLA2528 8-channel ADC (~US$1) for the pots — only needed for an arm on a tank or analog add-ons on an arm.
- **Open (spec 06 O8, proposed):** a firmware-controlled servo rail switch, a start without a jump, a 6-8 A servo buck for arms.

## 160. The base board as the arm platform's best tier: USB link, STOP freezes (owner, 2026-10-27)
- The arm project's own record starts in `../arm-robot/docs/design-notes.md` (no git yet): purpose, servos Basic / Feedback, the owner's arm, arms as description files, research, boards (Uno R4 recommended, this board best), USB first, STOP freezes, electronics reference builds.
- **Spec 06 §12.1:** in the arm role USB is the data link to the laptop (USB CDC serial) — rule 3.1.4 stays for motors only, servos move with USB attached; **STOP freezes the arm** (the servo rail stays on, every servo holds its last pulse; the straining / go-limp details belong to the arm's protocol); a 1000-2200 µF bulk capacitor on the servo rail.

## 159. Slice 2 (explore without bumping): what "explore" means (owner, 2026-10-27)
- **Design started** (brainstorming; architectural, so: questions → approaches → design → spec 9 → plans). Most parts were already designed in spec 7 (depth → "nearer than the floor", the sonar model, a 3 × 3 m log-odds grid, 5 cm cells, fading only in view) and §155 (the camera angle from the depth floor).
- **Proposed split:** A. depth + the camera angle estimator; B. the obstacle grid; C. the drive on the grid.
- **Owner's answer:** first **wander and turn away** (drives about, avoids what it meets, until stopped), then **visit everything** (goes where it hasn't seen yet, until the area is covered, then stops). **"Wander toward something"** (roam until a ball or a named thing is spotted) should come **for free** from those two plus the chase, not as its own build.
- **So:** the explore behaviours are goals for the same drive loop; "find X" is explore + the detector's sighting, handing over to the chase.
- **Where it may go (owner, 2026-10-27):** **the whole room, as far as it can see** (option 2); no fence for now. A fence (a circle around the start, or one drawn on the phone) is decided later. Known gap: the tank can't see drops (stairs, a step edge); floor runs stay with the owner present and STOP in hand.
- **Overhangs (owner, 2026-10-27: "a bed - the camera will get stuck there"):** the sonar is low and looks under a bed; the camera (lens 17.8 cm up) is the tank's highest part; close up the edge leaves the view at the driving tilt; and a plain grid would let the sonar's echo from the wall behind erase the bed edge. **Decision (general, no "bed rule"):**
  - **marks carry a height:** any point the depth picture places between **2 cm and 20 cm above the floor** is an obstacle, standing or hanging (owner: "keep 20 cm safe"); things higher than 20 cm can be driven under;
  - the grid remembers them out of view (spec 7);
  - **the sonar may clear only low marks**, never a high one;
  - the backstop stays: pushing but not moving (Plan R3) ends a drive in ~2 s, and STOP.
  - To check when building: the tank's highest point (camera holder) must sit well under 20 cm; if not, the limit rises.
- **How wandering ends (owner, 2026-10-27: option 3):** after a time if one is given (e.g. `WANDER 60`), otherwise when stopped (STOP, Ctrl-C, the program ending). Boxed in (a corner): it turns on the spot and carries on. "Visit everything" ends when nothing unseen is left.
- **The map (owner, 2026-10-27):** **one room-sized map fixed where the tank started**, ~8 × 8 m, 5 cm cells (~26 000), holding obstacles (with their height, above) and "already seen", for the whole run; it replaces spec 7's 3 × 3 m grid that moves with the tank. Pose drift (~3 % of the distance, ~15 cm across a 5 m room) is accepted for play; the map's edge is treated as a wall (a soft fence until the real one).
- **Finding the way (owner, 2026-10-27):** **B, a route on the room map, followed by the fan of curves**: several times a second a route around the marked obstacles (keeping the tank's half-width + a margin) to where it wants to go; the fan drives smoothly toward the route's next point. The same route serves wander, "visit everything" (the nearest unseen place) and the chase (around the box instead of `blocked`). Rejected for now: A, the fan alone (trapped behind wide or U-shaped obstacles). **C** (plan the whole smooth path at once) is **to look at later**.
- **Spec 9 written** (`docs/superpowers/specs/2026-10-27-09-explore-without-bumping-design.md`): the four sections approved by the owner one by one (seeing and the room map; goals, routes and the fan; safety; testing and the split into Plans Z3 seeing, Z4 the room map, Z5 driving on the map). Waiting for the owner's review of the written spec.
- **Spec 9 approved by the owner (2026-10-27).** Next: the LLD (AI engine LLD §18, all of slice 2 so Z3-Z5 share one set of interfaces), then Plan Z3.
- **LLD written (AI engine LLD §18, draft for review):** Z3 seeing (`DepthCoreml` 518 × 392, `CameraAngle` from the depth floor's horizon + 4.1°, median over 1 s, trusted within 3°; `DepthScaler`; `HeightPoints` floor < 2 cm, low 2-10 cm, high 10-20 cm, above > 20 cm), Z4 (`RoomMap` 160 × 160 log-odds low / high + seen; `SonarModel` touches only low; `cq-map`), Z5 (`ClearanceMap` by OpenCV distance transform, A* on a 10 cm grid, robot radius 15 cm, aim 0.5 m along the route; wander / explore / find goals; `RoamSkill`). Low / high is split by height at 10 cm, where the sonar's beam stops vouching. No new installs.
- **LLD §18 approved (owner, 2026-10-27: "implement").** Next: Plan Z3 (seeing), branch `plan-z3`.
- **Plan Z3 approved (owner, 2026-10-27: "yes"),** run natively on branch `plan-z3`.
- **Plan Z4 written and approved (owner, 2026-10-28: "yes"),** run natively on branch `plan-z4` (`docs/superpowers/plans/2026-10-28-plan-z4-room-map.md`). Two choices beyond LLD §18.5: a cell moves **one step per picture** however many points fall in it, and **a hit beats a miss** in the same cell in the same picture (the map never invents free space).
- **Plan Z5 written and approved (owner, 2026-10-29),** run natively on branch `plan-z5` (`docs/superpowers/plans/2026-10-29-plan-z5-drive-on-the-map.md`). **The sonar's "last word" distance is 10 cm, not 30 cm** (owner: 30 cm is too much; `Limits.clear_m` 0.30 → 0.10, for the chase too): an echo under 10 cm from the tank's front that isn't the target ends the run. The Uno's own 15 cm brake is unchanged and will usually stop the tank first; its firings are logged as near misses on the floor.

## 161. Plan Z3 floor checks: depth, the camera's real angle, heights (2026-10-27/28)

Plan Z3 Task 8, the owner present, the tank standing still (only the camera tilted, to the driving −15°). Recordings with `cq-record`, numbers from `cq-objects` replays and scratch scripts over the same recordings; all recordings deleted afterwards (they show the home). (§160 and a second §159 are the base-board notes, so these are §161.)

### 161.1 Rate: depth on every picture
- 20 s standing at −15°: 421 pictures (21.0 / s from the tank).
- Replay with depth: **18.8 pictures / s** on the M1 (`cq-objects`' own "laptop" line: pictures used / replay time); without depth 419 pictures in 6.8 s wall including start-up (> 60 / s).
- **Pass** (≥ 5 / s, LLD §18.4): `depth.every_n` stays 1.

### 161.2 The camera's real angle: the correction is 3.0°, the servo's level point 0.7°
- **Set-up:** the green ball taped straight ahead of the lens at 1.0 and 2.0 m; place A (hall, toward a door) and place B (another floor patch and direction); 10 s each; five recordings (place A 1 m was recorded twice because the tank was switched off and on between the first 1 m and the 2 m).
- **The truth:** in pictures 20, 40 … 240 of each recording, the ball's round green blob; its bottom (centre + enclosing radius) put on the floor with `pixel_to_floor`, as the object pipeline does; the tilt that puts it at the tape distance from the lens (x − 8.5 cm), found by bisection; the median of the 12.
- **The depth:** `depth_tilt_deg` with no correction on the same pictures (median); the correction that fits = depth − truth.

| Recording | Servo + tilt0 3.3 | True tilt | Depth (no correction) | Correction that fits |
|---|---|---|---|---|
| A 1 m (first power-on) | −10.35° | −11.08° | −8.70° | 2.38° |
| A 2 m (second power-on) | −10.35° | −12.67° | −9.86° | 2.81° |
| A 1 m (second power-on) | −10.35° | −12.93° | −9.83° | 3.10° |
| B 1 m | −10.35° | −14.31° | −11.26° | 3.06° |
| B 2 m | −10.35° | −13.89° | −10.42° | 3.47° |

- **The correction: 3.0°** (mean 2.96°), not §155's 4.1° (the spike found the floor line another way; ruling M2 of Plan Z3 said to measure it again with this code). With 3.0° the depth tilt is within **−0.62, −0.19, +0.10, +0.05, −0.47°** of the truth: **pass** (spec 9 §6.1, within 1°).
- **The camera sits 0.7-4.0° lower than the servo reports**, and it changes between power-ons (A: −11.1° then −12.7° for the same command). On the servo alone the 1 m ball read 108-166 cm and the 2 m ball 3.6-6.5 m (the ball finder's size check then refused it). The depth follows the change.
- **tilt0 3.3° → 0.7° (owner, 2026-10-28: yes):** 3.3 + the median true fix (−2.58°). With 3.3° two of five fixes were past the 3° trust limit and dropped; with 0.7° the true fixes are +1.85…−1.38°, all inside. The trust limit stays 3° (owner: a calibration that is off is not a reason to loosen a safety check).
- **Replays with both** (`cq-objects`, ball x − 8 cm from the lens): A 1 m **93 cm** and **101 cm**, B 2 m **223 cm** (pass: 10 cm at 1 m, 25 cm at 2 m); the fix trusted on every picture of all five recordings. The old values (4.1°, 3.3°) gave 85 cm and 135 cm and dropped the fix in four of five.
- **The ball finder missed the ball in two recordings even at the right tilt** (A 2 m, B 1 m): the size is right (13.3-14.0 cm), but the roundness was 0.55 and 0.66 against `MIN_ROUND` 0.66 (the ball's blue spots leave holes in the green mask). A Plan Y limit, not depth: **a small follow-up after Plan Z3** (fill the holes before measuring roundness).

### 161.3 Heights: the bed edge and a box
- **Method:** `Seeing` over 20 pictures of a 10 s recording; points within 60 cm either side of straight ahead, counted by class in 10 cm bands of distance from the lens.
- **The bed** (the owner: front 1.0 m from the lens, the panel's underside **15 cm** up): floor only to 0.80 m; **0.80-1.00 m: ~11 000 points high (10-20 cm)** (the panel's lower edge), ~94 000 above 20 cm (the panel), floor seen through the gap under it; low and high marks behind it (under the bed). Earlier at 1.4 m: the same pattern at 1.10-1.40 m.
- **A box** (~10 cm, by its size in the picture) at ~70 cm, left of centre, with the bed behind: **60-80 cm: ~2 900 points low, ~120 high**.
- **Pass** (spec 9 §6.2 for this plan): neither the box nor the bed edge shows as floor within 1 m.
- **The depth puts things ~10 cm near:** the bed at 0.85-0.95 m for 1.0 m and 1.20-1.35 m for 1.4 m - on the safe side and inside spec 9's 15 cm. No chair was tried (the bed covers "above 20 cm").

### 161.4 The safe band (owner, 2026-10-28)
- **The "high" band stays 2-20 cm** (`heights.clear_m` 0.20): anything up to 20 cm above the floor is an obstacle; the tank's height was not measured against it (owner: keep 20 cm).

### 161.5 Found on the way
- **A switch on the tank toggled wrong** (owner) made `cam_set` answer `COMMAND_TIMEOUT` while telemetry still flowed; once it was set right the camera moved. A restart also puts the camera back to level, so a check at the driving tilt sets it again after every power-on.

## 162. Plan Z4 floor checks: the room map (2026-10-28/29)

Plan Z4 Task 6, the owner present and driving with the phone; `cq-map --live --record` only watched (it never drives; the camera tilted to −15° first). Numbers from `cq-map`'s once-a-second status lines and its report, and from scratch scripts replaying the same recordings (the map printed in 10 cm squares around the start at chosen pictures); recordings deleted afterwards (they show the home).

### 162.1 Rate
- **10-22 map updates a second** (status lines: mostly 12-17 / s in the first run, 19-21 / s standing in the second, every picture through depth): **pass** (spec 9 §3.8: 10 or more). Not stale after the first second.

### 162.2 A drive with a box and the bed (recording A)
- About 90 s standing at the start, then a short drive (the path from the pose: x 0 to 1.1 m, y 0 to −1.9 m, ending at (0.40, −0.46) turned +57°); 2 205 pictures (all with depth and height marks), 1 587 echoes used; 20.9 m² seen, 531 low and 1 332 high cells blocked.
- **The box** (~10 cm, ~65 cm ahead, left of centre): marked low at x 0.6-0.8 m, y +0.1-0.3 m while standing (a few high cells on its top, within the depth's noise at the 10 cm boundary); **still marked at the end**, after the tank had moved and turned (the sensor's last echo, 56 cm, is the box): **pass** (memory).
- **The bed edge**: a high band ~1 m ahead while standing; at the end the band lay 10-20 cm farther (x 1.0-1.3), never shown as floor (see 162.3 for why it moves).
- **The same answer twice:** two replays of recording A gave the same report (2 165 pictures used, 1 587 echoes, 20.9 m², 536 low, 1 333 high; 198 s on the laptop). (The live run used 40 more pictures: the newest picture wins while depth runs.)

### 162.3 The bed edge and the distance sensor (recording B)
- The tank ~1 m in front of the bed, facing it (panel underside 15 cm up, §161), ~90 s standing, then 39 cm forward and standing.
- While standing the bed band was first at x 1.0-1.1 m and **settled at 1.2-1.3 m after ~30 s** (the depth picture's scale fit moving; §161 found depth ~10 cm near at this range); the nearer marks were cleared by floor seen there. After the drive it stayed at 1.2-1.3 m and **was never cleared**.
- **The truth:** the sensor read 1.11 m at the start and 0.71 m at the end, both putting what it hears at 1.23 m from the start; **the owner's tape: tank front to the panel 70 cm**, so the panel is at 0.39 + 0.13 + 0.70 = **1.22 m**. The map is right: **pass** (spec 9 §6.2 for this plan: the overhang is never shown free; the sensor never clears a high mark).
- A small high patch appeared ~45 cm ahead on the left while standing (the owner's foot or hand) and stayed (out of view after the drive): memory works both ways.

### 162.4 Not checked on the floor
- **Stale:** covering the camera doesn't make the map stale (dark pictures still arrive); the flag is checked by `test_live_stale_reported` and the same rule (`map_state`) was floor-checked in Plan Z1 (§157.2).
- **A two-minute loop of the room:** the drives were short; Plan Z5's wander covers the room.

## 163. The tank's body, measured (owner, 2026-10-29)

Plan Z5's final review (C1) found turns on the spot unchecked against the body; the fix used cautious placeholders (front 14, rear 14, half-width 11 cm). The owner measured the tank with a tape, from the turning centre (halfway between the tracks, the pose's point), tracks included:

| | Owner (inches) | cm | `Limits` (rounded up to 0.5 cm) | Placeholder |
|---|---|---|---|---|
| Front (frontmost point) | 5 | 12.7 | `body_front_m` 0.13 | 0.14 |
| Rear (rearmost point) | 3.5 | 8.9 | `body_rear_m` 0.09 | 0.14 |
| Width (outer track edges) | 9 | 22.9 → half 11.4 | `body_half_w_m` 0.115 | 0.11 |

- The sides were **wider than the placeholder** (11.4 vs 11 cm): the fan's 12 cm map check on the tank's centre leaves 0.5 cm at each side. A turn on the spot now needs 19.4 cm clear round the centre (the front corner, hypot(13, 11.5) = 17.4 cm, + 2 cm), was 19.8.
- `drive.yaml` may still only make the body bigger. A body wider than 11.5 cm now widens the fan's map check to its half-width + 0.5 cm (`SIDE_MARGIN_M`), so the sides stay clear (`test_a_wider_body_keeps_its_sides_clear`). Routes keep `ROBOT_R_M` 15 cm (a constant): with a much wider body the fan refuses what a route allows and the run ends `blocked`, never a touch.

### 163.1 Two behaviours beyond AI engine LLD §18.7, approved (owner, 2026-10-29)
Added in Plan Z5's final-review fix pass (review C1); the owner approved both before the floor runs:
- **Too near to turn, the look turns the camera:** a look whose turn on the spot isn't safe pans the camera through −45°, 45°, −90°, 90° instead (`LOOK_PANS`).
- **Too near to turn, drive out first:** a turn on the spot is refused there, and the fan offers its forward curves; the tank drives out to where it can turn. It never reverses (no rear sensor).

## 164. Floor runs 1-2 and the body checked along every move (owner, 2026-10-29)

**Run 1, `cq-drive wander 120`** (recording replayed with the map, path from the pose filter): `done` after 120 s, **no touches** (owner), smooth driving; 23.6 m driven but all inside ~2 × 2.4 m by one corner of the bed, back and forth between two ends ~2.3 m apart (12 short stands, mostly turns on the spot at the ends). The map: 24.6 m² seen, 7.7 m² of it marked. Wander only picks spots on floor already seen, 1.5-2 m away, mostly ahead - it shuttles in a hemmed-in patch (owner: it should go round the room; a wander change is to discuss later).

**Run 2, `cq-drive explore`:** `blocked` after ~30 s and 0.7 m. The camera pictures show the tank beside the bed: its side panel ~15 cm to the right, its corner leg ahead-right, open floor ahead-left and left. The map's marks were right (high: the panel hangs ~15 cm up). The way on was behind-left (bearing 142°): the full-circle turn check (19.4 cm needed, 15 cm there) refused turning on the spot, and every forward curve passed the leg ~11 cm from the centre (the body 11.5 cm): refused, rightly. Three looks from the same spot ended it.

**Decision (owner: option A):** check the tank's real shape along every move. For each curve and each turn on the spot, the body's rectangle (front 13, rear 9, half-width 11.5 cm, §163) is rolled out along the move and its outline checked against the room map: the front edge keeps 5 cm (as the front point did), the rest of the outline 2 cm. A turn on the spot is checked only for the way it turns (here left passes, right is refused). The tank already that close may still move as long as no part of it gets nearer. This replaces the three rough checks (the centre 12 cm off, the front point, the whole turning circle). Option B (a short slow reverse along the way it came) left out unless A isn't enough: nothing sees behind the tank.

- **As built:** the outline (front edge, rear edge, both sides, a point every 2.5 cm) is checked at poses at most 5° / 2.5 cm apart along the 1.5 s roll-out; a turn on the spot 90° round (the chase's last turn: as far as it turns), each way on its own. "No part nearer": the sum over the outline of how far each point is inside its margin never grows. Checked on the map as given and on its marks alone: unseen floor grown round a seen mark reads 0 everywhere when the tank stands in it, and every turn passed (found writing the tests). The look turns left, or right when only that way is clear, or pans the camera. Tests: `test_beside_the_bed_it_turns_away_not_into_it`, `test_driving_on_past_the_bed_leg_is_refused`, `test_the_rear_is_checked_when_turning`, `test_standing_in_grown_unseen_space_still_checks_the_marks`, `test_the_look_turns_the_way_that_is_free`; all simulated rooms pass.
- **Correction (replaying run 2's spot through it):** turning left there is **refused too, rightly**. Turning left on the spot swings the tank's rear to the right: the rear-right corner sweeps out to 14.6 cm from the centre, and the bed panel was ~15 cm off (the map's cells are 5 cm). My first reading ("turning left moves every corner away") was wrong. At that exact spot only backing out was safe; the next step is the owner's (keep routes where the tank can turn round, and/or a slow reverse along its own track).

## 165. Routes keep room to turn round; a short slow reverse out of a pocket (owner: C and B, 2026-10-29)

After §164: at floor run 2's spot every move but backing out was rightly refused. The owner chose both:

- **C - routes only where the tank can turn round.** A route keeps the tank's centre at least the body's turning circle + 2 cm from anything: hypot(13, 11.5) + 2 = **19.4 cm** (was `ROBOT_R_M` 15 cm), worked out from `Limits` so a bigger body in `drive.yaml` widens it too. Explore's frontier uses the same distance (a frontier must be reachable). Near the start the escape rule stays (cells no nearer than the start may be used), so a tank put down in a tight spot can still route out. Cost: gaps under ~39 cm get no route; a 46 cm doorway leaves 23 cm each side.
- **B - a short slow reverse, only when boxed in.** When every forward curve has been blocked for 3 s (`BLOCKED_GIVE_UP_S`) and turning on the spot is refused both ways, the tank backs straight up at the slowest smooth speed (18 cm/s), at most **20 cm** or 2.5 s, then looks again. Allowed only where it just drove: every pose of the 20 cm lies within 5 cm of the tank's own recent track (the last ~1 m driven forward), and the body's outline along it passes the §164 check. Nothing sees behind the tank, so: never faster, never further, never off its own track, stop at once if the check fails part way; two reverses starting within 50 cm of each other end the run `blocked`. The camera stays ahead (it can't see behind either). STOP, deadman, link loss and the Uno's rules are unchanged; the Uno's brake only looks forward.
- The laptop side gains reverse: the speed ramp handles a backward command the way it handles forward ones (the dead-band crossed in one step), and `drive_rate` gets a negative `v` (the bridge takes −100…100 already, bridge LLD R4).

### 165.1 C made soft (owner: C-soft, 2026-10-29)
- **The hard limit closed doorways:** with 19.4 cm required, simulated explore no longer went through 46 or even 60 cm doorways (77 % seen). The 5 cm cells round a doorway's edges outward by up to a cell, and the 10 cm route grid takes the worst of each 2 × 2: ~5-7 cm lost each side, so a doorway needs ~55-65 cm. My "46 cm still passes" was wrong.
- **As built (owner):** routes may still come to 15 cm (`ROBOT_R_M`) from things, but cells nearer than the turning room (`turn_room_m(lim)` = 19.4 cm) cost **4×** (`TIGHT_W`): a route keeps room to turn round wherever there is another way, and still takes a narrow doorway when there isn't. Explore's frontier stays at 15 cm. All 16 simulated rooms pass, doorways included. `test_routes_keep_room_to_turn_round_where_they_can`.
- **What really made run 2's pocket:** replayed at 8.5 s, the route was fine (25 cm from the bed); the way on was 132° to the left, the old full-circle check refused turning on the spot, and the fan drove forward into the pocket instead. With §164's check the planner now turns left on the spot there (`choose` → spin left; right refused). So A prevents that pocket; C keeps routes out of narrow strips; B backs out when it happens anyway.
- **B as built:** `RoamSkill` keeps its last ~1 m driven forward (`track`); a reverse starts after 3 s with every curve blocked, or after a full look round with no way on, only if neither turn on the spot is allowed. Straight back at v_min (the ramp: from standing to −18 cm/s in one step, never a turn, stops at once), at most 20 cm or 2.5 s, re-checked every tick; then a look. The chase doesn't back up (its 3 s blocked rule stays). Tests: `test_boxed_in_it_backs_out_slowly_along_its_own_track`, `test_no_track_behind_no_reverse`, `test_backing_out_twice_in_the_same_place_ends_it`, `test_backing_up_is_the_slowest_speed_straight_and_stops_at_once`, `test_backing_up_sends_a_negative_speed`.

### 165.2 Floor run 3, `cq-drive explore` again: stuck in its own blind zone (2026-10-29) - open
- `blocked` after ~25 s, 0.2 m driven, 8.5 m² seen; it never backed up. The tracks moved (encoders) for the first 5 s; then the skill sent only STOP for 12 s.
- **Cause:** the camera never sees the floor within ~25 cm of the tank, and on the fan's map unseen floor within 30 cm (`GROW_UNSEEN_M`) of a seen mark counts as the mark - here a 2-cell mark 28 cm ahead-left grew over the floor round the tank. Every turn took the outline's front edge into that grown space (left after 40°, right after 5°), so §164's check refused both; forward too. On the marks alone, both turns pass.
- **Tried, not kept:** (1) the grown map checked more loosely (only the nearest point never nearer): brought back §164's hole - the simulated tank beside an unseen wall turned its corner to 4.6 mm (`test_no_turn_on_the_spot_scrapes_a_wall`). (2) Floor the body has covered counted as known free (no growing into it): right in itself, but not enough here - the front edge still meets grown space just ahead. Smaller grow distances (20, 15 cm) didn't free it either.
- **B didn't fire** because it backs straight along the current heading over the tank's own track; the tank had turned ~70° since driving in, so straight back wasn't on its track. As built, B only helps when the tank hasn't turned since it came in.
- Next: the owner's decision (see the conversation of 2026-10-29).

## 166. No more per-case rules: a cost map for driving on the map; LeRobot later (owner, 2026-10-29)
- **The owner:** "we can't make it rule based - read our guideline doc" (spec 0 §1.1 principle 3, §153). Floor runs 1-3 had each been answered with a new rule (grown unseen space, the escape exception, the "no deeper in" sums, the 4× weight, the reverse's track rules), and each broke another case. Today's uncommitted experiments (far-side growth, looks at the start and when boxed in, footprint clearing) are dropped.
- **Agreed: a cost map, the standard way (ROS 2 Nav2's costmap + local planner + recovery):** one cost per cell from the map's evidence - known obstacle forbidden, near one costly by distance, never seen costly but not forbidden; one body check, the outline swept along each move, forbidden only by known obstacles; routes and the fan use the same costs; speed falls where the way ahead is unknown or tight; when nothing is possible, one recovery sequence (look round, back up a little, `blocked`). The sonar's stop and the Uno's brake, deadman, link loss and STOP stay. Accepted trade-off: a thing never seen can't forbid a move, so in a spot it never looked at the tank may touch it slowly, never head-on. Next: AI engine LLD §18.6-§18.7 rewritten with diagrams, then a plan; no code before.
- **Hugging Face LeRobot (discussed):** an open library for robots that learn from recorded examples (record driving by hand, train, the model drives); SmolVLA is its small vision-language-action model (450 M parameters). Mostly arms; no good small-mobile-robot navigation examples found. **Agreed: later, as a "teach by showing" layer on top of the cost map and the safety rules** (e.g. nudge the ball, follow me), plus a converter from `cq-record` recordings to its dataset format; its SO-101 arm fits principle 6.
- **Training on the owner's laptop (Apple M1, 7-core GPU, 16 GB):** LeRobot's own reference times are on an NVIDIA A100 - ACT 100k steps ~1.5 h, SmolVLA 20k steps ~5 h. The M1's GPU is roughly 30-60× slower than an A100 for this (rough: ~2.6 vs ~150+ TFLOPS, and PyTorch's Mac backend less efficient), so: a small ACT policy on fewer steps - hours to about a day; SmolVLA fine-tuning - weeks, not practical; running a trained model on the M1 - fine (a community MLX port reports ~0.1-0.2 s per 50-action chunk on an M5 Pro; the M1 slower). Practical path: train in the cloud (Colab / HF Jobs), run on the laptop. Estimates to be replaced by a timing run of a few hundred steps when we get there.
- **Cloud training cost (searched 2026-10-29, list prices from secondary sources - check before paying):** Hugging Face Jobs: T4 $0.40/h, L4 $0.80/h, A100 ~$2.50/h (A100 row seen only on mirrors). Google Colab: Pro $9.99/month for 100 compute units ($0.10 each); a T4 burns ~1.76 units/h (~$0.18/h), an A100 ~5.4-15 units/h (~$0.54-1.50/h), A100s not guaranteed; the free tier has T4s with session limits. Per run (LeRobot's A100 times × these prices; a T4 taken as ~6-8× slower than an A100): ACT ~$1-4, SmolVLA fine-tune ~$3-13; a first experiment fits in one $9.99 Colab month.

### 166.1 The cost-map design approved; a new plan (owner, 2026-10-30)
- AI engine LLD §18.13 approved ("1 ok"): costs per cell (lethal / near / unknown / free), the body as a floor sensor, one per-point keep-out of 7.5 cm, speed from cost, routes on the same costs, recovery look → turn → back over known-free floor → `blocked`. The simulator's bar stays: the body never nearer than 5 mm to any box.
- Checked first on the floor-run recordings with a scratch script (LLD §18.13.10): run 1's path at a median 25 cm/s; run 3's spot free to turn; run 2's spot refused everywhere (it wouldn't have been entered).
- **Plan Z6 - the cost map** ("2 yes a new plan"): branch `plan-z6` from `plan-z5`; Z5's floor checks folded into Z6's; both merge to `main` together after Z6's floor checks.

## 167. The distance sensor's echo shared along its arc (owner: option B, 2026-10-30)
- **Found in Plan Z6 (simulated explore):** Z4's sensor model gave every cell on an echo's ±12° arc a full hit, so an echo off a door's jamb drew an arc across the opening and closed the doorway (the sensor's marks switched off: 46 and 60 cm doorways fully explored).
- **The trade-off, as the Z6 final review measured it:**
  - **A (Z4, full hits):** a thing only the sensor hears is remembered; doorways close.
  - **B (the standard model, one hit shared by the arc's cells):** doorways stay open; a wall facing the sensor is marked after ~1-2 s of echoes; but a thing only the sensor hears (glass, a thin leg depth reads as floor) is **never remembered where the camera sees floor round it** (each arc cell gets 0.85 / ~8 per echo against the camera's -0.4 per picture). Straight ahead it is still caught by the live echo, the 10 cm sonar stop and the Uno's 15 cm brake; a turn's corner could brush it.
- **Owner: B** ("ok b is it"). Watch for it on the floor runs. `SonarModel.update` → `RoomMap.hit(arc, "low", 1 / len(arc))`.

## 168. The narrowest gap: 50 cm for now (owner, 2026-10-30)
- Plan Z6's simulated explore through a gap in a wall: 50, 60 and 80 cm - through and back, `done`, 100 % seen; **46 cm** - the far room 100 % seen, but coming back it can't line up from an angle (23 cm body, 7.5 cm keep-out each side, the map's 5 cm cells) and ends `blocked`.
- **Owner: "let it be 50 cm, then we will work on the narrower gap."** The 46 cm case stays in the tests as a strict expected failure (it fails the suite the day it passes, so the mark gets removed). Later work: lining up for a narrow gap (backing off and turning to face it).

## 169. Wander explores; obstacles marked only to 1.5 m (owner: "do both a and b", 2026-10-30)
- **Z6 floor run 1 (wander, stopped by the owner after 70 s; replayed through the real code):** 12.5 m driven, one 5 s look round, but only in a 2 × 3 m strip beside the bed - it turned back at the strip's ends with the bed 0.6-1.0 m ahead on the sonar, never went round the bed.
- **Why (measured):**
  - Wander aimed only at floor it had already seen (LLD §18.7) - the far side of the bed was never a candidate.
  - The map shrank the room: 6.5 m² of obstacle marks; at the end 86 of 108 wander candidates were within 30 cm of a mark. Each picture's own marks against the sonar's echo at the same moment (283 pictures, ±12° cone, 5th percentile of marks): ratio 1.07 at 0.8-1.2 m, 0.97 at 1.2-1.6 m, **0.87 at 1.6-2.2 m**; about 2/3 of the final marks were made from 1.5-2 m away. (The sonar can miss soft or slanted things, so this is strong evidence, not proof.)
- **Owner: both** - "wander is all about exploring and testing".
  - **A:** obstacles trusted to 1.5 m (`mark_max_m` 2.0 → 1.5); floor still to 3 m.
  - **B:** wander aims only at reachable spots and prefers places it hasn't been near (0.5 m) for 60 s (LLD §18.13.12).
- **Changed while building B:** unseen floor as a destination was dropped - in the simulator it picked a spot behind a wall it hadn't looked at yet and touched the wall turning towards it. Seen floor + "go somewhere new" drifts to the edge of what it has seen and on, like explore, without that risk.
- **Measured:** A on run 1's recording - obstacle area 6.5 → 2.1 m², usable wander spots 22 → 42 of 108. B in the simulator - about the same ground covered as before (its perfect camera already shows the old wander the way round); the floor run decides.

## 170. Backing off a mark on the tank's own corner (owner: "yes", 2026-10-30)
- **Floor run 2 (wander 2 min, after §169):** it roamed a 2.9 × 3.2 m area in new directions (13.9 m, 27.7 m² seen, vs a 2 × 3 m strip before), then ended `blocked` at 82 s.
- **Why:** an obstacle mark appeared 5-15 cm ahead-right, on the front-right corner of the tank's outline, after the tank got there (the camera can't see within 25 cm; the sonar said 43 cm ahead, so the mark is probably a little misplaced). Turning either way was rightly refused (the corner would sweep through it). **Backing was refused wrongly:** the "back only over floor known to be clear" check also tested the cells the body already covered, including the marked corner.
- **Fix:** when backing, a cell is fine if it is known clear **or the body covers it now** - the tank is standing there. The body rule still holds (no point nearer a mark than it is now), so a mark behind still stops it. On the run's recording: backing 5, 10 and 20 cm now allowed at the stopping point.
- This also covers LLD §18.13.10's run-2 case ("ends blocked, the safe answer"): with clear floor behind, it backs out now.

## 171. One false mark beside the body froze the tank: the body's gap measured exactly; obstacles trusted from 35 cm (owner: "yes do both a and b", "yes", 2026-10-31)
- **Floor run 3 (wander 2 min, after §170):** 6.2 m driven, 19 m² seen, no touch; ended `blocked` at 45 s.
- **Why (recording z6-w3, pictures looked at locally and deleted):** at 33.2 s a single 5 cm obstacle cell appeared ~20 cm right and 15 cm ahead, at the picture's bottom edge (~25 cm from the camera). The floor there is flat: the marble's dark inlay stripe read as raised. Pictures from 45 cm had shown the same spot as floor. A second one appeared during the camera's look round. Then the body rule ("no point nearer to a mark than it is now", each point its own, distances from cell centres) froze every move: the map rounds distances to 5.0 / 7.1 / 11.2 cm, so driving on, backing and turning each moved some point from a 7.1 to a 5.0 reading, even sliding past at the same gap.
- **A - the body as a whole (as built, `Footprint.allowed`):**
  - No point nearer than the keep-out (7.5 cm), or - when the body already is nearer - than the body's closest point is now, 5 mm aside (`GAP_TOL_M`: the pose and the 5 cm map can't tell less).
  - Gaps are **exact**: from each body point to the nearest obstacle cell's centre, wherever a mark is within 15 cm (`CostMap.gap_many`); farther, the map's distance (already past any keep-out).
  - **No obstacle may come inside the body's outline** (`_inside`), unless it already was - the review I1 rule (a leg under the front edge), which a distance floor alone can't keep once the gap is under ~1.7 cm (the body's points are ~2.4 cm apart).
  - **Under 3 cm already, the move must end further off** (`SLIDE_MIN_M`, owner): no sliding along a thing whose cell overlaps the track (the bed's leg, 1 cm); backing away still allowed.
  - Two tries that failed on the way, kept for the record: the body's gap from cell centres let a turn pass 4 mm from a wall (both read 5 cm); a 1 cm distance grid made every obstacle fill its whole cell, refusing the §164 bed turn (5.4 cm from the cell's edge).
- **B (dropped the same day, §172) - obstacles trusted from 35 cm** (`Ranges.mark_min_m` 0.35, `config/map.yaml`, a settings file may only lower it). Measured on runs 1-3 (6 000 cells, by distance from the camera when first marked): under 35 cm only 13 cells (0.2 %), 12 of them on floor earlier pictures had seen clear, and they stay to the end (the blind zone: nothing re-sees them). The floor there is still seen; the sonar covers straight ahead.
- **Measured on the recording:** at the run-3 stopping point driving on and backing 5-20 cm are now allowed (turns rightly refused: one corner would sweep through the mark, the other pass 2.6 cm off).
- **Replayed with A and B (the wander skill on the recorded map and pose):** the false marks aren't drawn; at 34.5 s it turns left toward its route instead of stopping, and the replay never ends `blocked` (after that the recorded tank stood still, so the replay can't say more - the next floor run will).
- **Tests whose numbers moved (classified with measurements, none loosened):** the box-turn test's right turn ends exactly 7.5 cm off (the rounding read nearer) - allowed now, a box one cell nearer refused; the corridor test's right wall started at -0.15 (its cells overlapped the track, not "15 cm" as written) - moved to -0.175; four depth tests had their objects 5-30 cm from the camera - moved past 35 cm where a pixel allows, the two board heights checked without the near limit.
- **The 46 cm doorway (§168) now gets through** in the simulation.
- **Open, the next design (owner: yes):** turning on the spot beside a wall the camera hasn't seen (it looks along it). In the simulation 15 cm from a wall the turn passes 4.6 mm off it (5 mm wanted). **This change pushed it under:** the exact rule allows a curve the 5 cm rounding refused, and the turn after it ends nearer (before: 7.2 mm; the weakness - turns checked only against seen walls - was there before). Marked a strict known failure until then.
- Planner time 11-21 ms a choice (was 2-12 ms), inside the 50-100 ms tick.

## 172. The Z6 review: one body rule, B dropped (owner: "yes", "drop b", 2026-10-31)
- **Review** (a fresh reviewer, the whole Z6 branch against spec 0 §1.1, §153, §166, CLAUDE.md, the coding standards): no Z5 per-case rules left; safety stops and "more careful only" checks intact; 12 findings, all fixed (owner: "yes"):
  1. **The body could creep nearer** 5 mm per decision: §171's allowance was measured from each new "now" (6.9 → 2.9 cm in 10 steps).
  2. **§171's rule had grown back into three rules** (gap floor, outline check, slide check) with two hand-set numbers - the pattern §166 rejected. Now **one rule**: the exact distance from the tank's rectangle to each mark never drops below min(keep-out, the gap now); a mark inside the outline is a gap below 0. No allowance needed (exact), and none to creep with. The owner's 3 cm slide rule stays on top.
  3. The exact gaps reached only 15 cm out (hard-coded) while the keep-out may be raised: now the look-out follows `keep_out_m`.
  4. §171 understated that this change pushed the unseen-wall turn under 5 mm - corrected.
  5. Docs vs code: "highest cost" (the fan uses the mean), §18.13.2 not marked superseded, a class diagram naming methods that don't exist, the sonar text before §167 - all corrected (LLD §18.13.2-§18.13.6, §5.6).
  6. Backing counted every cell the body touched as known, up to 5 cm of never-seen floor behind the tail: now only marks the body already covers (run 2's corner).
  7. The simulator marked obstacles at any distance: now to 1.5 m like the real depth; a settings file may not lower `mark_max_m` (fewer camera obstacles).
  8. Wander: the 30 cm "open spot" is now the tank's own turning room (`sweep_r_m` + keep-out, ~25 cm); weights named with their reasons (`NOVEL_W` 2: to the side beats visited ahead by more than the noise; behind only ties).
  9. One `ProgressWatch` and one `TurnMeter` for roam, chase and recovery (were copies).
  10. Dead code (`WanderGoal.done`, `Recovery.tick`'s `dt_s`) removed; numbers named.
  11. Planning (6-21 ms) ran on the asyncio loop: now `asyncio.to_thread` (CLAUDE.md: never block the loop). The chase's per-tick cost map: one per tick, as roam - no change.
  12. The box-turn test sat exactly on 7.5 cm: new spot with clear margins (9.1 / 6.4 cm); the overlapping-wall corridor has its own test (it stops: the 3 cm rule).
- **B dropped (owner: "drop b"):** with the simulator seeing like the camera, the 35 cm near limit left a box's side (seen only from closer) off the map and the body passed **3.6 mm** from it (5.3 cm without the limit; 30 cm limit 3.6 mm, 25 cm 5.3 cm). A alone already unfreezes run 3 (with the false mark drawn: driving on and backing 20 cm allowed). The cost: a false near mark like the stripe can still make the tank detour or slow, but not trap it. §171's near-mark measurement stays as a record.
- **The find-ball simulation (owner: option 1):** after wander's open spot became the tank's turning room (~25 cm, review 8), the test's one random path (seed 7) saw the ball only at 76 s and finished at 118 s (body never nearer than 21 cm). Over 10 paths: 9 / 10 within 90 s, median first sight 26 s (with the old 30 cm: 10 / 10, median 29 s) - no real change. The test now runs five paths (seeds 1, 2, 3, 4, 7), each must find it within 120 s.

## 173. Floor run 4: wander after the review (owner: "this much better run", 2026-10-31)
- **Run:** `cq-drive wander 120 --record recordings/z6-w4`, the tank on the floor, owner present. 97 s driven, the map grew to 31.7 m² (from the recording's telemetry and the console).
- **Owner:** "it was able to avoid the chair, get out of tight spot". It touched nothing.
- **The tight spot (37-51 s):** it drove at a thing ahead and slowed to a stop with the sonar at 18.5 cm; the ways out ran once (a 45° turn, a 9 s look round, a turn on the spot) and it drove on. No second stuck in the remaining 46 s.
- **The end, 97 s: a STOP from another page, not from the owner.** The drive page (`basic_drive.html`, "hidden page / closing = stop") sends STOP when it goes hidden - a screen locking, a tab or app switched. The sonar read 1.35 m clear; the engine ended the run on the refusal (STOPPED), as designed. Safety feature, no change; for floor runs keep no drive page open, or keep its screen awake.
- **Three "deadman" ends at 38-42 s** each came right after the tank had stopped: the engine sends one zero drive_rate and stops refreshing (FRESH_FOR_S), and the bridge's deadman then ends the zero-speed primitive. Pictures and telemetry had no gaps (largest picture gap 0.29 s, at the start). Harmless, no change.
- **Open (owner):** it wandered into other rooms through open doors. Wander has no play area: every reachable floor is a destination. To design next.

## 174. A play area, only when asked (owner: "a, but i want it to go to other rooms", "Circle only when asked", "yes", 2026-10-31)
- **Asked after run 4 (§173):** the tank wandered into other rooms through open doors. Options: A a circle round the start; B doorways as walls (per-case, fragile - not chosen); C later, a child drives the fence. **Owner: A, but it should still go to other rooms - so the circle only when asked.**
- **As built (AI engine LLD §18.13.16):** `cq-drive wander|explore|find ... --area M`; without it, unchanged. Outside the circle the cost map is lethal, so every part that respects walls keeps it in - no rule per skill. Not a safety feature.
- **Two things the simulation found, fixed the general way:**
  - Wander only looked for spots 1.5-2 m away, so in a 1 m circle it found none and ended `blocked` at once. Now, when none that far is open, it looks 0.5-1.25 m away. Without an area all wander simulations are unchanged (they never fall back); a unit test that pinned "walled in 2.2 m across: no destination" now says "a destination inside the walls, never behind them", plus a 0.9 m box that still gives none.
  - Find with the ball outside the circle chased, got stuck, lost it and saw it again forever. Now a target in lethal space (after its own marks are set aside) ends the chase `blocked` at once - the same for a ball inside a wall or under a high edge.
- **Tests (simulated room):** wander in a 1 m circle (two paths) never puts a body corner outside it, touches nothing; explore in a 1 m circle says `done` with under 80 % of the room seen; find with the ball 1.6 m away and a 1 m circle ends `blocked` inside it; `--area` refused for goto, 0, negative and NaN.

## 175. Floor run 5: wander in a 1.5 m play area (2026-10-31)
- **Run:** `cq-drive wander 120 --area 1.5 --record recordings/z6-w5`, on the floor, owner present. Ended `done` at 120 s: never stuck, no ways out needed, no STOP; the map 21.9 m² (console).
- **Measured by replaying the recording's pose** (the same pose filter as the run - encoders + gyro, so its own estimate; §144: ~4 cm per 2 m): the tank's furthest body corner was **1.24 m** from the start (the circle 1.5 m); 20.8 m driven; nearest sonar echo while moving 0.38 m.

## 176. Turning on the spot beside a wall never seen: over seen floor, unseen only as a last resort (owner: "b", then "yes", 2026-10-31)
- **The problem (the strict known failure since §171):** the corners sweep 17.4 cm from the centre when turning on the spot; the camera can't see floor within ~25 cm of itself, so a wall right beside the tank may be on no map. In the simulation, starting 15 cm from a wall it hadn't seen, a turn passed **4.6 mm** off it.
- **How often on the real floor** (the five recordings replayed: at each turn on the spot, the cells its outline sweeps in 90°, minus those under the body, checked against the map's "seen"): run 1 0 of 9, run 2 **5 of 9**, run 3 0 of 4, run 4 **6 of 14**, run 5 0 of 32 - 11 of 68, all the first turns of a run. None touched anything.
- **Options:** (a) look first - the camera can't see that strip (its 25 cm blind zone), not chosen; (b) turn only over seen floor, else drive forward first (owner: "b"); (c) accept as a play tolerance.
- **(b) as first built failed floor run 3's layout** (the simulation): a small box 17 cm ahead-left blocks driving on, the unseen sides block turning, the unseen floor behind blocks backing - `blocked` at the start (before: it turned and went on). Strict (b) also broke §166's rule "floor never seen costs something but is never forbidden". **Owner: "yes" - unseen floor in a turn's sweep only as a last resort:**
  - the planner's fan offers a turn on the spot only over seen floor; otherwise its forward curves (it drives out first);
  - the ways out may still turn over unseen floor when nothing else is allowed (as before), the body's rule always kept;
  - the chase's search turn (a ball behind) curves round instead, turning on the spot only when no curve is allowed; turning to face the ball at the end keeps the body's rule only (the alternative is stopping).
- **Not covered:** boxed in at the start by something seen ahead with an unseen wall at the side, the last-resort turn can still pass near that wall (in the five runs all 11 such turns were the planner's choice, none the ways out's).
- **Tests:** the unseen-wall turn (strict known failure) now passes; a strip 15-20 cm off the side refuses the turn whose corner sweeps it (17.4 cm) and allows the other (14.6 cm), allowed as the last resort, the body's rule never relaxed; goto a ball behind at the start (on the map) curves round and reaches it; floor run 3's layouts and "nothing seen: look, turn, blocked" unchanged.

## 177. Floor run 6: starting beside a wall (2026-10-31)
- **Run:** `cq-drive wander 120 --area 2 --record recordings/z6-w6`, the tank started 3-5 cm from a wall, facing along it; owner present. Ended `done` at 120 s, never stuck, no STOP; the map 26.0 m².
- **The start (§176):** it drove forward along the wall for 4.7 s (2.0-6.7 s) before its first turn on the spot. **0 of its 14 turns on the spot swept floor never seen** (the §176 replay; runs 2 and 4 had 5 and 6, all at the start).
- **The play area:** furthest body corner 1.72 m from the start (circle 2 m); 22.6 m driven; nearest sonar echo while moving 0.42 m (the replayed pose, §175's method).
- **Nine deadman stops while driving (57-78 s)** - not after a stop as in §173. Each sat in a gap in the pictures from the tank (0.5-1.4 s; the run's median gap 0.068 s), with smaller gaps in its telemetry at the same moments (0.28-0.37 s): the tank's WiFi stalled, so the engine had no picture to plan on, stopped refreshing (FRESH_FOR_S 0.5 s) and the bridge's 0.3 s deadman stopped the tank - the safety working as designed. Not the new code: the skill's tick is 15 ms typical, 42 ms at most (the simulation, profiled; the turn check is not among the costs). Runs 4 and 5 had no picture gap over 0.5 s. Where the tank was then (far side of the circle) to be compared with the WiFi next time.

## 178. Find the box; the bands on the map are not the floor's pattern (2026-10-31)
- **Floor run:** `cq-drive find box --area 3 --record recordings/z6-f1` (owner: no ball to hand; the box in the room). Stopped by Ctrl-C at ~2.5 min (owner: "going in circles"). It never chased: YOLO-World passed its threshold for "box" in 2 of 767 pictures (best 0.44; a thing needs 3 sightings in 0.5 s, `CONFIRM_HITS`) - "toy" (a toy car) in 16 (best 0.86). The pictures are dim and washed out.
- **The circling:** it shuttled five times along one strip ~1.5 x 2.6 m. Its map (replayed) had two long bands of obstacle cells, mostly **high** (10-20 cm), either side of that strip: it was walled in. Owner: the bed's sides, where the box was, were never visited; there are flat brown-orange inlay strips in the floor there - "the floor will not be uniform, it will have pattern, so you need to take care of that".
- **Measured on the replay:** the band cells' high points were read 0.75-1.5 m from the camera (69 % beyond 1.0 m; median height 15 cm); low ones the same way (76 % beyond 1.0 m). Trusting obstacles only to 1.0 m: 1424 → 148 blocked cells, the bands gone, run 4's chair still mapped (2106 → 497 cells there) - but in the simulated rooms explore then has to go within 1 m of every wall and four explore tests ran out of time (nothing touched, the whole room seen).
- **Pictures of the band points** (painted, kept local, deleted): they lie on **real walls and furniture** (a wall's base, suitcases) seen 1-1.5 m away, not on the strips.
- **Three stand-still looks** (`cq-map --live --record`, nothing moving; recordings z6-s1..s3): plain marble, a patterned rug and a brown inlay border are **not** read as raised; only the real things (the bed's side, a toy car) are. So the floor's pattern is not what made the bands.
- **Working explanation, to be measured next:** real walls and furniture seen while driving land in the wrong place - depth reads far things ~13 % too near (§169), and the pose drifts over a run with many turns - smearing them across the room as bands. Owner's requirement kept: patterned floors must work; so far they do when standing still.
- **Settled (owner, 2026-11-01): the bands were real.** The room is 13 x 15 ft (~4.0 x 4.6 m) with the 6 ft (1.83 m) bed in the middle and 4.5 ft (1.37 m) either side. The lane it shuttled in (~1.5 m between the bands on the map) is the passage between the bed and the wall; the bands are the bed's side and the wall, ~10 cm wide of the truth. A map from the run's first 40 s and one from its last 45 s put the same cells within 11.7 cm on average - no drift to speak of. The other side of the bed lies ~3.2 m from the start, **outside the `--area 3` circle** (chosen by Claude, not the owner): that is why it never went round. The "working explanation" above is withdrawn; no depth change. Next: `find toy` without an area, the toy car on the far side of the bed.

## 179. Find: look again at a maybe (owner: "yes", "yes", 2026-11-01)
- **Floor run:** `cq-drive find toy --record recordings/z6-f2`, no area, the toy car on the far side of the bed; stopped by Ctrl-C after ~3 min (owner: "not able to find toy ... the toy is in front"). YOLO-World over all its pictures: "toy" over its 0.25 threshold in **1 of 3599** pictures (0.50, at 143 s, the car ~84 px wide on the patterned rug ~1.5-2 m off, just after a turn); under 0.05 in every other. A thing needs 3 sightings in 0.5 s (`CONFIRM_HITS`), so one glimpse in passing was lost. In run f1 (§178) the box had 2 glimpses. On bare marble, nearer, the same car scored 0.86 (f1).
- **Options:** A look again at a maybe (chosen); B a zoomed second look at the far part of each picture (later, if far things are still missed); C drive slower while searching.
- **The rule (A):** a picture whose detector score for the word sought is **0.15** or more but under its threshold (0.25) is a **maybe**, placed on the floor like a sure sighting, never listed by the tracker. In find, a maybe within 3 m, on floor the tank may go (not lethal, inside an area), not within 0.5 m of a spot checked in the last 60 s: the tank stops, points the camera at it, stands until the pictures have been still 1.5 s; confirmed (the tracker's 3 sightings) - the chase starts as before; not, and further than 1 m - it drives to 1 m (routes and the body's rule as always) and looks once more; still not - the spot is remembered as checked and the search goes on. A whole check never longer than 15 s. No safety rule changes.
- **Why 0.15 (measured, every picture of both runs):** maybe moments (sightings more than 3 s apart) at 0.10 / 0.15 / 0.25: f1 box 7 / 7 / 3; f2 toy 1 / 1 / 1; f2 box (not sought) 11 / 8 / 7. About 1-8 checks in 3 min. **A correction to what I told the owner:** a false maybe further than 1 m costs its drive closer too - up to 15 s (the limit), not "under 5 s"; in the simulation the false check took under 15 s.
- **Tests:** the detector keeps a 0.18 box marked unsure only when asked (0.10 dropped); the pipeline hands out unsure sightings as maybes of the newest picture and never lists them; the app passes the nearest maybe of the word sought; in the simulated room a thing recognised for sure only from 1.1 m standing still is found by looking again (the chase reaches it, nothing touched); a false maybe is checked once in 60 s. The simulated camera's view now follows its pan (before: always straight ahead).

## 180. Floor run: find the toy car by looking again (2026-11-01)
- **Run:** `cq-drive find toy --record recordings/z6-f3`, no area, the toy car on the far side of the bed on the rug, the tank where f2 started; owner present. **Ended `done` on its own** (console ticks, ~13 a second): ~950 searching (~70 s), **17 checking a maybe** (~1.5 s, the look still - confirmed without driving closer), 96 chasing (~7 s), then done in front of the car. f2, the same layout before §179: not found in 3 min.

## 181. A single sure sighting is a maybe too (2026-11-01)
- **Owner, after §180:** it missed the car where it was first put; found it only after the owner moved it.
- **The recording (z6-f3, YOLO-World on every picture):** at 32.4 s the car, first spot, ~1 m ahead-left on the marble by the rug, scored **0.64** - one picture (the next 0.11, the one before 0.09). One sure sighting: dropped by the tracker (3 in 0.5 s needed) and **not a maybe**, because §179 as built made maybes only of scores under the threshold - the approved design said "a single sighting, or a weak one"; only the weak half was built. After the move, 0.13-0.19 at 52-54 s started a check, the still look confirmed it (0.4-0.88 from 54.7 s), the chase reached it.
- **Fix:** `ObjectPipeline.maybes()` hands out every sighting of the newest picture, sure and unsure; find checks one only while the thing isn't listed (the chase runs first once it is). No more checks than measured in §179 (its counts at 0.15 already held the sightings over 0.25). Test: one sure sighting is not listed but is a maybe.

## 182. Floor run: the toy car at its first spot, after §181 (2026-11-01)
- **Run:** `cq-drive find toy --record recordings/z6-f4`, the car back where f3 missed it (on the marble beside the rug), the tank where it started; owner present. **Ended `done` on its own** (console ticks, ~13 a second): ~1051 searching (~80 s), 12 checking (~1 s), 39 chasing (~3 s), done.

## 183. Floor runs: goto toy (2026-11-01)
- **g1** (`cq-drive goto toy --record recordings/z6-g1`): `not_found` - sweep, half a turn, sweep; "toy" never 0.15 or more in 474 pictures; the start view (looked at, deleted) showed open floor and no box or car ahead. `goto` doesn't search the room by design (Plan Z1): it looks round from where it stands; owner asked why it didn't explore - offered as a design (fall back to search when not seen).
- **g2** (the same, again): **`done`** - sweep (216 ticks), half a turn (116), sweep (129): seen (0.25+ in 49 of 591 pictures), approached (128 ticks, ~10 s), arrived.

## 184. A thing at the front corner: a small turn first, not standing still (owner: "yes make the change", 2026-11-01)
- **Setup checks before goto** (the camera set as a run starts, one picture through the detector, deleted after): a printed box read "box" 0.36 / "toy" 0.35; a brown parcel "box" 0.37 / "toy" 0.29, then "toy" 0.56 alone - `goto toy` would have driven to them (the nearest "toy"); a toy car at ~2 m not recognised, at ~1.3-1.5 m "toy" 0.75-0.79. A steel flask was the obstacle (not a toy). Noted for later (owner: "make the changes later"): one thing, one name - where two words cover nearly the same box, keep only the stronger.
- **Floor run g3** (`cq-drive goto toy --record recordings/z6-g3`; owner stopped it: "it seems it's stuck"): it drove at the car, stood ~18 s "approaching", then looped look round / sweep / stand.
- **Replayed (the real detector, depth, map, tracker and ChaseSkill on the recording):** the flask ended up just ahead of the front-left corner (its marks 24-31 cm ahead, 12-22 cm left; the body 12.5 cm off); the car 0.85 m at +12°, the route's aim 19° right (round the flask). Every forward curve dipped under the 7.5 cm keep-out (straight 0.4 cm; right curves 2.7-5.1 cm, then away) - refused, rightly. A turn on the spot was never offered (only beyond 35° off), and the body's rule allowed one (15-45° either way) but §176 refused it (the floor beside, never seen). After 15° right 7 forward curves were allowed, after 30° 11. The ways out then looked round (the camera off the car) and turned 90°: the car lost.
- **Fix (general):** when no move is allowed, the planner turns on the spot by `TURN_OUT_DEG` 30° - the body's rule kept, unseen floor allowed as the last resort (§176) - toward the side whose best forward move afterwards scores best; if after neither side a forward move is allowed, it stops as before (the ways out). Replayed: at 4 s and 12 s it now turns right where it stood. The simulated room never got into this corner (before or after: the car reached, ≥ 9 cm clear); the planner test is the floor run's geometry.
- **Later (noted):** the ways out's look round and 90° turn lose a target that is in view.
- **Floor re-test g4** (`cq-drive goto toy --record recordings/z6-g4`; the teal car "toy" 0.57 at ~1.3 m just right of centre, the flask ~0.7 m just left of the line, checked on the camera first): **`done`** - two sweep ticks, ~4 s approaching, arrived.

## 185. Stop nearer the thing: 0.28 m from the lens (owner: "the stop distance is much, we can reduce it", "1", 2026-11-01)
- **Before:** `stop_range_m` 0.40 - arrival once the lens is within 0.45 m of the thing's centre (and within 10°); the lens is 4.5 cm behind the front, a toy car ~10 cm long: the front ~30 cm short of it, more with the coast (slice 1 measured 37-58 cm from the ball, §157).
- **Why not nearer than ~0.25 m:** the thing must stay in the picture to confirm arrival. The lens 17.8 cm up, tilted 15° down, the picture's bottom edge 33° below its centre: the floor is seen from 17.8 / tan 48° ≈ 16 cm ahead of the lens. A centre 25-28 cm out keeps the thing's bottom in view.
- **Owner's choice (option 1): 0.28 m** - the front ~15-20 cm from the thing (a hand's width), to be measured on the floor. The body's rule still ignores the thing's own marks within 12 cm of its centre; the sonar's 10 cm stop, the keep-out and STOP are unchanged; it never touches (nudging needs its own safety design, §157.3). `drive.yaml` may still only make it larger.
- **Test:** 38 cm from the lens it still approaches; at 30 cm it arrives.
- **A test pinned the old number** (`test_the_top_speed_falls_near_the_stop`: the slowest speed at 0.50 m = the old 0.40 + 0.10). The rule is unchanged - the slowest speed from 10 cm before the stop - so the test now checks the rule (0.38 m). Claude pushed `ee5fdbe` with this one test failing (misread the run); fixed in the next commit, 538 passed.

## 186. What the g4 recording shows (2026-11-01)
- **Replayed** (the real detector, depth, map, tracker; the pose every half second): the car recognised in 48 of 57 pictures (median score 0.65) - steady. The tank drove 0.43 m in 3.4 s, curving right (heading 0° → -21°) round the flask; **the body's smallest gap to anything but the car 8.7 cm** (the keep-out 7.5 cm). No stops, no turns on the spot (§184's last resort not needed).
- **Where it ended:** the car's centre 0.46 m from the lens and **20° to the left**; the tank's front ~41 cm from the car's centre. Arrival needs within 10°; at the arrival range and further off, the chase turns to face the thing - or, if that turn is refused (here: turning left swings toward the flask, 8.7 cm off), it ends `done` where it stands. So the long stop distance the owner saw came from two things: the 0.40 m setting (now 0.28, §185) and ending beside the flask without turning to face the car. Tomorrow's floor check measures both.

## 187. Naming and searching before the next floor test (owner: "do all including 2", 2026-11-02)
- **Measured first (throwaway scripts on the z6 recordings, every third picture, pictures deleted after):**
  - **A zoomed second look** (three 320x240 windows of the far band, scaled 2x, through the same CoreML model) found *fewer* "toy" sightings than the whole picture (g4: 13 vs 16 at 0.15; f1 "box": 2 vs 15). Dropped.
  - **The word matters** (YOLO-World in PyTorch, sightings ≥ 0.25 / best score): "toy" vs "toy car" - g4 4 vs 15 (0.97), f3 12 vs 26, f1 4 vs 18 (the car ~3 m away by the door: "toy car" 0.95, "toy" 0.49; looked at, the real car). "cardboard box" scored more than "box" but on dark wooden furniture - false, not used. The dark-blue car (g1) scored under 0.15 for every word tried: light or own training later.
- **Decisions (owner approved all four):**
  1. **Wordings (item 3):** a name in `config/vocabulary.yaml` may list extra wordings, `also: [...]`; the model is asked every wording, a candidate's score for a name is its best wording, and it is reported by the name. `toy` gets `also: [toy car]` (measured above); others only after a measurement. The model is re-exported with every wording.
  2. **One thing, one name (item 2):** after the per-name overlap removal, two boxes of *different* names overlapping nearly completely (IoU ≥ 0.7, as the per-name rule) keep only the stronger (sure or unsure alike): a parcel scoring "box" 0.37 and "toy" 0.29 is a box only (§184's setup check).
  3. **Lost only when looked at (item 4):** the chase counts a thing lost after `LOST_AFTER_S` 3 s *with the camera still and pointed at where it should be* without seeing it; time the camera looks elsewhere (the ways out's look round, a turn) doesn't count. After a way out the camera turns back to it (as before); the ways out's 90° turn, when both sides are allowed, turns toward the thing.
  4. **goto = find (item 5):** one behaviour for both words - look round from where it stands (the chase's sweep, half a turn, sweep), not seen: search the room (wander, looking again at maybes, §179), seen: go to it. `--area` works with both. Both words stay (a child's word and the Logo word).
- **As built (commits 2b9d33c, 7189d4d, 00ad396; AI engine LLD §18.13.21):** the model re-exported with 11 wordings. Through the engine's own CoreML path, old model vs new, pictures (every third) with a sure "toy": g4 14 → 18, f3 25 → 29, f1 16 → 19, f2 0 → 2, w6 16 → 33 - the extra w6 ones looked at: all the real teal car, mostly far off by the door; none false. "box" counts unchanged. A teddy bear in w6 is "toy" under neither model (a wording to measure later). **Tests changed by the decisions, not loosened:** "other words stay" (an overlapping chair kept) became one thing, one name; `--area` refused for goto became allowed; the review-I2 test (the ways out end when the chase searches again) now runs 15 s instead of 6, because time looking away no longer counts toward lost - its check unchanged. 544 passed.
- **A change in how goto behaves (noted after the build):** before, `goto` ended `not_found` after its look round (~30 s); now, like find, it searches until it finds the thing, is blocked, the map goes stale or STOP - with nothing to find it roams the house. For floor runs: `--area`. **Open question for the owner:** what ends a search that never finds - recommendation: search in explore mode (visit everything once) and end `not_found` when all is visited, so the Logo word fails cleanly (7050). Not built.
- **Why the dark-blue car scores low and the teal one high (same shape; owner asked, 2026-11-02) - three guesses, not yet measured:** (a) contrast: the teal car stood on the white marble, the blue one (g1) in a darker spot by a bag - dark on dark, its edges, windows and wheels lost; (b) the camera sets its brightness for the bright floor that fills most of the picture, so dark things come out near-black, grainy and soft; (c) the model learned from internet photos, where toy cars are mostly bright colours in good light. **Added to the next floor test's camera check (owner: "yes add it", 2026-11-02):** with `camcheck.py` (pan 0 / driving tilt, one picture each, the "toy" scores read), (1) the blue car on the white marble ~1 m away in good light, (2) the blue car in the darker spot at the same distance, (3) the teal car in both places for comparison; pictures looked at, then deleted. Reading: blue scores well on the marble → light / background (room light; later the camera exposing for the picture's middle rather than the floor); blue low even on the marble → the model (a measured wording such as "blue car", or own training later).
- **Camera check 1, both cars side by side (2026-11-02):** one picture (pan 0, driving tilt), the teal and the blue car next to each other on the white marble ~2 m ahead, same light; the blue car shows clearly blue, not dark. Each word asked alone (YOLO-World PyTorch, best box per car): "toy" teal 0.52 / blue 0.11, "toy car" 0.89 / 0.07, "car" 0.07 / 0.00, "model car" 0.51 / 0.03, "blue car" 0.58 / 0.25, "blue toy car" 0.97 / 0.49. The engine's own CoreML model (all 11 wordings): "toy" teal 0.97, blue 0.27 (sure, just above the 0.25 bar). **Reading:** same floor, light and distance, still a big gap - so not mainly light or background (guesses a, b): the model finds this blue car less like a "toy car" (guess c). Scores also shift with which words are asked together (blue "blue toy car" 0.49 alone, 0.77 among eight words), so only the engine's own model decides. Picture deleted.
- **Camera check 2 (2026-11-02):** the blue car alone, side-on, on the marble ~1.2 m ahead (box 95 px wide vs 74 px in check 1), a chair and dark furniture behind, the near floor lit: the engine's model "toy" **0.98**, sure. So the blue car is not hard as such: from ~2 m it was weak (0.27), from ~1.2 m side-on it is as sure as the teal car. Size in the picture (distance) and the view matter more than colour - which is what looking again from nearer (§179) is for, once a far sighting reaches the 0.15 maybe bar. Picture deleted.
- **Floor run g5, `goto toy --area 3.5` (the new goto = find, 2026-11-02):** after a restart, camera check fine; the teal car ~3 m off by the door (no sighting in the check picture), the flask ~1 m ahead left. Result `done` after 69 s (1443 pictures, ~20 / s). From the log (ticks at ~20 / s): look round ~25 s (chase), search ~11 s (drive), a way out ~6 s (recover), search ~26 s, look again (check), chase ~3 s, done. The engine's model on every third picture: **no "toy" at all for the first ~64 s**, then sure 0.64-0.99 from ~65 s, the box growing 62 → 158 px wide; the last picture shows the teal car close ahead. So the look round from the start does not see the car at ~3 m (as the camera check), the search finds it, and the chase reaches it. Gap: owner to measure.

## 188. One word, find; a search ends when everything is visited (owner: "this is good", 2026-11-02)
- **Why:** g5 showed goto (since §187) is find - look round, search, go to it. Owner: "its more like find than goto, i don't think goto is needed anymore".
- **Decisions:**
  1. **`goto` is dropped; `find` stays.** `goto` is removed altogether: an unknown word like any other (owner: "why not remove it all together", no message pointing to find). Nothing else uses goto yet (the Tank Logo AI words are Plan Z2, still to do): the Logo word will be `FIND`. Z1's goto history in these notes stays as written.
  2. **A search ends:** find searches by explore (visit everything reachable once, within `--area` when given) instead of wander; when nothing is left to visit and the thing was never reached, it ends `not_found` (the Logo word fails cleanly, 7050). Seen and lost again on the way: the search goes on where it was. The rest unchanged: the look round first, looking again at maybes (§179), the chase when seen, blocked / stale / STOP.
  3. **Find without the depth model is refused**, like explore (spec 9 §5.4: without it only the distance sensor marks the map; find's search - below - picks only seen floor, so it would end `not_found` almost at once).
- **Floor run n1, `find toy --area 2`, no toy (2026-11-02):** camera check fine (clear marble ahead, nothing named). Result **`not_found` after ~27 s**: the look round ~25 s (499 ticks at ~20 / s), then 47 ticks (~2.4 s) driving, then the end; the map had 18.9 m² seen. The only way RoamSkill ends `not_found` is explore saying nothing is left, so: the look round from the start had already *seen* nearly all of the 2 m area, and the one frontier left was gone after a short drive. **The gap this shows:** explore's "visited" means the map has seen the floor (depth, metres away), not that the detector has looked from near enough to name a small thing - the blue car scored 0.27 from ~2 m and the teal one nothing from ~3 m (checks 1-2, g5). A find that ends on map coverage can end with the toy in plain view but too far to name. Open: what "searched" means for find (owner to decide).
- **What "searched" means for find (owner: "a", 2026-11-02):** a spot is searched once the camera has looked at it from near - this replaces decision 2's "by explore". **Measured first** (`reach.py`, throwaway: z6-g4 / g5 / f1 / f3 replayed with the engine's model, floor points and camera; the toy's spot = the median of its sure floor points; every third picture whose view held the spot): a toy in view was named (sure) in 58 % of pictures at 0-0.5 m, 66 % at 0.5-1.0 m, 16 % at 1.0-1.5 m, 2 % at 1.5-2.0 m, 0 beyond (19 / 56 / 50 / 58 / 36+31+7 pictures). So **`LOOK_M` 1.0 m**, within **35°** of the camera's axis (the lens ~41° each side), remembered in 30 cm cells. Find picks the nearest reachable seen floor not yet looked at, drives there with the camera ahead as usual (a still picture marks its near view; a reached spot counts), and ends `not_found` when none is left. Simulated (open room, all seen): `--area 1.5` ends after 51 s / 4.9 m driven, `--area 2` after 84 s / 13.4 m - against n1's 27 s. Known limits (loose): things hidden behind others count as looked at (the view is not cut by obstacles); floor where the tank can't stand - within about half its width of a wall, the area's edge or a mark - is never a destination, so it is searched only if the camera sweeps it on the way (it usually does; a toy against a wall is the case to watch). AI engine LLD §18.13.22.
- **Floor run n2, `find toy --area 2`, no toy, after the search change (2026-11-02):** a different room (a chair ~1 m ahead, the bed on the right); camera check fine, nothing named. Result **`not_found` after ~56 s**: look round ~25 s (503 ticks at ~20 / s), then **~31 s driving** (619 ticks; the commanded speeds add up to ~5.7 m) - n1 drove ~2.4 s. Shorter than the simulated 84 s for an open 2 m area: the chair and the bed take part of the area. The run ended by itself (`not_found`, not a STOP).
- **Floor run n3, `find toy --area 2`, the teal car against the bed front-left (owner: "run", knowing it was the weak spot; 2026-11-02):** `not_found` after ~70 s (look round ~24 s, search ~46 s), no look again, no chase. Replayed with the engine's model (every picture 28-36 s): the car was named once, at 31.5 s (an unsure 0.21 in one picture, a sure 0.83 in the next-but-one), its floor spot **2.41 m from the start** - outside the 2 m area - and on a **lethal** cell (on the bed's mark, 0.00 m from it), 1.76 m from the tank. `RoamSkill._worth_checking` looks again only at a spot on a non-lethal cell within the area, so this one was left alone, as built. So n3 did not test the search: the car stood further than meant (the floor point is loose that far) and on the bed's mark. **A gap it shows anyway:** a thing standing against furniture or a wall sits on the mark's lethal cells, so a maybe there is never looked at again - though the check could drive to 1 m of it (`CHECK_CLOSE_M`, the route's `near_m`). Toys often stand against things. Open: let the look again take a spot on a lethal cell when a reachable place within `CHECK_CLOSE_M` of it exists (owner to decide).
- **Floor run n4, `find toy --area 2`, the teal car moved ~30 cm out from the bed (2026-11-02):** **`done` after ~9.7 s** (167 pictures), all of it the chase: the look round's first sweep named the car at 2.0 s (sure 0.34, 33 px wide, far), again at 4.7 s (0.66), then sure 0.35-0.98 from 7.2 s as it closed in (58 → 117 px); the last picture shows the car close ahead, the bed beside it. So the look round found it and the search was never needed - the search itself (a thing the look round can't name) is still untested on the floor. **Gap (owner): ~30 cm to the middle of the car - "fine"**, as meant (§185: stop 0.28 m from the lens).
- **Floor run n5, `find toy --area 2`, the teal car hidden (owner placed it; 2026-11-02):** camera check fine (the chair named, the bed close on the right, no toy). **`not_found` after ~60 s** (1282 pictures): look round ~25 s, search ~39 s. The engine's model on every other picture: **no "toy" score of even 0.05 at any moment** - the car was never in a picture well enough to score at all. Where the car stood, and so why the search never brought it into view, is to find out (owner's placement; the run's path and the looked-at cells).
- **n5 explained (owner):** the car was on the other side of the bed - outside what `--area 2` lets it reach.
- **Floor run n6, `find toy --area 4`, the car still behind the bed:** `not_found` after 89 s (look round ~25 s, search ~18 s, a way out ~6 s, search ~45 s); no "toy" in any picture (engine model, every third). Why it never got round is not analysed (owner: run it again first).
- **Floor run n7, the same, started where n6 ended (2026-11-02):** **`done` after ~58 s** - look round ~25 s, search ~35 s, then a look again (check, ~0.8 s) and the chase (~1.8 s). First sighting at 54.8 s: sure 0.72, already 66 px wide (near), then 0.48-0.98 as it closed in; the last picture shows the teal car close ahead. **The first floor run where the search itself found a thing the look round could not see.** n6 and n7 differ in their start (n7 began where n6 stopped), so one of two found it; the search's order from a given start is the open thing to look at if it misses again. Owner on n7: "i think it was good".

## 189. Find works through candidates; the tank remembers what it confirmed (owner: "yes", 2026-11-02) - design, to approve
- **Owner's idea:** "you are exploring, you find thing let it be low score like .15 ... mark it then go to those thing till you can confirm or disregard, keep those things in map"; and "if we find thing and confirm it store it in map ... i am searching for toy car, i see a maybe, go and confirm it's ball cool store and continue search ... then when i order find ball it can see where it need to go first, if not there then start search".
- **What there is today:** look again (§179) takes only the newest picture's nearest maybe within 3 m on open floor, and forgets a checked spot after 60 s; the object tracker lists sure things but forgets one 20 s out of view (`FORGET_S`); each run's map starts at (0, 0) where the tank stands.
- **Step 1 (to build now) - candidates and a memory of things, within a run:**
  1. **Candidates:** every sighting of the thing sought scoring ≥ 0.15 (`MAYBE_SCORE`; a single sure one too) becomes a candidate at its floor spot; sightings within 0.5 m are one candidate (best score kept, the newest spot). A candidate's own marks within 12 cm (the chase's `TARGET_R_M`) don't count against it; one outside the play area is left alone (b1, folded in).
  2. **Candidates first:** while not chasing, the search goes to the nearest reachable pending candidate before any unlooked floor: drive to within 1 m, stand with the camera on it, look 1.5 s (§179's check, without its 3 m limit - a candidate is remembered).
  3. **Confirm or rule out:** sure → the chase takes over (as now). Not sure from within 1 m → *ruled out* for the rest of the run: weak sightings within 0.5 m of it are ignored after; a sure one still starts the chase.
  4. **The end:** `not_found` only when no candidate is pending and no reachable floor is unlooked (§188).
  5. **A memory of things:** every floor thing the tracker lists for sure, any word (toy, ball, box, ...; never `person`), is remembered with its spot and when it was last seen - not forgotten with time. A find starts with the remembered spots of its word: the most recent first, each checked like a candidate (confirmed → chase; not there → marked gone); none left → the look round and the search as now.
- **Step 2 (next, its own design and plan) - a home spot, so memory lasts between runs:** a tape mark the tank starts from, facing the same way; `cq-drive ... --home` loads the saved map and things at the start and saves them at the end (kept on the laptop, git-ignored - they show the home). Loose: wheel slip adds error over a run; a remembered spot is a hint, checked before trusted. Later still: recognising the room from anywhere (real localization).
- **Not in step 1:** showing candidates on the live view (later, "everything visible").
- **Corrected while building (2026-11-02):** setting aside marks within 12 cm of the spot clears the spot's own cell whatever made the marks - so a thing pressed against furniture *is* a candidate, and the chase (the same rule) goes to it too; its `blocked` for a spot that stays lethal only bites at the play area's edge. Earlier "a toy against the bed is still skipped (b2)" was wrong; how near the tank gets beside furniture is for the floor test.
- **As built (step 1):** `domain/memory.py` (`ThingMemory`, `Remembered`), `domain/drive/candidates.py` (`Candidates`, `Candidate`), `RoamSkill(..., memory, kind)` with `tick(..., maybes)`; §179's `CHECK_MAX_M` 3 m and the 60 s re-check rule removed; a candidate with no way to it is tried again after 1 s. A candidate keeps no score (nothing decides by it). 563 tests passed. AI engine LLD §18.13.23.
- **Floor run c1, `find toy --area 3`, the car in a tight spot, dim light (2026-11-02):** `not_found` after ~99 s (look round ~23 s, search with two ways out ~74 s, then a check ~1.8 s). Replayed picture by picture (96-99 s, the engine's model): during the check the car was in most pictures, flickering about the word's bar - sure 0.27-0.35 in some (97.43, 97.57, 97.72, 97.82, 98.26, 98.29 s), a maybe 0.16-0.24 in the ones between - and **the tracker never listed it**, so no chase; the check ended (looked at from within 1 m) and ruled it out. **Why:** a new thing is listed after 3 sure sightings within 0.5 s with no picture missing it (`CONFIRM_HITS`, `CONFIRM_S`, "a new thing missed once is dropped"); a picture where it is only a maybe counts as missing it, so a thing scoring about the bar is dropped and started again for ever. Open (owner): how a flickering thing gets confirmed.
- **Fix (owner: "yes", 2026-11-02):** the object list's rule for a new thing - **listed once seen sure 3 times within 0.5 s, whatever the pictures between show** (before: dropped at the first picture missing it). Not as first proposed (a maybe at its spot counting as "still there"): c1's real pictures also had empty ones between (97.65, 97.93 s), so that alone would still have dropped it. One stray detection still never reaches 3 in 0.5 s. Replayed c1 with the new rule: the car is listed at 97.72 s and stays listed. Tests: `test_a_thing_flickering_about_its_bar_is_listed` (c1's sequence), and `test_one_false_detection_is_not_listed` rewritten to the new rule (decision-driven; its point kept). 564 passed. AI engine LLD §15 (the list) amended in §18.13.23.
- **Floor run c2, the same (car in the same tight spot, tank back at its start):** `not_found` after ~81 s (look round ~24 s, search ~59 s, no way out); no "toy" in any picture. The car's spot from c1's sightings: (1.94, -1.88), 2.7 m from the start (inside the 3 m area; both runs start at (0, 0), so the spots compare if the owner's start matched). **c2's final map round it:** within 0.3 m 4 of 111 cells seen, within 1 m 374 of 1256; no route to within 1 m; the tank's centre never came nearer than 2.09 m; no picture had the spot within 1 m. **c1's final map:** every cell within 1 m seen, a route to within 0.6 m. So the place was never seen in c2: **the search only goes to floor it has seen** (`SearchGoal` takes seen cells), and the corner behind the furniture is seen only if the tank happens to pass where it shows - c1 did (after two ways out), c2 did not. Open (owner): the search should also go to the edges of what it has seen (explore's frontier), so unseen floor gets seen before `not_found`.
- **Fix (owner: "yes", 2026-11-02):** the search's destinations are **floor seen but not looked at from near, and the edges of unseen floor (explore's frontier) not yet reached**, nearest first; `not_found` only when neither is left (candidates still first). A destination is kept up to 3 s while still wanted (an edge until reached, other floor until looked at). Test `test_search_goes_to_the_edge_of_unseen_floor_too`. 565 passed. AI engine LLD §18.13.22 amended.
- **Floor run c3, with the frontier search (2026-11-02):** a different start from c1 / c2 (facing a door, a bin on the left). `not_found` after ~89 s (look round ~24 s, search ~69 s, no way out); seen 30.1 m² (c2: 26.8); no "toy" in any picture. Where the car stood relative to this start is not known yet (owner to say) - so whether it was inside the 3 m area is open.
- **Why c3 missed it (owner: "check why it was not able to find the car right there"):** over the whole run the best "toy" score in any picture (every other one) was 0.03 - never near the 0.15 maybe bar. The search map (drawn locally, deleted): two loops round the furniture beside the start, nearly all open floor in the area looked at from within 1 m. A picture taken after the run from where the tank stopped shows the car: at the foot of the wall, under the shelf, behind the chair's base and beside a shelf leg, ~2-2.5 m off, ~50 px wide, in dim light - the engine's model names nothing there. So the car is visible only from far, partly hidden, and boxed in by the chair, the shelf legs and the wall, where the tank can't get within ~1 m with a clear view. Not a search fault: the detector's reach (~1 m for a sure name, §188) against a spot the tank can't get near. Pictures deleted.
- **Decision (owner: "1", 2026-11-02):** accepted as a limit - the robot finds what it can get near and see; a thing boxed in out of the detector's reach (~1 m) is not found (moving the chair would make it findable). Better light and own training on the owner's toys stay later options.

## 190. Plan Z6's second final review (2026-11-02)
- **Why a second one:** the plan's final review (2026-10-31, §172) came before the floor runs; 62 commits of floor-driven changes (§169-§189) followed. A fresh reviewer (opus) read 424d641..ff88f7a: 0 Critical, 5 Important, 5 Minor; no collision path found (probes: no forward move with an echo under 10 cm once the map holds it; ticks p95 ~10 ms).
- **Fixed (each with a test that failed first; owner's rule: minors too):**
  - I1 the look round (find starts in it) never read the sonar, and its curve-round could move forward: an echo under 10 cm there now ends `blocked` at once, and the curve heeds the echo.
  - I2 the search counted floor as looked at from pictures skipped (turning) or not new: only a picture used this tick counts.
  - I3 a check's 15 s covered the drive closer, and "closer" aimed at exactly 1 m, so a far candidate timed out at ~1.00 m and was ruled out (a remembered thing marked gone) without a near look: 10 s more per metre to drive, within 1.05 m counts as near, and a check that can't get near leaves the candidate pending (ruled out after 3 tries, never marked gone).
  - I4 one-name NMS let an unsure name remove a sure one (an unsure "toy" over a sure "chair"): sure boxes first.
  - I5 with new things kept 0.5 s (§189), a listed toy whose floor point flickered 25-35 cm built a second thing: no new thing starts within 0.5 m of a listed one of the same word.
  - M1 a candidate whose chase gave up stayed pending (check → chase → look round for ever): ruled out. M3 `not_found` inside the 1 s retry window: it waits for the retry. M4 sightings outside the play area kept as candidates: dropped. M5 boxes as plain floats.
- **Stands (ruling):** M2 - seeding from the memory does nothing within one run (the memory starts empty); it pays off with the home spot (§189 step 2) or one `cq-drive serve` session (Plan Z2).
- 576 tests passed; ruff, pyright strict clean. AI engine LLD §18.14.
- **Floor run r1 after the fixes, `find toy --area 2`, the teal car on open floor (2026-11-02):** **`done` after 41 s**. The look round (~30 s) named the car far off at 4.1-4.6 s (sure 0.36-0.92, 37-41 px wide, the camera panning) without it being listed; it became a candidate, and after the look round the check (~8.5 s) drove closer, the car was seen sure (0.28-0.73 at ~50 px), the chase (~3.6 s) reached it - the last picture shows the car close ahead. The candidates working on the floor as designed; no echo stop, no way out.

## 191. An architecture review of the AI engine; what is done before Z2 (owner: "do all that can be done before z2 then rest when in z2 or when appropriate", 2026-11-02)
- **Why:** Z1 / Z5 / Z6 grew fast through floor fixes; before the home spot (§189 step 2) and Plan Z2 the owner asked whether the whole could be better structured. A fresh reviewer (opus) read main at 0eadd01: `docs/reviews/2026-11-02-ai-engine-architecture-review.md` (findings F1-F10 with file:line, a target diagram).
- **Verdict:** the domain is healthy (clean layers: domain never imports app / adapters / time / print; pure tested parts; skills are pure tick functions); the app layer's glue needs work. No rewrite.
- **Decisions (owner):**
  1. **Saving the map (safety, F7.1):** obstacle marks are saved and loaded weakened (hints); "seen before" is loaded as a separate layer that cost maps and goals never read as seen; free-floor evidence is never loaded - each run sees floor again before it drives or backs over it (backing goes only over floor known free this run).
  2. **Done now, before the home spot and Z2** (everything that does not need the skill server itself): the save format with a version and a frame block, the map and memory handed into the run, `adapters/home_store.py` (F7); wall-clock time and a run id on remembered things, memory pruned and capped at save (F7.2, F7.5); one cost-map factory per snapshot carrying the play area, candidates ranked by straight-line distance before routing (F6); one name for the slow speed (18 cm/s), the "same spot" 0.5 m and the "sure reach" 1 m, `DRIVE_TILT` with the calibration values (F5); `SkillInput`, one `Skill` protocol, result kinds (F3); `World` and `Perception` out of `drive_session`, the three perception loops made one (F1, F2); a `Driver` port with `DriveLink` behind it and a status callback instead of `print` (F9); a decisions log and `cq-drive --replay` (F8); the cheap part of F4 (one destination-goal interface, the `find` flag gone).
  3. **Later:** the lease driver and the server (Z2); `FindSkill` / `CandidateCheck` split and one shared look round (when next touched, with floor runs); renaming `ObjectPipeline`; localization (the frame block is all it needs now).
  4. **Not done:** a skill framework or base class; tuning constants moved to YAML in bulk; rewriting the tracker or the room map.
- **GOTO (owner: "No GOTO word", 2026-11-02):** the Tank Logo words keep `FIND` only - FIND looks round, searches and drives to the thing (§187-§189), so a separate GOTO adds nothing. Tank Logo LLD §24 and spec 8 §4.3-§4.4 still list GOTO: they are revised in Plan Z2 (a note added to LLD §24 now). The chase's unused no-map path (Plan Z1, `snap is None`) is deleted in Plan Z7.
- **Two plans (owner):** **Plan Z7 - the engine's structure** (decision 2's list, plus deleting the no-map path), then **Plan Z8 - the home spot** on top of it, with its own floor tests.

## 192. Plan Z7 floor checks (2026-11-03)
- **Camera check** before each run (pan 0, the driving tilt, one picture, the engine's model): the angle right, floor ahead clear; pictures deleted.
- **Wander** `cq-drive wander 60 --area 2 --record recordings/z7-w`: `done` at 60 s, 1179 drive ticks after an 18-tick start, no way out needed, 25.8 m² seen; **no touch** (owner). `cq-drive --replay`: **identical** - every one of ~1200 decisions the same. The log: 16.5 MB for 60 s (~14 KB a tick, as the final review measured).
- **Find** `cq-drive find toy --area 3.5 --record recordings/z7-f` (the camera check showed the teal car ~3 m off by the door, beyond a 2 m area - 3.5 as for g5): `done` in 37.5 s - look round 22.6 s, search 10.4 s, a check 0.7 s, the chase 3.4 s; sure 0.64-0.99 as it closed in; the last picture the car close ahead, side-on. **Gap (owner): 25 cm.** `--replay`: **identical**.
- **cq-map --live** (on Perception) 60 s, the tank standing: 20-21 map updates / s, never stale, 788 pictures used, all with depth; 355 echoes.
- **cq-objects --live** (on Perception + World): the Rerun view (owner's screenshot) shows the camera and depth pictures with the teal car boxed **"toy 0.87"**; stopped cleanly on Ctrl-C. (Its map panel stays empty: cq-objects draws things, cq-map draws the map.)
- Recordings deleted after the replays. **Plan Z7 floor-checked: passes.**

## 193. The home spot - design (Plan Z8, AI engine LLD §20) - to approve (2026-11-02)
- Owner: "we will test it tomorrow, till then do next task" - Plan Z7's floor checks (§192) tomorrow; meanwhile the home spot's design (§189 step 2), on `plan-z8` from `plan-z7`.
- **The design (LLD §20):** `--home [NAME]`, the tank placed on a tape mark facing the same way; at the start the home's map and things load, at the end (any result, Ctrl-C too) they save, in git-ignored `ai-engine/homes/<name>/`. Following §191 decision 1: obstacles come back **weakened** (still obstacles, two looks at free floor clear them), "seen" comes back only as a separate `seen_before` hint nothing drives on, free floor never; the memory comes back pruned (gone ones dropped, not seen in 5 runs dropped, at most 5 per word). A versioned file with a frame block (the identity today; localization later).
- **Obstacles never seen again (owner: "a", 2026-11-02):** A - each load lowers a loaded obstacle by 0.2 (1.1 -> 0.9 -> 0.7): not seen again for two runs, it is gone; seen again, it is fresh. Design approved with A.

## 194. What comes after: an AI page, the open slice missions, more missions (owner: "all seems good", "ok store them we will come to them later", 2026-11-03)
- **Decided (owner):**
  1. **Seeing what the engine thinks** goes into **Plan Z8**: the Rerun viewer draws a skill's notes - the route, the destination, the candidates (pending / ruled out), the floor counted as looked at - live (`cq-drive --view`) and from a log (`cq-drive --replay DIR --view`). No second web stack on the laptop.
  2. **Spec 9's open floor checks** go into Z8's floor session: an overhang at ~18 cm (a board across two boxes) marked and never driven under; explore covers >= 80 % of the room and stops by itself; the chase with a box between goes round it, `done`.
  3. **An `/ai` page on the tank's bridge** (all web pages live on the ESP32): Find / Wander / Explore with a word box, STOP, state and result, the camera and a small map - inside **Plan Z2**, on the same skill messages as the Logo words (one plumbing, two users). Z2 also gets loose names (spec 8 slice 4).
  4. **Order:** Z7 floor check and merge -> Z8 (home spot + viewer + spec 9's checks) -> Z2 (Logo words, skill server, `/ai` page) -> the cheap missions as Logo lessons -> Spec 10 -> talking to it -> the bigger missions.
- **Spec 10, "people games" (stored for later):** follow me (spec 8 slice 3, ~1 m) and **"don't let the baby catch you"** (spec 4 §5, design-notes §27: keep away, never approach, inside the Uno's child-play envelope ~20 % speed / gentle acceleration / brake locked, an adult's confirmation, track guards, a flat adult-chosen area; any bump, grab or lift stops). Needs: people seen well (a look-up, §141; a baby is low and small - measure the detector's reach), retreat without a rear sensor (turn away over known floor, or circle at a distance), person safety rules (today a person is never a target, on purpose).
- **More missions (stored, owner to pick later):**
  - cheap, after Z8 + Z2 (mostly Logo programs): **hot and cold** (beeps faster as it nears a hidden toy), **"where is my ball?"** (the memory between runs), **go home** (back to the home mark; drift as a lesson), **treasure hunt** (a Logo program of clues), **draw what you saw** (the map on the phone);
  - medium: Spec 10 people games; **guard my room / patrol** (what changed since last time, from the saved map); **teach and repeat** (drive a route by phone, it drives it again);
  - bigger: **talk to it** (spoken / typed commands turned into skills by an LLM - spec 4's first priority); **robot soccer** (nudging the ball - its own safety design, the Uno brake near a ball); **photographer** (frame a person or pet, keep the best picture).
- **Still on the list:** better light / own detector training / the maybe bar at 0.10; a toy pressed against furniture (b2); wander's to-and-fro; WiFi stalls; one shared look round; the arc re-test; the Logo IR takeover; the distance wizard on the floor; localization; parked: the base board, motor power.

## 195. Plan Z8 floor checks (2026-11-03)
- A home mark taped (the tank's front edge on a line, facing the door); the camera check before each run matched the mark's view (door ahead, bin on the left) - once it did not (the tank elsewhere): the run was held until the tank was back on the mark.
- **Run 1, `explore --home --area 3 --view`** (a new home): `done` by itself after ~55 s; saved: 954 obstacle cells (2.4 m²), 4 things (chair, bed / sofa at the bed). Seen 20.4 m² = 72 % of the whole 3 m circle (which includes walls, behind them, under furniture); **the owner: "i think all of the room"** - spec 9 §6.4 (>= 80 % of the reachable floor) taken as met. `--replay`: identical.
- **`cq-map --live --home`**: the remembered furniture shown **where it really is** (owner).
- **Run 2, `wander 60 --home --area 3 --view`**: started from 1 run, 829 obstacle cells (1.1 after the cap), 4 things; `done` at 60 s; replay identical; saved 2 runs, 1466 obstacle cells (re-seen furniture fresh again), 5 things.
- The owner then changed the room ("the home have changed") - left as it was: moved-away furniture fades, moved-in furniture is seen fresh, free floor is never reloaded.
- **Find run A, `find toy --home --area 3`**: searched, saw the car for sure at 40.4 s - **3.1 m from the start, outside the 3 m area** - and the chase ended `blocked` (the §174 rule). The home remembered the toy. Replay identical. -> §196.
- **Find run B, `find toy --home --area 4`** (the tank back on the mark, the car not moved): **no look round - straight to the remembered spot** (check 18.3 s), the chase 3.5 s, **`done` in 22.2 s** (run A searched 40 s). Replay identical.
- **Spec 9 §6.5, a box between the mark and the car, `find toy --home --area 4`**: `done` in 23.8 s (check 20.6 s, chase 2.9 s); the box marked on the straight line 0.6-1.4 m along it; the path swung up to 1.43 m aside (4.44 m driven vs 3.12 straight); **no touch** (owner).
- **Spec 9 §6.2, the overhang:** the bed's edge (higher than the sonar, under it the sonar looks) - marked high since Z3 / Z4, and none of today's runs touched it (owner).
- **The home after the runs:** 4 runs kept; renamed **`room2`** (owner: "keep it name it room 2"), kept in the main checkout's `ai-engine/homes/room2/`. Recordings deleted after the replays. **Plan Z8 floor-checked: passes.**

## 196. A thing seen outside the play area (owner, 2026-11-03)
- **Decided (owner):** find **keeps searching inside the area** and does not chase a thing seen outside it; it **goes to the edge of the area nearest where the thing was seen** (a candidate 0.3 m inside the edge) and looks again from there - not some random spot; if the search ends `not_found` it says **"seen outside the play area, N m from the start"**. Replaces §174's "ends blocked" for find; the tank still never leaves the area.
- **As built:** `RoamSkill._inside(fix)` (the fix dropped, the edge candidate added, the distance kept), `SkillOut.detail` on `not_found`, the CLI prints `not_found - seen outside the play area, 3.1 m from the start`. Tests: `test_a_thing_seen_outside_the_area_is_not_chased_its_edge_is_checked`, `test_not_found_says_it_was_seen_outside_the_area`; the sim test `..._ends_blocked` rewritten as `..._is_never_driven_to` (decision-driven). Replaying run A: tick 855 (40.4 s) no longer ends blocked - the camera turns to the edge. 638 passed.

## 197. Plan Z2 - the Tank Logo AI words, the skill server, the `/ai` page: decisions (owner: "a yes, b yes, c yes", 2026-11-03)
- **Why now:** after Z7 / Z8 the engine has one skill interface, a driver port, a session that keeps the map and memory, and fixed results - what spec 8 §4.4's skill server needed. The drafts (spec 8 §4.3-§4.4, Tank Logo LLD §24, bridge LLD R26) keep their shape (every program on the tank's runner; the engine as the skill server; the drive lease ended at once by STOP / page / owner / 300 ms silence; the Uno unchanged) and are revised to today's engine.
- **Decided (owner):**
  - **(a) The words (level 2, `needs: [ai]`):** `FIND "thing` (look round, search, drive to it, ~30 cm off - as `cq-drive find`), `WANDER n` (n seconds), `EXPLORE` (the whole reachable room, then stop), `SEE? "thing` (seen in the last 0.5 s), `HOWFAR "thing` (cm, -1 if not seen), and **`AREA n`** - the following FIND / WANDER / EXPLORE stay within n m of where the tank stood; without it, anywhere ("circle only when asked", §174). No GOTO (§191); FOLLOW and HOWMANY later.
  - **(b) Things and names:** any floor word of the vocabulary, never a person; **loose names** - each word gets everyday names (e.g. "car", "racing car" -> toy), an unknown name an error ("I don't know what a dragon is", 7053). **New error 7054** "I saw the {thing}, but it's outside the play area." (§196); 7050 not found, 7051 lost, 7052 the AI helper stopped answering, blocked -> 7024; STOP / page / owner / deadman as for any move.
  - **(c) The `/ai` page on the bridge:** its buttons run one-line Logo programs (Find + "toy" -> `FIND "toy`) through the existing Logo run, so the lease, STOP, ownership and errors are Logo's own; it shows the camera, the state (looking round / searching / checking / chasing), the result in words and a small map picture the engine sends about once a second (160 x 160, a few KB).
  - **The engine side:** `cq-drive serve [--home NAME]` - one long-running session; perception and the map run between words (SEE? / HOWFAR answer within 300 ms); each skill word runs through Z7's `SkillRunner` with a new lease driver; the home's map and memory carry over and are saved after each skill word.
- **The `/ai` page's content (owner: "all six", "this is good we can do all but i think it will need 3 tab", 2026-11-03; ideas from engineering dashboards - Foxglove's time-synced panels and diagnostics -, children's robots - Cozmo's face, Sphero's draw-to-drive -, and intent / explanation research):** three tabs; STOP and a status strip (battery, AI helper, child-play) on every tab.
  - **Play (a child):** a face with a mood (curious searching, puzzled checking, happy found, tired on low battery - spec 4's personality engine); the camera; Find / Wander / Explore with a thing picker; **"what I'm thinking"** in a child's words, **spoken** by the phone's voice; a **Why?** button (the last decision explained - purpose, process, performance); **"I ran: `FIND "toy`"** with a link to `/logo`; take a picture (saved to the phone only).
  - **Room:** a big map - **tap to go there** (a new small skill: go to a point on a route, the same safety as wander), the path trail, the route ahead, candidates; the home (choose / none / new) and an **"I'm on the home mark"** check; the play area (off / 1-4 m); **what I remember** (each with Go / Forget); **achievements** ("found 5 toys today").
  - **Inside (an engineer / an older child):** **health lights** (link, camera, Uno, depth, detector, map, gyro, battery); the camera with overlays (boxes, the candidate checked, the way it wants to go); the depth picture (~1 / s, 160 x 120); what it sees now (names and scores); all telemetry (battery, heading, sonar, speed / turn, each track, pan / tilt, child-play, the last safety event; the pose, angle trusted, pictures / s, map updates / s, decision time, link delay) with **30 s graphs**; the decisions timeline with **event marks** (brake, stall, a way out, a candidate ruled out).
  - **The mock-up (owner: "look good", 2026-11-03):** `docs/design/ai-page-mockup.dc.html` (fake data; source of the claude.ai design canvas). It is drawn in the bridge's own Phosphor Cockpit look (`settings.html` / `logo.html` tokens: `--bg #050805`, `--ui #33ff66`, `--dim #1f9a40`, `--warn #ffb000`, `--danger #ff3b30`, JetBrains Mono, corner-bracket cards titled `[ 01 // THINKING ]`, `//` hints). Layout as on Settings:
    - **Header:** `‹ DRIVE`, the title, and the drive page's red STOP with its hand icon, top right on every tab. Below it, six status chips: battery, AI helper, child play (amber), heading, distance driven, speed.
    - **Tabs:** a segmented bar under the header, like Settings (not a bottom bar).
    - **Map colours:** walls and low marks green, high marks amber, route and maybes dashed amber, things pink, the play area cyan, the tank and home mark white. The depth picture is green, brighter when near.
    - **Added in the mock-up:** the camera angle on Inside, and a footer line `AI HELPER · LAPTOP · LEASE OK`.
- **More decisions (owner, 2026-11-03):**
  - **Tap-to-go = `SETXY x y`** (classic Logo's go-to-a-point; cm right / ahead of where the program started; a route round things with wander's safety; 7055 "I can't find a way there."). It is not a GOTO for things.
  - **The page's data goes through the bridge:** the engine sends status (~10 Hz) and map / depth pictures (~1 / s) to the bridge, which passes them to `/ai` viewers. The phone talks only to the tank.
  - **Two plans:** Z2a the words + the skill server + lease + `cq-drive serve` (floor-checked from `/logo`); Z2b the `/ai` page.
  - Settled with them (no question needed): the play-area chips prefix `AREA n` to the one-line program; Go on a remembered thing runs `FIND`; Forget and the home choice are page -> engine requests while no program runs; achievements are kept per home by the engine; 7053 becomes "I don't know what a {thing} is."
  - Written into spec 8 Revision 2 (§4.3-§4.5).
- **Custom words (owner: "in find what can't we add custom word?" -> "yes", 2026-11-03):** today YOLO-World's words are fixed when the model is exported (`config/vocabulary.yaml`, 10 words + the colour ball), so a new word needs a re-export.
  - **Z2b - teach it a word:** the `/ai` page's Find picker gets a typing box. A known word or one of its everyday names runs at once; an unknown word gives 7053 and offers **teach it**: an adult adds the word, the engine adds it to the vocabulary and re-exports the model (~1 min, the AI helper busy meanwhile, never while a program runs); then it is in the picker and in Logo.
  - **Z2a - never a person, without a word list:** the detector always looks for `person`, and the engine never chases, checks or remembers a box that overlaps a person, whatever word was asked. A list of banned words is never complete ("my brother", "baby"); this rule is general (spec 0 §1.1).
  - **Later - any word at once (a spike):** export YOLO-World with the word embeddings as an input and make them on the laptop with the CLIP text model as a word is asked. Open: CoreML export, speed on the M1, quality of unmeasured words ("toy" 0.49 vs "toy car" 0.95, §187). If it works, the teach step goes away.
  - The Z2a LLDs written (2026-11-03): Tank Logo LLD §24 (revised: the words, `kAsk` / `kSkill`, places relative to the tank from the bridge's odometry, `AREA` as a runner setting, loose names from the skill server), bridge LLD R26 (revised: the things list in `SkillHub`, the skills' messages, the new reasons), AI engine LLD §21 (new: `cq-drive serve`, `LeaseDriver`, `RoamSkill` point mode and area centre, `Names`, `PersonGuard`). For owner review; then Plan Z2a.
- **The lease's deadman ends the word 7052, not 7034 (ruling, 2026-11-03, Plan Z2a Task 6 review):** when the skill server's `skill_drive` frames stop for 300 ms the tank stops and the program ends "The AI helper stopped answering." A laptop killed or a WiFi drop is only ever seen as that deadman (the socket's close comes ~3 s later), and 7034 means the tank's body stopped answering. The Uno's own deadman and link loss stay 7034. Cost if wrong: a child reads "the AI helper stopped answering" when the WiFi dropped - true enough.

## 198. Plan Z2b - the `/ai` page: the data path, teach a word, the camera, two plans (owner: "a A, b do recommended, c ... one feed and two view, d split", 2026-11-03; **(a) and the camera's source replaced by §199**)
- **Checked first (the bridge as it is):**
  - port 80's one httpd task reads every WebSocket message, STOP too. A body that arrives slowly on that task (a WiFi stall) would hold a STOP for up to the receive timeout (1 s per wait, R4 I2, and a slow body can need several); that is why the camera got its own port 81 (R3.1);
  - the engine's `/ws` link is admitted 60 messages a second (`kTotalLimitPerS`); Z2a already uses ~25 (12.5 drive frames, ≤ 10 answers, pings, cam). A WS message from a client is at most 200 bytes (`LinkCommand::text`);
  - the camera stream serves 2 viewers and the engine is always one;
  - the stream already sends `Access-Control-Allow-Origin: *`, so the page can draw it into a canvas and save a picture;
  - lwIP has 16 sockets (`CONFIG_LWIP_MAX_SOCKETS`): port 80 6 + listen + ctrl, port 81 2 + listen + ctrl, OTA 1 = 13 (TCP 3333 went with the bench tool, §74); its TCP send buffer is 5744 bytes.
- **(a) The data path: A - the tank's own small receiver on port 82.** The engine sends its status (~10 Hz), the boxes it sees (≤ 10 Hz) and its pictures and lists (map, depth, snapshot, why, memory, ...; 1-2 / s) by HTTP to port 82, a third httpd with its own task and **one socket** (13 + 3 = 16, the budget exactly). A slow upload only ever holds port 82, never STOP. Status and boxes take nothing from the engine's WebSocket allowance. The bridge keeps the newest of each ("slots") and passes status and boxes on to the `/ai` pages over their WebSocket; the page fetches a slot from port 80 when its number changes. **Every slot is at most 5 KB**, under the 5744-byte send buffer, so answering one never waits on a slow phone. Port 82 accepts only the skill server's address. Not chosen: B (the bridge fetches from a server on the laptop - macOS asks to allow incoming connections), C (over the engine's `/ws` - a stall could hold STOP).
- **(b) Teach a word (as recommended):**
  - taught words go in a **git-ignored** `ai-engine/taught/vocabulary.yaml`, each marked `measured: false`; `config/vocabulary.yaml` keeps only measured words (its header rule). The export merges both;
  - the taught model is written to `ai-engine/taught/`, never over `models/` (in a worktree `models/` can point at the main checkout's);
  - the export runs as its own process in the `tools/measure` environment (Ultralytics + CLIP); the engine keeps only the Core ML runtime;
  - a teach starts only while no program runs; meanwhile every AI word gives **7056 "I'm learning a new word - try again in a minute."** (checked as the program starts and refused if a word starts anyway).
- **(c) The camera: one feed, two views.** The page opens the camera stream once (the second viewer, as the drive page) and shows it twice: **view 1** the camera with the boxes of what it recognises; **view 2** the same picture with a layer picked from a list - the depth first; later more (the floor it trusts, the way it wants to go, ...). If the stream is refused (two viewers already), both views fall back to the engine's snapshot (~1 / s, a slot).
- **(d) Two plans:** **Z2b-1** - port 82, slots and the relay, the page's frame (header, STOP, the status strip, the tabs), the Play tab (face, the two-view camera, Find / Wander / Explore with a typing box and teach it, what I'm thinking spoken, Why?, I ran, a picture), teach a word with 7056; **Z2b-2** - the Room tab (map, tap to go, the home, the play area, what I remember, achievements) and the Inside tab (health lights, more camera layers, what it sees with scores, telemetry graphs, the decisions timeline). One data path designed for all three tabs.
- **Also fixed before the flash (owner: "fix 2"):** Z2a's three deferred minors (help / example check, the cut literal, the stop gap); the stop-gap fix also closed a race - at a lease start two `v 0` frames could go out ~0.1 ms apart (`plan-z2a` `27df25a`, `8792690`, `e9126b8`).
- Written: bridge LLD R27, AI engine LLD §22, Tank Logo LLD §24.4, spec 8 §4.5 (the data path, the two views). For owner review; then Plan Z2b-1.

## 199. The `/ai` page on the tank, its AI feed straight from the engine (owner: "the ai page is still served by the esp but the ai feed like depth map is served by the ai engine", "yes to all", 2026-11-04)
- **Why it changed:** the depth picture is made on the laptop (the tank's camera has no depth), so §198's path sent it laptop → tank → phone, at ~2 / s, behind the live picture, with a 5 KB limit, a new port and a socket budget at 16 / 16. The owner: the AI page is no use without the engine anyway, so take its data from the engine directly - but keep the page itself on the tank (every web page lives on the ESP32).
- **Decided (owner):**
  1. **The page is served by the tank** (`/ai`, the ☰ menu). It talks to **the tank** for STOP, the one-line programs (`logo_run`) and telemetry - everything that moves or stops the tank stays on the tank's path - and to **the engine** for the AI data (camera with boxes and depth, sentences, why, things, teach; later the map and the lists).
  2. **The engine sends the camera too:** each picture (320 × 240) travels with its boxes and its depth (160 × 120) in one message, so the two views always show the same moment, up to ~14 / s (~0.2-0.3 MB/s). The tank's second camera viewer stays free for `/logo`.
  3. **Port 8770** on the laptop (`--page-port`). The engine's hello tells the tank the port; the tank takes the engine's address from its socket and tells the page (`ai_at`). No IP typed.
- **Dropped from §198:** port 82, slots, the relay, the 5 KB limit, page requests through the bridge. **Kept:** teach a word (taught words apart, not measured; the export as its own process; 7056 while learning), the two plans Z2b-1 / Z2b-2.
- **Costs:** macOS asks once to allow incoming connections; the page (on the tank) and the engine must speak the same feed version (`proto`; the page says "please update" on a mismatch); without the engine the page still gives STOP, the status strip and the tank's own camera.
- Rewritten: bridge LLD R27, AI engine LLD §22, spec 8 §4.5. For owner review; then Plan Z2b-1.

## 200. R27 and §22 approved; Plan Z2b-1 written; details pinned for the plan (owner: "approve", 2026-11-04)
- **Approved:** bridge LLD R27 and AI engine LLD §22 as rewritten in §199. Plan Z2b-1: `docs/superpowers/plans/2026-11-04-plan-z2b1-ai-page.md` (branch `plan-z2b` from `plan-z2a`, after the Z2a tank checks).
- **Pinned while writing the plan (found in the code, decided on the owner's behalf, open to change):**
  1. **The feed's frame:** the 4-byte header length is big-endian; `t_ms` is the bridge's clock of the picture (R17); boxes are 0..1000 of the picture, at most 8, sure ones only (maybes are left out); a `ball:<name>` box shows as `ball`.
  2. **Depth is not on every frame:** it comes with each picture the map used (`depth.every_n: 1`); a skipped picture carries none and the page keeps the last depth (at most one picture old). One message's camera, boxes and depth are always one moment.
  3. **One more line in what the tank says:** the find's `recover` phase → state `unsticking`, mood `puzzled`, "Oops - I'm getting myself unstuck." Why? lines use only what the skill reports (no candidate score).
  4. **The menu's AI item always goes to `/ai`.** The older Settings "AI address" (`ai_url`, R13.1) no longer drives the menu; **owner: remove it** (2026-11-04) - Plan Z2b-1 Task 12 removes the field, `app_set`, the `tank` reply's `ai_url` and the saved key.
  5. **Teaching a word changes everything a word list touches:** the detector (swapped between two pictures), the names, the floor set of the object pipeline, the things list sent to the tank (and re-sent on every reconnect), and the pages' things list. One helper picks the model and its vocabulary for every CLI, so they never disagree.
  6. **A start during a teach** is answered by the engine with `skill_failed reason:"learning"` (→ 7056). **Ctrl-C during an export** kills the child's process group, removes the taught entry and keeps the old model.
  7. **The `/ai` page** has a 24 KB gzipped budget; the phone's voice starts after the first tap (iOS rule).
  8. **The owner's phone: iPhone, Chrome** (owner, 2026-11-04). Chrome on iOS uses Apple's WebKit, so Safari's rules apply: the voice after a tap, binary WebSocket frames as `ArrayBuffer`, `createImageBitmap` (iOS 15+). The stand check runs on it.

## 201. A watching drive page no longer stops someone else's run when it is hidden (owner: "a", 2026-11-04)
- **Found in the Z2a floor check:** a program started from the laptop (`WANDER 20`) ended 7040 when the owner minimised the phone's drive page, which was only watching. The drive page sends `stop` whenever it is hidden or closed (R11, since §77), and a STOP from any device stops the tank (§72).
- **Owner's call (option A):** the page sends that automatic STOP only when it might be the one driving: it holds a control, its drive timer runs, the tank says it is the driver, or it does not know yet (no owner heard). When another device or a program clearly drives, hiding or closing the watching page sends nothing. Option B (a bridge-side "stop if I drive" message) was not taken: the same effect with more change.
- **Unchanged:** the red STOP button stops everything from any device; the bridge's link-loss stop for the driving page; `/logo`'s own rule (hiding the page that started a program ends it, 7046).
- **Also from that check:** a phone stick during a program started elsewhere is refused (`NOT_OWNER`, "busy") by design (Tank Logo LLD §20.5): 7045 comes only from the program's own client or the IR remote, so Plan Z2a's stand step "the phone stick during a skill → 7045" cannot happen from a phone; the host test `test_motion` covers 7045.
- Bridge LLD R11 amended.

## 202. Plan Z2a tank checks (owner present, 2026-11-04)
- **Flash:** over WiFi (OTA; the board machine yantra did not answer on the network). Bridge `e9126b8`, then `7e37b0d` with the §201 fix; the tank's source archive matched both. Uno unchanged.
- **Engine on and off (nothing moving):** `FIND "car` checks OK; `FIND "dragon` → 7053; with `cq-drive serve` stopped → 7020. `IF SEE? "car [ BEEP ]` with the toy car ~1 m ahead → beep (no ball at hand: the car stood in).
- **On the floor** (owner: "let it be on floor, it's safe"; a camera check first: level, bright, clear floor):
  - `WANDER 10` ran its 10 s and ended "finished"; `WANDER 30` → finished, no touches.
  - `WANDER 20` + the phone's STOP → 7040.
  - The engine killed (`kill -9`) mid-`WANDER 20` → 7052 within ~1 s (the log's half-second polling); the engine reconnected at once (no busy session left behind).
  - The phone's stick during a program started from the laptop → refused, "busy" (`NOT_OWNER`, by design, §201): 7045 cannot come from a phone; host tests cover it.
  - Minimising a watching phone page ended the laptop's program (7040) - **fixed (§201)**; after the fix the run went its full 20 s with Chrome minimised.
  - `AREA 2  FIND "car  SOUND FANFARE` → finished in ~45 s (a look round and a short search first), ~30 cm from the car, fanfare.
  - `FORWARD 50  RIGHT 90  FORWARD 30  SETXY 0 0` → back ~10 cm from the mark (target 15 cm).
  - `AREA 1  FIND "car`, the car outside the area: with the car at ~1.5 m from the area's centre → **7054** in 7 s. With the car at ~2 m it was seen only as a weak maybe (below 0.25), so 7050 (four runs, recorded): the detector's ~1 m reach for a toy car (§151, §189), not a fault.
- **Open, not reproduced:** the first `AREA 1  FIND "car` (not recorded) ended "finished" after 4 s beside the bed, the car ~2 m away - most likely a false sighting of the toy near the bed. To watch for in later finds; `--record` on for the next floor session. Design question for later: should a maybe outside the area say "I might have seen the car, but it's outside the play area" instead of 7050?
- Recordings deleted after use.

## 203. A taught word can't hide a person (owner: "Detector fix + word list", 2026-11-04; Plan Z2b-1 final review C1)
- **Found by the final review:** YOLO-World gives each box only its best word, and a stronger box of another word over the same place removes a weaker one (§187). If an adult taught "kid" or "baby", a real child could come out as "kid" with no `person` box left - so the person guard (§197) had nothing to compare with, and `FIND "kid` could drive to a child. A taught word is never measured, which is when it would have shown.
- **Owner's call - both:**
  1. **The detector always reports a person on its own score:** wherever `person`'s own score clears its bar, a person box is made, whatever word wins that box, and no other word's box can remove a person box. The guard then works for every word, taught or measured (general, as §197 wanted).
  2. **A short refused list when teaching** (the engine and the page): person words such as kid, child, baby, man, woman, boy, girl, people, mum, dad, me - a second check, not the rule.
- AI engine LLD §21.4 / §22.4 amended.

## 204. The `/ai` page's look, from Stitch (owner: "yes", 2026-11-04)
- **Why:** on the owner's iPhone the first `/ai` page worked (the AI helper chip, both views moving together) but looked plain; owner: "use Stitch to design it, both the phone page and the laptop page".
- **Laptop (approved):** Stitch screen "Conqueror Bridge Tank AI - Laptop Cockpit" in the Conqueror Hub project, design system Phosphor Cockpit (`docs/design/stitch/21-ai-desktop-v1.png`):
  - a top bar with ‹ DRIVE, TANK AI, the six chips, the PLAY / ROOM / INSIDE tabs and the red STOP at the far right;
  - left (~60 %) the camera card with THINGS and DEPTH side by side and TAKE A PICTURE;
  - right (~40 %) "What I'm thinking" (a blinking pixel robot face, the sentence in a speech bubble, an amber mood badge, Why? as three numbered lines, a voice toggle), then the play card (thing chips, amber `*` = never seen; a typing box; a 1 / 2 / 4 m / ALL area picker; big FIND / WANDER / EXPLORE; "I RAN …"; the grown-ups' teach panel).
- **Phone (approved):** the same design in one column - the header with STOP, the chips in two rows, the tabs, then "What I'm thinking" first, the two views stacked, then Play. (Stitch's phone screen timed out twice.)
- **Only real data:** Stitch invented readouts (a stereo camera, a point cloud, "sonar 40 kHz", a gallery). The page shows only what the tank and the engine send: the sonar distance, the left / right track power, the camera's pan, the boxes and their words.
- Bridge LLD R27.4 amended.

## 205. The `/ai` page's voice, the battery bar and a test button (owner, 2026-11-04)
- **Voice works:** on the owner's iPhone (Chrome) after the first tap, and in Chrome on the Mac. On the Mac the owner's Chrome said "SPEAKING…" with no sound - also in an Incognito window - while a clean Chrome on the same Mac spoke the same page: Chrome's speech service had got stuck; **a full quit (⌘Q) and restart fixed it.** The page needs no change for that.
- **What changed on the page:** the first tap speaks the sentence on screen inside the tap (iOS ignored a silent unlock); no `cancel()` before speaking; a voice on the device is preferred (`pickVoice`); the VOICE button shows SPEAKING… or the browser's error and names the voice; **[ TEST SOUND ]** plays a beep, then says "Hello, I am the tank.", and lists what the browser reports (number of voices, the voice used) - a beep but no words means the speech voice, no beep means the sound output.
- **Battery bar:** the battery chip is a small cell that fills, with the percent - the drive page's 2S curve and 10-reading average, amber when low, red when critical, "USB" on USB power.
- **Laptop: one screen** (no page scroll; a short window compacts the right column) - checked at 1440×900, 1440×790, 1280×720.

## 206. A friendly theme for children - CSS only (owner: "only change should be via CSS and no code change, everything should stay as is", 2026-11-04)
- **What a theme is:** only colours, fonts, corner radius and effects. The same page, elements, words, order and behaviour; a screenshot in either theme shows the same things in the same places.
- **How:** every colour / font / radius / effect is a CSS variable; a second set of values `[data-theme="play"]` in one shared `web/theme.css`, put into pages at build time (as the shared icons are). The `/ai` page first; the drive page, Settings and `/logo` can take it later with no change to their code.
- **STOP stays big and red in every theme;** amber "never seen" and the warnings keep their meaning (only the shade may change).
- **The switch (recommended, to confirm with the design):** a small theme button in the header that sets the theme and remembers it on the device - the only non-CSS part, a few lines, no page logic.
- **Design first:** the friendly palette made in Stitch on the approved `/ai` screen (colours and fonts only), for the owner to approve.
- **Design approved (owner, 2026-11-04):** the Stitch design system **"Sunny Play"** (project 9914699709114202518, `assets/9779248838636593021`) - colours, type, shape and effects only, no layout: cream `#FFF8EC` page, white cards, sky-blue `#1F6FD1` / `#4AA3FF` headings and lines, navy `#1D2B44` text, grass-green `#34B36A` main action, orange `#F08C00` careful / never seen, STOP always solid red `#E8382E`; the robot face sunny yellow with navy eyes and pink cheeks; rounded type (Quicksand / Nunito; on phones the system's rounded font); 12 px corners, 18 px cards, soft shadows, no scanlines, glow or brackets. Stitch also made a "Sunny Robot Control Hub" system by itself from a timed-out variants request - not ours, ignored.
- **The switch (owner: "yes switch button"):** one small button in the header (a palette icon, before STOP) flips between the two looks and remembers the choice on the device (`localStorage` `cq_theme`). It is the only non-CSS part: a few lines in the page's `<head>` that set `data-theme` on `<html>` before the page is drawn, so there is no flash of the other look.
- **The default (owner: "sunny on phone cockpit on laptop"):** with nothing remembered, a touch device (`(pointer: coarse)`: phones and tablets) gets Sunny, anything with a mouse gets the cockpit. Decided by the pointer, not the width, so a phone turned sideways (wider than the laptop layout's 900 px) stays Sunny.
- **Ruling - `theme.css` waits:** while only `/ai` has the theme, both sets of values stay in `ai.html`'s own style; the shared `web/theme.css` (packed in as the icons are) is made when a second page takes the theme - it costs one move then, and nothing is built that nothing uses now.

## 207. Sunny Play on every page; drawings take their colours from CSS (owner, 2026-11-04)
- **What (owner: "now this theme should be for all the pages i.e drive, logo and settings"):** the two looks of §206 on Drive (`/`), `/logo`, `/settings` and `/help` as well as `/ai`. Help included so that opening it from a Sunny page does not jump back to dark green.
- **One choice for every page:** the same `localStorage` key `cq_theme` (one origin, so one setting per device); the same default (Sunny on a touch device, the cockpit with a mouse).
- **Where the button is:** `/logo` - the palette button in the header before STOP (as `/ai`); `/settings` - the palette button at the right of the header; Drive - a **LOOK** item in the ☰ MENU (the driving screen has no spare room); `/help` - no button, it follows the choice.
- **Drawings (owner chose option 1 of 2, after asking "should all not be CSS, why draw"):** the heading tape (Drive), the path and its small copy (`/logo`), the Tune graphs (`/settings`) and the boxes over the camera picture (`/ai`) are drawn by code on a `<canvas>` - pictures that change up to 20 times a second, which CSS cannot style. Their colours were written in the code. The one code change: they now read the colour from the page's CSS variables when they draw (`cqTheme.colour("--ui")`) and redraw when the look flips. After it, **CSS decides every colour on every page, drawings included**, so a later theme or a tweak is CSS only. Rejected: redrawing them as SVG (four rewrites, heavier on a phone, more risk, for no gain).
- **How:** each page keeps its own cockpit values in its `:root` (so the cockpit cannot change); one shared `web/theme.css` holds only the Sunny values under `:root[data-theme="play"]`, and a shared `web/theme.js` (pick the look before drawing, flip and remember, read a colour); both put into every page's `<head>` at build time by one marker `<!--CQ:THEME-->` (as the icons are). Fixed colours left in the pages' CSS become variables first. The `/ai` page's Sunny block moves into `theme.css`; its `--line` (the base glow colour) is renamed `--tint`, because `/logo` and `/settings` already use `--line` for a faint rule line.
- **Unchanged:** layout, words, order, behaviour; STOP solid red in both looks; the cockpit (checked by comparing every element's and every `::before` / `::after`'s computed colours, shadows, fonts, background images, corner radii and display with the page before the change).
- **Size:** `/logo` is at 25.4 of 26 KB gzipped; its budget becomes 28 KB (flash has room). The others stay inside their budgets.
- Bridge LLD R28; Plan Sunny (`docs/superpowers/plans/2026-11-04-plan-sunny-every-page.md`), branch `plan-sunny` from `plan-z2b` (merged after it).
- **As built (Plan Sunny, 2026-11-04):** all five pages in both looks; one choice per device across them; STOP solid red in both; the cockpit compared element by element with the commit before the change (5521b22) on all five pages at phone and laptop size - identical. Changes from the plan: `/logo`'s switch is a **LOOK item in its ☰ menu** (a header button wrapped the title "[ TANK LOGO ]" onto two lines on a phone), like the drive page; `/settings` has the palette button in its header; more names renamed so none means two things (`/ai` `--line`→`--tint`, `--ui`→`--font`; the drive page's `--edge`→`--inset`); the code in `/logo` and `/help` keeps a fixed-width font in Sunny (`--code-font`). Gzipped sizes: `/` 22.4 KB, `/settings` 24.9, `/logo` 27.6 of 28, `/ai` 18.7, `/help` 10.9. Final review (fresh reviewer, 0 critical, 4 important, 9 minor - all fixed, each with a check that failed first): the `/logo` error pointer's font fixed-width; navy text on orange (white was 2.5:1); a white halo on the drive page's stick titles over the video; the Task 7 checks committed; one Sunny HUD value; Sunny's corners (12 px, cards 18 px), no scanlines, corner brackets or stick glow on every page; the `/logo` code colours darkened to 4.6:1 on cream; the phone's browser bar follows the look; steady digits on the drive page; a `</style` in `theme.css` fails the build; `theme.css` in sections so each page carries only its own Sunny values (`/logo` 27.2 of 28 KB). Tank flash and the iPhone check: pending (the tank was off).

## 208. One top bar on every page: 🎨 look, ☰ menu, STOP (owner, 2026-11-04: "the theme button should be everywhere, so should the menu button ... uniform across all the pages"; "yes to all, go with recommended")
- **The same three, same order, same size, top right on every page:** 🎨 (flips the look, §206-§207), ☰ (the menu), STOP. The 🎨 button is never inside a menu any more (LOOK leaves the Drive and `/logo` menus).
- **One menu everywhere:** DRIVE, LOGO, AI, SETTINGS, HELP, always in that order, each with its icon and a short line (the drive page's sheet, which was the richest), the page you are on marked. It replaces the drive page's ☰ MENU sheet, `/logo`'s plain list, and gives `/settings`, `/help` and `/ai` a menu they lacked.
- **No "< DRIVE" link:** DRIVE is the menu's first item. It frees the room that wrapped `/logo`'s title on a phone; each page's top bar is its title on the left, the three on the right.
- **STOP on every page, Settings and Help included (owner: yes).** On Drive, `/logo` and `/ai` STOP keeps exactly its present behaviour (each page's own handler: Drive's latch and hide-STOP rules §201, the program stop). Settings sends `stop` and `logo_stop` (its Tune distance test and camera centring move things). Help does not keep a connection (the bridge takes 4 WebSocket clients and a reading page should not hold one): pressing STOP opens a socket, says hello, sends `stop` and `logo_stop`, waits for the ack (2 s at most) and closes; it says "Stopped" or "Couldn't reach the tank - use another STOP". STOP from a device that is not driving holds until the driver lets go (§72), as from any other page.
- **The drive screen (owner: yes):** its top-right cluster becomes [🔈] [STICK] [🎨] [☰] [■ STOP] - the sound and controls chips stay where they are, the three shared ones end the row.
- **Built once:** the three buttons and the menu are one shared piece (`web/bar.html`, `bar.css`, `bar.js`) put into every page at build time (`<!--CQ:BAR-->`), as the icons and the look are; a change is made in one place. It looks right in both looks.
- Bridge LLD R29; Plan Top Bar (`docs/superpowers/plans/2026-11-04-plan-topbar.md`), branch `plan-topbar` from `plan-sunny`.
- **As built (2026-11-04, flashed over WiFi; every page served by the tank carries `window.cqBar =`, checked with `curl --compressed`):**
  - **Drive on a phone: two rows (ruling, owner to confirm on the iPhone).** Below 1000 px wide, 🎨 ☰ STOP sit on top at the right and [🔈][STICK] just under them; from 1000 px it is the one row [🔈][STICK][🎨][☰][STOP]. Measured on the stand-in tank: the one row is about 340 px wide and would run 45 px into the centred heading tape at 844 px (the iPhone on its side) and 109 px at 667 px; the old ☰ MENU chip already overlapped the tape by 20 px at 844 px. The right distance gauge now starts 104 px from the top below 1000 px (was 60 px), under the second row.
  - **STOP:** Drive, `/logo` and `/ai` keep their own handlers unchanged (`hide_stop_check` passes). Settings sends `stop` + `logo_stop` and, when its own socket is down, stops through a socket opened for the press and says "Stopped" / "Couldn't reach the tank - use another STOP" (a page's STOP only gains paths). Help shows "Stopping…" at once, then the answer, in a line of its sticky top bar so it is seen wherever STOP was pressed; only the latest press's answer shows; "Stopped" means the tank acked the stop itself (not just the program stop). On `/logo`, Esc with the menu open closes it **and** stops - `/logo`'s rule is Esc stops from anywhere, even in a dialog.
  - **The same three everywhere:** at 390, 1440, 1280 × 600 and 844 × 390 the three sit at the same place and size on `/ai`, `/settings`, `/logo`, `/help` (within 1 px); `/settings` and `/help` headers now run the full window width (the bar at the top right, 16 px from the edge). `/logo`'s STOP lost its "Esc" key hint for a hover title (same size as the others) and its octagon icon for the shared hand.
  - **Colours:** the bar uses `--bar-*` names that default to each page's own (R28) names; `/ai` and Drive map them in their `:root`. No new fixed colours. The menu is a `div role="navigation"` (`/ai`'s own `nav` style laid a `<nav>` menu out sideways).
  - **Final review (opus, whole branch): no critical; 2 important and 9 minors fixed** - Help's answer could be scrolled off screen; `/settings` had no dim layer in the cockpit; "Stopped" on any ack; Help's answers out of order; Help's script lost strict mode; STOP's toast under the dim layer; the menu open again after iOS Back; `100vh` on iOS; `/logo` keys acting behind the menu; menu focus; a doc word. Left as noted: Safari 14+ for `:where()`; a Help STOP refused as a 5th client may still be applied by the bridge's fast path (it then says "Couldn't reach" - the safe side).
  - **Sizes (gzipped, after the review fixes):** `/` 24 392 B (25 KB budget), `/settings` 27 560 B, `/logo` 29 984 B - **budget raised 28 → 30 KB** (ruling: the bar adds about 2.5 KB; flash has room), `/ai` 21 040 B, `/help` 14 505 B.
  - **Checks:** `bar_check` (new; every page, both sizes, the menu, STOP over the dim layer, Esc, the look, Help's silent tank and double tap, Settings with its socket down, the drive rows and gauge), `bar.test.js` (5), `test_bar_pack.py` (4), and the older `look_check`, `ai_check`, `theme_check`, `hide_stop_check`, `browser_check`, `browser_check_wide`, `browser_fix_check`, `camera_centre_check`, `camera_tuning_check`, `icons_check`; 79 node tests and the Python unit tests.
  - **Still to do:** the owner's iPhone check - the same three on every page, the menu, 🎨, the drive page's two rows. (STOP on Settings and Help: checked 2026-11-05, §210.)

## 209. One status strip on /ai, /logo and /settings (owner, 2026-11-04: "the metric strip in ai and logo should be same, copy the ai metric strip to logo page"; "add the wifi and uno chip throughout"; pictures/s on AI only; /logo budget 32 KB)
- **The same strip on both pages, in this order:** battery (a cell with %, amber low, red critical, "USB" on USB power), AI HELPER on / off, pictures/s (**/ai only**: it counts the AI helper's camera feed, which /logo does not open), HDG, POS, SPEED, **WIFI** (home with its strength, own WiFi, reconnecting), **UNO** (online / offline). WiFi and UNO join /ai's strip; /logo's volts, WiFi and UNO chips are replaced by the strip.
- **Where each value comes from (no new connections):** battery from the tank's `ts` (averaged over 10 readings, as now); HDG and SPEED from `tf`; UNO from `welcome` / `ts`; WIFI from `wifi_status` (each page asks for it on connect, as /logo does now) and "reconnecting" when the page's socket drops; AI HELPER on /logo from the tank's `ai_at` (an address = the helper is running), on /ai from its open feed (as now); POS on /ai from the engine's pose (as now), on /logo from the running program's `logo_pose` (cm shown in m, as /ai).
- **Built once,** like the top bar (§208): `web/strip.html` / `strip.css` / `strip.js` (`window.cqStrip`) put into each page at `<!--CQ:STRIP-->` by `pack_web.py`; the battery and WiFi rules move into `strip.js` (out of `ai.js` and `logo.js`, their tests with them).
- `/logo` budget 30 → 32 KB (owner). **Settings gets the same strip too (owner: "yes go, settings too")** - its battery / WiFi / UNO chips are replaced; AI HELPER from `ai_at`, POS from any running program's `logo_pose`. Drive keeps its own over-the-video chips.
- Bridge LLD R30; Plan Strip (`docs/superpowers/plans/2026-11-04-plan-strip.md`), branch `plan-strip` from `plan-topbar`.
- **As built (2026-11-04, flashed over WiFi; /ai, /logo, /settings carry `window.cqStrip =`):**
  - **Where it sits (owner: "aligned from the left", then "it should be on the first line, why waste space"):** on a laptop (900 px and wider) the strip is on the first line, right after the title and before 🎨 ☰ STOP, on all three pages; when the line is short (e.g. /ai at 1024 px, with its PLAY / ROOM / INSIDE tabs) it wraps inside its own space and the three stay at the top right. On a phone the title and the three fill the first line, so the strip is the second line, starting at the left (16 px, as on /ai). A chip never shrinks; an unknown AI HELPER shows a hollow dot.
  - **AI HELPER on /logo and /settings shows "AI HELPER --" (no warning colour):** the bridge sends `ai_at` only to clients that say hello as `ai-page` (R27.1), so those pages cannot know. **Open for the owner:** send `ai_at` to every page (a small bridge change) so the chip shows ON / OFF everywhere.
  - On /ai, POS stays the engine's position while an AI word runs (a program's `logo_pose` no longer overwrites it); a dropped socket clears HDG, SPEED and POS too.
  - A home network at -65 dBm or weaker shows the WiFi chip amber on Settings too (as /logo already did).
  - **Final review (opus): 1 critical, 3 important, 5 minor - all fixed:** the strip's `cFps` hid Settings' camera frame-rate control (now `cFpsCap`; a build test finds no id twice); AI HELPER always amber "OFF" on /logo and /settings; POS jumping on /ai during FIND; /logo's own `.dot::after` drawing into the strip (the strip's classes are `sdot` / `scell` and it sets its own colour and font); a page using `cqStrip` without the marker now fails the build.
  - Sizes (gzipped): /ai 23 169 B (24 KB), /logo ~31.7 KB (32 KB), /settings ~30.1 KB (36 KB).

## 210. One link for every page, in model / view / controller (owner, 2026-11-04: "it should follow the MVC model"; "yes to all, go with recommended")
From the web architecture review (`docs/reviews/2026-11-04-web-architecture-review.md`): each page had its own copy of the
tank link and the STOP wiring, and the copies had drifted - some in STOP.
- **MVC, one way round:** the tank's messages go to a **controller**, which updates a **model** (data and rules only, no
  screen code, every rule tested in node), which tells its **views** it changed; a view only draws. Commands to the tank
  go only through the controller.
  - Models: a shared **TankModel** (link state, battery, WiFi, Uno, HDG, POS, SPEED, AI helper, who drives); each page's
    own model beside it (`LogoCore`, `AiCore` already; a new **DriveModel** for the drive page's safety rules - when
    hiding stops the tank (§201), the latch release (R6) - so they are tested in node, not only by hand).
  - Controllers: **cqLink** (the connection: hello with the page's name, ping each second, a silent link closed after
    4 s, reconnect with backoff, no link while the page is hidden §77, the WiFi strength asked every 10 s) and the top
    bar's STOP input (**cqBar.onStop**).
  - Views: the status strip and the top bar become views; each page's own drawing listens to its own model.
- **STOP on every page (owner: yes):** it acts on touch (`pointerdown`), and on Enter / Space from the keyboard; when the
  link is down it stops through a socket opened for the press (`cqBar.stopOnce`) and says so - never silently lost.
- **WiFi strength (owner: yes):** the page asks the tank every 10 s while linked (no firmware change).
- **Order (owner: yes):** first make room - the packer strips whole-line comments from the pages' scripts and styles
  (about 1-2 KB a page), so no budget is raised again; then the link.
- Plan 1 of 4 from the review: this plan moves the shared parts and every page's link and STOP; splitting the rest of
  each page's own code into model and view comes page by page in later plans.
- Bridge LLD R31; Plan Link (`docs/superpowers/plans/2026-11-04-plan-link.md`), branch `plan-link` from `plan-strip`.
- **As built (2026-11-05, R31.7):** every page with a link (Drive, /logo, /ai, /settings) uses cqLink; Help wires its STOP
  with `cqBar.onStop`. Pages 0.3-2.3 KB smaller than before the plan (comments stripped), no budget raised. STOP: on touch
  and from the keyboard on every page; with the link down **or quiet for more than 1.5 s** it also goes through its own
  socket and says the answer. The drive page's safety rules (§201, R6) are node-tested in DriveModel; it now reconnects
  after a failed attempt and takes its WiFi strength from the link. Final review: no critical, 1 important and 8 minor,
  all fixed. **Open:** the owner's stand check (STOP on each page; Drive while driving the tracks on the stand; WiFi off
  and on).
- **Fix (owner 2026-11-05: "yes fix the wifi chip"):** the drive page's WiFi chip showed a green "-" until the link's
  first WiFi report - R31 dropped the old /info poll that turned it red when the tank could not be reached. It now
  starts off (red), as before. Found by `look_check` during Plan Z2b-2; `link_check` checks it. `ai_check`'s stand-in
  tank now answers the link's ping (silent, it made STOP open its own short socket and the check lost the link).
- **The strip's WiFi chip says which WiFi (owner 2026-11-05: "HOME" was confusing - the AI has a home spot too; chose
  "Network name"):** on the house WiFi the signal bars and the network's name (`ssid` from `wifi_status`, cut to 10
  letters with "…"; none: HOUSE WIFI); on the tank's own WiFi a tower and TANK HOTSPOT (warning colour when it fell
  back to it because no house WiFi was found); CONNECTING and WIFI -- as before. Page only, no firmware change.
- **Owner's tank check (2026-11-05, plan-link 4088d7d on the tank, tank on the floor; owner: "all good"):** STOP on
  each page (laptop and iPhone; Settings and Help say "Stopped"); Drive on the floor from the iPhone - a gentle push
  forward, letting go stops it, STOP while moving stops it at once and it stays stopped while the stick is held, then
  drives again after letting go; laptop WiFi off - Drive shows OFF within ~4 s and STOP says "Couldn't reach the tank -
  use another STOP", WiFi on - it comes back by itself; a reloaded Drive shows the WiFi chip red until it connects;
  `/ai`, `/logo` and `/settings` show the house WiFi's name with bars. All as designed. This also covers §208's STOP on
  Settings and Help.


## 211. Z2b-2: one Room tab; layer ideas parked (owner, 2026-11-05: "so the room tab only"; "replace it with 'find this thing' from the pins"; "note it, we will discuss later, let's go with current plan")
- **One new tab, ROOM** (the /ai page becomes PLAY | ROOM). The Inside tab of §200 is dropped for now: its parts were
  either already on Play (the camera, boxes) or engineer-only.
- **No tap-to-go.** In its place, **find this thing** from the pins: tapping a remembered thing's pin on the map, or its
  FIND button in the "I remember" list, starts a `find` for it (the same skill as the Play tab's FIND).
- **The Room tab:** the map (floor seen, high / low obstacles, the play area, home, the tank and its camera view, the
  trail, pins of remembered things), a **layers** panel (floor & obstacles, tank & camera, home & play area always on;
  things and trail on; why off; careful zones and earlier runs "later"), **I remember** (name, where, when, FIND), and one
  line of room facts (home, play area, floor seen). Laptop: map left, panel right; phone: map full width, layer chips and
  the list below. With the AI helper off: an empty map saying to start it.
- **Stitch screens:** `docs/design/stitch/22-ai-room-desktop-v1.jpg` (Cockpit), `23-ai-room-mobile-v1.jpg` (Sunny Play).
  Owner: "cool it's good". To fix when built: Stitch's made-up technical words (occupancy grid, lidar, SLAM, ids,
  latency, density) become plain words; no compass words (the map is from the home mark); the "?" places to check only
  in the why layer; the real status strip on the phone; our own icons; room facts on one line.
- **Parked ideas, to discuss later (owner):**
  - *More map layers:* which sensor made each mark (camera depth vs the distance sensor); where the camera has looked;
    the keep-away band; why (route, places to check, maybe-sightings); "where am I?" - a circle that grows as the
    position drifts; fading remembered marks; moments on the trail (stopped, blocked, STOP, found); a Tank Logo
    program's path on the room map; earlier runs. My recommendation was 1 sensor, 3 keep-away, 5 where am I, 7 moments.
  - *More camera layers (view B's LAYER list, beside DEPTH):* floor & obstacles tinted on the picture; the way it wants
    to go; distance rings at 0.5 / 1 / 2 m; the horizon and the camera angle it thinks it has; the distance sensor's
    beam and reading; what the ball finder sees (its colour mask); maybe-things with scores; remembered things out of
    sight. My recommendation was floor & obstacles, the way, rings, the sonar beam. Tints need a small picture from
    the engine as depth does; rings, horizon and beam the page can draw.
- **More decisions (owner, 2026-11-05: "if I am able to name this should be good"; "yes go write it"):**
  - **Naming the big things:** the map knows only high / low blocks, not what they are (the Stitch "bed" / "wardrobe"
    were made up). Tap a red or amber block, type a name ("bed"); the name sits on the block from then on. Tap a named
    block to rename it or take the name off. Saved with the home (`--home`), else kept for the run. Names are only
    labels and words for "where" ("near the bed · 2 min ago"): **no FIND "bed"** - driving to a named place would be the
    GOTO word the owner said no to (§191). The same name twice is allowed.
  - **Where without a name:** the nearest name or remembered thing within 1 m ("near the chair"), else the distance from
    home or the start ("1.2 m from home").
  - **The map view:** home's forward up (no home: the start's); it fits itself to the floor seen; no pinch or drag yet;
    no achievements on this tab.
  - **The data:** from the engine's AI feed (port 8770), sent only while a page shows the ROOM tab: the map as a small
    picture of cell kinds (unknown / seen before / floor / low / high) the page paints in its own look, about once a
    second when it changed; the trail, home, play area, remembered things, names and the why as small lists of points.
  - **FIND from the map** goes through the tank exactly as the Play tab's (a one-line `FIND "word` program): nothing on
    the feed drives the tank.
  - **`/ai` budget 24 → 30 KB** gzipped (owner: "Raise to 30 KB").
  - **GO THERE on a named block (owner, 2026-11-05: "yes go there seems good for named block"):** things keep FIND (a
    thing may have moved; FIND goes to its remembered spot first, then searches, and stops ~30 cm short); a named block
    does not move, so its card has **GO THERE**: `SETXY` to a spot on free floor ~30-45 cm from the block, on the side
    nearest the tank. The engine picks the spot (only it knows the free floor) and sends it with the name; the page turns
    it into the one-line program `SETXY <right cm> <ahead cm>` from the tank's pose now and runs it through the tank like
    FIND. Still no GOTO word: the child sees the coordinates SETXY uses.
  - Design: AI engine LLD §23, bridge LLD R32.
- **As built (2026-11-05, Plan Z2b-2; tank checks pending):** the ROOM tab - map, layers, I remember with FIND, names on
  blocks with GO THERE / RENAME / TAKE OFF, room facts; INSIDE gone. Final review: no critical, 1 important (the GO THERE
  spots were worked out ten times a second while the map changed - now at most twice) and 7 minor, 6 fixed; left: `/ai`
  is at 29.9 of 30 KB, so the next tab needs a budget decision. Found on Plan Link: the drive page's WiFi chip showed
  green "-" before it had ever connected (was red) - fixed on plan-link (R31.8, owner) and merged in. AI engine LLD
  §23.7, bridge LLD R32.6.
- **Stand check so far (2026-11-05, tank on the room2 home mark, 14 % battery):** the map with room2's blocks, the
  layers and I REMEMBER (10 things) all show; naming works ("door") and the name is kept across an engine restart, now
  with a GO THERE spot. A restart counts as a run for the home, so the kept obstacles fade a step each time (804 → 734
  cells; Plan Z8's rule, not a fault) - tests run on a copy of room2, the owner's own is untouched.
- **Naming is hard to find, and a tapped block is not shown (owner 2026-11-05: "dont find any way to name"; "when block
  is clicked shoud it not be hightlighted"; agreed with the recommendation - "rest is good"):**
  - A hint line under the map: "Tap a red or amber block to name it."
  - **The tapped block lights up** while its "What's this?" card is open: the page works out the same joined block the
    engine will name (the blocked cells joined by 8 neighbours to the one nearest the tap, at most 4000 cells) and
    draws it in its own colour (`--room-pick`) with a dot at its middle, where the name will sit. A name's card lights
    its block the same way. Closing the card, naming, or a tap elsewhere clears it. Why it matters: the engine names
    the **whole joined block** at its middle - tapping the end of a long wall names the wall's middle, and the light
    shows that before NAME.
  - **Easier to hit on a phone:** a tap counts within 15 cm of a block **or 16 screen pixels**, whichever is more; the
    page sends the engine the block cell it found (not the raw tap), so the engine's 15 cm rule still holds.
  - Kept: a name is on the whole joined block (owner did not take "name just the part I tapped"). Page only, no engine
    change. Bridge LLD R32.7.
- **R32.7 on the iPhone (2026-11-05, build 3eac554, owner: "all work except for pinch and drag"):** the hint line
  shows; tapping one end of the long wall lights the whole joined block with its dot; closing the card clears it;
  "door" lights its block and shows its name; a small block lights, empty floor gives no card. **Pinch and drag do
  nothing** - as designed above ("no pinch or drag yet"); my check step wrongly asked for it.
- **Pinch and drag: parked (owner, 2026-11-05: "a").** Options were A leave it (the map fits itself; the room fits
  the phone; `/ai` has 66 B of its 30 KB left), B double-tap for 2x around the tap, C full pinch and drag with a
  "fit" button. Chosen A. Revisit with B if a bigger room makes blocks too small to tap.
- **A fresh map of the room (2026-11-05, owner: "disregard the room and build the room again"; "delete old map"):**
  a new test home `room3` in the worktree (the owner's `room2` untouched). First EXPLORE missed the right side of
  the bed: the page's **play area is on at 2 m by default**, so it explored only within 2 m of the start. The owner
  read "2 m" as a total distance driven - it is a radius round the start; the label "Play area 1 m / 2 m" does not
  say so (open: a clearer label, `/ai` has 66 B left). Second EXPLORE with the area off, recorded: **done** after
  96 s, 16.8 m driven, at most 3.3 m from the start, ~31 m^2 of floor seen, the right side of the bed included (owner:
  "this time it was successful explore"). Seen floor reaches one edge of the 8 x 8 m map; a bigger room would need
  a bigger map.

## 212. Battery: a bigger pack, and saving power when nobody is watching - parked (owner, 2026-11-05: "so can we increase it"; "yes note it for later")
- **Found:** the tank was at 14 % during the Z2b-2 stand check. ELEGOO publishes the pack as 7.4 V lithium (2S, 7.2-8.4 V)
  but no mAh; shops say ~2 h of play (stock kit, no camera streaming). Our capacity is still unknown - the owner will read
  the pack's label and measure its space.
- **A bigger pack (owner's choice later):** same voltage (2S; the motors, the Uno and the battery thresholds depend on it),
  more mAh - a protected 2S pack of two good 18650s (~2600-3500 mAh) in place of the original (recommended), or 2S2P if
  it fits and the weight is fine. Only packs with a protection board, no mixed cells, the plug's polarity checked; the
  ELEGOO charger still works, just longer.
- **Parked design: save power when nobody is watching (bridge).** After the motors, the camera and its WiFi stream draw
  the most. Idea: turn the camera off (or drop its frame rate) when no page and no AI engine is reading it, and back on
  when one connects. To design after the Z2b-2 tank checks; it must never delay a STOP or the drive page's picture.

## 213. More themes - explored, parked (owner, 2026-11-05: "it's for later, i was exploring how easy or difficult it will be")
- **Found:** the 🎨 button flips between two looks (cockpit, Sunny Play); `pack_web.py` copies `theme.css` into every
  page, so each extra theme costs every page ~1 KB gzipped - `/ai` has 66 B left. Adding themes the current way does
  not fit.
- **The way it would be done (recommended, not approved yet):** (1) the themes move into one shared, cached
  `/themes.css` that each page links in its `<head>` (render-blocking, so no flash of the wrong look; the pages get
  Sunny's ~1 KB back); (2) the 🎨 flip becomes a small picker with a swatch per theme, the choice kept per device,
  the default as now (touch: Sunny, mouse: cockpit); (3) first new themes: Space (dark: navy / violet / cyan), Ocean
  (light: sea blues and sand), High contrast (black / white / yellow); (4) rules for every theme: STOP always red,
  warnings amber / orange, the room map's low blocks amber and high blocks red (the hint says "red or amber"),
  readable contrast, and a test that every theme sets every colour the pages use.
- **Not in it:** themes made on the page, per-theme layouts or fonts beyond what Sunny does, sounds.
- **Effort:** small - one packer change, the bridge serving one more file, the picker in the shared top bar, the
  colour blocks. Design (bridge LLD R33) and plan when the owner picks it up.

## 214. The cheap missions are lessons in `/logo`; the people games come first (owner, 2026-11-05: "these should go in /logo"; "i was thinking of advanced like play with the baby or follow the baby")
- **Lessons (decided, built later):** go home, where is my ball, hot and cold, treasure hunt - ready-made Tank Logo
  programs in a "Lessons" list on `/logo`, each opening in the editor with a short explanation and something to
  change. Not on `/ai` (no room; children should see the program). Draw what you saw is the ROOM tab already.
- **Next slice:** Spec 10, the people games (§194: follow me, "don't let the baby catch you"), now with "follow the
  baby" - design first (brainstorming), safety before anything moves.
- **The baby game, in the owner's words (2026-11-05):** "first always face the baby except for escape; if the baby
  crawls or walks towards you, escape; if the baby goes away from you, follow" - "but it will be big, let's find the
  small one". So: one game (face, escape, follow) built in small slices, the smallest first.

## 215. FIND's maybes are dropped too easily (floor run 2026-11-06, room3; owner: "the filter is aggressive, even if a single frame captures an object it should trigger a maybe and an investigation"; "to look should be at least 40-50 cm, its camera is not good and only at this distance one can be sure")
- **Found in the recordings (`--record`, room3):**
  - FIND toy: a maybe of the real toy at 35 s, ~1.03 m away; a 1.5 s look from there; the detector flickered, so
    the 3 sightings within 0.5 s were not reached; the spot was **ruled out**, and every later sighting near it was
    **ignored** (candidates.py: "near a ruled-out one ignored") - seen again at 37-38 s and dropped. Found 65 s
    later by chance from closer: `done` 104 s, ~38 cm from the toy.
  - FIND chair: a chair confirmed at 20 s and chased, lost after ~25 s without reaching it; then every remembered
    chair spot ruled out, floor searched until the owner's STOP at 154 s (7040). A wheeled office-chair base.
  - EXPLORE (play area off): `done` 92 s, 17 m. GO THERE "door": `done` 24 s, 4.7 m, within 15 cm of its spot -
    but "door" and "front wall" sit at the same point (one joined block), so the spot is worked out from the wall.
- **Options put to the owner:** A a ruled-out spot opens again when seen again (at most 2 more checks per spot);
  B during a check, 2 sightings any time in the look confirm (the strict rule stays for passing glimpses); C check
  from closer; D find why the chair chase lost the chair.
- **Decided (owner):** C - **a check looks from 40-50 cm**, not 1 m (`CHECK_CLOSE_M`, today `SURE_REACH_M` 1.0).
  Then A + B + D too (owner: "yes"). D found: the chair was lost at 1.3 m while the camera, at the driving tilt,
  saw only its wheeled base; the chase swept from there, gave up, and its candidate was ruled out.
- **Design:** AI engine LLD §24 (Plan Z9, branch `plan-z9-find`): checks from 0.5 m of the spot (tank centre, the
  lens 0.42-0.5 m away); a ruled-out spot seen again opens again, at most 2 times; 2 pictures with a maybe at the
  spot during a close look confirm it; a lost chase leaves a pending candidate at the last seen spot. The search's
  "looked at" radius stays 1 m (my call).
- **Built (Plan Z9, 2026-11-06, branch `plan-z9-find`; AI engine LLD §24.7):** engine tests and replay pass; one
  thing to watch on the floor - a maybe that shows at one spot in every still picture from 50 cm now ends FIND
  `done` there (B as approved). Floor check pending.

## 216. Lessons in `/logo` - slice L1 designed (owner, 2026-11-05: "let's finish this first"; hot and cold: "both"; 2026-11-06: "till then we can develop the pending feature")
- **Decided earlier (§214, chat 2026-11-05):** the lessons are built-in read-only programs like the examples, with
  their explanation as `;` comments at the top and a `Try this:` change; a `[ LESSONS ]` section on `/logo`,
  numbered; no new words unless a lesson cannot be written without one; hot and cold **both ways**.
- **The five lessons:** 1 `back_to_start` (SETXY 0 0 goes back to where *the program* started, not the taped home
  mark - so "back to the start", and the point is drift), 2 `where_is_my_ball`, 3 `treasure_hunt`, 4 `hot_and_cold`
  (the tank stands still, the child brings the ball; found within 40 cm, §215), 5 `hot_and_cold_hunt` (wander 2 s,
  stop, listen, again - a program cannot beep while WANDER drives; found within 50 cm).
- **My calls:** the order on the list (saved, lessons, examples); 40 / 50 cm as "found"; `AREA 2` in the lessons
  that search; lesson 2 says the seconds only if SAY takes a number (SENTENCE is level 3).
- **Design:** Tank Logo LLD §25 (branch `plan-l1-lessons`). Plan: `docs/superpowers/plans/2026-11-06-plan-l1-lessons.md`.
- **Built (Plan L1, 2026-11-06, branch `plan-l1-lessons`; Tank Logo LLD §25.5):** the five lessons pass the checker and
  lesson 4's running cases; `/logo` lists `[ LESSONS ]` 1-5. Two wording changes the reader forced: no "to" and no
  "!" inside SAY (lesson 1 says "going back now"). Tank check pending (flash over OTA, then each lesson).
- **Final review (Opus) and the owner's call (2026-11-06, "yes"):** I1 - the happy ending of lessons 4 / 5 said
  "Stopped by you." (7040): the STOP word now ends a program as done; the STOP key keeps 7040 (Tank Logo LLD §25.6).

- **Floor (2026-11-07; lessons firmware, then LAUNCH; "toy" for "ball" - no ball in the room, the lessons' own "Try
  this"):** lesson 2 found the toy in 9 s (a second look at a flash, then the chase); lesson 4 - the tank still, the
  toy pushed in by hand: 48 beeps getting faster, "you found me", Done; lesson 5 (with LAUNCH, §219) found the toy in
  9.3 s with the area off; lesson 1 drove its L but 30 cm from a wall SETXY could not turn back (7024, to look at) -
  from open floor it passed (the L, "going back now", SETXY 0 0 in 5.8 s / 0.6 m, the tune, finished);
  lesson 3 (area off; the toy car as "car", a ball): FIND car 2.3 s (it was in front), FIND ball 53.6 s / 6.6 m,
  SETXY 0 0 15.5 s / 3.0 m, the tune - finished; ~37-41 cm from each thing (tank centre).

## 217. FIND ignores glimpses (floor run 2026-11-06, room4; owner: "i saw box flash on camera many times but it didn't investigate; if one flash it should investigate")
- **The run:** fresh home `room4` (the tank could not be carried to a mark); `WANDER` (area off, closed room), `FIND
  "toy` done in 4 s ~30 cm from the car (seen clearly, so Z9's close look was not needed), `FIND "box` ended 7052.
- **Found in the recording:** 347 of 659 ticks had no usable picture (turning / camera moving: the map can't place
  those sightings, but the `/ai` feed draws them); a near sighting waited while a far remembered box was checked; the
  chase lost the box 0.9 m ahead, swept 20 s and ignored 25 unsure sightings of it; 7052 from the bridge's 300 ms
  deadman while the engine still ticked (cause not known).
- **Decided (owner: "yes" to my recommendation):** A a second look at a glimpse (stop, camera to it, 1.5 s still) +
  B the nearest maybe first + a lost chase checked from near at once. Design: AI engine LLD §25 (Plan Z10, branch
  `plan-z10-glimpse`). My calls: 20° / 15 s / 3 s for "not over and over", 0.6× and 0.5 m for "nearer", the
  send-gap log for the 7052.
- **Changed (owner: "why throw away pictures while turning - we know the tank angle or camera angle"; "stop the
  camera with a margin of error, deduce at what angle the camera may be"):** turning pictures were skipped for blur,
  not for the pose - FIND now uses their sightings (A1; the map keeps its rule). Camera-moving pictures: the servo
  has no sensor, but its real angle lies between where the move started and where it was sent - a glimpse with that
  range gets a second look at its middle (two looks if wider than 50°) (A2). Not chosen: a slower camera, predicting
  the servo's angle (later, if second looks are too many). Approved ("yes").
- **Built (Plan Z10, 2026-11-07, branch `plan-z10-glimpse`; AI engine LLD §25.7):** engine tests pass; floor check
  pending (`FIND "box` in room4 where the box flashed).
- **Floor, Z10 engine (2026-11-07, fresh home `room5`):** `FIND "box` done 30.3 s, 1.1 m, ~35 cm from it - first
  seen in a **turning picture** at 15.4 s (5 cm from where it was), then from still pictures; `FIND "toy` done
  55.2 s, 3.0 m (two ways out near the box and furniture), ~34 cm from the car. The send-gap note printed 259 ms and
  284 ms - close to the bridge's 300 ms deadman (watch; the link, not the deadman, is what to look at).
- **Owner:** "3 then 1" - first a design for the box run's wait (the opening look round ran 9 s past the first
  sighting): AI engine LLD §25.8 (Plan Z10b), then a FIND with the box hidden further away.

## 218. Is the WiFi or the camera the limit? Test 1 (2026-11-07; owner: "our main limit is wifi and not camera?", "do both")
- **Why:** before choosing a camera upgrade (Pi Zero 2 W + Camera Module 3 Wide, or an OV5640 module on the same
  board, or an old phone), measure what limits the pictures today. Script: `scratchpad/camtest/stream_rate.py`
  (the MJPEG stream on :81, 20-30 s, the laptop's arrival times and the tank's `X-Frame-Us` capture times).
- **Standing, nothing else on the stream, VGA quality 12:** 25-27 pictures/s, 17.8 KB each, 3.7 Mbit/s, arrival
  gaps median 36 ms (max 113 ms, none over 200), the tank's own capture gaps the same - everything taken arrives.
  Ping 7.8 ms, no loss.
- **Bigger sizes (camera_set, then back to VGA q12):** SVGA 800x600 18 /s, 26 KB, 3.9 Mbit/s, capture gap 72 ms;
  HD 1280x720 8 /s, 81 KB, 5.3 Mbit/s, capture gap 115-170 ms. The WiFi carried 5.3 Mbit/s without a gap over 170
  ms; the **camera** itself slows down (its capture gaps grow on the tank's clock). Likely the 10 MHz camera clock
  at the weakest drive (§76, chosen so the camera stops drowning the WiFi) - not confirmed.
- **Driving (engine on room7, `AREA 0  WANDER 30`, recorded):** standing before 16.1 /s, wandering 17.9 /s,
  standing after 17.0 /s; arrival gaps median ~56 ms, max 213 / 115 / 121 ms; no drive-frame gap over 250 ms.
  Driving did not hurt the link. The camera's own capture gap was 72 ms standing (36 ms while wandering): in a
  dimmer view the camera takes pictures half as often (longer exposure) - the sensor's light, not the WiFi.
- **Answer:** the WiFi is not the limit (standing or driving, up to at least 5.3 Mbit/s); the ESP32 camera path
  (bigger pictures slow it) and the sensor in dim light are; the laptop takes ~18-19 /s with depth. A better sensor
  on its own small computer (option 2) is where the gain is; a sensor swap on the ESP32 board meets the same
  camera-path ceiling. **Next:** test 2 - the phone camera vs the tank camera through our detector, to see how much
  further things are found before buying.
- **Test 2, first look (2026-11-07 morning, the same light, the toy car at the foot of the sheet by the door):**
  our detector (YOLO-World, `scratchpad/camtest/phone_detect.py`) on the owner's phone photos at tank height - the
  whole photo and a tank-like 640x480 view - and on the tank's own pictures, the tank stepped forward 50 cm at a time
  (`SPEED 25  FORWARD 50`) until the car was found for sure.
  - Phone (640x480 view, car width): 0.91 (89 px), 0.73 (59 px), **0.69 (44 px)**, maybes 0.17 (26 px).
  - Tank: nothing from 0-150 cm forward (the car ~35 px or less); at +200 cm, the car **45 px**: 0.30, 0.38, 0.30,
    0.37 and one 0.17 maybe.
  - **The car the same size in both pictures (~45 px): the phone 0.69, the tank 0.30-0.38** - the tank's picture
    roughly halves the detector's confidence; it is found for sure only from ~45 px (the phone from ~40 px, maybes to
    ~26 px). The further-away failures with both cameras are the detector's own limit.
  - So a better picture (sensor, lens, less noise) gains real distance - the evidence for a camera upgrade (§218
    options); the exact gain in metres needs the same-spot comparison with distances taped.
- **The tank's range for the toy car (stepping back 10 cm at a time from where it was first sure):** sure 0.33-0.55
  with the car 42-44 px wide; one or two stops back maybes only (0.25, 0.22), then nothing (40-50 cm back). At the
  "30 cm back" stop a second try gave sure 2/5 (best 0.36, 35 px): at the edge the tank's detection flickers
  (±10-20 cm). The calibration's floor distance (~1.1-1.3 m) is unreliable here (the glossy floor's reflection
  stretches the box); distances in metres need a tape.
- **The phone from behind the tank:** sure of the same car at 36-38 px (0.47, 0.40) in a tank-like 640x480 view framed
  on the floor line - further away than the tank's camera manages even maybes. (The detector also calls the tank
  itself a "toy", 0.97-0.99.)
- **Decided (owner, 2026-11-07):** "a good camera will surely improve detection, so the camera is the weak point here;
  we will think about that later". Options on file above (Pi Zero 2 W + Camera Module 3 Wide; ESP32-P4 later); not
  now.
- **SEE? / HOWFAR (owner, 2026-11-07: "there was no car but a toy, and it was recognised in the camera feed"):** lesson
  5 with LAUNCH wandered smoothly (2 min, 21.9 m) but HOWFAR said "not seen" ~220 times - the questions answered
  only from confirmed things, the feed draws every detection. Decided ("write it and build it"): SEE? / HOWFAR also
  count single sightings of the last 0.5 s (AI engine LLD §25.9, Plan Z10c); a false sighting may beep for a moment.
- **Built and floor-checked (Plan Z10c, 2026-11-07):** lesson 5 (LAUNCH + HOWFAR "toy) with the area off found the
  toy in 9.3 s - HOWFAR answered from single sightings while it wandered (12 answers under 1.5 m, then under 50 cm).
- **SETXY stuck by a wall (lesson 1's first try, room8) - found by replaying (owner: "setxy"):** false low marks on clear
  marble along the path, driven over by FORWARD 40, cleared too gently (one miss a cell per 100 ms, only wholly under
  the shrunk body) - the tank's own pose became not allowed and every move was refused (7024 after 12.5 s). Proposed
  (owner "yes" to write it): A the driven trail is cleared, B the ways out may leave marks the body already covers
  (AI engine LLD §25.10, Plan Z10d). Why the depth marks shiny floor is left for later.
- **Built (Plan Z10d, 2026-11-07):** the driven trail is cleared and recorded; the ways out may back out along it
  (AI engine LLD §25.10 as built). Floor (room11): FORWARD 40 toward the chest, SETXY 0 0 - done in 6.4 s with no way
  out needed; the false marks did not come back, so the fix was not exercised on the floor. Owner: "b" - the
  room8-layout test stands in; watch lesson 1 near walls in normal use.

## 219. Two things at once: `LAUNCH` (owner, 2026-11-07: lesson 5 was stop-and-go - "let's do C, why test something that we will discard"; "only the main program moves the tank")
- **Found (room9, lesson 5 with the toy):** six `WANDER 2` rounds, each 1.0 s standing (the skill's start stand) and
  ~1 s driving, then the listen pause - the tank drove ~1 s in 3. Options put: A `WANDER 5` in the lesson, B skip the
  start stand between back-to-back words, C two things at once in Tank Logo. **Owner: C.**
- **Design (Tank Logo LLD §26, branch `plan-n9-launch`):** `LAUNCH [ block ]` starts a second part alongside the
  main program; only the main program moves the tank (7057 at check time for a motion, camera or AI action word in
  the block, followed through words of your own); one launched part at a time (7058); STOP in either ends both as
  done; the runner takes turns; lesson 5 becomes `LAUNCH [ FOREVER [ LISTEN HOWFAR "ball ] ]  AREA 2  WANDER 120`.
- **My calls:** level 2; `LOOK` and `AREA` count as moving (the camera and the area belong to the main program and
  its skills); STEP pauses both; one buzzer, the newest sound wins. B (skip the start stand) left for later.
- **Built (Plan N9, 2026-11-07, branch `plan-n9-launch`; Tank Logo LLD §26.7):** all firmware, Logo and page tests pass.
  Found while building: with the main part always first the launched part starved - the parts now take turns going
  first; the bridge holds one question at a time, so the parts ask one at a time. Tank check pending.
- **Floor (2026-11-07, flashed; engine with Z10c, home room10; lesson 5 with "toy"):** with the lesson's `AREA 2`
  the toy was outside the 2 m circle and was never heard (220 rounds "not seen"); with `AREA 0` (owner: "I think you
  limited the search area") - **found in 9.3 s, 1.4 m, driving 89 % of the time**, 12 beeps getting faster, "found
  you", Done. LAUNCH works on the tank: smooth wandering while the launched part listens.

## 220. The 2026-11-05..07 plans merged into main (owner, 2026-11-07: "yes"; "leave this test for some other time")
- Merged in order, each with its own merge commit: plan-z2b, plan-sunny, plan-topbar, plan-strip, plan-link,
  plan-z2b2, plan-z9-find, plan-l1-lessons, plan-n9-launch, plan-z10-glimpse. Conflicts only in docs (bridge LLD
  R31.9 / R32 side by side; CLAUDE.md's plans row and plans list, both kept; design-notes §216-§219 in order).
- On the merged main: logogen check and 32 tests, 907 native firmware tests, 132 page tests, the bridge build, the
  engine's ruff and pyright - all pass; the engine 922 of 923.
- **The one failure, left for later:** `test_route_is_quick` (20 route plans on a cost map with 30 boxes, each must
  take < 20 ms) took 70-97 ms. Not the merge: the branch from before any of today's engine changes (plan-z9-find)
  failed it the same way at the same time (69 ms). The Mac's load was 70-95 - a virtual machine
  (com.apple.Virtualization, ~600 % CPU, up 11 days, not Docker). Rerun it on a quiet machine; it is not loosened.

## 221. The MARKS layer - what the tank makes of the picture (owner, 2026-11-07: "why is the depth map like this, it doesn't provide much, are we using depth map?"; "yes" to a MARKS layer)
- **Answer given:** yes - Depth Anything V2 Small on every used picture builds the room map's marks, finds the camera's
  real tilt and measures heights. The view shows the raw relative depth (green, 60 % over the picture): on a flat
  floor a gradient. Shiny marble fools it (the likely source of the false low marks, §217 / Z10d).
- **Design (AI engine LLD §26, bridge LLD R33, branch `plan-z11-marks`):** the engine sends its per-picture sort of
  pixels (floor / low / high / above) with each feed frame; `/ai` draws it as a MARKS layer - low red, high orange,
  free floor faint green - the default layer, DEPTH still one choice away.
- **Decided (owner, "a"):** the `/ai` page's budget goes from 30 KB to **32 KB** (as `/logo`; flash 47 % used) - it had
  66 B left, MARKS needs ~0.5 KB. Plan: `docs/superpowers/plans/2026-11-07-plan-z11-marks.md`.
- **Built (2026-11-07, branch `plan-z11-marks`):** the class picture rides on each feed frame; `/ai` shows MARKS by
  default (`/ai` 31 627 B gzipped); the class picture travels zlib-packed (Opus final review I1: raw it was ~2.8 Mbit/s
  per page). AI engine LLD §26.5, bridge LLD R33.1.
- **Tank check (2026-11-09, still; nothing drove, the camera at the driving tilt):** the engine from this branch,
  `/ai` on the tank (flashed 2026-11-07): MARKS the default, "VIEW B // WHAT IT SEES" with its legend; every feed
  frame carried marks (112 of 112 in 6 s, ~300 B packed); DEPTH and back switch at once. A person's feet red (low),
  ankles and legs orange (high); door frames' bases marked. **The shiny marble by the doors, with the window's
  bright reflection across it, reads as floor (faint green)** - no red on bare marble (59 % floor, 1.8 % low,
  1.5 % high over 6 s, the same as plain floor); red / orange only at real edges (a dark mat, the wall's base).
  So with the tank still the marble does not fool the depth model: the false low marks that held SETXY (§217,
  Z10d) most likely came from pictures taken while moving or turning - to see with a short drive watching MARKS.
- **Merged into main 2026-11-09 (owner: "1").**

## 222. While the tank waits: the IMU's pitch dropped, the route planner made quicker (owner, 2026-11-07: "2", "ok")
- **The IMU's pitch into the camera model - dropped (owner agreed).** The tank sends no pitch or roll: telemetry's
  `pitch` / `roll` are always 0 (the Uno Lite's tilt angles were built and removed for flash, §92; 654 B free, they
  cost ~630 B). Even back, they would be the accelerometer alone - every speed-up and brake reads as a tilt. On a flat
  floor the depth floor's tilt fix (AI engine LLD §18.4) already takes the slow camera error. Again only with a
  new body board or a real need (a ramp).
- **The route planner made quicker (Plan Z12, AI engine LLD §27 — draft for review).** Measured on the M1 under a
  load of ~27: a route 2.1 ms median, 13.1 ms slowest (`test_route_is_quick` allows 20 ms; it failed at 23.7 ms on a
  busier machine, §220). All the time is the pure-Python A* loop (dict look-ups, the bounds check, the heuristic as a
  call). The same matters on the tank: depth and the detector share the CPU while it drives. Change: flat lists
  over a grid padded with closed cells, neighbour offsets worked out once, the heuristic inline - **the same routes,
  costs and nearest cells exactly** (a test compares against today's planner on random maps), no new library.
- **Built (2026-11-08, branch `plan-z12-route`):** the same routes, costs and nearest cells on 30 random maps;
  **2.1-2.2x** quicker over the test workload (pure Python's limit here - a compiled library would be a new
  dependency and could pick a different equally cheap route); the slowest route of `test_route_is_quick` 5.5-9.6 ms
  under load (was 16-22 ms). **Owner: the speed test's bar 1.5x** (2.0, then 1.8 would fail by chance - the final review measured 2.02x). AI engine LLD §27.5.
- **Kept for later (owner, 2026-11-08: "keep it in note, speed is good in robotics"):** the next step is a compiled
  search (numba, scipy's csgraph, or a few lines of C / Rust) - typically 20-100x quicker than Python's loop, since
  each step then costs nanoseconds instead of the interpreter's ~50-100 ns. Not now: routes are 5.5-9.6 ms at worst
  under load, it is a new dependency, and an equally cheap route picked differently breaks `cq-drive --replay`'s
  decision-for-decision replays - so it must keep today's tie order. Revisit for a bigger map (a whole house at
  10 cm), a faster decision loop, or a slower computer (a Pi on the tank).
- **Merged into main 2026-11-09 (owner: "merge"):** the whole engine suite on the merged result 925 passed, ruff and
  pyright clean - including `test_route_is_quick`, left open in §220 (the slowest route now well under 20 ms).

## 223. The intelligence lives in Logo; the baby game (owner, 2026-11-08 - brainstorming, Spec 10)
(§221 and §222 were on their branches; both merged 2026-11-09.)
- **Principle (owner: "all our intelligence should be done by logo"):** decisions - when to escape, when to follow,
  what to look for next, how a game or a search goes - are **Tank Logo programs** a child or parent can read, change
  and save. The engine gives the **senses and the safe moves as words** (seeing, the map, recognising things,
  distances; one move done well and safely - things a Logo loop cannot do at 20 pictures / s). **Safety stays
  underneath every word** (engine, bridge, Uno): no program can turn it off.
- **FIND, WANDER and EXPLORE become prebuilt Logo programs** (owner: "these should also be logo program, and comes
  as prebuilt program"), built from smaller engine words - to design; today's engine skills stay until the
  programs match them.
- **The baby game (crawling baby; owner):** the tank always faces the baby; the baby comes at it -> it escapes; the
  baby goes away -> it follows. For a bigger child later: **"follow me, friend"** (a separate, simpler game).
  - **Escaping (owner):** the route planner and the room map pick where; the tank **backs away while facing the
    baby when the floor behind is trusted**, otherwise **turns to check** first.
  - **30 cm (owner): never closer to the baby.** **Caught (owner):** within 30 cm, or grabbed -> **all motors stop
    and a beep.** These are safety, under the program, not in it.
  - **Configurable (owner)**, and **built in Logo (owner: yes)** - the settings are a game procedure's inputs, the
    game a ready-made program; the person rule gets a deliberate exception only for the game words (never FIND /
    GO towards a person) - to design.
  - **Still guesses, not decided:** escape at ~70 cm, follow stops ~1 m, escape 30-60 cm, inside ~50 cm the last
    good sighting + sonar, "trusted" = floor seen free within a few seconds, "grabbed" = Uno stall / lift, the new
    words `FACE`, `ESCAPE`, `FOLLOW` (reserved, level 3), `CAUGHT?`.
  - **Written up:** Spec 10, `docs/superpowers/specs/2026-11-08-10-people-games-design.md` (**approved by the owner
    2026-11-08: "good"**); a
    builder check asked 7 questions. **Owner:** the game's speed cap **25 cm/s with a gentle 10 cm/s² ramp** (the
    tank's top is ~33.5 cm/s and its slowest smooth ~18 cm/s, so spec 4's "≤ 20 %" (~7 cm/s) cannot move it; a
    crawler is about as fast - escapes start early, being caught is part of the game); **the phase 0 bar**: seen in
    ≥ 8 of 10 pictures at 0.5-2 m, distance ±10 cm inside 1 m / ±20 % beyond, direction within 5°, the sonar sees
    them inside 50 cm. **My calls (spec 10 S8-S12):** game mode covers every move of the program; after a catch a
    fixed 50 cm release for 2 s; grabbed = stall / pushing-not-moving / no motion for a commanded move; cornered =
    stay still facing them; the engine lost mid-game = the bridge holds all motion until STOP.
  - **Phase 0 planned (owner: "yes"):** `docs/superpowers/plans/2026-11-08-plan-p0-person-seeing.md` - a
    measurement command `cq-person-test record | score`, nothing drives (only the camera's two tilts), the owner
    crawling at taped marks 0.3-2 m ahead and 30° right, YOLO26n and YOLO-World scored separately against the bar;
    pictures stay local. Spec 10 S5 corrected: `person_guard` drops other boxes inside a person, not the person box.
  - **P0 tool built (2026-11-08, branch `plan-p0-person`):** `cq-person-test record | score` (`app/person_test.py`,
    scoring in `domain/person_test.py`), 15 tests. Rulings: the front edge read from the calibration
    (`track_front_m` 0.13, the same as `Limits.body_front_m`); `score` applies the engine's own depth-floor tilt
    fix (the camera's real tilt drifts 0.7-4° between power-ons - without it the test would grade the servo, not
    the engine; `--no-depth` to compare); YOLO-World is scored twice - the engine's model (`person`) and a P0-only
    model asked `person` / `crawling person` / `baby` (`config/p0-person-vocabulary.yaml`, exported to the
    git-ignored `ai-engine/models/p0/`; the engine's vocabulary and person rules unchanged); the camera prompt waits
    for Enter before each of the two tilt moves.
  - **P0 code review (Opus, 2026-11-08) - all fixed:** the tilt fix is fresh per mark (it had carried across
    marks and tilts); crawling marks graded on seen and distance only (crawling across moves the person sideways);
    still marks score 10 pictures spread over the 2 s window, after a 3 s countdown; thresholds as planned (YOLO26n
    0.25, YOLO-World 0.15); a box within 4 px of the bottom is cut; a picture not at the calibration's size is
    refused; a mark cut short by Ctrl-C is flagged; Ctrl-C at a prompt ends at once; a servo change under 0.5° is
    jitter, not a camera move. 20 tests.
- **Phase 0 deferred (owner, 2026-11-09: "let's skip p0 and move to the next task, we will do this if it comes
  during play"):** the P0 tool (`cq-person-test`, branch `plan-p0-person`, built and reviewed) waits; the crawling
  test runs when it comes up during play. Spec 10's gate stands: nothing of the game moves near a person before
  phase 0 has passed.

## 224. Spec 10 UX: everything on PLAY, each part linked to its Logo lesson (owner, 2026-11-09)
- **The baby game starts from `/ai`'s PLAY tab - no new tab** (owner: "don't justify a new tab, I think play should
  have everything with links to lessons in logo"; a GAMES tab was mocked and rejected - it would only swap the right
  column, the camera and the face being shared). PLAY's right column: the face, a **JOBS** card (Find / Wander /
  Explore - it does something for you) and a **GAMES** card (the baby game; "follow me, friend" later - it plays
  with someone); **each with "how it works ›" opening its program on `/logo`** (FIND / WANDER / EXPLORE too, once
  they are prebuilt programs, §223).
- **The game card's moments (mocked, owner reviewing):** ready (START; a grown-ups fold with the program's inputs:
  escape distance, follow distance, length, the pause after caught, sounds, play area; the fixed lines shown, never
  settable: child-play 25 cm/s, never within 30 cm); playing (CHILD-PLAY ON, the face and what it is doing, the
  baby's distance and coming / going, time left); caught (banner + beep, waits for 50 cm for 2 s, then the pause);
  holding still (the AI helper stopped - STOP to release, S12); not yet allowed (the phase 0 gate).
- **The phase 0 gate is locked in the software (owner, 2026-11-09: "ok keep it locked"):** START stays locked (🔒 "needs
  the seeing test first") until `cq-person-test` has passed the bar; not only our process. How the pass is
  recorded and checked is the LLD's.

## 225. Spec 10's LLDs drafted (2026-11-09; bridge LLD R34, AI engine LLD §28, Tank Logo LLD §27 — drafts for review)
- **The bridge holds the game's safety** (R34): `FORWARD` / `BACK` / `GO` / turns never reach the engine, so the
  keep-out gates every primitive in `MotionService`, fed by a person stream from the engine (≥ 5 Hz, the whole game);
  `GameMode` Off → Arming (the envelope acked) → Playing ⇄ Caught → Held (S12, released only by STOP).
- **Found in the Uno code:** the envelope's speed cap is a track % (PWM), not cm/s - the % for 25 cm/s is measured;
  its accel cap also slows braking (`RampLite` brakes at twice it) - so it stays 0 and the gentle start is the
  engine's ramp; the envelope is RAM only - re-sent on an Uno HELLO.
- **The game flag is static** (Tank Logo §27.2): the checker marks a program a game if a person word appears
  anywhere in it; game mode is on before the first motion. People stay out of `FIND` / `GO` / memory / the map.
- **The lock:** `cq-person-test score` on a pass writes `config/person-seeing.yaml`; the engine's hello carries
  `people`; the bridge refuses a game run without it (7061), from `/ai` and `/logo` alike.
- Owner questions in R34.7 (the `/ai` budget, `BACK` in a game, measuring the cap, the gentle start from the engine).
- **Builder check (2026-11-09) - fixed in the LLDs:** error numbers 7060-7062 (7057-7059 are LAUNCH's); the keep-out at
  `BodyLink::sendDrive` (the stick and `onTelemetry` sends pass there); a keep-out cut ends a word normally ("kept
  away"); game runs' limit 15 minutes; the bridge clamps its own commands to the game cap; a bridge reboot clears the
  envelope; Plan P0 merges first. Open with the owner: the person not seen (R34.7-5) and R34.7-1..4.
- **Owner decisions (2026-11-09):** the person not seen → **hold, then look** (no forward / turn after 1 s unseen,
  except FACE's look-round when last seen beyond 50 cm); **`BACK` in a game allowed via the map** (the engine's
  trusted-floor answer first; no → it ends without moving, no error - so 7061 "can't back up blind" is dropped and
  the new codes are 7060-7062); **the speed cap measured** on the floor, the gentle start from the engine's ramp
  (a step to ~18 cm/s, then 10 cm/s² to 25); **`/ai` budget 34 KB**.
- **The three LLDs approved (owner, 2026-11-09: "yes").** Plans next: P0 merged first, then the bridge's game mode,
  the engine's person watch and game skills, the Logo words with the lesson and `/ai`'s GAMES card.
- **Plan P0 merged into main 2026-11-09 (owner: "yes")** - the tool and `person_range` under the game; the crawling
  test itself still waits (§223).- **Plan G1 written (2026-11-09):** `docs/superpowers/plans/2026-11-09-plan-g1-game-mode.md` - game mode on the
  bridge first (no engine game skills yet): `GameMode` / `KeepOut` pure, one gate at `BodyLink::sendDrive`, the
  ENVELOPE frame, the checker's game flag from `CAUGHT?` (the one game word needing no engine skill, so the stand
  checks need no person: a stand-in engine, `tools/smoke/fake_person.py`, streams the estimates), 7060 / 7061, a
  game run's 15 minutes, `game_cap_pct` measured on the floor with `tools/smoke/game_cap.py`.

## 226. Plan G1 built - game mode on the bridge (2026-11-09, branch `plan-g1-game-mode`)
- Built natively: `GameMode` / `KeepOut`, one gate at `BodyLink::sendDrive`, the ENVELOPE, `CAUGHT?` and the game
  flag, the engine's `people` / `person` / `game` / `back_ok` messages, `GameController`, the Logo hooks, the cap
  setting, the wiring; `tools/smoke/fake_person.py` and `game_cap.py`. 986 bridge tests, the bridge builds (`/ai`
  31 627 B, `/logo` 30 966 B).
- **Rulings:** the gate a function pointer (no `virtual`: one implementation); `CAUGHT?` level 2 (v1 refuses level
  3); 7063 for a game's 15 minutes; back_ok asked by the gate (the program's flow unchanged); I2 any STOP releases
  Held, a run start while Held is 7052; I5 only the Uno's stall is caught; cameras not gated in Held.
- **Opus final review:** 2 critical (a restarted Uno never re-armed; the arming ack not tied to its envelope) and 7
  important found and fixed with failing tests first (bridge LLD R34.9). Two fixes live only in the composition root
  (a stall / a block in a game) - checked on the stand.
- **Next with the owner:** the stand checks with the stand-in engine, then `game_cap.py` on the floor; then Plan G2
  (the engine's PersonWatch and FACE / ESCAPE / FOLLOW).

## 227. Plan G2 written - the engine's side of the people games (2026-11-09; owner: "yes" to G2 then G3)
- `docs/superpowers/plans/2026-11-09-plan-g2-person-watch.md`: `PersonWatch` (pessimistic, the sonar near and
  ahead, a countdown when last seen close), the person boxes kept before the guard, the room map's free-floor times
  and `TrustedFloor` (5 s), FACE / ESCAPE / FOLLOW as Z7 skills, the skill server's game messages (people, the person
  stream only between game on / off, back_ok, the person words only for the game words), and a passed seeing test
  writing `config/person-seeing.yaml` (a worse result removes it - locked again).
- Found while planning: the engine already backs up (`curves.py`'s backing, used by Recovery), so ESCAPE needs no
  new kind of command; the room map knew *that* floor was seen, not *when* - a per-cell time is added.
- Plan G3 (the Logo words, the lesson, the GAMES card) follows; the real game needs P0 (the owner's lock).

## 228. Plan G2 built - the engine's side of the people games (2026-11-10, branch `plan-g2-person-watch`)
- Built natively, task by task (AI engine LLD §28.9): `PersonWatch` fed from each used picture's person boxes,
  the room map's free-floor times and `TrustedFloor`, FACE / ESCAPE / FOLLOW, the skill server's game messages and
  a passed seeing test writing `config/person-seeing.yaml`. The engine suite: 960 → 1005 tests.
- Found while building: the gate drops every picture taken spinning faster than 45°/s, so a turning tank sees no
  one - the game skills remember the person as a floor point, turn by the odometry, and count "lost" only while
  standing; a simulated person at 60° was outside the camera's ±41° until the camera was panned their way.
- Calls made (ledger): the pass is keyed to the YOLO-World weights and the calibration date (a taught word keeps
  it); the stream sends at 10 Hz and streams "unseen" before anyone is seen; FOLLOW stops within setxy's 15 cm of
  its goal (the goal is never inside the follow distance); ESCAPE's away leg aims 15 cm past `cm`.
- Next with the owner: G1's stand checks and P0, then `cq-drive serve` from this branch with an adult and
  `REPEAT 30 [ IF CAUGHT? [ WAIT 3 ] FACE "person WAIT 1 ]` (the floor, STOP in hand); then Plan G3.

## 229. Turning pictures count for the person; ESCAPE turns 90° (owner, 2026-11-10: "yes")
- Plan G2's final review found two clashes with the bridge's game rules (R34): pictures taken spinning were not
  used, so during any turn the person's estimate aged past the bridge's 300 ms deadman (FACE's turns stutter, over
  1 s the game holds, 7052); and ESCAPE's 180° turn put the person behind the camera, where the bridge's "hold, then
  look" blocks the drive away.
- Decided: (1) the person check also uses pictures skipped only for turning (the gyro's heading places them, as
  FIND's glimpses) - no bridge change; (2) ESCAPE turns about 90° to a side with a route, keeps the camera on the
  person and drives sideways away, then turns back - the person stays in view, R34 unchanged (no exemption
  loosening a safety rule). AI engine LLD §28.9.
- As built: ESCAPE picks its side with the sonar after the 90° turn (the camera, kept on the person, never sees
  beside the tank, and the near 30 cm is its blind zone); a shut side → the other side, both shut → facing the
  person again, `no_way`; the camera may pan to ±90° on the sideways leg. A sidestep leaves the crawler's path but
  gains only ~10 cm of distance - to judge on the floor whether ESCAPE should turn a little more than 90°.

## 230. Plan G3 written - the game words, lesson 6 and the GAMES card (2026-11-10; owner: "yes")
- `docs/superpowers/plans/2026-11-10-plan-g3-game-words.md`: the `person` input type and `FACE` / `ESCAPE` /
  `FOLLOW` (level 2, 7062), the bridge's `skill_start` for them and `"game":true` on person questions, lesson 6
  "Chase with the baby", the AI feed's `people` and person distance for the page, and the GAMES card on PLAY.
- Calls made while planning: the card's distance and lock come from the engine's AI feed (the page already reads
  it) - the bridge's game event keeps only the state and the caught count; START runs lesson 6's text with the
  grown-ups' numbers through the page's existing one-line run path; FOLLOW's follow distance stays the engine's
  default (no Logo input). Built after G1 and G2 are merged (it uses both).

## 231. Plan G3 built - the game words, lesson 6 and the GAMES card (2026-11-10, branch `plan-g3-game-words`)
- Built natively on a branch that merged G1 and G2 first (not main - the owner asked to build before the tank
  checks): the `person` input and `FACE` / `ESCAPE` / `FOLLOW` (Tank Logo LLD §27.8), the bridge's `skill_start` for
  them and `"game":true` on person questions (bridge LLD R34.10), lesson 6, the AI feed's `people` / `person` (AI
  engine LLD §28.10) and the GAMES card on PLAY.
- **Calls for the owner to check:** a game word that ends `lost` or `no_way` ends only the word (the program decides;
  lesson 6 waits and looks again) - otherwise a baby crawling out of view would end the game; lesson 6 counts its
  minutes with `TIMER` (a turn's length varies); START runs lesson 6 with the grown-ups' numbers clamped.
- **The tank's source archive** (the `source` partition, bridge LLD R2.3) no longer fit with Spec 10's three plans
  (1 968 364 B of 1 966 016 B): uv's lock files (~295 KB, regenerated by `uv sync`) stay in git but leave the tank's
  copy (`**/uv.lock export-ignore`) - 1 872 295 B. Merging G1 and G2 into main alone would have hit the same wall.
  **Owner, 2026-11-10: "1" - keep the lock files out of the tank's copy** (not a harder compression, not a bigger
  partition). The `.gitattributes` line goes to main with the first of G1 / G2 / G3 merged.
- Tests: bridge native 1006, web 142 (+ the GAMES card browser check), logo generator 35, engine 1019.

## 232. Tank check: a page's own STOP released a held game - fixed (2026-11-10)
- G1's floor checks with the stand-in engine (`fake_person.py`, the stand cap 60 %): 7061 without the seeing pass,
  7060 without the cap, a 1 m game run, kept away as the person closed in, caught at ~28 cm (the program waited on
  `CAUGHT?`) and released 2 s after the person was back beyond 50 cm, held 1.0 s after the engine went silent (7052).
- **Found:** while held, the owner's first stick push did nothing, the second drove. The drive page sends its own
  `{"t":"stop"}` when a thumb leaves the stick, and G1 released Held on any STOP (a ruling the G3 review let stand).
  Spec 10 S12 says only a person pressing STOP: a STOP button now sends `"press":true` and only that releases Held
  (bridge LLD R34.10). **Re-tested on the tank (a5a866f): passed** - held 1.0 s after the silence; the stick pushed
  and released again and again for 29 s with zero track power; the STOP button released it (game off); the next push
  drove.
- **Noted for G1 (not safety):** a game's `FORWARD 10` stops at ~8 cm (the speed clamp under the motion service's
  learned stop); the caught count carries over from one game to the next.

## 233. The game's speed cap measured on the floor: 45 % (owner, 2026-11-10: "yes save 45")
- `tools/smoke/game_cap.py` on the floor, straight drive_rate steps, speed from the encoders (counts_per_m 7517):
  30 % 20.2, 35 % 22.3, 40 % 23.0, 45 % 24.4 (again 25.2, mean 24.8), 50 % 25.6 (again 25.1, mean 25.35), 55 %
  28.1, 60 % 29.1 cm/s. Picked: the largest % whose mean speed is at most 25 cm/s (owner's target, §223) - **45 %**,
  saved as `game_cap_pct` after the tank's button.
- Why not 40 % (owner asked): the cap is the backstop under the engine's own 25 cm/s (`v_cap_cms`); below it the
  Uno would clip the engine's slow commands and its rate loop would run saturated (bridge LLD R34.2).
- **Re-measure once with a full battery** (PWM speed rises with the voltage); over 25 cm/s then → 40 %.
- The first run was wrong and never saved: speeds zig-zagged (60 % 16.9, 65 % 31.2, 70 % 18.7) - the tool's STOP
  between steps held every other step's start. Fixed: it eases off with drive_rate 0, covers 30-60 % (25 cm/s lies
  below 50 %), repeats the two steps either side of the target and refuses a table whose speed falls with more power
  or whose repeats disagree by more than 2 cm/s (tests in `tools/smoke/tests/test_game_tools.py`).

## 234. The seeing test made simple: one crawl, the sonar as the ruler (owner, 2026-11-10: "B")
- The owner found P0's 40 taped marks too complicated. Decided: **one continuous crawl straight ahead** - from
  about 2 m to the tank and back, the camera at the driving tilt (-15 deg), the laptop speaking the steps - with the
  **sonar as the ruler** (no tape). `cq-person-test walk DIR` records it; `cq-person-test walk-score DIR` scores it.
- Scoring: each picture with the sonar's reading at that moment; the pictures in bands by the sonar's distance -
  0.3 (0.25-0.40), 0.5 (0.40-0.60), 1.0 (0.85-1.15), 1.5 (1.30-1.70), 2.0 (1.80-2.20) m; P0's bar in each band:
  at least 5 pictures, the person seen in 8 of 10 (a box cut by the picture's bottom counts as seen, close), and
  from 0.5 m the camera's distance within 10 cm of the sonar's up to 1 m, 20 % beyond, in 8 of 10 seen. Every band
  passes → the seeing pass (`config/person-seeing.yaml`, AI engine LLD §28.6); anything less removes it.
- **Not tested by this (owner accepted):** a person off to the side (the sonar sees only +-12 deg ahead), the level
  camera, still versus crawling separately. The 40-mark test (`record` / `score`) stays for later.


## 235. The first crawl: the camera misses the arms up close - the sonar with a hand allowance (owner, 2026-11-11: "yes")
- **The crawl (`recordings/walk-20261111-3`, git-ignored):** 4 of 5 bands passed; 0.5 m failed on distance (45 of
  147 within 10 cm). Seen in every band (147-326 pictures each, 92-100 % seen). The owner stopped about 36 cm from
  the tank by the sonar.
- **Why, from the pictures (derived: the camera's distance per picture against the sonar's latest reading before
  it, YOLO-World, depth tilt fix on):**
  1. The sonar's beam passes between a crawling person's arms and hits the body; the hands are nearer. Where the
     camera's box held the hands, sonar minus camera was 0.17 m median (p80 0.20, p95 0.22) at 0.35-0.6 m, 0.10-0.12
     m median further out.
  2. Close and still, the detector often boxes only the body and knees, missing the arms: at 0.35-0.40 m by the
     sonar the camera read **farther** than the sonar in 32 of 49 pictures (about 0.6 m with the hands at ~0.3 m) -
     the unsafe direction. One-sided re-scoring (farther fails, nearer up to 15 / 20 / 25 cm passes) leaves the
     camera alone at 8-35 % at 0.35-0.40 m and 47-79 % at 0.5 m: crawling again would not pass.
  3. "The nearer of camera and sonar" alone is not enough: the sonar sees the body, ~20 cm behind the hands.
- **Decided (owner, "yes"):**
  - **A. The tank uses the sonar minus a 20 cm hand allowance up close** (bridge LLD R34.11): in a game, while the
    person is seen within 12 deg of straight ahead (the sonar's beam), their distance is the nearer of the camera's
    and the sonar's minus 20 cm (never below 0). Caught therefore fires at a sonar reading of 50 cm or less with the
    person ahead; the keep-out and the release use the same number. On the bridge, so it holds when the laptop
    stalls. A wall in front can also count as caught - a stop and a beep, the safe side. **Known limit:** a person
    very close but outside the beam is the camera's alone (turns keep 35 cm); checked on the floor.
  - **B. The seeing test scores the camera where the game relies on it** (AI engine LLD §28.11): seen in 8 of 10 in
    every band (unchanged); distance from 1 m out only, one-sided and bounded - never more than the old tolerance
    farther (10 cm to 1 m, 20 % beyond), never more than 25 cm nearer (the hands ahead of the body); 0.3 and 0.5 m
    are seeing only, the sonar rule taking over the distance there. Looser up close by the owner's decision.
  - **C. Then one more crawl, and a stand check** that a sonar reading under 50 cm with the person ahead catches.
- **Built and stand-checked 2026-11-11** (bridge `cd53103`, engine `38a7d4b`; flashed over WiFi, app + source):
  - The first crawl re-scored under B: all 5 bands pass (1.0 m 182/187, 1.5 m 157/161, 2.0 m 315/326 within the
    one-sided bounds; 0.3 / 0.5 m seen 197/214, 147/151) - the seeing pass written.
  - Stand check (tank on its stand, nothing drives; a game run asking `SEE? "person` once a second, the laptop
    speaking the cues; game events read from the bridge): the owner at ~80 cm, no box - playing, no catch (two
    runs); a box put ~40 cm in front of the sonar - **caught** (the camera still saw the owner at ~80 cm), **the beep
    heard** (owner); box away - released ~12 s after the cue (beyond 50 cm for 2 s, the reach to take it counted).
  - Still to do: one more crawl in to ~10 cm to confirm the pass on a fresh recording; the caught count still carries
    over between games (G1 follow-up).
  - Flash note: the OTA password is read with `grep '^#define CQ_OTA_PASSWORD'` - a plain grep also caught the
    comment above it and the upload hung on "Authentication Failed".
- **The confirming crawl (`walk-20261111-4`) failed 1.5 and 2.0 m on seeing** (61/92, 147/254; distance fine where
  seen): going back the owner turned round - from behind on all fours YOLO-World saw them 6 of 37 at 1.5 m (coming
  in, facing: 55 of 55); and at the start, facing the tank at ~2 m with bright light from the doorway behind, 143
  of 247. Decided (owner, "yes"): the spoken step now says crawl backwards still facing the tank; the light set as
  the first crawl; one more crawl. If 2 m still misses in that light, options come back to the owner - the test is
  not loosened. Unseen is safe in a game (forward and turns held after 1 s); far seeing against a bright background
  is a known limit.
- **The crawl after that (`walk-20261111-5`, 2026-11-11) passed every band** - the seeing pass written: seen 0.3 m
  180/182, 0.5 m 200/202, 1.0 m 196/196 (distance 196/196), 1.5 m 62/62 (54/62), 2.0 m 262/302 (238/262). 2 m is
  the weakest (87 % seen against the 80 % bar).

## 236. FACE on the floor did not turn - an edge sighting, the camera re-centred, three causes behind 7052 (owner, 2026-11-11: "yes")
- **What happened (floor and stand, 2026-11-11):** `REPEAT 30 [ IF CAUGHT? [ WAIT 3 ] FACE "person WAIT 1 ]` never
  turned the tank. The first runs were spoiled by our setup: a stopped helper's Python child stayed connected (two
  skill servers), and `--record` slowed the helper so the person messages arrived over 300 ms old (held at once).
  The tank takes 4 WebSocket clients: the helper uses 2. With one helper and a scratch log of its link (every
  skill_start / end / reply, the person message once a second) a stand run showed:
  1. The owner was ~70 deg to the side. The first picture caught them at the picture's side edge, so the box read
     31 deg; FACE pans within 35 deg, so it panned the camera and ended `done` - the tank never turned. With the
     camera panned the whole person was in view: 69 deg.
  2. The next FACE began by re-centring the camera (`cq-drive serve` sends pan 0 at every word's start), lost the
     person and ended `lost`.
  3. The person messages reached the tank 180-310 ms old against the bridge's 300 ms freshness: some were dropped,
     the drive held, the lease's deadman ended the word, the run ended 7052.
  4. 7052 "The AI helper stopped answering" was shown for three different things (held at a run's start, the
     engine's refusal "stale", the deadman) and sent us the wrong way twice.
- **Checked, not a bug:** the pan's sign. `cam_set` pan -30 points the camera to the tank's left (owner, by eye);
  telemetry reads servo 120 (= 30 deg left through `from_servo`); the camera model turns the same way.
- **Decided (owner, "yes"):**
  1. **FACE never trusts a box touching the picture's side edge** (AI engine LLD §28.12): such a person is at least
     that far round. FACE turns the tank toward them (from 35 cm, as before) and looks again; it ends `done` only on
     a sighting not at the side edge (at most 3 looks, then done as it is).
  2. **Game words keep the camera where it points** at a word's start (pan unchanged, tilt to the driving tilt); the
     other words still start from straight ahead.
  3. **7052 split** (Tank Logo LLD §27.9): 7064 "The AI helper couldn't do that just then." (the engine's
     skill_failed `stale`), 7065 "The game is holding still - press STOP first." (a run started while held), 7066
     "The game stopped: no news of where the person is. Press STOP to go on." (held during a run). 7052 stays for
     the deadman and the helper's link closing.
  4. **The 300 ms freshness:** measure first where the age goes (the picture's capture to arrival, detection, depth,
     the send); the numbers go to the owner, who decides between a quicker helper and a longer limit (a longer limit
     needs a longer stopping distance - bridge R34's reaction time).
- **Built 2026-11-11** (`896a741` the codes, `db5c9be` FACE / the camera; flashed). **Floor run with the owner ~70
  deg to the side:** never in a single picture (the camera sees +-41 deg), so every FACE ended `lost` and nothing
  moved - the run did not test the edge fix (our instruction: ~45-50 deg puts them at the picture's edge).
- **The age measured** (scratch log of `cq-drive serve`, ~30 s of pictures, median / 90th percentile, ms; bridge
  clock from the capture): arrived at the laptop 92 / ~115, the person estimate 133 / ~155, **sent 182 / ~210**
  against the bridge's 300. About 50 ms is the stream's fixed 10 Hz beat (a fresh estimate waits up to 100 ms).

## 237. The person sent as soon as it is known; FACE looks toward where they were last seen (owner, 2026-11-11: "yes do all")
- **The stream sends each new estimate at once** (AI engine LLD §28.13): `PersonStream` checks every
  `PERSON_POLL_S` (20 ms) and sends when `PersonWatch.last_us` changed, and at least every `PERSON_EVERY_S` (100 ms)
  otherwise (unseen, the countdown). Saves ~50 ms on average, no safety traded: **the bridge's 300 ms stays.**
- **FACE looks before it gives up:** nobody in view yet, but the estimate remembers a bearing beyond 30 deg (the
  person was seen there): the camera pans that way (up to `FACE_LOOK_PAN_DEG` 60, the camera then covers ~100 deg),
  and FACE waits `FACE_LOOK_S` (1.5 s) for a sighting before `lost`. Once; never a blind turn of the tank.
- Then the floor re-run with the owner ~45-50 deg to the side (partly in view).

## 238. A tank restart left the person stuck at 0 cm (bug, 2026-11-11)
- **Seen:** the FACE floor re-run straight after the owner restarted the tank, with the helper (`cq-drive serve`)
  left running. Every `person` message read `d_cm` 0 while the bearing moved normally (-32 to -39 deg, the owner
  to the right): the first FACE ended `caught` at once, and the rest ended `done` without a turn (FACE turns only
  from 35 cm). The program's 120 s ran past the runner's 100 s timer.
- **Cause:** the bridge's capture clock starts from zero at power-on. `PersonWatch` kept its 0.3 s window of
  readings across the restart, and a window that drops only entries older than the newest one never dropped the
  old clock's: the nearest reading from before the restart (the owner handling the tank) stayed the minimum. The
  pose filter, the object tracker and the sightings already start afresh on a clock going back; the person watch
  was missed.
- **Fixed** (AI engine LLD §28.1): a picture more than `RESTART_US` (1 s) older than the last means a restart:
  `PersonWatch` forgets its window, its coming / going list and its last sighting. The same 1 s rule as the
  recorder's. Test `test_a_tank_restart_starts_the_watch_afresh`. Safety unchanged (a stuck 0 was the safe side:
  caught, nothing moved).
- The FACE re-run at 45-50 deg is still to do; the runner's timer goes to 160 s.

## 239. FACE turned on the floor; a person seen without a distance counts as seen (owner, 2026-11-11: "A")
- **Floor runs after §238** (helper log with each picture's camera and the tank's heading; the owner seated
  cross-legged ~1 m away, ~34 deg right, the whole time): **FACE turned the tank ~40 deg right toward the owner**
  at the start (the box at the picture's right edge, §236's edge rule; the owner saw it turn). Afterwards the
  owner read ~11 deg left of ahead, which is right (a slight overshoot). The earlier "person on the left"
  (§238's run) was the same turn: the log samples drives once a second and missed it.
- **Found:** with the camera straight on a seated adult ~1 m away, the detector's box often covers only the upper
  body (the crossed legs left out): its bottom is at or above the horizon ("sky") and gave no distance, so the
  person counted as not seen. The game ended held, 7066, at round 25; one FACE ended `lost`.
- **Decided (owner, "A"):** a sky person box counts as **seen** (AI engine LLD §28.2):
  - its bearing from the box's bottom centre through the camera (the ray's direction in the tank's frame);
  - its distance the **last measured** one (a ranged box) when at most `SKY_HOLD_US` (1 s) old, else
    `CUT_M` (35 cm, "close", as a box cut by the picture's bottom) - then minus 2 sigma as every reading, so
    an old or missing distance reads caught;
  - one more candidate: the nearest of cut / ranged / sky wins (S2, unsure = nearer); `sure` 0.6.
  - "Last measured" includes the same picture: the detector often gives one person two boxes (an upper-body
    sky box and a full one), so a sky box beside a measured one takes its distance. Not covered: a different,
    nearer person seen only from the waist up beside one measured farther (rare; the nearer one's own distance
    comes back as soon as a box reaches the floor).
  - The cost (our call, the safe side): a false person box high in the picture, with no person measured in the
    last second, now reads close and stops the game where it was ignored.
- **The test's posture:** the floor tests also go on with the owner kneeling or crawling (Spec 10's floor check:
  an adult crawling), whose hands on the floor give the box's bottom.
- Spoken cues now in the voice Samantha (owner).
- **Floor run after §239 (passed, 2026-11-11):** the owner ~0.6-0.7 m away, ~33 deg right. FACE turned the tank
  once, ~32 deg right, at the start; all 30 FACE words ended `done`, none `lost`, the game never held; every
  `person` message seen (34 of 34 sampled), reported 38-46 cm (the measured distance less 2 sigma), the bearing
  settling at 2-3 deg - facing the owner. Sent age ~140-160 ms against the bridge's 300.

## 240. "Kept away" ends a skill word normally (bug, owner 2026-11-11: "yes", then "simplify it")
- **Seen:** the FACE following round ended 7052 "The AI helper stopped answering" twice, each time as FACE started a
  turn. With every reply from the bridge logged: the person ~50 deg left at 36 cm (reported), FACE turning; the
  bridge held the turn (R34: no turn at 35 cm or nearer - the estimate sat on the line), the hold passed
  `kHoldEndMs` (300 ms) and the keep-out ended the move "kept away"; the helper's next `skill_drive` was refused
  `NOT_OWNER` ("Another source has control") and the lease ran out: `skill_end` `deadman`, the run 7052.
- **Cause (bridge):** "kept away" cancelled the motion primitive but never ended the **skill word** (the lease and
  the runner). Caught already does both (`LogoController::onCaught`); kept away was missed.
- **Fixed** (bridge LLD R34): `LogoController::onKeptAway` ends a running skill word normally - the lease
  `skill_end` "ended", the runner's word done, the program goes on - then the motion is cancelled as before.
  Safety unchanged (the tracks were held either way).
- **Not done (owner: "simplify"):** a second, wider turn limit in FACE (40 cm) to stay off the bridge's 35 cm. The
  bridge is the only judge of when a turn is too near; on the line FACE's word ends "kept away", not an error.
- **Unexplained, to watch:** the earlier 7052 of the same kind came at ~43 cm reported; the bridge's game events
  (held / released) are logged in full from now on.
- **FACE following round on `9cd78d6` (passed, 2026-11-11):** the owner from the tank's right round to its left.
  FACE turned ~23 deg right at the start; one turn held at the 35 cm line ended "kept away" (`skill_end` ended),
  **no 7052**; caught at 30 cm (raw ~47 cm less the margin) with the beep (owner heard it), held still for the
  minute the owner stayed near, playing again after they stepped back past 50 cm for 2 s; then two turns left
  following them. All 30 rounds ran: 27 done, 2 lost (briefly out of view), 1 kept away.

## 241. ESCAPE turns in steps, looking after each (owner 2026-11-12: "a")
- **Floor run (2026-11-12, `9cd78d6`, `REPEAT 6 [ IF CAUGHT? [ WAIT 3 ] ESCAPE "person 40 WAIT 4 ]`):**
  - Owner at ~1.1 m (measured): 0.64-0.67 m reported, under `ESCAPE_NEAR_M` 0.70 with the floor behind not
    trusted, so all six words ended `no_way`, never moved. As designed (S11); the owner sat at ~1.9 m instead.
  - From ~1.9 m (1.00 m reported) the sidestep began: a spin left at 65 deg/s with the camera panning in 20 deg
    steps. The helper saw nobody for ~1 s (the spin blurs the pictures; they are dropped above `GATE_DPS`), and
    the bridge's rule "unseen 1 s: no turn" (R34) cut the turn at ~72 deg, "kept away" (word done, §240).
  - The tank then stood side-on to the owner; the next five ESCAPEs ended `no_way` "not in view" (ESCAPE starts
    only with the person ahead; the test program had no FACE, lesson 6 has one each round).
  - Caught at 14:21:31 when the owner came near (raw ~47 cm): stop + beep, as designed. No 7052, no held.
- **The problem:** a 90 deg spin at 65 deg/s outlasts the bridge's 1 s unseen limit, so almost every sidestep
  would be cut half-way.
- **Options:** A, turn in steps of 30 deg, each followed by a new sighting (chosen); B, a slower spin (unsure the
  camera keeps up); C, the helper counts the person as seen through its own spin (refused: it weakens the
  bridge's unseen rule, never trade safety).
- **Decided (owner: "a"):** ESCAPE's turns (away and back) go in steps of at most `TURN_STEP_DEG` 30 deg. After
  each step the tank stands still until a sighting newer than the step's end; none within `STEP_LOOK_S` 1.5 s:
  the word ends `lost` "the person is not in view" (it cannot turn back unseen either; the program goes on). The
  bridge's rule is unchanged. AI engine LLD §28.14.
- **Floor run after the steps (2026-11-12, `1a8dbff`, `REPEAT 6 [ IF CAUGHT? [ WAIT 3 ] FACE "person ESCAPE
  "person 40 WAIT 4 ]`):** round 4's sidestep turned ~82 deg left in steps, looking after each, never cut; drove
  ~20-25 cm sideways with the camera at its full pan; then nobody was seen for ~1.5 s, the turn back began on
  that old sighting and the bridge cut it ("kept away"). Rounds 2-3: 0.70 m reported, `no_way` (near); round 1 and
  5-6: not in view (5-6: the owner ~98 deg aside, beyond FACE's 60 deg look). No 7052, no held, no caught.
- **Decided (owner: "yes"):** turn only from a fresh sighting. Before every step (the first too), a sighting
  older than `STEP_FRESH_S` 0.5 s: the tank stands still and looks (the same `STEP_LOOK_S` 1.5 s, else `lost`).
  AI engine LLD §28.14.
- **Floor runs after the fresh-sighting rule (2026-11-12, `65f49c9`, the owner sitting still ~1.2-1.3 m ahead):**
  - Run 1: rounds 1-2 FACE `lost` - the camera began the game ~50 deg aside (where the last run left it) and FACE
    looks only toward a recent sighting, never straight ahead (to fix: below). Rounds 3-6 ended `no_way` "no way
    to either side" at once: the route planner found no route to either side spot; cause unknown (no probe yet).
  - Run 2, with a scratch probe logging each side's route: **two full sidesteps, both `done`**. Round 2 turned
    left in steps to ~84 deg, the sonar read ~81 cm along the leg (something there): turned through facing the
    owner to the right, drove ~40 cm, turned back to face them. Round 3 went left, ~40 cm, faced them again (the
    right side's spot lethal on the map). No cut turn, no 7052, no held, no caught. Rounds 1, 4-6: 0.60-0.72 m
    reported (raw ~1.0-1.2 m), `no_way` near - as designed.
- **Still open:** run 1's "no way to either side" (the probe stays in the logger); FACE with no recent sighting
  should look straight ahead.

## 242. FACE with nobody in view looks straight ahead (owner 2026-11-12: "fix 1 then follow")
- **Seen (§241, run 1):** the camera began the game ~50 deg aside, where the last run left it (game words keep the
  camera, §236). FACE looks only toward where the estimate last saw someone aside (§237); with no such sighting it
  just waited 1 s and ended `lost`, the owner straight ahead and never looked at.
- **Decided:** nobody in view and no aside sighting to look toward: FACE turns the camera straight ahead (pan 0)
  once and waits the same `FACE_LOOK_S` 1.5 s for a sighting, else `lost`. The tank never turns blind (§237
  unchanged). AI engine LLD §28.15.

## 243. A game held at once: a time from the future (bug, 2026-11-12)
- **Seen:** the first FOLLOW run ended 7066 "no news of where the person is" 19 ms after it began: the game went
  `arming` -> `held`, never `playing`, before the helper could send one `person` (it starts on the game message).
- **Cause (bridge):** the link loop takes `now = millis()` once at its top. The Uno's answer to the game's
  ENVELOPE is handled inside the loop with its own `millis()` (`setGameDone`), so the arming time `m_ack_ms` can be
  1 ms after the loop's `now`. `GameMode::step(now)` then computed `now - lastHeard()` on unsigned numbers: -1 ms
  reads as ~49 days, more than `kHeldMs`, so the game was held. A race: it bites only when the millisecond turns
  over between the loop's top and the answer, which is why earlier games armed fine.
- **Fixed (bridge LLD R34.12):** one rule in `GameMode`: a time after `now` counts as 0 ms ago (`ago()`), for the
  held, stale and arming checks. Safety unchanged: the skew is at most a loop (10 ms), and every limit is still
  timed from the newest news.

## 244. FOLLOW's distance 50 cm (owner 2026-11-12: "make the follow distance about 40cm", then "a")
- **Seen:** the FOLLOW run on `2c32075` armed and played cleanly (§243 fixed), but the tank never moved: the owner
  sat ~1.1 m away by the camera, 0.67 m by the pessimistic reading, inside the default follow distance of 1 m;
  each FOLLOW waited its 10 s facing them, `done`.
- **Asked:** about 40 cm. Spec 10's S4 keeps FOLLOW at 50 cm or more (`FOLLOW_MIN_M`), and 40 cm is 10 cm from
  caught (30 cm). The distances are the pessimistic reading: 50 cm is ~80-90 cm by the camera.
- **Decided (owner: "a"):** the default follow distance `FOLLOW_STOP_CM` 100 -> 50, the nearest S4 allows. S4,
  caught and the keep-out unchanged. AI engine LLD §28.16.
- **FOLLOW floor run on `0828791` / `2c32075` (passed, 2026-11-12):** the owner from ~2 m backing away in steps.
  The game armed and played at once (§243 fixed). FOLLOW drove ~1.26 m in all (odometry), at 17 cm/s, turning
  to keep the owner ahead (FACE turned ~30 deg once), stopping each time ~0.57-0.6 m reported (~1.0 m by the
  camera). Caught at 16:04:34 with the tank standing still: the owner came to ~0.54 m (0.34 reported, sonar
  69 cm), stop + beep; played again after ~6 s once they moved back. The last FOLLOW ended 5 s early, "kept away"
  (word done, §240) as it began a turn with the owner ~0.7 m reported, 44 deg left - cause not found in the
  helper's log (the bridge's gate reason is not logged). No 7052, no held.

## 245. Lesson 6 from the GAMES card, first floor run (2026-11-12, `0828791` / `2c32075`)
- **Start 1 (16:51:45):** held 7066 after 1.2 s. The `person` messages left the helper 450-580 ms after their
  picture (p90) against the bridge's 300 ms, for the first ~10 s after `/ai` opened (its AI feed connecting);
  then back to ~180-200 ms. Picture arrival was normal (~105 ms): the helper itself was slow (estimate ~200-325
  ms, sending later still). To find: what the feed does on connect.
- **Start 2 (16:52:04, ~31 s, ended by the owner's STOP, 7040):** `HOWFAR` read 61-77 cm (the owner ~1.0-1.2 m by
  the camera). Below 70: `ESCAPE` every round, all seven `no_way` "near and the floor behind not trusted" - as
  foreseen: lesson 6 asks ESCAPE only nearer than 70 cm, and ESCAPE sidesteps only from 70 cm (S11). Between:
  `FACE`. Caught twice: FACE turned ~28 deg right onto the owner at ~0.5 m (0.30 reported), and once with the
  owner unseen close (0 reported). Each time stop + beep, played on. Never followed (never beyond 100).
- **So:** lesson 6's numbers must fit ESCAPE's 70 cm rule and the pessimistic reading - to decide (owner).

## 246. A tighter game: one margin rule, and an echo that is not the person (owner 2026-11-13)

The owner found the game kept about a metre of space ("a meter of space is bit too much, let the space be tight") and
chose to experiment with the numbers while Claude watches the camera pictures, FOLLOW first, ESCAPE after.

**Why a metre.** The engine's pessimistic distance took 2σ off: σ 10 cm up to 1 m but 20 % beyond, so the reading
jumped at 1 m (1.0 m read 0.80, 1.05 m read 0.63). Everything the games decide (caught 30, FOLLOW's stop 50, ESCAPE's
sidestep 70, the lesson's 100) sat on that number. **Change:** σ 10 % beyond 1 m (`SIGMA_FAR` 0.20 → 0.10): one rule,
no jump; at or under 1 m nothing changes, so caught, release and FOLLOW's minimum land where they did. Test
`test_farther_never_reads_nearer`; `test_beyond_one_metre_the_margin_grows` now 1.5 m → 1.2 (was 0.9).

**The first FOLLOW-game run** (`REPEAT 60 [ IFELSE CAUGHT? [ WAIT 3 ] [ IFELSE HOWFAR "person > 70 [ FOLLOW "person 2 ]
[ FACE "person ] ] ]`): after one FOLLOW the tank faced a table leg ~35 cm ahead while the person was 1.24 m away, 11°
off. The sonar rule (§235, R34.11) took any echo in the beam as the person: 0.16 m, caught. The table then hid the
person, unseen-and-close kept the distance near, and caught never released (74 s, "the tank is stuck").

**Owner (2026-11-13, "yes"):** an echo **more than 50 cm nearer than the camera's distance** is something in between,
not the person: the engine (`SONAR_AGREE_M` 0.50, against the camera's raw distance) and the bridge
(`KeepOut::kSonarAgreeCm` 50, against the engine's distance) both leave the camera's number. A crawler's reaching
arms stay ≤ ~20 cm nearer, so they still count; the obstacle brake still stops the tank at the table. Tests
`test_an_echo_far_nearer_than_the_camera_is_not_the_person` (engine and bridge).

## 247. FOLLOW was stop-and-go (owner 2026-11-13: "the movement is jerky i.e stop and go why", then "yes fix it")

The second FOLLOW-game run (`4b40ddb`): each `FOLLOW "person 2` stood ~1.3 s and drove 0.3-1 s; some never moved
with the person ~1.7 m away. **Cause:** every route (`RoamSkill`) starts by standing 1 s with the camera ahead
(`START_STAND_S`, for WANDER / FIND: still pictures for the map), and FOLLOW makes a new route each time the
person's spot moves 15 cm (`REPLAN_M`), so a crawler moving away meant a 1 s stand every half second; plus the program
stopped at the end of every 2 s word.

**Fix:** `RoamSkill(stand_s=…)`, FOLLOW's routes `stand_s=0` (the map is already running, the camera stays on the
person); a route swap no longer stands. Test `test_follow_keeps_driving_after_a_crawler_moving_away` (a person moving
away at 12 cm/s: moving within 0.3 s, never standing while more than 0.9 m away). The floor program uses one long
`FOLLOW "person 10` (FOLLOW stops by itself at its distance). Speed cap and every safety rule unchanged.

## 248. A tight game: caught at 10, two levels while caught, a not-found release (owner 2026-11-13)

The third FOLLOW run (`38997cc`): FOLLOW glides now, but a real catch (the owner's feet 43 cm in front) never
ended - the owner walked out of the camera's view while the program only ran `WAIT 3`, and unseen-and-close kept the
distance at the caught level; after 85 s the person messages ran 300-500 ms late and the bridge held (7066, still to
find). Owner: "caught be 10cm ... at 50cm the tank can easily be cornered"; "let face keep turning while caught and
there should be two levels: at some distance it should be able to turn and at absolute distance i.e 10cm it should
stop track, but camera should be still able to turn; if in sweep can't see the person then caught should be released
and should turn i.e normal face find should start"; then "yes" to the safeguard below.

**The margin was counted twice.** The rules were real-room distances applied to the pessimistic distance (−20 cm
near). Now the numbers are the worst case and the typical room distance is ~20 cm more:

| Rule | Was | Now (pessimistic cm) | Typical real |
|---|---|---|---|
| caught (absolute level) | 30 | 10 | ~30 |
| a turn on the spot (turn level) | 35 | 15 | ~35 |
| release when seen beyond, 2 s | 50 | 30 | ~50 |
| FOLLOW never inside / default | 50 / 50 | 30 / 30 | ~50 |
| ESCAPE sidesteps from | 70 | 50 | ~70 |

**While caught:** the tracks hold except a turn on the spot with the person seen, fresh (≤ 300 ms) and beyond 15
cm (FACE keeps them in view). **Not-found release:** out of view for 3 s (`kSweepMs`, FACE's camera sweep left /
ahead / right takes 1.8 s) **and** last seen beyond 10 cm **and** the sonar ahead clear (no echo inside 30 cm) **and**
the catch was not a touch → Playing. **Safeguard (owner "yes"):** last seen inside 10 cm and gone - most likely right
at the tank, too low or beside it - the tracks stay stopped and only the camera looks. **Blind turns** (Playing, out
of view > 1 s): only when last seen at 30 cm or more and the sonar ahead is clear; FACE's look round then turns in
30° steps with a look after each (ESCAPE's step method). **Only sightings and touches catch:** the engine's
unseen countdown (`CLOSE_M` / `CAUGHT_M` / `COUNTDOWN_US`) is removed - an unseen estimate carries the last seen
distance - else a not-found release would catch again at once. Forward toward the person still ends at its stopping
distance + 5 cm + the caught level (now 10). The programs say `IF CAUGHT? [ FACE "baby ]` instead of `WAIT 3`;
lesson 6 becomes `BABYGAME 50 70 5`. Bridge LLD R34.14, AI engine LLD §28.19, Tank Logo LLD §27 (lesson text).

## 249. The person while the camera moves: 7066 found (owner 2026-11-14: "b")

The fourth FOLLOW run (`a6334aa`) ended 7066 within 30 s: when the person left the view, FACE swung the camera
left / ahead / right, and the engine skips every picture taken while the camera moves (blur, the map's rule) - the
person watch only took pictures the map used (or skipped only for turning, §229). Each 60-120° swing left it
~0.7 s without a picture; the person message's age passed 300 ms and after 1 s the bridge held, as designed. This was
also the "late person messages" of §248.

Options: A, a slower sweep (smaller steps, longer pauses; twice as slow, still a gap); **B, the moving pictures feed
the person** (owner: "b"); C, a longer deadman on the bridge (weakens a safety rule - not taken).

**B:** the sweep only pans; the tilt, which sets the distance through the floor point, is unchanged. A picture
skipped for "camera moving" reads each person box through two cameras: the pan where the move started (the last
still sample) and the pan the servo reports. Per box the pessimistic read: the **nearer** distance, the bearing
**nearest straight ahead** (0 when the two ends lie either side), a cut box still cut. No box: a fresh "not in view".
No still sample before the move (start unknown): the picture is not used, as before. The bridge's rules (300 ms
fresh, 1 s held) are unchanged. AI engine LLD §28.20.

## 250. FOLLOW turned by stopping and spinning (owner 2026-11-14: "it was good except for tank turning, it stops and spins, it should be a smooth turn", then "1")

The fifth FOLLOW run (`4da7f17`, 2.5 min, no 7066): FOLLOW stopped and turned on the spot 9 times. Every one came
when FOLLOW's spot (the follow distance short of the person) was 15-40 cm ahead and a little aside - inside the
tightest circle the tank can drive (~55 cm at 25 cm/s; at 18 cm/s none: the inner track can't run slower). No
curve reaches such a spot; the planner's rule turns on the spot. Banning the spin in the simulator drove the tank
past a person crawling sideways.

Options: **1, up close the camera turns and the tank holds** (owner: "1"); 2, follow from farther back (a looser
game); 3, spin without the stop (as many turns).

**1:** when FOLLOW's spot lies inside the tightest circle and the person is within the camera's reach (60°), FOLLOW
holds still with the camera on them ("watch"); beyond 60° or behind, the route turns on the spot as before. Moving
farther away, the spot leaves the circle and FOLLOW drives curves after them. FOLLOW's planner also curves up to 90°
off (the ball chase's 35° rule, §157, stays for FIND / WANDER / EXPLORE). Found while building it: the route aims
0.5 m along its path, and the planner turned on the spot for any aim inside the tightest circle - from ~27° off -
so FOLLOW's planner leaves that rule out and holds on its own spot instead. In the simulator a person crawling
aside at 15 cm/s: no turn on the spot, holds while close, then curves after them, never more than 1 m behind.
AI engine LLD §28.21.

## 251. FACE lasts at least half a second (owner 2026-11-14: "a")

The sixth FOLLOW run (`ff6e174`): no turn on the spot, four holds with the camera on the person - then 7052 after
~1 min. The person was 34-39 cm (pessimistic) and in view, so `FACE` was done at once and the program's loop ran
~10 rounds a second; the engine's messages passed the bridge's 60 per second per client, the bridge refused one
(`RATE_LIMITED`) - the engine's `skill_done` - the lease's deadman ended the word and the run (7052).

Options: **A, FACE lasts at least 0.5 s** (owner: "a"): already facing, it keeps the camera on the person for
0.5 s, then done - a child's tight loop runs ~2 a second; B, a higher limit for the engine (a faster loop still
floods it); C, fewer messages per round (a bigger change, the loop still spins). Lost (not in view 1 s) still ends at
once. AI engine LLD §28.22.

## 252. FOLLOW keeps its speed near its spot (owner 2026-11-15: "yes")

The seventh FOLLOW run (`554b165`, full battery, 60 rounds, ~2 min 20 s): no turn on the spot, caught 5 times, each
with the pause, no `RATE_LIMITED` (§251 holds). But for ~37 s the tank stood still with the person 1-1.8 m away
(pessimistic) and 20-40° aside, the floor ahead clear: FOLLOW sent speed 0 in its "follow" state.

Cause, reproduced in the simulator (a still person 1.35-1.5 m, 25-35° aside: the gap never closed): FOLLOW's spot
(the follow distance short of the person) was ~0.45 m off - inside the route's last 0.5 m, which runs at the slow
speed so SETXY stops exactly. At 18 cm/s the tank cannot curve (the inner track's minimum), so it crept almost
straight, the spot drifted aside into the tightest circle, and §250's hold took over for good.

Owner: "yes" to the recommendation - **FOLLOW's routes keep the normal speed to the spot** (FOLLOW stops by its
distance to the person, it needs no exact stop); SETXY keeps the slow last stretch, and untrusted seeing still drives
slowly. In the simulator from 1.5 m at 15-35° aside it now curves in to ~1.1 m, never turning on the spot; within
~1.35 m and well aside it still holds with the camera on them (§250, 10-20 cm past the follow distance). AI engine LLD
§28.23.

Also found that morning: macOS's nightly `/tmp` clean-up had removed files from the plan worktrees under the session
scratchpad (git's link, the Python packages, the model files). Nothing committed was lost; `plan-g3-game-words` was
checked out again at `~/code/conquorer/wt/` with the models copied from the main checkout.

## 253. Every action button answers when pressed (owner 2026-11-15)

After a 7066 hold the owner pressed STOP on `/ai`: the tank released the game at once (`game` off, the child-play
envelope cleared), but the page showed nothing - no way to tell the press worked.

Owner: **the same for every button that is an action** (STOP, RUN, START, SAVE, FIND ...): a press must give
visible feedback. Tab and option choices need nothing more - they already change what is shown. First case: STOP
releasing a held game.

Found: no page but the drive page has any pressed look (`#stop:active` there only); and the shared link (`cqLink.stop`)
says something only when the link is down - with the link up a STOP is sent and nothing is shown.

Owner: "yes" to the recommendation (2026-11-15), each rule in one place:
- **A, one pressed look for every button** (`theme.js` + `theme.css`, on every page): a touch or click gives the
  button a short press look (a little smaller and brighter, 150 ms), set from the press itself - a CSS `:active`
  alone does not show on a phone's touch. Tabs and options get it too (one rule; they also show their choice).
  Disabled buttons do not. The drive page's own `#stop:active` goes.
- **B, STOP always says what it did** (`cqLink.stop`, on every page with a link): with the link up it waits for
  the bridge's ack of that stop, then says "Stopped" - or "Game released - ready to play" when the game was held
  and the bridge's game event turned it off. No ack within 2 s: through its own socket as when the link is down
  ("Stopping…", then "Stopped" or "Couldn't reach the tank - use another STOP"). Each page shows it where it
  already shows messages (`/ai` its message line, `/logo` its log, the drive page and `/settings` a toast).
- No beep (the words are enough). Bridge LLD R31.10.

Then (owner, 2026-11-15: "classic press, only for stop", asked whether a classic click look is a dead art): the
press look now lasts **while the finger is down** (at least 150 ms - a 150 ms flash was often over before the finger
lifted), and **STOP alone gets the classic sink**: down 2 px, its glow turned into an inner shadow, a shade darker
(`bar.css`). The other buttons keep the small press look. No vibration.

## 254. ESCAPE runs: back off at once, turn and run, then search back (owner 2026-11-20)

Floor runs 33-34 (2026-11-15 / 2026-11-20, helper logs `serve32` / `serve33`, not in the repo): ESCAPE moved in 3 of
11 rounds. A good sidestep took 3.9 s from start to done (helper log times), ~2.5 s of it turning in 30° steps with a
look after each; the leg is ~55 cm, all of it inside the slow last 0.5 m (`POINT_SLOW_M`), then a 1 s stand. Inside
50 cm pessimistic it never moved (S7 / S11: no trusted floor behind, never its back to the person).

Owner: **"the escape is too slow, the kid will catch it"** - first make distance, then search back for where the
person is: back off at once, then turn and run, quickly.

Owner's decisions (2026-11-20), safety relaxed by the owner:
- **Back off even when the floor behind is not known** (Spec 10 S7 relaxed for ESCAPE's back-off): no trusted-floor
  check; a wall is found by the tank stalling / not moving ("just keep an eye for stall, i.e. it hit a wall").
- **It may turn even when the person is out of view, and search** (S11 relaxed: ESCAPE may turn its back while the
  person is near).
- **Driving forward after such a turn is not driving blind** - the camera and the sonar look where it goes - so the
  bridge's "out of view 1 s: hold" (bridge LLD R34, `KeepOut::check`) must let ESCAPE's run go on.

Proposed with these (my calls, for the owner to check before the LLDs):
1. **Back off:** straight back at once at the game speed, up to 30 cm, the camera on the person. The engine ends it
   when its own odometry shows no progress for ~0.5 s (a wall) - before the Uno's stall (~3 s), which would count as
   grabbed (S10). The stall and grabbed stay as the backstop.
2. **Turn and run:** one smooth turn (no stop-and-look steps) towards the most open way away from the person, picked
   on the room map; then forward at the game speed, ~80 cm by default (the word's `cm` input), the normal drive
   checks ahead (sonar stop, the cost map).
3. **Search back:** turn towards where the person was last seen, then FACE (its look-round). ESCAPE ends facing them,
   or `lost`.
4. **Bridge:** forward stays allowed while the person is out of view when they were last seen behind the tank
   (more than 90° off its heading, followed by the gyro since the sighting), for at most 3 s; otherwise the 1 s hold
   as today. Blind turns keep today's rule (last seen beyond 30 cm, nothing ahead).
5. **Speed:** the game cap stays 25 cm/s (owner, 2026-11-08); the time is won by dropping the stops.

## 255. ESCAPE floor run 1: a wall behind; turns past an echo when the child is behind; the run rule ESCAPE only (owner 2026-11-20)

Floor run 36 (helper log `serve34`, not in the repo; Plan G4 flashed): round 1's back-off went at once, 30 cm in
~1.6 s, and the turn round was one smooth ~180° in ~3 s - but the unseen floor behind left the tank facing a wall
29 cm ahead (sonar). The bridge's blind-turn rule (R34.14: out of view, a turn only with the sonar ahead clear from
30 cm - an echo there could be the child) then held every turn: the end of the run's turn, the search back, and
every FACE of rounds 2-8 (ended by the keep-out as "done", §240) - so each ESCAPE found the child "not in view".
Nothing unsafe: the tank stood still.

Owner (2026-11-20):
1. **"yes"** - out of view, a turn passes with an echo ahead **when the engine places the child behind** (90° or more,
   the bearing from the pose now, AI engine LLD §28.24): the echo cannot be them. Placed in front: the 30 cm rule
   unchanged.
2. **"B"** - the 3 s run out of view (R34.15) is **ESCAPE's run only**, not every forward move in a game (a program's
   FORWARD / GO keep the 1 s hold). The bridge marks an ESCAPE lease (`LogoController` → `GameMode::setEscaping`).
Bridge LLD R34.16.

## 256. ESCAPE floor run 2: back-off every time, one real run; the run can stand still or find no route (2026-11-22)

Floor run 37 (helper log `serve35`, program `REPEAT 8 [ IFELSE CAUGHT? [ FACE "person ] [ FACE "person ESCAPE
"person 80 WAIT 2 ] ]`, §255 bridge flashed). Never caught, no touches, the §255 deadlock gone (turns past the wall
echo passed). Per round (times from the helper's 1 s probe lines, so ±1 s; distances from the engine's pose):

| Round | What happened |
|---|---|
| 1 | Person not in view at the start (FACE lost): `no_way`, nothing moved |
| 2 | Back 30 cm (~2 s), one ~180° turn and run ~47 cm (turn + run ~5 s, run cut at `RUN_MAX_S`), search back: ended facing the person 36 cm away - **the designed ESCAPE** |
| 3, 4 | Back 30 cm, then **no run route** at 80 cm in any of the 7 directions: search back, `no_way` "no way to run" |
| 5 | Back 30 cm (the heading drifted ~20° while backing); the run's route skill then **sent no move for ~11 s** (its stuck → look / turn / back recovery, ended `blocked`) while the person came to ~0.5 m; the search found them |
| 6 | Back 30 cm, a ~180° turn - into a wall **9.5 cm ahead**, on floor never seen (the tank had backed into it): the sonar stopped the run, the search turned back but the person was out of view: `no_way` |
| 7, 8 | Person not in view: `no_way` |

Findings:
1. The back-off works every round. But 8 rounds walk the tank ~2 m backwards, into the room's edge: rounds 3-8
   ran out of room behind.
2. A run that finds no route at the full length gives up (no shorter run is tried).
3. The run has no time limit until its first forward move: the route skill's own stuck recovery can stand still
   for seconds while the child closes in (cause of the zero moves in round 5 not yet known - the helper logs only
   the route skill's end).
4. The run's route goes over floor never seen (the tank backed there); the sonar stops it safely, but the run is lost.

## 257. ESCAPE: waits until 80 cm, the run must move, shorter runs, seen floor first (owner 2026-11-22)

From floor run 2 (§256). Owner: **"yes to all 3"**, and **"there should be some distance before it starts its
escape"** - asked how close: **0.8 m**.
1. **Waits until 80 cm.** ESCAPE watches the person (FACE's way: the camera, a turn beyond 35°) and starts its
   back-off only once they are within **0.8 m** of the tank's front (`ESCAPE_FROM_M`, a fresh picture). Nearer at the
   start: at once, as before. Lost from view while watching: `lost`. No time limit of its own (the game's limit and
   STOP end it). In run 2 round 2 started running with the person 1.9 m away.
2. **The run must start moving.** Until the tank has run 10 cm, a run is dropped - and the next option tried from
   where the tank is - when it sends no forward move within 1 s of its last turn command, when its route skill goes
   into its stuck recovery, when it ends, or on the wall rule. None left: the search, `no_way` "no way to run".
3. **Shorter runs:** `cm`, then 50 cm, then 30 cm (those shorter than `cm`).
4. **Seen floor first:** every run over floor the camera has seen (beyond the tank's own spot, 20 cm) is tried before
   any over unseen floor; unseen floor stays the fallback (the sonar still stops a run at a wall).

My calls (for the owner to check): at most **3 run tries** per ESCAPE (each costs a turn + 1 s while the child comes);
all seen-floor options (every length) before any unseen; `RUN_MAX_S` 2.8 s counts from the ESCAPE's first forward move
over all tries (the bridge's 3 s out of view counts the same way, R34.15). AI engine LLD §28.25.

## 258. ESCAPE floor run 3: waits until 80 cm; a short run picked first, a retry with no time left (2026-11-22)

Floor run 38 (helper log `serve36`, the owner ran `escape_game.logo` from the tank, stopped in round 6; the engine of
§257, bridge unchanged). Never caught, no touches. Run picks took 1-22 ms. Per round (helper probe lines, ±0.5 s):

| Round | What happened |
|---|---|
| 1 | Not in view at the start: `no_way` |
| 2 | Watched; back-off at **0.72 m**; one turn and an 80 cm run straight away (~47 cm in `RUN_MAX_S`); searched: facing them at 1.07 m - back-off to search ~7 s |
| 3 | Back-off at **0.78 m** - the person walked to **0.41 m** during the 30 cm back-off (18 cm/s); the pick took a **30 cm run over seen floor before the 80 cm one over unseen** (my "seen first at every length" call); the route skill spun, curved 0.5 s, spun again - the try dropped; the second try (80 cm straight away) was cut at once: `RUN_MAX_S` had run out, counted from the first try's forward move (my call); `no_way` though it moved |
| 4 | The person walked away and out of view while it watched: FACE's look-round (sweeps, 30° steps) for ~20 s, then a turn the bridge held: `lost` "could not turn to look" |
| 5 | Back-off at **0.74 m**, then **no option open at all** (no route in any of the 21) - cause not logged (likely the tank backed next to something) |
| 6 | Watching when the run was stopped |

Findings: the 80 cm start works (0.72-0.78 m). Two of my §257 calls are wrong on the floor: seen floor first at every
length picks a 30 cm run (with `POINT_DONE_M` 0.15 m and the spin, it hardly moves); `RUN_MAX_S` over all tries
leaves a second try no time. A walking person outpaces the back-off (18 cm/s).

## 259. ESCAPE: longest run first, no seen-floor preference; forward time summed over tries (owner 2026-11-22)

From floor run 3 (§258). Owner: **"for known floor first you need to follow; you are just escaping - you always move
back, so the area is always unknown; rest is agreed."**
1. **No seen-floor preference** (drops §257 item 4): escaping always goes where the tank has not looked. The options are
   `cm`, then 50 cm, then 30 cm, each in `RUN_TURNS_DEG`'s order; the first open one is taken.
2. **Forward time summed** (B): the run's 2.8 s (engine) and the bridge's 3 s (R34.15) count **the time actually driving
   forward**, added over every try of one ESCAPE, not the clock since the first forward move. The blind forward driving
   per ESCAPE stays ~3 s; a second try gets what is left. Bridge LLD R34.17, AI engine LLD §28.25.
3. **The helper logs why no option was open** (C): the distance from the tank's centre to the nearest known thing.

## 260. ESCAPE floor run 4: retries work; one run curved towards the person; close up the route skill would not turn (2026-11-22)

Floor run 39 (helper log `serve37`; the tank first moved 1 m out from the wall with `FORWARD 100`, then the owner ran
`escape_game.logo`; bridge R34.17 and engine §259 flashed). Never caught, no touches.

| Round | What happened |
|---|---|
| 1 | Not in view: `no_way` |
| 2 | Back-off at 0.77 m; try 1 (80 cm straight away) turned ~180° and stood: something 60 cm behind (sonar), dropped after 1 s; try 2 (30 cm) drove ~16 cm; search: facing them at 0.80 m - **the retry works** |
| 3 | Back-off at 0.80 m; the run's route skill spun 0.2 s, then **curved forward towards the person** for ~0.8 s (72 → 64 cm; the bridge allowed it - seen, beyond the keep-out), then spun to and fro; ended `done` facing them. **S4 broken** (never towards them) |
| 4 | Started with them at 0.53 m: back-off; then **no option open** - the tank's centre 5 cm from a known thing (backed onto something): `no_way` |
| 5 | Started at 0.40 m: back-off 33 cm; three tries, the route skill **never turned** (no command), each dropped after 1 s - the person 0.2-0.45 m ahead: `no_way` |
| 6 | Watching when stopped |

Findings: (1) the run's forward moves are only checked as a route before the run (§254 "never towards"), not while
driving - the route skill may re-plan or curve; (2) close to the person the route skill will not turn on the spot (its
own sweep check; cause not logged), so ESCAPE stands where it is most needed.

## 261. ESCAPE turns its back itself; forward only with the person behind; sideways tries (owner 2026-11-22)

From floor run 4 (§260). Owner: **"agree on A and B"**, and **"now it only plans escape backward, but there is always
sideways too"**.
- **A. ESCAPE turns itself:** after the back-off (and before each try), ESCAPE turns on the spot to the try's
  direction (within 10°) - as its search does; a turn the bridge holds (the wall rule) drops the try. Only then does
  the route skill drive.
- **B. Forward only with the person behind:** during a run, a forward command while the person's place is less than
  **90°** off the tank's heading (from its centre) drops the try - the bridge's own line for a run out of view (R34.15).
- **Sideways:** the run directions are straight away, then **±80°** from it (left first) - sideways, the person
  ~100° off the heading, clear of B's 90° with the turn's 10° - then ±40°. With 3 tries: back, left, right. Lengths
  as §259 (80, 50, 30 cm). My calls: ±80° (not 90°) and the order. AI engine LLD §28.25.

## 262. Stuck: go round the person when there is room - a moving-person plan (owner 2026-11-22, design open)

Owner: when ESCAPE is stuck (person ahead and near, no try straight away or sideways open), **go round the person
when there is room**; **"baby moves, so it needs an expert plan, like a Sidewinder hitting a plane but in reverse"**.
Not built; design under discussion (no code until the design is agreed). Proposed (my draft, not yet agreed):
- **The reverse of the missile's rule.** A missile keeps the line of sight to the plane steady (constant bearing,
  shrinking range = collision). ESCAPE does the opposite: a steady bearing with a shrinking distance means "on a
  collision course" - turn away so the line of sight keeps turning.
- **Predict, don't just react:** the person's speed and direction from `PersonWatch` over ~0.5 s; the no-go circle
  grows by how far they could crawl before the tank is past (reach + speed × time to pass) - a velocity-obstacle
  check (Fiorini & Shiller 1998) run every tick on the commanded move.
- **Three layers:** the route round the circle (planner, ~2/s), the per-tick collision-course check (engine), the
  bridge's keep-out (R34, unchanged).
- Open: the crawl speed against the tank's 18 cm/s (a faster crawler cannot be passed - then stay and face), the
  circle size, how noisy the person's speed is, the camera turning to keep them in sight while passing.

## 263. A quicker game: cap 30 cm/s, a 25 cm/s² ramp, FOLLOW brakes late, ESCAPE backs and runs at the cap (owner 2026-11-22)

Owner: "at current speed it's just too slow and boring to play with, baby will get bored easily"; "in follow also I
found the tank too slow"; **"agree to all"** to my four changes. Why it is slow today (from the code): ESCAPE backs at
`v_min` 18 cm/s (`curves.ramp` backs only at `v_min`, §165); its run is over unknown floor and the planner's
`speed_cap` falls to `v_min` on unknown floor (and RoamSkill drives its slow planner while the camera angle is not
trusted); FOLLOW slows to 18 from 80 cm before its spot (`slow_from_m` 0.80), which is nearly always; the 10 cm/s²
ramp needs 0.7 s from 18 to 25. The tank's top is ~33.5 cm/s (§70, 7.84 V) - faster needs other motors or gears.
- **1. The game cap 25 → 30 cm/s** (Spec 10 S1, owner's safety decision): `GAME_V_CAP_CMS` and the game's cruise 30;
  the bridge's `game_cap_pct` re-measured with `game_cap.py` (target 30 cm/s, steps 50-80 %) **on a full battery**.
- **2. The game ramp 10 → 25 cm/s²** (owner's safety decision): 18 → 30 in ~0.5 s.
- **3. FOLLOW brakes late:** its slow-down zone 0.80 → **0.30 m** before its spot.
- **4. ESCAPE backs off and runs at the game cap:** backing ramps from 18 up to the cap (stops at once, as today);
  ESCAPE's run is not slowed by unknown floor nor by an untrusted camera angle - behind is always unknown (owner,
  §261) and the run's route was checked before it starts; near known things still slow it (my call).
- **The bridge's stopping distance (found writing this, my call: fix it):** `GameController::stopCm` takes the speed
  as linear in % of the 33.5 cm/s top - 45 % reads 15 cm/s, the tank does ~25 (§233), ~3 cm too little room today.
  Now every forward move in a game counts at the game's top speed (30 cm/s): pessimistic, one rule; slow moves stop
  ~3 cm earlier than needed.
- Unchanged: caught at 10 cm, never towards, turns from 15 cm, the run's 3 s, held when unseen. Floor: the stop roll
  at 30 cm/s measured with the cap. Plan G4 Tasks 9-10; AI engine LLD §28.26, bridge LLD R34.18, Spec 10 S1 note.

## 264. After the baby game: FIND / WANDER / EXPLORE as Logo programs, then talk to it (owner 2026-11-23)

Owner: **"I will rebuild find, wander and explore - they are easy pickings and clear the architecture - but
integrating an LLM or SLM is the end goal."** Order after Spec 10's stage (G1-G4 floor-checked and merged):
1. **FIND, WANDER and EXPLORE as prebuilt Logo programs** over smaller engine words (Spec 10 §6): their own design
   first; they replace the engine skills only once they match them on the floor and in `--replay`.
2. **Talk to it** (spec 4's first priority, §194): spoken / typed requests turned into the tank's words by a
   language model, large or small (an SLM on the laptop is an option) - its own spec. The end goal.
Stored as before (§194): the cheap missions, guard / teach and repeat, soccer, photographer; going round the baby
(§262).

## 265. The game cap measured for 30 cm/s: 70 % saved (Plan G4 Task 10, floor 2026-11-23)
`tools/smoke/game_cap.py` on the floor, bridge and source at a47453b, battery 7.93 V at rest (7.54 V under load).
How the speeds are derived: each step drives straight (drive_rate, heading held) for 0.6 s to settle, then the
mean encoder counts of both tracks over a 1.4 s window / time / the tank's 7517 counts per metre; the roll is the
mean counts in the 1 s ease-off after drive_rate 0.
1. **First run (refused, nothing saved):** 50 % 23.9, 55 % 26.5, 60 % 28.4, 65 % 27.9, 70 % 25.9 cm/s. The
   floor ran out: the sonar read 107 cm mid-run and 20 cm in the last step (helper log serve39), so the keep-out
   braking cut 65 % / 70 % short (70 %'s roll only 3.6 cm). The tool refused it (speed falling with power).
2. **Turned 180° (owner) and run again:** 50 % 24.3, 55 % 25.0, 60 % 26.3, 65 % 27.9, 70 % 28.8 and again 29.6
   (mean 29.2) cm/s; rolls 8.7, 8.8, 10.5, 10.8, 12.1 / 12.0 cm. Cap for ≤ 30 cm/s: **70 %, saved with the button**
   (was 45 % ≈ 25 cm/s, §233). The speed still rises at 70 %, so 30 cm/s lies just above it (~72 %, by eye from
   the table); the tool's steps stop at 70 %, which keeps the cap at or under the owner's 30.
3. ~~The roll matches the bridge's stop distance~~ **Corrected (G4 final review I3, §269):** the 12 cm measured is
   the roll after the stop alone; the keep-out's stopCm (3 + 30 × 0.3 = 12 cm) is the learned roll (3 cm, from slow
   stops) plus the reaction travel (9 cm). The real travel is ~9 + 12 = 21 cm against 12 counted - the same
   shortfall as before this branch (~9 cm at the 45 % cap). An owner decision, §269.
4. **Tool fix:** the save after a long "save?" prompt went to a closed socket (the bridge drops a client silent
   for 3 s, §142). Now the save opens a fresh connection and keeps it alive, and `--save PCT` saves a cap measured
   before without driving again (`test_save_takes_a_measured_cap_without_driving_again`).
Next in Task 10: the owner runs FOLLOW and `escape_game.logo` at the new speed.

## 266. Floor run 40: FOLLOW and ESCAPE at the new speed (Plan G4 Task 10, 2026-11-29)
Helper log `serve40` (bridge a47453b, game cap 70 %, §265); the owner ran `follow_game` twice and `escape_game`
twice from the tank (`follow_check.logo` / `escape_game.logo` saved on the tank). Speeds are the engine's commanded
cm/s from its FOL / ESCT decision lines; phases from the ESCT state changes (1 s resolution).
1. **The speed is there:** FOLLOW commanded up to 30.0 cm/s (9 of 46 moving decisions at 30), ESCAPE backed at
   -30 and ran at 30. Never caught in FOLLOW; no touches reported.
2. **ESCAPE gave up 4 times with `no_way` "the person is not in view"** while the person was 9-48 cm away (the
   bridge's person stream said seen a moment before and after): the camera's sighting flickers, and ESCAPE judges
   on the one instant it starts. One of them ended in a catch (person at 9 cm, `caught` 1). The biggest problem.
3. **A full escape round takes ~10 s:** back 1-2 s, turn to the free side 2-4 s (twice in one round), run ~3 s,
   look round 2-3 s. The turn and the look are most of it.
4. **FOLLOW lost the person 4 times** (`lost`), the next FACE found them again within ~2 s.
5. **3 of 4 runs ended 7046 "The page was closed or hidden"**: the phone's screen locked or it switched away.
6. Known small items seen again: the caught count carries into the next run (1 at arming), 4 NOT_OWNER nacks.

## 267. ESCAPE waits up to 1 s for a sighting before it gives up (owner approved 2026-11-29 with the test change, from §266.2)
**The finding (run 40, picture by picture):** each of the 4 `no_way` starts fell on the one picture that missed
the person, between pictures that saw them (e.g. seen at 37.685 / .793 / .896, missed at .917 - ESCAPE started
there - seen again at .958). The next sighting came 0.04-0.44 s later every time. ESCAPE's start decides on the one
instant it begins (`_start`: not seen, or the estimate older than `FRESH_US` 0.3 s → `NO_WAY`).
**Options:** (a) start from the held estimate (last distance and direction) - acts on a picture up to a second old;
(b) **wait up to 1 s for a fresh sighting**, standing still, then decide exactly as today; (c) no change (the
Logo program could repeat the word - every program would have to).
**Recommendation: (b).** The decision still rests only on a fresh sighting (the M1 rule, `FRESH_US`, is unchanged),
the wait is the bridge's own unseen time (`kUnseenMs` 1 s, "hold, then look") and the engine's `LOST_S` 1 s, and the
tank stands still while it waits (STOP is always safe; caught is still only a sighting or a touch, §248). A person
behind or truly gone still ends `NO_WAY`, 1 s later than today. All 4 starts of run 40 would have run.
**Test change (owner's decision):** `test_escape_never_starts_on_an_old_estimate` today expects `NO_WAY` on the
first tick; it would expect no move and `NO_WAY` after the wait - the same "never acts on an old estimate", later.

## 268. Floor run 41: ESCAPE with the start wait - held by a 1 s gap in the pictures (Plan G4 Task 12, 2026-11-29)
Helper log `serve41` (engine f105c60, bridge a47453b, cap 70 %); the owner ran `escape_game` once from the Logo page
in the Playwright browser on the laptop. Times are the helper's clock; ages are the person messages' `age_ms`.
1. **Round 1 went as designed up to the run:** the person seen at 1.40 m at the start (the §267 wait was not needed),
   watched until 0.80 m (18:31:00.6), backed at up to -30 cm/s for 0.32 m, turned ~180° in 2.7 s (18:31:02.3-04.9),
   began the run at 22 cm/s.
2. **Then no fresh picture for ~1 s:** the person messages' age rose from ~200 ms to 311, 423 ... 860 ms
   (18:31:05.73-06.35); the bridge counts a message as news only while its picture is at most 300 ms old
   (`GameMode::onPerson`, `kStaleMs`), so 1 s later (`kHeldMs`) the game was **held**, run ended **7066** "no news
   of where the person is" (18:31:06.447). Just before it the keep-out ended the run's held forward move (`skill_end`
   "ended", 06.109). Safety did what it is for; the cause is the gap.
3. **The cause is not found yet:** the engine kept sending (no slow sends); it had no newer picture. The bridge's
   telemetry in the log also shows a gap (05.678 → 06.109). A camera / WiFi stall at the run's start is the likely
   one; to check: the stream's frame times on the next run (the helper's arrived ages around the hold).
4. The game stays held until a person presses STOP (never from a script).
5. **Later the same evening (18:34-18:39): held again in 5 of 5 tries, most within ~1 s of the start.** The cause
   this time is the laptop: load average 123 (other projects' builds and lint, a 5-hour training job, a VM, Android
   Studio - not this project's). The helper's age split shows it: picture → estimate 389 ms median (was ~156) and
   the person message 469-618 ms old when sent (90th percentile 1.0-1.5 s), so most messages arrive older than the
   bridge's 300 ms and are not news. The bridge held as designed. Floor tests need a quiet laptop.

## 269. Plan G4 final review (Opus, whole branch 1e68226..f87c135, 2026-11-29)
Verdict: one critical, three important, five minor; the plan's Review Focus 1-5 and the §267 wait passed.
- **C1 fixed:** once ESCAPE's run had counted, its route skill's stuck recovery could back straight up 0.20 m at
  18 cm/s - towards the unseen person (S4); the bridge lets a skill's backing through. The run now ends to the
  search on its route's recovery or any backward move (`test_escape_run_never_backs_in_its_route_recovery`).
- **I1 fixed:** the bridge's run limit counted no time for forward messages 251-300 ms apart (`kRunGapMs` 250 vs the
  drive deadman 300) - a slow laptop (§268.5) drove with the 3 s limit never reached. `kRunGapMs` is now
  `kRateDeadmanMs`; the engine's `RUN_GAP_S` 0.30 to match (`test_a_run_counts_slow_forward_messages`). The bridge's run
  can drive ~4 s in all (the first second out of view is not counted, R34.15 note); the engine's 2.8 s ends it first.
- **I2 fixed:** the out-of-view spot was placed from the pose when the picture was processed, not taken (off by
  turn rate x latency: ~10-25 deg in ESCAPE's turn). `World` passes the camera's capture pose
  (`test_the_out_of_view_spot_uses_the_pose_the_picture_was_taken_at`). ESCAPE's own `Sight` keeps the pose now
  for in-view sightings (pre-existing, its estimate carries no capture pose) - ruled: deferred.
- **I3, owner's decision:** the keep-out's stopping distance counts the learned roll (3 cm, slow stops) plus the
  reaction travel (9 cm at 30 cm/s); the floor measured a 12 cm roll from ~29 cm/s (§265), so the real travel is
  ~21 cm against 12 counted (the same ~9 cm shortfall as before this branch). §265.3 corrected. Options: (a) as
  is; (b) count the roll at game speed (a measured 12 cm) - the tank keeps ~9 cm more away; (c) measure the
  keep-out's own stop at 70 % on the floor first. Recommended: (b), and (c) at the next floor run.
  **Owner (2026-11-29): (b) and (c).** Built: `GameController::kGameRollCm` 12 - a moving command's stopping distance
  counts at least 12 cm of roll (the learned roll when larger): 12 + 9 = 21 cm fresh. A forward move with the person
  ahead is now allowed only beyond ~36 cm (was ~27), so FOLLOW ends ~36 cm away. (c) joins Task 12.
- **Not written:** the reviewer's extra engine test of a catch during the run through the Logo `onCaught` path
  (the bridge's own catch tests cover it) - in the ledger.
- **Minors fixed:** ESCAPE's run speed no longer lowers the near-thing cost on seen floor (the unknown term is left
  out, not subtracted); `game_cap.py --save` takes only the measured 50-70 % and prints a refusal; `game_limits`
  keeps a careful file's backing speed; ESCAPE's docstring turn list; the ledger's stale R34.15 line.

## 270. Small fixes after the G4 review (2026-11-29)
1. **The caught count is per game:** `GameMode::startRun` sets it to 0 (it carried into the next game in runs 40-41;
   the GAMES card shows it). Test `test_each_game_counts_its_own_catches`.
2. **The NOT_OWNER nacks stay:** each one in runs 40-41 is a single `skill_drive` that crossed the bridge's
   `skill_end` in flight; R26.1 answers such a late frame with one NOT_OWNER and drives nothing, on purpose (the
   server learns its lease is gone; `test_a_late_skill_drive_after_the_skill_ended_drives_nothing`). Harmless.

## 271. FIND / WANDER / EXPLORE as Logo: the decisions so far (owner 2026-11-29, design in progress)
1. **One way of building:** the thinking lives in Logo; FIND, WANDER and EXPLORE (engine skills from Z5 / Z6 / Z2a,
   before Spec 10's rule) become **built-in Logo procedures** (`TO FIND :thing ... END`), called like words today,
   readable, copyable. The old engine skills stay only until the Logo ones match on the floor and in `--replay`,
   then they are deleted, not kept alongside.
2. **Every engine capability gets its own Logo word.** What stays in the engine (or bridge) - only what needs
   pictures or big data, a faster loop than a program, or is a safety promise: seeing (`SEE?`, `HOWFAR`, `WHERE`),
   the room map's questions (free spot, nearest unseen floor, remembered things, maybes), going to a spot safely,
   the camera's turn; FACE / FOLLOW stay engine moves (10 Hz steering). Look round, the search order, maybes,
   checking from near, giving up: Logo. The safety layer under every program is unchanged.
3. **Lists first (option A):** spots `[x y]` and lists of spots are Logo values, so Tank Logo v1.1 (the list pool,
   `FIRST` / `ITEM` / `LIST` / `FOREACH` ..., reserved since Revision 2) is built before the FIND library.
   (B, words that never hand out a spot, and C, both in stages, were the other options.)
4. **My call, unless the owner says otherwise:** the built-in procedures are protected; a child edits a copy.
5. **GOTO comes back (owner 2026-11-29):** `GOTO [x y]` and `GOTO "name` (a named place) - go to the spot by a safe
   route, done or why not. The reason for "no GOTO" (§191: FIND already drives to the thing) no longer holds once
   FIND is a Logo program that picks its own spots.
6. **Spec 11 approved in principle (owner 2026-11-29, "seems good"):** the replay uses the tank's Logo runner built
   for the laptop, +20 % time for the first Logo FIND, the word names as drafted. A spec review comes next, then
   Part 1 (lists): the Tank Logo LLD and its plan.
7. **Part 1 drafted:** Tank Logo LLD §28 (Revision N10, lists: cons cells in a 600 KB PSRAM pool, mark-sweep GC,
   iterator frames for MAP / FILTER / REDUCE / FOREACH, errors 7035-7037). My calls in it: cons cells (O(1) FPUT /
   BUTFIRST, short lists), one pool shared by the main program and LAUNCH, GC under 15 ms on the tank.
8. **Spec 11 review (Opus, 2026-11-29): 3 critical, 9 important, 4 minor - all taken into the spec.** The main ones:
   a blocking GOTO would drive past a ball the camera sees (today's FIND switches to the chase at once) - GOTO takes
   the thing and ends early on a sighting, a glimpse or a much nearer maybe; spots use SETXY's frame (x right,
   y ahead) and the engine owns the run frame; the remembered spot comes before the look round (Z8); the look round
   needs `LOOKSTILL` and a map-checked `SPIN`; glimpses are bearing ranges (`GLIMPSES`); `CHECK` / `RULEOUT` /
   `MISSED` keep Z9's rules; `FAIL` and `$` helpers are library-only; person words are refused by the find words
   and every doing word counts as moving for LAUNCH.
9. **Plan N10 (lists) drafted:** `docs/superpowers/plans/2026-11-29-plan-n10-lists.md`, branch `plan-n10-lists`
   (stacked on `plan-g4-escape-runs`): the pool, the list words, the template words, the pool under load and across
   LAUNCH, the pool in PSRAM, a stand check. Waiting for the owner's approval of Spec 11, LLD §28 and the plan.
10. **Approved (owner 2026-11-29, "yes"):** Spec 11, Tank Logo LLD §28 and Plan N10; Plan N10 starts (native, one Opus final review).

## 272. Plan N10 tank check: lists on the tank (2026-11-30)
Bridge 4a305a3 + the sweep tweak, OTA app + source; programs sent with `tools/smoke/logo.py run`.
1. `SAY MAP [? * 2] [1 2 3]` said `2 4 6`; `SAY REDUCE [?1 + ?2] FILTER [? > 1] [1 2 3]` said `5`.
2. **The collection time:** a program building a 20-item MAP 3000 times (no moves, 30 s) collected twice; the Log
   tab's "lists" line read the longest collection: **18.3 ms**, then **18.2 ms** after the sweep stopped clearing
   a freed cell's head (so the time is walking the 50 000 cells in PSRAM, not that write). Over the LLD's 15 ms;
   **owner (2026-11-30): "that's fine"** - option (a), the target is 20 ms (under one 20 ms motor frame); the pool
   stays 50 000 cells. (Options were (b) 25 000 cells ~9 ms, (c) collecting in small steps.)
3. `FOREACH [10 10] [FD ?]` on the floor (owner): the owner saw one move. Run again with the debug stream at 50 Hz
   (`td_record.py`): **one unbroken drive of 1.1 s, 17.2 cm while driven and 18.5 cm with the roll** (encoders,
   7517 counts / m) - the track PWM never fell below 104 between the moves; the bridge's log shows two moves started
   (control taken and released twice). So FOREACH ran both moves; the bridge runs two moves in a row without a
   visible stop, which reads as one 20 cm move. (The same check with a plain `FD 10 FD 10` was not finished - the
   recording missed it; the owner asked to rerun the FOREACH instead.)
4. The source archive outgrew its partition (Plan N10 Task 5): generated test data and docs/reviews left it; ~11 KB
   headroom - a lasting fix is the owner's to choose (a bigger partition by USB, or more docs out).
5. **The source archive's space (owner 2026-11-30): left for the end of development** - "unnecessary drag" now; until
   then, when it no longer fits, more regenerable or historical files leave it (export-ignore).
6. **The final review's fixes on the tank (2026-11-30):** `LOOK LIST 30 -10`, `LED SENTENCE 255 [128 0]`, `LOOK HOME` -
   the program ran to the end (before the fix a built list given to LOOK / LED read out of bounds: a reboot).

## 273. Floor run 43: one false close sighting blocked FACE's look round; a lone sighting no longer blocks (owner 2026-12-05)

Helper log `serve43` (laptop load 1.5-5, sent p90 0.21-0.3 s at the start). The owner ran `escape_game` 4 times and
`follow_game` twice.
1. **ESCAPE works when the pictures keep coming:** one full round - watched at ~90 cm, backed when the owner stepped
   to 71 cm, turned, ran, turned back and found them at ~2 m (~11 s), then STOP. Two runs held 7066 after ~10 s: the
   newest sighting's age climbed 0.4 → 1.0 s while the owner stood still in view (no new picture result for ~1 s) -
   a stall in the pictures or the laptop (§268), not the game. One run ended 7046: the page was hidden.
2. **FOLLOW follows:** 97 → 49 cm toward the owner at up to 30 cm/s, then after them to ~1.5 m; no touches. The stop
   distance (the tape, §269 (c)) is still to measure: the owner kept moving.
3. **The first FOLLOW never moved:** it started facing away from the owner. While the camera moved, one picture had a
   person box cut by the picture's bottom - by design a cut box reads `CUT_M` 35 cm minus 2 sigma = **15 cm** - with
   the sonar ahead at 77 cm and the owner behind: something in the room taken for a person. FACE ended `done` on it,
   and from then on every FACE's look round stopped after the camera sweep: the tank turns blind only when last seen
   from 30 cm (`BLIND_TURN_M`, bridge `kBlindTurnCm`, §248), and the last sighting was 15 cm. FOLLOW / FACE ended
   `lost` four times; the program finished.

**Owner (2026-12-05): "it should also turn and search for the person; only if it has exhausted all 360 should it be
done"** - FACE already looks a full circle in 30° steps (§248); what stopped it was the one false close sighting.
Options given: A - a close sighting seen in only one picture no longer blocks the turn (recommended); B - drop the 30 cm
rule for FACE's look round (not recommended); C - change only the program (does not help). Owner: **A**, after being
told plainly what it leaves open: the camera does not see the first ~25 cm at its driving tilt and the sonar only
looks ahead, so a child seen in exactly **one** picture who then stays right beside the tank, out of both, would let
the tank turn on the spot next to them (out of view for 1 s first, the sonar ahead clear, a turn on the spot at the
game's speed). A real child close by is normally in many pictures; two or more still block. Owner: "yes".

**The rule (one place each side, the engine mirroring the bridge as for `BLIND_TURN_M`):**
- The engine counts the pictures with the person in the last 1 s up to each sighting (`PICS_US` 1 s, not "in a
  row": a flickering child still counts) and sends it as `pics` on the `person` message (capped at 9).
- A blind turn (out of view, a turn on the spot) needs the last sighting from 30 cm **or** a lone one (`pics` < 2,
  `CONFIRM_PICS` / `kConfirmPics`), and, as before, the sonar ahead clear (or the person placed behind, R34.16).
- No `pics` on the message (an older engine): confirmed - the old rule, the safe side.
- Unchanged: catching (a sighting at 10 cm catches, however many pictures), the keep-out, the held rules, the
  caught release (§248 still reads the last seen distance).
- The engine prints each close sighting (under 30 cm) with its reason (cut / sky / measured) and its `pics`, so a
  false box can be traced.
Design: AI engine LLD §28.29, bridge LLD R34.19.

## 274. Spec 11 Part 2, the engine words: how a move tells how it ended, and what it watches for (owner 2026-12-07)
Two questions the LLD could not settle alone (Tank Logo has no optional inputs, and an unused answer is 7004):
1. **How a moving word says how it ended - option A (owner: "1 A"):** `GOTO`, `GOTO.NEAR`, `GOTO.FOR`, `APPROACH` and
   `SPIN` are plain commands (`GOTO [100 0]` on its own line). A new reporter **`ENDED`** gives how the last moving word
   ended: `"done`, `"seen`, `"glimpse`, `"nearer`, `"blocked`, `"outside_area`, `"no_route`, `"time`, `"no_room`,
   `"lost`. "Could not get there" never ends the program, so the library can try the next spot. The safety ends stay
   program ends, as today: STOP 7040, caught, the helper lost 7052, the Uno's faults (stall, battery, link loss).
   (B was: the moving words answer, so every use needs `IF` / `SAY` around it.)
2. **What a move watches for - option A (owner: "2A"):** a setting word **`LOOKFOR "ball`**, like `AREA`: every
   following move ends early when the ball is seen (or glimpsed, or a much nearer maybe of it turns up), until
   `LOOKFOR "` clears it; `LOOKSTILL` reports on the same thing. `GOTO`, `GOTO.NEAR`, `GOTO.FOR` lose their thing
   input. (B was: the thing always required, `"` for none.)
3. **My calls (the owner may object):** the engine keeps the run's start (the frame); `SETXY` and `AREA` go through it,
   the bridge passes run-frame spots through unchanged; list answers stay within the 200-byte message (at most 8 spots
   from `MAYBES` / `EDGES`, 6 glimpses); a map question gets 1 s, and no answer ends the program 7052 (a made-up empty
   answer could make FIND give up wrongly).
Spec 11 §4 amended; design: Tank Logo LLD §29, AI engine LLD §29, bridge LLD R35 (drafts next).

## 275. Spec 11 Part 2 LLD drafts and their builder check (2026-12-07)
1. Drafts: Tank Logo LLD §29 (the one table of the words, `ENDED`, `LOOKFOR`, lists from the engine), bridge LLD R35
   (the wire), AI engine LLD §29 (the run's memory `RunBook`, the questions, the five moves).
2. **Builder check (Opus): 5 critical, 14 important, 9 minor - all taken in.** The main ones: the fixed list buffer
   held 32 tokens but 6 glimpses need 50 (now 64); the engine's frames must stay under 200 B inbound; the bridge's
   question window was a fixed 300 ms (now a deadline per question: 1 s for map questions); `AREA` never reached the
   engine between moves (now `skill_area`, centred on the engine's pose - one frame); everything Logo runs on the
   link task, not the worker; new skills go before the game words in `SkillKind`; the sonar's stop of a new move
   comes from the bridge, not the engine; questions must not change the search (`pick` / `commit`); questions run
   off the engine's loop; `RULEOUT` and a failed `CHECK` must not count a try twice (`CHECK` rules nothing out).
3. **For the owner:** a person near a new move outside game mode (Tank Logo LLD §29.8, AI engine LLD §29.5).
4. **A person near a new move - option A (owner 2026-12-07, "A"):** outside game mode, `GOTO`, `GOTO.NEAR`,
   `GOTO.FOR` and `APPROACH` stop before coming within 30 cm of a person the engine sees and end `ENDED` `"person`;
   no seeing test is needed (a false sighting only stops the tank); `BLOCKED?` stays the sonar's. (B was: no person
   rule outside the games, as today's FIND.)
5. **Approved (owner 2026-12-07, "yes approved"):** Tank Logo LLD §29, bridge LLD R35, AI engine LLD §29. The plan
   (Plan N11, the engine words) comes next, on branch `plan-s11-engine-words`.
6. **Plan N11 drafted** (`docs/superpowers/plans/2026-12-07-plan-n11-engine-words.md`, branch `plan-s11-engine-words`):
   10 tasks - the words and the checker, the bridge's wire, compiling, running (`ENDED`, settings, list answers, the
   run frame), the engine's run frame and `RunBook`, the search memory moved, the questions, the moves (two tasks),
   then timing under load, the saved programs' names and the tank checks. The driving tilt's one home is the engine's
   `DRIVE_TILT_DEG` (not `calibration.yaml`, LLD corrected). Waiting for the owner's review.
7. **Plan N11 approved (owner 2026-12-07, "yes"):** native execution, one Opus final review.

## 276. Plan N11 built: the engine words (2026-12-07; tank checks pending)
1. **Built** on `plan-s11-engine-words` (Tasks 1-9, the timing tool of Task 10): the words and checker, the wire,
   compiling and running (`ENDED`, `LOOKFOR`, list answers, the run frame), the engine's `RunBook`, the questions,
   and the moves `GOTO` / `GOTO.NEAR` / `GOTO.FOR` / `APPROACH` / `SPIN` / `LOOKSTILL` / `CHECK` with the person rule.
   As built: Tank Logo LLD §29.9, bridge LLD R35.5, AI engine LLD §29.8. Engine suite 1209 passed; bridge host tests
   1134+ passed.
2. **For the owner to know:**
   - `APPROACH` stops where the chase stops: up to ~12 cm short when it curves in (simulator). The floor check measures it.
   - `CHECK` does not drive and says TRUE only from near, so a program uses `GOTO.NEAR` first (§277.1: within
     50 cm of the lens; the library uses 45).
   - With one memory per run, a second `FIND ball` in the same run may end 7050 sooner (it starts from what the first
     looked at).
   - `RULEOUT` marks a remembered thing gone the first two times at a spot, not from the third (our reading of Z9).
   - `EMPTY?` of a word is still 7012: "no move yet" is `ENDED = "`.
3. **The final review's fixes (2026-12-07), all of them, each with a test that failed first:**
   - A question copies the run's memory between the running word's ticks (one lock, held while the skill ticks), so
     a `WANDER` with a LAUNCHed part asking questions can no longer end the engine's session; a question that breaks
     answers `stale` and the session goes on.
   - The bridge ends the run at once with the engine's code when a *question* fails (`MAYBES "zebra` → 7053), not
     with 7052 a second later.
   - Questions are answered beside the engine's message reader, so a word started right after a slow question
     drives at once.
   - `AREA` before the first pose is kept and centred on the next pose (it was dropped).
   - Smaller: list answers are clamped to ±1 000 000 cm like number answers; a bad list answer gets `nack
     BAD_FIELD`; a spot's ±1000 cm range is checked after rounding; `messages.jsonl` stays open for the session;
     `BLOCKED?` means "the move ended blocked" - the sonar's stop or the engine's own (comment fixed to match the
     LLD).
4. **Still to do, one by one with the owner:** the saved programs' names against the new reserved words, OTA flash,
   `ask_time.py` (quiet and busy laptop), the stand check, the owner's floor checks; then the merge question.

5. **Tank checks (2026-12-13, the tank on the floor, run from `/logo`; the helper from this branch, recording):**
   - **Saved programs:** `escape_game`, `follow_game`, `test_save` use none of the new words. **OTA flash** OK.
   - **`ask_time.py asks`** (50 each): quiet laptop (load ~2) worst p90 **284 ms**, max 464 ms; busy (8 `yes`
     burners on 8 cores, load to 16) worst p90 **336 ms**, max 441 ms - well under `kMapAskMs` 1000.
   - **Still words:** `SAY POS` `0 0`, `UNSEEN` `25 35`, `EDGES` `[-5 5] [25 35]`, `LOOKSTILL 45 1` FALSE (no
     ball out), `ENDED` empty before a move. Pass.
   - **`GOTO [0 100]` + STOP** after ~1.5 s: 7040 "Stopped by you." Pass.
   - **`AREA 2  LAUNCH [REPEAT 20 [SAY EDGES]]  GOTO.FOR [0 100] 10`:** EDGES answered ~4 / s while driving; drive
     ticks median 88 ms, longest **174 ms** (< 300 ms). Pass. Ended `done` at `1 88`.
   - **Found, for the owner:** (a) **`SPIN 90` at a program's start ends `no_room` at once** - `can_spin` wants the
     whole sweep over seen floor, and beside / behind is never seen at a start, so a fresh `SPIN` can never turn.
     (b) **`GOTO` stops ~12 cm short** (`GOTO [0 30]` ended at `0 18`, `GOTO.FOR [0 100]` at `1 88`): it ends on
     SETXY's `POINT_DONE_M` 0.15 (centre within 15 cm), plus ~3 cm coast. (c) One RUN of `SPIN 90` showed two runs
     on the bridge (22, 23, 11 s apart) - to check whether a second device pressed RUN.

## 277. Spec 11 Part 3 design starts: four decisions (owner 2026-12-08)
Reading the words for the library (Part 3) showed two N11 words breaking their own LLD and four memory gaps.
1. **Near is measured from the lens, for every word (owner: "Both from the lens").** `GOTO.NEAR` stopped when the
   lens was 50 cm from the spot (the centre ~58.5 cm), but `CHECK` counted pictures only with the centre within
   55 cm, so "GOTO.NEAR 50, then CHECK" answered FALSE. Now `CHECK` counts pictures taken with the lens within
   **50 cm** of the spot (~3 cm looser than Z9's centre rule); the library goes `GOTO.NEAR :spot 45` first. Fixed on
   `plan-s11-engine-words`, with a failing test first, before its tank checks. (§276.2's "GOTO.NEAR spot 50 first"
   would have failed.)
2. **Compared in simulated rooms, then on the floor (owner: "Simulated rooms"; amends Spec 11 §6).** The replay
   feeds back recorded inputs and stops at the first different decision, so it cannot judge a FIND that drives
   differently. Instead: the test simulator (rooms with boxes, walls and a ball) becomes a sim mode of the engine,
   the tank's own Logo runner is built for the laptop and talks to it as the tank does, and the old FIND and the
   Logo FIND run from the same starts in the same rooms: found or not, time (+20 %), no touches. Then the floor
   checks as planned. One Logo (§271.6) stays. Its own plan.
3. **A developer switch until the replacement (owner: "A developer switch").** A tank setting, off by default: when
   on, `FIND` / `WANDER` / `EXPLORE` in any program (the lessons too) run the Logo library. Deleted with the old
   skills.
4. **The engine keeps the memory (owner: "Fix them in the engine", Spec 11 §4.1).**
   - On `plan-s11-engine-words` (N11 bugs: its LLD promises Z9's rules): `MISSED` rules a maybe out after its third
     try (`CHECK_TRIES` 3; a remembered thing is not marked gone).
   - In Part 3's plan: moves record where the tank has been (so `WANDERSPOT` picks somewhere new) and the edges they
     reach (so `EDGES` stops offering them); `SPIN` keeps the sightings taken while turning; `APPROACH` can close in
     on a dim thing `CHECK` confirmed.
5. **For the owner to know:** a Logo FIND is bounded by the run's 300 s limit (7041); the engine's FIND has none.
6. **The two N11 fixes are in** (`CHECK_LENS_M` 0.50 in `moves.py`, `RunBook.missed` with `CHECK_TRIES`), each with a
   test that failed first. The suite ran at load ~50: three speed tests failed (the known load-timed ones); they are
   re-run on a quiet laptop before the merge.

## 278. Spec 11 Part 3 LLD drafts (2026-12-08)
Drafts: Tank Logo LLD §31 (the library: its source and reader rules, compiled once at boot and kept beside the
child's program with the child's own limits, the preview, `FAIL` / `FIND?`, listed on `/logo`), AI engine LLD §31
(the memory the moves keep on one run clock, the sim mode and the comparison set), bridge LLD R37 (the developer
switch, the Logo runner on the laptop). A builder check comes next, then the owner's review.
My calls in them (the owner may object): `FAIL` in a child's program is its own error 7069, not 7008; `FIND?` needs
the switch until the replacement (7070); the library hands a reason word back through `OUTPUT` (no globals); "seen
only outside the area" is decided by the library from `WHERE` / `INAREA?` at a failed edge check; the sim runs in
real time; the laptop runner talks JSON lines and a small Python helper serves its WebSocket.
## 279. The tank's source archive leaves out the tests (owner 2026-12-08)
1. **Found by the Part 3 builder check:** the archive was already **49 KB over** its partition (2 015 429 B against
   1 966 016 B, measured as `pack_source.py` does: `git archive --format=tar HEAD`, `gzip.compress(level 9,
   mtime 0)`), so the bridge build - and N11's OTA flash - would have failed. Bridge LLD R35.5's "~3 KB left" was
   stale (the docs grew since).
2. **Owner: "Leave out the tests".** `ai-engine/tests/**` and `firmware/esp32/test/**` are `export-ignore` (they stay
   in git; on the tank they were of no use without a laptop and git). Measured the same way at `plan-s11-engine-words`
   after the change: **1 681 806 B, 284 210 B left.**
3. The rest of the Part 3 builder check's answers (owner 2026-12-08):
   - **A sonar stop during the Logo FIND ends 7024, like today** ("End 7024, like today"): the comparison stays
     like-for-like; trying elsewhere is a later improvement.
   - **A new word `OUTSIDE? "thing`** ("New word OUTSIDE?"): TRUE when the thing was seen this run only outside the
     play area; the engine remembers it (the engine keeps the memory). The library ends 7054 with it.
   - **The sim runs in real time** ("Real time, ~5 h"): a full comparison takes up to ~5 h unattended; runs are
     compared by result, time and touches, not step by step.

## 280. Spec 11 Part 3: the builder check, taken in (2026-12-08)
1. **Builder check (Opus): 5 critical, 20 important, 15 minor** - all taken into Tank Logo LLD §31, AI engine LLD §31,
   bridge LLD R37. The critical ones:
   - the sim would have ended every move 7052: the engine there kept no `skill_drive` going, and the runner's real
     lease has a 300 ms deadman - now the sim driver sends the frames as on the tank *and* steps the simulated tank
     (the deadman stays on);
   - the library as a program prefix would have started every run on the library's own `HALT` - now the library has
     no main program and the child's program starts at `main_entry`;
   - seeding the parser with the library's procedures would have broken the parser and the checker - now a child's
     program is read and checked alone, as today, and only the compiler adds the library (offsetting the child's
     procedure numbers);
   - the give-up rule waited for `GLIMPSES` to empty, which it never does - now it is today's (glimpses not
     counted);
   - "seen only outside the area" could not be told - now `OUTSIDE?` (owner §279.3).
2. Other changes from it: the library is compiled without line marks (the `/logo` marker, STEP and errors stay on the
   child's FIND line); `FAIL` is its own effect carrying the thing; `FAIL 7024` keeps today's `BLOCKED?` rule; a
   library word restores `ENDED` and `LOOKFOR`; every loop is a tail call; a lost chase is ruled out, never 7051
   (today's FIND never ends 7051 - Spec 11 §5's "7051" was wrong); after a `LOOKSTILL` TRUE the library asks `WHERE`
   before chasing; the switch goes through `calib`; the laptop runner reuses the tests' wiring and talks JSON lines
   with an fd; the sim sends the runner its heading, sonar and position, and brakes at the stop distance; `--sim`
   refuses a non-loopback host; the engine fixes use the clock the words already share (no new clock), mark edges
   from the move's own target, pace glimpse ends to one per 3 s and skip the camera-ahead before `LOOKSTILL` /
   `CHECK`.
3. **My calls (the owner may object):** no button confirm for the developer switch; 7069 / 7070 as in §278; the
   check's own time cap (15 s + 10 s/m) is not reproduced (the route's 3 s stuck rule covers it); `SPIN` `"no_room`
   skips the turn where today's curves round - both measured in the sim.
4. **For the owner at the replacement:** whether the library words keep today's "no depth, no FIND / EXPLORE" refusal.

## 281. The sim is built, for later too (owner 2026-12-08)
Asked what the sim is for (the side-by-side test of today's FIND and the Logo FIND: the replay cannot judge a
search that drives differently, and the floor alone is slow and hard to repeat) and whether to drop it for floor
checks only: **owner: "no develop the sim it will be useful later".** The sim (AI engine LLD §31.4, bridge LLD R37.2)
is built as designed; besides the comparison it is meant for later work without the tank (a child's own `MYFIND`,
changes to the library, "talk to it" programs). It does not replace the floor checks.

## 282. Spec 11 Part 3 LLDs approved; the sim's plan first (owner 2026-12-08, "yes")
Tank Logo LLD §31, AI engine LLD §31 and bridge LLD R37 are approved. Two plans, the sim first: (1) the sim - the
tank's Logo runner built for the laptop, the engine's sim mode with room files, the comparison tool, checked with
today's FIND; (2) the library - the engine's memory fixes and `OUTSIDE?`, the library compiled beside the child's
program, the developer switch, tuning the Logo FIND in the sim until it passes.

## 283. N11 tank check: SPIN over unseen floor, GOTO's finish within 5 cm (owner 2026-12-13, "1 a, 2a")
Found on the floor (§276.5): a fresh `SPIN 90` ended `no_room` at once, and `GOTO` stopped ~12 cm short.
1. **`SPIN` may sweep unseen floor (owner: option a).** `SpinMove` asked `can_spin` with `seen=True`, so the whole
   sweep had to be over floor the camera had seen; beside and behind are never seen at a program's start, so a
   `SPIN` there could never turn (and the Logo FIND's look round would hit the same). Now `SpinMove` asks with
   `seen=False`, as ESCAPE's run turns (§254): things on the map still refuse the turn (`no_room`), unseen floor
   does not. The sonar and the bridge's stops stay as they are. A wall beside the tank that no one has seen yet
   can be touched by a corner in the turn - the play tolerance the owner chose for ESCAPE too.
2. **`GOTO` finishes within ~5 cm (owner: option a).** `GOTO` used SETXY's finish (`POINT_DONE_M` 0.15: the centre
   within 15 cm) and the tank coasts on ~3 cm, so `GOTO [0 30]` ended at `0 18`. Now `GOTO` and `GOTO.FOR` (not
   `GOTO.NEAR`, which ends on the lens's distance, and not `SETXY`) end `done` when the spot is no more than
   **3 cm ahead** (the coast) and **within 5 cm beside**, or when the tank has **passed** it while within 15 cm
   of it (it never turns back for a few cm). The last 0.5 m is at the slow speed as today. AI engine LLD §29.10, Tank Logo
   LLD §29.2. The floor check measures where it ends.
3. **Floor re-check (2026-12-13, helper with the fix, recording `n11-floor-2`):** `SPIN 90` from a fresh start now
   turns and ends `done` (it was `no_room`); it overshoots: the strip's heading 327° → 228° (~99°), Logo's
   `HEADING` 106.46 - to look at (the 5° done band plus the coast at 65 °/s). `GOTO [0 30]` ends `done` at
   **`0 30`** (it was `0 18`).
4. **Second re-check (helper restarted, recording `n11-floor-3`):** `SPIN 90` `done`, turned ~103° (strip 229° →
   126°, `HEADING` 102.93) - the same overshoot, still to decide; `GOTO [0 30]` `done` at **`1 31`**.
5. **`SPIN` stops early by its coast (owner 2026-12-13, "yes").** The logs: `SPIN 90` sent its stop at 91.2° and
   85.2° turned and ended at ~106° / ~103° - **15-18° of coast**, turning at a measured ~75-85 °/s (not the 65 °/s
   asked) with ~0.13 s between ticks. Like the bridge's turns (R18, a learned coast), `SpinMove` now stops when
   `turned + rate × SPIN_COAST_S >= |deg|`, with `rate` the turn rate measured over the last ~0.2 s and
   `SPIN_COAST_S` **0.2 s** (fixed, from these two runs; ~16° at 80 °/s). A short spin that never gets up to speed
   coasts less and stops later, so no angle is cut too soon. The floor check measures where it lands.
6. **Floor check of the coast stop (recording `n11-floor-4`, after a WAIT 1 to let it settle):** `SPIN 90` →
   `HEADING` **94.91** (strip 123° → 28°), `SPIN -90` → **-94.04**, then `SPIN 45` → **-41.47** (52.6° turned).
   90° turns now land 4-5° over (were 13-16°); a 45° turn 7.6° over (its rate is measured later in a short turn).
   Engine suite 1231 passed.
7. **Owner (2026-12-13, "yes"): the SPIN result is accepted** as play tolerance (90° turns 4-5° over, 45° ~8°); on
   to the floor checks with the ball and a person.
8. **Floor checks with the ball (Plan N11 Task 10 Step 5, recording `n11-floor-4`):**
   - `AREA 2  LOOKFOR "ball  GOTO [0 150]`: the ball was already in view, so the move ended **`seen`** at once
     (`POS 0 0`); `WHERE "ball` `-67 123`. (The "seen on the way" case was not set up separately.)
   - `GOTO.NEAR [-67 123] 50`: `done` at `-38 80` (centre ~52 cm, lens ~44 cm from the spot); **`CHECK "ball` TRUE**;
     `REMEMBER "ball` `-78 140` (the closer sighting).
   - `APPROACH "ball 30`: `done` at `3 31` with the ball at `11 69` - the lens **~30 cm** from the ball (sonar 26 cm
     from the front).
9. **Floor check d (2026-12-13, run via Playwright, recording `n11-floor-4/word-8-1050`): a person steps in front of a moving `GOTO`.** `AREA 2  GOTO [0 150]  SAY ENDED  SAY POS` said **`person`** at `27 64` after 5.7 s. The owner stepped in about 3.7 s into the run; the person was first seen 0.99 m from the tank's front at 69° to the side, then 0.5-0.65 m as the route turned towards the spot. The move ended on the tick the estimate (measured from the front edge, pessimistic) reached **0.30 m**; the tank was creeping at 18 cm/s and stopped in that tick, so the last 10 cm (0.40 → 0.30 m in one picture) was the person stepping closer, not the tank. Pass: the moves' person rule (§275.4) held. Seen on the way: the route bent away from the straight line from the start (a 60° turn right, then a curve back left), round cost already on the map from the earlier runs in the same session; that is the planner's normal detour, not a fault of this check. **Why (from the log):** the start map still held the ball's marks from check c (blocked cells 35 cm left of the straight line, at (1.15-1.35, 1.20-1.45) m, beside the remembered ball at (1.10, 1.15)); the ball had been moved, but a mark stays until the camera sees that floor empty again, and routes keep about 40 cm from blocked cells (`near_c_m`), so the route ran along y 0.75 m; its first leg was 70° right, so the tank spun first (over 35°). **Owner (2026-12-13): "that is fine, that is also what is thought, and it's good."**
10. **Plan N11 tank checks done (2026-12-13).** Saved programs clear of the new names; bridge flashed by OTA; map answers p90 ≤ 336 ms busy (limit 1000), drive gaps ≤ 174 ms (limit 300); the questions, `LOOKSTILL`, STOP 7040 pass; `SPIN` and `GOTO` changed on the floor (items 1-7: SPIN over unseen floor, stopping early by its coast, 4-5° over on 90°, accepted; GOTO / GOTO.FOR within ~1 cm); the ball checks (item 8) and the person check (item 9) pass. Not checked separately: a ball that comes into view part way along a `GOTO` (the ball was in view from the start). Open: one RUN press showed as two bridge runs (22 and 23, 11 s apart, item §276.5), not yet explained.

## 284. Plan N11 final review: three fixes before the merge (2026-12-13, owner: "review and merge")
A code review of the N11 commits (`plan-n10-lists..plan-s11-engine-words`) found three bugs; each fixed with a test that failed first:
1. **Glimpses piled up between words.** Since the goal follows `LOOKFOR` (§276), every picture between words added the thing's glimpses to the list the next word's first tick gets, and an idle engine's list grew without end; a `GOTO` after `LOOKFOR "ball  RIGHT 90` ended `glimpse` at once. Now between a run's words the glimpses go to the run's book only (as before), and `World.start_word()` starts each word with none.
2. **A run the engine missed lost its `AREA`.** `AREA` now travels once (`skill_area`); an engine that connected mid-run never got it (nor `skill_run`), and `FIND` / `WANDER` / `EXPLORE` then searched with no play area. Now those words of a run the engine doesn't have end `no_frame` (7064), like the frame words; a word with no run (the old callers) is unchanged.
3. **`GOTO` could end `seen` on a sighting from before it started.** The goal's fix lasts between words, so a fix up to 3 s old ended the move on its first tick. Now only a sighting since the move started counts (a thing in view still ends it within a picture, as floor check a).
Engine suite on the result: 1234 passed; ruff and pyright clean.

## 285. Whole-code review: SOLID, structure, efficiency (owner 2026-12-14)
Owner: "do a deep review of the code and check SOLID violations and efficiency and optimization." Four read-only reviewers (engine domain; engine app / adapters; bridge + web; Uno + generators + tools), main at `4f0449c`; the report is `docs/reviews/2026-12-14-solid-efficiency-review.md`. Headlines: three engine behaviour bugs (FOLLOW's speed drops on every replan; the game skills ramp on a fixed 0.1 s; ESCAPE / FOLLOW drive their route without the play area); the Uno Lite over its own size budget with no gate in the build (six measured fixes bring it 1 176 B under); drive ticks 2.7× faster by vectorising the footprint cost (same paths); the home save on the event loop; ~50 KB of the bridge's internal RAM movable to PSRAM; `RoamSkill`, `ServeApp`, `link_task.cpp` and `CommandRouter` grown past their designs. Nothing changed yet: the owner picks what to do.

## 286. Review fixes: the game skills' bugs, the Uno back under budget, the PID range (owner 2026-12-14: "yes")
From the whole-code review (§285, `docs/reviews/2026-12-14-solid-efficiency-review.md`), branch `fix-review-bugs`, each with a test that failed first where a test can reach it:
1. **B1 FOLLOW keeps its speed on a replan:** the new route starts from the current command and keeps the progress watch and ways out (was: from STOP - the 30 → 18 cm/s sawtooth, the rest of §247's "jerky"; a wedged FOLLOW never began its ways out).
2. **B2 the game skills ramp by the real time between ticks** (clamped at `MAX_TICK_S`), not a fixed 0.1 s: ESCAPE's back-off now accelerates at the owner's 25 cm/s² (§263) at any picture rate.
3. **B3 ESCAPE and FOLLOW drive their routes inside the play area:** the run's area goes to the route they build (`area_of`), so its cost map is the run's (LLD §28.3).
4. **B4 the Uno Lite back under budget:** 31 602 → **30 434 B flash**, 1 564 → **1 494 B static RAM** (limits 30 720 / 1 536; Uno Lite LLD §24); every build now runs the size gate and fails over it. The six savings change no defaults or safety rules; the Uno-only direct Timer0 PWM keeps `analogWrite`'s off-state (pin disconnected and low at 0). **Needs a stand check after the USB flash** (both tracks both ways, stop, STOP) - the motor output path changed.
5. **B5 `pid_rate_kp` / `pid_heading_kp` max 60 000** in `settings.yaml` (was 100 000; the Lite keeps them in 16 bits and refused more): the bridge's settings page now offers what the Uno takes. Takes effect on the bridge at its next flash.
Not changed: the Mega's PWM (`analogWrite`, its D5 / D6 are on other timers).

## 287. Quicker drive ticks, the home saved off the event loop (owner 2026-12-14: "yes", review E-E1 / E-E2 / E-E3)
1. **The fan's readings along a move, all poses at once** (`Footprint.world_all`; `highest_cost`, `mean_cost` and `turn_ok`'s seen-floor check on one (poses × outline points) array instead of a Python loop per pose / point). A test compares them with the old pose-by-pose code on 150 random moves over a marked, partly unseen map: the same numbers and the same yes / no to every turn. Sim (60 s, the same laptop, load ~5): **wander tick mean 14.2 → 5.1 ms, explore 11.5 → 5.4 ms; paths identical (13.2 m, 10.7 m)**.
2. **The home is written in a worker thread during a session:** the home is made on the loop (a copy), then compressed and `fsync`ed by one writer task; a newer home waiting replaces an older one, so the file ends as the newest. Was: 7-35 ms on the event loop, in the `skill_run` handler just before the first word's lease frames (deadman 300 ms), stalling telemetry and the game's person stream. The session's last save, when the helper stops, waits for a write in flight and stays where it was.

## 288. All the review's remaining items, then one tank test (owner 2026-12-14: "first finish all the fix then we will test in one go")
The rest of `docs/reviews/2026-12-14-solid-efficiency-review.md` (after §286-§287) is built now, before any tank check; the owner's word stands for the plan of each structural item (normally design first). Four builders, one branch each off `fix-review-bugs`, merged back into it: **engine domain** (E-E5, E-E6, E-E8, S-E1, S-E2, S-E8), **engine app** (E-E4, E-E7, E-E9, S-E3..S-E7, S-E9), **bridge + web** (S-B1..S-B5, E-B1..E-B6, S-W1), **Uno + protocol + tools** (U7..U10, the `setFast` copy). Rules for all: behaviour unchanged unless the item is a bug; no wire-protocol change; no safety feature weakened; the Uno stays under its size gate; every suite green; nothing flashed. Then one tank test of the whole branch: the Uno by USB (stand), the bridge by OTA, the floor.

## 289. The review's remaining items built (2026-12-14, the four branches merged into `fix-review-bugs`)
Per `docs/reviews/2026-12-14-solid-efficiency-review.md`; everything below is on `fix-review-bugs`, none of it tank-checked yet (one tank test for all, §288).
1. **Engine domain** (`review-engine-domain`): sonar arcs in one pass (3.9 m echo 4.2 → 0.7 ms, same cells); wander's reach check a connected component (6.6 → 0.08 ms, same cells); cost maps, route grids and the frontier shared while the map's layers are unchanged (compared by content, no version counter to forget; 1.1 → 0.09 ms a tick standing still); `RoutePlanner` without hidden state; one `SkillClock` (dt, stale rule, ramp) for roam / chase / moves / games; `Planner.slowed()` / `with_lim()` copying every setting (the chase's slow planner now keeps spin_from_deg / blind_spin / unknown_slows - no effect today, every planner is built with the defaults); two pan-step names; **`RouteFollower`** for SETXY, GOTO, FOLLOW and ESCAPE (with `retarget()`), no reach-ins left - **partly**: WANDER / EXPLORE / FIND still drive with their own copy (a waypoint mode is the next step, after the tank test); lens tables per calibration (no global caches), the map's drawing in `map_view.py`, `Phase` / `RoamState` enums, neutral settings types, shared constants, `goals.frontier` public. Checked by recording every skill tick of 255 tests before and after each change: identical. **Kept on purpose, for the owner to decide:** GOTO still puts every glimpse into the run's book (LOOKFOR or not), and a LOOKFOR thing seen outside the play area still adds an edge candidate.
2. **Engine app** (`review-engine-app`): the decisions log writes a layer only when it changed (`same` / `flip` / a keyframe every 100 ticks): **~17.5 → ~1 KB a tick** on real recordings, replay identical, old logs read; the /ai feed's JPEG made only when a page takes it (1.33 → 0.02 ms in the picture step); RoomFeed snapshots only when due; the person stream wakes on events (0 wake-ups a second with no game, ≥ 10 Hz in a game, R34.2 kept); `domain/see.py`, `adapters/jpeg.py`, `app/paths.py`, `app/home.py`, `app/words.py` (one factory, one log head for cq-drive and serve; no `drive` ↔ `serve` cycle, World imports no CLI); the **`WORDS` table** of `WordSpec` rows (a new word is one row); `SkillOut.found`, `World.start_word / end_word / load_home`; **ServeApp split** into `WordSession`, `Asker` (+ `Notes`), `HomeKeeper`, `PageHub` (serve.py 841 → 456 lines); one `SEEN_S`, one `TickSink`. **Skipped: S-E6** (Perception owning its loop) - it changes when pictures reach the World against the runner's 200 ms tick and the lease's 300 ms deadman, and can't be checked without the tank. **Behaviour changes:** the live memory is pruned at each home save like the saved copy (newest 5 per word); the ROOM map can go out up to 0.5 s later; the person estimate goes out right after its picture (was within a 20 ms poll).
3. **Bridge + web** (`review-bridge`): **internal static RAM 122 236 → 78 620 B** (the log, replies, SkillHub, the router in PSRAM; the out queues → one 24 KB PSRAM byte ring); memory and stack high-water in the status log and a new `mem` key in `/info`; a kind-only STOP pre-check (never misses a STOP: unreadable counts as maybe); one `tds` per frame; list chunks of ~1 KB; **ETag / 304** for the pages (`no-cache` kept); `GameController` owns the game's rules (blocked → done, stall → caught, caught / ask-back), `ClientLifecycle` the close fan-out (link_task.cpp 395 → 377 lines); `MotionController` owns its calibration (a gyro scale outside 9000-11000 is no longer saved; the page already refused it); `SkillServerController`; SkillHub as `ThingsStore` + `DriveLease` + `AskSlot`; `logo/wire_types.h` breaks the core ↔ logo include loop; /logo and /ai drawing (rAF, cached colours, one frame in flight, the ROOM cells offscreen, `driven` thinned); one battery curve / WiFi mapping (`vitals.js`); the page budget policy written in `pack_web.py`. **Behaviour change:** all outgoing messages in one order (a big reply no longer overtakes earlier small ones; per client as before). **Stopped: S-B4** (one generated descriptor per engine word) after its guard: a golden host test pins every word's wire JSON and Logo text; the table itself needs a schema in `words.yaml` (the wire is irregular: `run` on some words, `place` vs `to`, seconds vs `ms`, `to` vs `at`) - a language-spec design, later.
4. **Uno + protocol + tools** (`review-uno`): protogen emits each frame's `kAck` / `frameAcked()`, used by both firmwares; one `FrameTx<Link>` send helper for the Lite and the Mega (room checked before a seq is spent); the Lite's frames as one PROGMEM route table; **the Lite's drive pipeline (`driveStepLite`) host-tested** in its safety order (latch → ramp reset → caps; 8 tests that fail if the order changes); fewer 32-bit divisions (each checked against the old maths); one `setFast`; tools: `bridge_echo`'s client on `websockets` (answers pings), a public `logo.check`, logogen in UTF-8. **Uno: 30 512 / 30 720 B flash, 1 500 / 1 536 B RAM.** Skipped: a shared write/check loop for the two generators (separate packages, ~15 lines).

## 290. The last five review items now too (owner 2026-12-14: "why they need to wait for the test?")
No reason to wait: built now, checked in the same one tank test. (1) S-E1's rest: a waypoint mode on `RouteFollower` so WANDER / EXPLORE / FIND drive through it; (2) S-E6: Perception owns its loop (its timing against the 300 ms deadman is checked on the tank); (3) S-B4: one generated descriptor per engine word from a schema in `logo/spec/words.yaml` (the lead's design, recorded with it; the golden wire test proves the bytes unchanged); (4) the HTML pages in the size check; (5) one write/check loop for protogen and logogen. Two builders: engine (1, 2) and bridge / generators (3, 4, 5).
1. **Built (2026-12-15).** Each item merged as its own merge commit into `fix-review-bugs` (S-E6 alone in `1a14dd5`, revertable with `git revert -m1` if the floor run shows holds). The last state that passed every suite before §290 is `db2a767`.
   - **S-E1 rest (`ee78195`):** WANDER / EXPLORE / FIND drive through a waypoint `RouteFollower` (no finish, no patience, no no-route timer; a new waypoint keeps the pan, clock and stand); RoamSkill's copy of the drive is gone, its cmd / state / route / dest are its follower's; SETXY takes a follower built by the caller (17 → 13 constructor parameters). Every skill tick of 261 tests (32 459 ticks) identical before and after.
   - **S-E6 (`1a14dd5`):** Perception runs its own picture loop; `world.on_picture` / `apply` run under the skill's tick lock, taken by polling on the event loop (a thread waiting on the loop's behalf would hang it - pinned by a test). **Rule: the tick lock is only held by a worker thread that lets go by itself, or by event-loop code that doesn't await.** Drive-frame gaps on a fake bridge with real pictures: median 84 ms, max ≤ 112 ms (before: max up to 158 ms with questions); none over 300 ms. Behaviour: the next picture is worked on while the skill ticks; cq-map / cq-objects get the newest picture (a slow reader skips some). **Re-measure the drive-frame gaps on the floor during a GOTO.**
   - **S-B4 (`254cba3`, with S-W1 and U10):** each engine word's wire details once, in `words.yaml`'s `wire:` blocks (Tank Logo LLD §29.10 - **the lead's schema, for the owner to veto**); logogen emits the table and the bridge's 4 hand-kept copies are gone; wire bytes unchanged (the golden test); bridge flash −1 KB. A test checks the engine's `WORDS` against `words.yaml` (it found `run_ready` named unlike the wire's `run`: harmless, rename later).
   - **S-W1 rest:** web `*.html|js|css` under `size_check.py`'s line rule (400 lines; logo 780, ai 920, basic_drive 980, settings 1050 from today's sizes); the manifest gets a 384 B gzip budget.
   - **U10 rest:** `tools/gencheck` holds the one write / check loop both generators use (output byte-identical).

## 291. A second review of `fix-review-bugs` (owner 2026-12-15: "so do one more reviwe")
Three fresh read-only reviewers over the whole branch against main (engine; bridge + web; Uno + protocol + tools). **Nothing serious:** no safety path weaker (STOP, deadman, lease, caught / keep-away, engine-lost, game keep-out, obstacle brake, envelope, latch all as on main), every engine word's wire JSON checked by hand (28 match), the Uno's PWM at 0 disconnects the output like `analogWrite(0)`, routing and acks match main frame by frame. Found and fixed (each with a test that failed first where it is behaviour):
1. **A picture error between words failed the next word** (`stale`, 7064): Perception kept it for the next reader. `Perception.begin()` (a run starts) drops an error already waiting; one during the word still ends it.
2. **A replay could differ from the live run:** a cost map with a thing's marks set aside was kept across ticks under its 1 cm key but built from the first tick's exact centre. Now built from the rounded centre, so live and replay agree (≤ 5 mm).
3. **A second Ctrl-C skipped the home's final save** while it waited for a write in flight: the final save now always runs, then the cancel goes on.
4. Small: `/ai` closes the camera picture of a frame that fails to read; `inPsram` stops plainly if boot memory runs out (was a null object); a wrong comment (event log); the Uno size gate prints one line; Perception's `guard` docstring (telemetry is still unguarded, as on main).
**Left as they are (noted):** the one outgoing ring has no room reserved for big replies - a stalled client can make a Log-tab / tank reply drop (counted, the page asks again; STOP is not on this path); a dropped word's home save can wait milliseconds for the orphaned tick; the ROOM map can go out up to 0.5 s later; cq-objects' viewer can pair a picture with the next one's boxes; Uno static RAM 1 500 / 1 536 B (the next RAM addition hits the gate); `frameUse` / `needsAck` only used by tests; SkillHub mostly forwards; the game hooks stored twice; RoamSkill keeps its state words in its follower's `phase`. **Check at the tank test:** `tools/smoke` `bridge_echo.py ws` against the real bridge (the new client).

## 292. The combined tank test, part 1 (2026-12-16), and GOTO turns round over unseen floor

`yantra` was off the network, so the Uno's new firmware is not flashed yet (the new bridge works with the old Uno: nothing changed on the wire). The bridge (`df6ffe4`) went on over WiFi; the helper ran from `fix-review-bugs`, recording `review-floor-1..3`.

1. **Bridge checks pass.** Every page 200 at its packed size and **304** on a reload (ETag); `mem` in `/info` (121 KB internal free, 77 KB largest block, 6.9 MB PSRAM free, every task's stack with room); `tools/smoke/bridge_echo.py ws` against the real bridge: welcome, pong, tf 10.2 Hz, STOP acked, a bad command refused, port 3333 closed.
2. **Floor:** `SPIN 90` ended at `HEADING` 90.7 and 90.56 (the §283.5 coast stop); `GOTO [0 30]` ended `done` at `0 30`; `GOTO.FOR [0 100] 10` with `LAUNCH [REPEAT 20 [SAY EDGES]]` ended `done` at `-1 99`; drive ticks median 73-81 ms, longest 204 ms.
3. **One 7052 (the first GOTO after a SPIN):** a 447 ms hole in what the laptop received. The bridge's own stamps run every 20 ms through it (it sent on time; the messages arrived together, late), and the engine still ticked inside it. Not reproduced: a second watcher for 2 min saw no gap over 250 ms, the ping none over 150 ms; `PYTHONASYNCIODEBUG=1` showed loop steps of at most 0.24 s (the bridge link reading a burst). **An A/B build without S-E6** (Perception's own loop, branch `ab-no-se6`, not merged) had a longer longest tick gap (338 ms) than the review branch (204-238 ms), so S-E6 stays. The engine's longest gaps sit near the 300 ms deadman on both builds (and on main: 180 ms on the N11 runs, three holes over 300 ms in 3 h) - a margin to watch, never to be fixed by raising the deadman.
4. **Found: a GOTO to a spot behind drove away first.** After `SPIN 180` (the run's frame unchanged) `GOTO [0 30]` aimed behind the tank: it drove 48 cm the wrong way in a wide curve, turned and came back (10 s, not 2); after `SPIN 90` it drove off to the side (the 7052 run). The planner turns on the spot only over seen floor, and after a spin most of the floor round the tank is unseen. Old behaviour (the rule was not touched by the review); the N11 checks always started with the spot ahead.
5. **Decision (owner 2026-12-16, "yes"): GOTO / GOTO.NEAR / GOTO.FOR turn on the spot over unseen floor too**, as SPIN does (§283.1) and ESCAPE's run: `Planner.blind()`, the same planner with `blind_spin` on; things on the map still stop the turn. SETXY and the roaming skills keep the old rule. Tests: `test_goto_turns_round_over_unseen_floor_to_a_spot_behind` (failed first with the floor's very command, `[18, 1.81]`), `test_goto_turns_round_only_where_the_map_has_room`.
6. Still to do in the combined test: the GOTO behind again on the floor, FOLLOW / ESCAPE, WANDER, FIND; the Uno flash and stand check when `yantra` is back.
7. **Floor retest (2026-12-16, `a3f6408`):** `AREA 2  SPIN 180  GOTO [0 30]` - the GOTO turned on the spot first (its first commands `[0, -65]`), never went the wrong way (x from 0 to 0.27 m), and ended `done` at `POS 0 30` in 4.9 s (was 10 s and a 48 cm loop). Ticks' longest gap 210 ms; slow loop steps 0.10-0.17 s.

## 293. FACE's camera sweep counts each look from when the camera is there (owner 2026-12-16: "forget the track fix the camera scan")

**Found on the floor (`follow_game`, recording `review-floor-4`, words 19-33):** the servo's own pan in the telemetry shows the camera never reached the right look. FACE's sweep (ahead, left 60°, right 60°, §248) counted each look's 0.6 s from the command: ahead → left took ~0.7 s of travel, so "look right" was sent 0.37 s after the camera got left, and "look ahead" 0.37 s later, before it was even back at the middle (pan 148 → ~110, never past 90). A look right needs ~1 s of travel (120°). The engine's log showed the command, not where the camera went - my first reading of it ("it looked right") was wrong.

**Also seen, left for later (owner: "forget the track"):** at the left look the tank's own track shows at the picture's bottom edge and is taken for a person (one picture, box cut by the bottom, ~15 cm ahead), which ends FACE `done` and the next FOLLOW `lost`. A tank-body mask in the pictures was proposed; not built.

**The fix:** each look of the sweep lasts `SWEEP_STILL_S` 0.4 s counted from when the camera is there: no sooner than its travel at `CAM_PAN_DPS` 120°/s (the servo's speed on the floor), and only while the pictures are still (the World's `cam_still`: a picture the gate skipped as "camera moving" resets it). Ahead 0.4 s, left 0.5 + 0.4 s, right 1.0 + 0.4 s: 2.7 s in all, inside the bridge's 3 s not-found sweep (R34.14). The blind steps after it are unchanged. Tests: `test_face_sweep_looks_count_from_when_the_camera_can_be_there`, `test_face_sweep_waits_while_the_camera_moves` (both failed first: the constants and the timing did not exist).

**Floor recheck (2026-12-16, `review-floor-5`):** the sweep now holds each look until the camera is there (the left look held until still, then "look right" sent at 1.84 s), but each FACE still ended `done` on a false person before the camera reached the right. The serve's own detector (YOLO-World, `yoloworld-s-640`) on the exact pictures (matched by capture time): `person` 0.30 / 0.27 / 0.15 (maybe) / 0.25, every box a thin strip along the bottom edge (~140-170 × 32-40 px of 640 × 480) - the tank's own track, confirmed by the owner. Read as "cut by the bottom", so ~15 cm ahead from one picture. Fixes proposed: A, a tank-body mask; B, a person box only a thin strip at the bottom edge (under ~60 px tall) is ignored. **Owner: deal with it later.**

## 294. The combined tank test, part 2: FOLLOW and ESCAPE (2026-12-16, `review-floor-5`)

The owner ran `follow_game` and `escape_game` standing straight ahead (so FACE finds them on its first look, before the left look's false person, §293). **Owner: "follow is good", "escape is running fine too".** Recorded: 16 FOLLOWs (2 `done`, 6 `lost` - most from the earlier tries ended by the track's false person, 8 ended by the program or the bridge), 3 ESCAPEs (2 `done`, 1 `no_way`); drive ticks' longest gap 262 ms (FOLLOW) and 205 ms (ESCAPE), under the 300 ms deadman; the largest speed change between ticks ~34 cm/s² (FOLLOW) and 25 cm/s² (ESCAPE).

A slip on my side: my test programs were typed into the `/logo` editor while it had `escape_game` open, so the owner's RUN first ran my `SPIN 180 / GOTO` six times ("round and round"); the saved program was never changed, and the editor was put back. From now on test programs go into a new program, never a saved one.

## 295. The combined tank test, part 3: WANDER, FIND - and why the drive commands sometimes stop (2026-12-16)

`AREA 1.5  WANDER 30  FIND "ball` from a new program (`review-floor-5`): WANDER ran its 30 s and ended `done` (`POS -36 -60`); **FIND ended 7052 after 46 s**, still driving (`[18, 1.8]`), its last tick inside a 474 ms hole in what the laptop received - the same as §292.3.

**The cause, measured:** `PYTHONASYNCIODEBUG` showed 133 slow loop steps in the session, the worst 0.20-0.38 s, nearly all a socket's `_read_ready` or a future's `_set_state` - trivial work, so the loop thread was waiting for Python's GIL, not working. A probe on the laptop (a 5 ms asyncio sleep timing its own lateness while the models run in `asyncio.to_thread`): YOLO-World's `detect` (26 ms) keeps the loop waiting 33 ms; **Depth Anything (41 ms) keeps it waiting ~100 ms**; both together (as Perception runs them) 76-85 ms at p95. CoreML's `predict` holds the GIL for its whole run, so "off the event loop" in a thread is not off it. With seeing, the tick thread and the pictures' decoding on top, the loop stalls 200-380 ms now and then - the drive frames wait with it, and past 300 ms the bridge's deadman ends the move (7052). Main runs the models the same way (A/B §292.3), so this is old, not from the review; it explains the long tails of the drive gaps on every build.

**Proposed fix (to design, owner to decide):** the models (detector, depth) in their own process - the picture in, the boxes and the depth out - so they never hold the event loop's GIL. Never by raising the 300 ms deadman.

## 296. Spec 12 measured: the models in a worker process (2026-12-16)

After the Spec 12 review (it asked for proof that the models cause the long stalls), a throwaway spike on branch
`spike-model-process` ran YOLO-World and depth in one worker process (`ProcessPoolExecutor`, spawn), switched by
`CQ_MODEL_PROCESS=1`, with a probe timing the event loop's lateness on a 5 ms sleep (30 s windows). Same tank,
same room, `AREA 2-3 / WANDER 60 / FIND "ball` on `/logo`; the laptop busy (load ~9-12, Teams / Chrome / a VM).

| | A: models in threads (today) | B: models in a worker process |
|---|---|---|
| loop lateness p50 | 0.4-0.6 ms | 0.3-0.4 ms |
| loop lateness p99 (each 30 s) | 34-40 ms | 1.9-6 ms |
| stalls over 150 ms | 3 in ~5 min (239, 483 ms) | 6 in ~12 min (max 226 ms; 4 in one window) |
| stalls over 250 ms | 1 | 0 |
| 7052 / drive-frame gaps over 250 ms | none | none |

Offline, 20 pictures through the worker: loop lateness p95 0.8 ms, max 2.6 ms (threads: ~80-100 ms). The worker
gives the same boxes and depth. FIND reached the ball in B (9 s and ~80 s); in A it ended 7054 (ball outside a
1.5-2 m area).

What it shows: the models cause the steady 35-100 ms holds, and the worker removes them (p99 ten times lower). It
does **not** remove every long stall: a few 100-226 ms stalls remain with the models out of the process - other GIL
users (seeing, the tick, the feed) or the busy laptop, as the review suspected. So Spec 12 is worth building but is
not the whole fix; the remaining stalls need their own look (py-spy during a run) before 7052 can be called solved.

## 297. The review's Uno firmware flashed and floor-checked (2026-12-18)

- The Pi `yantra` had dropped off the network: weak power (red LED flickering; `vcgencmd get_throttled` 0x50005,
  under-voltage now). Two avrdude writes from it broke off at 82 % / 38 % ("programmer is not responding"). The Pi
  came back at 192.168.31.215 once powered better, but still reported under-voltage.
- Flashed instead from the Ubuntu laptop at 192.168.31.8 (`metallonudo@`, CH340 on `/dev/ttyUSB0`, avrdude from
  `~/.platformio`), S1 off: `cdc530b` (30 512 B, 94.6 % of flash) written and verified. With S1 on again the bridge
  reports the Uno synced, commit `cdc530bb`, protocol 3, 250 000 baud.
- Floor check on `/logo` (a new unsaved program): `FD 50 / RT 90 / LT 90 / BK 50 / SAY HEADING` - done, every line in
  turn (2 s / 2 s / 1 s / 3 s), heading -2.56° at the end. The Uno's refactors (route table, drive pipeline, one TX
  helper, setFast / setSlow, fewer divisions) drive as before.

## 298. The camera's AI layer on `/logo` (owner 2026-12-18)

Owner: the `/logo` camera should switch between a **clean camera** and **the feed with the AI layer and boxes**;
the boxes show **the number** - how sure the AI is ("ball 82 %"). Design in Tank Logo LLD §30 (draft for
approval): with the helper running both views use the engine feed's picture (boxes always on their own picture;
the switch only hides the drawing); without it the tank's `:81` stream and AI greyed out; the running word's
thing drawn thick; marks / depth / map stay on `/ai`; one shared `web/cam_feed.js` for `/logo` and `/ai`. `/logo`
has 310 B of its 32 KB budget left - the design asks the owner for 34 KB.

Owner 2026-12-18: design approved, and the `/logo` budget raised from 32 KB to 34 KB for it.
Owner 2026-12-18 (Plan C1 Task 3): `/ai` came to 34 877 B gzipped with the shared camera script, 61 B over 34 KB; the owner raised `/ai` to 35 KB.
Owner 2026-12-18 (Plan C1 Task 4): `/logo` came to 34 917 B with the AI layer; the owner raised `/logo` to 35 KB. Its 780-line budget kept by moving the feed socket and frame decoding into `cam_feed.js`.

## 299. Plan C1 tank checks: the camera's AI layer on `/logo` (2026-12-18)

Bridge `fece17c` OTA-flashed (Uno `cdc530bb` still synced); `/logo` 34 917 B, `/ai` 35 332 B gzipped. On `/logo`
(laptop width, Playwright):
- helper off: the tank's `:81` stream, AI greyed out, title "start the AI helper on the laptop" - pass;
- `cq-drive serve` started: the page switched to the feed's picture by itself, AI on; boxes with their numbers
  ("ball 55 %" on the ball by the mat, a box on the furniture at the left) - pass;
- CLEAN: the same picture, no boxes; the choice kept over a reload (`logo.camview`) - pass;
- HIDE: the feed socket closed (0 connections to 8770); SHOW: one again - pass;
- `AREA 3 / FIND "ball` on the floor (a new unsaved program): done in 16 s; boxes drawn at width 4 (the ball) and 2
  (the rest) while it ran - pass;
- the helper stopped: back to the tank stream at once (~0.1 s), AI greyed - pass.

Plan C1 final review (2026-12-18): one Critical, fixed - `/logo` already had a `want` (the program-open token);
the feed's word reused the name, so with the helper running a saved program never opened (the feed's `status`
every 0.1 s overwrote the token). Renamed `aiWord`; `scripts/test_page_vars.py` now fails any page that declares a
top-level name twice. Bridge `dc6517b` flashed; `follow_game` opened (editable) with the AI picture up. Deferred
minors: a drawing error can freeze the AI picture until reload; a feed whose hello version differs from `ai_at`
retries every 2 s; a silent (not closed) feed keeps its last picture; the old picture flashes when the feed comes
back; two stale comments (`command_router.cpp`, `ai_pages.h`).

## 300. The `/logo` camera's small fixes (Plan C1 review minors, 2026-12-18)

The five deferred minors of §299, fixed on `fix-logo-cam-minors`, each test-first in `web/test/cam_feed.test.js`:
- M1: a picture whose drawing throws no longer leaves the decoder busy (the AI picture froze until a reload).
- M2: a feed hello in another version than `ai_at` said shuts the socket and tells the page (`on.bad`): the page
  keeps that version, so `feedWanted` is false - no more reconnecting every 2 s.
- M3: `CamFeed.watch`: a feed silent for 3 s (the engine sends status every 0.1 s) is shut and treated as closed -
  back to the tank stream, retrying in 2 s. Checked on each tank `tf`.
- M4: the old picture no longer flashes: the canvas is cleared on the feed's hello and the last picture dropped
  when the feed closes.
- M5: the comments in `command_router.cpp` and `ai_pages.h` now say `/logo` gets `ai_at` too.
`/logo` 35 138 B of 35 KB; `logo.html` still 780 lines (the fixes sit in `cam_feed.js`).
Tank check (bridge `9dc188b`): the helper process frozen (its sockets open but silent, as a laptop gone from WiFi)
- `/logo` back to the tank stream ~3 s later, AI greyed; the helper resumed - the AI picture back ~2 s later.

## 301. Spec 11 Part 3 brought up to main; its sections renumbered (owner 2026-12-18: "yes")
The Part 3 branches were made on 2026-12-08; main has since used the same numbers for other work (the review
fixes: AI engine LLD §30, bridge LLD R36; Plan C1: Tank Logo LLD §30). Main merged into `plan-s1-sim`; the library's
sections are now **Tank Logo LLD §31, AI engine LLD §31, bridge LLD R37**, with every reference in §278, §280-§282
and Plan S1 changed to match. No design change. The finished worktrees and their local branches were removed (all
on main; the Spec 12 stall spike's code thrown away, its results are §296).

## 302. Plan S1 built: the sim, and today's numbers (2026-12-18)
Plan S1 (Spec 11 Part 3 phase 1) is built on `plan-s1-sim`: `cq-drive serve --sim ROOM` (AI engine LLD §31.4.1),
the tank's own Logo runner on the laptop `cq-logo-run` with `tools/sim/host_link.py` (bridge LLD R37.2.1), and
`tools/sim/compare.py` with today's 42-case set (AI engine LLD §31.6.1). Nothing in it talks to a tank; the bridge
image is main's code (only the build stamp differs).

1. **Today's numbers** (commit `a09e772`, load 1.2-1.7, 44 min): 40 of 42 as expected, **0 touches**. FIND with
   the ball inside the area 6 / 6 found (median 10.9 s), near the edge 7 of 8; outside the area 7054 (or 7050 when
   never seen); walled in 7024 / 7050; WANDER 60 visits 48-75 cells; EXPLORE ends with 0 edges left 5 times. The
   two misses are the engine's own `blocked` (7024) in the boxes room, standing clear of everything.
2. **Found by the sim, fixed in the engine:** a word started while `AREA` waited for a first pose ran with no play
   area (a FIND chased a ball 2.86 m out under `AREA 2`). The waiting radius now goes with the word, centred on its
   own first pose (`0a3a536`). On the tank it needs a run starting before the engine's first pose.
3. **Found in the sim's own parts, fixed:** the laptop Uno reported no turn rate (every long turn ended 7044); the
   comparison expected "found" for balls outside the start's `AREA` radius; a run started before the laptop Uno was
   online waited for ever.
4. **The real-time lesson:** the sim runs against the real 300 ms lease deadman (never raised). At load 2.4-3.8 a
   full run ended 13 of 42 cases 7052 (drive gaps 0.45-0.65 s); at load 1.2-1.7, none. So the sim needs an idle
   laptop (load under 2, not "under 8" as the plan said), and a 7052 is called `stalled` only when a canary process
   beside the case woke > 100 ms late. Open: a few 270-340 ms drive gaps also happened at low load with no slow
   step found - the same class as the helper stalls Spec 12 is about.
5. **Plan-time calls the owner can check** (Plan S1's list): the seam is below the detector (no pictures or depth
   rendered); no driver factory (`SimLink` sees the frames); `--sim-start` / `--sim-thing` pick a room's start and
   thing; a motion word in a sim program ends it "not in the sim". The real-time FIND test is opt-in
   (`CQ_SIM_E2E=1`).
6. **The final review (2026-12-18)** asked for four fixes, all made with a test that failed first: `--sim`'s
   loopback check is judged on the parsed URL (`127.0.0.1:80@tank.lan` was let through); a room file with a start
   or thing beyond the walls, the walls the wrong way round or a thing's field missing is refused naming the line; a
   motion word in a sim program ends "not in the sim" (it ended 7044); the laptop runner wires the settings and
   self-test hooks as the tank does (a page's `calib` crashed it). Today's numbers stand (no program in the set
   uses them). Smaller findings are deferred (the comparison's records, the camera echo, the dice per picture).
7. **Merged into main 2026-12-18** (owner: "review and then merge"), after a review of the fix commit found nothing new.

## 303. Plan S2 approved: the library (owner 2026-12-22: "yes")

Plan S2 (`docs/superpowers/plans/2026-12-22-plan-s2-library.md`, Spec 11 Part 3 second plan, §282) is approved as
written, to run natively on `plan-s11-library` with one final review. Its plan-time calls, approved with it:

1. A GOTO that ends no_route or outside_area marks its target looked at for the rest of the run, so `UNSEEN`
   moves on (floor behind a gap that opens later is not searched again that run).
2. The Logo FIND tries a remembered spot at most 3 times in all.
3. The Logo FIND looks only at glimpses taken within 30 cm of where the tank stands.
4. The Logo WANDER and EXPLORE clear `LOOKFOR` while they run and put it back afterwards.

## 304. Plan S2 in the sim: what it found, and the owner's call on GOTO's `blocked` (2026-12-22)

1. **Owner 2026-12-22 ("yes" to option A):** a `GOTO` (GOTO / GOTO.NEAR / GOTO.FOR) whose ways out give up with
   nothing in front ends **`no_route`**, not `blocked`. `blocked` now means only something in front (the sonar),
   which still ends FIND 7024 unless the program uses `BLOCKED?` (§279.3, unchanged). Found by the sim's round 2:
   with the ball outside the play area the library searched the floor longer than today's FIND, a GOTO got stuck
   in a corner (the engine's recovery gave up after ~25 s), and the library ended 7024 where today's ends 7054. The
   library already moves on from a `no_route` spot (MISSED / RULEOUT, the engine marks it looked at, §303.1).
   (Option B, a library-only "move on from any blocked", would have ended the sonar rule for the library.)
2. **Built** (2026-12-22, branch `plan-s11-library`, natively, Tasks 1-12): the moves keep the run's memory, CHECK's
   confirmation carries into APPROACH, LOOKSTILL / CHECK pan first, `OUTSIDE?`, a waiting AREA for every move; words.yaml
   / logogen (`FIND?`, `FAIL`, `OUTSIDE?`, `library.h`, 7069 / 7070); the reader in library mode and the
   `LibraryImage`; the compiler from the image; FAIL / enter / leave / the opaque preview; the library itself; the
   developer switch `logo_lib` (off by default) with `/settings` and `/logo`; the sim both ways. Tank Logo LLD §31.12,
   AI engine LLD §31.8, bridge LLD R37.5.
3. **Found and fixed on the way** (each with a test that failed first): `OUTSIDE?` answered `[]` (three hand lists of
   yes / no questions - one rule now: a name ending in `?`); a question at a run's start got `no_frame` 7052 (it waits
   up to 0.5 s for the run's first pose - a child's program asking `POS` first had the same fault); RULEOUT never
   crossed off `MAYBES`' edge spot toward a thing outside the area (the library looped on it); GCC 15 (Ubuntu) refused
   three spots clang lets pass; the running harness cut long traces at 2 KB.
4. **The sim, round 3** (the last of three; a quiet Ubuntu laptop, AI engine LLD §31.8): **19 of 42 pass; 37 of 42
   end as today's words; 0 touches either side.** What fails is time and coverage: giving up (7054 / 7050) takes
   1.4-2.8× as long, three runs reach 300 s (7041), EXPLORE in the bigger rooms 2.2-2.7×, WANDER visits fewer cells
   in `boxes` / `room2`. The library's three sim changes: no closing in on a ball outside the area, `POS` once per
   look at the glimpses, EXPLORE reaches an edge from ~40 cm. **Open for the owner:** what to tune next (my guess:
   give up when `UNSEEN` keeps answering spots the moves cannot get to, and ask `EDGES` once per stretch instead of
   once per spot) - the floor checks with the switch on wait for that.
5. **Sizes:** bridge flash +13 032 B (1 461 195 B, 48.5 %), RAM +184 B; `/logo` 35 359 B (budget 35 840), `/settings`
   31 026 B (budget 36 864); the source archive 1 842 106 B of 1 966 080; PSRAM ≈ +40 KB (three larger `Program`s and
   the image). The library: 48 procedures, 780 steps (limits 59 / 944).
6. **Plan-time rulings** (in the order made; each with what it costs if wrong):
   - a GOTO that cannot get to its spot (`no_route` / `outside_area`) marks it looked at **and** reached, edge or not -
     floor behind a gap that opens later is not searched again that run (§303.1);
   - `SearchGoal.choose` keeps its own at-the-tank marking (`reach_rule` is the moves') - none known;
   - between words the World records a visit once a second on the skills' clock - none;
   - `maybe_fix` takes and returns its state (last fix, last seen), not the plan's stateless form - none;
   - a move centres a waiting AREA on its own first pose and the run book on the same pose - a pose between the two
     could differ by one tick;
   - FAIL's thing is type `any` (`FAIL 7024 "` for WANDER / EXPLORE) - none;
   - `library_limits` trimmed after the real text (749 / 96 / 14 / 686 / 47 × 1.25); procs 59, not 64 (64 + 64 > 127) -
     a library over 59 procedures needs `Frame::proc` widened;
   - library compile errors use 7008 / 7017 / 7069 (they reach only the boot log) - none;
   - LIB_ENTER / LIB_LEAVE are effects (no new opcode); a FAIL 7024 that goes on is dropped by the runner (BLOCKED? is
     already TRUE) - none;
   - no "Logo FIND" label on `/logo` (480 B of its budget left); the switch shows on `/settings` and the list's
     [ THE TANK'S OWN ] - on `/logo` the setting is not visible;
   - a check that raced a switch change goes into the box as not runnable, besides `CheckBox::clear()` - none;
   - the engine fixes found by the sim (the first-pose wait, RULEOUT on the edge spot) were made as contract bugs, not
     brought first - a question with no pose at all now takes 0.5 s to fail; a ball really at a ruled-out edge spot is
     found only by OUTSIDE? (7054), as today's FIND.
7. **The final review** (Opus, the whole branch): no Critical; two Important, fixed with tests that failed first -
   (a) a wide glimpse (the real camera's span 45-180°; the sim's are ±3°, so the sim never ran this branch) was never
   counted as looked at, because the library looks at its two ends and the engine counted only a look at its middle -
   a glimpse now counts as looked at by its middle **or by both its ends**; and a SPIN toward a glimpse that ends
   `no_room` goes on to the floor search instead of looking the wrong way; (b) `MAYBES` offered spots the run had given
   up on (an edge spot after MISSED, this picture's sightings after RULEOUT) - the run keeps one list (every RULEOUT's
   spot, a spot MISSED three times) and `MAYBES` offers nothing near it. Three new running cases (a narrow glimpse, a
   wide one, a spin with no room). Five minors deferred to the owner: FIND from a child word ~95 calls deep now 7011
   (untested boundary); a run error inside the library names library words; LLD §31.6's "rename to copy" hint is not
   on `/logo`; a `static_assert(kWordCount < 256)` for the compiler's word cast; `/settings` shows a switch change only
   on the page that made it. The three round-3 runs that reached 300 s were not re-run after these fixes.
8. **Merged into main 2026-12-22** (owner: "yes"), after the final review's fixes (`1fba3ff`). The switch `logo_lib`
   stays off by default; the next step is the owner's choice of what to tune before the floor checks with it on.

## 305. Plan S2's open points (owner 2026-12-23: "fix all the open points")

On `plan-s2-followups`, each with a test that failed first (or, for a boundary, a test that pins it):
1. **The review's five minors** (`3beef70`): an error inside a library word names the child's word ("FIND needs a
   thing, but got 5", not LOOKFOR or a `$` word - the runner hands the mapper and the Vm the running library word's
   name); FIND from a child word nested to the limit is pinned (7011 counts the child's frames plus the library's -
   today's FIND, an engine skill, takes no frame); opening `library` on `/logo` says how to change a copy (SAVE AS,
   then rename the four words and every `$` word); a compile-time check that the word table fits `procOf`'s
   `uint8_t`; on `/settings` a switch change reaches every open page and shows no "Done" (it had no confirm dialog).
   `/logo` 35 507 B of 35 840.
2. **Tuning, rounds 4-7** (only the library side ran, `--library on`; today's rows are round 3's, nothing in them
   changed; tables in `ai-engine/sim/results/2026-12-23-library-r4` .. `-r7`):
   - round 4 (`4c3f6fe`): the floor search reaches a spot from ~40 cm (`GOTO.NEAR :spot 35`) instead of driving onto
     it, as today's FIND (round 3: giving up took 1.4-2.8x). **18 of 42** - it opened a loop: with the lens already
     within 35 cm the move ended `done` before the camera turned, the spot stayed unseen and `UNSEEN` offered it
     ~200 times until 7041. Fixed (`7f09aed`): a GOTO.NEAR that ends `done` looks at its spot.
   - round 5: **18 of 42**, two more loops where the engine ended a move for something the library then (rightly)
     did not act on: an edge spot ruled out came back as a maybe each time the thing was seen outside the area and
     the move ended `nearer` ~600 times (MAYBES hides it); a glimpse toward the spot being driven to ended it every
     3 s. Fixed (`20227bf`): the run's given-up spots are shared with every word (`SearchBook.given_up`, kept in the
     word's log for `--replay`) and a move makes no maybe within `RULE_M` of one; a glimpse toward the move's own
     spot is that spot, as RoamSkill's.
   - round 6: **17 of 42, 36 end as today's**; one loop left - glimpses of a ball already fixed outside the area
     ended the move ~55 times. Fixed (`83bfd88`): a glimpse toward the thing's own fix is that thing.
   - **round 7 (`ee7d767`): 21 of 42 pass, 39 of 42 end as today's words, nothing touched, no 7041.** The three
     different ends are today's side: `room2-explore-s0` (the library ends 0 as the case expects, today's 7024),
     `room2-find-s1-t1` (today's run lost its link, 7052), `open-walled` (7050 vs 7024, the listed difference).
     `boxes-find-s3-t1` ended 7052 on both sides (the sim's link lost at 8 s - says nothing). What is left is time
     (finds 1.2-3.2x, EXPLORE in `boxes` / `room2` 1.9-4x) and WANDER's cells (47-63 vs 52-76) - the owner picks
     whether to tune these or try the library on the floor.
   The engine suite needs the sim's runner built (`tools/sim/build_runner.sh`) for `test_sim_compare`'s timeout
   test; without it the link ends at once ("no end line").
3. **Cleanup:** `plan-s1-sim` and `plan-s11-library` deleted on GitHub (both fully in main), the merged worktree
   removed.
   After the merge (`4df9bb4`, 2026-12-23): `plan-s2-followups` and its worktree deleted; on the Ubuntu sim laptop
   the clone `~/code/cq-sim`, the PlatformIO uv tool and its `~/.platformio` (671 MB) removed.

## 306. The development order before the tank tests (owner 2026-12-23: "1, 2, 3 and 5, we will do 4 last")

Owner: finish the development work first, then run the pending tank and floor checks together. The order:
1. **The library's speed** - measure where the Logo FIND / WANDER / EXPLORE loses time in the sim (round 7: 21 of
   42 pass, 39 end as today's words; finds 1.2-3.2x, EXPLORE up to 4x, WANDER fewer cells), then design, plan, build.
   Measured first (2026-12-23, `sim/results/2026-12-23-speed`, records read word by word): today's FIND and the
   library give up on the same `SearchGoal`, so "it searches to the end" (§304) is not the cause; stopping between
   words costs ~0.1 s each, so "it stops between every step" is not either (chaining moves dropped). One run per case
   is noisy: `room2-find-s0-t1` took the library 168 s in round 7 and 51.9 s (today's 55.3 s) on a rerun - repeats
   decide. Found: `boxes-explore-s1`'s whole gap (50 s vs 25 s) is one GOTO.NEAR to an `EDGES` spot the bed closed
   off - 5 s waiting for a route, then the ways out, `no_route` after 28 s (today's EXPLORE picks another edge at
   once); a FIND that gives up spends ~11 s on 135 questions (25 `POS`, a MAYBES and a GLIMPSES before every step).
   Repeats (`2026-12-23-repeat-1..3`, Ubuntu, 3 more runs of 6 cases): every library EXPLORE run loses its time the
   same way - 1-6 GOTO.NEARs to an EDGES spot ending `no_route` after 24-34 s each (EXPLORE median 2.2-2.5x); the finds
   1.0-1.4x with no long words (more floor spots driven to: 33-35 cells vs 20-22 in `boxes-find-s0-t0`). Owner
   2026-12-23 approved ending such a GOTO at once when its route disappears, and the sim's pass rule on 3 runs per case
   (medians). A traced run then showed the route never disappears: the cost map keeps a way over unseen floor, the
   planner stops for the thing in front (sonar ~45 cm, not yet on the map), the progress watch calls it stuck after
   3 s, the ways out run ~5 s, and that repeats 2-3 times before `no way out` (28 s, 30 s, 21 s in one run). So the
   approved rule would change nothing; the fix goes back to the owner: a GOTO.NEAR to an edge that gets stuck ends
   `no_route` at once instead of running the ways out.
2. **Spec 12** - the picture models in their own process (`2026-12-16-12-model-process-design.md`, approved 2026-12-23; AI engine LLD §32; §296, §308).
3. **The drive stalls Spec 12 leaves** (100-226 ms, §296) - measured: the laptop pauses the engine (§309); a memory check before floor runs (§310).
4. **Talk to it** - requests turned into Tank Logo by a language model (§264); its own spec.
5. **ESCAPE goes round the person** (§262) - last.
Waiting for the floor checks, not development: deleting the old engine words (AI engine LLD §31.5), the stored
missions.

## 307. The library's speed: Plan S3 (owner 2026-12-23: "yes")

- **EXPLORE:** a GOTO.NEAR to an edge of unseen floor that gets stuck ends `no_route` at once, instead of running
  the ways out (the trace in §306: the route never disappears; the thing in front is not on the map yet). GOTO and
  GOTO.FOR, a child's "go there", keep their patience and the ways out. AI engine LLD §31.8.
- **The sim's pass rule:** three runs per case and version, judged on medians (Tank Logo LLD §31.9). A full round
  takes ~3 h on the Ubuntu laptop.
- **FIND** (1.0-1.4x, more floor spots driven to): its cause first, then a design of its own.
- Plan: `docs/superpowers/plans/2026-12-23-plan-s3-library-speed.md`.
- **Round S3-1 (2026-12-23, Ubuntu, 6 cases x 3 runs a side, `sim/results/2026-12-23-s3-r1`):** EXPLORE
  `boxes-explore-s1` passes (median 36.9 s vs 33.0 s, was 2.48x); `room2-explore-s1` 1.60x (was 2.24x) - its edge
  words ending `no_route` take 8-12 s, not 24-34 s; what is left is longer drives and more floor covered (83 cells
  vs 67). FIND: `boxes-find-s0-t0` 1.33x, `room2-find-s3-t0` 1.20x (just over), `room2-find-s0-t1` 52 s in one run
  and 168-172 s in two (133-136 cells): the runs are the same word for word until 35 s, then UNSEEN's nearest spot
  differs by one cell (-155,-125 vs -125,-125) and the search sweeps the far side of the room before coming back to
  the ball - nearest-first floor order is sensitive to small differences. WANDER `room2-wander-s0` 60 vs 76 cells
  (two runs of three). Nothing touched. Next: the FIND search order (owner's design call).
- **FIND design (2026-12-23, owner approved: "yes"):** the library drives every UNSEEN floor spot
  to 35 cm; today's FIND drops a floor spot as soon as a picture has looked at it (`SearchGoal._still_wanted`, from
  up to 1 m). Ending every GOTO.NEAR once its spot is looked at would break the others: a maybe or a remembered
  thing must be reached to 45 cm for CHECK (from within 50 cm), an edge must be reached to see past it; and UNSEEN
  mixes floor and edges, so the library cannot pick the distance. Owner 2026-12-23: write up option A, the engine
  rule narrowed - a GOTO.NEAR ends `done` once its spot has been looked at only when LOOKFOR is on, the spot is
  plain floor (not an edge of unseen floor), its 30 cm cell was not looked at when the move started, and no maybe
  (pending candidate) or remembered thing of the word's kind is within `RULE_M` (30 cm). A child's GOTO.NEAR without
  LOOKFOR is unchanged; with LOOKFOR to plain floor it may end sooner (once the camera has looked at the spot).
  Not chosen: B, UNSEEN without edges and the library asking EDGES after (every word keeps its meaning, but floor
  first, edges last, unlike today's nearest-of-either). AI engine LLD §31.8; Plan S3 Task 4.
- **Round S3-2 (2026-12-23, Task 4 in, 6 cases x 3 a side, `sim/results/2026-12-23-s3-r2`): 3 of 6 pass** -
  `boxes-explore-s1` 1.11x, `room2-explore-s1` 1.17x (was 2.24x before S3), `boxes-find-s0-t0` 1.09x (49.6 vs 45.4 s;
  one run of three 84.8 s); `room2-find-s0-t1` 1.28x with no long run now (69-74 s vs 53-58 s, was 52 / 168 / 172);
  `room2-find-s3-t0` (gives up, 7054) 1.34x (110-155 s vs 95-108 s); WANDER `room2-wander-s0` 54-65 cells vs 69-79
  (not touched by S3). Nothing touched. Next: the full set, 3 runs a side.
- **Full round S3 (2026-12-23, Ubuntu, all 42 cases x 3 runs a side, medians, `sim/results/2026-12-23-s3-full`):
  21 of 42 pass, 39 of 42 end as today's words, 0 touches** - the same totals as round 7 (one run a side), but a
  different mix: now passing `boxes-find-s0-t0`, `boxes-walled`, `boxes-explore-s0`, `room2-find-s0-t0`,
  `room2-find-s1-t1`, `room2-find-s3-t0`, `room2-explore-s0` (was 2.49x and the wrong end); now failing
  `open-find-s1-t1` 1.24x, `room2-find-s2-t0` 1.42x, `room2-outside` 1.59x (FINDs that give up, 7054, still search
  longer), `open-wander-s0` / `boxes-wander-s0` (70 vs 71, 59 vs 61 cells), `boxes-outside` (ends 7024 after 72 s,
  today 7054), `room2-find-s2-t1` (ends 7052 in the median run; today 0). Of the 21 that fail: 12 on time (the FINDs
  that give up 1.24-1.59x, two finds 1.38-1.94x, three EXPLOREs 1.21-1.51x), 6 WANDERs on cells (44-63 vs 53-77),
  3 on how they end (`open-walled` 7050 vs 7024, `boxes-outside`, `room2-find-s2-t1`). The Ubuntu laptop was not
  idle (a kernel ACPI interrupt storm, `irq/9-acpi`), so the times are loose; the 7052s are the drive stalls
  (design-notes §306 item 3). For the owner: tune more (the FIND that gives up, WANDER's cells) or merge `lib-speed`.
- Owner 2026-12-23: "yes merge both" - `lib-speed` merged into main (the library stays behind `logo_lib`, off by
  default); tuning can go on from main.

## 308. Spec 12 approved; its LLD drafted (owner 2026-12-23: "yes")

(Numbered §308: the `lib-speed` branch holds §307, the library's speed.)
- The owner approved Spec 12 as written (the models in a child process, pictures over shared memory, one in
  flight, the teach in prepare / switch / discard, skipped pictures never reach the World, at most 3 restarts in
  60 s). Its LLD is AI engine LLD §32, draft for the owner's approval; the plan follows it.
- My calls in the LLD: a `Models` port with two adapters (`LocalModels` in the process for tests and offline tools,
  `ModelClient` for the live tools); `decode` stays in the engine (`cv2.imdecode` releases the GIL; the floor probe
  decides); the child sends the depth at the model's 518 x 392 and the engine resizes it; `World` / `MapRun` get
  `depth_elsewhere` instead of a `DepthFn` in the live tools; a first start may take 60 s (CoreML's first compile).
- The owner approved AI engine LLD §32 (2026-12-23: "yes"). Plan M1: `docs/superpowers/plans/2026-12-23-plan-m1-model-process.md`
  (4 build tasks and the floor check), for the owner's review.
- Plan M1 built 2026-12-23 on `spec12-model-process` (AI engine LLD §32.8): the live tools run YOLO-World and
  Depth Anything V2 in a child process; with the real models the event loop's p95 lateness is 1.3 ms (limit
  15 ms); the sim smoke case runs as before. My calls: down on the 4th failure in 60 s; a restarted child keeps a
  taught word; the start limit is 180 s (the first load took 69-76 s on a busy Mac). Floor check (Task 5) pending.
- The final review found that teaching a word while a picture was in the child failed or silently kept the old
  word list (in the live loop a picture is in flight most of the time; the tests' teaches ran with none). Fixed: a
  teach waits for the picture in flight, pictures wait for the teach, and the switch is never dropped (a restarted
  child loads the word). The floor check now includes a word taught while pictures stream. AI engine LLD §32.8.
- Owner 2026-12-23: "yes merge both" - `spec12-model-process` merged into main after `lib-speed`. Floor check
  (Plan M1 Task 5) with the tank checks.

## 309. The drive stalls Spec 12 leaves: the laptop pauses the engine (2026-12-23, §306 item 3)

Measured in the sim on the tank's laptop (M1 MacBook Air, 16 GB), today's words, with a throwaway watch in the
engine (every step over 10 ms, every drive frame's gap and send time, a stack sample every 20 ms during any step
over 80 ms; garbage collection timed). py-spy needs root on macOS, so the watch ran in the process instead.
- Drive frames: gap p50 98 ms, p99 109-129 ms; 1-2 gaps over 250 ms per run, and 4 of 9 runs of
  `room2-find-s2-t0` ended 7052. The engine's own steps are short: the sim's picture step ~15 ms on average.
- The long holds (200-640 ms) land anywhere - the sim's ray casting, the thing tracker, a socket `write` or `drain`
  in the frame send - and the watch got 1 stack sample where 15 were due (4 where 22 were due): its own thread was
  frozen too. **The whole process was paused by macOS**, not busy in Python. The comparison's canary (a separate
  10 ms sleeper) was late at the same moments in some runs. Garbage collection: the largest full collection 11 ms.
- The laptop at the time: 9 GB of 10 GB swap in use, ~15 000 memory decompressions a second, other sessions and
  apps running (load 3-9). A process touching memory macOS compressed or swapped waits until it is back.
- Asking macOS for user-interactive QoS on the engine's loop thread did not help (stalls of 222 and 685 ms in 3
  runs with it).
- So the remaining 7052s are the laptop, as §296 suspected (Teams / Chrome / a VM then), not one piece of engine
  code. The sim's 7052s in the library rounds (§305, §307) are the same: a starved laptop, not the words.
- Options for the owner (design next): (1) a memory check before floor runs (swap and pressure, besides the load);
  (2) the drive frames from a small separate keep-alive process that a paused engine does not stop - safety to be
  designed with the owner, since today a silent engine is what lets the bridge's 300 ms deadman stop the tank;
  (3) the engine on a machine with memory to spare.

## 310. The drive stalls: a memory check before floor runs (owner 2026-12-23: "yes")

Option 1 of §309: before every floor run, besides `uptime`, check the laptop's memory (`sysctl vm.swapusage`,
`memory_pressure`) and free it (close what is using it) when swap is high or pressure is not normal. The Spec 12
floor check (Plan M1 Task 5) measures the drive-frame gaps on a laptop with memory free; the keep-alive process
(§309 option 2) is designed only if 7052s remain then. Next in the order (§306): ESCAPE goes round the person.

## 311. ESCAPE goes round the person: approach A (owner 2026-12-23: "yes")

The owner chose A of three (A: a route round them checked every tick; B: a steering rule only; C: wait for a gap),
with: no nearer than **50 cm** (pessimistic; S4 relaxed for ESCAPE's pass only, Spec 10 corrected), a crawler faster
than the pass → stay and face, the camera on the person while passing. My calls in the LLD (AI engine LLD §33, draft
for the owner's approval): the pass is an orbit with the person abeam at a fixed radius (radius = max(now, 50 cm +
half the body + speed x 1 s) round the person's pessimistic spot: the 50 cm is on the pessimistic distance, ~70 cm
real), left first, exits every 15° of arc up to 180° where a run opens; the person's velocity
from a straight-line fit of their floor spots over 0.6 s; too fast from 0.20 m/s; the check each tick looks 1 s
ahead and aborts under 45 cm, with the person within 60° of ahead, under 40 cm now, lost 1 s, a wall or 15 s; an
abort faces them and ends `no_way` ("no way past"); one pass per ESCAPE; the bridge unchanged.
- The owner approved AI engine LLD §33 (2026-12-23: "yes"). Plan G5 follows.
- Plan G5 built 2026-12-24 on `plan-g5-escape-pass` (AI engine LLD §33.7): ESCAPE passes round the person once when no
  run opens - the person's velocity from their spots, an arc with them abeam (92-103° in the harness), the 1 s check
  each tick, then today's run and search; an abort faces them, `no_way` "no way past". Floor check with an adult
  pending (a corner whose sides are blocked; a back-off that ends against a wall leaves no pass).
- Owner 2026-12-24: "yes" - `plan-g5-escape-pass` merged into main (1460 passed, 1 skipped). Floor check with an adult
  with the tank checks. Next in the order (§306): Talk to it (§264), its own spec - design discussion started.

## 312. Talk to it: the LLM integration, approach A (owner 2026-12-24)

"Talk to it" is the LLM integration (owner: "yes, by talk to we mean the llm integration"). Who talks to it: anyone -
the program is shown next to the camera; a child watches the tank act, a learner reads, changes and runs it again
(owner chose this of three). Approach A (owner: "yes"): one Tank Logo program per request, checked by the tank's own
checker, then run - not an agent driving word by word (B), not prebuilt lessons with numbers (C). Spec 13
`docs/superpowers/specs/2026-12-24-13-talk-to-it-design.md`, draft. The builder check's two questions for the owner:
**the `/logo` budget rises 35 → 38 KB gzipped** (333 B were left); **what a person types is sent as typed**, with a
note under the Ask box (no name filter). My calls: a follow-up builds on the editor's text (a learner's edits kept),
each answer replaces the AI's one unsaved draft; the word list from the repo's `logo/spec/`, the library words only
with `logo_lib` on, plus the tank's taught thing words; game requests judged by a clean check, the game flag and the
right words (no person in the sim); no fixed pass mark - the owner judges the measured table. Model v1: Claude Opus
5.5 at low effort, a setting; a local model later behind the same interface. Voice later (the pages are plain http).
- The owner approved Spec 13 (2026-12-24: "yes"). Its LLD: AI engine LLD §34 (the program writer: a `ProgramWriter`
  port, `ClaudeWriter` on the async SDK client, the cached prompt from `logo/spec/` + curated examples + taught words,
  `Talk` per page, the feed's `ask` / `fix` / `start_over` / `answer` / `cannot` / `ask_failed`, `talk.yaml`, the
  measuring tool) and Tank Logo LLD §32 (the Ask line on `/logo`, the AI draft, `web/ask.js`, the 38 KB budget) -
  draft for the owner's approval. My calls there: the server-side refusal fallback on; one ask in flight per page;
  15 s per ask and per fix; ASK disabled while a program runs; asks recorded with `--record` (no credentials); a
  curated examples file checked by the tank's checker; `cq-logo-run --check` for the measuring tool.
- The owner approved the LLD (AI engine LLD §34, Tank Logo LLD §32; 2026-12-24: "yes"). Plan T1:
  `docs/superpowers/plans/2026-12-24-plan-t1-talk-to-it.md` (7 build tasks: `cq-logo-run --check`, the prompt and
  examples, `ClaudeWriter`, `Talk` on the feed, Ask on `/logo`, the measuring tool, docs; then the tank check), for
  the owner's review.
- Plan T1 built 2026-12-24 on `plan-t1-talk` (AI engine LLD §34.8, Tank Logo LLD §32.5): Ask the tank on `/logo`,
  the program writer on Claude (Opus 5.5, low effort, a cached prompt from the Logo spec, 22 checked examples), one
  conversation per page, the AI draft checked and run by the tank, one fix; the measuring tool waits for the owner's
  yes (it is billed). Tank check pending.
- Plan T1 merged into main 2026-12-24 (owner: "yes"), after the final review's fixes (the feed kept open while
  asking, a stuck check never runs later, a bad message or writer failure ends as "a bad answer"): engine 1530
  passed, 1 skipped; web, host runner and size check pass; `/logo` 37,508 B of 38 KB. Still to do, each with the
  owner's yes: the billed measuring run (`tools/talk/measure.py --billed`) and the tank check (flash `/logo` by OTA,
  the engine with credentials from the environment, stand first).

## 313. Whole-code review against the coding standards; first fixes; a proposal (2026-12-24)

The owner asked for the whole code to be reviewed against `docs/standards/coding-standards.md`. Report:
`docs/reviews/2026-12-24-coding-standards-review.md` (seven read-only reviewers, one per area, main findings re-checked
by hand). No safety feature is weakened anywhere. The owner said yes to fixing the six small items first, on branch
`fix-review-1`:
1. Tank Logo: `logogen` refuses a command or reporter with more than `kMaxEffectArgs` (3) inputs and emits the limit;
   `Effect::args` is sized from it; the VM ends a run with 7014 rather than write past it (test RED by an overrun).
2. Bridge: a page's STOP and the update's start-of-flash STOP are retried (10 × 100 ms) and logged if the queue stays
   full; a lost `kWsOpen` is posted again on the next frame (the session is marked only when it was delivered). The
   Uno's deadman and link-loss stop remain the backstop. Built for the tank; no host test reaches `net/` (my call).
3. `tools/talk/measure.py`: the checker and the sim run in a thread; a hung checker is a diag and its temp file is
   deleted; `rows.jsonl` is written row by row, so a paid run stopped part way keeps what it measured.
4. `ClaudeWriter`: `max_retries` 0 - a second 12 s try can never finish inside Talk's 15 s limit; the page says the ask
   failed and the person asks again (my call; LLD §34 said 1).
5. Errors said, not dropped: `HomeKeeper.finish` prints a failed save in flight; `/settings` shows "offline" when
   `/info` fails; `tools/measure/bridge.py` says why its ping stopped.
6. `ruff format` on `logo/` (3 files).

Proposal for the owner (not yet applied):
- **Update the standard to what was decided later** (v2, from PROPOSED to the practised standard): §5 as the LLDs
  have it - dataclass + YAML config checked at load (not pydantic-settings), `print` + `decisions.jsonl` /
  `talk.jsonl` (not structlog), the `Result` enum and the bridge's 70xx codes (not a `ConquerorError` tree),
  websockets servers (not FastAPI), ports in `domain/ports.py` or beside their users, the entry modules as composition
  roots, tasks kept and cancelled by hand (`TaskGroup` where it fits); §4.5 marked parked with the hub and a short
  section for the tank's plain-JS pages (R31 MVC, size budgets, `textContent` for engine / LLM text); §2.1's
  `test-fakes/` replaced by what the host build does; one line that one-off tools follow §5.1 typing but not layering.
- **Make the checks automatic, without failing on what exists today:** the pre-commit hook runs ruff check + format
  and pyright on the Python package whose files are staged (`ai-engine`, `protocol`, `logo`); a pyright config for
  `tools/sim`, `tools/talk`, `tools/icons`; `size_check.py` also counts parameters (> 4) for the firmware, and a Python
  size check (function ≤ 40 lines, complexity ≤ 10, ≤ 4 parameters), each with today's breaks in a baseline allow list,
  so only new breaks fail.
- **Split the big files when next touched** (`drive/game_skills.py` 1,001 lines first), not as a separate project.
- `fix-review-1` merged into main 2026-12-24 (owner: "yes"): engine 1534 passed, 1 skipped; firmware host 1252;
  web 199; logogen 64; bridge builds; size check, ruff, pyright clean. The owner approved the proposal above; it is
  built on branch `standards-v2`.
- Built on `standards-v2` 2026-12-24 (owner approved the proposal: "yes"): `coding-standards.md` v2 - the practised
  standard (§5 as the AI engine LLD built it; §4 parked with the hub; §4.6 the tank's web pages; §3.1 the size check
  for firmware and Python with parameters; §1.3 the hook); `size_check.py` counts parameters (≤ 4, `self` / `cls` not
  counted) and covers the Python, with today's 87 firmware parameter entries and 216 Python entries as a 2026-12-24
  baseline in `size_allow.txt`; the pre-commit hook runs ruff check + format and pyright strict for each Python
  package with staged files (checked: it refuses an unused import); tools/talk, tools/sim and tools/icons are in the
  engine's pyright, `add_icon.py` and `export_world.py` typed. Docs that drifted fixed: Uno LLD (no `test-fakes/`),
  bridge LLD R15 (`app_store.h` gone, `MotionStore`'s 12 functions to split when next touched), Tank Logo LLD
  (`RootVisitor`'s `virtual`), AI engine LLD §7 (dataclasses, not pydantic-settings).
- standards-v2 merged into main 2026-12-25 (owner: "yes"): coding standard v2 in force, the size check counts
  parameters (≤ 4) over firmware and Python with the dated baseline, the pre-commit hook runs ruff, ruff format and
  pyright strict on each staged Python package.

## 314. The review's small items fixed, with a deep review (owner 2026-12-25: "yes and do a deep review")

Branch `fix-review-2`, each with a test seen failing first:
- Bridge: Uno frames that pass the CRC but do not decode are counted (`bad_decode`, in `/info` and the status log);
  a setting the Uno request queue refuses says BUSY, never "confirmed" (a guard: today the free-slot check makes it
  unreachable); a WiFi double press the WiFi queue refuses plays no jingle; `AckedOp` / `WifiRequest` / `WifiResult`
  kinds are `enum class`.
- Names for bare numbers: the sonar's reserved readings (`core/sonar_codes.h`: 65535 clear, 65534 fault, protocol
  `body_frames.yaml` sentinels), the game end codes 7060 / 7061 / 7065 / 7066, `kChildPlay` from the generated
  `EnvelopeFlagBit`, the obstacle brake's thresholds (Full `kBrakeMinForwardPwm`, Lite `kDistNoReadingMm`). No
  value or comparison changed (checked one by one by the reviewer).
- Engine: the 21 skill `assert`s are `if ...: raise Broken(...)` (`domain/broken.py`), kept under `python -O`; a
  Broken leaves the runner, whose `finally` stops the drive, as an AssertionError did. `RoamSkill` without an rng uses
  `Random(0)` (production always passes the logged seed). `talk.jsonl` is written in a worker thread in its own task
  (the deep review: awaited inside the ask, the page's automatic fix could get "still thinking").
- The stale size exception `lite_frames.cpp:frameUse` dropped.
Deep review (fresh reviewer): nothing serious; its two misses (the size entry, the Lite brake's bare 0xFFFE) and two
minors (the talk timing, a wrong comment) fixed. Left as nits: the decode test covers TELEM_FAST only.
Checks: engine 1537 passed / 1 skipped (before the last talk change; Talk tests 20/20 after), bridge native 1254,
Uno native 319, bridge and Uno builds (flash 48.6 % / 94.6 %).
- fix-review-2 merged into main 2026-12-25 (owner: "yes").

## 315. Whole-code review for SOLID, architecture and speed (owner 2026-12-25: "yes")

Seven read-only reviewers; report `docs/reviews/2026-12-25-solid-arch-speed-review.md` (area reports beside it).
Found a live bug (FIND / EXPLORE refused on the tank since Spec 12: `word_session` checks `depth is None`), latent
safety gaps (the Uno's STOP slows through the acceleration ramp: ~5 s at `accel_limit` 10; game skills ignore
`map_ok`; the game flag from a hand list; the help STOP unacked; Logo list walks unbounded per slice; the LAUNCH
"moves" flag from the editor group), speed spots (GO THERE spots up to 171 ms on the loop, an ESCAPE tick up to 1.8 s,
8 ms of 22 per picture in a masked median, NVS writes on the link task) and hand-copied knowledge (the WebSocket JSON,
the bridge's limits in the engine, the bridge's wiring twice). Proposed order and fixes wait for the owner.

## 316. The review's P1 fixes (owner 2026-12-25: "yes")

Branch `fix-review-3` (three parts: firmware by me, engine and generators by two agents in their own worktrees),
each fix with a test seen failing first unless noted:
- Engine: FIND / EXPLORE no longer refused on the tank (`has_depth`); the game skills halt on a stale map and end
  STALE after 2 s; GO THERE spots by distance transform off the loop (~1.5 ms, identical spots); routes with no way
  end at once (connected parts; ESCAPE's pass plan 9-16 ms). AI engine LLD §35.
- Uno: stopping at least 400 %/s whatever the accel caps (0.25 s from full); stop < slow kept; the Lite's ranges
  tested against settings.yaml. Uno Lite LLD §26.
- Bridge: a STOP before its socket's open is answered; list walks charged to the slice; never-forwarded motion
  pinned (a test, not a RED: safe today). Bridge LLD R38, Tank Logo LLD §33.
- Generators: the game flag per word (a person input = a game word; refused otherwise) and game mode fails closed
  without its hooks (7060); `moves:` an explicit words.yaml field (no word changed); link timing 100 / 300 ms from
  `meta.yaml`, with `2 × heartbeat < link timeout` and deadman default = link timeout. Tank Logo LLD §26.3 / §27.10,
  bridge LLD R34.20, protocol-generator LLD.
- Held back: BLOCKED as a pulse (uno A1) - it changes how moves end at walls; floor check first.
- Deep review of the branch (fresh reviewer, 2026-12-25): two real defects, both fixed with a test seen failing:
  (1) the Lite's new stop < slow rule broke loading - `load()` replays stop before slow and measured a saved stop
  against the default slow, so a saved stop ≥ 50 wiped every Lite setting at power-on; the order is now checked on
  the loaded pair (`test_a_saved_stop_above_the_default_slow_loads`); (2) list compares (`=` / `<>`, MEMBER? into
  nested lists) and SENTENCE's second list were not charged to the slice (`ListCompare` counts its steps;
  `test_comparing_big_lists_is_charged_to_the_slice`: 0 of 450 000 compared cells counted before).
  Left as minors: the game skills' wall-clock timers (ESCAPE's start wait, run tries, FACE / FOLLOW `seconds`) still
  run through a stale gap, so a ~1 s camera gap can end ESCAPE NO_WAY; `moves:` defaults to false for a future word
  that is neither a skill nor an encoder word; a STOP's answer is dropped if the Uno's ack beats a lost socket
  open, and waiters are not cleared on close (before this branch); `EngineWord.game` vs `WordSpec.game` naming;
  `Places.changed` no longer read.
- fix-review-3 merged into main 2026-12-25 (owner: "yes"). Pending: flash the Uno and the bridge and the stand
  check; BLOCKED as a pulse (floor check first); the owner's call on the Mega Full profile.

## 317. The remaining development work from the 2026-12-25 review (owner 2026-12-25: "so complete the development work")

Branch `dev-uno`: my Uno part, three agents in their own worktrees (engine speed, bridge, one source), merged, then a
fresh deep review and its fixes. Each change with a test seen failing first unless noted.
- **Engine (AI engine LLD §36):** `depth_tilt_deg` 7.6 → 2.8 ms per VGA picture (whole `see` ~16-18 → ~9 ms); one
  drive-frame pacer for the drive link and the lease (50 ms gap, no poll: a command leaves at the gap's end, not
  ~82 ms later); a tick gate keeps event-loop code from blocking on a ticking skill (book copy 15-32 → 0.2 ms); the
  game timers count only fresh time, so a ~1 s camera gap no longer ends ESCAPE NO_WAY; `Places.changed` removed.
- **Bridge (bridge LLD R39):** the learned coast / roll-on written to flash only when idle, changed and ≥ 30 s
  apart; one shared wiring for the tank and the sim (`app/bridge_wiring`); the send pass never waits on a stuck
  phone (a zero-wait check before each send, held messages, a 100 ms send timeout, a cut frame closes the client);
  STOP answers kept for a socket not yet open, waiters cleared on close.
- **One source (Tank Logo LLD §34, protocol-generator LLD):** the wire's reason → code → text table generated for
  C++, JS and Python (the 7064 / 7052 drift fixed: `/ai` and `/logo` show the same text); `protocol/defs/limits.yaml`
  for the bridge's limits the engine works inside, generated to both sides; `moves:` required on every command;
  the wire's game question renamed `asks_game`.
- **Uno (Uno Lite LLD §27):** the task table in flash - static RAM 1 500 → 1 413 B (123 B headroom, was 36 B). The
  loop timing in TELEM_SLOW is not done: it needs ~120 B of flash the Uno does not have (it needs the register UART).
- **Build:** the tank's source archive was over its partition; regenerable engine modules and test folders left out
  (14.6 KB spare now - the next growth needs a bigger cut).
- **Deep review (fresh reviewer):** nothing weakens a safety feature. Fixed with tests: camera angles sent only
  when they change (the lease's socket was near the bridge's 60 messages / s in the games); the lease's last frame
  at once and shielded; a RULEOUT for a run that ended while it waited changes nothing; FACE's sweep look in fresh
  time; a stuck phone holds only its own messages (the others, STOP answers included, go on); the idle check's
  tracks test. Kept as a ruling: the engine's own stop after motion waits ≤ 50 ms (sending inside the gap could pass
  25 frames / s and end the run); the tank's STOP paths are untouched.
- **Needs the tank:** the send pass (select, send timeout, send override), the deferred flash saves, the 50 ms pacing
  and the fresh-time timers in a game; page bodies still sent on the httpd task (a slow page load can still hold a
  STOP up to seconds - a later fix).
- **Designs for the owner:** `docs/superpowers/specs/2026-12-25-14-structure-design.md` (Spec 14 draft: EngineKit,
  Perception / World, ESCAPE phases, `/ai` words, Grid, a virtual-clock sim, bridge controllers, the robot profile)
  and the Mega Full profile decision (freeze it, recommended, or one core).
- dev-uno merged into main 2026-12-25 (owner: "yes"). Pending: flash the bridge and the Uno and the stand / game
  checks; the owner's answers on Spec 14 and the Mega Full profile.

## 318. The small items left after §317 (owner 2026-12-25: "yes")

Branch `dev-2`, each with a test seen failing first.
- **Page bodies off the httpd task (bridge LLD R40):** two page workers send the pages; the httpd task (which reads
  every STOP) never waits on a slow phone. 304s and bodies of 2 KB or less stay on the httpd task (they never wait);
  both slots busy → a 503 page that reloads itself after 1 s. A phone that takes nothing for 3 s, or a page not sent
  within 15 s, is given up. Deep review (fresh reviewer, read against the IDF 5.5.5 sources): a page cut short used a
  close queued by fd number after the hand-back, which could close a new client given the same number (a WebSocket
  carrying STOP) or be lost on a full ctrl queue - now the socket is shut down while the worker still owns it, and
  httpd deletes the session itself; the slot is freed before the hand-back (no needless 503). The stream on port 81
  keeps its tank-proven order (no STOP there); moving it is a later change with its own tank check.
- **One source:** the AI words' name bounds (48 words, 8 names, 24 bytes) in `limits.yaml` (a new `_items` unit),
  read by the bridge's ThingList / ThingNames, the engine's `names.py`; the `/ai` page's teach check pinned to them by
  a test.
- **`/ai` says why a word was refused before it starts** (unknown thing, no place, learning, no depth), as `/logo`
  does; not for "one word at a time" (it would hide the running word).
- **The tank's source archive:** the Uno's tests and the sim's results left out - ~70 KB spare (was 14.6 KB).
- **Left, accepted (R40.3):** a purge close queued before a page went async can still run (rare, the Logo jobs share
  it); 503 churn with 4 WebSocket clients and two stalled page loads.
- **Needs the tank:** the page workers (the stalled-reader STOP check and the others in R40.4).
- Seen once in a full engine run on a laptop at load ~36: the frame pacer's timing test failed; it passes alone
  every time and the branch does not touch the pacer - load, as before (§310).
- dev-2 merged into main 2026-12-26 (owner: "yes"). Pending: flash the bridge and the R40.4 stand checks; one clean
  full engine run on a quiet laptop.

## 319. Spec 14 approved; the Mega Full profile skipped (owner 2026-12-26: "skip mega, rest is good")

- **Spec 14 approved:** the structure work in its order - 1 EngineKit, 2 Perception / World / TickGate with sim
  ports, 3 ESCAPE phases and roam strategies, 4 the `/ai` word table and `SkillNotes`, 5 `Grid`, 6 the virtual-clock
  sim, 7 the bridge controllers. Each item gets its own plan, approved before its code. Item 8 (the robot profile)
  needs Spec 15 first.
- **The Mega Full profile is skipped:** no work on it; the code stays and builds as today, until our own base board
  exists. (Not dropped from the builds: "skip" taken as leave it alone.)

## 320. Plan K1: one assembly, `EngineKit` (Spec 14 item 1) - designed and approved 2026-12-26

- **Design:** AI engine LLD §37 (approved by the owner 2026-12-26, "yes"); plan `docs/superpowers/plans/2026-12-26-plan-k1-engine-kit.md`.
- **What:** `EngineKit.load(KitPaths)` reads calibration, map settings, limits, the speed table, the words, the ball
  list once; `kit.world(has_depth, RunStart)` is the one `World(...)` in `src/`. serve, the sim, `cq-drive` and
  `cq-objects --live` differ only in their links.
- **Correction to Spec 14's wording:** not `load(paths, models)` - the models start from the kit's model and words, so
  the kit comes first and the models plug in at `world()`.
- **Folded in:** review F3 (the words' drive frames use the loaded speed table, `SkillLink.table`). Today's
  `drive.yaml` equals the built-in table and limits, so no number changes on the tank; after this a re-measured table
  reaches FIND, WANDER and the moves.
- **Checked before designing:** the sim reads neither floor words nor ball sizes (`on_sim`), so taking the kit's values
  changes no sim result; `_no_depth` (the stand-in that hid P1.1) goes, the sim uses `has_depth` like the tank.
- **New guards:** each root built for real in a test (none built the serve root, which is how P1.1 shipped); a check
  that `World(` appears only in `app/engine_kit.py`.
- **Kept:** the seeing lock keyed on `MODEL.name` (the games' lock); every root now catches a bad config as one line; `cq-map`, `cq-person-test`, `cq-calibrate` (no World).
- **As built 2026-12-26** on `plan-k1-engine-kit` (AI engine LLD §37.6): all eight tasks; `cq-objects`' `run_live`
  now fits the size limits, so its allow-list exception is gone. Engine suite 1640 passed, 1 skipped; 2 event-loop
  timing tests failed at load average 29 and pass alone on both branch and main. Pending: a `tools/sim/compare.py`
  round on a quiet laptop (load under 2).
- **Final review 2026-12-26** (a fresh reviewer): OK to merge. Fixed: the config catches wrapped whole runs and hid a
  bug's traceback - now `EngineKit.load` raises `KitError` and the roots catch only that (LLD §37.4). Minors left for
  later, none changing behaviour:
  - `World.around` (cq-map, out of scope) still builds a World with `cls(...)`, which the one-place check's regex
    does not see.
  - `test_the_sim_takes_the_kits_table_and_limits` and `test_run_drive_takes_the_kit_table` would pass without the
    change (today's `drive.yaml` table equals the built-in one; the sim's link drives with its own method).
  - cq-objects' replay now reads `drive.yaml` too (one load for both modes): a broken `drive.yaml` stops it, plainly.
  - The model process imports `engine_kit` through `app.objects` (a little more start-up import, no cycle).
  - `app.pages.ball_names` is the kit's list itself (nothing changes it today).
  - `cq-objects --live`: the viewer, and the models if `Perception` fails to start, are still not closed on an
    error (as before Plan K1).
  - A calibration that is not valid YAML still shows a traceback (as before).
- Plan K1 merged into main 2026-12-26 (owner: "yes"). Pending: a `tools/sim/compare.py` round on a quiet laptop
  (load under 2) to confirm the sim's results; no tank check needed. Next: Spec 14 item 2 (split Perception and
  World), its own plan first.

## 321. Plan K2: pictures and the tick (Spec 14 item 2) - approved 2026-12-26 (owner: "yes")

- **Design:** AI engine LLD §38 (draft); plan `docs/superpowers/plans/2026-12-26-plan-k2-pictures-and-tick.md`.
- **What:** a `TickGate` owns the tick lock (no raw lock passed round; loop code can only wait through it); one
  `PictureBoard` for the reader handshake both picture loops copy today; a teach goes to the `Models` (the sim a
  no-op), so `Perception` keeps only the picture loop; `ServePerception` composes the runner's `Pictures` and the
  questions' `Clock`; one `World.after_gate(GatedPicture)` entry, with the sim's map writes in the sim adapter
  (`world.py` stops importing the sim); the run-book writes in a `RunBookWriter`.
- **Correction to Spec 14's row:** part of item 2 is already built - code on the loop already waits through
  `tick_gate()` (LLD §36.3, review F6's blocking), and the real and sim pictures already share `_after_gate`
  (Plan S1). K2 is the rest.
- **A guard written first:** a pin of the sim path's numbers (`tests/test_sim_pin.py`), passing on the base commit and
  unchanged after every task. `SimWorld` reads no clock, so the pin holds on a busy laptop, unlike `compare.py`.
- **Out:** the virtual clock (item 6 - `Clock` is where it will plug in), a runner-published book snapshot (F6's
  second half), PageHub's two-step construction (F9), splitting the goal / cost cache / person watch out of `World`,
  `ObjectPipeline.on_sim`.
- **K1's pending `compare.py` round** runs on main in K2's Task 0 if the laptop is quiet, so a later change in the
  sim's results can be traced to K1 or K2.
- **Built 2026-12-26** on `plan-k2-pictures-and-tick` (LLD §38.6): `TickGate` (`app/tick_gate.py`),
  `PictureBoard` (`app/picture_board.py`), a teach to the `Models` (the sim's `NoTeach`), `ServePerception` from
  `Pictures` + `Clock`, `World.after_gate(GatedPicture)` with the sim's map writes in `sim_picture_in`
  (`app/sim_serve.py`), `RunBookWriter` (`app/book_writer.py`). The pin of the sim path held unchanged through
  every task. Two allow-list entries went (`world.py:_into_book`, `word_session.py:start`); none added.
- Final review: ready to merge; one fix (the sim person test could not fail - rewritten, RED against a mutated adapter); minors deferred (LLD §38.6).
- Plan K2 merged into main 2026-12-26 (owner: "yes"). Pending: the `tools/sim/compare.py` round on a quiet laptop (K1 and K2).

## 322. Plan K3: ESCAPE in phases (Spec 14 item 3) - approved 2026-12-26 (owner: "yes", incl. RoamSkill left out)

- **Design:** AI engine LLD §39 (draft); plan `docs/superpowers/plans/2026-12-26-plan-k3-escape-phases.md`.
- **What:** `EscapeSkill` hands each tick to one phase object (`Watch`, `Back`, `RunTry` for TURN and RUN,
  `Pass`, `Search`) that owns its fields; what lasts across phases (options tried, forward time, the pass once)
  is one `Runs` record; the seven "field unset" guards go. ESCAPE moves to `domain/drive/escape.py`. The four
  game skills' state words become StrEnums with today's strings (the logs, the replay and the tests read them;
  item 4's sentences will key on them).
- **A guard written first:** a trace pin of ESCAPE - every tick's state, command, camera and result over 19 of
  the existing scenarios - unchanged after every task. Pure refactor: no decision, number or command changes.
- **Correction to Spec 14's row (my recommendation):** `RoamSkill`'s mode string is left as it is. The review
  (A5) advises waiting: find / wander / explore are deleted once the Logo library is accepted (LLD §31.5), and
  SETXY then gets its own small class.
- **Built 2026-12-27** on `plan-k3-escape-phases` (LLD §39.6): the phases are `Start`, `Watch`, `Back`, `Turn`,
  `Run`, `Pass`, `Search` in `domain/drive/escape.py`, each owning its fields and its wall rule; what lasts
  across them is `Runs`; the seven "unset" guards are gone; the four game skills' state words are StrEnums with
  the same strings. The trace pin (19 scenarios, every tick) unchanged after every task. Pure refactor: no
  tank check needed; the pending ESCAPE floor check with an adult runs the merged code.
- Plan K3 merged into main 2026-12-27 (owner: "yes"). No tank check needed; the pending ESCAPE floor check with an adult runs this code.

## 323. Plan K4: what `/ai` says, word by word, and typed skill notes (Spec 14 item 4) - approved 2026-12-27 (owner: "yes", incl. the sentences and the page line)
- **Found while planning:** not only FACE / ESCAPE / FOLLOW say "I'm exploring the room." - WANDER and every
  move word (GOTO*, APPROACH, SPIN, LOOKSTILL, CHECK) fall into the same `else` (`thinking.py`). The page's
  second line says "Ready for a job" whenever the status has no thing, so also during every game.
- **Proposed:** one `WORD_TALK` table (AI engine LLD §40.3: word × state word → state, mood, sentence; Why?
  purpose / process / time) with a neutral "I'm busy." default; FIND / EXPLORE / SETXY / RECOVER pinned
  unchanged; the sentence and Why? both from the runner's `state`; `SkillNotes` (typed fields with readers,
  `extra` for log-only keys) instead of `debug()`; the `ai.html` second line blank while a thing-less word runs
  (rides the already pending bridge flash).
- **Calls in the design:** ESCAPE's back / turn / run share one sentence and a finished move keeps its running
  sentence, because the page speaks every new sentence (the library's FIND is many moves); no `{thing}` in the
  new sentences (the games and LOOKFOR moves have none); moods only from the page's eight faces; the log leaves
  out `None` notes (nobody reads the log's `debug` but people).
- Plan: `docs/superpowers/plans/2026-12-27-plan-k4-what-ai-says.md`.
- **Built 2026-12-27 on `plan-k4-what-ai-says`** (AI engine LLD §40.7): `WORD_TALK` with the approved sentences,
  `SkillNotes`, `AiCore.whatLine`. FIND / EXPLORE / SETXY pinned byte-identical after every task. Calls made:
  a move's "keep its sentence" is a field of its row (tested against `WORDS`), CHECK got its own Why? line,
  the done sentence is a row field. No tank check for the engine part; the page line rides the pending bridge
  flash and its stand check. Final review: a bridge-ended word now resets `/ai` (it kept the running sentence),
  a game that loses you says "I lost sight of you."; the card after a program that ends on a move is for the owner.
- Plan K4 merged into main 2026-12-27 (owner: "yes"). Pending: the owner's call on the card after a program that ends on a move; the page line rides the bridge flash and its stand check.

## 324. Plan K5: one grid (Spec 14 item 5) - approved 2026-12-27 (owner: "yes", incl. the edge tap)
- **Found while planning:** the cell maths is copied in seven modules (RoomMap 4, CostMap 6, RouteGrid 2,
  trusted, places 3, map_view 2) plus four origin-0 "key" grids. Two formulas are in use: `floor((x + half) /
  cell)` (RoomMap, CostMap, RouteGrid, trusted) and `floor(x / cell + n / 2)` (places, map_view). They agree
  except for a point exactly on a cell edge (about 79 000 of 2 million points aimed at the edges).
- **Proposed:** `Grid` (`domain/grid.py`) with the first formula; each map keeps its exact `half_m`; today's
  public names stay as delegates; the key grids keep their own origin-0 alignment through `cell_key` (lining them
  up would change which cells count as visited - not this plan). `places` / `map_view` may name the next cell for
  a tap exactly on an edge. A pin of today's cells and centres first; the sim and ESCAPE pins unchanged.
- Plan: `docs/superpowers/plans/2026-12-27-plan-k5-one-grid.md`; AI engine LLD §41.
- **Built 2026-12-27 on `plan-k5-one-grid`:** `domain/grid.py` (`Grid`, `cell_key`); the room map, cost map,
  route grid, trusted floor, map picture and the looked-at / visited keys use it. Ruling: places keeps its own
  centre rounding - names and GO THERE spots are rounded to the cm and the grid's last digit moved 15 test
  spots (1 cm, some a whole cell at a 30 cm bound); places takes only the point's cell from the grid. The map
  picture draws a tank exactly on a cell edge on the grid's cell (approved). Route time level. LLD §41.5.
  Final review: a diagonal block's name point moved (the block's middle took its cell from the grid) - fixed,
  places keeps its rounding there too; the reviewer's 480 placements now match the old code exactly.
- Plan K5 merged into main 2026-12-27 (owner: "yes"). No tank check needed.

## 325. Plan K6: the sim on its own clock (Spec 14 item 6) - approved 2026-12-27 (owner: "yes", incl. the slow-tick trade-off)
- **Why:** the sim runs in real time, so a busy laptop ends words 7052 that the tank would not; a round needs an
  idle laptop, 3 runs per case and a canary, and takes 45 min to 3 h. Results are read from log lines by regex.
- **Proposed (AI engine LLD §42, bridge LLD R37.6):** the engine owns the clock. In `--clock virtual` it starts
  the laptop Logo runner itself with `--step` and talks over its stdin / stdout (no socket: an idle loop must
  mean no frame is coming). asyncio's clock is virtual and moves only when the engine would wait, by stepping
  the runner at most 10 ms at a time; worker-thread jobs run inline so time never moves during a tick. The
  direct clock reads go through one `now_s()` (the loop's clock: the real clock on the tank). The runner change
  is in `src/host/` only - the 300 ms deadman and the tank's code are untouched. Results go to `result.json`; a
  missing value is an error. `compare.py` runs one run per case, in parallel; the real-time path stays for soak.
- **The trade-off for the owner:** in virtual time the engine's thinking is free, so the sim no longer catches a
  slow tick ending a word 7052 (like the 1.8 s ESCAPE case). Each tick's wall time is measured and slow ticks
  (over 100 ms) are listed in the results; a 7052 in virtual time is always a real one.
- Not promised: faster than real time (the engine's work per simulated second is measured in Task 5 first).
- Supersedes the sim's real-time rule for the comparison (tools/sim/README, §302).
- Plan: `docs/superpowers/plans/2026-12-27-plan-k6-sim-clock.md`.
- **Built 2026-12-27 on `plan-k6-sim-clock`** (AI engine LLD §42.6, bridge LLD R37.6 as built): the round in
  virtual time - `today.yaml --library off -j 4` 105 s (real time ~45 min), 41 of 42 as expected, 0 touches,
  0 slow ticks, a second round identical case by case; the virtual deadman 7052 at 302 virtual ms. The real-time
  path (`--clock real`, `host_link.py`) unchanged for soak runs. Nothing flashed.
- Plan K6 merged into main 2026-12-27 (owner: "yes"). No tank check needed; the sim compare round for K1-K5 is now this virtual round (2026-12-27-virtual-today).

## 326. Plan K7: the bridge's controllers (Spec 14 item 7) - approved 2026-12-27 (owner: "yes", incl. the two splits left out and the merge after a stand check of today's main)
- **What (bridge LLD R41, plan `docs/superpowers/plans/2026-12-27-plan-k7-bridge-controllers.md`):** one
  `logo::ActTraits` table instead of six hand lists of motion words (review F7); `app::LeaseSession`, the only code
  that starts or ends a skill lease, keeping today's order (F6); Logo and Game through two small hook structs,
  `GamePort` and `RunPort`, still synchronous (F5); `SettingsController` split into WiFi, calibration and settings
  around one `ConfirmDesk` (F13); and the small ones - one set of question limits (F8, still open: the runner kept
  its own 300 ms / 1 s), one camera conversion (F11), a note that DRIVE and STOP bypass `UnoChannel` on purpose (F12).
- **Behaviour stays:** pins written first on today's code (every way a lease ends, every motion word's traits, the
  settings button); the sim in virtual time (Plan K6) before and after each of the first three splits must give the
  same rows and decisions; each split is its own commit with its own stand check (R41.6).
- **Calls in the design:**
  - The review's "Logo polls the game each tick" is not taken: it would move caught, kept away and held endings to
    a later loop pass - a timing change on a safety path. The calls stay synchronous, only grouped.
  - The trait sets differ on purpose and the table keeps each (HOLD is carried by the motion layer but is not a
    body word to the sim, because a skill sends a HOLD first; TURN and HOME are not counted; ASK RULEOUT / MISSED
    stay a code case of `mainOnly`).
  - One confirm desk for the three settings controllers, so one press confirms what it does today.
- **Left out:** F10 (MotionService's RateDrive / GoDrive split) and F5's `UnoActionCarrier` - not in Spec 14 item
  7's approved change; F9 is done (R39).
- **Asked of the owner:** the merge waits for a stand check of today's main first (it already holds bridge changes
  never flashed), so a failed check after K7 can be traced.

## 327. A JEPA experiment beside the main engine - parked for later (owner, 2026-12-28)
- **Owner:** the robot is for fun, experimenting and learning, so an alternate engine or experiment is welcome even
  if it never beats the main one. Mark it for the future, after the current work (K7's merge and the tank checks).
- **What JEPA is:** Joint Embedding Predictive Architecture (LeCun, Meta): predict the summary (embedding) of what
  is hidden or comes next, not its pixels. V-JEPA 2 (2025) has an action-conditioned form that plans robot moves.
- **Agreed so far (no design yet):**
  - Safety stays outside any engine: the bridge / Uno own the deadman, keep-out, obstacle brake and STOP; any
    engine drives only through the drive lease, so an experiment cannot weaken them. The 30 cm / 50 cm rules stay
    geometric, never a model's guess.
  - Path planning stays with the route planner (ms, logged, body-clear); JEPA would be slower and opaque there.
  - Where it might help: seeing the person steadily, and guessing where they will go (ESCAPE / FOLLOW, today a
    constant-velocity guess, Plan G5). Decide from the people-game floor checks whether seeing or guessing fails.
  - Plug points: one more model in the model process (Spec 12 `Models` port); the sim and `--record` for data.
  - Laptop limit: a mid-size frozen encoder plus a small trained head on the M1; no full V-JEPA 2 training.
- **Two shapes, recommendation first:** (1) a "what does the tank imagine?" toy - predict what the camera sees
  after a move and compare with what it really sees, shown on a page, never drives; (2) later, a second engine
  that drives one word (e.g. FOLLOW) behind a switch like `logo_lib`, with floor checks.
- **Next step when picked up:** brainstorm what the owner pictures the tank doing, then a spec (design first).
