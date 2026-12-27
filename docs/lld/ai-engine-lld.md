# AI Engine — Low-Level Design (module 1: sensor fusion and the space map)

Status: APPROVED (owner, 2026-10-20) · Date: 2026-10-20 · Spec: `docs/superpowers/specs/2026-10-20-07-ai-module1-map-design.md` (Spec 7, approved 2026-10-20) · Decisions: design-notes §107 · Research: `docs/research/2026-10-20-module1-mapping.md`

Module 1 only **watches**: it never sends a motion command. Modules 2 (drive) and 3 (plan) get their own sections when they are designed.

## 1. Where it lives

```
ai-engine/                              # new top-level project (uv, Python 3.12)
├── pyproject.toml                      # ruff, pyright strict, pytest; extras [mac] (coremltools, ultralytics, rerun-sdk)
├── config/
│   ├── engine.yaml                     # bridge address, frame size, rates, map parameters (§9)
│   └── calibration.yaml                # written by the calibration tool (§8); the engine refuses to map without it
├── src/conqueror_ai/
│   ├── domain/                         # pure: no I/O, no models, no clocks - host-tested
│   │   ├── types.py                    # TelemSample, Frame, Pose, Detection, ... (§3)
│   │   ├── clock.py                    # BridgeClock
│   │   ├── pose.py                     # PoseFilter, PoseHistory
│   │   ├── camera.py                   # CameraModel, Calibration
│   │   ├── gate.py                     # FrameGate
│   │   ├── depth.py                    # DepthScaler, FloorObstacles, PseudoScan
│   │   ├── sonar.py                    # SonarModel
│   │   ├── grid.py                     # LocalGrid
│   │   ├── objects.py                  # ObjectTracker (room-frame Kalman), ImageTracker port use
│   │   └── localmap.py                 # LocalMap, MapAssembler
│   ├── ports/                          # typing.Protocol: TelemetrySource, FrameSourcePort, Detector, DepthModel, ImageTracker, MapSink
│   ├── adapters/
│   │   ├── bridge_ws.py                # BridgeLink (websockets): hello, debug 50 Hz, ping; parses td / pong
│   │   ├── mjpeg.py                    # MjpegSource (httpx stream): parts with X-Frame-Us / X-Frame-Seq
│   │   ├── yolo_coreml.py              # YoloDetector (Ultralytics CoreML export)
│   │   ├── depth_coreml.py             # DepthAnythingCoreml (Apple's DA V2 Small)
│   │   ├── bytetrack.py                # ByteTrackAdapter (image-space IDs)
│   │   ├── recorder.py                 # SessionRecorder / SessionReplay (§10)
│   │   └── rerun_view.py               # RerunView (live view + .rrd)
│   ├── app/
│   │   ├── map_service.py              # MapService: the async pipeline (§6)
│   │   └── calibrate.py                # the calibration tool (§8)
│   └── main.py                         # composition root: `uv run cq-map` / `cq-replay` / `cq-calibrate`
└── tests/                              # pytest; domain tests need no models, no tank
```
Coding standards apply (Python: type hints everywhere, ruff + pyright strict clean, asyncio without blocking the event loop — models run in a worker thread).

## 2. Bridge changes (bridge LLD revision R17, same branch as the engine's first plan)
- **Telemetry stamp:** `BodyLink::onFrame` records `bus_us = esp_timer_get_time()` (µs since boot, 64-bit) when a complete `TELEM_FAST` frame is parsed (the link task runs every 2 ms, so the stamp is within ~2 ms of arrival); `TankSnapshot` gains `uint64_t fast_bus_us`. `td` and `tf` gain `"bus_us":<n>`.
- **Frame stamp:** the MJPEG part header gains `X-Frame-Us: <fb->timestamp in µs>` (esp32-camera stamps the frame at VSYNC with the same timer) and `X-Frame-Seq: <n>` (per viewer, from 1). `/capture` gains the same headers.
- **Pong:** `{"t":"pong","t0":…,"tank_ms":…,"bridge_us":<n>}`.
- Host tests: the JSON writers (`td`, `tf`, `pong` with `bus_us` / `bridge_us`); the part-header writer as a pure function. No change to the Uno, the Uno protocol or any safety rule.

```mermaid
sequenceDiagram
  participant U as Uno
  participant B as Bridge (link task, core 1)
  participant C as Camera driver
  participant S as Stream task (core 0)
  participant E as AI engine
  U->>B: TELEM_FAST (UART, 50 Hz)
  B->>B: bus_us = esp_timer_get_time()
  B-->>E: td {enc, yaw, rate, dist_mm, pan, tilt, cmd, flags, bus_us}
  C->>C: VSYNC: fb->timestamp (same timer)
  S-->>E: MJPEG part (X-Frame-Us, X-Frame-Seq, JPEG)
  E->>E: pose at (X-Frame-Us + readout/2) from the td history
```

## 3. Data types (`domain/types.py`, frozen dataclasses)

| Type | Fields |
|---|---|
| `TelemSample` | `bus_us: int`, `uno_ms: int`, `enc_l: int`, `enc_r: int`, `yaw_deg: float`, `rate_dps: float`, `dist_mm: int \| None` (None = no echo / fault), `pan_deg: float`, `tilt_deg: float`, `cmd_l: int`, `cmd_r: int`, `flags: int` |
| `Frame` | `seq: int`, `cap_us: int` (VSYNC), `recv_s: float` (laptop monotonic), `jpeg: bytes`, `w: int`, `h: int` |
| `Pose` | `t_us: int`, `x_m: float`, `y_m: float`, `th_rad: float` (room frame: start = 0, 0, 0; x forward at start, y left, θ counter-clockwise — ROS REP 103 like the bridge's arcs) , `v_mps: float`, `w_rps: float` |
| `Detection` | `cls: str`, `score: float`, `box: tuple[float, float, float, float]` (pixels x1 y1 x2 y2), `track_id: int \| None` |
| `ObjectEstimate` | `oid: int`, `cls: str`, `x_m`, `y_m`, `vx`, `vy`, `cov: ndarray (4×4)`, `last_seen_us: int`, `state: Seen \| Remembered` |
| `PseudoScan` | `t_us`, `bearings_rad: ndarray`, `ranges_m: ndarray` (`inf` = nothing seen in that column) |
| `LocalMap` | `t_us`, `pose: Pose`, `grid: GridView` (origin, 5 cm, log-odds array, `known` mask), `objects: list[ObjectEstimate]`, `scan: PseudoScan \| None`, `frame_age_s`, `telem_age_s`, `stale: bool` |

## 4. Classes

```mermaid
classDiagram
  class BridgeClock {
    +add(t0_s, t1_s, bridge_us)
    +to_local(bridge_us) float
    +age_s(bridge_us, now_s) float
  }
  class PoseFilter {
    +update(s: TelemSample)
    +pose() Pose
    -x, y, th, bias
    -P (4x4)
  }
  class PoseHistory {
    +push(p: Pose)
    +at(t_us) Pose
  }
  class Calibration {
    +K, dist, size
    +cam_height_m, cam_x_m, cam_y_m
    +tilt0_deg, pan_map, tilt_map
    +readout_us
  }
  class CameraModel {
    +for_frame(pose: Pose, pan_deg, tilt_deg) CameraModel
    +pixel_to_floor(u, v) (x, y) | None
    +floor_to_pixel(x, y) (u, v) | None
    +expected_floor_depth() ndarray
    +floor_mask() ndarray
    +sees(x, y) bool
  }
  class FrameGate {
    +capture_time(frame) int
    +accept(rate_dps) bool
  }
  class DepthScaler {
    +fit(rel_depth, expected, floor_mask) Scale
    +metric(rel_depth, scale) ndarray
  }
  class FloorObstacles {
    +scan(metric, expected, cam: CameraModel) PseudoScan
    +obstacle_mask() ndarray
  }
  class SonarModel {
    +cells(pose, dist_mm) (free_cells, occ_cells)
  }
  class LocalGrid {
    +recenter(pose)
    +mark(cells, weight)
    +clear(cells, weight)
    +fade(in_view_mask, dt)
    +view() GridView
  }
  class ObjectTracker {
    +update(dets, cam: CameraModel, t_us)
    +look_check(cam: CameraModel, t_us)
    +objects() list~ObjectEstimate~
  }
  class MapAssembler {
    +on_telem(s)
    +on_frame(frame, dets, rel_depth)
    +snapshot(now) LocalMap
  }
  MapAssembler --> PoseFilter
  MapAssembler --> PoseHistory
  MapAssembler --> FrameGate
  MapAssembler --> CameraModel
  MapAssembler --> DepthScaler
  MapAssembler --> FloorObstacles
  MapAssembler --> SonarModel
  MapAssembler --> LocalGrid
  MapAssembler --> ObjectTracker
  CameraModel --> Calibration
```

```mermaid
classDiagram
  class TelemetrySource { <<Protocol>> +samples() AsyncIterator~TelemSample~ }
  class FrameSourcePort { <<Protocol>> +frames() AsyncIterator~Frame~ }
  class Detector { <<Protocol>> +detect(rgb) list~Detection~ }
  class DepthModel { <<Protocol>> +relative_depth(rgb) ndarray }
  class ImageTracker { <<Protocol>> +assign(dets) list~Detection~ }
  class MapSink { <<Protocol>> +publish(m: LocalMap) }
  class BridgeLink
  class MjpegSource
  class SessionReplay
  class YoloDetector
  class DepthAnythingCoreml
  class ByteTrackAdapter
  class RerunView
  class SessionRecorder
  TelemetrySource <|.. BridgeLink
  TelemetrySource <|.. SessionReplay
  FrameSourcePort <|.. MjpegSource
  FrameSourcePort <|.. SessionReplay
  Detector <|.. YoloDetector
  DepthModel <|.. DepthAnythingCoreml
  ImageTracker <|.. ByteTrackAdapter
  MapSink <|.. RerunView
  MapSink <|.. SessionRecorder
```

## 5. Algorithms

### 5.1 BridgeClock
Each ping: laptop send `t0`, receive `t1`, the pong's `bridge_us`. Keep the 8 samples with the smallest round trip `t1 − t0` from the last 60 s; offset = median of `bridge_us/1e6 − (t0 + t1)/2`. `to_local(bus_us)` = `bus_us/1e6 − offset`. Used for ages and latency only — pairing frames with poses uses bridge time directly.

### 5.2 PoseFilter (50 Hz, one `TelemSample` each)
> **Superseded by §14 (owner, 2026-10-23, design-notes §132):** the heading comes from the tank's corrected heading, not from our own bias estimate. The text below is the first design.
- State `x, y, θ, b` (gyro bias, °/s) and covariance `P`.
- **Predict:** `dt` from `bus_us`; distance `d = (Δenc_l + Δenc_r) / 2 / counts_per_m` (sign from `cmd` per side, since the encoders have one channel; `counts_per_m` from the bridge's `calib` reply); `θ += (rate − b)·dt`; `x += d·cos θ_mid`, `y += d·sin θ_mid`. Process noise grows with `|d|` and with `|rate|` (slip in turns).
- **Heading check (weak):** the encoder difference gives a turn estimate; used only when both tracks move the same way and slowly (no pivot), with a large variance — tracks slip.
- **Standstill:** both `Δenc` = 0 and `cmd` = 0 for > 0.3 s → measurement "rate − b = 0" with small variance: `b` is re-learned; `θ` frozen.
- Heading starts from the first sample's `yaw_deg` for the map's θ = 0; the Uno's own `yaw` is logged for comparison, not fused (it is the same gyro).
- `PoseHistory`: a ring of the last 2 s (100 poses); `at(t_us)` interpolates linearly (θ on the circle); outside the window → `None` (the frame is dropped).

### 5.3 CameraModel (pinhole + distortion)
- Camera pose in the room = tank pose ∘ mount (`cam_x_m`, `cam_y_m`, `cam_height_m`) ∘ pan (`pan_map(pan_deg)`) ∘ tilt (`tilt0_deg + tilt_map(tilt_deg)`).
- `pixel_to_floor(u, v)`: undistort → ray → intersect the plane z = 0; rays at or above the horizon → `None`.
- `expected_floor_depth()`: for every pixel, the distance along its ray to the floor (∞ above the horizon) — cached per (calibration, pan, tilt) because pan / tilt change rarely.
- `floor_mask()`: pixels whose expected floor depth is within 0.25–2.5 m (where the floor fit is trusted).
- `sees(x, y)`: the floor point projects inside the image and its expected depth ≤ 2.5 m (for "fade only in view" and the object look-check).

### 5.4 FrameGate
`capture_time = cap_us + readout_us / 2`; `accept` is false when `|rate| > gate_dps` (default 45 °/s, tuned in phase 0) or when the pose at `capture_time` is outside the history.

### 5.5 DepthScaler and FloorObstacles
- Depth Anything gives relative **inverse** depth `r` (larger = nearer). On floor pixels where `r` agrees with being floor, fit `1/d_expected ≈ a·r + c` by least squares, then re-fit on the 70 % with the smallest residuals (robust). `d_metric = 1 / (a·r + c)`. If fewer than 500 floor pixels or `a ≤ 0` → the frame's depth is **not used** for the grid (objects and sonar still are).
- Ultrasonic cross-check: the median metric depth in the image patch straight ahead vs `dist_mm` when it is valid and < 2 m; the ratio is logged (and shown) — a drift beyond ±20 % marks the frame's depth `doubtful` (not used for clearing).
- **Obstacle test:** pixel `p` is an obstacle when `d_metric(p) < d_expected(p) − max(0.05 m, 0.08·d_expected(p))`, its floor-projected height is 0.02–0.25 m (tank height), and it is within 2.0 m.
- **Pseudo-scan:** for every image column the nearest obstacle pixel → (bearing, range); columns with none → `inf` up to the floor-visible range.

### 5.6 SonarModel
- Beam: half-angle 12° (to confirm in phase 0); inner free cone half-angle 4°.
- Valid echo `d`: cells on the arc at `d ± 3 cm` within the beam → **occupied**, one hit (`+0.85`) shared by the arc's cells (design-notes §167; was a full hit each); cells in the inner cone with range `< d − 5 cm` → free (weight `−0.2`, low).
- `None` (no echo, fault) or ≥ 4 m → **no update at all**.

### 5.7 LocalGrid
- 60 × 60 cells of 5 cm, centred on the tank; `recenter` shifts the array by whole cells when the tank moves more than one cell (new cells unknown).
- Log-odds `L` per cell, clamped to ±4; occupied above `+0.85`, free below `−0.85`, unknown between; a `known` mask.
- Camera pseudo-scan: Bresenham ray from the camera's floor point to each column's obstacle: cells on the ray → `−0.4` up to `min(range, 3.0 m)`; the end cell → `+0.85` if `range ≤ 2.0 m`.
- **Fade** (`fade(in_view, dt)`): cells the camera sees now move toward 0 by `0.5·dt`; cells out of view keep their value for 10 s, then fade at `0.1·dt` (the blind zone keeps its memory).

### 5.8 ObjectTracker
> **Revised by §15 (owner, 2026-10-23, design-notes §134):** objects are matched in room positions; there is no image tracker (ByteTrack) unless replays show identity swaps.
- `ImageTracker` (ByteTrack) gives frame-to-frame IDs.
- Each detection's **floor contact** = the bottom-centre of the box → `pixel_to_floor` → room point (things not on the floor are rejected by class: only `person`, `sports ball`, `chair`, `cat`, `dog`, `backpack`, `bottle`, `cup`, `teddy bear`, … — a list in the config).
- One constant-velocity Kalman filter per object (`x, y, vx, vy`); matching: same image track ID first, else nearest of the same class within a 3σ gate.
- States:

```mermaid
stateDiagram-v2
  [*] --> Seen : new detection
  Seen --> Seen : matched this frame
  Seen --> Remembered : not matched (out of view or missed)
  Remembered --> Seen : matched again
  Remembered --> [*] : unseen for > 20 s
  Remembered --> [*] : look_check - its spot is in view for 1 s and it is not detected
```

### 5.9 MapAssembler and the stale rule
`snapshot(now)`: frame age = `now − to_local(last accepted capture)`, telemetry age = `now − to_local(last bus_us)`; `stale = frame_age > 0.5 s or telem_age > 0.2 s`. Module 2 must stop on a stale map (its spec).

## 6. Concurrency (`app/map_service.py`)

```mermaid
sequenceDiagram
  participant BL as BridgeLink (task)
  participant FS as MjpegSource (task)
  participant W as Inference worker (1 thread)
  participant MA as MapAssembler (event loop)
  participant OUT as MapSink (Rerun / module 2)
  BL->>MA: TelemSample (50 Hz) -> PoseFilter, SonarModel, grid
  FS->>MA: newest Frame (older frames dropped)
  MA->>MA: FrameGate: capture pose ok and turn slow enough?
  MA->>W: decode + YOLO + depth (newest only; busy -> skip)
  W-->>MA: detections + relative depth
  MA->>MA: camera model, scaler, obstacles, grid, objects
  MA->>OUT: LocalMap (every frame processed, 10-20 Hz)
```
- One inference worker thread: YOLO and depth on the Neural Engine run one after the other (they share it); if the worker is busy when a new frame arrives, the frame waits as "newest" and older ones are dropped — **latest frame wins**, nothing queues.
- BridgeLink: `hello` (client `ai-map`), `debug {on:true, hz:50}`, a `calib` request at start (counts per metre), a ping every 1 s; reconnects with back-off; **sends nothing that moves the tank**.

```mermaid
stateDiagram-v2
  [*] --> Connecting
  Connecting --> Streaming : welcome + td flowing
  Streaming --> Connecting : socket closed / no td for 1 s
  Streaming --> Streaming : td / pong
  note right of Streaming : map marked stale while telemetry is missing
```

## 7. Config (`config/engine.yaml`; built as frozen dataclasses loaded from YAML, not pydantic-settings - coding standard v2 §5.1)
`bridge.host`, `bridge.ws_port` 80, `bridge.stream_port` 81, `camera.size` (QVGA | VGA), `gate_dps` 45, `grid.size_m` 3.0, `grid.cell_m` 0.05, `grid.mark_max_m` 2.0, `grid.clear_max_m` 3.0, log-odds weights (§5.6–§5.7), `objects.classes`, `objects.forget_s` 20, `depth.every_n` 1 (2 if the M1 cannot keep 10 Hz), `stale.frame_s` 0.5, `stale.telem_s` 0.2.

## 8. Calibration tool (`uv run cq-calibrate`)
1. **Lens:** the tool shows the live stream; the owner holds a printed checkerboard (9 × 6, 25 mm) in ~20 poses; OpenCV `calibrateCamera` per frame size → `K`, `dist`, RMS error (accept < 0.5 px).
2. **Mount:** the owner types the measured camera height and position; the tool checks it on an empty floor with a tape-measured mark at 50 cm and 100 cm (the floor trick must hit within 2 cm) and adjusts `tilt0_deg`.
3. **Servos:** the tool moves pan / tilt to 3 positions each (through the bridge's camera command — the only command the tool sends; it never drives) and the owner aligns a mark → `pan_map`, `tilt_map` (linear).
4. **Readout:** from phase 0's measurement.
Writes `config/calibration.yaml` with the date and the frame size.

**Amended (owner, 2026-10-23, design-notes §123):**
- **Lens:** the checkerboard is shown full-screen on the laptop; the owner measures one square and types its size.
- **Mount:** adds a laser-level line on a wall at exactly the lens height. Its row in the picture is the horizon, so `tilt0_deg` = atan((row − cy) / fy) at the servo's centre. The floor marks then check it.
- **Frame size:** QVGA first.
- **Driving tilt:** a tilt study. For a few tilt values the tool reports the blind zone (the nearest floor point in view, from the tracks' front) and the farthest floor point in view, and the owner chooses.

**Settled by the final review of Plan Q2 (2026-10-23):**
- **The lens's fold:** past it, a pixel has no floor point and a floor point no pixel. With strong barrel distortion, the formula stops growing near the picture's corners. `pixel_to_floor` → None, depth → ∞, `sees` → False, so no map cell is faded from outside the real view.
- **The depth map is cached** per (calibration, pan, tilt).
- **The laser finder** answers only for one narrow peak: at most 20 px wide at a quarter of its height, and no second peak half as strong. The profile is smoothed first, so a burnt-out line with a red halo still counts. Otherwise None, never a wrong row.
- **Servo points are chosen from the current tilt0 and lens** so the line stays within 10-90 % of the picture. A missed point is skipped; at least 3 make the fit.
- **tilt0 is never counted twice:** the tilt fit's offset becomes `tilt0` (`tilt_map` offset 0), and the mount step stores `measured − tilt_map offset`.
- **Every picture must be 320 × 240**, else a plain refusal (set the camera to QVGA).
- **The camera is set to the centre again just before each picture**, because released servos may sag.
- **The tilt study** also reports the blind zone at the picture's bottom corner.
- **Plain messages and no hangs:**
  - no connection within 10 s;
  - a refused camera move (NOT_OWNER: release the phone's stick);
  - the picture window closed;
  - Ctrl-C at a prompt.
- **A failed floor-mark check asks before saving.**

**Amended (owner, 2026-10-23, design-notes §130) — the servo step without an exact laser height (approved: owner chose native; built as Plan T, see "As built" below):**
- **Why:** the owner has no stand to put the laser line exactly at lens height. A gain only uses the change between pictures, so a line a few cm off lens height (or not straight ahead) gives the right gain. Only the offset would be wrong, and the offset comes from elsewhere: tilt0 from the mount step or the tape marks, the pan centre from the Uno's camera centre (Uno Lite LLD §22).
- **A line of any colour** (`laser_row` / `laser_col`):
  - three measures: redness R − max(G, B), greenness G − max(R, B), and brightness (mean of R, G, B), for a line burnt out to near-white like the owner's green laser;
  - each measure must pass the same rules on its own: at least `MIN_LINE_SCORE`, at most 20 px wide at a quarter height, no second peak half as strong;
  - the strongest one that passes wins.
- **Servo points follow the line:**
  - `tilt_points(cal, line_deg)` / `pan_points(cal, line_deg)` take where the line looks at command 0 (from a first picture at the centre), so it stays within 10–90 % of the picture.
  - Without `line_deg`: as before (a line at lens height / straight ahead).
- **Both ways, gains only** (`servo_tilt`, `servo_pan`):
  - a prompt first: "the horizontal line … roughly at the lens height (±5 cm)" / "the vertical line … roughly straight ahead";
  - a sweep down from just above the top point (every point reached from above or the right), then back up;
  - a straight-line fit per direction. **gain** = the mean of the two; **slack** = half the gap between their offsets, printed.
  - Saved: `tilt_map` = (gain, 0) with **tilt0 kept**; `pan_map` = (gain, 0) (the Uno's centre).
  - Fewer than 3 points in either direction → a plain refusal. So is no line in the first picture.

```mermaid
sequenceDiagram
  participant O as Owner
  participant T as cq-calibrate servos
  participant B as Bridge (cam_set)
  participant C as Camera
  T->>O: horizontal line roughly at lens height? (Enter)
  T->>B: cam_set 0, 0
  C-->>T: picture → line row → where the line looks (line_deg)
  Note over T: tilt_points(cal, line_deg)
  T->>B: cam_set top + 2° (to come from above)
  loop down, then back up
    T->>B: cam_set 0, t
    C-->>T: picture → laser_row → real tilt
  end
  Note over T: fit each way: gain = mean, slack = half the offset gap
  T->>O: tilt gain, slack ±x°
  Note over T,O: the same for pan with the vertical line, camera level
```

**As built (Plan T, 2026-10-23; design-notes §131), with the final review's fixes:**
- **The finder's background is local:** a grey opening 41 px wide (`BASELINE_PX`), not one median for the whole profile. The floor filling most of the picture at low tilts, a wall, or any step is background; only peaks narrower than 41 px stand out. The width rule (≤ 20 px) and the second-peak rule still apply.
- **Brightness is not smoothed;** the colours are, over 5 px. A 1-px burnt-out core keeps its full height.
- **Never a wrong line:**
  - measures that find lines more than 3 px apart give no answer (`AGREE_PX`);
  - in the sweep, a picture more than 1.5° off its way's straight line ends the step with a plain refusal (`MAX_FIT_ERROR_DEG`): "something else bright or red in the picture?".
- **Both ways use every point:** a move to just above the top before the way down, and a dip to just below the lowest before the way up. At a servo limit with no room, the point next to it is left out of that way.
- **Slack:** measured at the middle of the points and printed with its direction ("lands 0.8 deg higher arriving from above").
- **Gains only:** the maps keep their existing offsets (0 in today's file), and tilt0 is kept. The camera returns to the centre afterwards, also on a refusal.
- **Accepted:** averaging over the middle half of the picture lets the lens's leftover distortion move the gain by about 0.5 % (tilt) / 0.2 % (pan), against a 6–9 % effect.
- **Not run on the tank** (owner: the calibration is done, §130). The tool's maths matches the session script that measured 0.91 / 0.94.
- **Tests:** AI engine 83/83.

## 9. Recording and replay
- **Session folder** `recordings/<date-time>/`: `telemetry.jsonl` (raw `td` / `pong` lines with the laptop receive time), `frames.bin` (per frame: a JSON header line `{seq, cap_us, recv_s, len}` then the JPEG), `session.json` (calibration copy, engine config, bridge build), and a Rerun `.rrd` of the map outputs.
- `SessionReplay` implements both sources from a folder, at recorded speed or as fast as possible; the pipeline is the same, so replays are deterministic (one worker, frames processed in order).
- Recordings stay on the laptop (they show the home); `recordings/` is git-ignored.

## 10. Tests (spec §8)
| Test file | Covers |
|---|---|
| `test_clock.py` | offset from min-round-trip pairs; jitter; ages |
| `test_pose.py` | straight 1 m; 90° turn; slip (encoders move, gyro does not → little heading change); standstill bias re-learn; history interpolation; out-of-window → None |
| `test_camera.py` | pixel ↔ floor round trip; horizon → None; expected floor depth vs analytic; pan / tilt; `sees` |
| `test_gate.py` | capture time = VSYNC + readout/2; turn-rate gate |
| `test_depth.py` | synthetic scene (floor + box): scale fit recovers a known `a, c`; too few floor pixels → unused; obstacle mask and pseudo-scan ranges within 2 cm |
| `test_sonar.py` | arc marked; inner cone freed; **no echo never frees**; ≥ 4 m ignored |
| `test_grid.py` | ray clearing to 3 m, marking to 2 m; fade only in view; blind-zone memory 10 s; recenter keeps cells |
| `test_objects.py` | floor contact → room point; out of view → Remembered; back → Seen with the same id; expiry 20 s; look-check removal |
| `test_localmap.py` | stale rule; snapshot contents |
| `test_replay.py` | a short committed synthetic session replays to the same map twice |
| bridge (C++) | `td` / `tf` with `bus_us`, `pong` with `bridge_us`, the MJPEG part header with `X-Frame-Us` / `X-Frame-Seq` |

## 11. Phase 0 tools (measurement, throwaway: `tools/measure/`, kept only as scripts + results)
`latency.py` (a millisecond clock on the screen filmed by the tank → frame age; frames per second per size), `ne_budget.py` (YOLO + depth together on the M1, frames per second), `depth_tape.py` (depth vs tape at 0.3 / 0.6 / 1 / 2 m on wood and rug), `sonar_fabric.py` (no-echo rate on fabric and angled walls), `gyro_drift.py` (bias at rest per minute). Results go to design-notes; the numbers set `gate_dps`, `readout_us`, `camera.size`, `depth.every_n` and confirm or adjust spec 7 §7.

## 12. As built (Plan Q1, 2026-10-20; design-notes §110)
- **Files:** `ai-engine/` (Python 3.12, uv): `domain/{types, telemetry, clock, mjpeg, http}.py` (pure), `adapters/{bridge_ws, mjpeg_source, session, rerun_view}.py`, `app/{record, replay}.py` (`cq-record`, `cq-replay`); tests `tests/{test_domain, test_record}.py` with `tests/fake_bridge.py` (a stand-in bridge speaking the real wire: chunked MJPEG with `X-Frame-Us`, `td` with `bus_us`, `pong` with `bridge_us`). 26 tests.
- **As designed (§2-§3, §5.1, §6, §9),** with these additions:
  - the camera stream is HTTP **chunked** — `domain/http.Dechunker` removes it before the part parser (found by the final review: every picture would have been broken);
  - parts over 2 MB or with a non-ASCII length are skipped; the reader resyncs to the next part;
  - **a new or dropped WebSocket connection forgets the clock**, and `app/record.Ages` drops it the moment a picture's capture time jumps back by more than 1 s (a restarted bridge — found on the tank: the camera came back 1.5 s before the WebSocket, ages of 12.7 s); ages outside 0-5 s are "unknown";
  - a link with no telemetry for 3 s is opened again (watchdog); helper tasks are gathered after a drop;
  - saving and drawing run in a worker thread (batches taken on the event loop); replay merges the two in-order files lazily; Ctrl-C (a signal handler) ends a recording cleanly with its summary.
- **On the tank (owner, 2026-10-20):** standing: 13.8 pictures/s, 50 telemetry/s, every picture a whole JPEG, picture age (engine clock) median 96 ms (91-172); driving (the phone also viewing): **8.2 pictures/s**; across a bridge restart: recording rides through, max age 336 ms after the fix.
- **For the map plans:** the Uno's GyroZeroLite already re-learns the gyro bias at rest and holds the heading (Plan Q0) — the pose filter's own bias state (§5.2) is optional. `cq-record`'s live view spawns the Rerun viewer, which keeps the terminal's output pipe open until the viewer window is closed (`--no-view` for scripted runs).

## 13. As built (Plan Q2, 2026-10-23; design-notes §127)
- **Files:**
  - pure: `domain/camera.py` (`Calibration`, `CameraModel`, `from_servo`), `domain/calib_math.py` (laser finder, horizon, linear fit, floor-mark error, servo points, `tilt_study`);
  - adapters: `adapters/calibration_store.py` (YAML), `adapters/lens_opencv.py` (checkerboard picture, corners, `calibrateCamera`), `BridgeLink.cam_set` in `adapters/bridge_ws.py` (`CommandRefused` on a nack);
  - app: `app/calibrate.py` → `cq-calibrate lens | mount | servos | study`;
  - tests: `test_camera`, `test_calib_math`, `test_calibration_files`, `test_calibrate_tool`, `test_cam_set` — 66 tests in all with Q1's.
  - Packages added: opencv-python 4.11, pyyaml.
- **As designed (§5.3, §8 with its amendments),** plus:
  - **undistortion by Newton's method:** a radial Newton step, then a 2-D Newton step for the small tangential part, then a back-check of 1e-7. The tank session found that the first fixed-point iteration did not settle at the picture's corners for the real lens (k3 0.251), so the tilt study's corner column came out empty;
  - the checkerboard picture creates its folder (`cv2.imwrite` fails silently otherwise).
- **The saved calibration (`ai-engine/config/calibration.yaml`, QVGA 320 × 240):**
  - lens fx 182.55, fy 181.84, cx 157.42, cy 118.26 (about 82° across), distortion (−0.0914, −0.0315, 0.0011, −0.0015, 0.2511);
  - mount: lens 17.8 cm high, 8.5 cm ahead of the centre, on the centre line, tracks' front 13 cm; `tilt0_deg` −0.15;
  - servos: `pan_map` (1, −5) by eye, `tilt_map` (1, 0) — **the laser servo step is still to do** (no laser level yet). **Since Plan S (design-notes §129) `pan_map` is (1, 0):** the Uno's saved camera centre carries the 5°, and telemetry reports the true centre as 90°; **Since design-notes §130: `tilt_map` (0.91, 0), `pan_map` (0.94, 0)** from a laser cross-line sweep (gains only; slack ±0.8° tilt / ±0.4° pan, open for module 2);
  - `readout_us` 0.
  - How each number was measured: design-notes §127.
- **Driving tilt:** 15° down (design-notes §126).
- **Picture size:** the tool needs QVGA (`{"t":"camera_set","size":"QVGA"}`, upper case). Set the camera back to the usual VGA after a session.

## 14. PoseFilter, revision 2 (owner, 2026-10-23, design-notes §132 — approved 2026-10-23; replaces §5.2)

### 14.0 Why it changed
§5.2 was written before three things existed:
- **the Uno re-learns the gyro bias** whenever the tank stands still (GyroZeroLite, Plan Q0);
- **the bridge applies the gyro scale** ×1.031 (`gyro_scale` 10310, bridge LLD R19) to the heading in `tf` / `td`;
- **`counts_per_m` 7514** is calibrated and saved on the bridge (Plan K, the O wizard).

A second bias estimate in the engine, on the same gyro, would fight the Uno's. So the filter takes the corrected heading as it comes and adds the distance from the encoders.

### 14.1 What it does (50 Hz, one `TelemSample` each)
1. **Heading:**
   - `td.yaw` (0…360°, corrected) is unwrapped: each step adds the shortest signed difference to the last value.
   - The room's θ = 0 is the first sample's heading. θ is counter-clockwise (+ = left), the room frame of §3.
   - `yaw` is counter-clockwise positive (protocol spec 01: TELEM_FAST `yaw` "CCW positive"; `turn by` + = left), the same sense as θ, so θ = unwrapped yaw − the start's yaw. It's checked on the floor too, turning left → θ grows.
2. **Distance per track:**
   - Δcount = the count's change since the last sample. Counts only go up (one channel per encoder).
   - Its sign comes from that track's **PWM output** (`td.pwm`): + forward, − back. It's the **previous sample's** output, because a sample's count change happened during the 20 ms before it (found while drafting the plan: with the new sample's sign, every change of direction lost a step).
   - With the PWM at 0 while the track still coasts, the **last non-zero sign** is kept.
3. **Stall:** if `STALL_L` or `STALL_R` (FastFlagBit 3 / 4) is set, that track adds nothing; spinning tracks don't move the tank.
4. **Step:**
   - d = (Δl + Δr) / 2 / `counts_per_m`;
   - θ_mid = the mean of the previous and the new θ;
   - x += d·cos θ_mid, y += d·sin θ_mid.
   - A pivot gives d ≈ 0.
5. **Speed:**
   - v = d / dt, smoothed over the last 0.2 s;
   - ω from `td.rate` (°/s → rad/s, + = left).
6. **Uncertainty** (`drift_m`, `drift_deg`): grows by 3 % of |d| and by 1° per 360° turned. It's reported, not fused, until a second position source exists (wall markers, later).
7. **Restarts:**
   - **The Uno's clock goes back** (`uno_ms` smaller than before): its counts and its heading started again. Keep x, y, θ, and re-anchor the count baselines and the heading offset to the new sample. The pose does not jump.
   - **The bridge or the link restarts** (`bus_us` goes back, or the first sample after a reconnect): the same re-anchor, without a step.
   - **A gap over 0.5 s:** no step across it, and `drift_m` grows by that gap's worst case (0.3 m/s × gap).
8. **`counts_per_m`** comes from the bridge's `calib` reply (`{"t":"calib"}` → `"counts_per_m"`), asked for on connect. Until it arrives there's no distance (the pose holds x, y).

### 14.2 Classes
```mermaid
classDiagram
  class TelemSample {
    +bus_us, uno_ms
    +enc_l, enc_r
    +pwm_l, pwm_r (new)
    +yaw_deg, rate_dps, flags
  }
  class PoseFilter {
    +set_counts_per_m(n)
    +update(s: TelemSample) Pose | None
    +pose() Pose | None
    +drift() (m, deg)
    -th_unwrapped, yaw_offset
    -last: TelemSample
    -sign_l, sign_r (last non-zero PWM sign)
    -x, y, v_window
  }
  class PoseHistory {
    +push(p: Pose)
    +at(t_us) Pose | None
  }
  class Pose {
    +t_us, x_m, y_m, th_rad, v_mps, w_rps
  }
  PoseFilter ..> TelemSample
  PoseFilter --> Pose
  PoseHistory o-- Pose
```
- `PoseHistory`: a ring of the last 2 s (100 poses). `at(t_us)` interpolates linearly, θ on the circle; outside the window → `None` (as §5.2).
- **Parser:** `parse_td` also reads `pwm` into `pwm_l` / `pwm_r`. The recordings from Plan Q1 already carry `pwm`.

### 14.3 One sample
```mermaid
sequenceDiagram
  participant B as BridgeLink / Replay
  participant F as PoseFilter
  participant H as PoseHistory
  B->>F: update(td sample)
  alt first sample, or uno_ms / bus_us went back
    F->>F: re-anchor counts and heading offset (no step)
  else gap > 0.5 s
    F->>F: re-anchor; drift += 0.3 m/s x gap
  else normal
    F->>F: θ = unwrap(yaw) - offset
    F->>F: Δl, Δr with the PWM sign (last sign while coasting; 0 if stalled)
    F->>F: x, y += d at θ_mid; v, ω; drift grows
  end
  F->>H: push(pose)
```

### 14.4 Tests (`tests/test_pose.py`)
- straight 1 m (7514 counts on each track, PWM +) → x 1.000, y 0;
- backwards (PWM −) → x −1;
- a 90° left turn while driving → θ +90°, the path bends left;
- pivot (PWM + / −, equal counts) → d 0;
- coasting (PWM 0 after +, counts still rising) → the distance is still forward;
- a stalled track adds nothing;
- heading across 359° → 1°: θ +2°, no jump;
- Uno restart (`uno_ms` back, counts and yaw from 0) → x, y, θ unchanged, then continues;
- a 1 s gap → no step, drift grows;
- no `counts_per_m` yet → x, y held;
- drift: 5 m driven → 0.15 m;
- `PoseHistory`: interpolation, θ across ±180°, outside the window → None;
- the parser reads `pwm`.

### 14.5 On the floor (owner present, the phone or Logo drives; the engine only records)
- Record a Logo 50 cm square and a 2 m out-and-back with `cq-record`, then replay them through the filter.
- Compare the pose's end to the tape: the square's end against its start; the out-and-back's far point at 2.00 m.
- Targets (Spec 7 §7): ≤ 3 % of the distance; ≤ 3° per 360° turned.

### 14.6 As built (Plan U, 2026-10-23; design-notes §133)
- **Files:**
  - `domain/pose.py` (`PoseFilter`, `PoseHistory`);
  - `TelemSample.pwm_l` / `pwm_r` read by `parse_td`;
  - `app/pose_replay.py` → **`cq-pose <recording>`**, which prints the end position and heading, the end's distance from the start, the farthest point, the distance driven, the degrees turned, and how far off it could be;
  - tests `test_pose.py` (22), `test_pose_replay.py` (5). AI engine 110 tests.
- **As designed, plus what drafting and the final review changed:**
  - **The encoder sign is the previous sample's PWM** (a sample's counts happened in the 20 ms before it). With the new sample's sign, every change of direction lost a step.
  - **A gap over 0.5 s keeps the turn made in it.** The heading is absolute within one Uno run, so θ takes the wrapped yaw change; only the distance is unknown (drift += 0.3 m/s × gap). If |rate| × gap > 180°, the wrap could hide a whole turn, so `drift_deg` += 360. This **replaces §14.1.7's "re-anchor" for gaps**; restarts still re-anchor.
  - **A bridge restart** (`bus_us` back) clears the speed window and `PoseHistory`, because their old stamps were from another clock.
  - **`Pose.th_rad` is always within −π…π;** the total turning lives in the drift and in `cq-pose`'s "turned".
  - `counts_per_m` ≤ 0 is ignored.
  - `cq-pose` takes the recording's `calib` reply for the whole session, even when it came after the first samples.
- **Known limit (one-channel encoders):** pushing the tank by hand after a stop counts in the last motor direction.
- **Floor check (§14.5): passed 2026-10-24** (design-notes §144). Each run was recorded with `cq-record`, replayed with `cq-pose` and compared with the owner's tape and eye:

  | Run | `cq-pose` end | Tape end | Pose vs tape | Target |
  |---|---|---|---|---|
  | Logo 50 cm square (2.0 m driven) | 2.0 cm right, +0.6° | 6 cm right, about −2° | 4 cm, ~2.6° | 6 cm (3 %), 3° |
  | `FORWARD 200 RIGHT 180 FORWARD 200` (4.0 m) | 0.5 cm left, 179.9° | 5 cm left, about 178° | 4.5 cm, ~2° | 12 cm (3 %), 3° |

## 15. Phase 4: the detector and the object tracker (owner, 2026-10-23, design-notes §134 — approved 2026-10-23)

### 15.0 What it does
For each picture the engine finds things (a person, a ball, a chair, a cat, …) and works out where each one stands in the room. It keeps a list of them: what, where, how sure, last seen.
- Things stay on the list when the camera looks away (Spec 7 §7: a ball for ≥ 10 s).
- They drop off after `forget_s` (20 s) unseen, or when the camera looks at their spot for 1 s and they're not there.
- The drive module and later Logo words read the list. Phase 4 only shows it (live view) and prints it (replay).
- It never drives.

### 15.1 The detector (`Detector` port, `YoloCoreml` adapter)
- **The model:** `ai-engine/models/yolo26n-320.mlpackage` (git-ignored, about 5 MB, AGPL). It's made once by `tools/measure/export_yolo.py`, whose environment has Ultralytics + torch 2.7, writing into `ai-engine/models/`. The engine needs only **coremltools + Pillow** at run time.
  - With no model file, a plain refusal: "no detector model - run tools/measure/export_yolo.py".
- **In:** the decoded QVGA picture (320 × 240 RGB), **letterboxed** to 320 × 320: 40 rows of grey (114) above and below, as Ultralytics does. Passed as a PIL image to the model's `image` input, with compute units ALL (Neural Engine).
- **Out:** `[1, 300, 6]` = x1, y1, x2, y2, score, class, in the 320 × 320 input's pixels (end-to-end, no NMS needed).
  - Kept: score ≥ `CONF` (0.35).
  - Boxes moved back to the picture (y − 40), clamped to 320 × 240.
  - The class index → name from the model's `names` metadata.
- **`Detection(cls, score, box)`** (LLD §3; `track_id` unused).
- **Tests** use a `FakeDetector` (boxes given by the test). The adapter has one test that runs only when the model file exists (skipped otherwise), on a synthetic picture: it returns a list and the boxes lie inside the picture.

### 15.2 Which pictures are used (`FrameGate`, `CameraAngles`)
- **Capture time** t = `X-Frame-Us` + `readout_us` / 2 (0 until measured; Calibration).
- **The pose at t** from `PoseHistory.at(t)`. If it's None (no pose yet, or older than 2 s), the picture is skipped.
- **`CameraAngles`:** the last 2 s of (`bus_us`, `pan`, `tilt`, `flags`) from `td`. `at(t)` gives the nearest sample within 40 ms, else None (skipped).
- **Skipped while:**
  - the tank turns faster than `GATE_DPS` (45°/s, `|pose.w|`), because of blur;
  - the camera itself moves (FastFlagBit **CAM_MOVING**, bit 5).
- **The camera model for the picture:** `CameraModel(cal).for_frame(pose, *from_servo(pan, tilt))`.
- Every skip is counted with its reason (shown in the replay summary).

### 15.3 Where a thing is (`ObjectLocator`, the floor trick)
- **Only floor classes** (`FLOOR_CLASSES`): person, cat, dog, sports ball, teddy bear, chair, couch, backpack, suitcase, potted plant.
  - Things that sit on tables (cup, bottle, laptop, …) would get a wrong position and are ignored.
- **Contact pixel** = the box's bottom middle (u = (x1 + x2) / 2, v = y2) → `pixel_to_floor(u, v)` → the room point (x, y).
- **The box touches the picture's bottom edge** (y2 ≥ 238): the thing is cut off, too near or partly in the blind zone. It's listed as **near** with its direction only (the room bearing of the box's centre ray, from `pixel_ray`), not tracked.
- **Not on the floor in view** (the contact pixel above the horizon, `pixel_to_floor` → None) or **farther than `MAX_RANGE_M`** (4 m): ignored.
- **Measurement noise** σ(d) = 0.02 m + 0.03 m × d² (d = the distance from the camera), matching Spec 7 §7: ≈ 5 cm at 1 m, ≈ 14 cm at 2 m.

### 15.4 The list (`ObjectTracker`)
- One constant-velocity Kalman filter per thing: state (x, y, vx, vy); process noise from an acceleration σ of 1 m/s².
- **Each used picture:**
  1. Predict every thing to t.
  2. **Match** each located detection to a thing of the same class, by the smallest Mahalanobis distance d² ≤ 9.21 (the 99 % gate for 2 numbers). Greedy, smallest first; each thing and each detection is used once.
  3. Matched → update, state **Seen**, `last_seen_us` = t.
  4. An unmatched detection → a new thing (a new `oid`), Seen.
  5. An unmatched thing whose spot the camera sees now (`cam.sees(x, y)`): it should have been seen. After **1 s** of that it's dropped (the look check). Otherwise it's **Remembered**.
- **Remembered:** its velocity fades with a 1 s time constant, because the thing has probably stopped and we don't follow it out of view. Its uncertainty grows. It's dropped after `FORGET_S` (20 s) unseen.

```mermaid
stateDiagram-v2
  [*] --> Seen : a new detection
  Seen --> Seen : matched
  Seen --> Remembered : not matched, its spot out of view
  Remembered --> Seen : matched again (the same oid)
  Seen --> [*] : its spot in view 1 s and not seen
  Remembered --> [*] : its spot in view 1 s and not seen
  Remembered --> [*] : unseen for 20 s
```

- **`ObjectEstimate(oid, cls, x_m, y_m, vx, vy, cov, last_seen_us, state)`** (LLD §3).
- **Near** things (§15.3) are a separate list: (cls, bearing, t).

### 15.5 Classes
```mermaid
classDiagram
  class Detector { <<Protocol>> +detect(rgb) list~Detection~ }
  class YoloCoreml {
    +__init__(model_path)
    +detect(rgb) list~Detection~
    -letterbox(rgb) Image
  }
  class FakeDetector { +detect(rgb) list~Detection~ }
  class CameraAngles {
    +push(s: TelemSample)
    +at(t_us) (pan, tilt, flags) | None
  }
  class FrameGate {
    +capture_us(frame, cal) int
    +camera_for(t_us) CameraModel | Skip
  }
  class ObjectLocator {
    +locate(dets, cam) (located, near)
  }
  class Located { +cls, x, y, sigma, box }
  class ObjectTracker {
    +update(located, cam, t_us)
    +objects() list~ObjectEstimate~
  }
  class ObjectPipeline {
    +on_telem(s)
    +on_frame(frame, dets) FrameResult
    +objects() list~ObjectEstimate~
    +near() list
    +skips() dict
  }
  Detector <|.. YoloCoreml
  Detector <|.. FakeDetector
  ObjectPipeline --> PoseFilter
  ObjectPipeline --> PoseHistory
  ObjectPipeline --> CameraAngles
  ObjectPipeline --> FrameGate
  ObjectPipeline --> ObjectLocator
  ObjectPipeline --> ObjectTracker
  FrameGate --> CameraModel
```
- **Files:** `domain/objects.py` (CameraAngles, FrameGate, ObjectLocator, ObjectTracker, ObjectPipeline, all pure), `adapters/yolo_coreml.py`, `app/objects.py` (`cq-objects`).
- **`ObjectPipeline` is pure:** the detector is called outside it, in the worker thread, and its result is handed in.

### 15.6 Running it (`cq-objects`)
```mermaid
sequenceDiagram
  participant BL as BridgeLink / Replay
  participant FS as MjpegSource / Replay
  participant W as Detector worker (1 thread)
  participant P as ObjectPipeline (event loop)
  participant V as RerunView
  BL->>P: on_telem (50 Hz): pose, history, camera angles
  FS->>W: the newest picture (busy: the older one is dropped)
  W->>W: decode + YOLO (~5 ms on the Neural Engine)
  W-->>P: on_frame(frame, detections)
  P->>P: gate → camera model → locate → track
  P->>V: picture + boxes, the plan: path, tank, things (Seen solid, Remembered faded)
```
- **`cq-objects --live`:** connects to the tank and shows the live view.
- **`cq-objects <recording>`:** replays a session. In replay every picture is used, in order (no dropping), so the result is the same each time. It prints each thing found (oid, class, first and last seen, last position) and the skips.
- **Latest picture wins (live):** while the worker is busy, only the newest picture waits; nothing queues (LLD §6).

### 15.7 Tests
- **`test_objects.py`** (no model, no tank):
  - the floor trick against the camera model (a box whose contact pixel is the projection of a known floor point → that point);
  - a cut box → near, with the right bearing;
  - above the horizon / beyond 4 m → ignored; a cup → ignored;
  - σ(d);
  - gate skips: no pose, the turn rate, CAM_MOVING, no camera angles;
  - tracking: one ball seen in 10 pictures → one thing, near its true spot; two balls → two things; a person walking → one thing with its velocity;
  - leaving the view → Remembered, back → Seen with the same oid; Remembered 20 s → dropped; its spot in view 1 s with no detection → dropped;
  - pipeline replay is deterministic (twice the same).
- **`test_yolo_coreml.py`:** letterbox and box mapping (pure parts). The model run is skipped without the file.
- **`test_objects_app.py`:** `cq-objects <recording>` on a synthetic session with a fake detector prints the expected thing.

### 15.8 On the floor (owner present; the phone drives slowly or the tank stands; the engine only watches)
- **Distance:** a ball on tape marks at 50 cm, 1 m and 2 m ahead of the lens, the tank standing still. Targets (Spec 7 §7): within 5 cm up to 1 m, within 15 cm at 2 m.
- **Memory:** the ball at 1 m. Turn the camera (or the tank) away for 12 s, then back. The ball must stay listed (Remembered) and come back as the same thing.
- **A person** walking across the view: one thing, which follows.

### 15.9 As built (Plan V, 2026-10-23..24; design-notes §151)
- **Files:**
  - `domain/objects.py`: `CameraAngles`, `FrameGate`, `ObjectLocator`, `ObjectTracker`, `ObjectPipeline`;
  - `adapters/yolo_coreml.py`: `YoloCoreml`, `CONF` 0.35, letterbox to 320;
  - `app/objects.py`: `cq-objects`, replay and `--live`;
  - `tools/measure/export_yolo.py`: the model is git-ignored in `ai-engine/models/`.
  - AI engine 142 tests; ruff, format and pyright clean.
- **Changed by the final review** (no Critical):
  - **remembered things:** their uncertainty fades in through F, with a 5 cm/s position walk, σ capped at 0.5 m, and ranking by d² + ln det S;
  - **the camera-moving skip:** also on the Uno Lite (`rate_dps` > 20°/s);
  - **confirmation:** 3 hits within 0.5 s; one missed new thing is dropped;
  - **the look check:** reaches `MAX_RANGE_M` (4 m);
  - **`CUT_ROWS`:** 6;
  - **a clock going back** starts the list again.
- **Class-diagram details (review M8):** `ObjectEstimate` carries `sigma_m` (the larger axis of the position's standard deviation) and `first_seen_us` beside `last_seen_us`. "From the start" in `cq-objects`' report is the room origin, the tank's centre at the start of the recording (M9).
- **The mount tilt `tilt0` +2.55°** was fitted at the driving tilt, arriving from above, from a floor object at 50 cm and 1 m: it read 49.6 / 99.9 cm. Before that it was −0.15°.
- **On the floor (Task 4), the code works but the detector is weak from 18 cm:**
  - **The floor trick:** a person at 1 m was placed 99.5 cm from the lens.
  - **Detection scores:**
    - the owner's plush is "fire hydrant" 0.77–0.92 near;
    - a person at 1 m scores median 0.0–0.08 in a dark room;
    - an office chair at ~2.8 m scores 0.09;
    - a green patterned ball at 1–3 m isn't found, even doubled in size.
  - **The adapter is right:** on standard pictures (Ultralytics bus / zidane, COCO 139 / 39769) it finds a chair 0.75, a TV 0.89, cats 0.79, a bus and people 0.81–0.94, even shrunk to 320 × 240. The pictures are the problem: things are small and pale, and seen from floor level.
- **Owner (2026-10-24): "go with what we have"** — YOLO26n (COCO) stays. Floor-level naming is a later design (design-notes §151): a detector trained on the tank's own pictures, or YOLO-World; obstacles from the floor plane + depth + sonar.
- **Not checked on the tank:** the memory test (a thing kept while the camera looks away; host tests only), a person walking across, and `--live` (review M5).

## 16. What spots things: YOLO-World and a colour ball finder (owner, 2026-10-24, design-notes §152 — approved 2026-10-24: "write")

### 16.0 Why
- From 18 cm, YOLO26n (COCO) is too unsure to list things (§15.9, design-notes §151–§152):
  - the chair scores 0.09;
  - the ball at most 0.37 even with twice the pixels;
  - a 120 px bottle stays under 0.25.
- **YOLO-World**, asked by name, found the same chair in 20 of 20 pictures (0.82), and "green ball" on the ball in 8 of 20 (≤ 0.36).
- **A plain colour finder** found the ball in 187 of 194 pictures, steady to ±1.6 px, and placed it 97 cm from the lens (owner ~1 m), in 1.1 ms.
- **This section replaces the detector under §15. The rest of §15 doesn't change:** the gate, the floor trick, the tracker and `cq-objects`.

### 16.1 What changes
1. **`YoloWorld`** (adapter, the `Detector` port of §15.1) replaces `YoloCoreml`.
   - **The model:** `ai-engine/models/yoloworld-s-640.mlpackage` (git-ignored, GPL-3.0).
     - It's made by `tools/measure/export_world.py`, which loads `yolov8s-worldv2.pt`, calls `set_classes(<the words>)`, and exports CoreML at 640.
     - The words are baked into the model (YOLO-World's "offline vocabulary"), so each picture runs only the detector.
     - A model made for other words is refused: its baked-in names must equal the vocabulary file's, in order.
   - **In:** the VGA picture, letterboxed to 640 × 640 the same way as §15.1.
   - **Out:** `Detection(cls, score, box)` for each box at or above its word's own threshold.
2. **`config/vocabulary.yaml`**, the words: a list of `{word, floor, min_score}`.
   - `floor: true` marks things that stand on the floor, which replaces the hard-coded `FLOOR_CLASSES`.
   - `min_score` is 0.25 unless set.
   - **Starting list:** person, chair, table, bed, sofa, door, bottle, shoe, box, toy. All `floor: true`, except door (`false`: it's in the wall).
   - **Changing the words:** edit the file, then run `export_world.py`, about a minute. `cq-objects` refuses a model whose words differ ("re-export: the words changed").
3. **`ColourBallFinder`** (adapter, also a `Detector`) finds round blobs of known colours below the horizon.
   - **Each ball** in `config/balls.yaml`: `{name, h: [lo, hi], s_min, v_max, r_min_px}`. For example, green: `h [45, 90]`, `s_min 65`, `v_max 200`, `r_min_px 6` (design-notes §152).
   - **Per picture:**
     - blur 5 × 5;
     - an HSV mask per ball, with rows above the horizon cleared (the horizon row comes from the camera model of that picture);
     - open 3 × 3;
     - the largest contour with roundness `area / (π r²)` ≥ 0.55 and `r ≥ r_min_px`.
   - **Out:** `Detection("ball:<name>", score = min(1, roundness × 1.4), box = the enclosing circle's square)`. The floor trick uses the box's bottom, as for any thing.
   - **No ball** gives no detection, and never a guess.
4. **`MultiDetector`** (domain) runs the two detectors on the same picture and joins their lists. That one list goes to the tracker, so a ball can come from either.
   - A YOLO-World "ball" box that overlaps a colour ball's box (IoU ≥ 0.5) is dropped, so one ball is one thing. The colour finder wins, because it's steadier.
5. **`cq-calibrate ball <name>`:** you put the ball about 1 m ahead in the middle of the view. It records 3 s, takes the most saturated round blob below the horizon, and writes its range to `balls.yaml`:
   - hue p5–p95 widened by 5;
   - `s_min` = p10 − 10;
   - `v_max` = p90 + 15.
6. **VGA:**
   - `calibration_store.load(path, (640, 480))` scales the QVGA file: the lens matrix `k` (fx, fy, cx, cy) × 2, distortion unchanged. This assumes the same field of view at both sizes, so the file says `size: [320, 240]` and VGA is derived.
   - **One check on the tank:** a checkerboard picture at VGA, whose corners must land within 1 px of the scaled model.
   - The gate's picture-size skip (§15.2) expects 640 × 480.
7. **Camera setting B** (brightness −1, contrast +2, low light on, white balance "sunny") is the setting the colour ranges were measured at. `cq-objects` prints a warning when the tank's camera block differs.

### 16.2 Classes
```mermaid
classDiagram
  class Detector {
    <<Protocol, §15.1>>
    +detect(rgb) list~Detection~
  }
  class YoloWorld {
    +__init__(model_path, vocab)
    +detect(rgb) list~Detection~
    -letterbox(rgb) array
  }
  class ColourBallFinder {
    +__init__(balls, horizon_row)
    +detect(rgb) list~Detection~
    -blob(hsv, ball) Detection?
  }
  class MultiDetector {
    +__init__(detectors)
    +detect(rgb) list~Detection~
    -dedupe(dets) list~Detection~
  }
  class Vocabulary {
    +words list~Word~
    +floor_classes frozenset~str~
    +min_score(word) float
    +load(path) Vocabulary
  }
  class Word { +word +floor +min_score }
  class BallColour { +name +h_lo +h_hi +s_min +v_max +r_min_px }
  class BallCalibrator {
    +sample(frames, horizon_row) BallColour
  }
  Detector <|.. YoloWorld
  Detector <|.. ColourBallFinder
  Detector <|.. MultiDetector
  MultiDetector o-- Detector
  YoloWorld --> Vocabulary
  Vocabulary o-- Word
  ColourBallFinder o-- BallColour
  BallCalibrator ..> BallColour
  ObjectLocator ..> Vocabulary : floor_classes
```
- **Pure (domain, host-tested):** `MultiDetector`, `Vocabulary`, `BallColour`, and the blob step of `ColourBallFinder` (OpenCV on arrays; no files, no clock).
- **Adapters:** `YoloWorld` (CoreML), the YAML loaders, `BallCalibrator`'s recording.
- **`horizon_row`** is a function of the picture's camera angles. `ObjectPipeline` hands the finder the row from that picture's `CameraModel`, so the finder never looks at the ceiling. When the horizon is off the picture (camera tilted far down), the whole picture is searched.

### 16.3 One picture
```mermaid
sequenceDiagram
  participant P as ObjectPipeline (§15)
  participant G as FrameGate
  participant M as MultiDetector
  participant W as YoloWorld
  participant C as ColourBallFinder
  participant L as ObjectLocator
  participant T as ObjectTracker
  P->>G: camera_for(cap_us)
  G-->>P: CameraModel (or a skip reason)
  P->>M: detect(rgb), horizon row from the camera model
  M->>W: detect(rgb)
  W-->>M: person 0.6, chair 0.8, ball 0.3 ...
  M->>C: detect(rgb)
  C-->>M: ball:green 0.86
  M->>M: drop W's "ball" overlapping ball:green (IoU >= 0.5)
  M-->>P: one list
  P->>L: locate(list, camera) (floor words only)
  P->>T: update(located, camera, t)
```

### 16.4 Budget
- YOLO-World-S at 640 on the Neural Engine: target ≤ 30 ms; measured in the plan's first task.
  - If it's over, export at 480, then re-measure the chair and the ball.
- The colour finder: ~1 ms at VGA.
- **Together ≤ 40 ms a picture**, so ≥ 25 pictures a second with the camera's ~24.

### 16.5 Tests
- **`tests/test_detectors.py`:**
  - the colour finder on drawn pictures:
    - a green disc on a pale floor is found, with its box;
    - a green disc above the horizon is ignored;
    - a green square (not round) is ignored;
    - a pale green-tinted floor with no ball gives nothing;
    - two balls of different colours give one each;
  - the `MultiDetector` join and the IoU drop;
  - `Vocabulary`: floor classes, default and own thresholds, a duplicate word refused, and the model-words-differ refusal;
  - the scaled VGA calibration: k × 2, `pixel_to_floor` at (2u, 2v) VGA equals (u, v) QVGA.
- **`tests/test_ball_calibrator.py`:** drawn frames with a known HSV → the written range holds the sample with the stated margins.
- **Replay:** a VGA recording through `cq-objects` with a fake YOLO-World and the real colour finder → one `ball:green` thing.
- **On the floor** (owner; nothing moves except the camera in step 3):
  1. the VGA checkerboard check (§16.1 item 6);
  2. the ball at 1 m and 2 m: one `ball:green`, its distance within 5 / 15 cm of the tape;
  3. the memory test (§15.8): the camera looks away for 12 s and back, and the ball keeps its `#oid`;
  4. the chair and a person listed;
  5. `cq-objects --live` shows the boxes and the plan;
  6. the time per picture.

### 16.6 Not in this section
- Obstacles from the floor plane + depth + sonar (map phase 5).
- Training a detector on the tank's own pictures, unless YOLO-World proves too weak.
- More than one ball of the same colour being told apart; the tracker separates them by place.

### 16.7 As built (Plan Y, 2026-10-24; design-notes §154)
```mermaid
classDiagram
  class Detector {
    <<Protocol, §15.1>>
    +detect(rgb, cam: CameraModel?) list~Detection~
  }
  class YoloWorld {
    +__init__(path, vocab)
    +detect(rgb, cam) list~Detection~
  }
  class MultiDetector {
    +__init__(detect_fns)
    +detect(rgb, cam) list~Detection~
  }
  class Vocabulary {
    +words tuple~Word~
    +names list~str~
    +floor_classes frozenset~str~
    +min_score(word) float
    +check_model(names)
    +from_dict(d) Vocabulary
  }
  class Word { +word +floor +min_score }
  class BallColour {
    +name +h_lo +h_hi +s_min +v_max +r_min_px
    +size_cm? +v_mean_min
  }
  class balls {
    <<module>>
    +horizon_row(cam) int?
    +find_balls(rgb, balls, cam?) list~Detection~
    +colour_from_samples(name, hsv_pixels, r_min_px) BallColour
    +most_coloured_blob(rgb, cam?) pixels?
    +size_and_brightness(rgb, ball, cam) (cm, v)?
  }
  class detector_config {
    <<adapter>>
    +load_vocabulary(path) Vocabulary
    +load_balls(path) list~BallColour~
    +save_ball(path, ball)
  }
  class ObjectPipeline {
    +camera_at(cap_us) CameraModel | str
    +on_frame(frame, size, dets, cam?) CameraModel | str
  }
  Detector <|.. YoloWorld
  Detector <|.. MultiDetector
  MultiDetector o-- YoloWorld
  MultiDetector ..> balls : find_balls
  YoloWorld --> Vocabulary
  Vocabulary o-- Word
  balls ..> BallColour
  detector_config ..> Vocabulary
  detector_config ..> BallColour
  ObjectPipeline ..> Detector : camera_at, then detect, then on_frame
```
- **Files:**
  - `domain/vocabulary.py`, `domain/balls.py` (a module of functions, not a `ColourBallFinder` class), `domain/detectors.py`;
  - `adapters/yolo_world.py`, `adapters/detector_config.py`;
  - `config/vocabulary.yaml` (10 words, door `floor: false`), `config/balls.yaml`;
  - `tools/measure/export_world.py` (bakes the words into `ai-engine/models/yoloworld-s-640.mlpackage`, git-ignored, ~24 MB, GPL-3.0);
  - changed: `domain/objects.py`, `adapters/calibration_store.py` (VGA from the QVGA file), `app/objects.py`, `app/calibrate.py`.
  - AI engine 194 tests (1 skipped: the old YOLO26n model file is absent); ruff, format and pyright clean.
- **The plug is `detect(rgb, cam)`**, where `cam` is the picture's `CameraModel` (or None for a picture the gate skips). This supersedes the plan's `detect(rgb, horizon_row)`.
  - The app asks `ObjectPipeline.camera_at` first. It gets the camera or the skip reason, and hands that same camera to `on_frame`, so the horizon and the map use one camera (review m8).
  - Skipped pictures are still searched without a horizon, so the live view shows their boxes, but they are never placed.
- **YOLO-World:**
  - each candidate is only its best word, kept if that word's own threshold is met (review I1: one cabinet was "bed" and "sofa" at once);
  - overlap removal per word at IoU 0.7, as Ultralytics;
  - a box wholly in the letterbox bar is dropped;
  - the output is taken by name;
  - a model without a word list, or made for other words, is refused.
  - Matches Ultralytics on COCO 139 (person 0.83, chairs 0.76 / 0.58 / 0.54 / 0.34, boxes within 1 px). Ours also lists table 0.26, a half-precision effect at the 0.25 line. 6.7 ms a picture.
- **The colour finder:**
  - HSV of a 5 × 5 blur; the mask is the ball's range (a red range wraps through hue 0, `h_lo > h_hi`), below the horizon, opened 3 × 3;
  - round blobs: convex-hull roundness ≥ 0.66 and r ≥ `r_min_px`;
  - **bright enough and the right size for the distance** (Task 5, the steel bin):
    - the blob's mean value must be ≥ `v_mean_min`;
    - its size, `2 r × floor distance / fx`, must be within 0.6–1.5 × `size_cm`;
    - on the floor recording this keeps 236 of 243 sightings of the ball and drops all 48 reflections on a steel bin;
    - a ball resting on a chair seat is (rightly) not a floor ball;
  - then the largest of those wins.
  - `horizon_row`: None when the horizon is above the picture (all floor); the picture height when it is below it (camera tilted up: no floor).
- **`cq-calibrate ball <name>`:**
  - sets the camera level and centred first (review I3);
  - VGA only;
  - takes the coloured round blob nearest the middle in 15 pictures;
  - hue p5–p95 on the hue circle, widened by 5; a spread over 60 is refused as "not one colour";
  - then size (median) and brightness (0.8 × the median mean value).
  - No picture or a broken one is a plain refusal.
- **One ball is one thing** (review I2), in the tracker:
  - a word box (say "toy") at a listed ball's place updates that ball when nothing of its own class takes it (the finder missed it: at the picture's edge, half hidden);
  - when the finder sees a listed ball, a word thing at its place not seen in that picture is dropped.
- **Remembered from the last sighting** (Task 5 memory test):
  - a thing not seen for 0.5 s (`REMEMBER_AFTER_S`) is rewound to its last sighting and predicted with the remembered rule (5 cm/s walk), not the walking-person rule;
  - before this, a ball unseen for 1.3 s had grown to the 0.5 m cap, and its gate took a reflection 1.5 m away.
- **Config errors** name the file and the row: a missing field, bad YAML, `floor: "false"` as text, values out of range.
- **On the floor (Task 5; play tolerances agreed during the checks, design-notes §153):**
  - **VGA lens:** the doubled QVGA lens fits a screen checkerboard to 0.20 px median (max 0.93). A fresh VGA fit (fx 383.8) fits just as well, so the tape decides: the doubled lens wins (the ball at 2 m, before the tilt refit, from the lens: fresh 166 cm, doubled 175).
  - **tilt0** refit after the mount fix: +2.55° → **+3.3°**, from the ball at 1 m and 2 m (−1 / +2 cm).
  - **The ball:** 1 m → +3 cm; 1.5 m → +10 cm (finder 84 % of pictures); 2 m → +2 cm (finder 35 of 177; YOLO-World "toy" covers it).
  - **Memory:** the ball kept its number through a 12 s look-away (after both fixes); the cabinet too.
  - **Chair and person** listed (person at ~2.3 m by tape).
  - **The live view** showed chair, person, ball and bottle; Ctrl-C ends it cleanly.
- **Known limits:**
  - **The camera's real tilt drifts between sessions.** After a battery change, distances read ~1.3–1.4 × long, level and tilted; after panning away and back, ~1° (SG90 slack). Owner: a general fix, a camera angle estimator from the picture (design-notes §153), not hand refits.
  - **The colour finder reaches ~1.5 m.**
  - **At the driving tilt (15° down) the chair's top is cut** and YOLO-World scores it 0.23 (< 0.25); level it scores ~0.85.
  - **The cabinet flips between "bed" and "sofa"**, so it can show twice or come back as a new thing.
  - **Not built:** the camera-setting warning (ruling 6); other balls not yet calibrated.

## 17. Module 2: drive while thinking, slice 1 "chase the ball" (owner, 2026-10-25, spec 8, design-notes §156 — draft for review)

### 17.0 Scope
- **Built here:** the drive-while-thinking loop (spec 8 §3) and the chase-the-ball skill (spec 8 §4), on the laptop. Two ways to run it:
  - **`cq-drive find ball`** (was `goto`, §18.13.22): standalone, for testing. It drives like the phone does, as the owner, through plain `drive_rate`.
  - **`cq-drive serve`:** the skill server for Tank Logo's `SEE?`, `HOWFAR`, `FIND` and `GOTO`, driving under the runner's drive lease (bridge LLD R26).
- **The existing `BridgeLink` stays motion-free** (§6: "never sends anything that moves the tank"). Everything that moves the tank goes through one new, separate adapter, `DriveLink`.

### 17.1 Files
| File | What |
|---|---|
| `domain/drive/limits.py` | `Limits`: the tank's measured envelope (spec 8 §2) and the slice-1 caps |
| `domain/drive/curves.py` | `Command`, `Curve`, `ramp()`, `roll_out()` (where a curve takes the tank) |
| `domain/drive/planner.py` | `Planner`: the fan of curves, scored |
| `domain/drive/goal.py` | `Goal`: which thing is the target and where it is now; `KINDS` (the kind "ball") |
| `domain/drive/chase.py` | `ChaseSkill`: the state machine of spec 8 §4.2 (looking / approaching / arrived / lost) |
| `domain/drive/sim.py` | `SimTank`: a simulated tank following commands, for tests |
| `adapters/drive_link.py` | `DriveLink`: `drive_rate` (standalone) or `skill_drive` (lease), `cam_set`, the skill messages; cm/s → % |
| `app/drive.py` | `cq-drive find ball` (was `goto`, §18.13.22) and `cq-drive serve` |
| `config/drive.yaml` | the limits and score weights (plain values, loaded into `Limits`) |

### 17.2 Classes
```mermaid
classDiagram
  class Limits {
    +v_min_cms 18.0
    +v_cruise_cms 25.0
    +v_cap_cms 25.0
    +track_m 0.19
    +inner_min_cms 17.7
    +spin_dps 65.0
    +dv_cms_per_s 10.0
    +dw_dps_per_s 60.0
    +stop_range_m 0.40
    +slow_from_m 0.80
    +clear_m 0.30
    +r_min_m(v_cms) float
  }
  class Command { +v_cms +w_dps }
  class Curve { +v_cms +w_dps }
  class Planner {
    +choose(pose, now_cmd, target, sonar_m) Curve
    -fan(now_cmd) list~Curve~
    -score(curve, pose, target, sonar_m) float
  }
  class TargetFix { +oid +x_m +y_m +range_m +bearing_deg +seen_age_s }
  class Goal {
    +kind
    +update(objects, ball_dets, cam, pose, now) TargetFix?
    -lock_oid
  }
  class ChaseSkill {
    +state
    +tick(fix, pose, sonar_m, now) SkillOut
    +cancel()
  }
  class SkillOut { +cmd: Command +cam: (pan, tilt)? +result: done|failed(reason)? }
  class SimTank { +step(cmd, dt) Pose }
  class DriveLink {
    +drive(cmd)
    +cam(pan, tilt)
    +report(result)
    +on_skill(start, cancel, ask)
  }
  Planner ..> Limits
  Planner ..> Curve
  ChaseSkill --> Goal
  ChaseSkill --> Planner
  ChaseSkill ..> SkillOut
  Goal ..> TargetFix
  DriveLink ..> Command
```
- **Pure, host-tested without a tank:** everything in `domain/drive/`. `SimTank` lets whole chases run in tests.

### 17.3 The loop (one tick, ~10 Hz)
```mermaid
sequenceDiagram
  participant M as ObjectPipeline + PoseFilter (Plans U, V, Y)
  participant G as Goal
  participant C as ChaseSkill
  participant P as Planner
  participant L as DriveLink
  participant B as Bridge
  M-->>C: a picture used (or 0.2 s with none): pose now, objects, the ball's box, sonar
  C->>G: update(objects, ball box, camera, pose)
  G-->>C: TargetFix (or none)
  C->>P: choose(pose, current command, target, sonar)
  P-->>C: Curve
  C-->>L: Command (ramped), camera pan toward the target
  L->>B: skill_drive v%, w (or drive_rate) - refreshed every <= 0.2 s
  B-->>M: telemetry 50 Hz, pictures
```
- **Ticks:** the loop ticks on each picture the pipeline uses, and at least every 0.2 s. The command is resent every 0.2 s even without a new tick, so the bridge's 0.3 s deadman only fires when the engine itself stalls.
- **The pose "now":** the newest pose from the filter (≤ 20 ms old). The target's room position is already lag-corrected by the pipeline (each picture is placed with the pose at its capture time, Plan V).

### 17.4 The planner
- **The fan, built from the current command:**
  - speeds `{v_cruise, v_min, 0}`, capped by `v_cap` and by distance: from `slow_from` the top speed falls linearly to `v_min` at `stop_range + 0.10`;
  - for each speed, turn rates from the radii `{∞, 1.5, 0.8, 0.5, r_min(v)}` m on each side: `w = v / r`;
  - a target more than 35° off (or inside the tightest circle) gets only a spin `(0, ±spin_dps)`: the tank turns on the spot first, from standing or by slowing out of a drive (floor chase 5, design-notes §157: a 50 cm curve at cruise swept past a ball 40° off at 80 cm). It was "offered beyond 70°" before. Once spinning it goes on until the target is within 15° (`SPIN_UNTIL_DEG`; the tank coasts on and the pose lags: with 8° floor chase 6 turned 55° for a ball 40° off), and the drive's arc aims the rest;
  - `r_min(v) = max(0.31, (track/2) · v / (v − inner_min))` m (design-notes §71: the inner track can't go slower than ~17.7 cm/s, and no arc under ~31 cm is smooth). A speed whose `r_min` comes out over 1.5 m (near `v_min`) offers only straight on.
- **`roll_out`:** a constant-(v, w) arc for 1.5 s in 0.1 s steps, starting from the ramp-limited command, so the predicted path is the one the tank will really drive.
- **Score** (higher is better; weights in `config/drive.yaml`):
  - **progress:** `(d0 − d_end) / 0.3 m − |bearing_end| / 90°`;
  - **clearance:** if the sonar shows something (not the target, §17.5) at `s` m straight ahead, any roll-out point within 15° of straight ahead that comes nearer than `s − clear_m` scores −10. In slice 1 the sonar is the only clearance; slice 2 swaps it for the local grid;
  - **smoothness:** `−(|Δv| / 10 cm/s + |Δw| / 30 °/s)` against the current command;
  - **stop** scores 0 progress. It wins only when every moving curve is cleared out, or when the target is reached.
- **The ramp** (`ramp(now_cmd, curve, dt)`): v changes by at most `dv · dt`, w by at most `dw · dt`. Spec 8 §3 step 5: whatever is chosen, the tank never jerks.

### 17.5 The goal
- **The kind "ball":** classes starting `ball:`, plus `ball` and `toy` (YOLO-World words).
- **Choosing the target:** the nearest confirmed thing of the kind; then **locked** to its `oid` while it's listed (no hopping between balls). If it's dropped from the list, the nearest again.
- **Range, the better of two:**
  - **from size**, when the colour finder saw that ball in this picture: `range = size_cm · fx / (2 r) / 100` along the box centre's ray. This is tilt-free. It's used when `r ≥ 8 px`.
  - **otherwise** the tracker's room position.
  - Spec 8 §4.1; the camera tilt drift (design-notes §153) doesn't affect the size range.
- **Bearing:** from the room position and the pose now.
- **The sonar and the target:** an echo within ±15 cm of the target's range, with the target within ±12° of straight ahead, *is* the target, not an obstacle.

### 17.6 The chase skill
```mermaid
stateDiagram-v2
  [*] --> looking : no target
  [*] --> approaching : target
  state looking {
    [*] --> sweep : camera pan 0, -45, 45, -90, 90 at tilt -15 (0.8 s of still pictures each, 2.5 s at most)
    sweep --> spin : not found, first time
    spin --> sweep2 : half a turn (180 deg timed at spin_dps), camera ahead
    sweep2 --> [*] : not found
  }
  looking --> approaching : target confirmed
  looking --> lost : not found after the second sweep (reason not_found, ~11 s)
  approaching --> arrived : range <= stop_range + 0.05 and |bearing| <= 10 deg, then the ramp brings v, w to 0
  approaching --> looking : target not seen for 3 s and its spot in view
  approaching --> lost : sonar < clear_m and not the target (reason blocked)
  approaching --> lost : every curve blocked for 3 s, standing (reason blocked; going around is slice 2, design-notes §157.5)
  approaching --> held : map stale (no picture 0.5 s / telemetry 0.2 s) or no pose: STOP at once (no ramp)
  held --> approaching : map fresh again (the ramp starts from standing)
  held --> lost : stale for 2 s (reason stale; design-notes §157.2)
  arrived --> [*] : done
  lost --> [*] : failed(reason)
```
- **While approaching, the camera pans toward the target's bearing** (clamped to ±60°, at the driving tilt). It's sent only when the bearing moves more than 8° from the last pan sent, so the pan moves in small steps, not constantly (spec 8 §9).
- **`cancel()`** gives command 0/0 at once. It's used for STOP, a lease end, or Ctrl-C.
- **Slice-1 refusals** (spec 8 §5): no driving with a stale map or without a pose; speed capped at 25 cm/s.

### 17.7 `DriveLink` and speed
- **cm/s → `v` %:** from the measured table (design-notes §69–§71): 0 → 0; 17.7 → 15 %; 22 → 40 %; 33.5 → 100 %, linear in between. **The plan measures it again on the floor** (spec 8 §9) and writes `config/drive.yaml`.
- **Turn rate:** sent as `yaw_rate` in °/s, + = left (bridge R4; the bridge reads no other key - final review C1).
- **Standalone (`find`, was `goto`):** `drive_rate` as the owner. A NOT_OWNER or STOPPED nack ends the run with a plain message.
- **Lease (`serve`):** `skill_drive` with the skill id (bridge R26). A `skill_end` from the bridge cancels at once.

### 17.8 `cq-drive`
- **`cq-drive find ball [--host]`** (was `goto`):
  - prints the states and the result;
  - Ctrl-C stops the tank (0/0, then `release`);
  - records the session like `cq-record`, for replay.
- **`cq-drive serve [--host]`:**
  - connects with hello `client: "ai-skills"` and stays connected;
  - answers `skill_ask` (`see?` / `howfar` for a thing);
  - runs `skill_start` (`find`; `goto` removed, §18.13.22);
  - reports `skill_done` or `skill_failed {reason}`.
- **Reasons:** `not_found`, `lost`, `blocked`, `stale`, `unknown_thing`, `cancelled`.

### 17.9 Tests
- **Limits:**
  - `r_min` at 20 / 25 / 33 cm/s matches design-notes §71 (≈ 0.83 / 0.33 / 0.20 → clamped to the 0.31 m smooth floor);
  - the fan never offers a curve under `r_min`, nor a speed under `v_min` except stop.
- **Ramp:** steps never exceed `dv · dt` / `dw · dt`.
- **Planner (drawn scenes):**
  - a target straight ahead → straight at cruise;
  - 40° left → a left arc;
  - behind → a spin;
  - close → slow;
  - at `stop_range` → stop;
  - a sonar echo ahead that isn't the target → a curve away, or stop.
- **Goal:**
  - the lock holds when a second ball appears farther away;
  - the size range wins when the ball's radius is ≥ 8 px;
  - the sonar echo at the target's range is the target.
- **ChaseSkill:** every transition of §17.6, with fake fixes and clocks.
- **Simulated chases (`SimTank`):**
  - the ball at 1.5 m ahead, 45° left, 90° right and behind → arrives at 40 ± 15 cm, facing it within 10°;
  - the commanded speed never reaches 0 between start and arrival, except for the behind case's spin, which keeps turning;
  - |Δw| per tick ≤ `dw · dt`;
  - a ball moved mid-way → arrives at the new place without a stop.
- **`DriveLink`:** the % table; the refresh every 0.2 s; a nack ends the run (fake socket).

### 17.10 As built (Plan Z1, 2026-10-27; design-notes §157)
- **Files** (all in `ai-engine/`):
  - `domain/drive/limits.py` (`Limits`), `curves.py` (`Command`, `ramp`, `roll_out`), `planner.py` (`Planner`, `bearing_deg`), `goal.py` (`Goal`, `TargetFix`, `size_positions`, `kind_of`, `echo_is_target`), `chase.py` (`ChaseSkill`, `SkillOut`), `sim.py` (`SimTank`);
  - `adapters/drive_link.py` (`DriveLink`, `to_percent`, `drive_msg`), `adapters/drive_config.py` (`load_drive`);
  - `app/drive.py` (`cq-drive find <thing> [--host] [--record]`, was `goto`), `config/drive.yaml`;
  - tests `test_drive_{limits,planner,goal,chase,sim,link,app}.py`; the AI engine suite is 266 tests.
  - **Not built here:** `cq-drive serve` and the drive lease (Plan Z2, with the Tank Logo words).
- **The bridge changed too** (inside Plan Z1, owner: yes): `drive_rate` didn't pass "moving" to the §72 STOP hold, so the phone's STOP didn't end a `drive_rate` run. `MotionController::Hooks::claim(fd, now, moving)`; host tests 674.

```mermaid
classDiagram
  class ChaseSkill {
    +state: str
    +cmd: Command
    +tick(now_s, at, fix, sonar_m, map_ok, cam_still) SkillOut
    +cancel() SkillOut
    -_sweep(now_s) SkillOut
    -_spin(now_s) SkillOut
    -_approach(now_s, at, fix, sonar_m) SkillOut
    -_stale_t0: float
    -_blocked_t0: float
  }
  class Planner {
    +lim: Limits
    +fan(at, target, now) list~Command~
    +inside_turn(at, target) bool
    +score(at, now, want, target, obstacle_m) float
    +choose(at, now, target, obstacle_m) Command
  }
  class DriveLink {
    +refused: str
    +drive(cmd) None
    +cam(pan, tilt) None
    +finish() None
    -_keep(ws, stop) None
  }
  class Goal {
    +update(objects, at, t_us, by_size) TargetFix
  }
  class Limits {
    +r_min_m(v) float
    +top_speed(d_lens_m) float
  }
  ChaseSkill --> Planner
  ChaseSkill ..> Goal : TargetFix
  Planner --> Limits
  DriveLink ..> ChaseSkill : sends its Command
```

- **What changed from the draft above, and why:**

| Draft | As built | Why |
|---|---|---|
| turn rate key `rate` | `yaw_rate`; any nack without an `id` ends the run | the bridge reads no other key and refused every drive, unnoticed (final review C1) |
| resend every 0.2 s | resend only 0.5 s after the last command (`FRESH_FOR_S`), commands spaced ≥ 0.08 s (`MIN_GAP_S`), STOP at once | a stalled engine is left to the bridge's deadman; floor chase 1 hit the bridge's 25/s limit (39/s) |
| `ramp` on a fixed 0.1 s | the real time between ticks (≤ 0.3 s), and `w` clamped to `r_min(v)` | the loop ticks once per picture (~5-10 Hz) |
| search: sweep, one blind turn | sweep 0, −45, 45, −90, 90 (0.8 s of still pictures each), half a turn, sweep again, `not_found` | the map drops pictures while the camera moves or the tank turns > 45 °/s |
| spin offered beyond 70° | **only** a spin beyond 35°, until 15° left (`SPIN_FROM_DEG`, `SPIN_UNTIL_DEG`) | chase 5 swept past a ball 40° off (a slower tank curves *wider*); chase 6 overshot 15° (§157.1-§157.2) |
| arrival only when facing it | close but > 10° off: turn on the spot to face it | driving on would pass it |
| keep-clear from the tank's centre | from its front (the sonar) | the echo is measured there |
| a stale map ends the run | STOP at once, drive on when fresh, end after 2 s (`STALE_GIVE_UP_S`) | WiFi gaps of 0.12-0.32 s; chase 6 ended a second before arriving (§157.2) |
| — | standing with every curve blocked for 3 s ends `blocked` (`BLOCKED_GIVE_UP_S`) | chase 11 stood 4 minutes before a box (§157.5); going around is slice 2 |
| `goto ball` | `goto <thing>`: "ball" or any floor word, never `person` | no ball to hand; YOLO-World named a bottle "person" 31 times in chase 2 |
| `config/drive.yaml` any values | limits may only be made more careful (`AT_MOST` / `AT_LEAST`) | safety never traded |

- **Floor results** (design-notes §157): ball 40° right at 78 cm, 90° right, behind, rolled away (followed it 3.4 m), all `done`, ending 37-58 cm from the ball (sonar); a box in the path ends `blocked` without touching it; the phone STOP ends the run (`STOPPED`); Ctrl-C stops the tracks in 0.20 s and exits cleanly; the speed table is within ±1.5 cm/s.
- **Known, not fixed:** the half turn is timed (spun ~210°); the first fix of a ball seen at the picture's edge while the camera turns can be off (chase 7 spun to 69° for a ball at 40°); going around obstacles is slice 2.


## 18. Module 2 slice 2: explore without bumping (owner, 2026-10-27, spec 9, design-notes §159 — approved 2026-10-27: "implement")

### 18.0 Scope and plans
- **Spec 9**, in three plans built and floor-checked in order:
  - **Z3 (seeing):** `DepthCoreml`, `CameraAngle`, `DepthScaler`, `HeightPoints`, the camera's tilt fix in `CameraModel`, the live view's depth;
  - **Z4 (the room map):** `SonarModel`, `RoomMap`, `MapSnapshot`, `cq-map`;
  - **Z5 (driving on the map):** `ClearanceMap`, `RoutePlanner`, the fan on the map, the goals, `RoamSkill`, the chase with routes, `cq-drive wander | explore | find`.
- **Nothing new to install:** the depth model is Apple's CoreML build already downloaded for Q0 (`tools/measure/models/da2s/DepthAnythingV2SmallF16.mlpackage`, copied to the git-ignored `ai-engine/models/`); distance transforms come from OpenCV (already a dependency); no scipy.
- **Frames as now** (§13): room x forward, y left, z up, origin where the tank started.

### 18.1 Files
| File | What | Plan |
|---|---|---|
| `adapters/depth_coreml.py` | `DepthCoreml`: the model, 518 × 392 in and out, resized back to the picture | Z3 |
| `domain/depth.py` | `CameraAngle`, `DepthScaler`, `HeightPoints`, `Marks` | Z3 |
| `domain/camera.py` | `CameraModel.tilt_fix_deg` (new field, 0 by default) | Z3 |
| `domain/objects.py` | `FrameGate` applies the current tilt fix to every picture's camera | Z3 |
| `domain/sonar_model.py` | `SonarModel` | Z4 |
| `domain/room_map.py` | `RoomMap`, `MapSnapshot` | Z4 |
| `app/map.py` | `cq-map [--host] [--record] [--replay]`: watch the map fill while the phone drives | Z4 |
| `domain/drive/clearance.py` | `ClearanceMap` (distance to the nearest obstacle, per cell) | Z5 |
| `domain/drive/route.py` | `RoutePlanner`, `aim_point` | Z5 |
| `domain/drive/goals.py` | `WanderGoal`, `ExploreGoal`, `FindGoal` | Z5 |
| `domain/drive/roam.py` | `RoamSkill` (wander / explore / find), shares the chase's stale / blocked rules | Z5 |
| `domain/drive/planner.py`, `chase.py` | the fan checks the clearance map; the chase aims along a route | Z5 |
| `domain/drive/sim.py` | `SimRoom` (boxes, an overhang) for simulated drives | Z5 |
| `app/drive.py` | `cq-drive wander [seconds] | explore | find <thing>` (`goto` removed, §18.13.22) | Z5 |
| `config/map.yaml` | heights, ranges, log-odds steps, costs (§18.9) | Z3-Z5 |

### 18.2 Classes
```mermaid
classDiagram
  class DepthCoreml {
    +infer(rgb) FloatArray  relative inverse depth, picture size
  }
  class CameraAngle {
    +update(cam, inv_depth, t_us) AngleFix
    +fix() AngleFix
  }
  class AngleFix {
    +tilt_fix_deg: float
    +trusted: bool
    +depth_tilt_deg: float
  }
  class DepthScaler {
    +fit(cam, inv_depth) ScaledDepth | None
  }
  class ScaledDepth {
    +range_m: FloatArray
    +a: float
    +c: float
    +floor_rows: int
  }
  class HeightPoints {
    +classify(cam, range_m) Marks
  }
  class Marks {
    +floor_xy: FloatArray
    +low_xy: FloatArray
    +high_xy: FloatArray
    +above_xy: FloatArray
  }
  class SonarModel {
    +update(room, pose, dist_m)
  }
  class RoomMap {
    +cell_m: float
    +update_picture(marks, t_us)
    +hit(xy, kind)
    +miss(xy, low_only)
    +blocked() BoolArray
    +seen() BoolArray
    +snapshot(pose, stale) MapSnapshot
  }
  class MapSnapshot {
    +t_us: int
    +pose: Pose
    +blocked: BoolArray
    +high: BoolArray
    +seen: BoolArray
    +stale: bool
    +depth_ok: bool
    +angle_trusted: bool
  }
  class ClearanceMap {
    +dist_m(x, y) float
    +free(x, y) bool
  }
  class RoutePlanner {
    +route(snap, clear, start, goal) list~XY~ | None
  }
  class RoamSkill {
    +tick(now_s, snap, fix, sonar_m, map_ok, cam_still) SkillOut
    +cancel() SkillOut
  }
  CameraAngle --> AngleFix
  DepthScaler --> ScaledDepth
  HeightPoints --> Marks
  RoomMap --> MapSnapshot
  SonarModel --> RoomMap
  ClearanceMap ..> MapSnapshot
  RoutePlanner ..> ClearanceMap
  RoamSkill --> RoutePlanner
  RoamSkill --> Planner
```

### 18.3 One picture (Z3 + Z4)
```mermaid
sequenceDiagram
  participant A as app loop
  participant G as FrameGate
  participant D as DepthCoreml
  participant C as CameraAngle
  participant S as DepthScaler
  participant H as HeightPoints
  participant M as RoomMap
  A->>G: camera_for(cap_us)
  G-->>A: CameraModel with the current tilt fix (or a skip reason)
  par in threads
    A->>D: infer(rgb)
    A->>A: detect(rgb)
  end
  D-->>A: inv_depth
  A->>C: update(cam, inv_depth, t_us)
  C-->>A: AngleFix (applied from the next picture; this one is re-made with it)
  A->>S: fit(cam fixed, inv_depth)
  S-->>A: ScaledDepth (or None: no floor in view)
  A->>H: classify(cam fixed, range_m)
  H-->>A: Marks
  A->>M: update_picture(Marks, t_us)
  Note over A,M: telemetry (50 Hz) also calls SonarModel.update(room, pose, dist_m)
```

### 18.4 Seeing (Z3)
- **`DepthCoreml(path)`:** `ct.models.MLModel(path, compute_units=ALL)` like the detectors; the picture is resized to 518 × 392 (the model's size; 4:3 within 1 %), the output resized back to the picture's size (`cv2.INTER_LINEAR`). It runs in a thread beside the detector (§17.3's loop); measured in the plan: depth + YOLO-World at VGA together must keep ≥ 5 pictures/s used (the driving loop's rate); if not, depth every second picture (`depth.every_n`).
- **`CameraAngle`** (design-notes §155):
  - **floor rows:** the bottom band of the picture between `NEAR_M` and `FAR_M` by the current camera, columns in the middle half; per row the median inverse depth;
  - a straight line `inv = p·row + q` is fitted (least squares, rows with a residual over 3σ dropped once); its zero row `row0 = −q/p` is the horizon;
  - the depth tilt: `atan((cy − row0) / fy)` (pinhole, undistorted), **plus `DEPTH_TILT_OFFSET_DEG` = 4.1°** (§155);
  - a picture's estimate counts only when the line fits (R² ≥ 0.98, ≥ 20 rows, `p` < 0); the fix is the **median over the last 1 s** of `depth_tilt − real_tilt_deg(servo)`;
  - **trusted** when |fix| ≤ **3°**; otherwise `tilt_fix_deg = 0` and `trusted = False` (spec 9 §5: the servo is used and the drive slows to 18 cm/s);
  - no good picture for 2 s: the fix stays, `trusted` stays as it was.
- **`CameraModel.tilt_fix_deg`:** added in `real_tilt_deg()`; `FrameGate` builds every picture's camera with the current fix, so the object tracker's floor trick (the ball) uses it too.
- **`DepthScaler.fit(cam, inv)`** (spec 7): on `cam.floor_mask()` pixels, `1 / expected_floor_depth = a·inv + c` by least squares (one 3σ trim); fails (None) with fewer than 500 floor pixels or `a ≤ 0`. `range_m = 1 / (a·inv + c)`, `inf` where `a·inv + c ≤ 0`.
- **`HeightPoints.classify(cam, range_m)`:** every 4th pixel in both directions (160 × 120 at VGA); point = lens + ray (unit) × range;
  - `z < FLOOR_M` (0.02): **floor**, out to `FREE_MAX_M` (3.0 m);
  - `FLOOR_M ≤ z < LOW_TOP_M` (0.10): **low** obstacle, out to `MARK_MAX_M` (2.0 m);
  - `LOW_TOP_M ≤ z ≤ CLEAR_M` (0.20, the owner's 20 cm): **high** obstacle, out to 2.0 m;
  - `z > CLEAR_M`: **above** (seen; passable under), out to 3.0 m;
  - points under the floor (z < −0.05) are dropped (bad depth).
  - **Low / high by height:** the sonar's beam is low on the front, so it can only vouch for what's under `LOW_TOP_M`; a box 15 cm tall gives low and high points, and the sonar never clears its high part.

### 18.5 The room map (Z4)
- **`RoomMap(size_m=8.0, cell_m=0.05)`:** 160 × 160 cells, the start at the centre, heading 0 along +x. Arrays: `low`, `high` (log-odds, float32), `seen` (bool).
- **`update_picture(marks)`:**
  - floor points: a **miss** on both `low` and `high` in their cell, `seen` = true;
  - low / high points: a **hit** on that layer, `seen` = true;
  - above points: `seen` = true only (a miss on `high`: the space up to 20 cm under them is open only if floor points say so).
  - **Fading only in view** follows from this: a cell is lowered only by a floor point seen in it now; cells out of view, in the blind zone or behind an obstacle get nothing.
- **Log-odds** (config): hit +0.85, miss −0.4, clamped to ±4; **blocked** when `low > 0.7` or `high > 0.7`.
- **`SonarModel.update(room, pose, dist_m)`** (each telemetry sample, at most 10 Hz used):
  - the sonar point = pose + `sonar_x_m` ahead; beam half-angle 12° (Q0);
  - an echo `d` < 4.0 m: a **low hit** on the arc at `d` (±12°, cells along the arc), **shared: each cell 1 / (cells on the arc)** (design-notes §167), and a **low miss** in the narrow cone (±4°) from 0.10 m to `d − 0.10`;
  - **never touches `high`**; no echo or `d ≥ 4.0` does nothing (spec 9 §5).
- **Edges:** cells outside the 8 × 8 m count as blocked (a soft fence).
- **`snapshot(pose, stale)`** → `MapSnapshot`: copies of `blocked`, `high` (for the view), `seen`, plus the pose, the stale flag (spec 7 §4), `depth_ok` (a depth picture in the last 1 s) and `angle_trusted`.
- **`cq-map`:** the map pipeline only (no driving); live view of the map as an image (blocked low red, blocked high orange, seen grey, unseen black) with the tank's pose; `--record` / `--replay` like `cq-record`.

### 18.6 Routes and the fan (Z5)
- **`ClearanceMap(snap)`:** `cv2.distanceTransform` on the free cells (unseen counts as free here) at 5 cm → metres to the nearest blocked cell; computed once per snapshot (~1 ms).
- **`RoutePlanner.route(snap, clear, start, goal)`:** A* on a **10 cm grid** (each cell = the worst of its 2 × 2), 8-connected:
  - **not allowed:** clearance < `ROBOT_R_M` (0.15: half the tank's width + a margin);
  - **cost** per step: length × (1 + `NEAR_W` · max(0, 0.35 − clearance) / 0.20 + `UNSEEN_W` if unseen) with `NEAR_W` 3, `UNSEEN_W` 1;
  - the start cell is always allowed (the tank may be near a wall), and so is the goal's cell for the chase (the ball sits on the floor);
  - none → `None`. Budget: ≤ 20 ms in Python on 80 × 80 (measured in the plan; if over, the route is kept and re-planned every second tick).
- **`aim_point(route, at, ahead_m=0.5)`:** the point 0.5 m along the route from the nearest route point; the last point when the route is shorter.
- **The fan on the map:** `Planner.choose(at, now, target, obstacle_m, clear)`: every rolled-out pose whose clearance (from `clear`) is under `ROBOT_R_M − 0.03` scores `blocked` (−10). The sonar's `obstacle_m` check and the 30 cm hard stop stay as in slice 1.

### 18.7 Goals and the skill (Z5)
- **`WanderGoal(seconds | None, rng)`:** a destination 1.5–2.0 m away among cells with clearance ≥ 0.30 and seen-free, scored by `cos(bearing) + 0.5·openness + noise(0.3)`; a new one when within 0.4 m, every 6 s, or when no route; done when `seconds` have passed.
- **`ExploreGoal`:** frontier cells = seen-free cells next to unseen ones (10 cm grid), grouped (8-connected); groups under 30 cm (3 cells) dropped; the destination is the group point with the cheapest route; none reachable → done. Refuses to start without depth (`depth_ok` false).
- **`FindGoal(thing, inner)`:** `inner` is wander or explore; each tick the slice-1 `Goal` (§17.5) is asked for `thing`; a fix → hand over to the chase.
- **`RoamSkill`:**
```mermaid
stateDiagram-v2
  [*] --> look : start (camera ahead, map filling)
  look --> drive : a destination with a route
  look --> done : explore, nothing reachable
  drive --> drive : new destination / route every tick
  drive --> look : no route (a turn on the spot, 360 deg in 90 deg steps, camera ahead)
  look --> drive : a route after the look
  look --> other : wander, still no route: a new destination
  other --> drive
  drive --> chase : find - the thing confirmed (the chase from slice 1, aiming along routes)
  drive --> done : wander time up
  drive --> held : stale map (STOP at once)
  held --> drive : fresh
  held --> failed : stale 2 s
  drive --> failed : sonar < 30 cm, not the target (blocked); STOP; Ctrl-C
  chase --> done : arrived
  done --> [*]
  failed --> [*]
```
- **Speeds:** the slice-1 cap (25 cm/s); **18 cm/s** while `angle_trusted` is false or `depth_ok` is false (spec 9 §5).
- **The chase with routes:** when a map is given, `ChaseSkill` aims at `aim_point(route to the ball)` instead of the ball; arrival, the arrival turn and the sonar's echo-is-target test still use the ball itself. No route → the slice-1 rule (`blocked` after 3 s standing).

### 18.8 Safety (spec 9 §5)
- Unchanged: the Uno brake, the deadman, STOP, Ctrl-C, Plan R3, the 25 cm/s cap.
- **The sonar has the last word:** an echo under `clear_m` (0.30) that isn't the target ends the run `blocked`, whatever the map says (slice 1's rule, kept in `RoamSkill`).
- **No invented free space:** no echo clears nothing; the sonar never lowers `high`; unseen is never "known free" (routes may cross it only at extra cost, and only the camera turns it into seen).
- **Depth down:** marks from the sonar only, 18 cm/s, explore refuses, a printed reason.

### 18.9 `config/map.yaml` (defaults)
```yaml
heights: {floor_m: 0.02, low_top_m: 0.10, clear_m: 0.20}   # owner: 20 cm (design-notes §159)
ranges: {mark_max_m: 2.0, free_max_m: 3.0, sonar_max_m: 4.0}
depth: {every_n: 1, tilt_offset_deg: 3.0, trust_deg: 3.0}   # 4.1 in the design; 3.0 measured (§18.11)
map: {size_m: 8.0, cell_m: 0.05, hit: 0.85, miss: -0.4, clamp: 4.0, blocked: 0.7}
route: {cell_m: 0.10, robot_r_m: 0.15, near_w: 3.0, unseen_w: 1.0, aim_m: 0.5}
```
`clear_m` and `robot_r_m` may only be made larger (the "more careful only" rule, §17.10); for the map (Plan Z4, §18.12): `hit` and `clamp` only larger, `miss` only less negative, `blocked` only smaller (above 0), `sonar_max_m` only smaller.

### 18.10 Tests
- **Z3:** a made-up depth picture from `expected_floor_depth()` with a known tilt (and a −4.1° model shift) → `CameraAngle` within 0.2°; a fix over 3° → untrusted; `DepthScaler` recovers `a`, `c`; `HeightPoints` on a scene with a 10 cm box (low + high) and a board at 18 cm (high) and one at 30 cm (above); the ball's floor position moves with the tilt fix.
- **Z4:** an echo marks the arc low and clears the cone's low only; no echo changes nothing; a high mark survives a sonar sweep; a floor point lowers a mark, a cell out of view keeps it; the edge counts as blocked; a replayed recording rebuilds the same map.
- **Z5:** routes on drawn maps (around a box, out of a U, none); the clearance; the fan never picks a curve into the clearance; wander keeps moving for 60 s in `SimRoom`; explore ends with ≥ 80 % of the reachable floor seen; find hands over to the chase; simulated drives never come closer than 15 cm (centre to obstacle edge minus half-width); depth down → 18 cm/s and explore refuses.
- **Floor (spec 9 §6):** the angle within 1°; no obstacle ≥ 10 cm wrongly free within 1 m incl. a board at ~18 cm; wander 2 min without a touch; explore ≥ 80 %; the chase around a box; find the ball out of sight.

### 18.11 As built (Plan Z3, 2026-10-28; design-notes §161)
- **Files** (all in `ai-engine/`):
  - `domain/depth.py` (`Heights`, `Ranges`, `DepthSettings`, `MapConfig`, `depth_tilt_deg`, `AngleFix`, `CameraAngle`, `DepthScaler`, `ScaledDepth`, `HeightPoints`, `Marks`, `Seeing`, `Seen`);
  - `domain/camera.py`: `CameraModel.tilt_fix_deg`, `undistorted_grid(cal)` (cached per calibration, under a lock), `ray_norms()`, `unit_rays(stride)`; `domain/objects.py`: `FrameGate.tilt_fix_deg`, `ObjectPipeline.set_tilt_fix`;
  - `adapters/depth_coreml.py` (`DepthCoreml`), `adapters/map_config.py` (`load_map_config`), `adapters/rerun_view.py` (`depth`, `marks`, `angle`);
  - `app/objects.py` (`cq-objects` with depth: `load_depth`, `depth_due`, `see_off_loop`; `--depth-model`, `--no-depth`), `app/drive.py` (`cq-drive` keeps the camera angle up to date; `--no-depth`); `config/map.yaml`;
  - the model `models/DepthAnythingV2SmallF16.mlpackage` (git-ignored; copied from `tools/measure/models/da2s/`);
  - tests `test_depth.py`, `test_map_config.py`, `test_depth_coreml.py` (skipped without the model), additions to `test_camera.py`, `test_objects.py`, `test_objects_app.py`; the AI engine suite is 310 tests.
- **Changes from §18.4, with the reason:**
  - **The model gives depth along the camera's axis**, not along each pixel's ray: `DepthScaler` fits `1 / axis depth` and `range = ray_norm / (a·inv + c)` (`ray_norms()`).
  - **The floor line is fitted in the undistorted image height `y_n`**, not the pixel row (the lens bends rows); the horizon is `y_n0 = −q/p`, the tilt `atan(y_n0) − offset`, and inverse depth grows toward the bottom of the picture, so the check is `p > 0`.
  - **The correction is 3.0°, not 4.1°**, measured against a taped ball in five recordings (design-notes §161.2), and **tilt0 0.7°, not 3.3°** (owner): the camera sits 0.7-4.0° lower than the servo says and changes between power-ons, so the 3° trust window is centred on where it really sits.
  - **A fix needs 3 estimates** in the window (`MIN_ESTIMATES`) and comes in 0.05° steps (`FIX_STEP_DEG`), so one odd picture cannot move it and the depth cache is not rebuilt for noise.
  - **`DepthScaler`** uses every 3rd floor pixel (speed) and refuses a fit with R² < 0.9 or with no spread in the floor's depth (a wall filling the picture gave nonsense marks).
  - **Seeing runs off the event loop** (`see_off_loop`, `asyncio.to_thread`; ~25 ms a picture on the M1), so telemetry and the drive keep ticking; `cq-drive` works out only the angle for now (no map until Z4).
  - **`config/map.yaml` is checked:** unknown keys refused; `clear_m` only larger, `floor_m` and `trust_deg` only smaller; `low_top_m` ≤ `clear_m`; `every_n` a whole number ≥ 1.
  - **A missing or damaged model file:** a plain message and the run carries on without depth.
- **Measured on the floor** (design-notes §161): 18.8 pictures / s with depth (`every_n` stays 1); the depth tilt within 0.62° of the truth in five recordings; the 1 m ball at 93 / 101 cm and the 2 m ball at 223 cm; the bed's lower edge (15 cm up) marked high and a 10 cm box low, neither shown as floor within 1 m; depth puts things ~10 cm near (the safe side).
- **Known limit found:** the ball finder's roundness (0.55-0.66 against 0.66, the ball's blue spots) missed the ball in two recordings at the right tilt: a follow-up after Plan Z3.

```mermaid
classDiagram
  class Seeing {
    +angle: CameraAngle
    +scaler: DepthScaler
    +heights: HeightPoints
    +see(cam, inv, t_us) Seen
    +angle_only(cam, inv, t_us) AngleFix
  }
  class CameraAngle {
    +update(cam, inv, t_us) AngleFix
    +fix() AngleFix
  }
  class DepthScaler {
    +fit(cam, inv) ScaledDepth
  }
  class HeightPoints {
    +classify(cam, range_m) Marks
  }
  class AngleFix {
    +tilt_fix_deg: float
    +trusted: bool
    +depth_tilt_deg: float
    +n: int
  }
  class Seen {
    +fix: AngleFix
    +cam: CameraModel
    +scaled: ScaledDepth
    +marks: Marks
  }
  class DepthCoreml {
    +infer(rgb) inv
  }
  class ObjectPipeline {
    +set_tilt_fix(deg)
  }
  Seeing --> CameraAngle
  Seeing --> DepthScaler
  Seeing --> HeightPoints
  Seeing ..> Seen
  CameraAngle ..> AngleFix
  DepthCoreml ..> Seeing : inverse depth
  Seen ..> ObjectPipeline : tilt fix (see_off_loop)
```

### 18.12 As built (Plan Z4, 2026-10-29; design-notes §162)
- **Files** (all in `ai-engine/`):
  - `domain/room_map.py` (`RoomMap`, `MapSnapshot`, `map_image`), `domain/sonar_model.py` (`SonarModel`);
  - `domain/depth.py`: `MapSettings` and `Ranges.sonar_max_m`; `adapters/map_config.py` reads the `map:` section; `config/map.yaml`;
  - `app/map.py` (`cq-map <recording> | --live [--record DIR] [--no-depth] [--no-view]`: `MapRun`, `run_replay`, `run_live`, `report`, `status`); `adapters/rerun_view.py` `room_map`;
  - tests `test_room_map.py`, `test_sonar_model.py`, `test_map_app.py`, additions to `test_map_config.py`; `tests/fake_bridge.py` streams a real picture, stops pictures after a time, and reports the servos; the AI engine suite is 362 tests.
- **Changes from §18.5, with the reason:**
  - **One step per cell per picture**, however many points fall in it (a near cell gets thousands), and **a hit beats a miss** in the same cell in the same picture (a box's foot): one picture can't saturate the map, and the map never invents free space (owner-approved with the plan).
  - **The sensor never marks seen** (spec 9 §5: only the camera turns unseen into seen), and an echo under 20 cm marks only its arc (no cone).
  - **`MapSnapshot.cell_m`** (the picture needs it to place the tank); the tank's marker is left out when it is off the map.
  - **"More careful only" the right way round** (final review): the plan had `blocked` "not lower"; a higher level makes fewer obstacles, so it may only go down; `clamp` only up, `sonar_max_m` only down.
  - **`MapRun`** holds the pipeline (pose from `ObjectPipeline` with no detector, `Seeing`, `RoomMap`, `SonarModel`); the live loop runs the depth model and `Seeing` in worker threads and `update_picture` (< 10 ms) and the sensor on the event loop, so the map has one writer.
- **Measured on the floor** (design-notes §162): 10-22 map updates a second; a 10 cm box marked low and remembered after the tank moved and turned; the bed's 15 cm edge marked high, settled where the owner's tape put it (1.22 m) and never cleared by the sensor; replays give the same map.
- **Left for Plan Z5** (final review minors): work out stale when the snapshot is taken (and on picture timeouts); report a crashed link or camera task; refuse a positive `miss`.

```mermaid
classDiagram
  class MapRun {
    +p: ObjectPipeline
    +room: RoomMap
    +sonar: SonarModel
    +seeing: Seeing
    +on_telem(s)
    +on_text(text)
    +gate(frame, rgb) CameraModel
    +apply(seen, t_us)
    +snapshot(t_us, stale) MapSnapshot
  }
  class RoomMap {
    +n: int
    +low: float32[n,n]
    +high: float32[n,n]
    +seen: bool[n,n]
    +cells(xy) intp[]
    +hit(cells, layer)
    +miss(cells, layer)
    +update_picture(marks, t_us)
    +blocked() bool[n,n]
    +is_blocked(x, y) bool
    +snapshot(t_us, pose, stale, angle_trusted) MapSnapshot
  }
  class SonarModel {
    +update(room, pose, dist_m, t_us) bool
  }
  class MapSnapshot {
    +t_us: int
    +pose: Pose
    +cell_m: float
    +blocked: bool[n,n]
    +high: bool[n,n]
    +seen: bool[n,n]
    +stale: bool
    +depth_ok: bool
    +angle_trusted: bool
  }
  MapRun --> RoomMap
  MapRun --> SonarModel
  MapRun --> Seeing
  SonarModel ..> RoomMap : low only
  RoomMap ..> MapSnapshot
```

### 18.13 Revision 2: driving on a cost map (owner, 2026-10-30, design-notes §166 — approved 2026-10-30, Plan Z6)

**Why.** Plan Z5's floor runs 1-3 each found a case the driving rules got wrong, and each fix was another rule (unseen space grown 30 cm round marks, the escape exception, "no part deeper in" sums on two maps, a 4× weight for narrow places, the reverse's track rules); each broke another case (design-notes §164-§165.2). Spec 0 §1.1 principle 3: general before special. This revision replaces those rules with the standard model real robots use (ROS 2 Nav2: a cost map, a footprint check, a local planner scoring moves by cost, and recovery behaviours). It replaces §18.6, §18.7's "look" and the §164-§165 additions; §18.3-§18.5 (seeing, the room map) stay.

**One idea for a child:** every 5 cm square of the floor has a price. Things the tank has seen are walls it can't drive into; near them the price rises; floor it has never seen costs something, so it goes there slowly and head-first, where its eyes are. It picks the cheapest good move, and when every move is too dear it tries the standard ways out, then says `blocked`.

#### 18.13.1 The costs (`CostMap`, replaces `ClearanceMap`)
Per 5 cm cell, from one `MapSnapshot`:

| Cell | Cost | Moves |
|---|---|---|
| **lethal:** `blocked` (low or high above the log-odds level) or outside the map | 1 | the body keeps `KEEP_OUT_M` from it (§18.13.2) |
| **near:** free, near a lethal cell | the near cost below, at most `NEAR_COST` (0.8) | allowed, dearer the closer |
| **unknown:** never seen and never driven over | + `UNKNOWN_COST` (0.3) | allowed forward and turning; **never backward** (§18.13.4) |
| **free:** seen or driven over, far from anything | 0 | allowed |

- `d` = distance from a point to the centre of the nearest lethal cell (`cv2.distanceTransform`, once per snapshot, as today).
- **The near cost has two readers** (one meaning each):
  - **the fan, at the body's outline points:** `NEAR_COST` × (`NEAR_OUT_M` − d) / (`NEAR_OUT_M` − `KEEP_OUT_M`), clipped to 0..`NEAR_COST`, with `NEAR_OUT_M` 0.20 - zero 20 cm from the outline, full at the keep-out;
  - **routes, at the tank's centre:** `NEAR_COST` × (`NEAR_C_M` − d) / (`NEAR_C_M` − `body_half_w_m`), clipped the same, with `NEAR_C_M` 0.40.
- **A cell's cost** = min(0.95, near + unknown); lethal is 1.
- **Nothing is grown into unknown space.** A box's hidden back is unknown: dearer, slower, never forbidden until seen. The trade-off is the owner's (§166): something never seen can be touched, slowly and never head-on (the sonar, `clear_m` 10 cm, and the Uno's 15 cm brake look forward).
- **The body is a sensor too:** the cells under the tank's footprint (shrunk 2 cm all round for pose drift) get a floor observation in `RoomMap` - a miss on low and high, `seen` true - at most 10 times a second and one step per cell per update, like the sonar (Z4's evidence rule): the floor the tank stands or drove on is free. `RoomMap.body_over(pose, footprint)`.

#### 18.13.2 One body check (`Footprint`)
> **Superseded by §18.13.14 (2026-10-31, design-notes §171-§172):** the body as a whole, exact gaps from its rectangle; the per-point rule below froze beside one mark (5 cm rounding). The objection to a body-wide rule below is answered there.

- The outline of `Limits`' rectangle (front 13, rear 9, half-width 11.5 cm, design-notes §163), a point every 2.5 cm, posed along a move at most 5° / 2.5 cm apart (as §164 built).
- **The one rule: no point of the body's outline comes nearer than `KEEP_OUT_M` (7.5 cm, about one cell, to the obstacle cell's centre) to a known obstacle; a point already nearer may not come any nearer.** Each outline point is checked against its own start (the points move with the body, so "this point" is well defined).
  - Why 7.5 cm: the map's cells are 5 cm, so a free cell next to an obstacle cell can be 0-5 cm from the real surface. Checking only "inside an obstacle cell" would have allowed run 2's left turn by the bed (the rear corner swings to 14.6 cm, the panel's cell started at 15 cm).
  - Why per point: a body-wide rule ("the nearest point never nearer", or a sum) let one part move in while another moved out; per point, run 2's left and right turns and driving on are refused, as they should be.
  - Everything else about nearness is cost, so a tank near something moves away by choice, with no escape exception.
- The same check for every move: curves, a turn on the spot (only the way it turns), backing up, and the chase's last turn.

#### 18.13.3 Choosing a move (`Planner`, the fan)
- The fan as today (slice 1's curves, turns on the spot beyond 35°, the ramps), each rolled out 1.5 s.
- **Score** = progress toward the aim point − heading still off − steering change (slice 1, §17.4) − `COST_W` (4) × the **mean over the move of the highest cost the outline meets at each pose** (as built: the highest alone is met at the start of every move beside a wall, so it couldn't tell moving away); forbidden moves are left out.
- **Speed from cost:** `c` = the highest cost the outline points meet over the first 0.5 m of the chosen move's roll-out; the top speed = `v_top` − (`v_top` − `v_min`) × `c` - 25 cm/s on open seen floor, toward 18 cm/s near things or on unknown floor, never a crawl below `v_min`. The 18 cm/s for an untrusted angle or no depth stays (spec 9 §5).
- **Routes (`RoutePlanner`)** use the same costs: A* on the 10 cm grid (each cell the dearest of its 2 × 2), step cost = length × (1 + `ROUTE_COST_W` (6) × cell cost); a cell is closed only when its centre is nearer than `body_half_w_m` to a lethal cell (the body would overlap going straight); the start cell is always open. Room to turn round comes from the near cost, not from a rule; doorways stay open.
- **Goals** as §18.7: wander picks free, seen spots 1.5-2 m away; explore picks the cheapest reachable frontier (seen free cells next to unknown, groups ≥ 30 cm); find hands over to the chase.

#### 18.13.4 When nothing is possible: recovery (standard, in order)
Triggered when no move is allowed or no move makes progress for `STUCK_S` (3 s), or there is no route:
1. **look** - stand, pan the camera to −90°, −45°, 45°, 90° (1 s each) and back: the map learns the floor beside the tank; then plan again.
2. **turn** - turn on the spot (90°, the way the footprint check allows, cheaper way first), then plan again.
3. **back up** - straight back at `v_min`, at most 20 cm, **only over known-free cells** (seen or driven over): nothing senses behind the tank, so it never backs onto floor it doesn't know. Re-checked every tick.
4. **give up** - `blocked`.
- A recovery that ends in a move that makes progress (the tank 0.3 m from where recovery began) resets the sequence; recovery starting again within 0.3 m of the last one continues the sequence where it left off. One rule set for wander, explore, find and the chase's routes.

```mermaid
stateDiagram-v2
  [*] --> start_look : camera ahead 1 s
  start_look --> drive
  drive --> drive : cheapest allowed move along the route
  drive --> look : stuck (no allowed move / no progress 3 s / no route)
  look --> drive : a move found
  look --> turn : still stuck
  turn --> drive : a move found
  turn --> back : still stuck (or no turn allowed)
  back --> drive : a move found
  back --> blocked : still stuck (or no known-free floor behind)
  drive --> chase : find - the thing confirmed
  drive --> done : wander time up / explore nothing left
  drive --> held : stale map (STOP at once)
  held --> drive : fresh
  held --> failed : stale 2 s
  drive --> failed : sonar echo < clear_m not the target; STOP; Ctrl-C
  chase --> done : arrived
```

#### 18.13.5 Classes (as built, Z6 review 2026-10-31)
```mermaid
classDiagram
  class RoomMap {
    +update_picture(marks, t_us)
    +body_over(pose, front_m, rear_m, half_w_m, t_us) bool
    +snapshot(t_us, pose, stale, angle_trusted) MapSnapshot
  }
  class CostSettings {
    +keep_out_m, near_out_m, near_c_m, near_cost, unknown_cost
    +cost_w, route_cost_w, stuck_s, back_m
  }
  class CostMap {
    +lethal, seen, known_free: bool[n,n]
    +dist: float[n,n]
    +cell_of(x, y) / centre(ix, iy)
    +dist_m(x, y) / dist_many(xy) / seen_at(x, y)
    +marks_within(x0, y0, x1, y1) FloatArray
    +outline_cost(xy) FloatArray
    +centre_cost(half_w) FloatArray
  }
  class Footprint {
    +outline, body: FloatArray
    +world(p, pts) FloatArray
    +dense(at, poses) list~XYTh~
    +allowed(cost, at, poses) bool
    +gaps(poses, marks) FloatArray
    +highest_cost(cost, at, poses, ahead_m) float
    +mean_cost(cost, at, poses) float
    +spin_poses(at, left, deg)$ / back_poses(at, length_m)$
  }
  class Planner {
    +fan(at, target, now, far_m, cost) list~Command~
    +choose(at, now, aim, obstacle_m, cost, far_m) Command
    +can_spin(at, cost, left, deg) bool
    +speed_cap(cost, at, cmd) float
  }
  class RoutePlanner {
    +route(cost, start, goal) list~XY~
    +costs(cost, start) FloatArray
    +grid_of(x, y) / nearest(...)
  }
  class Recovery {
    +step: look | turn | back | blocked
    +start(now_s, at)
    +progress(at)
    +tick(now_s, at, cost) Out | None
  }
  class ProgressWatch {
    +reset()
    +ok(now_s, at) bool
  }
  class TurnMeter {
    +deg: float
    +reset()
    +update(th_rad) float
  }
  class WanderGoal {
    +destination(now_s, at, cost, planner) XY | None
    +drop()
  }
  class ExploreGoal
  class RoamSkill {
    +tick(now_s, at, snap, fix, sonar_m, map_ok, cam_still) SkillOut
  }
  class ChaseSkill {
    +tick(now_s, at, fix, sonar_m, map_ok, cam_still, snap) SkillOut
  }
  RoomMap ..> CostMap : snapshot
  CostMap --> CostSettings
  Planner --> Footprint
  Recovery --> Footprint
  Recovery --> TurnMeter
  ProgressWatch --> Recovery : progress
  RoamSkill --> Planner
  RoamSkill --> RoutePlanner
  RoamSkill --> Recovery
  RoamSkill --> ProgressWatch
  RoamSkill --> WanderGoal
  RoamSkill --> ExploreGoal
  RoamSkill --> ChaseSkill : find
  ChaseSkill --> Planner
  ChaseSkill --> RoutePlanner
  ChaseSkill --> Recovery
  ChaseSkill --> ProgressWatch
  ChaseSkill --> TurnMeter : the search turn
  Planner ..> CostMap
  RoutePlanner ..> CostMap
  Footprint ..> CostMap : gaps to marks_within
```

#### 18.13.6 One tick
```mermaid
sequenceDiagram
  participant L as drive loop
  participant M as RoomMap
  participant C as CostMap
  participant S as RoamSkill
  participant R as RoutePlanner
  participant P as Planner
  participant F as Footprint
  L->>M: body_over(pose) (each telemetry)
  L->>M: snapshot()
  L->>S: tick(at, snap, sonar, ...) (asyncio.to_thread: off the event loop)
  S->>C: CostMap(snap) (once per snapshot)
  S->>R: route(cost, at, goal)
  R-->>S: route (or none: recovery)
  S->>P: choose(at, now, aim, echo, cost)
  P->>F: allowed / mean_cost per move
  F-->>P: scores
  P-->>S: best move (or STOP: recovery)
  S-->>L: Command (+ camera)
```

#### 18.13.7 Removed
`GROW_UNSEEN_M` and the grown map; `MAP_CLEAR_M` / `FRONT_CLEAR_M` / `BODY_CLEAR_M` / `SIDE_MARGIN_M` (one `KEEP_OUT_M` instead); the escape exception (`ESCAPE_M`); the "no deeper in" sums and the two-map check; `TIGHT_W` / `turn_room_m`; the look's camera pans as a special case, `STUCK_LOOKS`, `LOOK_ROUNDS`; the reverse's track and "not twice" rules. Kept: the sonar's stop (`clear_m`), the stale rule, 18 cm/s when unsure, the ramps, the measured body, reverse only at `v_min`.

#### 18.13.8 Config (`config/map.yaml`, `cost:`)
```yaml
cost: {keep_out_m: 0.075, near_out_m: 0.20, near_c_m: 0.40, near_cost: 0.8, unknown_cost: 0.3, cost_w: 4.0, route_cost_w: 6.0, stuck_s: 3.0, back_m: 0.20}
```
More careful only (§17.10): `keep_out_m`, `near_out_m`, `near_c_m`, `near_cost`, `unknown_cost` may only be raised; `back_m` only lowered.

#### 18.13.9 Tests
- **Costs:** lethal / near / unknown / free values on drawn maps; the body over cells clears them (and not beyond its shrunk footprint).
- **Footprint:** a move into a lethal cell is forbidden, next to it allowed but dear; a turn on the spot checked only its own way.
- **The three floor runs as drawn maps:** run 2 (bed panel right, leg ahead-right, the way on behind-left), run 3 (one small mark ahead-left, unknown round the tank) and the wall beside the tank: none ends `blocked` while a way exists; no outline point ever enters a lethal cell.
- **Recovery:** the order look → turn → back → `blocked`; backing only over known-free cells; progress resets it.
- **Simulated rooms** (`SimRoom`): all of today's (wander, explore ≥ 80 %, doorways 46 / 60 / 80 cm, the ball by the sofa, the box on the route) plus the three floor-run layouts, with **today's bar unchanged: the body never nearer than 5 mm to any box**. If a case fails only on a box the tank never saw, it is reported to the owner, not passed by lowering the bar.
- **Floor (spec 9 §6):** wander 2 min, explore, goto ball round a box, find the ball - as Plan Z5 Task 9.

#### 18.13.10 Checked on the floor-run recordings (scratch script, the rules above, 2026-10-30)
- **Run 1 (wander, 2 min):** the speed from cost along the path it drove: median 25 cm/s, the lowest tenth 23.8, never 18 - smooth driving stays.
- **Run 3 (stuck 12 s, blind zone):** both turns on the spot allowed (outline cost 0.70: unknown floor round it); straight on refused (the small mark ahead) - it would turn and go on.
- **Run 2 (beside the bed):** every move refused, backing up included - the map has the leg's cell overlapping the tank's side (the 5 cm cells), so no point may move. With the keep-out the tank wouldn't have driven in there (the bed was seen ~4 s before it did); if it happens anyway it ends `blocked`, the safe answer.

#### 18.13.11 Plan
Owner (2026-10-30): a new plan, **Z6 - the cost map**, on branch `plan-z6` from `plan-z5`: replaces the rules above, keeps the rest of Z5; Z5's floor checks folded into Z6's; both merge to `main` together after Z6's floor checks.

#### 18.13.12 Wander that explores; obstacles marked to 1.5 m (owner, 2026-10-30, design-notes §169 - approved: "do both a and b")
**Found on Z6 floor run 1 (wander, 70 s, replayed through the code):** the tank drove 12.5 m but stayed in a 2 × 3 m strip beside the bed, turning back at its ends. Two causes:
1. **Wander only aimed at seen floor** (§18.7), so the far side of the bed - never seen - was never a destination; at the bed's edge every candidate lay behind or beside it.
2. **The map shrank the room:** 6.5 m² marked as obstacles; 86 of 108 wander candidates at the end were within 30 cm of a mark. One picture's own marks against the sonar's echo at the same moment (283 pictures): distance ratio 1.07 at 0.8-1.2 m, **0.97 at 1.2-1.6 m, 0.87 at 1.6-2.2 m** (about 25 cm too near at 2 m), and ~2/3 of the final marks were made from 1.5-2 m away, speckled.

**A - obstacles trusted to 1.5 m** (`ranges.mark_max_m` 2.0 → **1.5**, in `config/map.yaml` and the `Ranges` default). Floor and "above" stay at 3.0 m, so far floor is still seen (and far unseen floor still becomes known). Safety: anything is marked once it is within 1.5 m - 6 s ahead at 25 cm/s - and the sonar's echo, its 10 cm stop and the Uno's brake are unchanged. The simulated camera (`SimRoom.marks`, exact) is unchanged.

**B - wander explores** (`WanderGoal`): the same candidates (1.5 / 1.75 / 2.0 m every 10°), but
- **seen floor only, as before** - *changed while building:* with unseen floor allowed, the simulated tank 15 cm from a wall, facing along it, picked a spot **behind the wall** (the wall was beside it, out of the camera's view, so not yet on the map), turned towards it and touched the wall within 0.2 s (`test_no_turn_on_the_spot_scrapes_a_wall`). Seen floor plus the preference below does the same job the safe way, as explore does: the edge of what it has seen is new, driving there shows the next bit, and so on;
- **reachable only** - the route cost to the candidate's 10 cm grid cell (`RoutePlanner.costs`, one Dijkstra per pick) is finite; spots behind a wall are skipped rather than tried and dropped;
- **prefers places it hasn't been lately** - the goal remembers when the tank was last in each 25 cm cell (`VISIT_CELL_M`); a spot's novelty comes from the latest visit within 0.5 m of it (`VISIT_NEAR_M`): 1 if none, else min(1, age / `VISIT_FORGET_S` 60 s);
- score = `cos(bearing) + 0.5·min(clearance, 1) + NOVEL_W·novelty + noise(0.3)`, **`NOVEL_W` 2.0** - enough for an unvisited spot behind (−1 + 2) to beat a visited one ahead (+1), so it turns round to new places, and among new places it still prefers ahead (smooth driving).

Wander stays different from explore: explore goes to the cheapest frontier until none is left and ends `done`; wander drifts towards new places for its seconds, never ends early, and goes back to old places once they're forgotten (60 s).

```mermaid
classDiagram
  class WanderGoal {
    +seconds: float | None
    +rng: Random
    -_visits: dict[(int,int), float]  25 cm cells
    +destination(now_s, at, cost: CostMap, planner: RoutePlanner) XY | None
    +drop()
    +done(now_s) bool
    -_novelty(p, now_s) float
  }
  class RoutePlanner {
    +costs(cost, start) FloatArray
    +grid_of(x, y) (int, int)
  }
  WanderGoal ..> RoutePlanner : reachable spots
  WanderGoal ..> CostMap : clearance
  RoamSkill --> WanderGoal
```

**Tests:** wander needs seen open floor (nothing seen → `None`); skips spots it can't reach (walled in → `None`); after driving 2 m ahead and back it picks a spot > 0.5 m from that strip (old code: 0.35 m); a forgotten strip (200 s) is ahead again; obstacles 3 cm up at ~1.8 m are not marked but their floor is, at ~1.05 m they are; the wall-scrape case above. Suite 507 passed, 1 expected failure (§168).

**Measured (2026-10-30):**
- **A on floor run 1's recording:** obstacle area 6.5 → **2.1 m²**; usable wander spots at the end 22 → **42** of 108; the speckled ring round the start mostly gone.
- **B in simulated rooms** (the simulated camera sees exactly, 2 m all round): 5 × 5 m with a bed, 120 s - 0.5 m cells visited 40-44 (old 40-48), the drive's ~25 m allows only ~50; 7 × 7 m with a bed and two boxes, 240 s - 73-93, mean 85 (old 79-84, mean 82). **No real difference in simulation**: the perfect camera already shows the old wander the way round. The test that counts is the floor.

#### 18.13.13 Backing off a mark on the tank's own corner (owner, 2026-10-30, design-notes §170)
`Recovery._back_ok`: the outline's cells along the reverse must be known-free **or under the body at the start of backing** (its outline and whole-body grid cells at `at`); `Footprint.allowed` still applies, so no point gets nearer to a mark than it is. Floor run 2 ended `blocked` with a mark on the front-right corner and clear floor behind; now it backs off. Tests: `test_backs_off_a_mark_touching_its_front_corner` (was blocked), `test_never_backs_over_a_mark_behind` (guard). Replaces §18.13.10's run-2 outcome when the floor behind is known clear.

#### 18.13.14 The body as a whole, exact gaps (owner, 2026-10-31, design-notes §171, §172 - as built after the Z6 review)
Floor run 3 froze beside one false mark: each body point kept its own distance, read from 5 cm cell centres, so any slide past a mark read as "nearer". A first fix (body points measured exactly, a 5 mm allowance, an outline check) worked but was three rules and let the body creep 5 mm a decision (Z6 review 1-2); as built now it is one rule:

```mermaid
classDiagram
    class CostMap {
        +marks_within(x0, y0, x1, y1) FloatArray
        -_pad: BoolArray  the lethal cells, the map's edge lethal
    }
    class Footprint {
        +front_m, rear_m, half_w_m, lim_reach
        +allowed(cost, at, poses) bool
        +gaps(poses, marks) FloatArray
    }
    Footprint --> CostMap : marks_within (reach + keep_out round the move)
```

- `Footprint.gaps(poses, marks)`: per pose, the exact distance from the body's rectangle to the nearest mark (an obstacle cell's centre, or the map's edge); a mark inside the rectangle reads minus its depth (deeper is nearer).
- `Footprint.allowed(cost, at, poses)`: with `g0` = the gap at `at` and the marks within `sweep_r_m + keep_out_m` of the move:
  1. at every dense pose the gap stays `>= min(keep_out_m, g0)` - never into the keep-out from outside, never nearer than now from inside it; a mark entering the outline is a gap below 0, so review I1 (a leg under the front edge) is the same rule;
  2. if `g0 < SLIDE_MIN_M` (3 cm, owner) the last pose's gap must be larger than `g0` - no sliding along a thing whose cell overlaps the track.
- **The §18.13.2 objection** (a body-wide rule "let one part move in while another moved out"): from outside the keep-out nothing may enter it, as before; inside it, another part may come only as near as the nearest part already is - the body is never nearer anything than now. Run 2's turns by the bed stay refused (`test_run_2_beside_the_bed`).
- Exact, so no allowance: sliding along a wall or past a mark reads the same gap; a turn whose corner would pass 4 mm from a wall reads 0.4 cm, not 5. The look-out distance follows `keep_out_m` (raised keep-outs kept exactly).
- **B (obstacles only from 35 cm) was built and dropped** (owner, §172): with the simulator seeing like the real camera, a box's side seen only from closer than 35 cm stayed off the map and the body passed 3.6 mm from it; A alone unfreezes run 3.
- Tests: `test_one_mark_beside_the_body_never_freezes_it`, `test_beside_a_mark_still_never_nearer_than_now`, `test_no_creeping_nearer_a_little_at_a_time`, `test_a_raised_keep_out_is_kept_exactly`, `test_a_turn_is_checked_its_own_way` (clear margins: 9.1 / 6.4 cm), `test_no_sliding_along_a_wall_over_the_track`; the 46 cm doorway passes; `test_no_turn_on_the_spot_scrapes_a_wall[π/2, 0.15]` a strict known failure (the next design).

#### 18.13.15 Z6 review fixes (2026-10-31, design-notes §172)
- `Recovery._back_ok`: only **lethal** cells the body covers at the start count as passable (run 2's corner mark); unseen floor behind the tail does not.
- `ProgressWatch` (one "stuck" check for roam and chase) and `TurnMeter` (a turn measured from the pose, for recovery's turn and the chase's search turn) in `recovery.py`; `MOVED_M`, `TURNED_DEG` moved there.
- `WanderGoal(rng, lim)`: a destination needs `sweep_r_m + keep_out_m` (~25 cm) of room - a spot it can stand and turn on - in place of a separate 30 cm; `ROOM_W` 0.5 named; `NOVEL_W` 2's reason stated (to the side beats visited ahead by more than the noise; behind ties with ahead); `done()` removed (the skill keeps the time).
- `Recovery.tick` lost its unused `dt_s`; `PLAN_TRIES` 3, `BODY_GRID` 9 named.
- `SimRoom.marks(ranges=)`: obstacles only to `Ranges.mark_max_m` (1.5 m), as the real depth; `load_map_config` refuses a smaller `mark_max_m` (fewer camera obstacles).
- `cq-drive`: the skill's tick runs in `asyncio.to_thread` (6-21 ms of planning off the event loop; the snapshot is a copy).

#### 18.13.16 The play area, only when asked (owner, 2026-10-31, design-notes §174)
- **Command:** `cq-drive wander|explore|find ... --area M`. Without it nothing changes: the tank goes wherever it can reach, other rooms too (owner). M must be more than 0 (`goto` took no area; removed, §18.13.22).
- **One rule, in the cost map:** `CostMap(snap, s, ignore=None, area=(x, y, r))` - every cell whose centre is further than r from (x, y) is lethal, a wall like any other. Destinations, routes, the fan, the body's gap and the ways out all respect it with no change of their own. `RoamSkill(..., area_m=)` fixes (x, y) at the pose of its first tick with a fresh map and hands the same circle to its chase (`ChaseSkill.area`).
- **Wander:** spots are looked for 1.5-2 m away as before; only when none of those is open, seen and reachable, 0.5-1.25 m away (`WANDER_NEAR_RADII_M`) - a small play area or a small room. Wander without an area behaves as before.
- **The chase:** a target whose cell is lethal even with its own marks set aside (outside the area, inside a wall, under a high edge) can't be reached: the chase ends `blocked` at once (before: seen, stuck, lost, seen again - forever).
- **Not safety:** STOP, the deadman, the sonar stop and the body's keep-out are unchanged.

```mermaid
classDiagram
    class CostMap {
        +lethal: BoolArray
        +__init__(snap, s, ignore, area)
    }
    class RoamSkill {
        +area_m: float | None
        -_area: tuple | None
    }
    class ChaseSkill {
        +area: tuple | None
    }
    class WanderGoal {
        +destination(now_s, at, cost, planner) XY | None
        -_best(now_s, at, cost, planner, reach, radii)
    }
    RoamSkill --> CostMap : area=_area
    RoamSkill --> ChaseSkill : area
    ChaseSkill --> CostMap : area
    RoamSkill --> WanderGoal
```

#### 18.13.17 Turns on the spot over seen floor, unseen only as a last resort (owner, 2026-10-31, design-notes §176)
- `Footprint.turn_ok(cost, at, left, deg=90, seen=True)`: the body's rule (`allowed` over `spin_poses`) and, with `seen`, every cell the outline sweeps that the body doesn't cover now is seen on the map (outside the map: refused). `seen=False` is the body's rule alone.
- `Planner.can_spin(..., seen=True)` and the fan's / `_score`'s turn on the spot use `seen=True`: over unseen floor the fan offers only its forward curves.
- `Recovery._turn` uses `seen=False` (the last resort: nothing else was allowed - §166, unseen costs but is never forbidden).
- `ChaseSkill._spin` (the search turn): refused with `seen=True`, `planner.choose` toward a point 1 m off at heading + min(rest, `SEARCH_AIM_DEG` 170°) - curving round, the `TurnMeter` counting it; no curve allowed: the turn on the spot with `seen=False`; neither: sweep from here. Turning to face the ball at the end: `seen=False`.

```mermaid
sequenceDiagram
    participant Fan as Planner.fan / _score
    participant Rec as Recovery._turn
    participant Foot as Footprint.turn_ok
    Fan->>Foot: turn_ok(seen=True)
    alt sweep over seen floor
        Foot-->>Fan: allowed: offer the turn on the spot
    else unseen floor in the sweep
        Foot-->>Fan: refused: forward curves only
    end
    Note over Fan,Rec: every move refused for stuck_s: the ways out
    Rec->>Foot: turn_ok(seen=False)
    Foot-->>Rec: the body's rule alone (last resort)
```

#### 18.13.18 Find: look again at a maybe (owner, 2026-11-01, design-notes §179)
- `Detection.sure` (default True). `to_detections(..., maybe_score=None)` / `YoloWorld(model, vocab, maybe_score)`: candidates from min(`maybe_score`, the word's threshold) up are kept, `sure` = at or over the word's threshold. `detectors()` passes `MAYBE_SCORE` 0.15 (`domain/objects.py`).
- `ObjectPipeline.on_frame` locates sure detections for the tracker (unchanged); `maybes()` is every sighting of the newest used picture, sure and unsure (cleared every picture) - a single sure sighting the tracker hasn't listed is a maybe too (design-notes §181).
- `app/drive.py`: `nearest_maybe(maybes, goal.kind, at)`; `_tick` hands it to `RoamSkill.tick(..., maybe=)` in find only.
- `RoamSkill`: state `"check"` from `"drive"` when `_worth_checking` (≤ `CHECK_MAX_M` 3 m, cell not lethal - the area included - and not within `CHECKED_R_M` 0.5 m of a spot checked in `CHECKED_FORGET_S` 60 s). `_checking`: phase look - the camera to the spot (pan ±60°), halted, until `cam_still` pictures for `CHECK_LOOK_S` 1.5 s; phase closer - the route to within `CHECK_CLOSE_M` 1.0 m, the planner as in `_drive`, stuck or no route ends the check; then look once more. `CHECK_MAX_S` 15 s for the whole check. A confirmed fix takes over at any time (the existing find → chase branch runs first). `_end_check` remembers the spot.

```mermaid
classDiagram
    class Detection {
        +cls: str
        +score: float
        +box
        +sure: bool
    }
    class ObjectPipeline {
        +on_frame(f, size, dets, cam)
        +objects() list~ObjectEstimate~
        +maybes() list~Located~
    }
    class RoamSkill {
        +tick(now_s, at, snap, fix, sonar_m, map_ok, cam_still, maybe)
        -_worth_checking(now_s, at, spot, cost) bool
        -_checking(now_s, at, cost, planner, sonar_m, cam_still) SkillOut
        -_end_check(now_s) SkillOut
        -_check: _Check
        -_checked: list
    }
    class _Check {
        +spot: XY
        +t0: float
        +phase: look | closer
        +closer: bool
        +aimed: bool
        +still_t0: float
    }
    ObjectPipeline --> Detection : sure to the tracker, unsure to maybes
    RoamSkill --> _Check
```

```mermaid
stateDiagram-v2
    [*] --> drive
    drive --> check: maybe worth checking (find)
    check --> chase: tracker confirms (3 sightings)
    state check {
        [*] --> look
        look --> closer: still 1.5 s, not confirmed, > 1 m
        closer --> look: within 1 m
    }
    check --> drive: not confirmed / 15 s / stuck - spot remembered
```

#### 18.13.19 The planner's last resort: a small turn on the spot (owner, 2026-11-01, design-notes §184)
- `Planner.choose`: no allowed move and a map → `_turn_out(at, target, obstacle_m, cost, far_m)`: for each side, `can_spin(at, cost, left, TURN_OUT_DEG 30, seen=False)`; from the pose turned that far, the best-scoring allowed forward move of `fan`; the side with the better one gives `Command(0, ±spin_dps)`; neither → STOP. Next tick the fan's "finish the turn" or its forward curves take over.

```mermaid
sequenceDiagram
    participant Skill as Chase / Roam
    participant P as Planner.choose
    participant T as Planner._turn_out
    participant F as Footprint.turn_ok
    Skill->>P: choose(at, now, aim, obstacle, cost)
    P->>P: score the fan (forward curves)
    alt some move allowed
        P-->>Skill: best move
    else every move forbidden
        P->>T: _turn_out(...)
        T->>F: turn_ok(30 deg, seen=False) each side
        T->>P: from the turned pose: best allowed forward move
        T-->>Skill: turn on the spot toward the better side, or STOP
    end
```

#### 18.13.20 Stop distance 0.28 m (owner, 2026-11-01, design-notes §185)
- `Limits.stop_range_m` 0.40 → **0.28** (`config/drive.yaml` the same): the chase arrives within `stop_range_m + 0.05` of the lens; the route's `near_m` and the speed's slow-down follow it. Still an "at least" limit for the settings file.

#### 18.13.21 Naming and searching (owner, 2026-11-02, design-notes §187)
- **Wordings.** `Word.also: tuple[str, ...]` (`vocabulary.yaml`: `also: [toy car]`). `Vocabulary.prompts` - what the model is asked, each word then its wordings, in the model's column order; `Vocabulary.name_of` - the word each column reports as; `check_model` compares the model's baked-in names with `prompts`. A wording used twice (as a word or another word's wording) is refused. `tools/measure/export_world.py` bakes in every wording.
- **`to_detections`:** a word's score is the max over its columns; then as before (the best word per candidate, its threshold or the maybe bar, NMS per word); last `_one_name`: the same greedy NMS (IoU ≥ `NMS_IOU` 0.7) over all the detections regardless of word - the stronger box keeps its name, the weaker is dropped.
- **Lost only when looked at (`ChaseSkill`).** `_cam_pan` (where this skill last sent the camera), `_seen_at` (when the target was last seen), `_away_s` (since then, time the camera was moving or pointed more than `VIEW_DEG` 30° from the target's bearing). `_watch` runs each approach tick; `_lost(fix)`: `fix.seen_age_s − _away_s > LOST_AFTER_S` (3 s). With the camera on the target all along this is the old rule.
- **The ways out's turn toward the target:** `Recovery.tick(now_s, at, cost, toward=None)`; when both turn directions are allowed and `toward` is given, the turn goes to the target's side (else the cheaper, as before). The chase passes its target; roam passes none.
- **goto = find.** `make_skill`: both make `RoamSkill("wander", find=True, area_m=...)`; `--area` allowed for both. `RoamSkill.tick` in find hands over to the chase from `"start"` too, so a run begins with the chase's look round (sweep, half a turn, sweep); `not_found` returns to wandering (as §179), a sighting starts a fresh chase. `ChaseSkill` stays the approach and look-round part inside it.

```mermaid
classDiagram
    class Word { word: str; floor: bool; min_score: float; also: tuple~str~ }
    class Vocabulary { words; names; prompts; name_of; check_model(model_names) }
    class ChaseSkill { _cam_pan; _seen_at; _away_s; _watch(now_s, at, fix); _lost(fix) bool }
    class Recovery { tick(now_s, at, cost, toward) }
    class RoamSkill { find: bool; chase: ChaseSkill }
    Vocabulary *-- Word
    RoamSkill *-- ChaseSkill
    ChaseSkill *-- Recovery
```

```mermaid
stateDiagram-v2
    [*] --> LookRound: goto / find
    LookRound --> Approach: seen
    LookRound --> Search: not_found (sweep, half turn, sweep)
    Search --> Check: a maybe (§179)
    Check --> Search: not confirmed
    Check --> Approach: confirmed
    Search --> Approach: seen
    Approach --> WaysOut: stuck
    WaysOut --> Approach: a step done (camera back on the thing)
    Approach --> Search: lost (3 s looking at its spot unseen)
    Approach --> [*]: done / blocked
```
- **Results changed:** a cq-drive `goto` / `find` no longer ends `not_found` - a fruitless look round goes back to searching, and the search has no end of its own: it runs until done, blocked, stale or STOP (`--area` keeps it near). The ChaseSkill still ends `not_found` inside it (§17.6 above, unchanged), and the Tank Logo words (Tank Logo LLD §24, 7050) and the bridge's `skill_failed` (bridge LLD R26) still list it - when Plan Z2 wires the Logo words to this skill, the search needs an end (open question, design-notes §187).

#### 18.13.22 One word, find; a search that ends (owner, 2026-11-02, design-notes §188)
- **`goto` dropped.** `Action` = `find | wander | explore`; `goto` is an unknown word like any other ("cq-drive does: find, wander, explore"; owner: remove it altogether). The §17 / §18 text above that says `goto` is history; the Logo word will be `FIND` (Plan Z2).
- **Find searches what it hasn't looked at from near (owner: option A).** `make_skill`: `find` makes `RoamSkill("search", find=True, area_m=...)`. `SearchGoal` (`goals.py`): `look(at, pan_deg, cam_x_m)` marks the 30 cm cells (`LOOKED_M`) within `LOOK_M` 1.0 m of the lens and `LOOK_HALF_DEG` 35° of the camera's axis (measured: a toy in view is named in 58-68 % of pictures under 1 m, 16 % at 1-1.5 m); `destination` - the nearest reachable seen floor not looked at, **or edge of unseen floor (`ExploreGoal._frontier`) not yet reached** (amended §189, floor run c2: a corner behind furniture was never seen) (`RoutePlanner.nearest`), kept `EXPLORE_NEW_S` while still wanted (an edge until reached, other floor until looked at); a reached spot and cells at the tank count as looked; None and `done` when none is left. `RoamSkill.tick` wraps `_tick`: in a search each still picture (`cam_still`) marks the view at `_look_pan`, the pan of the last camera command any part sent (start, roam, check, recovery, chase). `_drive`: no route and `search.done` ends `not_found`; explore still ends `done`. A chase that loses the thing returns to the same search. Loose: the view is not cut by obstacles (a thing hidden behind another counts as looked at); `RoutePlanner.nearest` offers only cells the tank can stand on, so floor within about half its width of a wall, the area's edge or a mark is searched only if the camera sweeps it on the way.
- **`refusal`:** `find` without the depth model is refused like `explore` ("find needs the depth model …"): without depth only the sonar's arc is seen, and the search picks only seen floor.
- This replaces 18.13.21's "Results changed": a find ends `done` (reached), `not_found` (every reachable spot looked at from near, never seen), `blocked`, `stale` or `cancelled`.

```mermaid
classDiagram
    class SearchGoal { done: bool; look(at, pan_deg, cam_x_m); looked(p) bool; destination(now_s, at, cost, planner) XY; drop() }
    class RoamSkill { mode: wander|explore|search; find: bool; search: SearchGoal; _look_pan; tick(); _tick() }
    RoamSkill *-- SearchGoal
    RoamSkill *-- ChaseSkill
```

```mermaid
stateDiagram-v2
    [*] --> LookRound: find
    LookRound --> Approach: seen
    LookRound --> Search: not seen
    Search --> Check: a maybe (§179)
    Check --> Search: not confirmed
    Check --> Approach: confirmed
    Search --> Approach: seen
    Approach --> Search: lost
    Search --> [*]: every reachable spot looked at from within 1 m - not_found
    Approach --> [*]: done / blocked
```

#### 18.13.23 Candidates and a memory of things (owner, 2026-11-02, design-notes §189) - approved, built
- **`ThingMemory`** (`domain/memory.py`, new): `Remembered(word, x_m, y_m, last_seen_s, gone)`. `update(objects, now_s)` - each sure object the tracker lists (floor words, never `person`) updates the remembered thing of that word within `MERGE_M` 0.5 m (spot, last seen, `gone` cleared) or adds one; nothing is dropped by time. `of_kind(kind) -> list[Remembered]` - present ones, most recent first; `mark_gone(r)`. Owned by the drive session (one per process: `cq-drive serve` will keep it across skills; step 2 saves it).
- **`Candidates`** (`domain/drive/candidates.py`, new): `Candidate(x_m, y_m, state: pending|ruled_out, remembered: Remembered | None)` (as built: no score - nothing decides by it). `add(spot)` - within `MERGE_M` of a candidate: its spot becomes the newest; within `MERGE_M` of a ruled-out one: ignored; else a new pending one. `seed(remembered)` - pending candidates from memory. `route(c, at, snap, routes, area, settings)` - a way to within `CLOSE_M` 1.0 m, on a cost map with the marks within `TARGET_R_M` 12 cm of the spot set aside (the chase's rule - this clears the spot's own cell, so a thing against furniture is taken too); outside the play area: None. `next(at, snap, routes, area, settings) -> Candidate | None` - the pending one with the shortest such way. `rule_out(c)`.
- **`RoamSkill` in find:** `tick(..., maybes: Sequence[XY])` replaces the single `maybe`; each tick `candidates.add` for each. At the start, `candidates.seed(memory.of_kind(kind))`: with any, the first state is `check` (no look round first); otherwise the look round as now. In `drive` (search): a pending candidate with a way to it → `check` it (§179's `_Check`, now holding its `Candidate`; `CHECK_MAX_M` and the 60 s re-check rule dropped; going closer follows `Candidates.route`, the fan still keeps off every mark); none reachable → tried again after `CANDIDATE_RETRY_S` 1 s; meanwhile `SearchGoal`. `_end_check` (not confirmed) → `candidates.rule_out`, and `memory.mark_gone` when it came from memory. `not_found` when `SearchGoal.done` and no candidate is pending.
- **App:** `drive_session` keeps one `ThingMemory`, updates it from `run.p.objects()` each tick, hands it to `make_skill(m, lim, cost, memory)`; `nearest_maybe` gave way to `maybes_of(maybes, kind)` - all of the kind, sure or not.

```mermaid
classDiagram
    class Remembered { word: str; x_m; y_m; last_seen_s; gone: bool }
    class ThingMemory { update(objects, now_s); of_kind(kind) list~Remembered~; mark_gone(r) }
    class Candidate { x_m; y_m; state: pending|ruled_out; remembered: Remembered? }
    class Candidates { add(spot); seed(remembered); pending(); route(c, at, snap, routes, area); next(at, snap, routes, area) Candidate?; rule_out(c) }
    class RoamSkill { candidates: Candidates; search: SearchGoal; memory: ThingMemory }
    ThingMemory *-- Remembered
    Candidates *-- Candidate
    Candidate --> Remembered
    RoamSkill *-- Candidates
    RoamSkill *-- SearchGoal
    RoamSkill --> ThingMemory
```

```mermaid
stateDiagram-v2
    [*] --> Check: find, remembered spots of the word
    [*] --> LookRound: find, none remembered
    LookRound --> Approach: seen for sure
    LookRound --> Search: not seen
    Search --> Check: a pending candidate (a sighting >= 0.15, or remembered)
    Check --> Approach: sure from near
    Check --> Search: not sure from 1 m - ruled out (remembered: gone)
    Search --> Approach: seen for sure
    Approach --> Search: lost
    Search --> [*]: no pending candidate, no unlooked floor - not_found
    Approach --> [*]: done / blocked
```
- **The list's confirm rule (amends §15, floor run c1):** `ObjectTracker.update` keeps a new (unconfirmed) thing until `CONFIRM_S` 0.5 s after its first sighting whether or not later pictures match it, and lists it at `CONFIRM_HITS` 3; before, a new thing missing from one picture was dropped, so a thing scoring about its word's bar (sure, missed, sure, ...) was never listed.
- **Tests (to write first):** candidates merge within 0.5 m and keep the best score; a sighting by a ruled-out one is ignored; `next` skips one outside the area and takes one whose only marks are its own (within 12 cm); a find with a candidate checks it before unlooked floor; a not-confirmed check rules it out and the search goes on; `not_found` waits for pending candidates; memory keeps a thing beyond the tracker's 20 s, merges by word within 0.5 m, never keeps `person`; a find with a remembered spot goes there first, and a gone one is marked.

### 18.14 As built (Plan Z6, 2026-10-30 - 2026-11-02; design-notes §166-§189)
§18.13 is the design; its subsections .12-.23 record each change the floor runs brought, with the owner's decision. This section is the map of what stands at the end of the plan.

**Replaced:** §18.6-§18.7's per-case rules (the clearance map's fixed margins, the "wall ahead" / "pocket" special cases, §164-§165's turn-room and reverse rules) - by one cost map (`CostMap`), one body rule (`Footprint`), the fan scored and slowed by cost, routes on costs, and the standard ways out (`Recovery`). `clearance.py` is gone. `goto` is gone (§18.13.22): `find` looks round, searches and goes to the thing.

**Files (ai-engine/src/conqueror_ai):**

| File | What |
|---|---|
| `domain/drive/cost_settings.py`, `costmap.py` | `CostSettings` (`config/map.yaml` `cost:`), `CostMap` (lethal = marks and the play area's outside, costs near marks, unseen costs a little; `ignore` sets a thing's own marks aside) |
| `domain/drive/footprint.py` | `Footprint`: the body as a whole against the keep-out, the outline's cost along a move, spin / back poses |
| `domain/drive/planner.py` | the fan on the cost map; the last resort a small turn on the spot (§18.13.19) |
| `domain/drive/route.py` | `RoutePlanner`: A* on costs, `nearest` (outward search) |
| `domain/drive/recovery.py` | `Recovery`: look, turn (toward the target when both ways are allowed), back over known floor, blocked; `ProgressWatch` |
| `domain/drive/goals.py` | `WanderGoal`, `ExploreGoal`, `SearchGoal` (looked at from within 1 m, plus unseen floor's edges) |
| `domain/drive/candidates.py` | `Candidates`: find's sightings and remembered spots, checked from near |
| `domain/drive/chase.py` | `ChaseSkill`: the look round, the approach, lost only when looked at, the ways out |
| `domain/drive/roam.py` | `RoamSkill`: wander / explore / search, find's chase and checks |
| `domain/memory.py` | `ThingMemory`: what the run confirmed, any word but a person |
| `domain/room_map.py`, `sonar_model.py` | the body as a floor sensor (`body_over`); the sonar's echo shared along its arc |
| `domain/objects.py` | maybes (unsure sightings) handed out; a new thing listed after 3 sightings within 0.5 s, misses between or not |
| `domain/vocabulary.py`, `adapters/yolo_world.py` | wordings (`also`), one thing one name |
| `app/drive.py` | `cq-drive find <thing> | wander [s] | explore [--area M] [--record DIR]` |

```mermaid
classDiagram
    class RoamSkill { mode: wander|explore|search; find: bool; tick(now_s, at, snap, fix, sonar_m, map_ok, cam_still, maybes) SkillOut }
    class ChaseSkill { tick(now_s, at, fix, sonar_m, map_ok, cam_still, snap) SkillOut }
    class Planner { choose(at, cmd, aim, obstacle, cost) Command; foot: Footprint }
    class RoutePlanner { route(cost, start, goal, goal_ok, near_m); nearest(cost, start, accept) }
    class Recovery { start(now_s, at); tick(now_s, at, cost, toward) }
    class WanderGoal
    class ExploreGoal
    class SearchGoal { look(at, pan_deg, cam_x_m); destination(...) }
    class Candidates { add(spot); seed(remembered); next(...); route(...); rule_out(c) }
    class ThingMemory { update(objects); of_kind(kind); mark_gone(r) }
    class CostMap
    RoamSkill *-- ChaseSkill
    RoamSkill *-- Recovery
    RoamSkill *-- WanderGoal
    RoamSkill *-- ExploreGoal
    RoamSkill *-- SearchGoal
    RoamSkill *-- Candidates
    RoamSkill --> ThingMemory
    RoamSkill --> Planner
    RoamSkill --> RoutePlanner
    ChaseSkill *-- Recovery
    Planner ..> CostMap
    RoutePlanner ..> CostMap
```

```mermaid
stateDiagram-v2
    [*] --> start
    start --> drive: wander / explore (stand 1 s, camera ahead)
    start --> chase: find (the look round), nothing remembered
    start --> check: find, a remembered spot
    drive --> check: find, a pending candidate with a way to it
    check --> chase: seen for sure
    check --> drive: not sure from 1 m (ruled out; remembered: gone)
    drive --> chase: find, seen for sure
    chase --> drive: lost / not found in the look round
    drive --> recover: stuck (no allowed move, no progress, no route)
    recover --> drive: a step done
    recover --> [*]: blocked
    drive --> [*]: wander's seconds (done) / explore all seen (done) / search all looked at (not_found)
    chase --> [*]: done / blocked
    drive --> [*]: stale 2 s / echo under 10 cm (blocked)
```

**Deviations from §18.13, each with its reason:** obstacles marked only to 1.5 m and wander drifting to unvisited places (§18.13.12, floor run 1); backing off a mark on the tank's own corner (§18.13.13); the body as a whole with exact gaps (§18.13.14, run 3); the review fixes (§18.13.15); `--area` (§18.13.16); turns on the spot over seen floor (§18.13.17); look again at a maybe, then candidates (§18.13.18, §18.13.23); the small turn as the planner's last resort (§18.13.19); stop 0.28 m from the lens (§18.13.20); wordings, one name, lost only when looked at, the turn toward the target (§18.13.21); one word `find` and a search that ends (§18.13.22); the tracker's confirm rule (§18.13.23). Fan scoring by the mean of the outline's cost over the move (ledger, Task 4).

**Second final review fixes (design-notes §190):** the look round ends `blocked` on an echo under `clear_m` and its curve heeds the echo (`ChaseSkill.tick`, `_spin(..., sonar_m)`); `RoamSkill.tick(..., used)` - only a picture used this tick marks the search's view; `_Check.cap_s` = `CHECK_MAX_S` + `CHECK_S_PER_M` 10 s per metre to drive, near = within `CHECK_CLOSE_M` + `CHECK_NEAR_TOL_M` 0.05, `_end_check(now_s, near)` - only a near look rules out (and marks gone), else `Candidate.tries` (ruled out at `CHECK_TRIES` 3, never gone); a chase that loses the thing rules its candidate out; `not_found` waits for a pending candidate's retry; candidates only inside the play area; `_one_name` keeps sure boxes first; `ObjectTracker` starts no new thing within `SAME_THING_M` 0.5 m of a listed one of the same word.

**Known limits (accepted):** the view is not cut by obstacles (a thing behind another counts as looked at); a thing boxed in out of the detector's ~1 m reach is not found (§189, run c3); the 46 cm doorway (owner: 50 cm for now, §168); memory lasts one run (a home spot next, §189 step 2).


## 19. Revision 3: the engine's structure (owner, 2026-11-02, design-notes §191, review `docs/reviews/2026-11-02-ai-engine-architecture-review.md` — approved, built in Plan Z7; §19.11 as built)

**Goal:** the glue around the skills gets the same shape as the domain: one perception loop for every tool, one pure `World` that turns telemetry and pictures into a `SkillInput`, one `Skill` interface with fixed result kinds, a `Driver` port, and every run's decisions logged and replayable. No behaviour change on the floor except where named (§19.8). The home spot (Plan Z8) and the skill server (Plan Z2) then build on it.

### 19.1 What changes and what stays
| Stays | Changes |
|---|---|
| `PoseFilter`, `RoomMap`, `CostMap`, `Footprint`, `Planner`, `RoutePlanner`, `Recovery`, the goals, `ObjectTracker`, the detectors, `Seeing` | `MapRun` moves from `app/map.py` to `app/world.py`, wrapped by `World` |
| the skills' driving logic (RoamSkill, ChaseSkill) | their inputs (`SkillInput`), outputs (`SkillOut.result` a `Result`), cost maps (`CostMaps` from the input), no `find` flag, the chase's no-map path deleted |
| `DriveLink`, `BridgeLink`, `MjpegSource`, `SessionRecorder` | `DriveLink` behind a `Driver` port; a `DecisionLog` beside the recorder |
| `cq-map`, `cq-objects`, `cq-drive` commands and options | their loops: one `Perception` runner; `cq-drive --replay DIR` new |

### 19.2 Shared names (F5)
- `Limits.slow_cms` 18.0 (spec 9 §5's slow speed) - the one definition; `roam.SLOW_CMS`, `chase.SLOW_CMS` and `drive_config.SLOW_CMS` read it.
- `Limits.drive_tilt_deg` -15.0 (§125's driving tilt) replaces `chase.DRIVE_TILT`.
- `domain/reach.py`: `SAME_SPOT_M` 0.5 (one thing's floor points scatter this much: the memory's merge, the candidates' merge, the tracker's no-second-thing) and `SURE_REACH_M` 1.0 (the detector names a toy for sure from this near, §188: the search's `LOOK_M`, the candidates' `CLOSE_M`). Other radii (`REACHED_M`, `TARGET_R_M`, `VISIT_*`) are different ideas and stay.

### 19.3 Cost maps per snapshot (F6)
- `CostMaps(snap, settings, area)` (`domain/drive/costmaps.py`): `base() -> CostMap` and `ignoring(x, y, r) -> CostMap`, each built once per snapshot and cached (key: the rounded point). The play area lives here, so no skill can forget it; `ChaseSkill.area` and roam's two hand-overs go.
- `Candidates.next`: pending candidates sorted by straight-line distance, A* only for the nearest `ROUTE_TRIES` 3; the rest wait for the next try.

### 19.4 The skill interface (F3)
```python
@dataclass(frozen=True)
class SkillInput:
    at: XYTh | None
    snap: MapSnapshot | None
    costs: CostMaps | None          # None with no snapshot
    fix: TargetFix | None           # the thing sought (find only)
    sonar_m: float | None
    map_ok: bool                    # pictures and telemetry fresh
    cam_still: bool                 # the newest picture wasn't skipped for the camera moving
    used: bool                      # a picture arrived this tick and was used
    maybes: tuple[XY, ...] = ()     # this picture's sightings of the thing sought (find only)

class Result(StrEnum): DONE, NOT_FOUND, LOST, BLOCKED, STALE, CANCELLED, REFUSED, FAILED

@dataclass(frozen=True)
class SkillOut:
    cmd: Command
    cam: tuple[float, float] | None = None
    result: Result | None = None
    detail: str = ""                # e.g. what failed, for the CLI and later skill_failed

class Skill(Protocol):
    state: str
    def tick(self, now_s: float, inp: SkillInput) -> SkillOut: ...
    def cancel(self) -> SkillOut: ...
    def debug(self) -> dict[str, object]: ...   # destination, route length, candidates, check phase - for the log
```
- `RoamSkill(planner, mode: "wander" | "explore" | "find", ...)` - the `find` flag goes; `mode == "find"` means search + candidates + chase. Its three mode branches become one `DestinationGoal` protocol (`destination(now_s, at, cost, routes)`, `drop()`, `done`) chosen once in `__init__` (Wander / Explore / Search goals already have these).
- `ChaseSkill.tick(now_s, inp)`; its no-map path (`snap is None`, `BLOCKED_GIVE_UP_S`, `fan is None` branches) is deleted - every skill drives on the map (no GOTO, §191). Both skills keep their logic otherwise.
- `Mission.action` is `find | wander | explore`; `make_skill` returns a `Skill`.

### 19.5 World and Perception (F1, F2)
- **`World`** (`app/world.py`, pure: no I/O, no clock): owns `MapRun` (pose, map, objects, seeing), the `Goal`, the `ThingMemory` and the play area. `World(cal, cfg, depth, floor, sizes, lim, kind, room=None, memory=None, area_m=None)` - room and memory may be handed in (Plan Z8 loads them). `on_calib`, `on_telem(s)` (pose, the sonar onto the map, the newest echo), `on_picture(f, rgb, dets, cam, inv) -> CameraModel | str` (the gate, `by_size`, seeing; returns used or the skip reason), `input(now_s, wall_s, map_ok) -> SkillInput` (pose, snapshot, `CostMaps`, goal fix, memory update with wall time and run id, maybes of the kind, the flags; `used` is true once after a used picture). Inputs are assembled in one place, `make_input(...)` (`domain/drive/skill.py`), which the sims use too.
- **`Perception`** (`app/perception.py`, async): the links' tasks, the telemetry task, the frame loop (decode, detect and depth off the event loop, the gate on it), staleness (`map_state`), task failures, recording. `Perception(link, cam, world, det, depth, rec)`; `async run(stop)`; `next_picture(timeout) -> bool` (one picture processed); `state(now) -> str | None` (stale reason). `cq-map` and `cq-objects` use it with `World` and no skill; `cq-drive` adds a runner.
- **`SkillRunner`** (`app/runner.py`): `run(skill, world, perception, driver, log, on_status) -> (Result, detail)`: each picture or `TICK_S` 0.2 s - `inp = world.input(now, map_ok)`, `out = skill.tick` off the loop, `driver.drive(out.cmd)`, `driver.cam(*out.cam)`, `log.tick(now, inp, out, skill.state, skill.debug())`, `on_status(...)`; refusals and failures end it as `REFUSED` / `FAILED`.
- **`Driver`** port (`domain/ports.py` or `adapters/driver.py`): `connected`, `refused`, `run(stop)`, `drive(cmd)`, `cam(pan, tilt)`, `finish()` - `DriveLink` implements it; Plan Z2 adds a `LeaseDriver`.
- **Status:** `on_status(state, cmd, seen_m2)`; the CLI prints it (the line it prints today).

### 19.6 The decisions log and replay (F8)
- `DecisionLog` (`adapters/decisions.py`): `decisions.jsonl` in the session folder, one line a tick: `now_s`, the `SkillInput` (pose, fix, sonar, flags, maybes; the snapshot's layers `np.packbits` + base64, its pose and flags; the play area), `SkillOut`, `state`, `debug()`. ~7 KB a tick, ~11 MB for a 90 s run (local, like the recordings).
- `cq-drive --replay DIR`: rebuilds each tick's `SkillInput` from the log (snapshot unpacked, `CostMaps` rebuilt), feeds a fresh skill made from the logged mission (the same rng seed), and prints where the outputs differ (none expected) and the state timeline. It is how a floor run is analysed from now on (not by hand, as in §189).
- `Mission` and the seed are logged in the first line.

### 19.7 Memory ready for runs to come (F7.2)
- `Remembered` gains `seen_wall_s` (wall clock) and `run_id`; `ThingMemory.update(objects, wall_s, run_id)`; `of_kind` orders by wall time. Saving, loading, the seen-before layer and pruning are Plan Z8's.

### 19.8 Behaviour changes (all small, named)
- The chase's no-map path is gone (unused since Z5).
- Candidates beyond the nearest three wait a try (§19.3).
- Everything else: the same commands for the same inputs - checked by replaying the floor recordings' first ticks through old and new skills where possible, and by the sims.

### 19.9 Classes
```mermaid
classDiagram
    direction LR
    class Perception { <<app, async>> +run(stop); +next_picture(timeout) bool; +state(now) str? }
    class World { <<app, pure>> +on_calib(n); +on_telem(s); +on_picture(f, rgb, dets, cam, inv); +input(now_s, wall_s, map_ok) SkillInput; map_run; goal; memory; area }
    class SkillInput { <<frozen>> at; snap; costs; fix; sonar_m; map_ok; cam_still; used; maybes }
    class CostMaps { +base() CostMap; +ignoring(x, y, r) CostMap }
    class Skill { <<protocol>> +state; +tick(now_s, inp) SkillOut; +cancel() SkillOut; +debug() dict }
    class SkillOut { cmd; cam; result: Result?; detail }
    class SkillRunner { <<app>> +run(skill, world, perception, driver, log, on_status) }
    class Driver { <<port>> +drive(cmd); +cam(pan, tilt); +finish(); refused; connected }
    class DriveLink { <<adapter>> }
    class DecisionLog { <<adapter>> +tick(now_s, inp, out, state, debug) }
    class RoamSkill { mode: wander|explore|find; goal: DestinationGoal }
    class ChaseSkill
    Perception --> World
    World --> SkillInput
    SkillInput --> CostMaps
    SkillRunner --> Skill
    SkillRunner --> World
    SkillRunner --> Driver
    SkillRunner --> DecisionLog
    Driver <|.. DriveLink
    Skill <|.. RoamSkill
    Skill <|.. ChaseSkill
    RoamSkill *-- ChaseSkill
```

```mermaid
sequenceDiagram
    participant P as Perception
    participant W as World
    participant R as SkillRunner
    participant S as Skill
    participant D as Driver
    participant L as DecisionLog
    P->>W: on_telem(s) (each sample)
    P->>W: on_picture(f, rgb, dets, cam, inv) (each picture, detect and depth off the loop)
    R->>P: next_picture(TICK_S)
    R->>W: input(now_s, wall_s, map_ok)
    W-->>R: SkillInput
    R->>S: tick(now_s, inp) (off the loop)
    S-->>R: SkillOut
    R->>D: drive(cmd), cam(pan, tilt)
    R->>L: tick(now_s, inp, out, state, debug)
```

### 19.10 Tests
- Every existing test keeps passing (skills' tests move to `SkillInput`; their checks unchanged).
- `World`: a recording's first seconds through `World` give the same snapshots and object lists as `MapRun` did; `input()`'s `used` is true once per used picture; a handed-in room and memory are the ones used.
- `CostMaps`: one build per snapshot and key; the area always applied (a chase made anywhere can't leave it).
- `Candidates.next`: 20 pending spots cost at most 3 routes a try.
- `SkillRunner` with a fake driver and a scripted world: refusals → `REFUSED`, task failure → `FAILED`, results passed through, a log line per tick.
- `DecisionLog` → replay: a sim run logged, replayed, identical outputs; a changed skill shows the first differing tick.
- The sim harness builds its inputs with the same `make_input` as `World` (the sims mark the map directly, not from pictures, so they don't go through `World.on_picture`).
- The tools: `cq-map --live`, `cq-objects --live` and `cq-drive` keep their outputs (fake-bridge tests as today).

### 19.11 As built (Plan Z7, 2026-11-02; design-notes §191-§192)
**Files (ai-engine/src/conqueror_ai):**

| File | What |
|---|---|
| `domain/reach.py` | `SAME_SPOT_M` 0.5, `SURE_REACH_M` 1.0 |
| `domain/drive/limits.py` | `slow_cms` 18.0 (may only go down in `drive.yaml`), `drive_tilt_deg` -15.0 |
| `domain/drive/costmaps.py` | `CostMaps(snap, settings, area)`: `base()`, `ignoring(x, y, r)`, cached; the play area in every map |
| `domain/drive/skill.py` | `SkillInput`, `Result`, `SkillOut(cmd, cam, result, detail)`, `Skill` protocol, `make_input(...)` |
| `domain/drive/goals.py` | `DestinationGoal` protocol (Wander / Explore / Search) |
| `domain/drive/candidates.py` | `route(c, at, costs, routes)`, `next(at, costs, routes, limit=ROUTE_TRIES)` |
| `domain/drive/chase.py`, `roam.py` | `tick(now_s, inp)`, `debug()`; roam's mode `wander | explore | find`; the chase's no-map path gone |
| `domain/memory.py` | `Remembered(word, x_m, y_m, seen_wall_s, run_id, gone)`; `ThingMemory(things)`, `update(objects, wall_s, run_id)`, `things()` |
| `domain/ports.py` | `Driver` protocol |
| `app/world.py` | `MapRun` (moved from app/map.py, `room` may be handed in), `World`, `maybes_of` |
| `app/perception.py` | `Perception`, the staleness rule (`map_state`, `task_failure`, `picture_counts`) |
| `app/runner.py` | `SkillRunner`, `TICK_S` |
| `adapters/decisions.py` | `DecisionLog`, `read_decisions`, `replay`, `pack` / `unpack` |
| `app/drive.py` | wiring; `said(result, detail)`; `replay_text`; `cq-drive --replay DIR`; `--record` also writes `decisions.jsonl` |

**Deviations from §19.1-§19.10, each with its reason (ledger rulings):**
- `World.on_picture(f, rgb, dets, cam, inv=None, with_depth=False)` plus `World.see` / `World.apply`: live, seeing stays off the event loop (the C1 rule); a replay sees inline.
- `World.around(run)` wraps a `MapRun` made elsewhere (cq-map's live tests hand one in); `World` keeps `last_frame` for the tools' views.
- `Perception.start(stop, *more)` + `next_picture` / `state` / `failure` / `close` (not one `run(stop)`): the tools keep their own loops round `next_picture`. An undecodable picture is no picture (None).
- The staleness rule moved to `app/perception.py` (an import cycle otherwise); cq-map now counts a picture as "camera alive" by `picture_counts`, as cq-drive does - one rule for all tools.
- `RoamSkill` keeps `area_m` (the mission's play area, set at the first pose) and reuses the input's `CostMaps` only when their area and settings match its own - production builds once, tests without an area stay correct.
- `SkillRunner(world, perception, driver, log, on_status(state, cmd), tick_s)`; a driver exception ends `FAILED`; a failed finish is kept as `finish_error` (the CLI prints the old deadman line).
- `Driver.connected` / `refused` are read-only properties, `cam(pan_deg, tilt_deg)` (as `DriveLink`); `Skill.state` a read-only property.
- The log's first line: mission, seed, limits, cost settings and the memory at the start (`remembered`), so `--replay` rebuilds the skill exactly even after config changes and with remembered spots. cq-drive picks a random seed per run for wander (unseeded before) and logs it.
- **Size:** about 13 KB a tick (the three map layers packed, base64) - about 22 MB for a 90 s run at ~18 ticks/s; kept on the laptop like the recordings (it shows the home). (§19.6 said ~7 KB.)
- Final review I1: before a find ends `not_found`, every pending candidate is routed once (`next(..., limit=None)`) - the nearest-3 window alone let three walled-in sightings hide a reachable one.
- Tests changed by decisions, not loosened: the no-map path's blocked test deleted; `"search"` → `"find"`; the false-maybe sim asserts "checked once, never done" (find no longer runs inside wander's 60 s).

```mermaid
classDiagram
    direction LR
    class Perception { +start(stop, more); +next_picture(timeout_s); +state(now); +failure(); +close() }
    class World { +on_calib; +on_telem; +on_text; +on_picture(f, rgb, dets, cam, inv, with_depth); +see; +apply; +input(now_s, wall_s, map_ok) SkillInput; map_run; memory; goal; area; last_frame }
    class SkillRunner { +run(skill) (Result, detail); finish_error }
    class Driver { <<port>> connected; refused; run; drive; cam; finish }
    class DecisionLog { +head(**more); +tick(now_s, inp, out, state, debug); +close() }
    class Skill { <<protocol>> state; tick(now_s, inp); cancel(); debug() }
    class CostMaps { +base(); +ignoring(x, y, r); area }
    Perception --> World
    SkillRunner --> World
    SkillRunner --> Perception
    SkillRunner --> Driver
    SkillRunner --> DecisionLog
    SkillRunner --> Skill
    World ..> CostMaps : make_input
    Driver <|.. DriveLink
```

**Floor checks:** Task 9, design-notes §192 (to come).

## 20. The home spot: the map and the remembered things last between runs (owner, 2026-11-02, design-notes §189 step 2, §191 decision 1, §193 — approved with fade A, Plan Z8)

**Goal:** a run started from the home spot (a tape mark on the floor, the tank facing the same way each time) begins with what earlier runs learned - where the obstacles were and where things were seen - so `find ball` goes straight to where a ball was last seen, and explore / wander don't drive into furniture they mapped before. Loose: wheel slip and the owner's placing put the frames a few cm apart; everything loaded is a hint the run checks, never a fact it drives on.

### 20.1 How it is used
- `cq-drive find ball --home` (or `--home kitchen`: a named home; default `home`). At the start it says *"Put the tank on the home mark, facing the way it faced last time."*, loads `ai-engine/homes/<name>/` if it exists (else starts fresh and says so), and at the end - whatever the result, Ctrl-C too - saves there. Without `--home` nothing changes.
- `cq-map --live --home NAME` shows the loaded map before driving (the owner sees what the tank believes).
- `ai-engine/homes/` is git-ignored (it shows the home); deleting a folder forgets that home.

### 20.2 What is saved and how it comes back (§191 decision 1: safety)
| Layer | Saved | Loaded as |
|---|---|---|
| obstacle marks (`low`, `high` log-odds above the blocked level 0.7) | the value | **weakened**: `min(value, blocked + |miss|)` = 1.1, then the fade (§20.3) - still an obstacle, cleared by two looks at free floor (two misses of 0.4) |
| below-blocked evidence, free floor (misses) | no | never: each run sees floor again before it drives or backs over it |
| `seen` | yes | a separate **`seen_before`** layer: no cost map, goal or the recovery's "known free" reads it (explore / search behave as on a fresh map; `MapSnapshot` doesn't carry it); shown dim blue-grey in `cq-map --live --home` (the owner's look before driving) |
| remembered things | `ThingMemory.things()` | as they were, pruned (§20.4); find checks them first (§18.13.23) |

### 20.3 Obstacles never seen again fade (owner: A)
- **A (recommended):** each load lowers a loaded obstacle by 0.2: 1.1 → 0.9 (still an obstacle) → 0.7 (not). An obstacle not seen again for two runs is gone; seen again, it is fresh. A moved chair stops blocking after two runs even where the tank never looks.
- **B:** no fade: a loaded obstacle stays until looked at as free floor. Safer for things the tank rarely sees, but a moved piece of furniture blocks a way for ever until the tank happens to look there.

### 20.4 The memory between runs
- Pruned at save: gone things dropped; things not seen in the last 5 runs dropped; at most 5 per word (the most recent). Each thing keeps its `seen_wall_s` and `run_id` (Plan Z7).
- A remembered spot is checked like a candidate (go within 1 m, look 1.5 s); not there: gone (§18.13.23).

### 20.5 The file and the frame
- `homes/<name>/map.npz` (`low`, `high`, `seen`, as saved), `homes/<name>/home.json`: `{"version": 1, "frame": {"kind": "home", "pose_offset": [0, 0, 0], "cell_m": 0.05, "size_m": 8.0}, "runs": [run ids], "things": [...]}`. The frame block is where later localization fills in an offset; today it is the identity (each run's pose starts at the home mark).
- A file of another version, cell size or map size is refused with a plain message (start fresh or delete the folder).

### 20.6 Classes
- `HomeStore` (`adapters/home_store.py`): `load(name) -> Home | None`, `save(name, home: Home)` (atomic); the app makes the `Home` with `Home.from_run(room, memory, earlier, run_id)`.
- `Home` (`domain/home.py`, pure): `room_for_run(settings) -> RoomMap` (weakened, faded obstacles; `seen_before`), `memory() -> ThingMemory`; `Home.from_run(room, memory, earlier, run_id)` (pruned; the run list).
- `RoomMap.seen_before` (new, read by nothing that drives); `World(..., room=home.room_for_run(...), memory=home.memory())` (Plan Z7's injection points).
- The decisions log's first line already keeps the memory at the start (Plan Z7), so `--replay` of a home run is exact; it also keeps the loaded obstacles (the first snapshot holds them).

```mermaid
classDiagram
    class HomeStore { <<adapter>> +load(name) Home?; +save(name, home) }
    class Home { <<pure>> version; frame; runs; +room_for_run(settings) RoomMap; +memory() ThingMemory; +from_run(room, memory, earlier, run_id) Home }
    class RoomMap { low; high; seen; seen_before }
    class ThingMemory
    class World
    HomeStore ..> Home
    Home ..> RoomMap
    Home ..> ThingMemory
    World --> RoomMap
    World --> ThingMemory
```

```mermaid
sequenceDiagram
    participant C as cq-drive --home
    participant S as HomeStore
    participant H as Home
    participant W as World
    participant R as SkillRunner
    C->>S: load(name)
    S-->>C: Home (or none: fresh)
    C->>H: room_for_run(settings), memory()
    C->>W: World(..., room, memory)
    C->>R: run(skill)
    R-->>C: result (or Ctrl-C)
    C->>H: from_run(room, memory, earlier, run_id)
    C->>S: save(name, home)
```

### 20.7 Seeing what the engine thinks (owner, design-notes §194)
- `RoamSkill.debug()` grows `route` (its points), `ruled_out` (spots), `check` (the spot being checked) and `looked` (the search's looked-at 30 cm cells, as cell centres); `ChaseSkill.debug()` `target`.
- `RerunView.skill(t_us, at, debug)`: the route as a line, the destination and the check spot as points, pending candidates yellow, ruled-out grey, looked-at floor a faint green layer, the state as text - on the same map view as `room_map` / `plan`.
- `cq-drive ... --view`: the live view (camera, map, pose, things, the skill's notes) while driving. `cq-drive --replay DIR --view`: the same drawn from `decisions.jsonl` (the logged snapshot each tick), at its own pace.

### 20.8 Tests (to write first)
- A saved obstacle comes back as an obstacle at 1.1 (A: 0.9 on the next load), never higher; two misses clear it; below-blocked evidence and free floor never come back.
- `seen_before` loaded; `seen` empty at the start; explore's frontier and the recovery's known-free floor the same as on a fresh map.
- Memory pruning (gone, 5 runs, 5 per word); a find with a remembered spot checks it first (existing test, now through a load).
- Another version / cell size / map size refused; a missing home starts fresh.
- Ctrl-C mid-run still saves; a replay of a home run is identical.
- `RoamSkill.debug()` carries the route, ruled-out spots and the looked-at cells; `RerunView.skill` draws them (a fake recording stream); `--replay DIR --view` draws every logged tick.
- Floor (owner): explore a room with `--home` (>= 80 % covered, then stops: spec 9 §6.4); a second run starts with the furniture marked (`--view`) and goes round it; a find after a run that saw the ball goes to it first; spec 9 §6.2 the overhang (~18 cm board across two boxes) never driven under; §6.5 the chase with a box between ends `done` round it.

### 20.9 As built (Plan Z8, 2026-11-03; design-notes §193-§196)
**Files (ai-engine/src/conqueror_ai):** `domain/home.py` (`Home`, `HOME_VERSION`, `FADE_PER_LOAD`, `FADE_EPS`, `KEEP_RUNS`, `KEEP_PER_WORD`); `adapters/home_store.py` (`HomeStore`, `HomeError`); `domain/room_map.py` (`RoomMap.seen_before`, `map_image(snap, seen_before)`, `skill_image(snap, debug, seen_before)`, the note colours); `adapters/rerun_view.py` (`RerunView.skill`, `SkillView`); `app/runner.py` (`TickView`, `view=`); `adapters/decisions.py` (`replay(..., view)`); `app/drive.py` (`--home [NAME]`, `--view`, `start_home`, `end_home`, `HOMES`); `app/map.py` (`--live --home [NAME]`, `home_run_map`); `domain/drive/roam.py` (`debug()` notes, `_inside` §196); `ai-engine/.gitignore` (`homes/`).

**Deviations from §20.1-§20.8, each with its reason:**
- One file `homes/<name>/home.npz` (the layers and the JSON description together), replaced with one fsynced `os.replace` - two files can't be replaced together (a power cut could pair a new map with an old description).
- The load rule is `min(saved - FADE_PER_LOAD, blocked + |miss|)`: 1.1 -> 0.9 -> 0.7 (§20.3, owner: A); a value within `FADE_EPS` 1e-3 of the blocked level counts as faded (float32 kept 0.7 at 0.70000005, above it).
- Only a run that connected saves (final review I1: with the tank off every retry faded the home).
- `seen_before` is drawn (dim blue-grey) in `cq-map --live --home`, not in `cq-drive --view`; `MapSnapshot` doesn't carry it.
- The skill's notes are asked once a tick; the looked-at cells stay out of the decisions log (the viewer gets them live, a replay recomputes them).
- A thing seen outside the play area isn't chased: its edge is checked, `not_found` says so (§196).
- A viewer that won't start never stops cq-drive; a viewer error never ends a run (counted, said).

**Floor checks:** design-notes §195 - all pass (explore, the remembered map, wander, find from memory in 22 s instead of 40 s, round a box, the bed's overhang).


## 21. The skill server: `cq-drive serve` (Plan Z2a; spec 8 Revision 2 §4.3-§4.4, Tank Logo LLD §24, bridge LLD R26, design-notes §197 — built and floor-checked 2026-11-04, §21.8)

### 21.1 What it is
- **One long-running session on the laptop** that the tank's Logo runner uses as its eyes and careful driver: `uv run cq-drive serve [--home NAME] [--record DIR]`.
- **Between words** perception and the map run all the time (one `Perception` loop, §19), so a question is answered from a fresh `World` and a skill starts from the map built so far.
- **Each action word** (`skill_start`) runs one skill through Z7's `SkillRunner` with a **`LeaseDriver`** (the `Driver` port, §19) instead of `DriveLink`. When it ends, the result goes back as `skill_done` / `skill_failed`, and with `--home` the home is saved (as at the end of a `cq-drive` run, §20).
- **It never drives outside a lease.** `cq-drive find / wander / explore` stay for testing without Logo.
- Ctrl-C ends it: a running skill is cancelled (`skill_failed stale` is not sent; the bridge's close rule ends the program with 7052), the home is saved, the link closes.

### 21.2 The words and the skills
| `skill_start` | Skill | Notes |
|---|---|---|
| `find` + thing | `RoamSkill(mode="find", kind=…, memory=…)` | as `cq-drive find` (§18.13-§20): looks round, candidates, search, memory first |
| `wander` + s | `RoamSkill(mode="wander", seconds=s)` | |
| `explore` | `RoamSkill(mode="explore")` | |
| `setxy` + to | **`RoamSkill(mode="point", point=…)`** (new mode) | a route to the point on the cost map with wander's safety; done within 0.15 m of it; no route for 5 s → `no_way` |
| any + area | `area_m` and an **area centre** | the centre is given relative to the tank, not "where the run starts" |

- **Point mode details (Task 8 review):** within `POINT_SLOW_M` = 0.5 m of the point the slow planner (18 cm/s) is used, so the tank stops where it was sent. Unseen floor is passable to the route planner, so a point behind a wall the map hasn't seen yet is explored toward, not refused; a **progress watchdog** ends `no_way` when the nearest distance to the point has not improved by `POINT_PROGRESS_M` = 0.3 m for `POINT_PATIENCE_S` = 40 s. The 5 s no-route rule (`NO_ROUTE_S`) stays for a point the map knows is blocked or outside the play area.
- **Places relative to the tank → map frame:** `to_map(pose, fwd_cm, left_cm) = pose.xy + R(pose.heading) · (fwd, left) / 100`, with the pose at the moment `skill_start` arrives. The bridge's odometry and the engine's pose differ by a few cm over a program (play tolerance, spec 0 §1.1).
- **`RoamSkill` gains `centre: tuple[float, float] | None`**: the play area is a circle round it (today: round the run's first pose). `None` keeps today's behaviour for the CLI.
- **`Result` gains** `OUTSIDE_AREA` (find ended not_found with "seen outside the play area", §196 - now its own result), `NO_WAY` (setxy) and `UNKNOWN_THING`. `REFUSED` / `FAILED` / `CANCELLED` / `STALE` map to `stale` (7052) on the wire; `CANCELLED` by `skill_end` sends nothing (the tank already ended it).

### 21.3 Questions
- `SEE? thing` → TRUE when the tracker lists the word and it was seen within 0.5 s.
- `HOWFAR thing` → the nearest such thing's distance from the lens in cm (rounded), −1 if none.
- Answered on the event loop from the latest `World` snapshot, in well under 300 ms (no model run per question).

### 21.4 Loose names and never a person
- **`config/vocabulary.yaml` gains `names:`** per word (`{word: toy, floor: true, also: [toy car], names: [car, racing car, toy car]}`); `also` stays the model's wordings, `names` are what a child may write. `ball` (the colour finder) gets names too (`balls.yaml`).
- **`Names`** (domain, pure): `resolve(name) -> word | None` over word + names, lower case, spaces squeezed; `wire() -> [{word, names}]` for the hello, within the bridge's bounds, sent in parts after the hello (≤ 48 words, ≤ 8 names, ≤ 24 bytes; a longer list is refused at start with a plain error).
- **`person` is never offered** (not in `wire()`), and an asked `person` (or a name of it) is `unknown_thing`.
- **The person guard (design-notes §197):** the detector always asks for `person`. **`PersonGuard.clear(detections) -> detections`** drops any non-person box whose overlap with a person box is ≥ 0.3 of its own area, before the tracker. So a person is never chased, checked as a candidate or remembered, whatever word was asked.

- **Amended 2026-11-04 (design-notes §203):** the detector makes a `person` box wherever `person`'s own score clears its bar, whatever word wins that box, and a person box is never removed by another word's box (`_one_name`); teaching also refuses a short list of person words (`PERSON_WORDS`).

### 21.5 Classes
```mermaid
classDiagram
  class ServeApp {
    +main(argv)
    -on_ask(id, q, thing)
    -on_start(id, SkillCall)
    -on_end(id, why)
    -run_skill(id, SkillCall) async
  }
  class SkillLink {
    <<adapter: bridge /ws>>
    +connect(things)
    +answer(id, value)
    +done(id) / failed(id, reason, thing)
    +drive(id, v, yaw_rate)
    +events() AsyncIterator~SkillEvent~
  }
  class LeaseDriver {
    <<Driver port>>
    +connected
    +refused
    +run(stop)
    +drive(cmd)
    +cam(pan, tilt)
    +finish()
    -m_id
    -m_ended_why
  }
  class SkillCall { +skill +thing +seconds +to_fwd_cm +to_left_cm +area }
  class Names { +resolve(name) +wire() }
  class PersonGuard { +clear(detections) }
  class Questions { +see(world, word, now) bool +howfar(world, word, now) int }
  class SkillRunner
  class World
  class Perception
  class RoamSkill { +mode: find|wander|explore|point +centre +point }
  class Result { <<StrEnum>> ... OUTSIDE_AREA NO_WAY UNKNOWN_THING }
  ServeApp --> SkillLink
  ServeApp --> Perception
  ServeApp --> World
  ServeApp --> Questions
  ServeApp --> Names
  ServeApp ..> SkillRunner : one per action word
  SkillRunner --> LeaseDriver
  SkillRunner ..> RoamSkill
  LeaseDriver --> SkillLink
  Perception --> PersonGuard
  RoamSkill ..> Result
```
- **`LeaseDriver`:** `drive()` sends `skill_drive` with its id (the same `drive_msg` speed table as `DriveLink`); `refused` becomes the `skill_end` reason when the bridge ends the lease, so `SkillRunner` returns at once and nothing more is sent; `finish()` sends one `v 0` and leaves the stop to the bridge (`endSkill`).
- **`SkillLink`:** the `/ws` client with `hello ai-skills` (no things in the hello), then `skill_things` in parts (`{part, of, things:[{word, names}]}`, each frame ≤ 190 B because the bridge's WS path holds 200-byte messages; a word may repeat in a later part to add names; sent again when the list changes); it answers the bridge's pings (the 3 s silent-client rule, §142), and hands `skill_ask` / `skill_start` / `skill_end` to `ServeApp` as events. The camera and telemetry still come from the existing `Perception` sources.

### 21.6 One word, and its states
```mermaid
sequenceDiagram
  participant B as Bridge (SkillHub)
  participant S as ServeApp
  participant W as World / Perception
  participant R as SkillRunner + LeaseDriver
  B->>S: skill_ask id 3 see? toy
  S->>W: Questions.see(toy)
  S-->>B: skill_answer id 3 false
  B->>S: skill_start id 4 find toy area {2, 0, 0}
  S->>S: centre = to_map(pose, 0, 0)
  S->>R: run(RoamSkill find toy, centre, 2 m)
  loop each tick
    R->>B: skill_drive id 4 v w
  end
  R-->>S: Result.DONE
  S-->>B: skill_done id 4
  S->>S: home saved (--home)
```

```mermaid
stateDiagram-v2
  [*] --> Connecting
  Connecting --> Idle : hello accepted (things sent)
  Connecting --> [*] : nack BUSY at the first connect (another server: plain error)
  Connecting --> Connecting : BUSY on a reconnect, or any link error (retry every 2 s)
  Idle --> Idle : skill_ask / answer
  Idle --> Driving : skill_start (lease)
  Driving --> Idle : skill_done / skill_failed sent
  Driving --> Idle : skill_end from the bridge (stop at once, nothing sent)
  Idle --> Connecting : link lost (retry every 2 s)
  Driving --> Connecting : link lost (the bridge's deadman stops the tank)
```

- **As built (Plan Z2a Task 10, rulings):**
  - **BUSY on a reconnect is retried**, every `RECONNECT_S` = 2 s: after a lost link the bridge holds the old session's place until its 3 s silent-client reap, so the first reconnect can be refused by our own old session. BUSY at the very first connect stays a plain error (another `cq-drive serve` is running).
  - **Every link failure is one error type:** `SkillLink.connect` turns websockets' own errors (a refused handshake, a socket closed during the hello) into `ConnectionError`, so serve retries on flaky WiFi instead of ending with a traceback.
  - **Refused before any frame** (`skill_failed`, no lease frame): an unknown thing or a person → `unknown_thing`; a second start while driving, an unknown skill, setxy or an area (r > 0) with no pose yet to place it from → `stale`; **find / explore without the depth model → `stale`** (printed reason), as `cq-drive`'s refusal (§188) - without depth find would end at once and explore has nowhere to go; wander and setxy still run.
  - A word the bridge ends (`skill_end`), a lost link and Ctrl-C send nothing back - no frame, not the finish's stop, no `skill_failed`; the bridge stops the tank (its close rule ends the program with 7052).
  - **The home save runs on the event loop**, right after `skill_done` / `skill_failed`: `HomeStore.save` writes and fsyncs the home (~2.5 ms on a 160 x 160 map, measured) - well inside the next word's 300 ms first frame. One session is one run of the home (one run id, the home as loaded passed to every save); Ctrl-C saves it once, at the end.
  - `--record DIR` keeps each word's decisions in `DIR/word-<seq>-<id>/decisions.jsonl` (the session's own number first: a restarted bridge reuses ids); the head carries setxy's `point` and the area `centre`, so `cq-drive --replay` rebuilds a serve word exactly.

### 21.7 Tests (to write first)
- **`Names`:** resolve by word and by name, case and spaces; `person` never in `wire()` and unresolvable; bounds refused.
- **`PersonGuard`:** a toy box inside a person box dropped; a toy beside one kept; the person itself kept (the tracker still sees people for later).
- **`to_map`:** heading 0 / 90° / −90°, the area centre and the setxy point.
- **`RoamSkill` point mode:** reaches a free point and ends DONE within 0.15 m; a walled-off point ends NO_WAY after 5 s; the area centre given moves the circle.
- **`Questions`:** see within 0.5 s / not after; howfar nearest, −1.
- **`LeaseDriver` + a fake `SkillLink`:** drive frames carry the id; `skill_end` → `refused`, and the runner stops without another frame; `finish` sends v 0 once.
- **`ServeApp` with fakes** (no tank): ask → answer; start find → frames → done; unknown thing → `failed unknown_thing` with no frames; a second start during a skill refused; link lost mid-skill → no more frames, reconnect, idle.
- **The result mapping** to wire reasons, one test per `Result`.
- **Floor (owner, Plan Z2a):** with the tank and `/logo` (Tank Logo LLD §24.3).

### 21.8 As built and floor-checked (Plan Z2a, 2026-11-04, design-notes §202)
- **Floor checks passed** (owner present): `WANDER` ends on time with no touches; the phone's STOP → 7040; the engine killed mid-skill → 7052 within ~1 s and a clean reconnect; `AREA 2  FIND "car` → ~30 cm from the car after a look round; `SETXY 0 0` back ~10 cm from the mark (target 0.15 m); the car seen 1.5 m out with `AREA 1` → 7054. How each was measured: design-notes §202.
- **Rulings that change this section** (from the plan's ledger, all on the safe side):
  - the lease's deadman (no `skill_drive` for 300 ms) ends the word **7052**, not 7034 - a laptop or WiFi loss is only ever seen as that deadman;
  - the keep-alive repeats STOP while the link and lease live; a moving command only while fresh (< 0.5 s), so a picture gap holds the tank still until the engine's own stale rule (2 s);
  - setxy also ends **no_way** when the best distance has not improved by 0.3 m for 40 s (besides 5 s with no route);
  - `ball` means the ball only (the colour finder's `ball:<name>`); `toy` is its own word with the names car, toy car, ...; HOWFAR answers only for a thing seen within 0.5 s, else -1;
  - find / explore without the depth model end `stale` (7052) before any frame.
- **Known limits seen on the floor:** a toy car ~2 m away is only a weak maybe, so `FIND` with a small area says 7050 rather than 7054; one unrecorded `FIND` ended "found" after 4 s beside the bed (most likely a false sighting; watch with `--record`).

## 22. The AI feed for the `/ai` page, and teach it a word (Plan Z2b; spec 8 Revision 2 §4.5, bridge LLD R27, design-notes §197-§200 — approved 2026-11-04)

> **[Z2b-1]** first (the camera with boxes and depth, status, why, things, teach a word); **[Z2b-2]** the map and the Room / Inside lists on the same feed. The first draft (2026-11-03: uploads to the tank's port 82) is replaced (design-notes §199).

### 22.1 What it is
- The `/ai` page lives on the tank (bridge LLD R27); **its AI data comes straight from the engine.** `cq-drive serve` (§21) gains a **`FeedServer`**: one WebSocket on the laptop, `ws://0.0.0.0:8770/feed` (`--page-port`), that any number of pages (≤ 4) open.
- The engine's hello to the bridge carries `"page": {"port": 8770, "proto": 1}`; the bridge tells the page the address (`ai_at`).
- **Nothing on the feed can drive the tank.** STOP and the programs go from the page to the tank. A slow or gone page costs only its own frames: each page has a newest-wins outbox, and the skill never waits on it.
- Work is done only while a page is connected; with none, the feed costs nothing.
- macOS asks once to allow incoming connections for Python (the owner clicks Allow).

### 22.2 The feed's messages
| Direction | Message | When |
|---|---|---|
| engine → page | `{"t":"hello","proto":1}` | on connect |
| engine → page | **binary frame**: 4-byte header length, header JSON `{"seq":n,"t_ms":…,"boxes":[["toy",0.91,x,y,w,h],…],"cam":len,"depth":len}`, the camera JPEG, the depth JPEG (or none) | with each picture `Perception` handles (≤ 14 / s) |
| engine → page | `{"t":"status","state":"searching","mood":"curious","say":"I'm looking for the toy.","word":"toy","id":7,"pose":{"x":1.2,"y":-0.4,"h":87},"health":"ok","learning":false}` | ~10 Hz |
| engine → page | `{"t":"why","lines":["…","…","…"]}` / `{"t":"things","list":[{"word":"toy","names":[…],"measured":true},…]}` | on change, and on connect |
| page → engine | `{"t":"teach","id":n,"word":"cup","names":["mug"]}` | [Z2b-1] |
| engine → page | `{"t":"rep","id":n,"ok":true,"msg":"I know cup now."}` | the answer |
| engine → page | `map` (binary PNG + its frame), `memory`, `homes`, `achieve`, `health`, `timeline`; page → engine `home`, `forget`, `on_mark` | [Z2b-2] |

- **The frame's details (design-notes §200):** the header length is big-endian; `t_ms` is the bridge's clock of the picture (R17); boxes are sure ones only (maybes left out), `ball:<name>` shown as `ball`. **Depth comes with each picture the map used** (`depth.every_n: 1`); a skipped picture has `depth: 0` and the page keeps the last depth.
- **One frame, one message:** the picture, its boxes and its depth travel together, so the page's two views always show the same moment.
- **Picture sizes:** the camera shrunk to 320 × 240, JPEG quality 70 (~10-15 KB); the depth 160 × 120, near bright, green (the page's palette), JPEG (~3 KB). ~0.2-0.3 MB/s per page on the home WiFi.
- Boxes are positions 0..1000 of the picture, ≤ 8, with the words the child knows. People are shown as `person` boxes; a person is never a thing to find (§21.4).

### 22.3 What it says (a child's words)
- **`Thinking`** (domain, pure) turns the skill's phase and result into `(state, mood, say)`:

| Phase / result | state | mood | say (example) |
|---|---|---|---|
| between words | `ready` | `happy` | "Ready to play!" |
| find: looking round | `looking` | `curious` | "I'm looking round for the toy." |
| find: searching | `searching` | `curious` | "I'm searching for the toy." |
| find: checking a maybe | `checking` | `puzzled` | "Is that the toy? Let me check." |
| find: chasing | `chasing` | `excited` | "I see the toy! Going to it." |
| wander / explore | `exploring` | `curious` | "I'm exploring the room." |
| setxy | `going` | `busy` | "I'm going there." |
| any: recover (getting unstuck) | `unsticking` | `puzzled` | "Oops - I'm getting myself unstuck." |
| done | `done` | `happy` | "I found the toy!" / "Done!" |
| not found / lost / no way / outside / blocked | `failed` | `sad` | the error's own words (7050 ...) |
| learning | `learning` | `thinking` | "I'm learning what a cup is." |
| battery low (telemetry) | (kept) | `tired` | (kept) |

  - `say` changes only when the state or the thing changes, so the phone's voice says each sentence once.
- **`why`** - the last decision in three short lines (purpose / process / performance), from the skill's notes (§20.7): "I want the toy." / "That box-shaped thing 1.2 m ahead might be it so I'm going to look closer." / "I've checked 2 of 3 maybes in 14 s."

### 22.4 Teach it a word [Z2b-1]
- **Where things live:**
  - `config/vocabulary.yaml` (in git) keeps only measured words;
  - **`taught/vocabulary.yaml`** (git-ignored, new `ai-engine/taught/`): `{word, floor: true, names: [...], measured: false, taught: <date>}` per word;
  - **`taught/yoloworld-s-640.mlpackage`** and `taught/words.txt` (the exact list it was made with). The detector loads the taught model when `words.txt` matches both files merged, else the one in `models/` - a worktree whose `models/` points at the main checkout never has its model overwritten.
- **`export_world.py` gains** `--extra PATH` (merged after the measured words) and `--out DIR`.
- **`Teacher.teach(word, names)`** (from the feed):
  1. **checks:** letters, spaces and `-` only, ≤ 24 bytes, ≤ 8 names; never `person` (the person guard is the real rule, §21.4); already known as a word or a name → `ok` "I already know cup.";
  2. refused while a skill runs (the page also refuses while its program runs);
  3. `skill_learning on` to the bridge; writes `taught/vocabulary.yaml`;
  4. runs `uv run --project tools/measure python export_world.py --extra … --out <temp>` as a child process (`asyncio.create_subprocess_exec`; the event loop goes on; 200 s limit; the first run downloads the weights, ~25 MB);
  5. moves the new model into `taught/`, reloads the detector between two pictures, updates `Names`, sends the things list to the bridge (parts, §21) and to the pages;
  6. `skill_learning off`; `rep ok "I know cup now."`.
  - A failure at any step: the taught entry removed, the old model kept, `skill_learning off`, `rep ok:false` with the reason in plain words.
- **A taught word is not measured:** the page says so ("I'll try - I've never seen one"); measuring it on the tank's camera and moving it into `config/` stays the owner's step.

### 22.5 Classes
```mermaid
classDiagram
  class ServeApp {
    -on_teach(page, id, word, names)
  }
  class FeedServer {
    <<adapter: ws :8770/feed>>
    +run(stop) async
    +pages() int
    +frame(header, cam, depth)
    +send(msg)
    +requests() AsyncIterator
    -outbox per page : newest wins per kind
  }
  class FeedPublisher {
    +on_frame(frame, dets, depth) : only with pages
    +tick(now) : status 10 Hz, why / things on change
  }
  class Thinking {
    <<domain, pure>>
    +update(phase, result, thing, battery) Thought
    +why(notes) list~str~
  }
  class Thought { +state +mood +say +changed }
  class Pictures {
    <<domain>>
    +cam_jpeg(frame) bytes
    +depth_jpeg(depth) bytes
    +map_png(room, pose) bytes, meta
  }
  class Teacher {
    +teach(word, names) Reply async
    -export() async : child process
  }
  class TaughtWords { <<file: taught/vocabulary.yaml>> +add() +remove() +merged() }
  class SkillLink { +hello(page port) +learning(on) +set_things() }
  class Names
  class Perception { +reload_detector(path) }
  ServeApp --> FeedServer
  ServeApp --> FeedPublisher
  ServeApp --> Teacher
  FeedPublisher --> FeedServer
  FeedPublisher --> Thinking
  FeedPublisher --> Pictures
  Teacher --> TaughtWords
  Teacher --> Perception
  Teacher --> Names
  Teacher --> SkillLink
```
- **`FeedServer`** uses the `websockets` server the engine already depends on (nothing new to install). Each page has a small outbox: one frame, one status and one of each other kind, newest wins; a page whose send stalls for 5 s is closed. ≤ 4 pages; a fifth is refused.
- **`FeedPublisher`** uses the pictures, detections, depth, `World` snapshot and skill notes `Perception` and the skill already make; it does no model work of its own (only JPEG encoding, ~1-2 ms a frame on the M1).

### 22.6 One frame to the page, and a teach
```mermaid
sequenceDiagram
  participant T as Tank (bridge)
  participant E as Engine (Perception, FeedPublisher, FeedServer)
  participant P as /ai page (from the tank)
  P->>T: hello ai-page
  T-->>P: ai_at ws://laptop:8770/feed
  P->>E: open /feed
  E-->>P: hello proto 1, things, why
  loop each picture
    E->>E: detections + depth (as today)
    E-->>P: frame {seq, boxes, cam jpeg, depth jpeg}
  end
  P->>E: teach cup [mug]
  E->>T: skill_learning on
  E->>E: export (~1 min, its own process)
  E->>T: skill_things (parts), skill_learning off
  E-->>P: rep ok "I know cup now.", things
```
```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> Idle : teach a known word (ok, nothing to do)
  Idle --> Exporting : teach (no skill running): learning on
  Exporting --> Swapping : export ok
  Exporting --> Failed : error / 200 s
  Swapping --> Idle : model reloaded, things sent, learning off, ok
  Failed --> Idle : taught entry removed, old model kept, learning off, not ok
```

### 22.7 Tests (to write first)
- **`Thinking`:** each row of §22.3; `changed` only on a new state or thing; low battery → `tired`.
- **`Pictures`:** the camera at 320 × 240 and the depth at 160 × 120 from recorded frames; the depth colours (near bright).
- **`FeedServer` + a test client:** hello on connect; a frame message splits back into header, camera and depth; a slow page gets the newest frame, never a growing queue, and is closed after 5 s stalled; a fifth page refused; nothing is done with no page.
- **`FeedPublisher`:** status at ~10 Hz; `why` / `things` only on change and on connect.
- **`Teacher`** (the export replaced by a fake process): a bad word refused; a known one `ok` with no export; success swaps the model, adds the word to `Names` and both things lists, learning on → off; a failing export keeps the old model and removes the entry; refused while a skill runs.
- **`TaughtWords`** + the model choice: `words.txt` matching → taught model; else `models/`.
- **`SkillLink`:** the hello carries `page`; `skill_learning` sent.
- **`export_world.py --extra --out`:** run by hand (it downloads weights).

## 23. The Room tab's data on the AI feed, and names on the map (Plan Z2b-2; design-notes §211, bridge LLD R32 — draft)

> Replaces §22.2's [Z2b-2] row (`map`, `memory`, `homes`, `achieve`, `health`, `timeline`; `home`, `forget`, `on_mark`): the Inside tab is dropped and there are no achievements (§211). Only what the ROOM tab draws is sent.

### 23.1 What it is
- The ROOM tab on the `/ai` page (bridge LLD R32) draws the engine's room map with the tank, its trail, home, the play area, the remembered things, names the owner gives the big things, and why. **All of it comes from the feed (§22); the page draws it in its own look.**
- **Nothing here drives the tank.** FIND from the map is the page's one-line Logo program through the tank, as on the Play tab (R27). Names are labels only; there is no word that drives to a name (no GOTO, §191).
- **Work only for a page that shows ROOM:** each page says `room on` / `room off`; with no page on ROOM the engine builds and sends nothing of this section.

### 23.2 Messages (added to §22.2)
| Direction | Message | When |
|---|---|---|
| page → engine | `{"t":"room","on":true}` / `false` | on the tab switch and on connect (a new connection starts off) |
| engine → page | **binary map frame**: the §22.2 binary layout, header `{"kind":"map","seq":n,"cell_m":0.05,"x0":…,"y0":…,"w":…,"h":…,"png":len}`, then the PNG | to a page with room on: at once, then at most 1 / s **when the map changed** |
| engine → page | `{"t":"room", "trail":[[x,y],…], "home":"room2"/null, "area":{"x":…,"y":…,"r":…}/null, "things":[{"word":"ball","x":…,"y":…,"ago_s":120,"where":"near the bed"}], "names":[{"id":3,"name":"bed","x":…,"y":…,"go":[x,y]/null}], "why":{"route":[[x,y],…],"pending":[[x,y],…],"check":[x,y]/null,"looked":[[x,y],…]}, "seen_m2":4.2}` | to a page with room on: at once, then at most 2 / s **when any part changed** |
| engine → page | `status` (§22.2) gains `"pan":-12` (the camera's pan in whole degrees from straight ahead, **left +** like the heading: the pan servo − 90; for the camera view on the map; left out before the first telemetry) | ~10 Hz as now |
| page → engine | `{"t":"name","id":n,"x":…,"y":…,"name":"bed"}` (a new name at a tapped point) / `{"t":"name","id":n,"place":3,"name":"cot"}` (rename) / `{"t":"unname","id":n,"place":3}` | the owner's taps |
| engine → page | `{"t":"rep","id":n,"ok":true,"msg":"Named it bed."}` / `ok:false` with the reason | the answer; the next `room` carries the change |

- **Frames without `kind` are camera frames** (§22.2, unchanged); the page reads `kind` first.
- **Coordinates** are the map's (§18.5): metres, x ahead at the start (home's forward with `--home`), y left. The page turns them: up = +x, right = −y (as `map_image`).
- **The map picture** is one byte per 5 cm cell, a grey PNG of cell **kinds**: 0 unknown, 1 seen before (Plan Z8, shown only), 2 floor seen, 3 low, 4 high. Cropped to the cells that are not unknown plus 0.5 m round them (`x0, y0` = the room point of the crop's corner with the smallest x and y; `w` along x, `h` along y). An 8 × 8 m room fully seen is 160 × 160 = 25.6 KB raw, ~2-4 KB as PNG. No pose on it: the tank comes in `status`.
- **The trail** is the tank's path since `cq-drive serve` started (a point each 5 cm moved, at most 2000 - the oldest dropped), whether or not a word ran. **The play area** is the running word's `AREA` (else the last word's; none: `null`, "anywhere"). **why** is the running skill's notes (§20.7: route, pending candidates, the check, looked-at floor), empty between words. `seen_m2` = cells seen × 0.0025.
- `things`: `ThingMemory.of_kind(all)` (never a person, never gone), newest first, at most 20; `ago_s` from the wall clock.
- **`word` is the Logo word** the page's FIND sends (builder check, my call): the colour finder's `ball:<name>` is sent as `ball` (as `page_boxes` does for boxes), and a thing whose word is no longer in the things list is left out. FIND looks for the **word**, not the pin: with two balls it starts at the newest remembered one (§18.13.23), as `FIND "ball` does today - a pin is never a target of its own (no message on the feed names a spot to drive to).

### 23.3 Names on the map
- **A tap names a block:** `Places.name_at(x, y, name)` takes the blocked cell nearest the tap within 15 cm (none: `ok:false` "Tap a red or amber block to name it."), then that block - the blocked cells joined to it (8 neighbours, at most 4000 cells) - and puts the name at the block's middle (the mean of its cells, moved to the nearest of its cells when the mean falls outside it, as for an L-shaped sofa).
- **A name is a point and a word** `Place(id, name, x_m, y_m)`; it is not tied to the cells, so a block that fades or grows keeps its name where it was. Rename and unname by `id`.
- **Name rules** (as teaching a word, §22.4): letters, spaces and `-`, 1-24 bytes, trimmed, lower case; at most 50 names; the same name twice allowed. A name is never `person`. No skill reads names (they never drive), so names may be changed while a word runs.
- **Kept:** with `--home NAME` saved in the home file with the rest (§20; `about.places`, `HOME_VERSION` 2 - a version-1 file loads with no names); without a home, for as long as `cq-drive serve` runs.
- **GO THERE (§211):** each name carries `go`, a spot to drive to next to its block, or `null`. `Places.go_spot(snap, place, pose)`: the block is the blocked cells joined to the cell nearest the name's point (within 15 cm; none - the block faded - → `null`); the candidates are floor cells **seen this run** (never `seen_before`), not blocked, whose distance to the nearest cell of that block is **0.30-0.45 m** and to any other blocked cell at least 0.30 m; the one nearest the tank's pose (no pose: nearest the name's point) wins; none → `null`. numpy only (no new dependency). Worked out again for each `room` message (a name or the map changed, or the tank moved 0.2 m).
- **Where words** (`where_words(thing, places, things, home)`, domain, pure): the nearest name or other remembered thing within 1.0 m → "near the bed"; else the distance from the origin → "1.2 m from home" (`--home`) or "1.2 m from the start"; rounded to 0.1 m.

### 23.4 Classes
```mermaid
classDiagram
  class FeedPublisher {
    +on_frame(frame, dets, depth)
    +tick(now)
    +room_on(page, on)
    -room : RoomFeed
  }
  class RoomFeed {
    <<app: only while a page has room on>>
    +tick(now, snap, world, notes, area) : map at most 1/s, room at most 2/s, on change
    +on_name(page, msg) Reply
  }
  class RoomPicture {
    <<domain, pure>>
    +kinds(snap, seen_before) uint8 array
    +crop(kinds, cell_m) Crop
    +png(crop) bytes
  }
  class Crop { +x0 +y0 +w +h +cells }
  class Trail {
    <<domain, pure>>
    +add(x, y) bool : every 5 cm, at most 2000
    +points() list
  }
  class Places {
    <<domain, pure>>
    +name_at(snap, x, y, name) Place | Refusal
    +rename(id, name) Place | Refusal
    +unname(id) bool
    +all() list~Place~
    +go_spot(snap, place, pose) xy | None
  }
  class Place { +id +name +x_m +y_m }
  class WhereWords { <<domain, pure>> +where(thing, places, things, home) str }
  class FeedServer { +frame(bytes) +send(msg) +rooms() set }
  class HomeStore { +save(name, home) +load(name) }
  class Home { +places : tuple~Place~ }
  FeedPublisher --> RoomFeed
  RoomFeed --> RoomPicture
  RoomFeed --> Trail
  RoomFeed --> Places
  RoomFeed --> WhereWords
  RoomFeed --> FeedServer
  Places --> Place
  Home --> Place
  HomeStore --> Home
```
- `FeedServer` keeps which pages have room on; the map frame and `room` go only to those (the newest-wins outbox per kind, §22.5, gains `map` and `room`).
- **`RoomFeed.tick` runs in `FeedPublisher.run`'s ~10 Hz loop** (builder check: `FeedPublisher.tick` is the runner's view, called only while a word runs). The trail is fed there from the pose always; the map work is done only when `rooms()` is not empty; it compares the kinds array and the `room` dict with what it sent last, so a still room costs a comparison. `FeedPublisher` keeps the **last word's area** itself (the world's is cleared when a word ends) and the why notes (empty between words). **`pan`** comes from the latest telemetry: the `Telemetry` callable gains it.
- **Replies:** the outbox slot for `rep` is keyed by the request's `id`, so a name answer never replaces a waiting teach answer (builder check).
- `Home.from_run(…, places=None)` copies the live `Places`; with none (a plain `cq-drive --home` run, which has no feed) it **carries the earlier home's names through**, so a run never wipes them (builder check); `room_for_run` leaves them to `Places` at start. `serve` saves the home after each word as now (§21), now with the names; a name change marks the home to save at the next save point.

### 23.5 A page opens ROOM and names the bed
```mermaid
sequenceDiagram
  participant P as /ai page (ROOM)
  participant E as Engine (FeedServer, RoomFeed)
  participant H as homes/room2/home.npz
  P->>E: room on
  E-->>P: map frame (kinds PNG, crop)
  E-->>P: room {trail, home, area, things, names, why, seen_m2}
  loop while on
    E-->>P: status 10 Hz (pose, pan)
    E-->>P: map frame when changed (<= 1/s)
    E-->>P: room when changed (<= 2/s)
  end
  P->>E: name {x, y, "bed"}
  E->>E: Places.name_at: nearest blocked cell, its block, the middle
  E-->>P: rep ok "Named it bed."
  E-->>P: room {names: [... bed]}
  Note over E,H: saved with the home after the next word, and at Ctrl-C
  P->>E: room off (tab PLAY)
```
```mermaid
stateDiagram-v2
  [*] --> Off
  Off --> On : a page sends room on
  On --> On : tick: send map / room if changed
  On --> Off : the last page sends room off or goes
```

### 23.6 Tests (to write first)
- **`RoomPicture`:** kinds from a snapshot (unknown 0, seen before 1, floor 2, low 3, high 4 - high wins over low); the crop has 0.5 m round the known cells and the right `x0, y0, w, h`; an empty map → an empty crop (`w = h = 0`, no PNG sent); the PNG decodes back to the same cells.
- **`Trail`:** a point only after 5 cm; the 2001st drops the oldest.
- **`Places`:** a tap 10 cm from a block names it, 20 cm away refused; the name sits at the block's middle, and on an L-shaped block on one of its cells; bad names refused (empty, 25 bytes, digits, `person`); rename and unname by id; 51st name refused; the same name twice allowed.
- **`Places.go_spot`:** a 40 × 40 cm block in open floor → a spot 0.30-0.45 m from it on the tank's side; a block against unseen floor on the tank's side → the seen side; a block with no seen floor round it → `None`; a spot never nearer than 0.30 m to another block; a faded block → `None`.
- **`WhereWords`:** near a name, near a thing, the nearest of two, beyond 1 m → "x m from home" / "from the start".
- **`RoomFeed`:** nothing built with no page on room; at once on `room on`; the map at most 1 / s and only when changed; `room` at most 2 / s and only on change; a page with room off gets neither; the person never in `things`.
- **`HomeStore`:** names saved and loaded; a version-1 home loads with none.
- **`FeedServer` + test client:** `room on/off` kept per page; `name` / `unname` answered with `rep`; a map frame splits back with `kind: map`.

### 23.7 As built (Plan Z2b-2, 2026-11-05; tank checks pending)
- `domain/room_picture.py` (kinds, crop, PNG, `Trail`), `domain/places.py` (`Places`, `name_check`, `go_spot`, `where_words`), `app/room_feed.py` (`RoomFeed`, `RoomWorld`, `word_of`, `ago_step`), `FeedServer.rooms()` / `room_wanted()` / `room_frame()` / `send_rooms()`, `encode_map` / `decode_map`, `Home.places` (`HOME_VERSION` 2, reads 1 and 2).
- **Changes from §23.2-§23.4:** `RoomFeed.tick(now, pose, area, notes)` reads the rest through a `RoomWorld` callable; the room message (and the GO THERE spots in it) is built only when it may be sent (≤ 2 / s), the spots worked out again when a map frame went out, a name changed or the tank moved 0.2 m (final review I1: ~11 ms for a bed's spot, on the drive's event loop); `ago_s` in the page's steps (0 / whole minutes / 3600 / 86400) so an idle room is not resent; `status.pan` is the camera's **real** pan (the calibration's `pan_map`) from straight ahead, left +; names that fail `name_check` are dropped when a home loads.
- Tests: engine suite 857 passed, 3 skipped (after the final review fixes); ruff + pyright strict clean.

## 24. FIND looks from near and gives a maybe another chance (Plan Z9; design-notes §215 — draft for review)

### 24.1 Why
The room3 floor run (2026-11-06, recorded) showed FIND dropping the real thing. A maybe of the toy at ~1.03 m was
looked at for 1.5 s; the detector flickers at that distance, the tracker's confirm rule (3 sightings within
0.5 s, `objects.py`) was not met, so the spot was **ruled out** - and every later sighting near it was **ignored**
(`Candidates.add`). It was found 65 s later by chance. A chair, confirmed and chased, was lost at 1.3 m when the
camera at the driving tilt saw only its wheeled base; the chase swept from there, gave up, and its candidate was
ruled out. Owner: "even if a single frame captures an object it should trigger a maybe and an investigation";
"to look should be at least 40-50 cm, its camera is not good and only at this distance one can be sure".

### 24.2 What changes (owner: C, then A + B + D)
| | Rule | Today | New |
|---|---|---|---|
| C | **A check looks from near** | from within `SURE_REACH_M` 1.0 m of the spot (tank centre) | from within **`CHECK_CLOSE_M` 0.5 m** of the spot, tank centre (the lens 0.42-0.5 m away, with the pan on the spot: the owner's 40-50 cm); the way to it ends there |
| A | **A ruled-out spot opens again when seen again** | a sighting within `SAME_SPOT_M` of a ruled-out candidate is ignored | it makes the candidate **pending** again (spot moved to the sighting), at most **`REOPEN_MAX` 2** times per candidate; then ignored |
| B | **A close look confirms on 2 sightings** | only the tracker's confirm (3 within 0.5 s) hands over to the chase | during a check's look, **2 pictures with a maybe within `SAME_SPOT_M` of the spot**, any time in the look, confirm it: the chase takes over with a fix made from the newest such maybe |
| D | **A chase that loses the thing leaves a candidate** | lost: the candidate it came from is ruled out, nothing is left | lost: the thing's **last seen spot becomes a pending candidate** (a new one, or the nearby one reopened under A's limit), checked from near like any other |

Unchanged: `MAYBE_SCORE` 0.15 (a single picture already makes a maybe); the tracker's own confirm rule for things
seen in passing; the search's "floor looked at" radius `SURE_REACH_M` 1.0 (my call: one glimpse now always gets
a close look, so the search itself need not crawl at 0.5 m); the chase's stop 0.28 m from the lens; FIND never
targets a person (a person is never a maybe of a find word); the play area (maybes outside it are never
candidates); `CHECK_TRIES` 3 for checks that could not get near; `CHECK_LOOK_S` 1.5.

### 24.3 Classes
```mermaid
classDiagram
    class Candidate {
        +x_m: float
        +y_m: float
        +state: pending | ruled_out
        +remembered: Remembered | None
        +tries: int
        +reopens: int  %% new: times opened again (A)
        +spot() XY
    }
    class Candidates {
        +add(spot) %% A: near a ruled-out one -> reopened while reopens < REOPEN_MAX
        +seed(remembered)
        +pending() list~Candidate~
        +ruled_out() list~XY~
        +rule_out(c)
        +route(c, at, costs, routes) %% near_m = CHECK_CLOSE_M (C)
        +next(at, costs, routes) Candidate | None
    }
    class _Check {
        +cand: Candidate
        +phase: look | closer
        +hits: int  %% new: pictures in this look with a maybe at the spot (B)
        +last_maybe: XY | None  %% new (B)
    }
    class RoamSkill {
        -_checking(...) %% C: CHECK_CLOSE_M 0.5; B: 2 hits -> confirmed
        -_chase(...) %% D: lost -> candidate at the last seen spot
        -_maybe_fix: TargetFix | None  %% new (B): the fix made from maybes while the tracker has none
    }
    Candidates "1" o-- "*" Candidate
    RoamSkill --> Candidates
    RoamSkill --> _Check
    _Check --> Candidate
```

### 24.4 A candidate's life
```mermaid
stateDiagram-v2
    [*] --> pending: a maybe (one picture is enough) / a remembered spot / a chase lost it (D)
    pending --> checking: next() - the nearest with a way to within 0.5 m
    checking --> chase: the tracker confirms, or 2 pictures in the look show it (B)
    checking --> ruled_out: looked at from within 0.5 m, not confirmed
    checking --> pending: could not get near (tries < 3)
    checking --> ruled_out: could not get near 3 times
    ruled_out --> pending: seen again near it (A), reopens < 2
    chase --> pending: lost (D) - its last seen spot
    chase --> [*]: arrived, done (0.28 m from the lens)
```

### 24.5 The close look (B), one tick
```mermaid
sequenceDiagram
    participant P as Perception (maybes, fix)
    participant R as RoamSkill
    participant C as Candidates
    participant H as ChaseSkill
    P->>R: SkillInput(maybes, fix=None)
    R->>C: add(each maybe) (A: may reopen)
    alt check, phase look, pictures still
        R->>R: a maybe within SAME_SPOT_M of the spot in this picture? hits += 1, last_maybe = it
        alt hits >= 2
            R->>R: _maybe_fix = TargetFix(oid -1, last_maybe, age 0); state chase
            R->>H: tick(fix = tracker fix or _maybe_fix)
        else look over (1.5 s still), within 0.5 m
            R->>C: rule_out(cand)
        end
    end
```
- **The made-up fix (B):** `TargetFix(oid=-1, x, y, seen_age_s)`, refreshed by each later maybe within
  `SAME_SPOT_M` of it (age 0 then, growing by the tick's time otherwise); the tracker's own fix, when there is
  one, always wins. The chase's lost rule (`LOST_AFTER_S` 3 s unseen while the camera looks at the spot) applies
  to it unchanged, so a flicker of the thing keeps the chase going and nothing for 3 s ends it (then D).
- `hits` counts **pictures** (`inp.used`), not ticks, so one picture read on several ticks counts once.
- **Ruled out and the memory:** a remembered thing whose spot is ruled out from near is still marked gone (as
  today); a later confirm of it lists it again (the memory's own rule).

### 24.6 Tests (pytest, `ai-engine/tests/`)
- `test_candidates.py`: a sighting near a ruled-out candidate reopens it, spot moved, `reopens` 1; a third
  reopen is ignored (`REOPEN_MAX` 2); the route ends within 0.5 m (`near_m`).
- `test_roam_find.py` (or the find tests): from 1.0 m a check drives to within 0.5 m before its look (C); a look
  with maybes at the spot in 2 pictures hands over to the chase with the made-up fix (B), one picture does not;
  the same picture on two ticks counts once; a ruled-out spot seen again is checked again (A); a chase lost
  leaves a pending candidate at the last seen spot (D); a person never becomes a candidate (unchanged, kept).
- Replay: `cq-drive --replay` of the room3 recording runs (decisions differ from the recorded ones - expected).
- **Floor check (owner present):** the room3 runs again - FIND toy with the toy ~1 m off the first look; FIND a
  chair; each: what moves, steps, floor confirmed, camera check before.

### 24.7 As built (Plan Z9, 2026-11-06; design-notes §215)
- **Constants:** `reach.CHECK_CLOSE_M` 0.5 (tank centre; roam's check and the candidates' route both use it -
  the search's `SURE_REACH_M` 1.0 untouched); `candidates.REOPEN_MAX` 2 (`Candidate.reopens`); `roam.CHECK_HITS` 2
  (`_Check.hits`, `_Check.last_maybe`).
- **B as built:** a hit is counted on a tick with a new picture (`inp.used`), the camera still and not being sent
  this tick, and a maybe within `SAME_SPOT_M` of the check's spot. At 2 hits `RoamSkill._maybe_fix` =
  `TargetFix(-1, last maybe, 0)` and the chase takes over; each later maybe within `SAME_SPOT_M` of it moves it
  (age 0), else its age is the time since; a tracker fix clears it. Cleared when the chase is lost.
- **D as built:** `ChaseSkill.last_seen` (the target last approached); on `lost` / `not_found` the check's
  candidate is ruled out as before, then the last seen spot goes through `RoamSkill._sighting` (the play-area
  test the maybes use) into `Candidates.add` - so it reopens the ruled-out one under `REOPEN_MAX`. A thing lost
  again and again is chased 1 + `REOPEN_MAX` times, then left (Z6 review M1 kept).
- **A consequence to watch on the floor:** a maybe that shows at one spot in every still picture from 0.5 m now
  ends FIND `done` beside it (sim `test_a_maybe_in_every_close_picture_is_taken_as_the_thing`; before §24 it was
  ruled out once). That is B as approved - a steady false detection at 50 cm would be taken for the thing.
- **Tests changed because §24 changes what they pin:** `test_a_ruled_out_spot_ignores_later_sightings` →
  `..._seen_again_opens_again_at_most_twice`; `test_a_candidate_whose_chase_gives_up_is_ruled_out` → the two D
  tests; the sim's "checked once" false maybe → taken as the thing; two 1.05 m bounds → `CHECK_CLOSE_M` + 0.05.
  New: `test_a_route_to_a_candidate_ends_within_half_a_metre`, `test_a_check_from_one_metre_drives_to_half_a_metre_before_its_look`,
  five close-look tests (two pictures, one picture, same picture twice, a sighting away, the tracker's fix wins).
- **Checks:** engine suite 864 passed, 3 skipped (the wall-clock tests `test_route_is_quick` /
  `test_explore_picks_quickly_by_searching_outward` each failed once under the full run's load and pass alone;
  their code is untouched); ruff and pyright clean. `cq-drive --replay rec_room3/word-4-5` runs to the end and
  departs from the recorded decisions at tick 230 (expected: the check now drives closer).
- **Final review (opus) fixes:** I1 hits count only in a look from near (`d <= CHECK_CLOSE_M + CHECK_NEAR_TOL_M`):
  two pictures from 1 m drive it closer; I2 only a new picture's maybes make or reopen candidates; M1 only a new
  picture refreshes the made-up fix; M2 (re-graded Important - the find ended `blocked`) a made-up fix outside the
  play area is never chased (`_inside`, §196: its edge is checked, the find may end `outside_area`). M3 noted: a
  pending candidate follows each new sighting within `SAME_SPOT_M`, so the looked-at spot can drift during a
  look - watch on the floor. M4: the tests live in `test_drive_candidates.py`, `test_drive_roam.py`,
  `test_drive_roam_sim.py` (not the §24.6 names). Tests: `test_two_pictures_from_one_metre_do_not_confirm_it_drives_closer`,
  `test_the_same_picture_again_does_not_reopen_a_ruled_out_spot`, `test_the_made_up_fix_is_not_refreshed_by_a_re_read_picture`,
  `test_close_sightings_outside_the_play_area_are_never_chased`.
- **Floor check:** pending (owner present) - FIND toy with the first look from ~1 m, FIND a chair.

## 25. FIND uses sightings from turning pictures, takes a second look at a glimpse while the camera moves, checks the nearest maybe first, and a lost chase checks from near (Plan Z10; design-notes §217 — approved 2026-11-06)

### 25.1 Why (floor run 2026-11-06, room4, `FIND "box`, recording `rec_room4/word-5-5`)
- **Glimpses are thrown away.** 347 of 659 ticks had no usable picture: pictures taken while the tank turns (> `GATE_DPS` 45°/s) or the camera moves (> `CAM_RATE_DPS` 20°/s) are skipped by the picture gate (`FrameGate.camera_for` → "turning" / "camera moving"). Their detections never reach FIND, though the `/ai` feed draws them - the owner saw the box flash "many times" and FIND did nothing.
- **Why they are skipped (§15.2):** turning - **blur** (not the pose: the gyro gives the heading, and a picture's capture time is on the one clock, R17); the camera moving - the SG90 servo has no sensor, so mid-move its real angle lags the angle it was sent to by an unknown amount. Both rules were made for the **room map**, where a wrong mark can block a route; FIND inherited them.
- **The far check goes first.** FIND began by checking a box remembered 3 m away; a new sighting 0.5 m away at 6 s became a pending candidate but waited until the far check ended.
- **A lost chase searches in place.** At 16 s the detector stopped reporting the box 0.9 m ahead; the chase swept the camera (9 s), turned half round, swept again - 20 s - and ignored 25 unsure sightings of the box meanwhile (the chase only follows the tracker's fix). 7052 ended it (§25.6).
- **Owner (2026-11-06):** "if one flash, it should investigate"; "why throw away pictures while turning - we know the tank angle or camera angle"; for the camera moving: "stop the camera, with a margin of error ... deduce at what angle the camera may be". Decided: **A1** turning pictures' sightings are used, **A2** a second look at a glimpse while the camera moves (its angle between where the move started and where it was sent), **B** the nearest maybe first, and the lost chase handed to the near check.

### 25.2 What changes
- **A1 - turning pictures count for FIND.** For a picture skipped only for "turning", the object pipeline places its detections (sure and unsure, ≥ `MAYBE_SCORE`) with the camera at the capture time as for a still picture (`FrameGate.camera_turning(cap_us)`: the same model without the turning gate) and lists them as **maybes** of that picture. The tracker and the room map do not use them (blur and the map's strict rules stay). A timing error of 30 ms at 65°/s is 2°, ~7 cm at 2 m - fine for a spot that is checked from 50 cm anyway.
  - `SkillInput` gains `fresh: bool`: the maybes come from a new picture (used, or turning). `used` keeps its meaning (the search's "looked at" marks only from used pictures). Roam's sightings take maybes when `fresh` (today: when `used`).
- **A2 - the second look, while the camera moves.**
  - For a picture skipped for "camera moving" (pose and servo angles known), each detection of the thing's kind ≥ `MAYBE_SCORE` becomes a **`Glimpse`**: its class, where the tank was, and a **bearing range** on the map: heading at capture − (pan) − `atan((u - cx) / fx)` for every pan between **A** = the pan of the last still sample before the picture (where the move started) and **B** = the pan the tank reported at the capture time (where it was being sent; the servo lags behind it, never ahead).
  - `SkillInput` gains `glimpses: tuple[Glimpse, ...]`: the thing sought's, since the last tick (find only).
  - `RoamSkill`, while it drives, looks round or drives to a check (not during the close look, the chase or a way out), takes a glimpse as a **second look**: stop; camera to the middle of the range - one look when the range is at most `ONE_LOOK_DEG` 50° wide (the lens sees ~82°), else one look at each end; a look beyond ±90° pan first turns the tank on the spot (on the map's rules, like every turn); `SECOND_LOOK_S` 1.5 s of still pictures each. Sightings there are maybes as today → candidates (a sure one the tracker confirms → the chase). Then back to what it was doing.
  - **Not over and over:** a glimpse whose range's middle is within `GLIMPSE_SAME_DEG` 20° of a bearing already looked at from within `SAME_SPOT_M` 0.5 m in the last `GLIMPSE_FORGET_S` 15 s is ignored; at most one second look per `SECOND_LOOK_GAP_S` 3 s.
  - **Not chosen:** a slower camera (≤ 20°/s every move: a 90° swing 4.5 s instead of < 1 s); predicting the servo's real angle from the Uno's smoothing (Plan W) - kept for later if second looks are too many.
- **B - the nearest first.** While driving to a check (phase "closer"), a pending candidate whose route-free distance is less than 0.6 × the current one's **and** at least 0.5 m less takes over; the current one stays pending (not ruled out, no reopen counted).
- **The lost chase checks from near (C).** Inside FIND the chase does not search in place: when it loses the thing (no fix, or `LOST_AFTER_S`), it ends `lost` at once; roam's §24 D rule makes the last seen spot a pending candidate, checked from 50 cm with the close look (§24 B: 2 maybes confirm). `ChaseSkill(search_when_lost=False)`; the plain chase keeps its sweep.
- **7052 watch (§25.6):** the skill link logs a line when two of its sends are more than 250 ms apart, and the bridge's 300 ms deadman stays as it is.

### 25.3 Classes
```mermaid
classDiagram
  class Glimpse {
    +str cls
    +XY at
    +float lo_rad
    +float hi_rad
    +int t_us
  }
  class FrameGate {
    +camera_for(cap_us) CameraModel|str
    +camera_turning(cap_us) CameraModel|None  new (A1)
  }
  class ObjectPipeline {
    +on_frame(f, size, dets, cam) CameraModel|str
    +maybes() list~Located~
    +maybes() list~Located~  also from turning pictures (A1)
    +glimpses() list~Glimpse~  new: skipped "camera moving" (A2)
    +fresh() bool  new
  }
  class World {
    +input() SkillInput  glimpses of the goal's kind since the last tick
  }
  class SkillInput {
    +maybes tuple~XY~
    +fresh bool  new
    +glimpses tuple~Glimpse~  new
  }
  class RoamSkill {
    -_second: _SecondLook|None  new
    -_looked: list~(XY, bearing, t)~  new
    +tick(now, inp) SkillOut
    -_second_look(now, at, ...) SkillOut  new
    -_nearer(at, current) Candidate|None  new (B)
  }
  class _SecondLook {
    +list~float~ bearings
    +int i
    +float t0
  }
  class ChaseSkill {
    +search_when_lost: bool  new (False inside FIND)
  }
  ObjectPipeline --> Glimpse
  ObjectPipeline --> FrameGate
  World --> ObjectPipeline
  World --> SkillInput
  RoamSkill --> SkillInput
  RoamSkill --> _SecondLook
  RoamSkill --> ChaseSkill
```

### 25.4 A glimpse, in time
```mermaid
sequenceDiagram
  participant P as ObjectPipeline
  participant W as World
  participant R as RoamSkill
  participant T as Tank
  P->>P: picture skipped "camera moving" (pan from A to B), a box at pixel u
  P->>W: Glimpse(box, at, bearings for pan A..B)
  W->>R: SkillInput.glimpses = [box glimpse]
  R->>R: not looked at near this bearing in 15 s?
  R->>T: stop; camera to the range's middle (two looks if wider than 50°; turn first if beyond 90°)
  loop 1.5 s of still pictures
    P->>W: used picture, box maybe (x, y)
    W->>R: maybes
    R->>R: candidate added (or the tracker confirms: chase)
  end
  R->>R: back to what it was doing (B: the nearest candidate first)
```

### 25.5 Tests (pytest, `ai-engine/tests/`)
- **Turning pictures (A1):** a picture skipped "turning" with a box → a maybe at the same floor spot a still picture would give; `fresh` true, `used` false; the tracker's list unchanged; roam makes it a candidate.
- **Glimpse range (A2):** a "camera moving" picture, heading 90°, the last still pan 0, the reported pan +30° (right), a box at the image centre → range 60°-90°; at the right edge → both ends less by the half lens angle; "no pose" → no glimpse; a person → never.
- **Second look:** driving, a glimpse range 30°-60° left → stop, camera pan −45°, 1.5 s still; a maybe there → pending candidate; then back to driving. A range 80° wide → two looks. A range behind (150°) → a turn on the spot first. The same middle again within 15 s → ignored; another 30° away → looked at.
- **Not during:** the close look, the chase, a way out → glimpse ignored.
- **Nearest first:** checking a candidate 3 m away, a new one 0.6 m away → it becomes the check, the far one stays pending; one 2.5 m away → no switch.
- **Lost chase:** a chase that loses its fix ends `lost` at once (no sweep), the last seen spot is the next check; the plain chase still sweeps.
- **Sim (`test_drive_roam_sim.py`):** the box seen only on turning pictures → found (today: not found), if the sim world can give turning pictures; else a roam-level test with `fresh` maybes.
- **Floor (owner):** `FIND "box` from where the box flashes while it turns; a box 0.5 m away while a remembered one is 3 m away; a box lost in the chase.

### 25.6 The 7052 in that run
The engine ticked every ~66 ms to the end (longest gap 0.15 s) and the tank's telemetry kept coming (longest gap 0.29 s); the bridge ended the skill on its 300 ms deadman. The skill link's sends are not recorded, so where the gap was (laptop, WiFi, bridge) is not known: Z10 logs send gaps over 250 ms to find it next time. The deadman is a safety rule and is not loosened.

### 25.7 As built (Plan Z10, 2026-11-07; floor check pending)
- **A1:** `FrameGate.camera_turning`; `ObjectPipeline` lists a turning picture's sightings as maybes (never the tracker, never the map) and says so with `fresh()`; `SkillInput.fresh` (`make_input` defaults it to `used`; old logs read it as `used`); roam's sightings take maybes when `fresh`. A person is listed like in a still picture (find never seeks people), and a box over a person is cleared as before.
- **A2:** `Glimpse(cls, at, lo_rad, hi_rad, t_us)`; `CameraAngles.still_pan_before` = the newest sample whose ±40 ms rate is ≤ `CAM_RATE_DPS` (a reported pan that has arrived is not "still" while the servo lags); bearings through `CameraModel.pixel_ray` at the start pan and at the reported pan. `World` collects the goal's glimpses until the next input; the decisions log keeps them (old logs: none).
- **The second look:** roam state `"second"`; `SECOND_LOOK_MAX_S` 4 s per look (my call, as the chase's sweep cap); a check's time pauses while it looks elsewhere; the chase hand-over clears it.
- **B:** `NEARER_FACTOR` 0.6, `NEARER_BY_M` 0.5; the far check stays pending with no try counted.
- **C:** `ChaseSkill(search_when_lost=False)` inside find: `lost` at once; a chase that starts with nothing seen still looks round.
- **§25.6:** `LeaseDriver(note=print)` prints "skill link: N ms between drive frames" over 250 ms.
- **Not done:** a sim test with sightings only while turning (the sim gives none while turning; a roam test covers it).
- **Final review fixes (Opus, 2026-11-07):**
  - I1: a glimpse pointing at the spot being checked, or at a candidate (pending or ruled out) within `GLIMPSE_KNOWN_M` 4 m, is that one - no second look (the camera following a spot in 8° steps makes moving pictures of it).
  - I2: the second look comes after the stop rules (an echo nearer than `clear_m` ends the run `blocked` in it too); its turn gives up after `SECOND_TURN_S` 3 s (a slipping track) and looks as far as the camera goes.
  - Nearest-first takes only a candidate with a way to it. A turning picture's maybe makes candidates but does not refresh a fix made from maybes (only still pictures do).
  - **Replays:** an old FIND recording replays its inputs unchanged, but its decisions differ where the old chase was lost (now it ends at once) or a much nearer candidate was waiting - a `--replay` mismatch there is this plan, not a bug.
  - Tests for a refused turn, no second look while chasing, and a second look from a check that goes back to it with its time paused.

### 25.8 A sighting ends the opening look round (Plan Z10b; design-notes §217 — approved and built 2026-11-07)
- **Why (floor run 2026-11-07, room5, `FIND "box`, `rec_room5/word-1-6`):** the box was seen in a turning picture at 15.4 s and five times more from still pictures at 19.0-19.5 s - a pending candidate from 15.4 s - but the opening look round (the chase's sweep, half turn, sweep) ran on to 24.4 s before the check began. Done at 30.3 s; it could have been ~21 s. Its 3 glimpses (camera moving) were ignored too: no second look during the chase.
- **Change:** inside FIND, while the chase is still in its opening look round (nothing seen by the tracker yet: chase state `start` / `sweep` / `spin`):
  - a **new pending candidate** (a maybe from this run - remembered spots already skip the look round, §20) ends the look round at once: the chase is put aside quietly (no result, the tank stops), roam goes to `drive`, and the candidate is checked as usual (look, closer, the close look, §24);
  - a **glimpse** ends it the same way and takes the second look (§25.2 A2) first;
  - a thing the tracker confirms still goes straight into the chase's approach, as today.
- **Not changed:** the look round when nothing is seen; the chase's approach; the close look; every stop rule.
- **Classes:** `RoamSkill._chase` checks `self.chase.state in ("start", "sweep", "spin")` and the pending list / this tick's glimpses before ticking the chase; a fresh `ChaseSkill` replaces the put-aside one (as after a lost chase).
- **Tests:** a look round with a maybe at 1.5 m → state `check` within one tick, the camera on the spot; a glimpse during the look round → `second`, then `drive`; a remembered spot → no look round (unchanged); a tracker fix during the look round → the approach (unchanged).
- **Floor:** `FIND "box` from where the box flashes during the look round: the check starts within a tick of the first sighting.
- **As built:** in `RoamSkill._chase`, the look round (chase `start` / `sweep` / `spin`, nothing seen) ends on any pending candidate (the next tick checks it) or a new glimpse (its second look, then `drive`); a fresh chase replaces the put-aside one. Tests: the three above; roam, sim and replay tests pass.

### 25.9 SEE? and HOWFAR count single sightings too (Plan Z10c; design-notes §217 — approved 2026-11-07)
- **Why (lesson 5 with LAUNCH, room9, 2026-11-07):** the tank wandered 2 min / 21.9 m; the launched part asked HOWFAR "toy" ~220 times and was told "not seen" every time, while the owner saw the toy recognised on the `/ai` feed. `Questions` (§21.3) answers only from the tracker's **confirmed** things (3 sightings within 0.5 s); a weakly seen toy while driving is never confirmed. FIND acts on single sightings since Z9/Z10; the questions did not.
- **Change:** `World` keeps the last `SEEN_S` 0.5 s of **sightings** - every fresh picture's located detections (used, or taken while turning, §25.2 A1; `ObjectPipeline.maybes()`, any class), with their capture time. `SEE?` is true for a confirmed thing seen within 0.5 s **or** a sighting of the word within 0.5 s; `HOWFAR` is the nearest of both, from the lens. Persons are never sought (the vocabulary), unchanged.
- **Cost (owner accepted):** a false sighting can make SEE? true or HOWFAR answer for a moment.
- **Classes:** `World.recent_sightings(now_us) -> list[Located]` (a deque of `(cap_us, list[Located])`, trimmed to 0.5 s); `Questions._near(world, word, now_s) -> list[tuple[float, float]]` = the confirmed things' and the sightings' places.
- **Tests (`test_questions.py`, `test_world.py`):** a single sighting 0.3 s ago → SEE? true, HOWFAR its distance; 0.6 s ago → false / -1; a confirmed thing nearer than a sighting → its distance; another word's sighting → no; the World keeps fresh pictures' sightings for 0.5 s and drops older ones.

### 25.10 Where the tank's body has been, nothing stands (Plan Z10d; design-notes §217 — approved and built 2026-11-07)
- **Why (lesson 1, room8, 2026-11-07, `rec_room8/word-1-1`):** `FORWARD 60  RIGHT 90  FORWARD 40` then `SETXY 0 0`. At the corner the depth picture marked **low obstacles on clear marble** along the next 40 cm (reflections or the floor stripe - not known); the plain `FORWARD 40` drove over them. `RoomMap.body_over` clears what the body covers only one miss (-0.4) per cell per 100 ms and only cells wholly inside the footprint shrunk 2 cm, so marks at full strength (+4) along the path and at the body's edges stayed. Replayed: **the tank's own pose was not allowed** (marks 7-12 cm behind its centre and at its sides), so every spin, every back-up (even 5 cm) and every fan curve was refused; the ways out stood 12.5 s and SETXY ended `blocked` (7024). From open floor the same lesson passed.
- **Change:**
  - **A - the driven trail is free.** `body_over` **clears** the cells the shrunk footprint covers wholly - both layers set to the free side (`-clamp`), seen - instead of one miss: the tank's body was there, nothing stands there. Marks only partly under the body keep today's rule (pose drift).
  - **B - a way out of marks the body already covers.** Marks under the tank's own outline now cannot be real. In the ways out, a turn or a back-up is judged with the cells the body covers now **set aside** (as `_back_ok` already does for unseen floor, design-notes §170): it may leave them, never enter new ones; backing still only over known-free floor.
- **Not changed:** real obstacles (the tank cannot drive through them, so A never clears one it did not cross); the fan's own rule while driving; the sonar stop; why the depth picture marks shiny floor (a later question).
- **Classes:** `RoomMap.body_over` (clear, not miss, for wholly covered cells); `Footprint.allowed(cost, at, poses, ignore=frozenset())` and `turn_ok(..., ignore=...)`; `Recovery._turn` / `_back_ok` pass `ignore` = the cells the body covers at the step's start.
- **Tests:** a mark at +4 under the shrunk body is gone after one `body_over`; a mark only partly under it is not touched (as before); a tank with marks under its rear and sides (the room8 layout, synthetic): before - turn and back refused; after - backing over its known-free trail allowed, a spin allowed when it meets only covered marks, a spin into a new mark still refused; the stuck SETXY replayed locally (not committed: the recording is the owner's room) moves within 2 s.
- **As built:** B became a **driven record**: `RoomMap.driven` - every cell the tank's **whole** body touches (sampled ~1 cm, edges included), cleared again when a mark is seen there afterwards (`hit`); in the snapshot and the decisions log (old logs: none). Setting aside only "marks under the body now" was not enough: the false marks lay along both edges of the track, so backing would meet the next ones. The ways out (`Recovery._turn`, `_back_ok`) set driven marks aside and count driven cells as known floor; the fan and every other move keep the rule as it was. A as designed (`-clamp`, wholly under the shrunk body). `body_over` 0.34 ms at 10 Hz. Tests: 2 room map, 4 ways out (backs out along its track; marks it never drove over still stop it; a spin meeting only driven marks allowed; a spin into a new mark refused), the log round trip; the full suite 920 passed. The stuck room8 run could not be replayed with the fix (its log has no driven record) - the room8-layout test stands in.
- **Review fixes (Opus, 2026-11-07):**
  - **I1:** the driven record reaches up to ~5 cm past the body's sides, and a turn's corners sweep wider than the track - a chair leg passed close could be set aside and hit. Now **turns** set aside only the **low** marks **inside the outline now** (`ignore_under`); **backing** keeps the driven track (it retraces its own width) but never a **high** mark (`marks_within` keeps high cells; the known-floor exemption too). Tests: a spin into a low or high mark 2 cm beside the track refused; a spin meeting only marks under the body allowed; backing never sets a high mark aside; the room8 layout still backs out.
  - **Minors:** the sightings list clears when the bridge's clock goes back and is trimmed on every picture; sightings are timed at the readout's middle (as the tracker); the look round's glimpse starts its second look on the next tick (the stop rules in force); this section's text. Noted (no change): a real mark that drift puts wholly under the shrunk body is wiped and needs ~6 hits to come back - play tolerance.

## 26. What the tank makes of the picture: the MARKS layer on the AI feed (Plan Z11; design-notes §221, bridge LLD R33 — draft for review)

### 26.1 Why
- The `/ai` page's VIEW B shows the depth picture (Depth Anything V2 Small's inverse depth, 2nd-98th percentile into green, 60 % over the camera picture). Owner (2026-11-07): "why is the depth map like this, it doesn't provide much - are we using it?" It is used (the room map's marks, the camera's real tilt, heights - §18.3-§18.5), but the view shows the raw relative depth, not what the engine concludes; on a mostly flat floor it is a smooth gradient.
- Today's SETXY problem (§25.10) came from **false low marks on shiny marble** - invisible on the page until replayed. A layer showing the engine's own conclusion per picture makes such marks visible as they happen.

### 26.2 What changes
- `HeightPoints.classify` (§18.4) already sorts every 4th pixel into floor / low / high / above (or nothing: too far, bad depth, not placed). It also returns that sort as a **class picture** (`Marks.classes`, uint8, the strided grid: 0 nothing, 1 floor, 2 low, 3 high, 4 above). Nothing else in `Seeing` or the map changes.
- The feed frame (§22.2) gains a third part after the depth JPEG: the class picture as raw bytes, the header `"marks": [w, h]` (absent: none). A page that does not know it ignores the extra bytes (`splitFrame` only reads `cam` + `depth`).
- Only pictures the map used carry it (the marks of a picture are what it adds to the map); skipped pictures send none.
- Size: ~80 × 60 = 4.8 KB a picture, only while a page is connected (§22) - under the depth JPEG's typical size.

### 26.3 Classes
```mermaid
classDiagram
  class Marks { +floor_xy +low_xy +high_xy +above_xy +classes : uint8[h, w] }
  class HeightPoints { +classify(cam, range_m) Marks }
  class AiFeed { +on_frame(cap_us, rgb, dets, inv, classes) }
  class feed_encode { +encode_frame(header, cam, depth, marks) bytes }
  HeightPoints --> Marks
  AiFeed --> feed_encode
```

### 26.4 Tests
- `classify` on a synthetic floor with a 5 cm box and a 15 cm box: the box pixels are class 2 / 3, the floor 1, sky 0; the xy lists unchanged.
- `encode_frame` / `decode_frame` round trip with marks; an old-style frame (no marks) decodes as before.
- The feed sends `marks` only with a used picture.

### 26.5 As built (2026-11-07, branch `plan-z11-marks`)
- `Marks.classes: NDArray[np.uint8] | None` - `classify` builds it from the same four masks (`np.select`), on its stride-4 grid; every other `Marks(...)` caller keeps four arguments.
- `encode_frame(header, cam, depth, marks=None)` adds `marks: [w, h]` to the header and the bytes after the depth. **Ruling:** `decode_frame` stays a 3-tuple and a new `decode_marks(b) -> (w, h, bytes) | None` reads the third part, so no existing caller changes.
- `Perception` now calls the feed hook **after seeing** (seeing still off the event loop, in a thread) with a fifth argument, the picture's classes - `None` for a picture the map did not use or one without depth. The hook still runs once per decoded picture.
- `FeedPublisher.on_frame(..., classes=None)` passes them to `encode_frame`.
- Tests: `test_classify_also_gives_the_class_picture`, `test_marks_round_trip_and_an_old_frame_has_none`, `test_marks_only_when_given`, `test_on_frame_after_seeing_with_its_classes` (fails with the hook passing `None`).
- **Final review fixes (Opus, 2026-11-07):** I1 - raw, the class picture was 19 200 B a VGA frame (~2.8 Mbit/s per page at 18 / s, on the same WiFi as the camera): it is now **zlib-packed** (level 1), the header `marks: [w, h, n]` with `n` the packed length; a floor with a box packs to well under 1 KB (`test_a_vga_class_picture_is_small_on_the_wifi`). M2 - the feed hook runs in a `finally`, so a picture whose seeing fails still goes to the page (without classes) before the error ends the run (`test_the_picture_goes_to_the_page_even_when_seeing_fails`).

## 27. A quicker route planner (Plan Z12; design-notes §222 — draft for review)

### 27.1 Why
`RoutePlanner.route` (§18.13.3) takes 2.1 ms median and 13.1 ms at worst on the M1 under load (20 routes on a
random 8 m room of 30 boxes); `test_route_is_quick` allows 20 ms and failed at 23.7 ms on a busier machine (§220).
While driving, the depth model and the detector share the CPU, so routes slow down there too. The time is all in
the search loop: `dict.get` for `best`, a bounds check per neighbour, `divmod`, and the heuristic as a function call.

### 27.2 What changes (`domain/drive/route.py` only)
- `_Grid` gains a **padded** copy of the factors: a flat `list[float]` of `(g + 2)²` cells, the border closed
  (`inf`), so a neighbour can never fall off the grid and the bounds check goes; `nbrs: list[tuple[int, float]]`
  - the eight steps as (index offset `di * (g + 2) + dj`, length × cell size), in today's `STEPS` order.
- `_Grid.search_from(s) -> list[float]`: the padded factors with the start cell open (today's `factors_from`).
- `best` becomes a flat `list[float]` (inf = not reached) and `came` a flat `list[int]` over the padded grid.
- `route`, `nearest` and `costs` keep their signatures and results. The heuristic and `arrived` are written inline
  with today's formulas (the same floats).
- Cell numbers on the padded grid keep today's order (row, then column), the heap entries keep today's shape
  (`(f, so_far, cell)` / `(so_far, cell)`) and the neighbours today's order, so ties break as today and the costs
  add up in the same order: **the same results exactly**, not just equally cheap ones.
- No new library; numpy builds the padded list once per cost map (as today's grid).

### 27.3 Classes (as built)
```mermaid
classDiagram
    class RoutePlanner {
      +half_w: float
      +route(cost, start, goal, goal_ok, near_m) list~XY~ | None
      +nearest(cost, start, accept) tuple~int,int~ | None
      +costs(cost, start) FloatArray
      +grid_of(x, y) tuple~int,int~
      +grid_centre(i, j) XY
      -_grid_for(cost) _Grid
      -_dijkstra(grid, s, accept)$ tuple~list~float~, tuple~int,int~ | None~
    }
    class _Grid {
      +g: int
      +cell_m: float
      +factor: FloatArray
      +w: int  «g + 2»
      +padded: list~float~  «(g+2)² cells, border inf»
      +steps: list~tuple~int,float~~  «offset, step length, STEPS' order»
      +pad(i, j) int
      +unpad(k) tuple~int,int~
      +octile_from(t, k2) list~float~  «A*'s h for every cell»
      +search_from(s) list~float~  «the start open; replaces factors_from»
      +of(x, y) tuple~int,int~ | None
      +centre(i, j) XY
    }
    class CostMap
    class ReferencePlanner {
      «tests/route_reference.py: today's planner and grid, verbatim»
    }
    RoutePlanner --> _Grid : one per cost map
    _Grid --> CostMap : built from
    ReferencePlanner ..> RoutePlanner : the same results (test)
```

### 27.4 Tests
- `test_the_quick_planner_gives_todays_routes`: today's planner kept as a test-only reference
  (`tests/route_reference.py`, with today's grid copied too); on 30 random maps (boxes, walls, the start in a closed cell, ends off the map,
  `goal_ok`, `near_m` 0 / 0.4) `route`, `nearest` and `costs` give identical results.
- `test_the_quick_planner_is_about_twice_as_quick`: on the same maps and the same machine, the two taking turns,
  at least **1.5×** quicker than the reference (designed as 2×; owner 2026-11-08, §27.5).
- `test_route_is_quick` (20 ms) stays as it is.

### 27.5 As built (2026-11-08, branch `plan-z12-route`)
- `_Grid`: `w = g + 2`, `padded` (the factors with a closed border, a flat list), `steps` (offset, length × cell size, in `STEPS`' order), `pad` / `unpad`, `search_from` (replaces `factors_from`), `octile_from(t, k2)` - A*'s h for every padded cell at once, with numpy (the same products and sums as one by one, so the same floats). The `nbrs` of §27.3 became `steps` (the loops never need di, dj).
- `route`: without a reach, h comes from `octile_from` and arriving is `cur == ti`; with a reach (`near_m > 0`), each cell's h is worked out with `math.hypot` the first time it is pushed and kept, and "within reach" is exactly "h is 0" (`max(0, d - reach) == 0` iff `d <= reach`).
- `nearest` and `costs` share one `_dijkstra(grid, s, accept)`.
- Tried and undone: the step cost (length × factor) worked out once per grid - no gain (2.13x vs 2.15x), more code.
- **Measured** (M1, load 26-69, the two planners in turns, the best of 5): the whole test workload 0.70 s vs 1.51 s, **2.1-2.2x**; by kind: routes without a reach ~2.9x, with a reach ~2.6x, `costs` ~2.6x (one sequential run); `test_route_is_quick`'s slowest route **5.5-9.6 ms** (today's planner 16-22 ms on the same load; the bound 20 ms).
- **The whole suite (load ~120):** 924 passed, 1 failed - `test_explore_picks_quickly_by_searching_outward` (5 ms for explore's first pick, the grid built in it); it passes alone (3 of 3 after one fail at load 126). The first pick measured 1.8-2.6 ms median with the quick planner vs 2.3-3.6 ms with today's; the worst picks 5-11 ms for both at that load - the machine, not the planner (as §220's route test).
- **Opus final review (2026-11-08):** exactness confirmed point by point (tie order, floats, the reach arrival, the start and goal cells, the copies) and the comparison test reaches every path; fixed: the comment written twice, `_dijkstra` returns `(costs, found)`, the reference copies today's `_Grid` (the planners share nothing), §27.3 / §27.4 as built.
- **Owner (2026-11-08):** the speed test (`test_the_quick_planner_is_about_twice_as_quick`) checks **at least 1.5x**: 2.0, then 1.8 would fail by chance on a busy machine (the final review measured 2.02x); 1.5 still catches a slip back to today's 1.0x. Identical routes, nearest cells and costs on 30 random maps (`test_the_quick_planner_gives_todays_routes`).

## 28. The people games: where the person is, and the game words (Spec 10; design-notes §223-§224, bridge LLD R34, Tank Logo LLD §27 — approved 2026-11-09)

### 28.1 What changes
- **`PersonWatch`** (domain, pure): per used picture, where the person is relative to the tank - from the detector's
  `person` boxes, which reach here and only here. The tracker, the thing memory, the room map and `Names` keep
  refusing people exactly as today (§21.4; Spec 10 S5).
- **A person stream to the bridge** while the bridge's game mode is on (`game on/off`, bridge LLD R34.3): every used
  picture, at least every 200 ms - also while no word runs (`WAIT`, questions), so the bridge's keep-out always has a
  fresh estimate.
- **Three game skills** behind the Z7 `Skill` interface, started by `skill_start` with the lease as FIND:
  `FaceSkill` (`face`), `EscapeSkill` (`escape` + cm), `FollowSkill` (`follow` + s). They drive like the other skills
  (`skill_drive`, the cost map, the body rule, `Limits` with **`v_cap_cms` 25 for a game** and the existing
  `dv_cms_per_s` 10 ramp - the gentle start, bridge LLD R34.2).
- **Questions for the game's person:** `SEE? "baby` / `HOWFAR "baby` answer from `PersonWatch` (HOWFAR in cm from the
  front edge, the pessimistic distance), only inside a game run (`skill_ask` gains `"game":true`).
- **The seeing-test pass** gates `"people":true` in the hello (§28.6).

### 28.2 `PersonWatch`
- **Input per used picture:** the `person` detections (YOLO-World / YOLO26n, the engine's thresholds), the camera of
  the picture (with the depth floor's tilt fix), the sonar reading and the pose.
- **The point:** each person box's bottom centre through `CameraModel.pixel_to_floor` (the hands / knees on the
  floor), in the tank frame from the front edge's middle (`person_range` of Plan P0, moved from
  `domain/person_test.py` into `domain/person.py` and shared); a box cut by the picture's bottom (within 4 px) is
  "close, below the picture"; the nearest ranged person is the one.
- **Near and ahead, the sonar:** within ±12° of ahead (the beam) a sonar echo nearer than the camera's distance wins
  (a crawler under 50 cm fills the picture; the camera misses, the sonar does not - P0's bar checks this).
- **Smoothing and coming / going:** the distance through a 0.3 s window; `coming` = +1 when it fell ≥ 5 cm over
  0.5 s, −1 when it grew ≥ 5 cm, else 0.
- **Pessimistic (S2, "unsure = closer"):** `d_reported = d - 2·σ` where σ grows with distance (the P0 measurement
  sets it; ±10 cm inside 1 m, ±20 % beyond until then); when the person is **not seen** and the last estimate was
  inside 50 cm, the distance keeps falling at the last closing speed (never rising), `sure` falls, and after 1 s
  unseen inside 50 cm it reports `d` = 30 (→ the bridge's Caught: stopped is the safe guess).
- **Output** `PersonEst(seen, d_cm, bearing_deg, coming, sure, age_ms)` - the `person` message.
- **A person seen without a distance** (design-notes §239): a box whose bottom is at or above the horizon
  ("sky") is seen: bearing from its bottom centre's ray in the tank frame; distance the last ranged reading when
  at most `SKY_HOLD_US` (1 s) old, else `CUT_M`; a candidate with the cut and ranged ones (the nearest wins),
  `sure` 0.6.
- **A tank restart** (design-notes §238): a picture more than `RESTART_US` (1 s) older than the last one is from a
  new clock: the window, the coming / going list and the last sighting are forgotten (as the pose filter and the
  tracker do).

### 28.3 The game skills
- **`FaceSkill`** (`FACE "baby`): ≤ 1 s. The camera pans to the person's bearing (`cam`); beyond the camera's
  comfortable pan (±35°) the tank turns on the spot (allowed only from 35 cm, R34.2). Ends `done` facing them, or
  `lost` when not seen for 1 s (the program decides: look round, wait).
- **`EscapeSkill`** (`ESCAPE "baby 40`): pick a spot about `cm` farther from the person, inside the play area, on
  the cost map's allowed floor, at the end of a route; **back away facing the person when the floor behind is
  trusted** (§28.4), else **turn to look first** - but never turn its back while the person is inside the escape
  distance (S11: then stay still, `no_way`). Ends `done` facing them, `no_way` when cornered.
- **`FollowSkill`** (`FOLLOW "baby 5`): for up to `s` seconds, a route goal **the follow distance short of the
  person** on the tank's side (default 1 m, never under 50 cm whatever the setting; never a route *to* the person,
  S4); stops when within the follow distance. Ends `done` / `lost`.
- **Results:** today's `Result` plus `CAUGHT` (the lease ended `"caught"` - not an error, the program goes on).

### 28.4 Trusted floor (S7)
Also answers the bridge's `back_ok` question for a game's `BACK` / backward `MOVE` / `ARC` (bridge LLD R34.2, owner: "allow
via the map"): the straight or arc path behind the tank for `cm`, within 300 ms.
`TrustedFloor.ok(path) -> bool`: every 10 cm cell along the backward path was **seen free within the last 5 s from
within 1.5 m** (the room map's "seen" plus a per-cell last-seen-free time), with no low / high mark since and not
behind the tank's turn-in-place sweep. The numbers are first guesses from the map settings, to check on the floor.

### 28.5 Classes
```mermaid
classDiagram
    class PersonWatch {
      +update(dets, cam, sonar_mm, pose, t_us) PersonEst
      +latest() PersonEst
      -window: deque
      -sigma(d_m) float
    }
    class PersonEst {
      +seen: bool
      +d_cm: int
      +bearing_deg: float
      +coming: int
      +sure: float
      +age_ms: int
    }
    class person_range {
      <<function, domain/person.py>>
    }
    class TrustedFloor {
      +ok(room, path, now_us) bool
    }
    class FaceSkill
    class EscapeSkill
    class FollowSkill
    class Skill {
      <<Protocol>>
      +tick(now_s, inp) SkillOut
      +cancel() SkillOut
    }
    class PersonStream {
      +on_game(on: bool)
      +send(est: PersonEst)
    }
    class SeeingPass {
      +passed() bool
    }
    PersonWatch ..> person_range
    PersonWatch --> PersonEst
    FaceSkill ..|> Skill
    EscapeSkill ..|> Skill
    FollowSkill ..|> Skill
    EscapeSkill ..> TrustedFloor
    EscapeSkill ..> PersonEst
    FollowSkill ..> PersonEst
    FaceSkill ..> PersonEst
    PersonStream ..> PersonEst
```
`SkillInput` gains `person: PersonEst | None` (from the `World` snapshot); `World` owns the `PersonWatch` and feeds it
from `Perception` - the person boxes are taken **before** `person_guard.clear` drops anything (the guard only drops
other boxes inside a person; the person box goes on to `PersonWatch` and, as today, the tracker refuses it).

### 28.6 The seeing-test pass (the owner's lock)
`cq-person-test score` on a full pass writes `config/person-seeing.yaml` (numbers only: date, detector, the bar, the
marks passed - no pictures). `SeeingPass.passed()` is true when that file exists and its detector is the one in use;
the hello carries `"people": SeeingPass.passed()`. A changed detector or camera (a new calibration) clears it - the
test runs again.

### 28.7 One ESCAPE
```mermaid
sequenceDiagram
    participant W as World / PersonWatch
    participant S as EscapeSkill
    participant R as RoutePlanner
    participant B as Bridge
    B->>S: skill_start escape 40 (lease)
    S->>W: person 70 cm, coming
    S->>R: spots ~40 cm farther, allowed, inside the area
    R-->>S: a route backwards
    S->>W: TrustedFloor.ok(route)?
    alt trusted
        loop each tick
            S-->>B: skill_drive v<0, facing the person
        end
    else not trusted, person beyond the escape distance
        S-->>B: turn to look, then the route
    else not trusted, person inside
        S-->>B: v 0 (stay, facing them) -> no_way
    end
    S-->>B: skill_done (facing them)
```

### 28.8 Tests (to write first)
`PersonWatch`: a box 1 m ahead → ~100 cm minus 2σ; the sonar wins ahead and near; coming / going; unseen inside 50 cm
falls to 30 within 1 s; never rises while unseen. `EscapeSkill`: trusted floor behind → backs facing the person; not
trusted and the person far → turns first; not trusted and near → stays, `no_way`; never a route ending nearer the
person. `FollowSkill`: never a goal inside 50 cm; stops at the follow distance. `FaceSkill`: pans within ±35°, turns
beyond. The person stream: every used picture, ≥ 5 Hz, only while game on. The hello's `people` follows the pass
file. Replays (`--replay`) re-run the game skills' decisions as the others.

### 28.9 As built (Plan G2, 2026-11-10, branch `plan-g2-person-watch`)
- **Where the boxes go.** `World.on_picture` hands each *used* picture's `person` boxes (the guard `clear()` keeps
  every person box, so Perception is unchanged) with that picture's camera, the sonar and the readout's middle time
  to `World.person: PersonWatch` (`domain/person.py`); a skipped picture (moving camera, spinning faster than
  `GATE_DPS`) does not touch it. `SkillInput.person` is `PersonWatch.latest` at the pose's time.
- **The room map's free-floor time.** `RoomMap.free_us` (per cell, bridge µs; 0 = never): set for floor seen within
  1.5 m of where the tank stood (`update_picture(..., from_xy)`, `FREE_FROM_M`) and for the shrunk body footprint;
  any low / high hit resets it to 0. `MapSnapshot.free_us` is its copy. A loaded home never brings free floor back.
- **`TrustedFloor.ok(room | snapshot, pose, back_m, now_us, max_age_s=5, lim)`** (`domain/drive/trusted.py`): the
  strip behind the rear edge, `back_m` long and the body's width, sampled every 2 cm; every cell freed within 5 s
  and not blocked; off the map: no. Straight only (`back_ok` carries `cm`; an arc is checked as its straight strip).
- **The game skills** (`domain/drive/game_skills.py`): a shared `Sight` keeps the person as a floor point made from
  each new estimate, and counts unseen time only while the tank is not spinning (no picture is used then) - a turn
  ends by the odometry toward where they were. `FaceSkill`: within ±35° pans (`cam`, pan = −bearing); beyond, and
  from 35 cm, turns on the spot to within 10°; nearer than 35 cm only pans (clamped ±35°); `lost` after 1 s unseen.
  `EscapeSkill(lim, back_m)`: the person must be seen within ±41°, else `no_way` (never backs toward the unknown);
  trusted floor → straight back at v_min until the odometry moved `back_m`; not trusted and ≥ 70 cm → turn round,
  `RoamSkill("point")` to a spot `back_m` + 15 cm ahead (setxy's tolerance never makes it short), turn back to face;
  else `no_way`. `FollowSkill(lim, s, stop_m)`: `stop_m` ≥ 0.50; the goal the follow distance + the front short
  of the person on the line to the tank (re-planned when it moves 15 cm), `RoamSkill("point")` to it; halts at once
  inside the follow distance and keeps the camera on them (±60°); `done` at `s`, `lost` after 1 s unseen. All at
  `v_cap_cms` 25 (`game_limits`). `Result.CAUGHT` (no wire reason: the bridge ended the lease).
- **The skill server** (`app/game_serve.py`, wired in `app/serve.py`): the hello's `people` = `SeeingPass.passed()`
  at each connect; `{"t":"game","on"}` turns the person stream on / off, and every new link starts it off (Review
  Focus 3); the stream sends the newest estimate every 100 ms (`age_ms` from the newest picture, so a frozen camera's
  grows; nobody seen yet → `seen:false, d_cm:-1`). `skill_ask back_ok cm` → `TrustedFloor` on the live map. The
  person words `baby` / `person` / `kid` start only `face` / `escape` (`cm`) / `follow` (`s`, `stop_cm`), and
  answer `SEE?` (seen within 0.5 s) / `HOWFAR` (the pessimistic front-edge cm, −1 unseen) only with `"game":true`;
  `find "baby` stays `unknown_thing`. `skill_end why:caught` ends the word quietly as `CAUGHT`.
- **The pass** (`app/seeing_pass.py`): `config/person-seeing.yaml` names the YOLO-World weights' file name and the
  calibration's date; `cq-person-test score` writes it when the engine's detector passed every mark of the full set,
  each recorded whole, and removes it on anything less. A taught word (the same weights) keeps it.
- **Final review fixes (2026-11-10):** the game's person is `nearest_person` - a box cut by the picture's bottom
  first (close by definition), then the nearest ranged one, a box above the horizon never hiding either (P0's
  grading keeps `pick_person`); the 0.3 s window reports its **nearest**, not its median (a far parent could hide a
  flickering near baby); `TrustedFloor` refuses free times ahead of now (from before a bridge restart) and checks
  5 cm more for the roll after the stop; `back_ok` for an `ARC` is always no until arcs are checked, and a malformed
  one is answered no at once; ESCAPE starts only on an estimate under 300 ms old; a failing stream says so and goes on.
- **Owner decisions (2026-11-10, "yes", design-notes §229):** (1) **pictures taken while turning count for the
  person** - `World` feeds `PersonWatch` from a picture skipped only for "turning" with `camera_turning` (the gyro's
  heading, as FIND's sightings, §25 A1); blur is why the map skips them, a person is big enough to see through it,
  so a turn keeps the estimate fresh under the bridge's 300 ms deadman. (2) **ESCAPE turns ~90°, not 180°:** not
  trusted behind and the person ≥ 70 cm → turn 90° to a side with a route on the cost map (left first), the camera
  on the person all the while (up to the servo's ±90°: driving sideways they drift behind the side), and **the
  sonar - now pointing along the leg - decides**: an echo nearer than the leg + 10 cm, turn to the other side
  (through facing them, never the back); clear, drive `back_m` + 15 cm sideways, then turn back to face them. As
  built: beside the tank is never in the camera's view while it watches the person (and the near 30 cm is the
  camera's blind zone), so a look could not choose the side - the sonar does. A sidestep takes the tank out of a
  crawler's path but gains little distance (~10 cm for a 45 cm leg at 90 cm). Both sides shut, or the leg failing
  or taking over 10 s: turn back to face them, then `no_way` - never left side-on. The person is never behind the camera, so the bridge's "hold, then
  look" stays as written (no R34 exemption) and its side is not its back (S11).
- **Before the owner's decisions (kept for the record):** pictures taken spinning are not used, so during a
  turn the person's `age_ms` grows - over 300 ms the bridge's deadman holds the turn, over 1 s it holds the game.
  FACE's long turns and ESCAPE's turn round meet this; ESCAPE's away leg, with the person behind the camera, meets
  the bridge's "hold, then look" rule. The trusted floor behind needs a recent look back.

### 28.10 As built (Plan G3, 2026-11-10)
- The AI feed's `status` gains `"people"` (the seeing pass) always and `"person": {seen, d_cm, coming}` only while
  the bridge's game mode is on - the same pessimistic number the bridge gets (`ServeApp._game_person`); serve sets
  both on the publisher at each connect.

### 28.11 The walk test scores the camera where the game relies on it (design-notes §235, owner 2026-11-11)
- `score_walk`: seen in 8 of 10 in every band as before; the distance is scored only in bands centred at
  `WALK_DIST_FROM_M` (1.0 m) and beyond, and one-sided: `-WALK_NEAR_M (0.25) <= camera - sonar <= tol`, tol 10 cm up
  to 1 m and 20 % beyond (as before). Nearer within 25 cm is the hands ahead of the body the sonar sees; farther
  fails. The 0.3 / 0.5 m bands are seeing only: up close the bridge takes the sonar minus 20 cm (bridge LLD R34.11).
- Tests: a camera 20 cm nearer than the sonar at 1 m passes, 30 cm nearer fails, 15 cm farther fails; the 0.5 m band
  scores seen only.

### 28.12 FACE and the picture's side edge; game words keep the camera (design-notes §236, owner 2026-11-11)
- `PersonRange.edge` (`-1` the box touches the picture's right edge, `+1` the left, `0` neither; `EDGE_PX` 4) from
  `person_range`; `PersonEst.edge` carries the picked person's (not on the wire). `Sight.edge` is the newest
  sighting's.
- `FaceSkill`: a sighting at the side edge is never `done`: from `TURN_FROM_M` it turns the tank toward the person
  (`_spin_to` the sighting's heading) and, the turn done, waits for a sighting newer than the turn's end to decide
  again; at most `FACE_LOOKS` (3) turns, then `done` as it is. Nearer than `TURN_FROM_M`: the camera pans, `done`
  as before (the bridge's 35 cm turn rule).
- `ServeApp._drive_word`: a game word (`GAME_SKILLS`) starts with the camera's current pan
  (`-World.map_run.camera_pan_left_deg()`, 0 before any telemetry) at the driving tilt; other words pan 0.

```mermaid
stateDiagram-v2
  [*] --> Look
  Look --> Done: seen, not at the edge, within 35 deg (camera pans)
  Look --> Done: nearer than 35 cm (camera pans)
  Look --> Turn: beyond 35 deg, or at the side edge (from 35 cm)
  Turn --> Wait: within 10 deg by odometry
  Wait --> Look: a sighting newer than the turn
  Wait --> Lost: unseen 1 s
  Turn --> Done: FACE_LOOKS turns made
  Look --> Lost: unseen 1 s
```
- Tests: an edge sighting at 31 deg turns (not done); a centred one at 31 deg pans and ends done; after the turn a
  stale sighting does not end it, a new centred one does; three edge turns end done; an edge sighting at 30 cm pans
  and ends done; a game word's first camera keeps the pan, `find`'s is 0.

### 28.13 The person sent at once; FACE's look (design-notes §237, owner 2026-11-11)
- `PersonStream.run`: every `PERSON_POLL_S` (0.02 s) - send when `world.person.last_us` differs from the last sent
  one's, or `PERSON_EVERY_S` (0.1 s) passed since the last send; the game off or no bridge clock: nothing.
- `FaceSkill`: `at` known, no sighting yet, `inp.person` unseen with `|bearing| > FACE_LOOK_FROM_DEG` (30): once,
  the camera to `clamp(-bearing, ±FACE_LOOK_PAN_DEG)` (60) and `lost` only after `FACE_LOOK_S` (1.5 s) with no
  sighting; a sighting goes on as §28.12. No remembered bearing: `lost` after `LOST_S` as before.
- Tests: a new estimate is sent within 30 ms; nothing new - one message per 100 ms; FACE with the person at 70 deg
  out of view and a remembered bearing pans, sees, turns, ends done; a remembered bearing with nobody there ends
  lost by ~1.5 s with the tank still.

### 28.14 ESCAPE turns in steps (design-notes §241, owner 2026-11-12)
A 90 deg spin at `spin_dps` 65 deg/s takes ~1.4 s with the ramp; the pictures taken spinning faster than
`GATE_DPS` are dropped, so the person goes unseen longer than the bridge's 1 s and the bridge stops the turn
(R34 keep-out, "kept away"). ESCAPE now turns (`turn_away` and `turn_back`) in steps:

- A step aims at most `TURN_STEP_DEG` = 30 deg toward the target heading (`_spin_to` ends it within
  `FACE_DONE_DEG`).
- After the step the tank stands still (the camera on the person, as before) until `Sight.t_us` is newer than the
  newest picture time at the step's end (`snap.t_us`, else the last sighting): a picture taken standing still.
- No such sighting within `STEP_LOOK_S` = 1.5 s: `lost` "the person is not in view".
- Before every step (the first too): unseen (`Sight.unseen_s`) longer than `STEP_FRESH_S` = 0.5 s, the tank
  first stands still and looks the same way (design-notes §241, second floor run: the turn back began on a
  1.5 s old sighting and the bridge cut it).
- The target within `FACE_DONE_DEG` after a look: the turn is over (the leg starts, or the word ends).
- Nothing else changes: the sides, the sonar check, the leg, `AWAY_MAX_S`, the bridge's rules.

```mermaid
stateDiagram-v2
    [*] --> look: unseen > STEP_FRESH_S
    [*] --> step: turn_away / turn_back, seen within STEP_FRESH_S
    step --> look: within FACE_DONE_DEG of the step's heading (stop)
    look --> step: a newer sighting, target still > FACE_DONE_DEG away
    look --> over: a newer sighting, target within FACE_DONE_DEG
    look --> lost: no sighting in STEP_LOOK_S
    over --> [*]: leg (away) or end (back)
    lost --> [*]
```

```mermaid
classDiagram
    class EscapeSkill {
      -_step_th: float|None
      -_look_us: int|None
      -_look_s: float
      -_step_to(now_s, at, th, inp) SkillOut|None
    }
    _Base <|-- EscapeSkill
```

Test (first): `test_escape_turns_in_steps_and_sees_the_person_between_them` - a sim where a spin above
`GATE_DPS` sees nobody; every turning command comes less than 1 s after a sighting, and the sidestep ends done;
`test_escape_step_without_a_sighting_is_lost` - hidden after the first step: `lost`, still;
`test_escape_turns_back_only_from_a_fresh_sighting` - nobody seen while driving the leg: the turn back waits for a
sighting, never turns more than 1 s after one.

### 28.15 FACE looks straight ahead when nobody is in view (design-notes §242, owner 2026-11-12)
`FaceSkill._unseen` gains a second look. Nobody in view (`Sight.xy` None):
- last seen aside (beyond `FACE_LOOK_FROM_DEG`): the camera that way, as §28.13;
- else: the camera to pan 0 (straight ahead, the drive tilt), once;
- either look waits `FACE_LOOK_S` 1.5 s for a sighting, then `lost`. The tank never turns on no sighting.

```mermaid
stateDiagram-v2
    [*] --> look_aside: nobody in view, last seen beyond 30 deg
    [*] --> look_ahead: nobody in view, no aside sighting
    look_aside --> face: a sighting
    look_ahead --> face: a sighting
    look_aside --> lost: 1.5 s
    look_ahead --> lost: 1.5 s
```

Test (first): `test_face_with_the_camera_aside_looks_straight_ahead_and_finds_them` - the camera at pan 50, the
person 1 m straight ahead (out of view), nothing known: the camera goes to 0, FACE ends `done` without moving.

### 28.16 FOLLOW's default distance 50 cm (design-notes §244, owner 2026-11-12)
`game_serve.FOLLOW_STOP_CM` = 50 (was 100): `FOLLOW "baby s` with no distance stops 50 cm short of the person by
the pessimistic reading (~80-90 cm by the camera). `FollowSkill` still clamps any distance to `FOLLOW_MIN_M` 0.50
(S4). Test (first): `test_follow_by_default_stops_at_50_cm` - `game_skill("follow", ...)` with no distance has
`stop_m` 0.50.

### 28.17 One margin rule, and the sonar only when it agrees (design-notes §246, owner 2026-11-13)

- `sigma_m`: 10 cm up to 1 m, 10 % beyond (`SIGMA_FAR` 0.10, was 0.20): the pessimistic distance never jumps nearer
  as the person moves away. Caught / release / FOLLOW's minimum (all under 1 m) are unchanged.
- `PersonWatch.update`: the sonar echo ahead replaces the camera's distance only when it is at most `SONAR_AGREE_M`
  (0.50 m) nearer than it; a farther-off disagreement is furniture between, not the person (the bridge does the same,
  bridge LLD R34.13).

### 28.18 FOLLOW drives without standing between routes (design-notes §247, owner 2026-11-13)

`RoamSkill` gains `stand_s` (default `START_STAND_S` 1.0 s, unchanged for WANDER / EXPLORE / FIND / SETXY); `FollowSkill`
makes its point routes with `stand_s=0.0`, so a replan (`REPLAN_M` 0.15 m) swaps the route without a stop.

### 28.19 A tight game: the numbers once, no countdown, FACE sweeps and steps (design-notes §248, owner 2026-11-13)

- **Numbers** (pessimistic distance): `FOLLOW_MIN_M` 0.30, `FOLLOW_STOP_CM` 30, `ESCAPE_NEAR_M` 0.50, `TURN_FROM_M`
  0.15 (the bridge's turn level, R34.14).
- **`PersonWatch.latest`:** an unseen estimate carries the last seen distance; the countdown to caught
  (`CLOSE_M`, `CAUGHT_M`, `COUNTDOWN_US`) is removed - only sightings and touches catch (bridge R34.14).
- **`FaceSkill` with nobody in view:** a camera sweep - the side last seen first, then ahead, then the other side,
  `SWEEP_DWELL_S` 0.6 s each (1.8 s, inside the bridge's 3 s `kSweepMs`); not found: when last seen at
  `BLIND_TURN_M` 0.30 or more, turns in `TURN_STEP_DEG` 30° steps toward the side last seen, a `FACE_STEP_LOOK_S` look
  after each, at most a full circle, then lost; else lost (the tracks never turn). A sighting at any point takes
  over (turn to them / done). The steps are `FaceSkill._step` (`FACE_STEP_LOOK_S` 1.0 s still after each).

```mermaid
stateDiagram-v2
  [*] --> Sweep: nobody in view
  Sweep --> Face: seen
  Sweep --> Step: swept 1.8 s, last seen at 30 cm or more
  Sweep --> Lost: swept, last seen nearer
  Step --> Face: seen
  Step --> Step: 30 degrees, look 1.5 s
  Step --> Lost: a full circle
  Face --> Done: facing them
```

```mermaid
classDiagram
  class FaceSkill {
    +tick(now_s, inp) SkillOut
    -_unseen(now_s, inp) SkillOut
    -_sweep_pans(p) list
    -_look(pan) SkillOut
    -_step(now_s, at) SkillOut
    -_sweep_i : int
    -_steps : int
  }
  class _Base {
    #_spin_to(at, th) SkillOut
  }
  _Base <|-- FaceSkill
```


### 28.20 The person in pictures taken while the camera moves (design-notes §249, owner 2026-11-14)

FACE's camera sweep skipped every picture while the servo moved (the map's blur rule), so the person estimate aged
past the bridge's 300 ms and the game was held (7066). Now a picture skipped for "camera moving" still feeds
`PersonWatch` - never the map, the tracker or find's maybes.

- `FrameGate.camera_moving(cap_us) -> tuple[CameraModel, CameraModel] | None`: for a picture skipped only for
  "camera moving", the camera at the pan where the move started (`CameraAngles.still_pan_before`) and at the pan
  reported now, both with the reported tilt and the pose at the capture; None for any other reason or when the
  start is unknown. `ObjectPipeline._glimpse` uses it too (one place for the two ends).
- `moving_range(cams, box) -> PersonRange`: the box through both cameras, pessimistic - the nearer distance (a
  None one does not hide the other), the bearing nearest 0 (0 when they straddle it), "cut" when either is cut.
- `PersonWatch.update(boxes, cam, ...)` takes `cam: CameraModel | tuple[CameraModel, CameraModel] | None`; a pair
  reads each box with `moving_range`. The rest (the 0.3 s nearest window, the sonar, minus 2 sigma) is unchanged.
- `World.on_picture`: skipped for "camera moving" with a pair from the gate → `person.update(..., pair, ...)`, the
  person's time advances; the map still skips the picture.

```mermaid
classDiagram
    class FrameGate {
        +camera_for(cap_us) CameraModel|str
        +camera_turning(cap_us) CameraModel|None
        +camera_moving(cap_us) tuple~CameraModel,CameraModel~|None
    }
    class PersonWatch {
        +update(boxes, cam: CameraModel|pair|None, sonar_m, t_us) PersonEst|None
    }
    class person_module {
        +person_range(cam, box) PersonRange
        +moving_range(cams, box) PersonRange
    }
    World --> FrameGate : skipped picture
    World --> PersonWatch : boxes + camera(s)
    PersonWatch --> person_module
```

```mermaid
sequenceDiagram
    participant P as Perception
    participant W as World
    participant G as FrameGate
    participant PW as PersonWatch
    participant B as Bridge
    P->>W: on_picture(f, dets)
    W->>G: camera_for(cap) = "camera moving"
    W->>G: camera_moving(cap)
    G-->>W: (cam at move start, cam at reported pan)
    W->>PW: update(person boxes, pair, sonar, t)
    PW-->>W: estimate (nearer distance, bearing nearest ahead), t = this picture
    W->>B: person {age_ms small}
```


### 28.21 FOLLOW up close: the camera turns, the tank holds (design-notes §250, owner 2026-11-14)

- `Planner(lim, weights=None, spin_from_deg=SPIN_FROM_DEG)`: beyond `spin_from_deg` off, a turn on the spot first.
  The default planner also turns on the spot for a target inside the tightest circle (`inside_turn`); a curving
  planner (`spin_from_deg` above the default) does not - a route's aim point 0.5 m ahead is "inside" from ~27°
  off (found in the simulator: that rule, not the 35°, made the floor run's spins), and FOLLOW holds itself when
  its spot is inside. `RoamSkill`'s slow planner takes the same `spin_from_deg`.
- `FOLLOW_SPIN_FROM_DEG = 90`: FOLLOW's routes curve up to 90° off.
- `FollowSkill.tick`, after the near check: the spot inside the tightest circle and the person within
  `FOLLOW_PAN_DEG` (60°) → state "watch": hold, the camera on them, the route dropped; else the route as before.

```mermaid
stateDiagram-v2
    [*] --> follow
    follow --> near: within stop_m
    follow --> watch: spot inside the tightest circle, person within 60 deg
    watch --> follow: spot outside the circle (they moved away)
    watch --> follow: person beyond 60 deg (the route turns on the spot)
    near --> follow: beyond stop_m
    follow --> [*]: seconds up (done) / unseen 1 s (lost)
```

```mermaid
classDiagram
    class FollowSkill {
        +seconds: float
        +stop_m: float
        -_planner: Planner
        +tick(now_s, inp) SkillOut
        -_goal_for(at) XY
    }
    class Planner {
        +spin_from_deg: float
        +inside_turn(at, target) bool
        +choose(at, now, target, ...) Command
    }
    FollowSkill --> Planner : FOLLOW_SPIN_FROM_DEG
    FollowSkill --> RoamSkill : route to the spot
    RoamSkill --> Planner
```


### 28.22 FACE lasts at least half a second (design-notes §251, owner 2026-11-14)

`FACE_MIN_S = 0.5`: `FaceSkill` ends done only from 0.5 s after its first tick; facing them before that, it holds
with the camera on them (state "watch"). Lost (unseen 1 s) and the turns are unchanged. A program looping on `FACE`
then runs ~2 rounds a second, under the bridge's 60 messages a second per client (bridge LLD R2.6).

```mermaid
stateDiagram-v2
    [*] --> look
    look --> turn: beyond the pan / at the side edge
    turn --> look: within 10 deg
    look --> watch: facing, under 0.5 s since the start
    watch --> [*]: 0.5 s (done)
    look --> [*]: facing, 0.5 s or more (done)
    look --> sweep: not in view
    sweep --> [*]: not found (lost)
```

```mermaid
classDiagram
    class FaceSkill {
        -_t0: float|None
        +tick(now_s, inp) SkillOut
    }
    _Base <|-- FaceSkill
```

### 28.23 FOLLOW's routes keep their speed to the spot (design-notes §252, owner 2026-11-15)

`RoamSkill(..., slow_at_point: bool = True)`: in mode "point" the last `POINT_SLOW_M` (0.5 m) is driven by the slow
planner so SETXY stops where it was sent. `FollowSkill` builds its routes with `slow_at_point=False`: it stops by its
distance to the person, not on the spot, and at the slow speed (18 cm/s) the tank cannot curve - a spot ~0.45 m off
and 25-40° aside drifted inside the tightest circle and FOLLOW held there ("watch", §28.21) with the person 1.5 m
away. The slow planner for untrusted seeing (`angle_trusted` / `depth_ok` false) is unchanged.

```mermaid
flowchart TD
    A[RoamSkill drive tick] --> B{seeing trusted?}
    B -- no --> S[slow planner]
    B -- yes --> C{point mode and slow_at_point and within 0.5 m?}
    C -- yes --> S
    C -- no --> N[the given planner: FOLLOW curves up to 90 deg]
```

```mermaid
classDiagram
    class RoamSkill {
        +point: XY|None
        +slow_at_point: bool
        +stand_s: float
        +tick(now_s, inp) SkillOut
    }
    class FollowSkill {
        -_route: RoamSkill|None
        -_planner: Planner
    }
    FollowSkill --> RoamSkill : point route, stand_s 0, slow_at_point False
```

### 28.24 ESCAPE runs: back off, turn and run, search back (design-notes §254, owner 2026-11-20)

ESCAPE was too slow and too careful: a good sidestep took 3.9 s for ~55 cm (30° steps with a look after each, the whole
leg inside the slow last 0.5 m, a 1 s stand), and inside 50 cm it never moved (S7 / S11). The owner relaxed both
**for ESCAPE only**: it backs off over floor it does not know (a wall shows as no progress, the stall is the
backstop), and it may turn its back and search. Every other word keeps S7 (Logo `BACK` in a game still asks
`back_ok`).

**`ESCAPE "person cm`** - `cm` (20-100) is now how far it **runs**; the back-off is fixed.

1. **Back off** (`back`): at once, straight back at `v_min` (18 cm/s - backing is only ever straight at `v_min`, the
   ramp's rule, design-notes §165), up to `BACK_OFF_M` 0.30 m along the start heading (~1.7 s), the camera on the
   person. No trusted-floor check. **A wall** (`Progress`): commanding a move for at least `WALL_S` 0.5 s and in the
   last 0.5 s the pose moved less than `WALL_M` 0.02 m **and** turned less than `WALL_DEG` 5° - the back-off ends
   there. A slipping track can fool the odometry; the back-off is short (~1.7 s) so it ends before the bridge's
   pushing-but-not-moving (~2 s) or the Uno's stall (~3 s), which count as grabbed (S10) - the floor check will show.
2. **Run** (`run`): a spot `cm` away from the tank's centre, in the first open direction of: straight away from the
   person, then ±30°, ±60°, ±90° from it (left first) - open = the cost map has a route to it. A `RoamSkill("point",
   stand_s=0, slow_at_point=False)` with `Planner(spin_from_deg=60, blind_spin=True)` drives it: a turn on the spot
   at `spin_dps` (65°/s) while the spot is more than 90° off, then a curve - one smooth turn, no steps. **The camera
   looks ahead** (pan 0, the driving tilt) for the whole run: the owner's "not driving blind" is the camera and the
   cost map seeing where the tank goes; a camera kept on the person would leave the way ahead unseen. It ends when
   the roam is done, after `RUN_MAX_S` **2.8 s of driving forward** (counted from the first forward command - the
   turn does not count; inside the bridge's 3 s, R34.15), or on the wall rule (no move and no turn for 0.5 s - the
   bridge holding the tracks or a blind turn looks the same). No open direction: no run.
3. **Search back** (`search`): a turn on the spot to the heading of the person's last spot, then a `FaceSkill` (its
   sweep and blind steps, §248). Its `done` is ESCAPE's `done` (facing them) - or `no_way` ("no way to run") when
   there was no run; its `lost` ESCAPE's `lost`. **The wall rule watches the search too:** a turn the bridge holds
   (a blind turn needs the sonar ahead clear from 30 cm, R34.14 - the run may end nearer a wall) ends ESCAPE `lost`
   ("could not turn to look") instead of waiting for ever.

**How long** (from `Limits`, not measured): back-off ~1.7 s, a 90° spin ~1.4 s then the curve, 80 cm at up to
25 cm/s ~3.5 s, the search's turn back ~2.8 s - about 9-10 s in all, but the first 30 cm in 1.7 s and no stands.
Measured on the floor in Plan G4 Task 5.

Start as before: the person in view with a fresh picture (else `no_way`, "the person is not in view") - ESCAPE needs
to know where they are to run away. Constants gone: `ESCAPE_NEAR_M`, `TURN_STEP_DEG` / `STEP_LOOK_S` /
`STEP_FRESH_S` for ESCAPE (FACE keeps its own steps), `SONAR_SPARE_M`, `AWAY_MAX_S`; `EscapeSkill` no longer takes a
`TrustedFloor`.

**The person out of view keeps its place** (for the bridge, R34.15): `PersonWatch.update(..., at)` keeps the
sighting's floor point (from the pose at that picture), and `latest(now_us, at)` gives an out-of-view estimate's
`d_m` and `bearing_deg` **from the tank's pose now** to that point (the pose when the picture is handled -
~0.1-0.2 s after it was taken; pictures taken spinning faster than `GATE_DPS` are skipped, so not while spinning) - so after a turn the bridge reads "behind", not
the stale "ahead". Without a pose both stay the sighting's (as today). `seen` stays false; nothing else changes.

```mermaid
classDiagram
  class EscapeSkill {
    +BACK_OFF_M = 0.30
    +WALL_S = 0.5
    +WALL_M = 0.02
    +WALL_DEG = 5
    +RUN_MAX_S = 2.8
    +RUN_TURNS_DEG = (0, 30, -30, 60, -60, 90, -90)
    +run_m : float
    +tick(now_s, inp) SkillOut
    -_back(now_s, at, inp) SkillOut
    -_run_spot(at, inp) XY or None
    -_away_all_the_way(at, way) bool
    -_running(now_s, at, inp) SkillOut
    -_search(now_s, at, inp) SkillOut
  }
  class Progress {
    +WALL_START_S = 1.0
    +note(now_s, at, moving)
    +stuck(now_s) bool
  }
  class RoamSkill
  class FaceSkill
  class PersonWatch {
    +update(boxes, cam, sonar_m, t_us, at)
    +latest(now_us, at) PersonEst
    -_spot : XY
  }
  EscapeSkill --> Progress : the wall rule (back, run)
  EscapeSkill --> RoamSkill : the run
  EscapeSkill --> FaceSkill : the search
  EscapeSkill ..> PersonWatch : via SkillInput.person
```

```mermaid
stateDiagram-v2
  [*] --> back: the person in view, a fresh picture
  [*] --> failed: not in view (no_way)
  back --> run: 30 cm moved, or a wall (no progress 0.5 s)
  run --> search: the spot reached, 2.8 s forward, no progress, or no open way
  search --> done: FACE done (facing them)
  search --> failed: FACE lost, a held turn (lost), no run (no_way)
  back --> caught: the bridge (seen within 10 cm, a touch)
  run --> caught
```

Tests (`test_game_skills.py`): backs off at once at `v_min` with the floor behind unknown; a wall (the pose stops)
ends the back-off after ~0.5 s and the run starts; a spin is progress (no false wall while turning); the run goes
straight away when open, else the next direction (+30° first); the camera looks ahead during the run; no stand
between the back-off and the run; the run ends 2.8 s after its first forward command, not counting the spin; the
search turns to the last spot and ends `done` when the person shows up, `lost` when FACE loses them, `lost` when its
turn is held 0.5 s; no open direction: `no_way` after facing them; near (20 cm) it still backs off. `test_person.py`: an out-of-view estimate after a 180° turn reads `bearing` ~180 and the distance from the new
pose; without a pose it keeps the sighting's.

**As built (Plan G4, 2026-11-20, branch `plan-g4-escape-runs`).** Two things the simulator showed, added while
building:
- **The run's turn may sweep unseen floor.** The route planner's turn-on-the-spot check (`Planner.can_spin`) refused
  a spin whose back corners sweep floor the camera never saw - always the case behind a tank that has been facing the
  person - so the run curved forward, towards them. `Planner(blind_spin=True)` (the run only; known things still
  count) - the owner's "it can turn even if blind". `RoamSkill`'s slow planner copies it.
- **Never towards them (S4):** a run direction is open only when the cost map has a route to its spot **and no point of
  that route is nearer the person's last spot than the tank is now** (less `RUN_TOWARDS_M` 0.05 m) - a route round
  known things behind may lead past the person. None: no run, `no_way` after facing them.

**Final review fixes (2026-11-20):**
- **The search's FACE starts from nobody in view** (I1): it was handed ESCAPE's `Sight`, whose out-of-view time had
  grown through the run (a curve is under `GATE_DPS`, so it counts), and ended `lost` on arrival with no look round.
  Now a new `FaceSkill` knows only the last sighting's time (an older one never counts as new): it sweeps the side the
  out-of-view estimate now places them first, then its blind steps (§248).
- **A slow start is not a wall** (M1): the 0.5 s window counts from the first pose change after the command (the real
  tank starts ~0.3-0.4 s late: the bridge, the Uno, the pose's delay); never moved at all: a wall after `WALL_START_S`
  1.0 s.
- **The run turns on the spot beyond 60°** (M2, `RUN_SPIN_FROM_DEG` 90 → **60**, the keep-out's ahead): a ±90° spot
  right after facing them would have started with a forward curve towards them.
- `PersonWatch.update` with nobody in the picture answers from the pose too (M4).

In the simulator (80 cm, the person 60 cm ahead): back-off 1.7 s, a 163° spin 2.5 s, then the run; the run's forward
time from its first forward command; a wall 10 cm behind ends the back-off ~0.5 s after reaching it.

### 28.25 ESCAPE waits until 80 cm; runs that must move, shorter runs, seen floor first (design-notes §256-§257, owner 2026-11-22)

Floor run 2 (§256): ESCAPE ran with the person 1.9 m away; 8 back-offs walked the tank ~2 m back into the room's edge;
a run with no route at 80 cm gave up; one run's route skill stood still ~11 s in its stuck recovery while the child came
to 50 cm; one turned into a wall on floor never seen. The owner's four changes:

**1. Watch until near** (`watch`, before `back`). The start check is unchanged (in view, fresh picture, else `no_way`).
Then, while the person is farther than `ESCAPE_FROM_M` **0.80 m** (their distance from the tank's front, as the
keep-out measures it), a `FaceSkill` keeps the tank facing them; each time it ends `done` a new one carries on; its
`lost` is ESCAPE's `lost` ("the person is not in view"). The back-off starts on a **seen, fresh** (`FRESH_US`) estimate
within 0.80 m **and in the camera's view ahead** (within `VIEW_DEG`: the back-off is straight back, so a person the
sweep finds aside or behind is faced first - S4, final review I1) - also at the very start. A watch turn the bridge
holds (the wall rule) ends `lost` ("could not turn to look"), as the search does. The wall rule's `Progress` starts fresh at the back-off (the watch's turns are
not a back-off).

**2. Run tries** (`run`). The options, in order:
`[seen floor] x [run_m, 0.50, 0.30 (only those < run_m)] x RUN_TURNS_DEG`, then the same over any floor. An option is
open as before (a route on the cost map, never towards the person, §28.24); it is **over seen floor** when every
point of its route sampled every 5 cm, beyond `SEEN_SKIP_M` **0.20 m** from the tank's centre (its own spot, which it
may have backed onto blind), is on floor the map has seen (`CostMap.seen_at`). Per pick at most 21 options (7 directions x 3
lengths): the first open seen option is taken, else the first open unseen one; once an unseen fallback is found, an
option whose spot itself is unseen is not planned (it cannot be over seen floor) - fewer route plans on a map with
little seen floor (final review I2). An option tried is
not tried again (by length and turn).

A try **counts** once the tank is `RUN_COUNTS_M` **0.10 m** from where the try began; from then on it ends as before
(spot reached, `RUN_MAX_S`, the wall rule, the route skill's end) and the search starts. Before it counts, a try is
**dropped** when:
- it stood still (no move command) `RUN_START_S` **1.0 s** - since its start or its last turn or forward move;
- no forward command `RUN_TURN_MAX_S` **3.5 s** after it began (a route skill that only spins; a 180° spin is ~2.8 s);
- its `RoamSkill` is in its stuck recovery (`state == "recover"`);
- its `RoamSkill` ends (any result) or the wall rule fires.
Dropped: the next open option from the pose now, at most `RUN_TRIES` **3** tries; none: the search, then `no_way` ("no
way to run") when no try counted - also when tries moved the tank, each less than 10 cm (counted per try). `RUN_MAX_S` 2.8 s counts from the ESCAPE's first forward command over all tries
(the bridge's R34.15 3 s counts the same way).

```mermaid
classDiagram
  class EscapeSkill {
    +ESCAPE_FROM_M = 0.80
    +RUN_SHORTER_M = (0.50, 0.30)
    +RUN_GAP_S = 0.30
    +RUN_COUNTS_M = 0.10
    +RUN_START_S = 1.0
    +RUN_TRIES = 3
    +RUN_TURN_MAX_S = 3.5
    +run_m : float
    -_watch : FaceSkill
    -_tried : set of (length, turn)
    -_tries : int
    -_near(inp) bool
    -_watching(now_s, at, inp) SkillOut
    -_run_spot(at, inp) ((length, turn), XY) or None
    -_dropped(now_s) bool
    -_running(now_s, at, inp) SkillOut
  }
  class FaceSkill
  class RoamSkill {
    +state : str
  }
  class CostMap {
    +seen_at(x, y) bool
  }
  EscapeSkill --> FaceSkill : watch, search
  EscapeSkill --> RoamSkill : each try
  EscapeSkill ..> CostMap : routes, seen floor
```

```mermaid
stateDiagram-v2
  [*] --> failed: not in view / no fresh picture (no_way)
  [*] --> back: within 0.8 m
  [*] --> watch: farther than 0.8 m
  watch --> back: a fresh sighting within 0.8 m
  watch --> failed: FACE lost, or a held turn (lost)
  back --> run: 30 cm, or a wall - pick the first open option
  run --> run: try dropped before 10 cm (still 1 s, no forward 3.5 s, recover, end, wall) - next option, max 3
  run --> search: the try counted and ended, or no option left
  search --> done: facing them (no try counted - no_way)
  search --> failed: lost
```

Tests (`test_game_skills.py`): `test_escape_watches_until_near` (1.5 m walking in: no move until the back-off,
which starts at <= 0.80 m); `test_escape_watch_turns_to_face` (1.5 m, 30° and drifting aside: turns only);
`test_escape_watch_lost_is_lost`; `test_escape_watch_turn_held_ends_lost`; `test_escape_near_but_aside_watches_first`
(0.6 m at 95°: no back-off); `test_escape_old_near_sighting_does_not_start_the_back_off`;
`test_escape_tries_a_shorter_run` (known things 85 cm round the back-off spot, behind and both sides: a shorter run);
`test_escape_prefers_seen_floor` (seen floor only towards +60°: that way, though straight away is open over unseen
floor); `test_escape_drops_a_run_that_never_drives` (a route skill that stands still: dropped after ~1 s, the next
try drives); `test_escape_drops_a_run_in_recovery`; `test_escape_drops_a_run_that_only_spins`;
`test_escape_run_max_counts_over_tries`; `test_escape_three_tries_then_no_way`. `test_escape_no_open_way_is_no_way`'s
ring is drawn tighter (0.40 m: a 30 cm run must also have no route) - the owner's shorter runs change what it pins.

**Amendment (owner 2026-11-22, design-notes §258-§259):**
- **No seen-floor preference:** escaping always goes where the tank has not looked. The options are `run_m`, then
  0.50, then 0.30 m, each in `RUN_TURNS_DEG`'s order; the first open one (a route, never towards the person) is taken.
  `SEEN_SKIP_M`, `SEEN_STEP_M` and `_over_seen` are gone; so is `test_escape_prefers_seen_floor`.
- **`RUN_MAX_S` is forward time, summed:** the run's 2.8 s counts the ticks commanding forward (each adds the time
  since the previous tick), over every try of one ESCAPE - not the clock since the first forward move, which left a
  second try no time (floor run 3). The bridge counts the same way (R34.17).
  `test_escape_run_max_counts_over_tries`: a first try's 0.2 s nudge leaves the second try ~2.6 s.

**Amendment (owner 2026-11-22, design-notes §260-§261): ESCAPE turns its back itself; forward only with the person
behind; sideways tries.**
- **`turn` state** (between `back` / a dropped try and `run`): a turn on the spot (`_spin_to`, `spin_dps`) to the
  heading from the tank's centre to the try's spot, until within `FACE_DONE_DEG` 10°; the wall rule (`Progress`)
  watching - a held turn drops the try (counts as a try). Then the `RoamSkill` drives (it starts already facing the
  spot, so it has no turn of its own to refuse - floor run 4 round 5).
- **B:** in `run`, a route-skill command with `v > 0` while `_behind(at)` is false - the person's place less than
  `RUN_BEHIND_DEG` **90°** off the heading, from the centre - is never sent: the try is dropped (counted, the next
  option from the pose now). The route check before the run (never towards) stays.
- **`RUN_TURNS_DEG` = (0, 80, -80, 40, -40)**: straight away, sideways left / right (the person ~100° off once
  turned), the diagonals. With `RUN_TRIES` 3 a blocked straight-away run is followed by both sides.

```mermaid
stateDiagram-v2
  [*] --> watch: farther than 0.8 m
  [*] --> back: within 0.8 m
  watch --> back: within 0.8 m, ahead
  back --> turn: 30 cm or a wall - pick an option
  turn --> run: facing the spot (10 deg)
  turn --> turn: held (wall rule) - next option
  run --> turn: dropped before 10 cm, or forward with the person < 90 deg off (B) - next option
  run --> search: counted and ended, or RUN_MAX_S forward
  turn --> search: no option left / 3 tries
  search --> done
  search --> failed
```

Tests: `test_escape_turns_its_back_itself` (a `turn` state of spins only, then the run starts facing the spot);
`test_escape_never_drives_forward_with_the_person_ahead` (a route skill that turns back towards them and drives: the
try dropped, no forward command with them under 90°); `test_escape_runs_sideways_when_behind_is_blocked`; the B
invariant checked in `test_escape_runs_straight_away_when_open` too.

### 28.26 A quicker game (design-notes §263, owner 2026-11-22)

The owner found the games too slow (ESCAPE ~18 cm/s nearly always, FOLLOW the same) and agreed four changes:
- **`game_limits(lim)`** sets `v_cap_cms` and `v_cruise_cms` to **`GAME_V_CAP_CMS` 30** (was 25) and
  `dv_cms_per_s` to **`GAME_RAMP_CMS2` 25** (was the default 10). The yaml's "only more careful" rule (§17.1) is
  unchanged: the game limits are set in code, after the file.
- **FOLLOW brakes late:** its planner's `slow_from_m` is **`FOLLOW_SLOW_FROM_M` 0.30** (was 0.80).
- **Backing ramps up:** a new `Limits.back_cms` (default `v_min_cms`: every other skill backs as today, §165);
  `curves.ramp` backs straight from standing at `v_min`, then ramps toward `min(-want.v, back_cms)` at
  `dv_cms_per_s`; a stop or a forward want ends it at once (as today). `game_limits` sets `back_cms` to the cap;
  ESCAPE's back-off asks `Command(-GAME_V_CAP_CMS, 0)`.
- **ESCAPE's run keeps its speed:** `Planner(..., unknown_slows=False)` - its `speed_cap` takes the move's highest
  cost less `CostSettings.unknown_cost` (never under 0), so unknown floor alone does not slow it, near things still
  do; `RoamSkill(..., slow_untrusted=False)` - the run does not switch to the slow planner while the camera angle is
  not trusted (the camera looks back at the person). FOLLOW and the other skills keep both rules.

```mermaid
classDiagram
  class Limits {
    +v_cap_cms
    +v_cruise_cms
    +dv_cms_per_s
    +back_cms = v_min_cms
    +slow_from_m
  }
  class Planner {
    +unknown_slows : bool = True
    +speed_cap(cost, at, cmd) float
  }
  class RoamSkill {
    +slow_untrusted : bool = True
  }
  class EscapeSkill
  class FollowSkill
  EscapeSkill --> RoamSkill : run (slow_untrusted False)
  RoamSkill --> Planner : unknown_slows False for ESCAPE
  FollowSkill --> Planner : slow_from_m 0.30
  Planner --> Limits : game_limits (30, 25, back 30)
```

Tests: `test_game_limits_are_quicker` (30 / 30 / 25 / back 30); `test_backing_ramps_to_back_cms` and
`test_backing_stays_at_v_min_by_default` (curves); `test_escape_backs_off_at_the_cap` (the back-off's commands reach
30); `test_speed_cap_ignores_unknown_floor_when_asked` (an all-unknown map: 30 with `unknown_slows=False`, less
without; a near thing still slows both); `test_roam_keeps_its_planner_untrusted_when_asked`;
`test_follow_brakes_only_in_the_last_30_cm`.


### 28.27 ESCAPE waits for a sighting at its start (design-notes §267, owner approved 2026-11-29)

`EscapeSkill` in state `start`, with no fresh sighting in view (`p is None`, not `seen`, no distance, beyond
`VIEW_DEG`, or older than `FRESH_US`), no longer ends at once: it commands `STOP` and stays in `start` until
**`START_WAIT_S` 1.0** (= `LOST_S`, the bridge's `kUnseenMs`) has passed since its first tick, then ends `NO_WAY` with
today's details. A fresh sighting in view within the wait goes on exactly as today (near: back off; farther: watch).
Nothing else in ESCAPE changes; FACE and FOLLOW are untouched.

```mermaid
stateDiagram-v2
  [*] --> start
  start --> start : no fresh sighting in view, waited < START_WAIT_S (STOP)
  start --> failed : no fresh sighting in view for START_WAIT_S (NO_WAY)
  start --> back : fresh sighting within ESCAPE_FROM_M
  start --> watch : fresh sighting farther
```

```mermaid
classDiagram
  class EscapeSkill {
    +state
    -_start_s : float | None
    -_start(now_s, at, inp) SkillOut
  }
  note for EscapeSkill "START_WAIT_S = 1.0 (= LOST_S)"
```

Tests: `test_escape_waits_for_a_flickering_sighting` (unseen for the first 0.3 s, then seen at 0.25 m ahead: no
move while unseen, then the back-off); `test_escape_unseen_never_starts` (unchanged: behind, or nobody - `NO_WAY`,
never moved); `test_escape_never_starts_on_an_old_estimate` (changed, owner: an old estimate - no move, `NO_WAY`
once `START_WAIT_S` has passed, not on the first tick).

### 28.28 The G4 final review's fixes (design-notes §269)

- `EscapeSkill._running`: once the try has counted, the route skill's `recover` state or any backward command ends
  the run to the search; before it counted, the same drops the try (C1, S4: the run never backs).
- `RUN_GAP_S` 0.30 (= the bridge's `kRunGapMs` = `kRateDeadmanMs`, I1); a longer gap (a turn between tries)
  counts one tick, not the cap (the bridge counts none).
- `World` hands `PersonWatch.update` the camera's capture pose (`taken_at(cam)`), not the pose now (I2).
- `CostMap.outline_cost(xy, unknown_counts=True)` and `Footprint.highest_cost(..., unknown_counts=True)`:
  `Planner.speed_cap` with `unknown_slows=False` leaves the unknown term out rather than subtracting it (m1).
- `game_limits` keeps a file's lower `back_cms` (m3).

Tests: `test_escape_run_never_backs_in_its_route_recovery`, `test_the_out_of_view_spot_uses_the_pose_the_picture_was_taken_at`,
`test_a_near_thing_on_seen_floor_slows_the_run_as_much_as_any_move`, `test_game_limits_keep_a_careful_files_backing`;
bridge `test_a_run_counts_slow_forward_messages`.

### 28.29 A lone close sighting does not block FACE's look round (design-notes §273, owner 2026-12-05)

**Why:** one false person box cut by the picture's bottom reads 15 cm (`CUT_M` 35 cm − 2σ); `FaceSkill._unseen` then
never turned to look (`BLIND_TURN_M`), and the bridge would have refused the turn anyway (R34.14 `blindTurnOk`).

**`PersonWatch`** keeps the times of the pictures with a person (`_pics`, a deque) over `PICS_US` 1 s; each sighting's
`PersonEst.pics` is their count including it (at least 1). An out-of-view estimate (`latest`) carries the last
sighting's `pics`. **`PersonEst.wire`** adds `"pics": min(9, pics)` (`PICS_WIRE_MAX`).

**`FaceSkill._unseen`:** after the sweep, the blind steps start when last seen from `BLIND_TURN_M` **or**
`p.pics < CONFIRM_PICS` (2) - the bridge's R34.19 rule, mirrored. Not found after a full circle: `lost`, as before.

**The trace:** `PersonStream` prints `close sighting: d=… reason=… pics=…` for each seen estimate under
`BLIND_TURN_M` (`PersonEst.reason`, not on the wire: `""` measured, `cut`, `sky`).

```mermaid
classDiagram
  class PersonEst {
    +seen bool
    +d_m float
    +bearing_deg float
    +coming int
    +sure float
    +t_us int
    +edge int
    +pics int
    +reason str
    +wire(now_us) dict
  }
  class PersonWatch {
    -_pics deque~int~
    +update(boxes, cam, sonar_m, t_us, at) PersonEst
    +latest(now_us, at) PersonEst
  }
  class FaceSkill {
    -_unseen(now_s, inp) SkillOut
  }
  PersonWatch --> PersonEst : makes (pics over PICS_US)
  FaceSkill ..> PersonEst : blind steps when d >= BLIND_TURN_M or pics < CONFIRM_PICS
```

**Tests:** a sighting's `pics` counts the last 1 s (and drops older ones); the wire carries it capped at 9; an
out-of-view estimate keeps it; FACE turns after the sweep on a lone 15 cm sighting and does not on a 2-picture one.

## 29. The engine words (Spec 11 Part 2; design-notes §271, §274, §275; Tank Logo LLD §29, bridge LLD R35 — approved 2026-12-07)

The words, their kinds and their ends are listed once, in Tank Logo LLD §29.2-§29.3; the wire in bridge LLD R35.2.
This section is the engine's part: one run frame, the run's memory, the questions and the moves.

### 29.1 What changes
- **`RunBook`** (new, `app/run_book.py`): what a search knows across words, for one run - the frame, the area, the
  `LOOKFOR` thing, looked-at floor, edges reached, maybes and glimpses per thing, visited floor. Today this lives
  inside one `RoamSkill` (`SearchGoal._looked`, `_edges_reached`, `Candidates`, `WanderGoal`'s novelty) and is lost
  when the word ends; glimpses and maybes are only gathered while `World.goal` is set; the area is set only inside
  `_drive_word` (`serve.py:543-545`).
- **`WordQuestions`** (new, `app/word_questions.py`): the map questions, without side effects, over a `World`
  snapshot and the `RunBook`.
- **Five moves** as `Skill`s (`domain/drive/moves.py`): `GotoMove` (goto, goto_near, goto_for), `ApproachMove`,
  `SpinMove`, `LookStillMove`, `CheckMove` - each a part of today's `RoamSkill`, taken out, not rewritten.
- `RoamSkill` stays until the Logo library replaces it (Spec 11 §6); it reads and writes the same `RunBook`, so both
  share one memory during the change-over. Then it is deleted (Part 3's plan).

### 29.2 One run frame
- `skill_run {run}` → `RunBook.start(run)`; the first `PoseFilter` pose after it is the origin (requests before that
  pose → `no_frame`). The run frame is x right, y ahead of the origin (Spec 11 §3); the map frame is x ahead, y left,
  so `RunFrame.to_map([x, y]) = origin ⊕ (y, -x)` and `to_run` the inverse; both in `domain/drive/places.py` beside
  `to_map` (one place for frames). Glimpse bearings are given in the run frame (0 = ahead at the origin, right +).
- Requests that carry `run` (bridge LLD R35.2) with a different or unknown run → `skill_failed no_frame` (7052).
- `setxy`'s `to` arrives in the run frame; `skill_call` (`serve.py:90-116`) converts it with `RunFrame` instead of
  `to_map(pose, fwd, left)`.
- **The area** (`skill_area`): `RunBook.area = Area(r_m, centre = the pose now)`; `0` clears it. Every question and
  every move, old words included, builds its cost maps with it (`CostMaps(..., area)`); `_drive_word` no longer sets
  and clears `world.area` itself.
- With `--home`, the home's map frame is unchanged; the run frame sits in it where the run started.

### 29.3 The run's memory: `RunBook`
| Field | From today's | Filled by |
|---|---|---|
| `frame: RunFrame` | - | `skill_run` + the next pose |
| `area: Area \| None` | `world.area` inside `_drive_word` | `skill_area` |
| `look_for: str \| None` | `World.goal` | `skill_look`; an old `find` sets it for its run and puts the old one back after |
| `looked: LookedFloor` | `SearchGoal._looked` | every still picture, whatever word runs (§29.6) |
| `edges_reached: set[cell]` | `SearchGoal._edges_reached` | `GotoMove` ending at an edge |
| `maybes: dict[kind, Candidates]` | `RoamSkill`'s `Candidates` (tries, ruled out) | sightings of `look_for`; `RULEOUT` / `MISSED` |
| `glimpses: dict[kind, GlimpseBook]` | `RoamSkill._new_glimpse` / `_known` | turning pictures, while `look_for` is set |
| `visited: VisitLog` | `WanderGoal`'s novelty | the pose, every second (never by a question) |

- `World.goal` becomes a view of `RunBook.look_for` (one source), so maybes and glimpses are gathered between
  moves too - after `LOOKFOR`, not only inside a word.
- **`RULEOUT spot` / `MISSED spot` take no thing:** they act on every thing's maybes within 30 cm of the spot.
  `RULEOUT` also marks a remembered thing there gone (`ThingMemory.mark_gone`, Z9's rule: the third ruling-out of a
  spot leaves memory as it is); `MISSED` counts a try. **`CheckMove` itself rules nothing out** - it answers; the
  library calls `RULEOUT`, so a try is counted once.
- A new `skill_run` clears it all; the home's remembered things (`ThingMemory`, Z8) are not in it and stay.
- **Saving the home** (`_save_home`): after an old word as today; for the new moves at most every 10 s and at a new
  `skill_run` (not tens of writes per search).

### 29.4 The questions (`WordQuestions`)
Each answer is in the run frame, whole cm, only reachable spots inside the area, "nearest" by route: one
`RoutePlanner.costs` pass from the pose per question, then the candidates sorted by their cost.

| q | From |
|---|---|
| `pos` | `RunFrame.to_run(pose)` |
| `where` | `World.recent_sightings` (0.5 s) of the thing, its spot |
| `inarea?` | the `RunBook` area's circle (TRUE when none) |
| `remember` | `ThingMemory.of_kind` (this run's and the home's), nearest |
| `maybes` | `RunBook.maybes[kind].pending()` + `maybes_of(p.maybes(), kind)` + the edge candidate of a thing seen outside the area (as `RoamSkill._inside`), sorted, ≤ 8 |
| `glimpses` | `RunBook.glimpses[kind]` not looked at again, newest first, ≤ 6, `[[x, y], lo, hi]` |
| `unseen` | the unlooked-floor choice of `SearchGoal`, as a pure `pick(...)` |
| `edges` | `ExploreGoal._frontier` + `_big_parts` (one spot per part), minus `edges_reached`, sorted, ≤ 8 |
| `free?` | the body rule on `CostMaps.base()` |
| `wanderspot` | `WanderGoal._best` with `RunBook.visited`, as a pure `pick(...)` |
| `ruleout` / `missed` | §29.3 → `true` |

- **No question changes the search:** `SearchGoal.destination` and `WanderGoal.destination` keep a sticky
  destination and add cells (`goals.py:88, 248`); they are split into a pure `pick(state) -> spot` and a
  `commit(spot)` that only the moves and `RoamSkill` call.
- A person word → `unknown_thing` (7053), as `Names.resolve` today.
- **Size:** answers are trimmed to 190 B (the bridge reads under 200 B): `SkillLink` encodes, and drops the farthest
  items until it fits (8 spots at ±1000 cm always fit; 6 glimpses at ±1000 cm and ±180° may lose one).
- **Off the loop:** a question runs in a worker thread (`asyncio.to_thread`) over the snapshot, so a planner pass
  never holds up `skill_drive` (the bridge's 300 ms deadman) - a LAUNCHed part may ask while `GOTO` drives.
- **Time:** the plan measures the answer time and the `skill_drive` gaps on a quiet and on a busy laptop against the
  bridge's 1 s (design-notes §274.3).

### 29.5 The moves
| Skill | Taken from | Ends (`ended`) | Camera at the end |
|---|---|---|---|
| `GotoMove(to \| place, near_cm?, for_s?)` | `RoamSkill` "point" mode: `_plan`, `_drive`, `_stuck` / `_recover` | `done`, `outside_area`, `no_route` (today's `Result.NO_WAY`), `time`; with `look_for`: `seen` (a sighting), `glimpse` (a new one, `_new_glimpse`), `nearer` (a maybe much nearer than the target, `_nearer`); an unknown place → `skill_failed no_place` | `goto` / `goto_for`: `LOOK AHEAD`; `goto_near`: on the spot |
| `ApproachMove(thing, cm)` | `_chase` / `ChaseSkill` | `done` (lens at cm, 28-100), `lost` (leaves a maybe in the `RunBook`, Z9 / Z10) | `LOOK AHEAD` |
| `SpinMove(deg)` | the look round's spin, `can_spin` | `done`, `no_room` | `LOOK AHEAD` |
| `LookStillMove(pan, ms)` | the look round's still look | value: the `look_for` thing seen in a still picture | stays at pan |
| `CheckMove(thing, at)` | `_start_check` / `_checking` | value: found (2 close pictures, the lens within 0.50 m - §277.1, ≤ 2 s) - remembered | stays on the spot |

- The sonar's stop is the bridge's (the lease's drive ends `kBlocked`); the engine sees `skill_end` and stops.
- **A person (owner 2026-12-07, option A, design-notes §275.4):** `GotoMove` and `ApproachMove` stop before coming within 30 cm
  of a person seen by `PersonWatch` (fed in every mode, `world.py:245-256`) and end `person`. A false sighting only
  stops the tank, so no seeing test is needed for this. The bridge's keep-out (R34) stays under it in game mode.
- **The camera** belongs to the move (Spec 11 §4.1): along the route for `GotoMove`, on the spot for `goto_near` /
  `CheckMove`; `LOOK AHEAD` is the engine's driving tilt (`DRIVE_TILT_DEG`, -15°), which must equal `words.yaml`'s `AHEAD` preset.
- Old ends unchanged: `stale` → bridge 7064 (`wire_reason`; its comment that says 7052 is corrected),
  `unknown_thing`.
- **Replay:** `word_log` / `call_of` record `skill_run` / `skill_look` / `skill_area`, every question and its answer,
  and the new moves' fields, so `cq-drive --replay` re-runs a Logo search (Spec 11 §6).

```mermaid
classDiagram
  class RunBook {
    +start(run)
    +frame: RunFrame
    +area: Area?
    +look_for: str?
    +looked: LookedFloor
    +edges_reached
    +maybes: dict~kind, Candidates~
    +glimpses: dict~kind, GlimpseBook~
    +visited: VisitLog
    +ruleout(spot) / missed(spot)
  }
  class RunFrame { +to_map(spot) Point +to_run(pose) spot }
  class WordQuestions { +answer(q, arg, snapshot, book) value }
  class SearchGoal { +pick(state) spot +commit(spot) }
  class WanderGoal { +pick(state) spot +commit(spot) }
  class Skill { <<interface>> +tick(SkillInput) Step }
  class GotoMove
  class ApproachMove
  class SpinMove
  class LookStillMove
  class CheckMove
  class RoamSkill { <<until Part 3>> }
  class ServeApp { -_on_run() -_on_look() -_on_area() -_on_ask() -_on_start() }
  ServeApp --> RunBook
  ServeApp ..> WordQuestions
  WordQuestions ..> RunBook
  WordQuestions ..> SearchGoal
  WordQuestions ..> WanderGoal
  Skill <|.. GotoMove
  Skill <|.. ApproachMove
  Skill <|.. SpinMove
  Skill <|.. LookStillMove
  Skill <|.. CheckMove
  Skill <|.. RoamSkill
  GotoMove ..> RunBook
  RoamSkill ..> RunBook
  RunBook --> RunFrame
```

```mermaid
sequenceDiagram
  participant B as bridge
  participant S as ServeApp
  participant K as RunBook
  participant G as GotoMove
  B->>S: skill_run {run:7}
  S->>K: start(7); origin = next pose
  B->>S: skill_area {run:7, r_m:2}
  S->>K: area = 2 m round the pose
  B->>S: skill_look {run:7, thing:"ball"}
  S->>K: look_for = ball (World.goal)
  B->>S: skill_start {goto_near, run:7, to:[120,40], cm:50, look_for:"ball"}
  S->>G: SkillRunner.run (LeaseDriver)
  G-->>B: skill_drive ...
  Note over G: a sighting of the ball
  G-->>S: Result ended=seen
  S-->>B: skill_done {ended:"seen"}
```

### 29.6 Looked-at floor from every still picture
Today `SearchGoal.look` marks floor only inside `find`. The `RunBook` marks it from every still picture while a run
is live (in `World`'s picture step, the same rule as `SearchGoal.look`), with the camera's pan from telemetry
(`World.camera_pan_left_deg`, not a skill's `_look_pan`), so `UNSEEN` and `EDGES` know what any word - a child's
`LOOK`, a `LOOKSTILL`, a `GOTO` - has seen.

### 29.7 Tests (to write first)
- `RunFrame`: origin at a pose turned 90°: `to_map([0, 100])` is 1 m ahead of it; `to_run(to_map(s)) == s`; a
  request before the first pose → `no_frame`.
- `RunBook`: `skill_run` clears looked floor, maybes, glimpses, area; `ThingMemory` stays; `World.goal` follows
  `look_for`; an old `find` puts the old `look_for` back; `RULEOUT` then a `CheckMove` that found nothing counts one
  try; the third `RULEOUT` of a spot leaves memory.
- `WordQuestions` on a fixed map: `unseen` / `edges` nearest by route, not by straight line (a wall between); only
  inside the area set by `skill_area` between moves; `maybes` of a thing other than `look_for`; ≤ 8 spots and the
  frame ≤ 190 B at ±1000 cm, glimpses trimmed to fit; a person word → `unknown_thing`; `free?` false on a low mark;
  asking `unseen` / `wanderspot` twice gives the same spot (no side effects).
- Moves on the replay fixtures (Plans Z6-Z10): `GotoMove` ends `seen` when the ball appears mid-route; `nearer`
  for a much nearer maybe; `no_route` boxed in; `time` for `goto_for`; `person` with a person 40 cm ahead (§275);
  `SpinMove` `no_room` beside a wall; `CheckMove` found on 2 close pictures; `ApproachMove` `lost` leaves a maybe.
- A question during a move: `skill_drive` gaps stay under 300 ms while 10 `edges` questions run.
- The engine's driving tilt equals the `AHEAD` preset in `logo/spec/words.yaml`.
- `RoamSkill` unchanged on its own tests while it reads the `RunBook` (the replay of today's floor runs gives the same
  results); old `setxy` with `skill_run` lands where it did.
- `ServeApp`: an ask with an old `run` → `no_frame`; `skill_look ""` clears; the replay log holds the new messages.

### 29.8 As built (Plan N11, 2026-12-07; tank checks done 2026-12-13, design-notes §276.5 and §283)
- **Files:** `app/run_book.py` (`RunBook`: run, frame, area, LOOKFOR, per-thing maybes / glimpses, `ruled`),
  `domain/drive/places.py` (`RunFrame`), `domain/drive/search_book.py` (`LookedFloor`, `GlimpseBook` with
  `looked_again`, `VisitLog`, `SearchBook`, `glimpse_known`), `app/word_questions.py`, `domain/drive/moves.py`
  (`GotoMove`, `ApproachMove`, `SpinMove`, `LookStillMove`, `CheckMove`, `person_too_close`), `tools/smoke/ask_time.py`.
- **One writer:** during a word only its skill writes the run's memory (from its logged inputs); between words the
  World does (`World.word_running`). A word's decisions log head carries the memory it started from (`book`).
- **Moves:** `GotoMove` wraps `RoamSkill`'s point mode (no start stand; `near_m` lets the way end beside a thing's
  marks); the shared rules are functions (`nearer_candidate`, `glimpse_known`, `GlimpseBook.looked_again`). Every
  end is `Result.DONE` with `SkillOut.ended` / `value`; stale and cancelled stay failures (7064). `SPIN` is done
  within 5°, `blocked` if not round in |deg|/65 + 3 s. `LOOKSTILL` / `CHECK` give up after their time + 3 s of
  unsettled pictures. `CHECK` does not drive: hits count only with the lens within 0.50 m (else FALSE; design-notes §277.1); what it finds is
  remembered by the serve (`ThingMemory.remember`). `APPROACH` is the chase with `stop_range` = cm: in the
  simulator it stops up to ~12 cm short when it curves in (the chase's own stop).
- **The person rule** (§275.4): seen, or out of sight for less than the estimate's `sure` seconds, in the front
  half, within 30 cm + speed × 0.3 s of the front edge → `GOTO` / `APPROACH` end `person`; the decisions log now
  keeps `SkillInput.person`.
- **Serve:** places resolve to their GO THERE spot (`no_place` before any frame); a move's LOOKFOR is its start's
  `look_for`; the home is saved after a move at most every 10 s (`HOME_SAVE_S`); `record/messages.jsonl` keeps
  `skill_run` / `skill_look` / `skill_area` and every question with its answer. One `DRIVE_TILT_DEG` (limits.py)
  for the moves, `RoamSkill` and `person_walk.py`, tested against `words.yaml`'s `AHEAD`.
- The rulings behind these are in the plan's ledger and design-notes §276.
- Final review fixes: `SkillRunner(tick_lock=)` holds a `threading.Lock` while the skill ticks in its thread;
  `wq.copy_book(book, lock)` and RULEOUT / MISSED take it, so a question never copies a dict the skill is
  growing. Questions go to `ServeApp._asks` (a queue and its own task per session), so a slow one never holds up
  a `skill_start`, and one that raises answers `stale`. `RunBook.ask_area(r, pose|None)` keeps an AREA asked
  before any pose for the next one. `messages.jsonl` stays open for the session.

### 29.10 Tank-check changes: SPIN over unseen floor, GOTO's finish (owner 2026-12-13, design-notes §283)
- **`SpinMove`:** the start's check is `planner.can_spin(at, base, left, |deg|, seen=False)`: the body rule against
  the map's things only (`Footprint.turn_ok` without the seen-floor sweep). `no_room` = a known thing in the sweep.
- **`RoamSkill` point finish:** new `done_m` (default `POINT_DONE_M` 0.15 - SETXY unchanged) and `coast_m` (default
  `None`: today's rule, centre within `done_m`). With `coast_m`: in the tank's frame the spot is `along` ahead and
  `beside` to the side; `done` only within `POINT_DONE_M` of the spot, and then when `along <= coast_m and
  |beside| <= done_m`, or `along <= 0` (passed it - a spot far behind the start is never "passed"). `GotoMove` passes `done_m = GOTO_DONE_M` 0.05 and `coast_m = GOTO_COAST_M` 0.03 for
  `goto` / `goto_for`; `goto_near` keeps its lens rule.

```mermaid
classDiagram
  class RoamSkill {
    +point: XY
    +done_m: float = POINT_DONE_M
    +coast_m: float | None = None
    -_at_point(at) bool
  }
  class GotoMove {
    GOTO_DONE_M = 0.05
    GOTO_COAST_M = 0.03
  }
  class SpinMove {
    +tick() can_spin(seen=False)
  }
  GotoMove --> RoamSkill : point mode, done_m, coast_m
  SpinMove --> Planner : can_spin(..., seen=False)
```

- **Tests (first, failing):** `SPIN` turns with nothing seen (was `no_room`); the wall beside still ends `no_room`;
  the finish rule: 10 cm short not done, 2 cm short 2 cm beside done, 2 cm short 8 cm beside not done, passed 8 cm
  beside done, passed 20 cm beside not done; SETXY's 15 cm finish unchanged; a simulated `GOTO` ends within 5 cm.
  `GOTO.NEAR` keeps its old finish.
- **`SpinMove` stops early by its coast (design-notes §283.5):** each tick it keeps `(now_s, turned)`; `rate` =
  turned over the last >= `SPIN_RATE_WINDOW_S` 0.2 s; it sends STOP and ends `done` when `turned + rate *
  SPIN_COAST_S` (0.2 s) `>= |deg|`, or (as before) `turned >= |deg| - SPIN_DONE_DEG`. Test: a heading turning at
  80 °/s ends `done` with STOP by ~74° of a `SPIN 90`, and one that has barely started is not cut short.

### 29.11 Review fixes before the merge (design-notes §284, 2026-12-13)

```mermaid
classDiagram
  class World {
    +word_running: bool
    +start_word() clears the glimpses, word_running = True
    +on_picture() glimpses gathered only while a word runs (or with no run)
  }
  class GotoMove {
    -_t0: float
    -_seen(now_s, fix) fix.seen_age_s <= now_s - _t0
  }
  class skill_call {
    find / wander / explore of a run not ready -> no_frame
  }
  SkillServer --> World : start_word()
  SkillServer --> skill_call
```

- **World:** between a run's words a picture's glimpses go to the RunBook only (`_into_book`); `start_word()` (called by
  the skill server when a word starts) empties the list, so a word's first tick never gets glimpses from before it.
- **skill_call:** `find`, `wander`, `explore` carrying a `run` the RunBook is not `ready` for end `no_frame` (7064):
  the engine missed that run's `skill_run` / `skill_area`, so its play area is unknown.
- **GotoMove `seen`:** a fix counts only if seen since the move's first tick (the goal and its fix last between words).

### 28.x Review fixes in the game skills (design-notes §286, 2026-12-14)

```mermaid
classDiagram
  class _Base {
    -_dt : the time since the last tick, clamped at MAX_TICK_S
    +_clock(now, inp)
    +_out(want) ramp(cmd, want, _dt)
  }
  class FollowSkill {
    -_route : RoamSkill
    replan: new route .cmd = current cmd, keeps recovery + progress watch
  }
  class EscapeSkill
  class area_of {
    (radius, centre) of inp.costs.area
  }
  _Base <|-- FollowSkill
  _Base <|-- EscapeSkill
  FollowSkill --> area_of
  EscapeSkill --> area_of
```

- The ramp uses the measured tick time (ticks come per picture), not `lim.dt_s`.
- FOLLOW's replan keeps the command it is driving and the progress watch / ways out of the route it replaces.
- The routes ESCAPE and FOLLOW build carry the run's play area, so they drive on the run's cost map.

### 29.12 Quicker ticks and the home writer (design-notes §287, 2026-12-14)

```mermaid
sequenceDiagram
  participant L as event loop (ServeApp)
  participant W as writer task
  participant T as worker thread
  L->>L: word ends / skill_run: _save_home_soon()
  L->>L: Home.from_run(...) (a copy)
  L->>W: _home_next = home; start the writer if idle
  W->>T: asyncio.to_thread(store.save) (compress + fsync)
  T-->>W: "home 'h' saved"
  W->>W: a newer _home_next? write it too
  Note over L: helper stops: await the writer, then the last save
```

- `Footprint.world_all(poses)` gives the outline at every pose at once; `highest_cost`, `mean_cost` and the seen-floor
  part of `turn_ok` read the cost map once per move. `CostMap.cells` (was `_cells`) is public for it.

## 30. Review fixes in the engine (2026-12-14, design-notes §288-§289)

### 30.1 RouteFollower (review S-E1)
The drive to one map point, used by SETXY (`RoamSkill` "point" delegates), GOTO, FOLLOW and ESCAPE's run. Each tick:
play area, the stale rule (stop at once, give up after 2 s), the finish, patience (no nearer by 0.3 m in 40 s → no_way),
the sonar, the stand, the planner (slow when the angle is untrusted unless `slow_untrusted` is False; slow over the last
0.5 m unless `slow_at_point` is False), then recover or drive. The finish: no `coast_m` - the centre within `done_m`
(SETXY); with `coast_m` (GOTO) - within 0.15 m and the point at most `coast_m` ahead and within `done_m` beside, or
passed. `retarget(point, cmd)`: route, timers, camera and clock start again; speed, progress watch and recovery carry on
(FOLLOW's replan). WANDER / EXPLORE / FIND still drive with RoamSkill's own copy (a waypoint mode is the next step).

```mermaid
classDiagram
  class RouteFollower {
    +planner: Planner
    +slow: Planner
    +point: XY
    +phase: Phase
    +cmd: Command
    +progress: ProgressWatch
    +recovery: Recovery
    +clock: SkillClock
    +tick(now_s, inp) SkillOut
    +retarget(point, cmd)
    +at_point(at) bool
  }
  class SkillClock {
    +dt: float
    +gap_s: float
    +tick(now_s) float
    +seeing(now_s, ok) Seeing
    +ramp(cmd, want) Command
  }
  class Phase { <<StrEnum>> START DRIVE RECOVER DONE FAILED }
  class CostMaps { +of(prev, snap, settings, area)$ CostMaps }
  class CostMap { +memo(key, make) }
  class RoutePlanner { +grid(cost) RouteGrid; +reachable(cost, start) }
  RouteFollower --> SkillClock
  RouteFollower --> Phase
  RouteFollower --> RoutePlanner
  GotoMove --> RouteFollower
  FollowSkill --> RouteFollower : retarget()
  EscapeSkill --> RouteFollower
  RoamSkill --> RouteFollower : point (SETXY)
  CostMaps --> CostMap
  CostMap ..> RouteGrid : memo
```

```mermaid
stateDiagram-v2
  [*] --> START
  START --> DRIVE: stand over
  DRIVE --> RECOVER: no progress for stuck_s
  RECOVER --> DRIVE: a way out finished
  RECOVER --> FAILED: ways out blocked
  DRIVE --> DONE: at the point
  DRIVE --> FAILED: no route 5 s / no nearer 40 s / sonar / stale 2 s
  DRIVE --> START: retarget() (cmd, progress, recovery kept)
  DONE --> [*]
  FAILED --> [*]
```

### 30.2 SkillClock, planners, cost maps per map (S-E2, E-E5, E-E6, E-E8)
- `SkillClock`: dt clamped at 0.3 s for the ramps, `gap_s` unclamped (the games' unseen time), `seeing()` OK / STOP /
  GIVE_UP; each skill ends in its own way. `Planner.with_lim()` / `slowed()` copy every setting.
- `CostMaps.of(prev, snap, …)` keeps the last snapshot's cost maps when blocked, high, seen and driven are equal by
  content (~0.016 ms) and area / settings match; `CostMap.memo()` keeps the route grid and frontier with their map;
  `RoutePlanner` holds no state. Wander's reach: the connected part of the open cells. Sonar arcs: one numpy pass.
- Lens tables per `Calibration` (bounded, locked); `map_view.py` draws the map; `Phase` / `RoamState` enums;
  `config_types.py` holds the settings types.

### 30.3 The skill server's parts (S-E3, S-E4, S-E5, S-E7)
`ServeApp` is the connection loop and dispatch; each bridge message goes to one part. The parts share the World, the
link and one `threading.Lock` held while a skill ticks.

```mermaid
classDiagram
  class ServeApp { run(stop); _session(); _events(); _pump() }
  class WordSession { start(Start); end(End); drop(why); busy }
  class Asker { on_setting(); on_ask(Ask) }
  class Notes { note(msg) }
  class HomeKeeper { load(); after_word(move); save_soon(); finish() }
  class PageHub { tasks(); on_learning(); apply_words() }
  class PersonStream { poke(); run() }
  class FeedPublisher { set_room(); set_area(); set_games(); set_things() }
  class WordSpec { build; thing; spot; place; run_ready; needs_depth; move; game; cm_to }
  ServeApp *-- WordSession
  ServeApp *-- Asker
  ServeApp *-- HomeKeeper
  ServeApp *-- PageHub
  ServeApp *-- PersonStream
  Asker --> Notes
  WordSession --> HomeKeeper : after_word
  WordSession ..> WordSpec : WORDS[skill].build
  PageHub --> FeedPublisher
```

```mermaid
sequenceDiagram
  participant B as Bridge
  participant S as ServeApp
  participant W as WordSession
  participant R as SkillRunner
  participant H as HomeKeeper
  B->>S: skill_start
  S->>W: start(ev)
  W->>W: checks (learning, busy, game mode, depth) else skill_failed
  W->>R: run(WORDS[skill].build(...)) (World.start_word)
  R-->>W: result, last (ended, value, found)
  W->>W: remember found; World.end_word
  W->>B: skill_done / skill_failed
  W->>H: after_word(move) (writer thread, §29.12)
```

- Every AI word is one `WordSpec` row in `app/words.py`'s `WORDS`; `SkillCall` goes to the log with `asdict` and back
  by keyword; cq-drive and serve share one factory and one log head. `domain/see.py`, `adapters/jpeg.py`,
  `app/paths.py`, `app/home.py`: World imports no CLI, `serve` does not import `drive`.
- `SkillOut.found` replaces the `isinstance(CheckMove)` case.

### 30.4 The decisions log, the feed, the person stream (E-E4, E-E7, E-E9)
- Each layer in a line is `{"bits":…}` (the first line and every 100th), `{"same":true}` or `{"flip":[i,…]}`; the
  reader resolves them; old logs read. ~17.5 → ~1 KB a tick.
- A picture's JPEG is made by a maker the feed server calls only when a page's slot takes it, once for all pages.
- The person stream waits on an event (game on, a new picture) with a timeout to `PERSON_EVERY_S`.
- Not done: Perception owning its loop (S-E6, design-notes §289.2).

### 30.5 RouteFollower's waypoint mode (review S-E1, design-notes §290.1)
RouteFollower drives SETXY, GOTO, FOLLOW's route and ESCAPE's run with its own `tick()`. In waypoint mode
(`RouteFollower.waypoints`) it has no point and no tick: RoamSkill (wander, explore, find) runs the tick and its stop
rules, picks each destination and route, and drives through the same parts - `see` (clock, stale rule), `stand`, `pick`
(the slow planner while the angle is untrusted or there is no depth), `drive_along` (one step along the caller's route),
`stuck` (calls `on_stuck`; wander drops its destination), `recover`. No finish, no patience, no no-route timer. A new
waypoint keeps the pan, the clock and the stand; `retarget()` (FOLLOW) starts the way again. RoamSkill's cmd, state,
route and dest are its follower's. SETXY is a RoamSkill holding a RouteFollower built by the caller (`follower=`).

```mermaid
classDiagram
  class RouteFollower {
    +point: XY | None
    +phase: str
    +cmd: Command
    +pan: float | None
    +route / dest
    +on_stuck
    +waypoints(planner, cost, stand_s, slow_untrusted, on_stuck)$ RouteFollower
    +tick(now_s, inp) SkillOut
    +retarget(point, cmd)
    +see(now_s, ok)
    +stand(now_s)
    +pick(snap) Planner
    +drive_along(now_s, at, cost, planner, sonar_m, dest, route) SkillOut
    +stuck(now_s, at) SkillOut
    +recover(now_s, at, cost) SkillOut
  }
  class RoamSkill {
    +mode
    +follower: RouteFollower
    +state / cmd / route / dest «follower's»
    +tick(now_s, inp) SkillOut
    -_plan() (dest, route)
  }
  RoamSkill *-- RouteFollower : waypoints (wander / explore / find)
  RoamSkill o-- RouteFollower : SETXY, built by the caller
  GotoMove *-- RouteFollower
  FollowSkill *-- RouteFollower : retarget()
  EscapeSkill *-- RouteFollower
  RouteFollower *-- Recovery
  RouteFollower *-- ProgressWatch
  RouteFollower *-- SkillClock
```

### 30.6 Perception owns its loop (review S-E6, design-notes §290.1)
Perception runs its own picture loop beside the link, the stream and telemetry. Each picture is decoded, detected and
depth-run in worker threads (newest wins), goes into the World on the event loop under the guard, then seeing runs off
the loop and is applied under the guard. A reader (a word's runner, cq-map, cq-objects) waits with `next_picture`; with
no reader the pictures still go into the World (serve between words). In cq-drive and serve the guard is the skill's
tick lock, so the World never changes while a skill ticks. The guard is taken by polling on the event loop (2 ms),
never in a thread. **Rule: the tick lock is only held by a worker thread that lets go by itself (a tick, a question's
answer), or by event-loop code that doesn't await (on_picture, apply, a question's copy of the book, the home's prune).**

```mermaid
sequenceDiagram
  participant Cam as MjpegSource
  participant P as Perception loop
  participant T as worker threads
  participant L as tick lock
  participant W as World
  participant R as SkillRunner
  participant S as Skill.tick (thread)
  participant D as LeaseDriver
  loop every picture
    Cam->>P: next_frame (newest wins)
    P->>T: decode, detect / depth
    T-->>P: rgb, dets, inv
    P->>L: acquire(blocking=False), polled every 2 ms
    P->>W: on_picture(...)
    P->>L: release
    P->>T: world.see(...)
    T-->>P: seen
    P->>L: acquire (polled)
    P->>W: apply(seen)
    P->>L: release
    P-->>R: picture done (next_picture wakes)
  end
  R->>W: input() (a copy)
  R->>S: to_thread(tick) holding the tick lock
  S-->>R: SkillOut
  R->>D: drive(cmd), cam (a frame at least every 100 ms; deadman 300 ms)
```

### 30.7 GOTO turns round over unseen floor (design-notes §292)

`GotoMove` drives with `planner.blind()` - the same `Planner` (limits, weights, `spin_from_deg`, `unknown_slows`) with `blind_spin` on, so `can_spin` checks the turn's sweep against the map's things only, not against unseen floor. A spot more than 35° off (after a `SPIN`, behind) is turned to on the spot instead of reached by a wide forward loop. SETXY, WANDER, EXPLORE and FIND keep the seen-floor rule; FOLLOW's run and ESCAPE already had it (§28).

```mermaid
classDiagram
    class Planner {
        +blind_spin: bool
        +blind() Planner
        +slowed() Planner
        +can_spin(at, cost, left, deg, seen) bool
    }
    class GotoMove {
        +planner: Planner
        +follower: RouteFollower
    }
    class SpinMove
    GotoMove --> Planner : blind()
    SpinMove --> Planner : turns over unseen floor (§283)
```

### 30.8 FACE's sweep looks count from the camera's arrival (design-notes §293)

`FaceSkill._unseen` sends each sweep look through `_sweep_look(now, pan)`, which sets `_there_s = now + |pan - pan_before| / CAM_PAN_DPS` (120°/s); `_looked(now, cam_still)` is true once `now >= _there_s` and the pictures have been still (`SkillInput.cam_still`) for `SWEEP_STILL_S` (0.4 s) - a moving camera resets it. The blind steps (`_step`, `FACE_STEP_LOOK_S`) are unchanged.

```mermaid
stateDiagram-v2
    [*] --> Travelling: _sweep_look(pan) sends the camera
    Travelling --> Still: now >= there_s and cam_still
    Still --> Travelling: a picture skipped as camera moving
    Still --> NextLook: still for SWEEP_STILL_S
    NextLook --> Travelling: ahead -> left -> right
    NextLook --> Steps: last look done, last seen far
    NextLook --> Lost: last look done, nothing far
```

## 31. The library's engine side: the memory the words keep, `OUTSIDE?`, the sim mode (Spec 11 Part 3; design-notes §277-§282; Tank Logo LLD §31, bridge LLD R37 — approved 2026-12-08)

### 31.1 What changes
- **The engine keeps the memory, Logo the decisions** (Spec 11 §4.1, owner §277.4): the gaps between the engine words
  and today's FIND / WANDER / EXPLORE are closed in the engine (§31.2).
- **A new question, `OUTSIDE? "thing`** (owner §279.3): `q: "outside?"`, answered `true` / `false` (§31.2).
- **A sim mode of `cq-drive serve`** (§31.4): the simulator's rooms become what the engine sees and drives, so the
  tank's own Logo runner built for the laptop (bridge LLD R37.2) can run today's FIND and the library's from the same
  starts (owner §277.2, real time §279.3).
- After the replacement, the find / wander / explore modes of `RoamSkill` go (§31.5).
- Fixed on `plan-s11-engine-words` before this revision (§277.1 / §277.4): `CHECK` counts pictures with the lens
  within `CHECK_LENS_M` 0.50 m; `MISSED`'s third try rules the maybe out.

### 31.2 The memory the moves keep
All words already share one clock (`SkillRunner` ticks on `now - perception.t0`, one `t0` per process; `WANDERSPOT`
reads the same) - no new clock.

| Gap (today) | Change | Where |
|---|---|---|
| No move writes visits (only `WanderGoal.destination`; the World's "the pose every second", §29.3, was never built): `WANDERSPOT` keeps choosing the same spots | every move's `_observe` records a visit at the tank (`now_s`, the visit cell); the World records one between words | `moves._Move._observe`, `world.World`, `search_book.VisitLog.visit(at, t)` |
| Reached edges are written only by `SearchGoal.commit`; under `GOTO` nothing marks them, so `EDGES` keeps offering them | the floor at the tank is marked looked at and reached each tick (`SearchGoal`'s rule, one function shared); a move whose target is a frontier cell marks it reached when it ends `"done`, `"no_route`, `"blocked` or `"outside_area` (no question has a side effect: the move knows its own target); the frontier is found once per map snapshot (cv2, the whole map), not per tick | `goals.reach_rule(at, looked, reached)`, `goals.frontier(snap)`, `moves.GotoMove._end` |
| `SPIN` is built with `look_for` off: sightings while turning are lost | `SpinMove` records maybes and glimpses of the run's `LOOKFOR` thing like the other moves; it ends `"done`, `"no_room` or `"blocked` | `moves.SpinMove` |
| `APPROACH` chases only the tracker's fix: after `CHECK` confirmed a dim thing (maybes only) it sweeps ~10 s and ends `"lost` | `CHECK` TRUE leaves `SearchBook.confirmed = (word, spot, now_s)` (the moves see the `SearchBook`, which the decisions log head keeps); `APPROACH` with no tracker fix and a confirmation of its thing younger than `CONFIRMED_S` 5 s chases a fix built from the fresh maybes within `SAME_SPOT_M` of it - today's `RoamSkill._maybe_fix` (roam.py) moved to one new function `maybe_fix(maybes, spot)`, used by both | `search_book.SearchBook`, `moves.CheckMove`, `moves.ApproachMove`, `domain/drive/maybe_fix.py` |
| A move ends `"glimpse` on every new glimpse (today: one second look per `SECOND_LOOK_GAP_S` 3 s) | the run's memory keeps when a move last ended `"glimpse`; a move ends `"glimpse` only 3 s after the last such end | `SearchBook.last_glimpse_s`, `moves.GotoMove` |
| Each move first sends the camera ahead (`_first_pan` 0), then `LOOKSTILL` / `CHECK` swing it to their pan: settle time and "camera moving" glimpses every word | `LOOKSTILL` and `CHECK` send their own pan first, no camera-ahead | `serve._first_pan` |
| Nothing remembers a sighting outside the play area (maybes outside are dropped, `APPROACH` strips such fixes) | `RunBook.outside[word]`: set when the World or a move sees the thing (a fix or a maybe) outside the area; `OUTSIDE? "thing` = it is set and the thing has not been confirmed inside since (`CHECK` TRUE or an `APPROACH` `"done` clears it) | `run_book.RunBook`, `world.World._into_book`, `moves`, `word_questions` |

- After a lost `APPROACH` that followed `CHECK` TRUE, the library `RULEOUT`s the spot (Tank Logo LLD §31.2); the
  engine's reopening rule (at most twice) bounds the loop as today.

```mermaid
classDiagram
  class RunBook {
    +run: int
    +visited: VisitLog
    +edges_reached: set~Cell~
    +outside: dict~str, float~
    +search_book(word) SearchBook
    +saw_outside(word, now_s)
    +confirmed_inside(word)
  }
  class SearchBook {
    +looked: LookedFloor
    +edges_reached: set~Cell~
    +candidates: Candidates
    +glimpses: GlimpseBook
    +visited: VisitLog
    +confirmed: Confirmed|None
    +last_glimpse_s: float
  }
  class Confirmed {
    +word: str
    +spot: XY
    +at_s: float
  }
  class _Move {
    #_observe(now_s, inp)
  }
  class GotoMove {
    -target_edge: Cell|None
  }
  class SpinMove
  class ApproachMove
  class CheckMove
  class maybe_fix {
    <<function>>
    +maybe_fix(maybes, spot) TargetFix|None
  }
  _Move <|-- GotoMove
  _Move <|-- SpinMove
  _Move <|-- ApproachMove
  _Move <|-- CheckMove
  _Move ..> SearchBook : visits, reached floor, sightings
  CheckMove ..> SearchBook : confirmed
  ApproachMove ..> maybe_fix
  RunBook ..> SearchBook : hands out
  SearchBook *-- Confirmed
```

### 31.3 What stays a program's decision (Logo, Tank Logo LLD §31.2)
- When to give up (`MAYBES`, `UNSEEN`, `EDGES` empty twice; glimpses not counted, as today), the look round's pans
  and times, which glimpse to look at and how, what to do on each `ENDED`. `GLIMPSES` keeps its rule (looked at
  again from where it was taken).
- Not reproduced, measured as known differences: a check's own time cap (15 s + 10 s/m) - `GOTO.NEAR`'s route
  ends `"no_route` when there is no progress (stuck 3 s), which covers it in practice; `SPIN` `"no_room` where
  today's turn curves round.

### 31.4 The sim mode
- **`cq-drive serve --sim ROOM --host 127.0.0.1:PORT [--seed N]`**:
  - `--sim` refuses any host but loopback, and never builds a link to a real tank (a simulated world must not
    answer a real bridge).
  - **A fake `ServePerception` feeds the real `World`** (everything else - the questions, the moves, `World`,
    `RunBook` - is the real code): it builds each picture's map marks from `SimRoom.marks()`, a depth stand-in
    (so `NEEDS_DEPTH` lets today's FIND run), the pose from the `SimTank`, the sonar, the sightings, and the pan.
  - **Rooms** are files, `ai-engine/sim/rooms/<name>.yaml`: the floor, boxes and walls (low / high, any position;
    today's square walls first), the things (a ball's spot, size, class), the starts (x, y, heading), the play area.
    The first rooms: the drive tests' (`tests/test_drive_roam_sim.py`), one with a ball behind a box, one laid out
    by hand from the owner's taped `room2`.
  - **New in the sim** (the test harness has none of these): a settle time after each camera move (pictures are
    "still" only after it), glimpses (a thing seen in a moving picture, as `World` makes them), dim and false
    maybes at seeded rates (`--seed`, default 0), sightings outside the area.
  - **Touches:** the harness's rule (the body's nearest gap to a box or wall; a touch below 5 mm), counted and logged.
  - **Driving:** `ServeApp` takes a driver factory. In sim the driver is `LeaseDriver` (it still sends `skill_drive`
    every 0.1 s, so the runner's real lease and its 300 ms deadman are exercised - never turned off) **and** steps
    the `SimTank` from the same command. The `SimTank` stops at the bridge's sonar stop distance (as the Uno's brake
    does), and the sonar the runner sees comes from the same room (below).
  - **The camera:** the engine's own `cam_set` (to the bridge, as on the tank) sets the sim's pan too; a program's
    `LOOK` reaches the sim from the runner as `sim_cam {pan, tilt}` (sim only, both sides).
  - **Telemetry to the runner:** each tick the sim sends the runner `sim_telem {yaw_cdeg, distance_mm, x_mm, y_mm}`
    (sim only): the runner's `HEADING`, sonar stop and `/logo` path come from it (bridge LLD R37.2).
  - **Clock:** real time; runs are compared by result, time and touches (§279.3). `--seed` fixes the room's random
    draws and each word's seed (`serve` seeds words from it in sim).

```mermaid
sequenceDiagram
  participant H as laptop Logo runner (C++ + host_link.py)
  participant S as cq-drive serve --sim room1
  participant W as SimWorld (room, SimTank)
  S->>H: connect (as to the bridge), hello ai-skills
  H->>S: skill_run 1, skill_start find / the library's words
  loop each tick (10 Hz)
    W-->>S: picture: marks, depth stand-in, sightings, pose, sonar
    S->>H: skill_drive (lease kept alive)
    S->>W: the same command - SimTank step, touch check, brake at the stop distance
    S->>H: sim_telem yaw, distance, x, y
  end
  S-->>H: skill_done / skill_answer
  H->>H: the run's end, seconds, touches -> results.jsonl
```

```mermaid
classDiagram
  class SimWorld {
    +room: SimRoom
    +tank: SimTank
    +pan_deg: float
    +settle_until_s: float
    +step(cmd, dt)
    +picture(now_s) SimPicture
    +touches: int
  }
  class SimPerception {
    <<ServePerception>>
    +next_picture(timeout_s)
    +bridge_now_s()
  }
  class SimDriver {
    +lease: LeaseDriver
    +world: SimWorld
    +drive(cmd)
    +cam(pan, tilt)
  }
  class RoomFile {
    +load(path) SimRoom
  }
  SimPerception --> SimWorld
  SimDriver --> SimWorld
  RoomFile ..> SimWorld
```

#### 31.4.1 As built (Plan S1, 2026-12-18)
- **The seam is below the detector.** `SimWorld.step(now)` (`domain/sim_world.py`) gives a `SimPicture` - the pose in
  the start's frame, the picture's kind (`used` / `turning` / `camera moving`), the map marks, the sonar, the sure and
  unsure sightings, glimpses (±3°) and seeded false maybes - and `World.on_sim` puts it in through
  `ObjectPipeline.on_sim` (the pose overrides the filter's) and the same after-gate tail as a real picture
  (`World._after_gate`). Not exercised in the sim: the pose filter, the frame gate, the locator, the person watch;
  pictures and depth are not rendered (`_no_depth` stands in).
- **No driver factory.** `SimLink(SkillLink)` (`app/sim_serve.py`) sees every `skill_drive` and `cam_set` on its way
  out and steps the `SimWorld` with it; `done` / `failed` / the bridge's `skill_end` stop the simulated tank; it takes
  `sim_cam` itself and sends `sim_telem` each tick. `LeaseDriver` and `ServeApp` are unchanged: the 300 ms deadman is
  the runner's real one.
- **`SimPerception`** ticks every 0.1 s from the app's start (`asyncio`, the World under the same lock as
  `Perception`); `next_picture` returns the camera, the picture's kind, or None.
- **Arguments:** `--sim ROOM --sim-start K --sim-thing J --seed N` (K = -1: the room's walled-in start; J = -1: its
  thing outside the area); `--sim` refuses a non-loopback host and `--home`; the page feed is off in sim
  (`--page-port` defaults to 0). Each word's end prints `sim: word <id> <skill> result <r> touches <n> visited <k>
  edges_left <e>` (and `sim_result.json` under `--record`).
- **Rooms** (`ai-engine/sim/rooms/open.yaml`, `boxes.yaml`, `room2.yaml`): walls as a rectangle, boxes
  `[x0, y0, x1, y1, z0, z1]`, 4 starts, 2 things, `area_m` (the square's side: the words' `AREA` is half of it),
  `outside` (a thing beyond the area from start 0) and `walled_in` (a start in a 10 cm-walled pen).
- **Found by the sim, fixed in the engine (design-notes §302):** a word started while `AREA` waited for a first pose
  (final review M4) ran with no play area - the outside case chased the ball 2.86 m from the start. The waiting
  radius now goes with the word, centred on its own first pose (`RunBook.area_waiting_m`, `skill_call`).

```mermaid
classDiagram
  class SimWorld {
    +spec: RoomSpec
    +touches: int
    +visited: set
    +set_cmd(cmd, now_s)
    +set_cam(pan_right_deg, tilt_deg, now_s)
    +step(now_s) SimPicture
    +telem() dict
  }
  class SimPicture {
    +t_us
    +at
    +kind
    +marks
    +sonar_m
    +sure
    +unsure
    +glimpses
  }
  class SimLink {
    <<SkillLink>>
    +drive(id, cmd)
    +cam(pan, tilt)
    +sim_telem(t)
    +events()
  }
  class SimPerception {
    <<ServePerception>>
    +start(stop)
    +next_picture(timeout_s)
  }
  class World {
    +on_sim(pic)
  }
  class ObjectPipeline {
    +on_sim(pose, kind, sure, unsure, glimpses, pan, tilt)
  }
  SimPerception --> SimWorld : step each 0.1 s
  SimPerception --> World : on_sim
  World --> ObjectPipeline
  SimLink --> SimWorld : drive / cam / stop
  SimWorld ..> SimPicture
```

### 31.5 The replacement (after the owner accepts the floor checks)
- Deleted: `RoamSkill`'s `find` / `wander` / `explore` modes, `serve.SKILLS` find / wander / explore, `cq-drive`'s
  standalone `find` / `wander` / `explore` actions and `domain/thinking.py`'s uses of them (the `/ai` page then shows
  the library's moves by name). Kept (the words use them): `RoamSkill`'s `point` mode (GOTO, SETXY), `ChaseSkill`
  (APPROACH), `SearchGoal` / `ExploreGoal` / `WanderGoal` (the questions), the check constants, `nearer_candidate`.
- `NEEDS_DEPTH` (find / explore refused without depth): the owner decides then whether the library words keep a
  depth refusal (Tank Logo LLD §31.10).

### 31.6 The comparison set
- 3 rooms (open floor, boxes with a ball behind one, the room2 layout) × 4 starts × the ball in 2 places = 24 FIND runs
  per version, plus a start with the ball outside the area (7054) and one walled in (7024 / 7050); WANDER 60 and
  EXPLORE from 2 starts per room. Up to ~5 h in real time, unattended.
- `tools/sim/compare.py` runs the set through the laptop runner both ways and writes a table: result, seconds,
  touches, cells visited (WANDER), edges left at the end (EXPLORE). Pass: Tank Logo LLD §31.9.

#### 31.6.1 Today's numbers (Plan S1, 2026-12-18; design-notes §302)
- **How:** `tools/sim/compare.py tools/sim/sets/today.yaml --library off` at commit `a09e772`, 42 cases one after
  another in 44 min on the 8-core laptop at load 1.2-1.7; `ai-engine/sim/results/2026-12-18-today/` keeps
  `results.jsonl` and `table.md` (the per-case recordings stay on the laptop).
- **Expectations from the geometry:** `AREA` is the room's `area_m` / 2 round each start, so a FIND's thing is
  inside (expect found), outside (expect 7054, or 7050 when never seen) or within 0.25 m of the edge (either - the
  located spot decides). Each case also has a wall limit of its word's limit + 120 s.
- **Results:** 40 of 42 as expected; **0 touches** in all 42.
  - FIND with the ball inside: 6 / 6 found, median 10.9 s; near the edge: 7 of 8 found, one 7054.
  - FIND with the ball outside the area: 10 cases - 7 × 7054, 2 × 7050 (never seen), 1 × 7024 (the engine's own
    `blocked` in `boxes-find-s2-t0`, the same in both runs); median 87 s. The three `outside` cases: 7054 in
    114-149 s.
  - Walled in: 7024 (open, the sonar stop at once) and 7050 (boxes, room2, ~13-16 s).
  - WANDER 60: 48-75 cells visited (20 cm cells), all 0. EXPLORE: 5 × done with 0 edges left in 18-139 s, 1 × the
    engine's `blocked` (7024, `boxes-explore-s1`).
- **Real time and the laptop:** an earlier full run at load 2.4-3.8 ended 13 cases 7052 (drive gaps of 0.45-0.65 s,
  several in a word's first second); this run at load 1.2-1.7 had none, and three of those cases passed alone with
  no step over 40 ms. A 7052 is marked `stalled` only when a canary process beside the case woke > 100 ms late
  (the engine's own frames cannot tell a starved laptop from a thread holding the GIL). Run the set on an idle
  laptop: load under 2, not under 8.

### 31.7 Tests
- Memory: a `GOTO` across the floor records visits and a following `WANDERSPOT` avoids them; a `GOTO` to an `EDGES`
  spot that ends `"done` / `"no_route` removes it from the next `EDGES`; a `SPIN` past a ball leaves a maybe; `CHECK`
  TRUE on a dim ball (maybes only) then `APPROACH` ends `"done` near it; a glimpse ends a move at most once per 3 s;
  `OUTSIDE?` TRUE after a sighting outside the area, FALSE after it was confirmed inside.
- Sim: a room file loads; `--sim` refuses a non-loopback host; a FIND in the open room ends found; the lease is kept
  alive (no 7052); a box on the route is never touched and the brake stops the tank at the stop distance; the same
  seed gives the same room and the same false maybes.

### 31.8 As built (Plan S2, 2026-12-22)
- **The moves keep the run's memory** (`_Move._here`, before each move's own logic): a visit at the pose
  (`VisitLog.visit`, the 0.25 m visit cells) and `goals.reach_rule` - every 0.3 m looked-at cell within 0.4 m of the
  tank is looked at and reached. Between words the World records a visit once a second on the skills' clock
  (`World.skill_clock`, set by the serve; `VISIT_EVERY_S`). `SearchGoal.choose` keeps its own at-the-tank marking.
- **A GOTO's target:** an `EDGES` spot (a frontier cell at the first tick) is reached when the GOTO ends `done` or
  `blocked`; a spot it cannot get to (`no_route`, `outside_area`) is looked at **and** reached, edge or not (the area-
  clipped cost map draws no frontier outside the area) - so `UNSEEN` / `EDGES` move on (§303.1).
- **`blocked` = something in front (owner 2026-12-22, design-notes §304.1):** a GOTO whose ways out give up
  (`RouteFollower.recover`, detail `NO_WAY_OUT`) ends `no_route`; the sonar's stop is still `blocked`.
- **The run's memo** (`RunMemo`, one per run, shared by every word's `SearchBook`): `last_glimpse_s` - a move ends
  `glimpse` at most once per `SECOND_LOOK_GAP_S` (3 s) - and `confirmed` - what CHECK said TRUE to; `APPROACH` of the
  same word within `CONFIRMED_S` (5 s) and no tracker fix follows that spot by its maybes (`maybe_fix`, moved out of
  RoamSkill as a function of the last fix and when it was seen).
- **SPIN** takes `look_for` (the LOOKFOR thing's maybes and glimpses go into the memory; it never ends early on them).
  **LOOKSTILL and CHECK pan first** (`word_session.first_pan`: LOOKSTILL its pan, CHECK toward its spot).
- **`OUTSIDE?`** (`q: "outside?"`, a thing question): `RunBook.outside` - set by a move's fix or fresh maybe outside the
  area and by the World between words (maybes, tracked objects); cleared by CHECK TRUE and APPROACH `done`.
- **A waiting AREA** (asked before the run's first pose) goes with every move as `area_wait_m`, centred on its own
  first pose (the S1 review's minor); the run book centres it on the same pose.
- **Found by the sim and fixed:** a map question of the run just started waits up to `FRAME_WAIT_S` (0.5 s) for the
  run's first pose (the library's first question came 8 ms after `skill_run` and got `no_frame`, 7052); RULEOUT also
  crosses off `MAYBES`' made-up edge spot toward a thing seen outside the area (`RunBook.ruled_spots`; the library's
  search looped GOTO.NEAR / CHECK FALSE / RULEOUT on it until 7052).
- **The final review's fixes:** a glimpse counts as looked at again by a look at its middle **or at each of its ends**
  (`GlimpseBook.looked_again`; the library looks at both ends of one wider than 50°); `RunBook.given_up` (every
  RULEOUT's spot and a spot MISSED `CHECK_TRIES` times) - `MAYBES` offers nothing within `RULE_M` of one (its edge
  spots and this picture's sightings included).
- **The sim's comparison:** `compare.py --library off|on|both` (both: off then on, the same seed, Tank Logo LLD §31.9's
  pass column - the same result, ≤ 1.2× the time, no touch, WANDER ≥ today's cells, EXPLORE no edge left where today's
  left none; a 7052 `stalled` on either side is `again`). A run's touches and cells are summed over its words, and the
  engine prints `sim: total touches T visited V` once a second (a word the bridge ended has no word line);
  `edges_left -1` is read.

- **The library against today's words** (`sim/results/2026-12-22-library/table.md`; round 3, commit `0cc64b0`, on
  a quiet Ubuntu 26.04 laptop, 84 runs): **19 of 42 pass**; **37 of 42 end as today's words do; nothing is touched on
  either side**; no `stalled` run. Inside the play area the library finds as fast (1.0-1.1×; `room2-find-s2-t0`
  28 s against 71 s, `boxes-find-s2-t1` 14 s against 17 s). The failures are time and coverage:
  - giving up (7054 / 7050) takes 1.4-2.8× as long: the library searches `UNSEEN` and `EDGES` to the end, asking and
    moving one spot at a time, where today's FIND gives up once its own search goal is done;
  - three runs reach the 300 s limit (7041): `boxes-find-s0-t1`, `room2-find-s1-t1` (today's ended 7052 at 35 s),
    `room2-outside`;
  - EXPLORE in `boxes-s1` / `room2` 2.2-2.7× (one spot per `EDGES` question; `room2-explore-s0` ends with no edge left
    where today's ended 7024);
  - WANDER visits fewer cells in `boxes-s1` (48 / 52) and `room2` (53 / 76, 52 / 72);
  - `open-walled` 7050 where today's ends 7024 at once (SPIN's `no_room`, the listed difference).
  Rounds 1 and 2 were stopped part way for the changes they found (`2026-12-22-library-r1`, `-r2`). Tuning stopped at
  the plan's three rounds; what to tune next is the owner's (design-notes §304).
- **Follow-ups (2026-12-23, design-notes §305):** the library's floor search reaches a spot from ~40 cm
  (`GOTO.NEAR :spot 35`), and three loops the sim found where a move ended for something the library does not act on
  are closed in `GotoMove`: a GOTO.NEAR that ends `done` (even at once, before the camera turned) looks at its spot;
  `SearchBook.given_up` (the run's, shared by every word, saved in the word's log) - no edge maybe is made within
  `RULE_M` (now in `search_book`) of a spot given up; a glimpse toward the move's own spot or the thing's own fix is
  not new (`_new_glimpse`, as RoamSkill's `_known`). **Round 7: 21 of 42 pass, 39 of 42 end as today's words, nothing
  touched, no 7041** (`sim/results/2026-12-23-library-r7/table.md`); what is left is time and WANDER's cells.
- **Speed: an edge looked for, not fought for (2026-12-23, design-notes §306-§307, Plan S3).** A GOTO.NEAR whose
  spot is an edge of unseen floor (`_target_edge`, noted at the first tick with a map) ends `no_route` the first
  time its `RouteFollower` gets stuck (no progress for `stuck_s`, `on_stuck`), instead of running the ways out: the
  thing in front is not on the map yet, the route over unseen floor stays, and the ways out drove at it 2-3 times
  (21-30 s per word, the library's whole EXPLORE gap). `no_route` marks the spot looked at and reached as before, so
  EDGES moves on. GOTO and GOTO.FOR (a child's "go there") and a GOTO.NEAR to any other spot keep the ways out. The
  stop rules (sonar `clear_m`, person, stale map) are unchanged.
- **Speed: floor looked at is done (approved 2026-12-23, design-notes §307, Plan S3 Task 4).** `GotoMove(..., keep_near:
  list[XY])` - `_goto` passes the spots of the word's kind in the thing memory (`Make.memory`, not gone). At the
  first tick with a map (`_note_edge`) the move also notes `_floor_spot`: `near_m` set, `look_for` on, the spot not
  an edge, its `looked_key` cell not in `book.looked`, and no spot of `keep_near` within `RULE_M`. Each tick after
  `_observe` (which marks the pictures' floor): `_floor_spot` and the cell now in `book.looked` and no pending
  candidate within `RULE_M` → `_end("done", cam)` (the camera on the spot, as a `done` by distance). The stop rules
  run first, as now.
- **Full round after Plan S3 (2026-12-23, `sim/results/2026-12-23-s3-full`, 3 runs a side, medians):** 21 of 42
  pass, 39 of 42 end as today's words, 0 touches (round 7: 21 / 39 / 0 on one run a side). Left: the FIND that gives
  up (1.24-1.59x), WANDER's cells, `boxes-outside` ending 7024. Design-notes §307.

```mermaid
stateDiagram-v2
  [*] --> Driving
  Driving --> Done: lens within near_m
  Driving --> Done: floor spot looked at (LOOKFOR, not an edge, no maybe / remembered thing near)
  Driving --> NoRoute: stuck, the spot an edge (§307)
  Driving --> Recover: stuck, any other spot
  Recover --> Driving
  Recover --> NoRoute: no way out
```

```mermaid
classDiagram
  class RunBook {
    +RunMemo memo
    +dict outside
    +list ruled_spots
    +search_book(word) SearchBook
    +saw_outside(word, t)
    +confirmed_inside(word)
  }
  class SearchBook {
    +LookedFloor looked
    +set edges_reached
    +VisitLog visited
    +RunMemo memo
    +dict outside
    +word
    +saw_outside(t)
    +confirmed_inside()
  }
  class RunMemo {
    +float last_glimpse_s
    +Confirmed confirmed
  }
  class Confirmed {
    +str word
    +XY spot
    +float at_s
  }
  class _Move {
    -_here(now_s, inp)
    -_observe(inp)
    +area_wait_m
  }
  class GotoMove {
    -_target_edge
    -_end(word)
  }
  RunBook --> SearchBook : one view per word
  SearchBook --> RunMemo : shared
  RunMemo --> Confirmed
  _Move --> SearchBook
  GotoMove --|> _Move
```

## 32. The picture models in their own process (Spec 12; design-notes §295-§296, §308 — approved 2026-12-23; Plan M1)

Spec: `docs/superpowers/specs/2026-12-16-12-model-process-design.md` (approved 2026-12-23). The detector
(YOLO-World + the colour ball finder) and the depth model (Depth Anything V2 Small) leave the engine's process: a
child process loads them and serves one picture at a time, so CoreML's `predict` never holds the event loop's GIL.
Nothing else changes: the same boxes, the same depth array, the same map, words, recordings and `--replay`; the
300 ms deadman, the link-loss stop and every safety rule stay exactly as they are.

### 32.1 What changes

| Where | Today | After |
|---|---|---|
| `Perception` | `det: Detector`, `depth: DepthFn`, each called with `asyncio.to_thread` | one `models: Models`; `await models.run(rgb, cam, depth=want)` |
| `Perception.reload_detector` | swaps the detector object | gone; the teach goes through `Models.prepare / switch / discard` |
| `PageHub.apply_words` | `make_detector` in a thread, then `reload_detector` | `prepare` → `set_things` → `switch` (refused: `discard`) |
| `World` / `MapRun` | holds the `DepthFn`; `depth_due*` ask "is there one?" | also `depth_elsewhere: bool` - the live tools pass `depth=None, depth_elsewhere=models.has_depth`; offline (replays, `cq-map FOLDER`) keep the `DepthFn` |
| `DepthCoreml` | `infer` = resize in, predict, resize out | `infer_raw` (resize in, predict: 518 x 392) + `infer` (that, resized back) for the offline tools |
| `objects.detectors()` | builds the detector and the floor classes | the floor classes move to `floor_classes(vocab, balls_path)`; `detectors()` calls it |
| `cq-drive serve`, `cq-drive`, `cq-map --live`, `cq-objects --live` | load the models in the engine | `start_models(spec)` → a `ModelClient` (one helper, one code path) |
| the sim (`SimPerception`) | `reload_detector` does nothing | the same three steps, doing nothing (no models in the sim) |

Offline tools (replays, `person_test`, `person_walk`, calibration) keep calling the models in the process: no event
loop to protect.

### 32.2 Classes

- **`Models`** (port, `app/models.py`, `typing.Protocol`) - what Perception and PageHub need:
  - `has_detector: bool`, `has_depth: bool`
  - `async run(rgb: NDArray[uint8], cam: CameraModel | None, depth: bool) -> ModelOut` - raises `ModelsDown`
    when there is no result for this picture (the child died, timed out, is loading, or is given up)
  - `async prepare(model: Path, vocab: Vocabulary) -> None` - raises `ModelError(msg)` (a bad model: nothing changed)
  - `async switch() -> None`, `async discard() -> None`
  - `async close() -> None`
- **`ModelOut`** (frozen dataclass): `dets: list[Detection]`, `inv: NDArray[float32] | None` (the picture's size,
  as `DepthFn` gives it today).
- **`ModelSpec`** (frozen dataclass, pickled to the child): `model: Path`, `vocab: Vocabulary`, `balls: Path`,
  `depth_model: Path | None`. The child builds the detector with today's `detectors(model, vocab, balls)` and the
  depth with `load_depth(depth_model)` - the same code as now, in the other process.
- **`LocalModels(det, depth, make_detector)`** (`app/models.py`): the in-process `Models`, as today
  (`asyncio.to_thread`); Perception's and PageHub's tests use it with fakes, so the suite needs no child.
- **`ModelClient(spec)`** (`adapters/model_process.py`): the engine's side. Starts the child (`multiprocessing`,
  context `spawn`), owns the shared memory and the pipe, matches replies to requests, restarts the child (§32.5).
- **`ModelServer`** (same module; `serve_models(conn, spec, shm_names)` is the child's entry point): loads the
  models, says `Ready`, then serves requests one at a time, in order, until its pipe closes.
- **`Slots`** (same module): the two shared-memory blocks and their two slots each way (§32.3).
- Messages (frozen dataclasses, pickled over the pipe): `Ready(has_detector, has_depth)`, `Picture(id, slot, h, w,
  cam, depth)`, `Result(id, slot, dets, has_inv)`, `Failed(id, msg)`, `Prepare(id, model, vocab)`, `Switch(id)`,
  `Discard(id)`, `Done(id)`.

```mermaid
classDiagram
    class Models {
        <<Protocol>>
        +has_detector: bool
        +has_depth: bool
        +run(rgb, cam, depth) ModelOut
        +prepare(model, vocab)
        +switch()
        +discard()
        +close()
    }
    class ModelOut {
        +dets: list~Detection~
        +inv: ndarray | None
    }
    class LocalModels {
        -det: Detector | None
        -depth: DepthFn | None
        -make_detector
        -pending: Detector | None
    }
    class ModelClient {
        -spec: ModelSpec
        -proc: Process
        -conn: Connection
        -slots: Slots
        -waiting: dict~int, Future~
        -state: str
        -restarts: deque~float~
        +start() awaits Ready
    }
    class ModelServer {
        -det: Detector | None
        -next_det: Detector | None
        -depth: DepthCoreml | None
        +serve()
    }
    class ModelSpec {
        +model: Path
        +vocab: Vocabulary
        +balls: Path
        +depth_model: Path | None
    }
    class Slots {
        +pictures: SharedMemory
        +depths: SharedMemory
        +write_picture(slot, rgb)
        +read_depth(slot) ndarray
    }
    class Perception {
        -models: Models
        +_picture()
    }
    class PageHub {
        -models: Models
        +apply_words(vocab, model)
    }
    Models <|.. LocalModels
    Models <|.. ModelClient
    Models ..> ModelOut
    Perception --> Models
    PageHub --> Models
    ModelClient --> Slots
    ModelClient --> ModelSpec
    ModelClient ..> ModelServer : spawns, pipe + shared memory
    ModelServer --> Slots
```

### 32.3 What crosses, and how

- **Pictures in:** one `SharedMemory` block of 2 slots x 640 x 480 x 3 `uint8` (1.8 MB). The engine copies the
  decoded picture into the free slot (`np.copyto`, releases the GIL) and sends a `Picture` message with the slot,
  the size and the `CameraModel` (a dataclass of numbers and the `Calibration`; pickled - a few hundred bytes).
  A picture of another size is refused by the engine before sending (`ModelsDown("size")`) - the camera sends VGA.
- **Depth out:** a second block of 2 slots x 392 x 518 `float32` (1.6 MB). The child writes the model's raw output
  (`DepthCoreml.infer_raw`); the engine resizes it to the picture's size with `cv2.resize` (releases the GIL) and
  `astype(float64)` as `load_depth`'s function does today, so `inv` is the same array as now.
- **Boxes out:** in the `Result` message itself (a short list of `Detection`s, pickled).
- **The pipe:** `multiprocessing.Pipe(duplex=True)`. The engine reads it with `loop.add_reader(conn.fileno())`:
  when readable, one `conn.recv()` (a small message; no thread blocked on it) and the matching future is resolved.
  A reply whose id is not waited for (a timed-out request) is dropped.
- **One picture in flight (Spec 12 §4.2a):** Perception sends the next picture only after the last one's reply; the
  second slot each way only keeps a buffer from being rewritten while it is read, never pipelining.
- **`decode` stays in the engine** (Spec 12 §7, my call): the engine needs the RGB for the map and the feed
  anyway; `decode` runs in a thread (`cv2.imdecode` releases the GIL). The floor check's probe says whether it matters.

### 32.4 One picture, and teaching a word

```mermaid
sequenceDiagram
    participant P as Perception (event loop)
    participant C as ModelClient
    participant S as ModelServer (child)
    participant W as World
    P->>P: decode (thread)
    P->>C: run(rgb, cam, depth=due)
    C->>C: copy rgb into slot k
    C->>S: Picture(id, k, cam, depth)
    Note over P,C: the loop is free: drive frames, telemetry, questions
    S->>S: detect (YOLO-World + balls), depth infer_raw into depth slot k
    S-->>C: Result(id, k, dets, has_inv)
    C->>C: cv2.resize depth slot k to 640x480
    C-->>P: ModelOut(dets, inv)
    P->>W: on_picture (under the guard), then see (thread), apply
    alt no reply in 2 s, or the child died
        C-->>P: raises ModelsDown
        P->>P: a failed picture (the word gets its error, design-notes §291)
        C->>S: kill, start a new child (§32.5)
    end
```

```mermaid
sequenceDiagram
    participant H as PageHub.apply_words
    participant C as ModelClient
    participant S as ModelServer
    participant B as bridge
    H->>H: floor_classes(vocab, balls) - in the engine, no model
    H->>C: prepare(model, vocab) (30 s limit)
    C->>S: Prepare - load the new detector beside the old
    alt the model is bad (vocab.check_model)
        S-->>C: Failed(msg)
        C-->>H: raises ModelError: the teach fails, nothing changed
    end
    S-->>C: Done
    H->>B: set_things(names)
    alt refused (ThingsRefused)
        H->>C: discard() - the old detector stays (review M7)
    else accepted
        H->>C: switch() - the new detector from the next picture
        H->>H: names, world.set_floor_classes, the pages' list
    end
```

While the child loads in `prepare`, a picture gets `ModelsDown("loading")` at once (not queued): it is skipped
(§32.5). Teaching is refused while a word runs, so between words only the person estimate ages.

### 32.5 Failures, skipped pictures and restarts

- **A skipped picture** (`ModelsDown`): Perception returns the reason `"no model"`; the picture never reaches
  `world.on_picture`, never pokes the person stream, and does not set `last_picture_s` - so the person estimate only
  ages (the bridge's hold on an old estimate covers the games) and a moving word ends `stale` on its own rules. The
  feed still gets the raw picture with no boxes, so `/ai` shows the camera is alive.
- **The first failure** (the child died, or no reply in `PICTURE_LIMIT_S` = 2.0 s) is a failed picture:
  `ModelsDown` is raised as an error, as `picture_failed` is today (design-notes §291), and the reader gets it once;
  the pictures after it are skipped until the child is ready again.
- **Restart:** the client kills the child (`terminate`, then `kill` after 1 s), drops the waiting futures, and
  starts a new one; its `Ready` comes after the models load (~3 s; `START_LIMIT_S` = 60 s for a first CoreML
  compile). At most `RESTARTS` = 3 in `RESTART_WINDOW_S` = 60 s; then the client is **down**: every picture is
  skipped, moves end `stale`, questions that need sightings answer "not seen", the engine log says so once a minute,
  and a start is tried again after 60 s. No new page or feed field (Spec 12 §4.3).
- **Start-up:** `start_models` awaits `Ready`; `cq-drive serve` says it is ready only after it, as it waits for the
  models today. A child that never says `Ready` in 60 s is the same error a missing model is today (said, and the
  engine runs without that model - `Ready` says which models loaded).
- **Stop:** `close()` on Ctrl-C and at the end: closes the pipe, joins the child for 2 s, kills it, unlinks the
  shared memory. The child also ends when `recv` raises `EOFError` (the engine died); the shared-memory blocks are
  created by the engine and unlinked by it (the child only attaches).

```mermaid
stateDiagram-v2
    [*] --> STARTING
    STARTING --> READY: Ready
    STARTING --> RESTARTING: died, or 60 s
    READY --> READY: Picture / Result
    READY --> LOADING: prepare()
    LOADING --> READY: Done / Failed
    READY --> RESTARTING: died, or no reply in 2 s
    LOADING --> RESTARTING: died, or 30 s
    RESTARTING --> STARTING: under 3 restarts in 60 s
    RESTARTING --> DOWN: 3 restarts in 60 s
    DOWN --> STARTING: after 60 s
    READY --> [*]: close()
    DOWN --> [*]: close()
```

In every state but READY, `run` raises `ModelsDown` at once.

### 32.6 Tests

- `test_model_process.py` (a real `spawn` child; the child's `ModelSpec` names a fake detector and a fake depth via
  a test hook - `ModelSpec.fake: str | None`, only the tests set it, never a CLI):
  - `run` gives the same `ModelOut` as `LocalModels` with the same fakes (boxes equal, depth `allclose`);
  - a reply with an old id is dropped, the waiting request still gets its own;
  - the child killed mid-request: that `run` raises `ModelsDown`, a later `run` works after the restart;
  - a fake that sleeps 3 s: `run` raises within 2.2 s; 3 such in 60 s: DOWN, every `run` raises at once;
  - `prepare` + `switch`: the next picture uses the new detector; `discard`: the old one stays; a bad model's
    `prepare` raises `ModelError` and the next picture uses the old one;
  - `close` ends the child and unlinks the shared memory (no leaked block).
- `test_perception.py` with `LocalModels` / a fake `Models`: a `ModelsDown` picture never reaches the World, does not
  set `last_picture_s`, still reaches the feed; the first failure raises to the reader once.
- `test_serve.py` (the teach, as its `apply_words` tests do now): the order - `prepare` fails → nothing changed; `set_things` refused → `discard`, the old
  names stay; accepted → `switch`, then names and floor classes.
- `test_world.py`: `depth_elsewhere=True` with `depth=None` gives the same `depth_due_next()` as a `DepthFn`.
- Slow (`@pytest.mark.models`, needs the model files, not in the default run): 20 pictures through the real child;
  the event loop's lateness on a 5 ms sleep stays under 15 ms at p95 (today ~100 ms), and the boxes and depth equal
  the in-process models'.

### 32.7 The floor check (Spec 12 §6)

The §292 / §295 runs again on the tank: `GOTO.FOR [0 100] 10` with `EDGES` alongside, `WANDER 30`, `FIND "ball`,
`follow_game`. Pass: no 7052; the drive ticks' longest gap well under 300 ms (target under 150 ms);
`PYTHONASYNCIODEBUG` slow steps under 100 ms; FIND reaches the ball. Then the probe measures what stalls remain
(seeing, the tick) - the next item (design-notes §306 item 3).

### 32.8 As built (Plan M1, 2026-12-23, branch `spec12-model-process`)

- **Files.** `app/models.py` (the `Models` port, `LocalModels`, `start_models`); `adapters/model_process.py`
  (`ModelSpec`, the messages, `ModelServer` / `serve_models` in the child, `ModelClient` in the engine);
  `domain/model_types.py` (`ModelOut`, `ModelsDown`, `ModelError` - so adapters never import app);
  `app/objects.py` gains `floor_classes` and `load_models` (the child's factory); `adapters/depth_coreml.py`
  gains `infer_raw` (518 x 392). `Perception` takes a `Models`; `reload_detector` is gone; the teach is
  `prepare` / `switch` / `discard` through `PageHub.apply_words` (`floor_of` replaces `make_detector`).
  `cq-drive serve`, `cq-drive`, `cq-map --live` and `cq-objects --live` start the child; replays and the sim keep
  `LocalModels` / no models.
- **Tests.** `test_models.py` 5, `test_model_process.py` 20 (fake models in `tests/model_fakes.py`: start, a
  picture, a slow picture skipped at 2 s and the child restarted, a crash, the 4th failure in 60 s is down, the
  teach's three steps, a refused teach, close twice; after the final review: a late reply never answers the
  waiting request, a teach while a picture is in flight or pictures stream, a restarted child keeps the taught
  word, a switch after a restart or while a child starts), new cases in
  `test_perception.py` (a skipped picture never reaches the World but reaches the feed; a failed request is the
  reader's error once; depth asked only when due), `test_world.py` (`depth_elsewhere`) and `test_serve.py` (a model
  that does not load fails the teach and changes nothing). `test_model_process_real.py` (skipped without the
  models): 20 pictures through the real YOLO-World + Depth Anything V2 child while a 5 ms probe runs - **the event
  loop's p95 lateness 1.3 ms** over 184 probes (limit 15 ms; Mac load ~11), boxes within 1 px and depth within
  1e-3 of `LocalModels`.
- **Sim smoke.** `room2-wander-s0`, library off: code 0, 60 s, 0 touches, 71 cells visited - as before.
- **Rulings while building** (the plan's ledger):
  - down on the **4th** failure in 60 s (3 restarts allowed, as Spec 12 says);
  - a switched-in word updates the client's `ModelSpec`, so a restarted child loads the taught word;
  - **`START_LIMIT_S` 180 s, not 60**: the first load took 69-76 s on a busy Mac (load 35-65); a start that
    fails still ends the tool with its reason;
  - `start_models(model, vocab, balls, depth_model)` is the one way the live tools start the child.
- **Final review fix (C1):** a teach while a picture was in the child failed (`prepare`) or silently kept the old
  detector (`switch` skipped its message) - in the live loop a picture is in flight most of the time. Now one
  `asyncio.Lock` gives the pipe to one request; `prepare` / `switch` / `discard` wait for the picture in flight
  (at most `PICTURE_LIMIT_S`) and pictures are skipped ("busy") while a teach waits. `switch` is never dropped: the
  spec takes the word first; a ready child gets `Switch` now, after a `Prepare` again if a restart came between
  prepare and switch; a child that was starting with the old spec is started again once it says Ready.
- **Doc drift (as built vs §32.2 / §32.5):** no `Slots` class (two numpy views); `Picture(id, slot, cam, depth)`;
  fakes through `ModelSpec.factory`, not `ModelSpec.fake`; one waiting request, not a dict; `START_LIMIT_S` 180 s.
- **Still to do:** the floor check (§32.7, Plan M1 Task 5) on a quiet laptop, with a word taught while pictures
  stream.

## 33. ESCAPE goes round the person (Spec 10 revision 2026-12-23; design-notes §262, §311 — approved 2026-12-23)

### 33.1 What changes

Today an ESCAPE with no open run (every direction away blocked: a corner, the person between the tank and the room)
faces the person and ends `no_way` (S11). The owner (§262, §311): **go round the person when there is room** - a baby
moves, so the plan is the reverse of a missile's: a missile keeps the line of sight steady to hit; ESCAPE keeps it
turning so it never closes. Approved: approach A (a route round them, checked every tick), passing no nearer than
**50 cm** on the pessimistic distance, a crawler faster than the tank's pass means stay and face, the camera on the
person while passing.

The pass is an **orbit**: the tank drives an arc round the person's spot with the person abeam (90° off the heading)
at a fixed radius, until a run away opens from where it is; then the run and the search go on as today (§28.24-§28.27).
With the person abeam the line of sight turns at v / r and the distance holds - the collision course (a steady
bearing, a shrinking distance) cannot happen while they stay put; a moving person is caught by a check every tick.

Nothing else changes: the bridge's keep-out (R34) is the same and already allows it (forward with the person beyond
±60° of ahead; turns on the spot beyond 15 cm), every other word keeps S4, the run's rules (B: forward only with the
person ≥ 90° off the heading; `RUN_MAX_S`) stay. Spec 10 gets a correction: S4 relaxed for ESCAPE's pass only.

### 33.2 The pass, step by step

1. **When.** `_start_run` finds no open run option (all lengths and turns, §28.25) and the pass was not tried yet in
   this ESCAPE, the person seen and fresh (`FRESH_US`), the pessimistic distance `d` ≥ `PASS_M` 0.50 m.
   Otherwise: as today (search → `no_way`).
2. **The crawl allowance.** `PersonWatch.velocity(now_us)` (new): the person's floor spot per used picture (from the
   pose at that picture, as the out-of-view estimate), a straight-line fit over the last `VEL_US` 0.6 s; `None` with
   fewer than 3 spots or a spread of times under 0.3 s. Its speed `s` (m/s; `None` → 0). **Too fast:** `s` ≥
   `PASS_TOO_FAST` 0.20 m/s (about the tank's pass speed on an arc, ~20-25 cm/s) → no pass (stay and face, as today).
3. **The radius.** The tank's centre on a circle round the person's spot `P` of radius
   `r = max(r_now, PASS_M + body_half_w + s * REACT_S)` with `r_now` the centre's distance now and `REACT_S` 1.0 s
   (the person may close this much before a tick's check reacts). `P` is `PersonWatch`'s spot, placed at the
   **pessimistic** distance (the reading less 2 sigma, §28.2) - so the 50 cm is on the pessimistic measure as every
   game number, ~70 cm real, with no second margin. Beyond `PASS_R_MAX` 1.2 m: no pass.
4. **Which way and how far.** Left (counter-clockwise round `P`) then right; along each, points `Q_k` every
   `PASS_STEP_DEG` 15° of the arc up to `PASS_MAX_DEG` 180°. A `Q_k` is **the exit** when (a) the arc to it is clear:
   every 5 cm of arc, `cost.dist_m(point) ≥ body_half_w + keep_out_m`, inside the play area, and its outline not
   lethal (`outline_cost` < 1 at the body's corners with the heading the tangent); and (b) a run is open from it:
   `_run_spot` from the pose `(Q_k, away from P)`. The nearer exit of the two sides wins (left on a tie). No exit: no
   pass. The pass is tried once per ESCAPE (`_passed`).
5. **Turn to the tangent.** A turn on the spot (`_spin_to`) to the arc's tangent at the tank (the person at +90° for
   a left pass, -90° for a right one) - `Planner.can_spin(..., blind_spin=True)` as the run's turn; the bridge allows
   it beyond 15 cm.
6. **Drive the arc** (`OrbitSkill`, new, in `game_skills.py`): forward at `v_pass` (`Limits.v_min_cms` 18 cm/s, the
   game's ramp) with `w = v / r` plus two corrections, each tick from the **live** estimate (camera on the person):
   the radius error (`k_r` * (r - r_meas)) and the bearing error (`k_b` * (±90° - bearing)); `w` capped at the
   game's turn rate. The camera pans to the person (`_cam_to`, up to `ESCAPE_PAN_DEG` 90; the person sits a little
   behind abeam with the outward bias). It ends **done** at the exit (the arc angle reached), and **aborted** on the
   check below, the wall rule (`Progress`), or the person not seen for `LOST_S`.
7. **The check every tick (the reverse missile rule).** From the live estimate and `velocity`: over the next
   `LOOK_S` 1.0 s, the tank on its arc and the person moving straight at their velocity, the nearest centre
   distance less `body_half_w` (from the pessimistic spot, as the radius); **abort** when it is under `PASS_M`
   - 0.05 m, or the person's bearing comes within `PASS_AHEAD_DEG` 60° of ahead (they moved in front: the keep-out's
   own ahead), or the estimate's own pessimistic `d_m` (from the front edge) is under `PASS_M` - 0.10 m now.
   An abort halts, faces them (a `FaceSkill`, as the search) and ends `no_way` ("no way past") - S11's stay and
   face; the bridge's keep-out and caught stay underneath.
8. **At the exit** the run starts as today (`_start_run`, its tries cleared: the run options are new from here),
   then the search back.

The pass counts its forward time with the run's (`RUN_MAX_S` 2.8 s and the bridge's R34.17 count forward time only
when the person is behind or out of view; on the arc they are in view at the side, so the bridge does not count it -
the engine does not either). A 180° arc at r 0.75 m is ~2.4 m, ~13 s at 18 cm/s: `PASS_MAX_S` 15 s ends it aborted.

### 33.3 Constants

| Name | Value | Why |
|---|---|---|
| `PASS_M` | 0.50 m | the owner: no nearer than 50 cm (pessimistic, from the body's nearest edge - the sidestep's S11 distance) |
| `PASS_TOO_FAST` | 0.20 m/s | faster than the tank's pass: stay and face (the owner) |
| `REACT_S` | 1.0 s | the radius allows this long of crawling |
| `PASS_R_MAX` | 1.2 m | a wider circle is not a pass round them |
| `PASS_STEP_DEG` / `PASS_MAX_DEG` | 15° / 180° | exits looked for along the arc |
| `LOOK_S` | 1.0 s | the check's look ahead |
| `PASS_AHEAD_DEG` | 60° | the person this near ahead: abort (the bridge's keep-out ahead) |
| `PASS_MAX_S` | 15 s | a pass that takes longer ends aborted |
| `VEL_US` | 0.6 s | the velocity fit's window |

### 33.4 Classes

```mermaid
classDiagram
  class EscapeSkill {
    +PASS_M = 0.50
    -_passed : bool
    -_pass : OrbitSkill
    -_start_run(now_s, at, inp) SkillOut
    -_pass_plan(at, inp) PassPlan or None
    -_passing(now_s, at, inp) SkillOut
  }
  class PassPlan {
    +centre : XY
    +r : float
    +side : int  (+1 left, -1 right)
    +arc_deg : float
    +exit : XYTh
  }
  class OrbitSkill {
    +plan : PassPlan
    +tick(now_s, inp) SkillOut
    -_closing(at, est, vel) bool
  }
  class PersonWatch {
    +velocity(now_us) XY or None
    -_spots : deque
  }
  EscapeSkill --> PassPlan : _pass_plan
  EscapeSkill --> OrbitSkill : the pass
  OrbitSkill ..> PersonWatch : SkillInput.person, person_vel
  EscapeSkill --> RoamSkill : the run (unchanged)
  EscapeSkill --> FaceSkill : the search, an abort
```

`SkillInput` gains `person_vel: XY | None` (the World fills it from `PersonWatch.velocity`), so the skill stays pure.

### 33.5 States

```mermaid
stateDiagram-v2
  [*] --> watch
  watch --> back: within 80 cm, in view
  back --> run: 30 cm or a wall
  run --> pass: no open run, not passed yet, seen, d >= 50 cm, slow enough, an exit
  run --> search: a run ended / no open run and no pass
  pass --> run: the exit reached (run tries cleared)
  pass --> face_no_way: closing, ahead, too near, lost, a wall, 15 s
  face_no_way --> [*]: no_way "no way past"
  search --> [*]: done / lost / no_way
```

```mermaid
sequenceDiagram
  participant E as EscapeSkill
  participant O as OrbitSkill
  participant W as World / PersonWatch
  participant B as bridge keep-out (R34)
  E->>E: no open run from here
  E->>W: velocity, the person's spot
  E->>E: PassPlan (radius, side, exit) or none
  E->>B: turn on the spot to the tangent (allowed beyond 15 cm)
  loop each tick
    O->>W: live estimate, velocity
    O->>O: closing within 1 s? ahead? too near?
    O->>B: forward on the arc, camera on the person (forward allowed: person beyond 60 deg of ahead)
  end
  O-->>E: done at the exit / aborted
  E->>E: the run away (today's), then the search back
```

### 33.6 Tests (to write first)

`test_game_skills.py` (the sim's `SimWorld` person, as today's ESCAPE tests):
- cornered with the person ahead 70 cm and floor beside them: no run opens, the pass goes round (the person abeam
  all the way, the pessimistic distance never under 50 cm), then the run and the search; ends `done`.
- the left side blocked by a box: the pass goes right.
- no room either side (walls within the radius): no pass, `no_way` as today.
- the person 45 cm away: no pass (`no_way`).
- the person crawling at 0.3 m/s: no pass (too fast).
- the person steps into the arc during the pass (moves 0.3 m/s towards the arc): abort within one tick of the
  prediction, facing them, `no_way` "no way past"; never nearer than 40 cm.
- the person moves ahead of the tank (bearing within 60°): abort.
- lost during the pass (1 s unseen): abort.
- the pass is tried once per ESCAPE.
- a run that opens straight away: no pass (today's behaviour unchanged - the existing ESCAPE tests pass as they are).
`test_person.py`: `velocity` of a spot moving 0.2 m/s along x reads ~(0.2, 0) after 0.6 s; `None` with two spots; a
still person reads under 0.05 m/s with the distance noise of `sigma_m`.
(No sim case: the sim has no person - the game skills' own harness, `play` in `test_game_skills.py`, is where
ESCAPE is simulated.) LLD §33 approved by the owner 2026-12-23 ("yes").

### 33.7 As built (Plan G5, 2026-12-24, branch `plan-g5-escape-pass`)

- **Files.** `domain/person.py`: `PersonWatch.velocity(now_us)` (a least-squares line through the spots of the last
  0.6 s, at least 3 spots over 0.3 s; the spots are pessimistic, so a person coming reads at once and one going a
  little late). `domain/drive/skill.py`: `SkillInput.person_vel`. `app/world.py` fills it.
  `domain/drive/game_skills.py`: `PassPlan`, `pass_plan()`, `OrbitSkill`, and in `EscapeSkill` the `pass` state
  (`_pass_plan`, `_opens`, `_to_pass`, `_passing`, `_pass_aborted`); the search ends "no way past" after an abort.
- **Gains:** `PASS_K_R` 60 °/s per metre of radius error, `PASS_K_B` 1 °/s per degree off abeam (the abeam bearing from
  the tank's centre, §33.8); the turn capped at `PASS_W_MAX` 40°/s. (The first build's "92-103° while the tank drives
  the arc" described a straight line - the arc could not be driven at `v_min`; §33.8.)
- **Tests:** `test_person_watch.py` 5 (velocity along x, three spots over 0.3 s, a still jittering person under
  0.05 m/s, old spots forgotten, no pose no velocity), `test_person_world.py` 1, `test_game_skills.py` 9 for
  `pass_plan` (the 50 cm radius, it grows with speed, too fast, too wide, counter-clockwise first, the other way when
  one is blocked, never across a known box, the first open exit, no exit) and 13 for the pass (cornered goes round,
  them abeam, pass → run → search, no room, too near, a fast crawler, one stepping into the arc - aborted once, never
  under 40 cm -, lost stops driving; `OrbitSkill` forward abeam, aborts ahead / too near / closing, done once round).
  With the pass switched off the five pass tests fail and the guards pass. All earlier ESCAPE tests unchanged.
- **Rulings while building:** side +1 is counter-clockwise round the person (them on the tank's left; the tank goes
  to its right first); an exit's run check tries one length, min(`run_m`, 0.50), in each direction (few route plans
  a tick), the real run after the pass tries them all; the orbit circles the person's live spot and counts the
  degrees swept, the run is planned fresh where it stops; the tests make "no run opens" with a wall behind and runs
  straight away only - with the five real directions any open floor beside the tank already gives a sideways run, so
  the pass matters only when every direction within ±80° of away is blocked.
- **For the floor check:** a back-off that ends a few cm from a wall leaves no pass (the arc's first stretch slides
  along it and the body rule refuses it); find a corner where the sides are blocked but room opens beside the person.

### 33.8 Final review corrections (2026-12-24, before merge)

The branch's review found that the orbit as written in §33.2 step 6 cannot be driven, and three more faults; the
owner's choices (A, 50 cm pessimistic, a faster crawler stays and faces, the camera on them) are unchanged.
- **C1 - the pass speed.** At `v_min` (18 cm/s) the inner track would run under its slowest smooth speed
  (`inner_min_cms` 17.7), so the ramp clamps any arc to `r_min_m(18)` = 5.7 m (1.8°/s): the tank drove the tangent
  line, ~25-40 cm outside the arc checked on the map, and every pass beyond ~45° ended lost. Now the pass drives at
  **`v_pass` = the slowest speed whose tightest arc `r_min_m(v)` is at most `PASS_ARC_SPARE` 0.8 x r** (room for the
  corrections): `v = inner_min * R / (R - track/2)` with `R = 0.8 r` - ~22 cm/s at r 0.62 m, ~19 cm/s at 1.5 m -
  never above the game cap (above it, or under `r_floor_m`: no pass). `_closing` predicts at the same speed.
  The turn rate is capped at **`PASS_W_MAX` 40°/s**, under `GATE_DPS` (45), so pictures keep coming while passing.
- **C1 / I3 - the map each tick.** Each tick the command's roll-out (`curves.roll_out`, the ramp's next
  `horizon_s`) must pass the body rule (`Footprint.allowed`) and miss lethal cells (obstacles, outside the play area);
  else abort "no room on the arc" - the live centre moves with the person, so the arc driven is not the arc planned.
- **I1 - the abeam bearing from the centre.** The bearing term used `Sight.bearing` (from the front edge, 13 cm ahead
  of the centre): on a true orbit it reads 90° + atan(0.13 / r), 98-102°, so the term turned the tank in all the way
  round. It is now the bearing from the tank's centre (`Sight.heading(at) - th`), whose abeam is exactly 90°.
- **I2 - noise.** A still person's spot jitters with the range; a fitted speed under **`VEL_FLOOR` 0.10 m/s** counts
  as still in the check, and the "closing in" / "too near" aborts need **`PASS_CONFIRM` 3 ticks in a row** (~0.3 s;
  a real crawler at 0.25 m/s closes ~8 cm in that time, inside the 5 cm + `REACT_S` margins).
- **I4 - a fresh sighting after the turn.** The turn to the tangent skips pictures (`GATE_DPS`); the orbit stands
  still until a sighting newer than the turn's end (at most `LOST_S`, else aborted lost), as FACE's `_turned_at`.
- **`PASS_R_MAX` 1.2 → 1.5 m** (re-graded from the review's minor): a back-off from the 80 cm trigger leaves the tank
  ~1.2-1.25 m from the person's spot, so 1.2 m made the common case "no pass". At 1.5 m a 180° arc is ~4.7 m (~25 s):
  `PASS_MAX_S` 15 → **30 s**.
- Tests added first: the orbit drives 90° at the minimum radius and 150° at 0.9 m with the radius within 3 cm and the
  edge gap never under `PASS_M` - 0.02; with seeded range noise (3 cm) and velocity noise (0.05 m/s) it completes; a
  box on the arc's way aborts "no room on the arc"; it waits for a sighting newer than the turn; a full pass through
  `EscapeSkill` of 75° or more.
- **The exit one step on** (found by the long-pass tests): the first point where a run opens is often at the very end
  of what blocks it, and the run from there was planned but dropped while driving. `pass_plan` now takes the next
  `PASS_STEP_DEG` too when that step is clear and a run opens there as well; the tie between the sides is decided on
  the first open point. Tests: the orbit 90° at the minimum radius and 150° at 0.9 m (radius within 3 cm, the side gap
  never under 48 cm), 6 seeds of 3 cm range and 0.05 m/s velocity noise all complete, a box on the way aborts "no room
  on the arc", a person walking into the arc aborts never under 40 cm, the orbit waits for a sighting after its turn,
  a pass of ~60° through `EscapeSkill`, a back-off from 80 cm still passes, one pass per ESCAPE.

## 34. Talk to it: the program writer (Spec 13; design-notes §264, §312 — approved 2026-12-24; Plan T1)

### 34.1 What changes

A request typed on `/logo` reaches the engine on the AI feed; the engine asks a language model for a Tank Logo program
and sends it back; the page shows it, has the tank check it and runs it (Tank Logo LLD §32). The engine never sends
a program to the tank itself and never drives: the model's only output is text the page shows. The run, the checker
and every safety rule are the tank's, unchanged.

### 34.2 Classes

```mermaid
classDiagram
  class ProgramWriter {
    <<port, domain/talk.py>>
    +write(req: WriteRequest) WriteReply async
  }
  class WriteRequest {
    +text : str
    +base : str or None  (the editor's AI draft now)
    +lib : bool  (logo_lib)
    +history : tuple~Turn~
    +fix : tuple~Diag~ or None
  }
  class Turn { +text : str +program : str or None +say : str }
  class Diag { +line : int +col : int +code : int +msg : str }
  class WriteReply {
    <<Program | Cannot | Failed>>
  }
  class Program { +program : str +say : str +usage : Usage }
  class Cannot { +say : str }
  class Failed { +why : str  (no model, timeout, error) }
  class ClaudeWriter {
    <<adapter, adapters/claude_writer.py>>
    +model = "claude-opus-5-5"
    +effort = "low"
    +limit_s = 12
    -client : AsyncAnthropic
    -prompt : LogoPrompt
    +write(req) WriteReply async
  }
  class LogoPrompt {
    <<app/talk_prompt.py, pure>>
    +system(lib) str  (byte-identical per lib: cached)
    -grammar : logo/spec/grammar.md
    -words : logo/spec/words.yaml (library words only with lib)
    -examples : ai-engine/talk/examples.yaml
    -taught : TaughtWords.merged()
  }
  class Talk {
    <<app/talk.py>>
    +HISTORY = 6
    +LIMIT_S = 15
    +on_ask(page, id, text, base, lib) async
    +on_fix(page, id, diags) async
    +on_start_over(page)
    +on_close(page)
    -convs : dict~page, Conversation~
  }
  class Conversation { +turns : deque~Turn~ +pending : int or None +last : WriteRequest or None }
  class FeedServer { +send_to(page, msg) +requests() }
  Talk --> ProgramWriter
  Talk --> Conversation
  Talk --> FeedServer
  ClaudeWriter ..|> ProgramWriter
  ClaudeWriter --> LogoPrompt
  ProgramWriter ..> WriteRequest
  ProgramWriter ..> WriteReply
```

- **`ProgramWriter`** is a port (domain): the tests and the measuring tool use a fake; a local model is a second
  adapter later (Spec 13 §5).
- **`ClaudeWriter`** uses the Anthropic SDK's `AsyncAnthropic` (never the sync client: the engine's loop sends the
  drive frames). One `messages.create` per request: `model` and `output_config.effort` from config; the system prompt
  as one text block with `cache_control` (the fixed part is the bulk; byte-identical per `lib`, so two cache
  entries); the history as alternating user / assistant turns; `output_config.format` a JSON schema
  `{kind: "program"|"cannot", program?: str, say: str}` (`additionalProperties: false`); `max_tokens` 4000 (a program
  is ≤ 8 KB by the tank's check limit); the server-side fallback on (`betas=["server-side-fallback-2026-07-01"]`,
  `fallbacks="default"`, so a classifier decline is retried on another model inside the call); `timeout` and
  `max_retries` 0 (review 2026-12-24, design-notes §313: a second try cannot fit in the 15 s ask). The reply's `stop_reason` is checked first: `refusal` → `Cannot("I can't help
  with that.")`; `max_tokens` → `Failed`; otherwise the text block is parsed and validated (kind, a non-empty
  program for `program`, ≤ 8 KB, `say` ≤ 200 characters) - anything else → `Failed`. SDK errors map to `Failed`
  (`AuthenticationError` / no credentials: "no model set up"; `APITimeoutError` / `APIConnectionError`: "no answer";
  `RateLimitError`: "busy, try again"). No credentials at start: the writer is still made and every ask answers
  `Failed("no model set up")` (the engine runs as before).
- **`LogoPrompt`** builds the system text once per `lib` value, sorted and fixed (no times, no ids - a byte change
  breaks the cache): what the tank is and the child-safety rules in plain words (it drives a small tank on the floor;
  it never asks for a word it was not given; it answers "cannot" for anything off-task or unsafe, with a short
  reason), the grammar, the word list (each word, inputs, what it does - from `words.yaml`; library-only words only
  with `lib`), the taught thing words (names a `FIND` may use; already sent to the tank, nothing personal), and the
  examples. The reply's shape is described in words too.
- **`ai-engine/talk/examples.yaml`** - 15-25 `{ask, program, say}` (and a few `{ask, cannot, say}`), seeded from the
  built-in lessons and examples (`firmware/esp32/src/logo/program_names.cpp`) and the floor runs' programs; a test
  runs every example program through the tank's checker (`cq-logo-run --check`, §34.6).
- **`Talk`** keeps one `Conversation` per page connection (the last `HISTORY` turns; ends when the page closes or on
  `start_over`). One ask in flight per page: a second while one is pending answers `failed` "still thinking". Each
  ask runs as a task under `LIMIT_S` (15 s, the ask and its fix counted separately); the answer goes back only to the
  page that asked. A `fix` re-sends the last request with the checker's diags, once per ask (a second `fix` for the
  same id answers `failed` "already fixed once").

### 34.3 The feed's messages

| Direction | Message | When |
|---|---|---|
| page → engine | `{"t":"ask","id":n,"text":s,"base":s?,"lib":b}` | the Ask button; `base` the AI draft's text when the editor holds it |
| page → engine | `{"t":"fix","id":n,"diags":[{"line","col","code","msg"}]}` | the AI draft's check failed (first time only) |
| page → engine | `{"t":"start_over"}` | "start over" |
| engine → page | `{"t":"answer","id":n,"program":s,"say":s}` | a program |
| engine → page | `{"t":"cannot","id":n,"say":s}` | no program, a reason |
| engine → page | `{"t":"ask_failed","id":n,"why":s}` | no model, no answer in time, busy, a bad reply |

Text limits: `text` ≤ 500 characters, `base` ≤ 8 KB, `diags` ≤ 20 (longer: refused `ask_failed` "too long").

### 34.4 One ask

```mermaid
sequenceDiagram
  participant P as /logo page
  participant F as FeedServer (8770)
  participant T as Talk
  participant W as ClaudeWriter
  participant M as Claude API
  participant B as bridge (check, run)
  P->>F: ask {id, text, base, lib}
  F->>T: on_ask
  T->>W: write(text, base, lib, history) (task, 15 s)
  W->>M: messages.create (cached system, effort low, JSON schema)
  M-->>W: {kind: program, program, say}
  W-->>T: Program
  T->>F: answer {id, program, say} (this page only)
  F-->>P: answer
  P->>B: POST /logo/check (the AI draft)
  alt check OK
    P->>B: logo_run (as RUN)
  else errors, first time
    P->>F: fix {id, diags}
    F->>T: on_fix -> write(..., fix=diags) -> answer
    P->>B: POST /logo/check again; OK: run, else the errors stay shown, no run
  end
```

### 34.5 Config, records, costs

- `ai-engine/config/talk.yaml`: `model` (default `claude-opus-5-5`), `effort` (`low`), `limit_s` (12, the writer's own
  call; `Talk.LIMIT_S` 15 is the page's promise), `history` (6). Credentials only from the environment (`ant auth
  login` or `ANTHROPIC_API_KEY`); never in config or the repo.
- With `--record`, each ask appends to `talk.jsonl`: time, page, text, base's length, lib, the reply kind, program,
  say, the time to answer, `usage` (input / output / cache read / cache write tokens). Nothing about credentials.
- A new dependency: `anthropic` (the SDK) in `ai-engine/pyproject.toml`.

### 34.6 The measuring tool (Spec 13 §6)

`tools/talk/requests.yaml` - each request with what a right program must do: `words` (must use / must not use),
`ends` (sim end codes), `game` (the checker's game flag), `cannot` (expected no program). `tools/talk/measure.py
--out DIR`: each request through `ClaudeWriter` (real, billed - the owner says when), the program through
`cq-logo-run --check` (the tank's own checker, laptop build) and, when it moves, through the sim (`compare.py`'s case
runner); a table: checked clean (first try / after the fix), right words, sim end as expected, the time to answer,
tokens and cost per request. `cq-logo-run` gains `--check` (print the checker's JSON, exit 0/1) if it has no such
mode yet (plan task).

### 34.7 Tests (to write first)

`test_talk.py` (a fake writer): an ask answers its page only; a second ask while one is pending answers "still
thinking"; the ask's 15 s limit answers `ask_failed`; `start_over` clears the history; the history keeps the last 6
turns; a `fix` re-sends the last request with the diags, once; a page that closes drops its conversation; text over
500 characters is refused. `test_talk_prompt.py`: the system text is byte-identical across two builds; library words
only with `lib`; taught words are listed; every example parses. `test_claude_writer.py` (the SDK client faked at
its `messages.create`): the request carries the cached system block, the effort, the schema, the history in order,
the fallback; `refusal` → Cannot; `max_tokens` → Failed; a reply over 8 KB → Failed; bad JSON → Failed; an
authentication error → Failed "no model set up"; a timeout → Failed "no answer". `test_talk_examples.py`
(skipped without the built runner): every example program checks clean with `cq-logo-run --check`.

### 34.8 As built (Plan T1, 2026-12-24, branch `plan-t1-talk`)

- **Files.** `domain/talk.py` (the types, the `ProgramWriter` port, the limits); `app/talk_prompt.py` (`LogoPrompt`, the
  examples' loader; the taught things last so the prefix stays cached when a word is taught); `talk/examples.yaml`
  (22 examples: 19 programs, 3 cannots, one library example); `adapters/claude_writer.py` (`ClaudeWriter`,
  `TalkConfig`, `config/talk.yaml`); `app/talk.py` (`Talk`); the feed server queues `{"t":"_closed"}` when a page
  goes; `PageHub` routes `ask` / `fix` / `start_over` / `_closed` to `Talk`; `serve.make_talk` builds it from
  `config/talk.yaml` (with or without credentials). The SDK is `anthropic` 2.25.0 (httpx2): `beta.messages.create`
  with `betas` / `fallbacks` / `output_config` / `cache_control` / `timeout` checked by inspection; no credentials
  raise a plain `TypeError` at the call - mapped, with `AuthenticationError` / `PermissionDeniedError` /
  `CredentialsError`, to "no model set up". `cq-logo-run --check FILE [--library on|off] [--things a,b]` plays a
  connected engine (hello, the things list) so engine words check as on a tank with the engine in.
- **Tests.** `test_talk_prompt.py` 7, `test_talk_examples.py` 19 (every example program checks clean with the tank's
  own checker), `test_claude_writer.py` 18 (a fake client: the request's shape, every reply and SDK error),
  `test_talk.py` 15, a feed-server and two serve cases, `test_talk_measure.py` 3; the host runner's
  `test_check_json_is_the_tanks_check_reply`.
- **The measuring tool** `tools/talk/measure.py` with `tools/talk/requests.yaml` (34 requests: moves, shapes, sounds,
  FIND / WANDER / EXPLORE - four of them in the sim -, HOWFAR, the game words, follow-ups, 6 that must be refused or
  must not drive at someone); the real model only with `--billed`.
- **Rulings while building:** the runner's existing `--library` flag; `--check` plays a connected engine; any other
  API status error answers "the model said <status>"; the prompt's things are every word and name of the session's
  names; a game request is judged by its words (the check reply has no game flag); only engine words run in the sim.
- **Final review fixes (2026-12-24):** `Talk` refuses malformed diags and lone surrogates ("a bad request") instead of
  raising; any exception from the writer answers "a bad answer" (never a page left thinking); `PageHub` guards the
  call into `Talk`, so one bad page message cannot end the page-request loop that teach-a-word and names also use;
  `ClaudeWriter` maps any other SDK error (e.g. a reply that does not validate) to "a bad answer". Correction: the
  taught things at the end of the one cached system block do *not* keep the rest cached when a word is taught (a
  block is cached whole) - one cache write per taught word; splitting the block is a deferred minor.

## 35. Review fixes (2026-12-25, design-notes §316; review `docs/reviews/2026-12-25-solid-arch-speed-review.md`)

- **FIND / EXPLORE on the tank:** `WordSession._call` refuses a depth word only when `not map_run.has_depth` (since
  §32 the depth runs in the model process and `MapRun.depth` is always None on `serve`).
- **The game skills on a stale map:** `_Base._clock` takes `SkillClock.seeing(now, inp.map_ok)` like every other
  skill (§30.1): halt at once, `Result.STALE` after 2 s; stale ticks are not unseen time; the active inner skills
  (ESCAPE's watch / run / face / orbit, FOLLOW's route) get the stale ticks with their output dropped, and a run
  starts again from standing.
- **GO THERE spots (§23.4 corrected):** `places.go_spot` uses two exact `cv2.distanceTransform` passes over the
  window (distance to the named block, to the other blocks) and `cv2.connectedComponents` for the block; distances
  that land exactly on the 30 / 45 cm bounds are recomputed with the old pairwise floats, so the spots are identical
  (a test compares 309 cases with the old code). ~1.5 ms where the old code took 36-225 ms. `RoomFeed.tick` is async:
  spots for a new map or name are computed in `asyncio.to_thread` and cached per name and map sent; the tank moving
  only picks the nearest spot again (the 0.2 m recompute is gone).
- **Routes with no way (§27):** `RouteGrid.labels()` keeps the 8-connected parts of the open cells per grid (per cost
  map, `cost.memo`); `route()` returns None at once when neither the goal nor an open cell within `near_m` is in a
  part the start reaches (a closed start joins its open neighbours' parts; borderline cases go to the search).
  `reachable()` reuses the labels. ESCAPE's `pass_plan` on walled-in spots: ~9-16 ms (was up to 1.8 s).

## 36. Speed and the stale timers (2026-12-25, design-notes §317)

Review `docs/reviews/2026-12-25-solid-arch-speed-review.md` P2.3, P2.5, P2.6 and the §316 minor. Supersedes the 80 ms
gap and the polled keep-alive of §17.7 (the table's `MIN_GAP_S` row) and §21.5.

```mermaid
classDiagram
    class FramePacer {
        +rule: PaceRule
        +cmd: Command
        +set(cmd, now)
        +due(now) Command?
        +sent(cmd, now)
        +wait_s(now) float
        +gap_left(now) float
        +drop()
    }
    class PaceRule {
        +keep_s: float
        +hold: bool
    }
    class PacedFrames {
        +pacer: FramePacer
        +drive(cmd)
        +flush()
        +run(stop, go_on)
        +poke()
    }
    class DriveLink
    class LeaseDriver
    PacedFrames --> FramePacer
    FramePacer --> PaceRule
    DriveLink --> PacedFrames : keep 0.2 s, silent when stale
    LeaseDriver --> PacedFrames : keep 0.1 s, STOP frames when stale
```

### 36.1 The seeing (P2.3)
- `depth_tilt_deg`: each row's median by one sort (nan last), not numpy's masked-array `nanmedian`. Same answers
  (a test compares the old function on varied pictures). 7.6 → 2.8 ms a VGA picture.
- The floor depth depends only on the camera's pitch (pan and heading turn the rays about the vertical). It is worked
  out looking along x for the real tilt and cached per real tilt, the 16 most recently used kept (was per pan / tilt /
  fix, oldest out: every new pan missed).
- `LensTables.norms`: the ray lengths once per calibration, read-only.
- `DepthScaler.fit` thins to every 3rd pixel before it masks (the same pixels, the same order).
- A whole `see`: 15.7 → 9.3 ms still, 18.2 → 9.0 ms panning (the test calibration at VGA).

### 36.2 One drive-frame pacer (P2.5)
- `adapters/frame_pacer.py`: `FramePacer` is pure (the caller's clock); `PacedFrames` runs it on the loop.
- A new command goes out at once when `MIN_GAP_S` has passed since the last frame, else exactly at the gap's end:
  `run()` waits on an event that `drive()` / `poke()` set, with the gap or keep-alive as its time-out. No poll.
- `MIN_GAP_S` 50 ms: at most 20 frames a second. The bridge admits 25 drive frames per client in a fixed 1 s window
  (`ws_clients.h`) and 60 messages of any kind; the lease's socket also carries the person stream and camera moves.
  5 spare covers WiFi bunching. One gap for moves and stops.
- Kept: the lease's keep-alive 0.1 s and the drive link's 0.2 s (under the 300 ms deadman); `FRESH_FOR_S` 0.5 s; after
  it the lease sends STOP frames (`hold`) and the link goes silent. Every `drive()` makes a frame due, changed or not.
- Changed: `DriveLink`'s stop after motion keeps the gap too (an id-less nack such as RATE_LIMITED ends its run).
  `LeaseDriver.finish` sends its last v 0 frame after the gap. `drop()`: STOP with nothing waiting (the link's `stop`
  message, the lease's last frame).
- A command 10 ms after a frame: out 82 ms after that frame before, 50 ms now.

### 36.3 The tick gate (P2.6)
- `app/tick_gate.py`: `tick_gate(lock)` acquires `tick_lock` without blocking, polling every 2 ms on the loop.
  Perception and the sim use it (was a copy in each).
- RULEOUT / MISSED, a question's copy of the run's memory (`copy_book`, now async) and the home's prune go through
  it. A slow tick no longer holds the loop; a hung one no longer freezes it.
- The copy stays on the loop: loop code writes the book without the lock (a word's start adds its maybes, telemetry
  sets the origin), so a copy in a thread would race them. `LookedFloor` and `VisitLog` copy as containers (their
  cells and times are plain values): a big book 15-32 → ~0.2 ms.
- `HomeKeeper.save_soon` only asks; its writer task waits at the gate, prunes, builds the home on the loop and saves
  in a thread. `finish` cancels a writer still at the gate.

### 36.4 The game skills' timers count fresh time (§316 minor)
- `SkillClock.fresh_s`: the ticks that could see, summed (a stale gap adds only the tick that ends it, as Sight's
  unseen time). `_Base._fresh()` reads it.
- On it: ESCAPE's start wait, its run tries (`_try_t0`, `_try_s`), FACE's watch (`_t0`) and step looks, FOLLOW's
  `seconds`, the pass's sighting wait (`_t0`, LOST_S - not in the review's list, the same fault) and its length.
- Still on the real time: the inner skills (their own clocks), the camera's travel, and the forward-time count
  (`_run_prev_s`, it mirrors the bridge's R34.17).
- A ~1.2 s camera gap no longer ends ESCAPE no_way, drops a run try or shortens FOLLOW.

### 36.5 Small
- `Places.changed` removed (set, never read).

### 36.6 Deep review fixes (2026-12-25)

- **Messages per second on the lease's socket:** at ~19 pictures a second the drive frames, the person stream and a
  `cam_set` on every tick came to ~57 of the bridge's 60 messages / s per client. `SkillRunner` now sends a camera
  angle only when it changes (rounded to 0.1°) or `CAM_REFRESH_S` 0.5 s after the last (one may be lost).
- **The lease's last frame:** `LeaseDriver.finish()` sends its `v 0` at once and shielded - it runs in the runner's
  `finally`, where the gap's sleep was a cancel point that could lose it.
- **The engine's own stop after motion** waits at most the 50 ms gap (the lease's was up to 45 ms + a 20 ms poll;
  the drive link's went at once). Kept: sending stops inside the gap could pass the bridge's 25 frames / s when a
  skill alternates move and stop on every picture, and a refused frame ends the run. The tank's own STOP paths
  (the button, the obstacle brake, link loss, `{"t":"stop"}`) are untouched.
- **RULEOUT / MISSED** check the run again inside the tick gate: a new run started while one waited is not given the
  old run's spot (answered `stale`).
- **FACE's sweep look** counts its still time (`SWEEP_STILL_S`) in fresh time too; the camera's travel stays real.

## 37. One assembly: `EngineKit` (Spec 14 item 1; design-notes §320 — approved 2026-12-26; Plan K1)

### 37.1 Why

The engine is put together in four roots, each loading calibration, the map settings, the drive limits, the speed
table, the words and the ball list its own way (review `docs/reviews/2026-12-25-solid-arch-speed/engine-app-adapters.md`
F8):

| Root | File | Drift today |
|---|---|---|
| `cq-drive serve` | `app/serve.py` `_build` | loads the speed table and drops it (F3); built the World with `depth=None` (P1.1, fixed in §35) |
| the sim | `app/sim_serve.py` `build_sim` | drops the speed table; empty floor words and sizes; a `_no_depth` stand-in that hid P1.1 |
| `cq-drive find / wander / explore` | `app/drive.py` `run_drive` + `Kit` | its own copy of the same loads |
| `cq-objects --live` | `app/objects.py` `run_live` | default `Limits()`, no ball sizes |

No test builds the serve root, which is how P1.1 shipped. After this section there is one place that loads what the
engine knows and one place that builds a `World`; the roots differ only in their links (bridge or sim, camera or
none, feed or none).

Checked before designing (2026-12-26): `config/drive.yaml` gives the same `Limits` as `Limits()` and the same table as
`SPEED_TABLE`, so moving `cq-objects` onto the kit and handing the loaded table to the words changes no number today;
the sim's pictures go through `ObjectPipeline.on_sim` and `World.on_sim`, which read neither the floor words nor the
ball sizes, so the sim taking the kit's values changes no sim result; `cq-objects` gaining the ball sizes changes
nothing it shows (sizes only feed a find's goal, and the live view has none).

**Correction to Spec 14's wording:** `EngineKit.load(paths, models)` cannot work as written - the picture models are
started from the kit's model path and words, so the kit exists before them. The design is two steps:
`EngineKit.load(paths)` (files only), then `kit.world(has_depth, start)` once the models (or the sim) are up.

### 37.2 Classes

```mermaid
classDiagram
    class KitPaths {
        <<frozen dataclass>>
        +calibration: Path
        +map_config: Path
        +drive: Path
        +balls: Path
        +vocabulary: Path
        +models_dir: Path
        +taught: Path
        +model: Path | None
    }
    class EngineKit {
        <<frozen dataclass>>
        +cal: Calibration
        +cfg: MapConfig
        +lim: Limits
        +table: SpeedTable
        +model: Path
        +vocab: Vocabulary
        +ball_names: list~str~
        +floor: frozenset~str~
        +sizes: dict~str, float~
        +balls: Path
        +load(paths: KitPaths)$ EngineKit
        +names() Names
        +world(has_depth: bool, start: RunStart | None) World
    }
    class RunStart {
        <<frozen dataclass>>
        +kind: Callable | None
        +room: RoomMap | None
        +memory: ThingMemory | None
        +area_m: float | None
        +run_id: str
    }
    class SkillLink {
        +table: SpeedTable
        +drive(id, cmd)
    }
    class DriveKit {
        <<dataclass, app/drive.py, was Kit>>
        +engine: EngineKit
        +models: Models
        +rec: SessionRecorder | None
        +home: tuple | None
        +view: TickView | None
    }
    KitPaths <.. EngineKit : load
    EngineKit ..> World : world()
    EngineKit ..> Names : names()
    RunStart <.. EngineKit : world()
    DriveKit o-- EngineKit
    SkillLink <|-- SimLink
```

- **`KitPaths`** (`app/engine_kit.py`): every file the kit reads; the defaults are `app/paths.py`'s. `model: None`
  means "the detector model and words the engine picks" (`pick_words(vocabulary, models_dir, taught)`, the taught
  words when their model is made, §22.4); a path means "this model with `load_vocabulary(vocabulary)`" (`cq-objects
  --model`).
- **`EngineKit`** (`app/engine_kit.py`): what the engine knows at start, read once. `SpeedTable` is
  `tuple[tuple[float, float], ...]` (named in `adapters/drive_link.py`). `floor` is `floor_classes(vocab, balls)`,
  `sizes` the balls' `ball:<name>` sizes, `balls` the ball file (`start_models` reads it too). **Start values only:** a teach changes the words, the floor and the detector
  through `PageHub.apply_words` as today, and ServeApp keeps reading its live names - the kit is not updated.
- **`names()`** builds `Names(vocab, ball_names)` each call (a method, so a kit made with `dataclasses.replace(...,
  vocab=...)` never carries stale names).
- **`world(has_depth, start=None)`** is the one `World(...)` in `src/`, always with depth outside the World
  (`depth=None, depth_elsewhere=has_depth`):
  - live roots: `world(models.has_depth, start)` - depth in the model process (§32);
  - the sim: `world(True)` - the sim's marks come from the room and FIND / EXPLORE go through the same `has_depth`
    check as on the tank. `_no_depth` is deleted.
  - Unit tests that need a local depth function keep building `World` directly from fixtures.
- **`floor_classes` and `detector_words`** move from `app/objects.py` into `app/engine_kit.py` (`objects.py` imports
  them from there), so `engine_kit` never imports `objects` and there is one word-picking function.
- **`RunStart`**: what one `cq-drive` run adds (the thing a find seeks, the home's map and memory, `--area`, the run
  id). `serve` and the sim pass none.
- **`SkillLink.table`**: the speed table the words' drive frames use, set before connect like `people`
  (`SkillLink.__init__` already has 4 parameters). Default `SPEED_TABLE`; serve and the sim set `kit.table`. This
  closes F3: re-measuring `speed_table` in `drive.yaml` now reaches FIND, WANDER and the moves.
- **`DriveKit`** (renamed from `drive.Kit`): an `EngineKit` plus what belongs to one run (the models, the recorder,
  the home, the viewer).

Not changed: the seeing lock keeps `MODEL.name` (`SeeingPass(PASS_FILE, MODEL.name, kit.cal.date)`, §28.6); `cq-map`,
`cq-person-test` and `cq-calibrate` load a calibration or map settings but build no `World` and stay as they are;
`World`'s own constructor and every unit test that builds a `World` from fixtures stay.

### 37.3 Start-up (serve; the others alike)

```mermaid
sequenceDiagram
    participant Main as serve.main
    participant Kit as EngineKit
    participant Models as start_models
    participant Build as serve._build
    participant App as ServeApp
    Main->>Kit: load(KitPaths())
    Kit-->>Main: kit (cal, cfg, lim, table, model, vocab, floor, sizes)
    Main->>Models: start_models(kit.model, kit.vocab, balls, depth model)
    Models-->>Main: models (has_depth)
    Main->>Build: _build(..., kit, models)
    Build->>Kit: world(models.has_depth)
    Kit-->>Build: World
    Build->>Build: SkillLink(..., kit.names().wire()); link.table = kit.table
    Build->>App: ServeApp(link, perception, world, kit.names(), ...)
```

| Root | Kit | World | Links |
|---|---|---|---|
| serve | `EngineKit.load(KitPaths())` | `kit.world(models.has_depth)` | `BridgeLink`, `MjpegSource`, `SkillLink(table)`, feed |
| sim | `EngineKit.load(KitPaths())` | `kit.world(True)` | `SimLink(table)`, `SimPerception`, feed if a port |
| cq-drive | `EngineKit.load(KitPaths())` | `kit.world(models.has_depth, RunStart(...))` | `BridgeLink`, `MjpegSource`, `DriveLink(table=kit.table)` |
| cq-objects | `EngineKit.load(KitPaths(calibration=, vocabulary=, balls=, model=))` | `kit.world(models.has_depth)` | `BridgeLink`, `MjpegSource` |

### 37.4 Errors

`EngineKit.load` turns what the loaders raise (`FileNotFoundError`, `ValueError`, `KeyError`) into one `KitError`
that names the file or the missing key, and each root ends a `KitError` with that one line (`SystemExit(str(err))`).
Only the kit's loading raises it, so a `KeyError` or `ValueError` from a bug later in a run still shows its traceback
(final review I1; the first build caught the three raw errors round the whole run). Before Plan K1, `cq-objects` made
all three one line, `serve` and `cq-drive` missed `KeyError`, and `serve --sim` caught none. A missing optional file keeps today's meaning
(no `drive.yaml`: the defaults; no map settings: the defaults).

### 37.5 Tests

- `tests/test_engine_kit.py`: the kit from the real config equals what the loaders give one by one; `world()`'s three
  depth cases; `RunStart` reaches the `World`; `names()` follows `vocab`; a missing calibration raises.
- Each root built for real against the `FakeBridge` with a fake `Models` (`LocalModels`): serve (FIND refused `stale`
  without depth), the sim, `cq-drive`'s `run_drive` and session, `cq-objects`' live view - the World's `has_depth`,
  `lim` and the link's table come from the kit; a teach after start uses the new words; a bad config is one line.
- `SkillLink.table`: a non-default table changes the `skill_drive` speed.
- One source check: in `src/`, `World(` is called only in `app/engine_kit.py` (not `YoloWorld`, `SimWorld`,
  `RoomWorld`).

### 37.6 As built (Plan K1, 2026-12-26)

- `app/engine_kit.py`: `KitPaths`, `EngineKit` (`load`, `names`, `world`), `RunStart`, and `detector_words` /
  `floor_classes` (moved from `app/objects.py`, which re-exports them). `SpeedTable` lives in `adapters/drive_link.py`;
  `SkillLink.table` (default `SPEED_TABLE`) feeds `skill_drive` - serve and the sim set it from the kit (F3).
- `drive.Kit` became `DriveKit(engine, models, rec, home, view)`; `objects.run_live(host, kit, depth_model)` (was 7
  parameters - its size-check exception is gone). `sim_serve._no_depth` is deleted: the sim's World is
  `kit.world(True)`.
- Every root reads the config first and ends a bad one with one line: `EngineKit.load` raises `KitError` (§37.4) and
  each root catches only that, round the load (serve, cq-objects) or the run (cq-drive, the sim - only the load
  raises it). The other catches are as before Plan K1.
- Rulings while building:
  - The serve-root tests run `serve._build` for real against the FakeBridge but put the tests' `FakePerception` in
    place of `perception.Perception` (the real one dials the tank's fixed ports 80 / 81; `_build` already has 7
    parameters). So the line that wires `Perception` itself is not run by these tests.
  - The bad-config tests also make the model start (serve, cq-drive) or the sim run raise. Without that, the run
    before the change loads the real models or runs the sim for ever instead of failing.
  - cq-objects' replay mode also reads from the kit (one load for both modes). Its live World now takes
    `drive.yaml`'s limits and the balls' sizes instead of `Limits()` / `{}`: equal today, and the sizes feed only a
    goal, which cq-objects has none of.
  - `run_live` closes the models if building the World raises (they leaked before).
  - The sim's World takes the kit's floor words and ball sizes (was `frozenset()` / `{}`). `World.on_sim` never reads
    them; a `tools/sim/compare.py` round on a quiet laptop is still to do.
- Final review (a fresh reviewer, 2026-12-26): OK to merge; one Important finding fixed - the config catches wrapped
  whole runs and hid a bug's traceback (now `KitError`, tests `test_a_bug_in_the_middle_of_a_sim_keeps_its_traceback`,
  `test_a_calibration_of_another_size_raises`, `test_an_unknown_drive_key_raises`). Its minors are listed in
  design-notes §320.
- Tests: 28 new (`tests/test_engine_kit.py` 12, serve 5, cq-drive 4, sim 3, cq-objects 2, `SkillLink` 2) after the
  review fix. First full engine suite 1640 passed, 1 skipped; the 2 failures in that run
  were event-loop timing tests (`test_model_process`, `test_tick_gate`) at load average 29. Run alone, branch and main
  each passed them 5 of 5.

## 38. Pictures and the tick: `TickGate`, `PictureBoard`, one gated picture (Spec 14 item 2; design-notes §321 — approved 2026-12-26; Plan K2)

### 38.1 Why, and what is already done

Spec 14 item 2 (review engine-app F5, F6; system F6): `Perception` and `World` each have several jobs, and the sim
copies their insides. Checked on main (2026-12-26) before designing:

| Finding | State on main | Plan K2 |
|---|---|---|
| F6: code on the loop blocks on `tick_lock` | **Done** (§36.3): every loop-side user waits through `tick_gate()` | The lock becomes private to a `TickGate` object, so a plain `with` on the loop cannot be written again |
| F6: the book copied on the loop (`copy_book`, ~5 ms, 24 ms oversized) | Copy stays on the loop on purpose (§36.3: loop code writes the book unlocked) | **Out of scope** (a runner-published snapshot is its own change) |
| F5: `SimPerception` copies `_guarded` and the `_done/_read/_newest/_new` handshake | Copied line for line | One `PictureBoard`, one `TickGate`, used by both |
| F5: teach passes through Perception (`prepare/switch/discard` only forward to `Models`) | `PageHub.detecting` is the Perception | `PageHub` gets the `Models` port; the sim gives a no-op |
| F5: `ServePerception` has 13 members | `SkillRunner` already reads a narrow `Pictures`; `Asker` a narrow `Clock` | `ServePerception` = `Pictures` + `Clock` + `start/close/listen/guard`; `Clock` is the one place item 6 injects a virtual clock |
| System F6: `on_sim` repeats `on_picture`'s steps | Mostly done: both call `_after_gate` (Plan S1) | One `World.after_gate(GatedPicture)` entry; the sim's map writes move to the sim adapter; `world.py` no longer imports `sim_world` |
| System F6: run-book writes inside `World` | `_into_book`, `_visit`, the looked-floor mark | A `RunBookWriter`; `World` keeps `start_word / end_word / goal / area / input` as its face |

Not in K2: the virtual clock (item 6), PageHub's two-step construction (F9), splitting the goal / cost cache /
person watch out of `World`, and `ObjectPipeline.on_sim` (the pipeline keeps its sim entry - the sim is not wholly
out of the domain). Name clash avoided: "gate" alone is the picture gate (`map_run.gate`); the tick's is always
`TickGate`, and the bridge's clock stays `BridgeClock` (`adapters/bridge_ws.py`).

### 38.2 Classes

```mermaid
classDiagram
    class TickGate {
        -_lock: threading.Lock
        +between() AsyncContextManager  «loop code: polls, never blocks»
        +ticking() ContextManager  «the skill's worker thread»
    }
    class PictureBoard {
        -_done: int
        -_read: int
        -_newest: CameraModel|str|Exception|None
        -_new: asyncio.Event
        -_listeners: list
        +listen(fn)
        +went_in()  «listeners: right after the World took it, before seeing»
        +post(used)  «the reader's picture: after seeing»
        +begin()
        +next_picture(timeout_s) CameraModel|str|None
        +done: int
    }
    class Pictures {
        <<Protocol, runner.py>>
        t0
        begin()
        next_picture(timeout_s)
        state(now)
        failure()
    }
    class Clock {
        <<Protocol, moved asker.py -> runner.py>>
        t0
        bridge_now_s()
    }
    class ServePerception {
        <<Protocol>>
        start(stop)
        close()
        listen(fn)
        guard(gate: TickGate)
    }
    class Perception {
        board: PictureBoard
        gate: TickGate
    }
    class SimPerception {
        board: PictureBoard
        gate: TickGate
    }
    class GatedPicture {
        <<frozen>>
        t_us: int
        used: CameraModel|str
        pan_left_deg: float|None
        person: PersonSight|None  «None: no person update»
        sized: list~Detection~  «[]: no size positions»
    }
    class PersonSight {
        <<frozen>>
        boxes: list~tuple~  «x1, y1, x2, y2»
        cam: CameraModel|tuple~CameraModel,CameraModel~  «a sweep: its two ends»
        taken: XYTh
    }
    class RunBookWriter {
        -book: RunBook
        -lim: Limits
        -_visit_s: float
        +into_book(word, goal, p, now)
        +visit(at, now)
        +looked(taken, pan_left_deg)
    }
    class World {
        +after_gate(g: GatedPicture)
        +on_picture(f, rgb, dets, cam, inv, with_depth)  «builds a GatedPicture»
        +start_word() end_word() goal area input()
    }
    ServePerception --|> Pictures
    ServePerception --|> Clock
    Perception ..|> ServePerception
    SimPerception ..|> ServePerception
    Perception --> PictureBoard
    SimPerception --> PictureBoard
    Perception --> TickGate
    SimPerception --> TickGate
    World --> RunBookWriter
    World ..> GatedPicture
    GatedPicture --> PersonSight
    SimPerception ..> GatedPicture : sim_picture_in(world, pic)
```

- **`TickGate`** (`app/tick_gate.py`): owns the lock. `between()` is today's `tick_gate()` (poll every
  `GUARD_POLL_S`, never block the loop); `ticking()` is the runner thread's plain `with`. Every holder of a raw
  `threading.Lock` today (`ServeApp`, `drive._session`, `SkillRunner`, `WordSession`, `Asker`, `HomeKeeper`,
  `copy_book`, `Perception.guard`, `SimPerception.guard`) takes a `TickGate`. Perception without `guard` keeps a
  private gate of its own (no one ticks: never waits) - the `None` case goes.
- **`PictureBoard`** (`app/picture_board.py`): the reader handshake both loops copy today. Two events stay two
  calls: `went_in()` (the game's person stream sends at once, before seeing - review 2026-12-14 E-E9) and `post(used)`
  (the reader's picture, after seeing). `begin()` keeps its rule (an error before a word is not its error);
  `next_picture` raises a posted error once. The sim never posts an error, so its behaviour is today's.
- **Teach:** `PageHub(..., detecting: Detecting)` gets the `Models` (serve, which `Models` already satisfies) or a
  `NoTeach` no-op (the sim). `prepare / switch / discard` leave `Perception`, `SimPerception` and `ServePerception`;
  `ServeApp` takes `models: Detecting` (keyword) and hands it to `PageHub`.
- **`ServePerception`** composes `Pictures` and `Clock` (both already narrow ports) plus `start / close / listen /
  guard`. `SimPerception.state` stays "waiting until the first picture, then fresh" (no staleness rule in the sim).
- **`GatedPicture` / `PersonSight`** (`app/world.py`): one entry, `World.after_gate(g)`: `_after_gate`'s work, then
  `_by_size` (`size_positions(g.sized, ...)` when used, else `{}`), then the person update when `g.person` is not
  None. `on_picture` builds it from the real gate (turning: the gyro's rough camera; camera moving: the sweep's two
  ends, taken from the second; used: the picture's camera). The sim adapter `sim_picture_in(world, pic)` (`app/sim_serve.py`) does the sim's map
  writes (`p.on_sim`, `pan_servo_deg`, sonar, body, marks, `book.on_pose`, counters) exactly as `on_sim` does today,
  then `world.after_gate(GatedPicture(pic.t_us, used, pic.pan_left_deg, person, []))` with `person` only for a used
  picture (today the sim updates the person only then, with no boxes).
- **`RunBookWriter`** (`app/book_writer.py`): `_into_book`, `_visit` (and its `_visit_s`) and the looked-floor mark,
  called from `World._after_gate`. It holds the `RunBook` (never replaced: `RunBook.start` resets it) and the
  limits; the pipeline, the goal, the time and the pose are passed per call (`World.around` swaps `map_run`,
  `skill_clock` is set later). The two clock fallbacks stay: no clock - `visit` skips; `into_book` uses 0.0.

### 38.3 A picture, real and simulated

```mermaid
sequenceDiagram
    participant Loop as Perception._picture / SimPerception._ticks
    participant G as TickGate
    participant W as World
    participant B as PictureBoard
    participant R as SkillRunner (worker thread)
    R->>G: ticking() - skill.tick()
    Loop->>G: between() (polls while R ticks)
    alt real picture
        Loop->>W: on_picture(f, rgb, dets, cam) - map_run.gate, then after_gate(GatedPicture)
    else simulated picture
        Loop->>W: sim_picture_in(world, pic) - the sim's map writes, then after_gate(GatedPicture)
    end
    Loop->>G: release
    Loop->>B: went_in() - listeners (the person stream)
    opt real, used, depth ran
        Loop->>Loop: see off the loop, then between(): apply
    end
    Loop->>B: post(used)
    R->>B: next_picture(tick_s)
```

### 38.4 Errors

No new error paths. `PictureBoard.next_picture` raises a posted picture error once, as `Perception` does today. A
`TickGate.between()` waiting on a hung tick keeps today's behaviour (the home's last save does not wait for it -
`test_the_last_save_does_not_wait_for_a_hung_tick`).

### 38.5 Tests

- **Written first, passing on the base commit:** a pin of the sim path (`tests/test_sim_pin.py`): a scripted
  `SimWorld` run (`set_cmd` / `set_cam` at given times, `step(t)` with explicit times - `SimWorld` reads no clock)
  into a `World`, covering used, turning and camera-moving pictures, between words and during a word. It records the
  run book (maybes, glimpses, visits, looked cells, outside), the recent sightings, the room's low / high / seen
  sums, `_person_us`, the person estimate and `input()`'s fix. The same numbers must hold after every task: the
  merge gate for "the sim's results are unchanged", independent of laptop load.
- `TickGate`: `ticking()` in a thread holds `between()` off without blocking the loop; the existing
  `tests/test_tick_gate.py` cases move to the class.
- `PictureBoard`: one reader; a picture finished since the last call counts; `begin` drops an earlier error; an error
  raises once; `went_in` calls listeners without waking the reader.
- Teach: `PageHub` prepares, switches and discards on the `Models` it was given; the sim's teach completes with the
  no-op.
- `after_gate`: a sim picture that is turning or camera moving leaves the person estimate untouched; a real turning
  picture with a person box updates it from the gyro's camera.
- `RunBookWriter`: between words a glimpse and a maybe go into the book, during a word not; a visit once every
  `VISIT_EVERY_S`, none without a clock; a looked cell only for a still, used picture.
- One-place checks: no file under `src/conqueror_ai/app/` but `tick_gate.py` creates a `threading.Lock` (today
  `serve.py` and `drive.py` do; `domain/camera.py`'s own lock is not the tick's); `world.py` does not import
  `domain.sim_world`.

### 38.6 As built (Plan K2, 2026-12-26)

Built as designed, on `plan-k2-pictures-and-tick`. Where it differs from §38.2 / the plan:

- **`TickGate`**: tests look inside it through `tests/gates.py` (`held`, `take`, `let_go` on the private lock)
  rather than a `held()` method on the class - no test-only code in the engine. `SkillRunner` without a gate
  makes its own (no `None` case left).
- **`PictureBoard`**: as designed; a sixth test pins Perception's rule that a picture since `begin` still
  counts for the reader's first call.
- **Teach**: `ServeApp`'s `models` is a **required** keyword - a forgotten one would make the tank's teach a
  silent no-op. `Clock` (moved to `app/runner.py`) has `t0` as a read-only property, like `Pictures`, so
  `ServePerception` can extend both. The sim's teach test passed before the change (the sim's teach was
  already a no-op) and is kept as the guard.
- **`after_gate`**: `on_picture` works out the person's camera (`_person_sight`) before the after-gate work
  instead of after it; the after-gate work reads no state the gate's turning / sweep cameras depend on, and
  `tests/test_person_world.py` (turning, sweeping, the pose at capture) runs unchanged - so no new real
  turning-picture test was added.
- **`RunBookWriter`** reads the pipeline through a narrow `Sightings` port (fresh, maybes, glimpses, objects).
  `maybes_of` and `VISIT_EVERY_S` moved into `app/book_writer.py` (no import cycle; `world.maybes_of` still
  works). `into_book` is split (`_tracked_outside`) to stay under complexity 10, so world.py's `_into_book`
  allow-list entry went with it.
- **The pin** (`tests/test_sim_pin.py`): 29 used, 8 camera-moving and 3 turning pictures; AREA set at step 20 so
  the run covers maybes inside it and a sighting outside. Its numbers are unchanged after every task.
- **Final review (fresh reviewer, 2026-12-26):** ready to merge, nothing Critical or Important in the code;
  every Review Focus item checked. Fixed: the sim person test could not fail (its run ended on a used picture);
  it now ends each phase on turning / camera-moving pictures, shown failing against a mutated adapter. Deferred
  minors: the sim pin's `person_us` is its last (used) picture; no Perception-level test that the listeners fire
  before seeing (a gap from before K2); the writer holds `world.book` (correct while the book is never replaced);
  a broken gate invariant in `camera_turning` now skips that picture's after-gate work; the tick-gate book-copy
  test flaked twice in eight runs at load 15 (its 30 ms bound, the copy on the loop - unchanged by K2).

## 39. ESCAPE in phases (Spec 14 item 3; design-notes §322 — approved 2026-12-26; Plan K3)

### 39.1 Why, and what changes

Review engine-domain A2: `EscapeSkill` (`domain/drive/game_skills.py:633-976`) is a string state machine with
about 25 fields, each valid in one phase; seven `raise Broken("... unset")` guards show it. ESCAPE is the game
word that drives the tank away from a person, so it is the one most worth being easy to read and check.

| Today | Plan K3 |
|---|---|
| `self.state` a raw string (`"start"`, `"watch"`, `"back"`, `"turn"`, `"run"`, `"pass"`, `"search"`) and an `if` ladder in `tick` | An `EscapePhase` StrEnum in `phases.py` (**the same strings**: the logs, `decisions.jsonl`, the replay and the tests read them) and one phase object at a time: `tick` asks it |
| ~25 fields on the skill, most `None` outside one phase | Each phase owns its fields (`Watch`, `Back`, `RunTry`, `Pass`, `Search`); what lasts across phases is one `Runs` record |
| The Broken guards for unset fields | Gone: a phase's fields exist from its construction |
| ESCAPE in the 1053-line `game_skills.py` | `domain/drive/escape.py` (`EscapeSkill`, its phases, `Runs`); `game_skills.py` keeps `_Base`, FACE, ORBIT, FOLLOW, `pass_plan` and the constants |
| FACE / ORBIT / FOLLOW states raw strings | `FaceState`, `OrbitState`, `FollowState` StrEnums in `phases.py`, the same strings (item 4's sentences key on them) |

**No behaviour change.** Every decision, its order, every number and every command stay; a same-tick chain
today (backed far enough → the next run try → its first turn command, all in one tick) stays one tick.

**Not in K3 (correction to Spec 14's row):** `RoamSkill`'s mode string (review A5). The review itself advises
against splitting it now: AI engine LLD §31.5 deletes find / wander / explore once the Logo library is
accepted, and SETXY then gets its own small class. Splitting first would be a rewrite for style (Spec 14 §1).

### 39.2 Classes

```mermaid
classDiagram
    class EscapePhase {
        <<StrEnum, phases.py>>
        START WATCH BACK TURN RUN PASS SEARCH DONE FAILED
    }
    class EscapeSkill {
        +run_m: float
        +runs: Runs
        +phase: Step
        +state: EscapePhase|str
        +tick(now_s, inp) SkillOut
        +go(step, now_s, at, inp) SkillOut  «enter a phase and tick it now»
        +near(inp) bool
        +to_back(at) SkillOut
        +start_run(now_s, at, inp) SkillOut
        +to_search(at) SkillOut
        +run_spot(at, inp) option|None
        +pass_plan(at, inp) PassPlan|None
        +behind(at) bool
    }
    class Runs {
        <<dataclass>>
        tried: set
        tries: int
        ran: bool
        fwd_used_s: float
        run_prev_s: float|None
        passed: bool
        pass_failed: bool
    }
    class Step {
        <<Protocol>>
        name: EscapePhase
        tick(esc, now_s, at, inp) SkillOut
        inner() list~Ticks~
    }
    class Start { start_s: float|None }
    class Watch { face: FaceSkill|None }
    class Back { origin: XYTh }
    class RunTry {
        spot: XY
        cam: tuple|None  «the first turn's camera, sent once»
        run: RouteFollower|None  «None while turning»
        try_from: XYTh|None
        try_t0, try_s: float
        try_fwd: bool
    }
    class Pass {
        plan: PassPlan
        pass_th: float|None
        orbit: OrbitSkill|None
    }
    class Search {
        th: float|None
        face: FaceSkill|None
    }
    EscapeSkill --|> _Base
    EscapeSkill --> Runs
    EscapeSkill --> Step
    Start ..|> Step
    Watch ..|> Step
    Back ..|> Step
    RunTry ..|> Step
    Pass ..|> Step
    Search ..|> Step
    Step ..> EscapePhase
```

- **`Step`**: `tick(esc, now_s, at, inp)` holds the code of today's `_watching`, `_back`, `_turning` +
  `_running`, `_passing`, `_search`; `inner()` lists the skill it drives through now (FACE, the route, the
  orbit), so a stale map still reaches it (`_Base._clock`) exactly as today's `_inner`.
- **`RunTry`** is both TURN and RUN: `name` is TURN until its turn is done and its `RouteFollower` made, then
  RUN (the logged state changes when it does today). `_dropped` becomes `RunTry.dropped(esc)`.
- **`EscapeSkill`** keeps the decisions that span phases (near, the next run try, the pass plan, the run spots,
  the "never towards them" check, behind) and the per-tick progress watch. `state` is kept in step with the
  phase (`go` sets both) and set to done / failed by `_Base._end` as today.
- **Four parameters**: today's `_turning(..., cam)` and `_running(..., cam)` have five; the first turn's camera
  becomes `RunTry.cam`, sent with the first command and cleared.

### 39.3 The phases

```mermaid
stateDiagram-v2
    [*] --> START
    START --> WATCH: fresh sighting, farther than ESCAPE_FROM_M
    START --> BACK: fresh sighting, near
    START --> FAILED: none within START_WAIT_S (no_way)
    WATCH --> BACK: near
    WATCH --> FAILED: lost / could not turn
    BACK --> TURN: BACK_OFF_M or a wall (start_run)
    TURN --> RUN: turned to the try's spot
    TURN --> TURN: held (the next option)
    RUN --> TURN: dropped before it counted (the next option)
    RUN --> SEARCH: counted and ended / recovering / late, or forward with them ahead after it counted
    TURN --> PASS: no run opens, pass planned (once, before a run counted)
    TURN --> SEARCH: no run opens, no pass
    PASS --> TURN: round them (tries reset)
    PASS --> SEARCH: aborted (no way past)
    SEARCH --> DONE: faced them after a run
    SEARCH --> FAILED: no run (no_way) / lost
```

(`start_run` decides TURN / PASS / SEARCH; it is reached from BACK, TURN, RUN and PASS as today.)

### 39.4 Errors

None new. `Broken` stays only where it guards something other than a phase's own field (`sight.xy` unset in
the "never towards them" check).

### 39.5 Tests

- **Written first, passing on the base commit:** `tests/test_escape_pin.py` - a trace pin of ESCAPE: for each
  of the existing `test_game_skills.py` scenarios (backing over unknown floor, near, a wall behind, a shorter
  run, three tries then no way, the run's forward time over tries, cornered → the pass, a pass aborted, lost),
  `play()`'s states, commands, cameras, result and detail per tick, as a digest plus the readable phase groups
  and result. The same trace after every task.
- The existing ESCAPE, ORBIT and pass tests (`tests/test_game_skills.py`, 60 of them) run unchanged, bar
  imports and one private read (`skill._tried` → `skill.runs.tried`).
- New: a stale map in each phase reaches the inner skill (`Step.inner()`); every phase cancelled ends with STOP;
  `EscapePhase` / `FaceState` / `OrbitState` / `FollowState` values equal today's strings;
  `escape.py` holds no `raise Broken(".* unset")` for a phase field.

### 39.6 As built (Plan K3, branch `plan-k3-escape-phases`)

- `domain/drive/escape.py`: `Progress` (moved), `Runs` (dataclass), `Step` (an ABC holding the phase's
  `Progress` and a default `inner()`), `Start`, `Watch`, `Back`, **`Turn` and `Run`** (two classes, not one
  `RunTry`: `Run` takes over its `Turn`'s `Progress`, so a try's wall rule spans its turn and its drive as
  before; the try's first camera goes to `Run` when the turn is done at once), `Pass` (`pass_th` always set;
  `orbit is None` marks its first turn), `Search`, `EscapeSkill` (`runs`, `phase`, `go`, `near`, `to_back`,
  `start_run`, `pass_aborted`, `behind`, `to_search`).
- `GameSkill` (was `_Base`), `Ticks`, `wrap_deg` (was `_wrap`) are public: `escape.py` imports them. Its
  helpers the phases call are public too: `halt`, `out`, `end`, `cam_to`, `spin_to`, `fresh`, `pan` (a
  mechanical rename in FACE / ORBIT / FOLLOW).
- Each phase owns its `Progress`: entering BACK, a run try, PASS or SEARCH used to reset the skill's one;
  START never noted it, so WATCH's was fresh too; a try's turn and drive share one (as before). `Step.inner()` gives only the current phase's skill; before, a stale tick also reached
  skills left over from earlier phases (their outputs were dropped and they were never used again).
- `phases.py`: `EscapePhase`, `FaceState`, `OrbitState`, `FollowState` (FOLLOW also holds with `"watch"`).
- The trace pin (`tests/test_escape_pin.py`, 19 scenarios, every tick's state, command, camera pan and the
  sent cameras) passed unchanged after every task; a 1 cm change to `BACK_OFF_M` breaks it. Six ESCAPE tests'
  monkeypatches moved from `game_skills` to `escape`.
- Size check: `escape.py` carries the whole-file entry (503 lines) and `_pass_plan` that came with the code
  from `game_skills.py` (still 672 lines, keeps its own); `_start`, `_running`, `tick` (escape) went - no new
  function entries.
- Final review (fresh reviewer): ready to merge, no behaviour difference found (line-by-line and four
  mutations). Fixed: "the pass once per ESCAPE" had no test that could fail - `test_a_finished_pass_is_never_
  tried_again`. Left: the end messages ("no way past", "no way to run", ...) are not pinned (the pin records
  no detail; checked by reading).

## 40. What `/ai` says, word by word, and typed skill notes (Spec 14 item 4; design-notes §323 — approved 2026-12-27; Plan K4)

### 40.1 Why
- **The sentence is wrong for most words (review engine-domain A1).** `thinking._thought` and `why_lines`
  switch only on `find` and `setxy`. Every other word falls into "I'm exploring the room." with purpose "I want
  to explore the room.": FACE, ESCAPE and FOLLOW, which a child plays with, and WANDER plus the moves GOTO /
  GOTO_NEAR / GOTO_FOR / APPROACH / SPIN / LOOKSTILL / CHECK, which the Logo programs and the library use.
- **`Skill.debug()` is an untyped dict with four readers (A3).** `room_feed`, `map_view`, `thinking` and the
  decisions log read keys by string; a renamed key silently blanks the ROOM tab or Why? and pyright cannot see it.
- **The page's second line is wrong too.** `ai.html` shows "Looking for: X" when the status has a word, else
  "Ready for a job" - also while a game or WANDER is driving.

### 40.2 What changes
1. **One table, `WORD_TALK`, in `domain/thinking.py`:** word → `WordTalk(purpose, run, phases, process, spent)`.
   `run` is the default `Say(state, mood, sentence)`; `phases` overrides it per state word; `process` is the
   Why? middle line per state word; `spent` the third line. An unknown word gets `BUSY` ("I'm busy.", purpose
   "I'm doing what you asked."), never "exploring". FIND keeps its own code (candidates, "maybes"); its
   sentences and lines are pinned unchanged, as are EXPLORE's, SETXY's and the RECOVER line.
2. **One source for the phase:** the sentence and Why? both use the runner's `state` (`skill.state`, which the
   feed already gets on every tick). Today Why? read `debug["state"]`, which for GOTO / APPROACH could differ
   (the follower's phase without the `ended` word).
3. **`SkillNotes`** (`domain/drive/notes.py`), a frozen slotted dataclass: the fields with readers typed -
   `dest`, `route`, `pending`, `ruled_out`, `check`, `looked`, `target` - and `extra: Mapping[str, object]` for
   the keys only the log reads (`ran`, `person`, `unseen_s`, `deg`, `turned`, `hits`, `found`, `pan`, `seen`,
   `recovering`, `ended`, `to`, `check_phase`, `second`, `route_len`, `state`). `Skill.notes() -> SkillNotes`
   replaces `debug()`; `SkillNotes.log() -> dict` is what `decisions.jsonl` writes (no `looked`, as today;
   `None` fields left out - no reader of the log reads `debug`, only people). "No notes yet" is `None`, never an
   empty `SkillNotes` (a dataclass is always truthy: `feed._why` must stay empty before the first tick).
4. **`ai.html`:** the second line says "Looking for: X" with a thing, the health text when not ok, "Ready for a
   job" only when the state is `ready`, else nothing. A bridge flash (already pending) carries it.

### 40.3 The sentences (moods only from the page's eight faces: happy excited curious puzzled busy sad tired thinking)

| Word | State words | state / mood | Sentence |
|---|---|---|---|
| find | (unchanged) | | "I'm looking round for the {thing}." etc. |
| explore | any | exploring / curious | "I'm exploring the room." (unchanged) |
| setxy, goto, goto_near, goto_for | any | going / busy | "I'm going there." |
| wander | any | wandering / curious | "I'm wandering about." |
| approach | any | going / busy | "I'm going up to it." |
| spin | any | turning / busy | "I'm turning round." |
| lookstill | any | looking / curious | "I'm having a look." |
| check | any | checking / puzzled | "I'm checking a spot." |
| face | start, look | looking / curious | "Where are you? I'm looking for you." |
| face | watch | watching / happy | "I'm watching you." |
| face | turn | turning / busy | "I'm turning to face you." |
| escape | start, watch | watching / excited | "I'm watching you... come and get me!" |
| escape | back, turn, run | running / excited | "I'm running away!" |
| escape | pass | dodging / excited | "I'm going round you!" |
| escape | search | looking / puzzled | "Where did you go?" |
| follow | start, watch | looking / curious | "I'm looking for you." |
| follow | near | waiting / happy | "You're close - I'm waiting." |
| follow | follow | following / excited | "I'm following you!" |
| any roam / goto | recover | unsticking / puzzled | "Oops - I'm getting myself unstuck." (unchanged) |
| unknown | any | busy / busy | "I'm busy." |

- **Few sentences on purpose:** the page speaks every new sentence (`Sayer`), so ESCAPE's back / turn / run share
  one, and a **finished move** (`WordSpec.move`) keeps its running sentence instead of "Done!" - the library's
  FIND is many short moves and would otherwise chatter "Done!" between them. A failure still speaks.
- **No `{thing}` in the new sentences:** the games and LOOKFOR moves have no word of their own (`_thing_of`
  gives `None`), so a template would say "the thing".
- **Truthful in every moment:** no "I see you" in a phase that does not mean the person is in view. When the
  bridge catches or holds, it ends the lease and the card goes back to "Ready to play!"; the GAMES card says
  "CAUGHT!" / "HOLDING STILL" (unchanged).

Why? lines (purpose / process by state word / spent):
- face: "I want to keep looking at you." / look "I can't see you, so I'm looking round.", watch "I can see you.",
  turn "You moved, so I'm turning to you." / "I've been playing for N s."
- escape: "I want to stay away from you." / watch "I'm waiting for you to come close.", back "You came close, so
  I'm backing away.", turn "I'm turning to run.", run "I'm running where it's open.", pass "There's no room
  behind me, so I'm going round you.", search "I lost you, so I'm looking round." / playing.
- follow: "I want to follow you." / watch "I'm looking for you.", near "You're close enough, so I'm staying
  here.", follow "You moved away, so I'm going after you." / playing.
- wander: "I want to wander about." / today's dest line / "I've been wandering for N s."
- goto*, setxy: "I want to get to the place you gave me." / today's lines / "I've been going for N s."
- approach "I want to get close to it.", spin "I want to turn round.", lookstill "I want to have a look round.",
  check "I want to check a spot." / "I'm thinking where to go next." unless a dest / "I've been going for N s."

### 40.4 Classes

```mermaid
classDiagram
    class Say {
      <<frozen>>
      state: str
      mood: str
      text: str
    }
    class WordTalk {
      <<frozen>>
      purpose: str
      run: Say
      phases: Mapping~str, Say~
      process: Mapping~str, str~
      spent: str
      say(state) Say
    }
    class Thinking {
      update(word, phase, result, thing, battery_low, learning) (Thought, bool)
    }
    class SkillNotes {
      <<frozen, slots>>
      dest: Point | None
      route: list~Point~ | None
      pending: list~Point~
      ruled_out: list~Point~
      check: Point | None
      looked: list~Point~
      target: Point | None
      extra: Mapping~str, object~
      log() dict
    }
    class Skill {
      <<protocol>>
      state: str
      tick(now_s, inp) SkillOut
      cancel() SkillOut
      notes() SkillNotes
    }
    class FeedPublisher {
      tick(now_s, inp, out, state, notes)
    }
    Thinking --> WordTalk : WORD_TALK[word]
    WordTalk --> Say
    Skill --> SkillNotes
    FeedPublisher --> Thinking
    FeedPublisher ..> SkillNotes : why_lines(word, thing, state, notes)
    RoomFeed ..> SkillNotes
    MapView ..> SkillNotes
    DecisionLog ..> SkillNotes : log()
```

### 40.5 One tick to the page

```mermaid
sequenceDiagram
    participant R as SkillRunner
    participant S as Skill
    participant F as FeedPublisher
    participant T as Thinking / WORD_TALK
    participant P as /ai page
    R->>S: tick(now, inp)
    R->>S: state, notes()
    R->>F: tick(now, inp, out, state, notes)
    F->>T: update(word, state, result, thing)
    T-->>F: Thought(state, mood, say)
    F->>P: status {mood, say, state}
    F->>T: why_lines(word, thing, state, notes, pose, elapsed)
    F->>P: why [purpose, process, spent] (when changed)
```

### 40.6 Tests that guard it
- A pin written first on today's code: `_thought` and `why_lines` for find, explore and setxy over every
  `RoamState` / `Phase` and every result, unchanged after every task.
- A pin of each skill family's logged notes (the non-`None` keys and values), unchanged except `looked` (never
  logged) and `None` values (left out).
- Every key of `WORDS` has a `WORD_TALK` row; every non-final `EscapePhase` / `FaceState` / `FollowState`
  member has a sentence and a process line; every mood is one of `ai.html`'s `MOUTH` keys (read from the page).
- No new sentence contains `{thing}`; a finished move says its running sentence; Why? is empty before the first
  tick.

### 40.7 As built (Plan K4, 2026-12-27)
- `domain/thinking.py`: `Say`, `WordTalk` (`purpose`, `run`, `phases`, `process`, `spent`, `keep_when_done`,
  `done`), `WORD_TALK` with §40.3's sentences and lines, `BUSY`. FIND keeps `FIND_SAY` and its maybes line; its
  done sentence is its row's `done` ("I found the {thing}!"). `_ended` and `_route_process` were split out for
  the size check; `why_lines(word, thing, state, notes, pose_xy, elapsed_s)`.
- A move keeps its sentence when done through its row's `keep_when_done`, checked against `WORDS`' `move`
  flag by a test (`test_the_moves_keep_their_sentence_when_done`) - instead of a flag passed through the word
  session, as the plan said.
- CHECK got its own Why? process line, "I'm looking closely at the spot from here." (the old chain would say
  "There might be a thing ... m away", a sentence without a real thing).
- `domain/drive/notes.py`: `SkillNotes`; `Skill.notes()`; `TickSink.tick(..., notes: SkillNotes)` (the runner
  calls its sinks only when it built notes); the feed keeps `SkillNotes | None` (None before the first tick).
  `map_view._points` / `note_points` are gone (typed notes need no shape guessing); `skill_image`'s spots are
  `_marks`.
- `ai.js` `AiCore.whatLine(m)`; `ai.html` calls it.
- Pins: `tests/thinking_pins.py` (648 sentences, 72 Why? cases for FIND / EXPLORE / SETXY, unchanged after every
  task); `tests/notes_pins.py` (each word's logged notes after 15 ticks, from `debug()` on the base).
- **Final review (2026-12-27):** two fixes, each with a test that failed first -
  (I1) a word the bridge ends (caught, held, STOP, deadman) is cancelled before `_run`'s own reset, so `/ai`
  kept the running sentence, Why? and the ROOM tab's notes - `WordSession.drop()` now resets the feed
  (`tests/test_word_end_feed.py`, a real `skill_end` through the serve; the bug predates K4);
  (I2) a game that loses the person said "I lost sight of the thing." - `WordTalk.failed`, the games' "lost" is
  "I lost sight of you.". Left for the owner: what the card says after a program that ends on a move (it keeps
  the move's sentence); minors: FOLLOW `watch` wording, APPROACH's Why? middle line.

## 41. One grid (Spec 14 item 5; design-notes §324 — approved 2026-12-27; Plan K5)

### 41.1 Why (review engine-domain A4)
The same cell maths - a point to its cell, a cell to its centre, the corners, a coarser grid - is written out in
seven modules: `RoomMap` (4 places), `CostMap` (6), `RouteGrid` (2), `trusted._strip`, `places` (3),
`map_view` (2), and four unbounded "key" grids that start at 0 with no half-cell offset (`search_book`'s looked
cells and visit cells, `goals`' visited cells, `sim_world`'s visited cells). A bigger home or a map that moves
with the tank would have to change every copy, and a copy that drifts gives two parts of the engine different
cells for the same point.

### 41.2 What changes
- **`domain/grid.py`:** `Grid` - a frozen value: `n`, `cell_m`, `half_m` (kept as given, so each map keeps
  today's exact float half), and `of(n, cell_m)` with `half_m = n * cell_m / 2`. Methods:
  `cell(x, y) -> (int, int)`, `cells(xy) -> int array (M, 2)` (vectorised), `centre(i, j) -> XY`,
  `centres(ij) -> float array`, `corner(i) -> float` (a cell edge, for both axes), `inside(i, j) -> bool`,
  `coarsen(k) -> Grid` (`n // k`, `cell_m * k`, the same `half_m`).
- **`cell_key(p, size_m) -> (int, int)`:** the key grids (origin 0, no offset) keep their own alignment - lining
  them up with the map's cells would change which cells count as visited or looked at, which is not this plan.
- `RoomMap`, `CostMap`, `RouteGrid` hold a `grid: Grid`; `trusted._strip`, `places`, `map_view` take or build one.
  The public names they have today (`cell_m`, `n`, `half_m`, `CostMap.cell_of`, `CostMap.centre`,
  `RouteGrid.of`, `RouteGrid.centre`) stay as thin delegates, so no caller outside these modules changes.
- **One formula:** `floor((x + half_m) / cell_m)` and `(i + 0.5) * cell_m - half_m`, as `RoomMap`, `CostMap`,
  `RouteGrid` and `trusted` use today. `places` and `map_view` used `floor(x / cell_m + n / 2)` and
  `(i - n / 2 + 0.5) * cell_m`: the same numbers except for a point exactly on a cell edge (about 1 in 25 of 2
  million points aimed at the edges, none off them) and a centre's last float digit. `map_view` only draws;
  `places` decides which blocked cell a tap names and the GO THERE spot - an edge tap may pick the next cell.
- The `trusted.py` docstring nits (review A4): its cells are 5 cm, not 10; it no longer covers ESCAPE's backing.

### 41.3 Classes

```mermaid
classDiagram
    class Grid {
      <<frozen, slots>>
      n: int
      cell_m: float
      half_m: float
      of(n, cell_m)$ Grid
      cell(x, y) (int, int)
      cells(xy) IntArray
      centre(i, j) XY
      centres(ij) FloatArray
      corner(i) float
      inside(i, j) bool
      coarsen(k) Grid
    }
    class RoomMap { grid: Grid }
    class CostMap { grid: Grid; cell_of(x, y); centre(i, j) }
    class RouteGrid { grid: Grid; of(x, y); centre(i, j) }
    RoomMap --> Grid
    CostMap --> Grid
    RouteGrid --> Grid : cost.grid.coarsen(k)
    trusted_strip ..> Grid
    places ..> Grid
    map_view ..> Grid
    note for Grid "cell_key(p, size_m): the origin-0 key grids (looked, visited) keep their alignment"
```

### 41.4 Tests that guard it
- A pin written first on today's code: for 5 000 points (random, plus exact cell edges and the map's own
  edges) the cells and centres from `RoomMap`, `CostMap`, `RouteGrid`, `trusted._strip` and the key grids,
  digested, unchanged after every task; `places` / `map_view` pinned on points off the edges, with the edge
  difference stated in their own test.
- The existing pins (`test_sim_pin`, `test_escape_pin`) and the route, cost-map, places and room-feed tests
  unchanged.
- `Grid` itself: cell / centre round trip, `coarsen` against `RouteGrid`'s today, `inside` at 0 and n.

### 41.5 As built (2026-12-27, Plan K5)
- `domain/grid.py`: `Grid(n, cell_m, half_m)` with `of`, `cell`, `on_map` (the cell or None, one call - the
  lookups made per route step), `floors` (raw cells, vectorised), `cells` (cells with 0 off the map, and the
  on-map mask; a non-number point is off the map, without a cast warning), `centre`, `centres`, `corners` (cell
  edges), `inside`, `coarsen`; `cell_key(p, size_m)` for the origin-0 key grids. (The plan's `cells -> IntArray`
  and `corner(i)` became `cells -> (cells, mask)` plus `floors`, and `corners`: the cost map needs both the
  mask and raw cells.)
- `RoomMap`, `CostMap`, `RouteGrid` (`cost.grid.coarsen(k)`) own a `grid`; `trusted._strip(pose, back_m, lim,
  grid)` (4 parameters: its size exception removed); the map picture and the looked-at / visited keys use it.
- **Ruling: places keeps its own centre rounding.** `places._centres(cells, g)` keeps today's
  `(i - n/2 + 0.5) * cell` floats; places takes only the point -> cell from the grid. A name's point and a GO
  THERE spot are rounded to the cm and cell centres sit on a half cm (-3.0250000000000004 reports -3.03, the
  grid's -3.025 reports -3.02), and a distance exactly on a bound (30 cm) keeps the pairwise floats' rounding.
  With the grid's centres, 15 GO THERE test cases moved - by 1 cm, some by a whole cell - which this plan rules
  out. Cost: a change to the map's origin must touch `places._centres` too (the grid pin and the places tests
  flag it). A block's middle (a mean of those centres, often on a cell corner) takes its cell with the
  same rounding (`_cell_of_mean`): with the grid's, a diagonal block's name point moved up to ~3.5 cm (final
  review; 213 of 480 test placements).
- The one behaviour change, as approved: the map picture draws the tank on the grid's cell when it sits exactly
  on a cell edge (16 of the 161 edges were one cell off); a tap exactly on an edge still names the same block
  (the tap's window is 15 cm wide).
- Guards: `tests/test_grid_pin.py` (16 digests of today's cells and centres over 5 000 points, unchanged; it
  fails when one copy's formula is changed), `tests/test_grid.py` (9), the sim and ESCAPE pins unchanged. Route
  planning time level (best 409 ms new vs 406 ms old on a 60-route, 120 000-lookup benchmark).

## 42. The sim on its own clock (Spec 14 item 6; design-notes §325 — approved 2026-12-27; Plan K6)

### 42.1 Why (review logo-protocol-tools S1, S2)
The sim runs in real time: the engine (`SimClock` = `time.monotonic`, asyncio's sleeps and timeouts) and the
laptop Logo runner (`cq-logo-run`, `steady_clock`, a 2 ms `usleep` loop) both read the laptop's clock, joined by
`host_link.py` over a TCP websocket. A busy laptop ends words 7052 that the tank would not (13 of 42 cases at load
2.4-3.8, design-notes §302), so a round needs an idle laptop, 3 runs per case, a canary process and `stalled`
bookkeeping, and takes 45 min (today's words) to 3 h (both). And `compare.py` reads results by regex from
`engine.log` (S2): a reworded line turns a value into `None`, judged as a pass or a skip.

### 42.2 What changes
- **One owner of time: the engine.** In `--clock virtual` the engine starts `cq-logo-run --step` itself and talks
  to it over the runner's stdin / stdout - no `host_link.py`, no socket. With a socket, "the loop is idle" does not
  mean "no frame is coming", and a virtual `HELLO_WAIT_S` would fire falsely.
- **`VirtualClockLoop`** (`app/virtual_loop.py`): a `SelectorEventLoop` whose `time()` is the virtual clock, with
  a `StepSelector`. asyncio's own `sleep`, `wait_for`, `timeout` and `wait(timeout=)` then run on virtual time with
  no edits. When the loop has nothing ready and would wait, the selector does not wait: it asks the runner to run
  to the next timer's time, at most `STEP_MS` (10 ms) on, and stops early at the runner's first frame for the
  engine. It sets the clock to the time the runner reached, and hands the runner's lines to the link through a
  wake socket. With nothing to wait for and no runner, the clock jumps to the next timer.
- **Worker threads run inline** in virtual mode (an inline default executor): a skill tick, a question's answer
  and the ROOM tab's GO THERE spots (`asyncio.to_thread`) finish before time can move, so the clock never runs on
  while one is still working. `TickGate` is unchanged (its lock is taken and freed inside the one call).
- **The clock seam:** the direct `time.monotonic()` reads on the sim's path read the running loop's clock
  through `app/clock.py` `now_s()` - `asyncio.get_running_loop().time()`, which on the real loop *is*
  `time.monotonic()` (no change on the tank): `lease_driver`, `frame_pacer`, `skill_link`, `runner`,
  `game_serve`, `asker`, `serve` (`skill_clock`, state), `feed`, `home`, `SimClock`. Wall dates stay wall dates
  (the memory's `time.time()`, Talk's records).
- **`RunnerPipe`** (`adapters/runner_pipe.py`): starts the runner with `--step`, refuses a runner that does not
  answer `{"fd":0,"step":1}` at start (a stale `tools/sim/bin/cq-logo-run`), writes the engine's frames as
  `{"fd":1,"text":...}` lines, reads the runner's lines. `SkillLink` gets a `connector` (default: today's
  `websockets.connect`); `--clock virtual` passes a `RunnerPipe` connection with `send` / `recv` / `close`.
- **A wall-clock watchdog:** a runner that has not answered a step within 10 real seconds ends the sim as a
  harness failure (`sim: harness runner_stuck`), never as a 7052.
- **Results as data (S2):** the engine writes `result.json` at the end - the runner's end line (code, seconds,
  line, why), the run's totals (touches, visited) and every word's row (as `sim_result.json` today, including
  words the bridge ends), and `slow_ticks` (below). `compare.py` reads it; a missing value is an `error` case,
  never a pass or a skip.
- **What virtual time cannot catch:** in virtual time the engine's thinking costs nothing, so the sim no longer
  shows a slow tick ending a word 7052 on the tank (the 1.8 s ESCAPE case). Each tick's wall time is measured
  (`time.perf_counter`, measurement only) and `slow_ticks` counts ticks over 100 ms with the longest; `table.md`
  shows them. A 7052 in virtual time is always a real one.
- **`compare.py --clock virtual`** (the new default): one run per case (the same seed gives the same run), cases
  in parallel (`-j`, default the CPU count less one), no canary, no `stalled`. **`--clock real`** keeps today's
  path (host_link, 3 runs, canary) for soak runs and the E2E test.
- Supersedes the sim's real-time rule for the comparison (tools/sim/README "Real time", design-notes §302); the
  real-time path stays.

### 42.3 Classes

```mermaid
classDiagram
    class VirtualClockLoop {
      time() float
      vt: float
    }
    class StepSelector {
      select(timeout) events
      runner: RunnerPipe | None
      watchdog_s: float
    }
    class RunnerPipe {
      start(program, library, stop_cm)
      step_to(ms) list~str~ , reached_ms
      send(text)
      recv() str
      close()
    }
    class SkillLink {
      connector: Callable
    }
    class SimResult {
      end: dict
      totals: dict
      words: list
      slow_ticks: dict
      write(path)
    }
    class clock {
      now_s() float
    }
    VirtualClockLoop --> StepSelector
    StepSelector --> RunnerPipe : step, lines
    SkillLink --> RunnerPipe : connector (virtual)
    SkillRunner ..> clock
    LeaseDriver ..> clock
    FramePacer ..> clock
```

### 42.4 One step

```mermaid
sequenceDiagram
    participant L as VirtualClockLoop
    participant S as StepSelector
    participant R as cq-logo-run --step
    participant K as SkillLink / skills
    K->>L: await sleep / timeout (virtual)
    L->>S: select(timeout = next timer - vt)
    S->>R: {"fd":0,"to_ms": vt + min(timeout, 10 ms)}
    R-->>S: frames for the engine (if any), then {"fd":0,"at_ms": T}
    S->>L: vt = T, wake socket readable
    L->>K: frames delivered, timers due at T fire
    K->>R: drive / cam frames (written at once, stamped T by the runner)
```

### 42.5 Tests that guard it
- **The same case twice, once with the CPU loaded**, gives the same frames and decisions (content, not only the
  verdict; wall-time fields left out).
- **No real clock read in a virtual run:** the engine's modules' `time.monotonic` raises; a run still ends.
- **The deadman in virtual time:** an engine that stops sending gets 7052 at 300 virtual ms.
- **The watchdog:** a runner that never answers ends `runner_stuck`, not 7052.
- **A stale runner** (no `--step`) is refused at start.
- **The real path unchanged:** the existing pacer, lease, link and host_link tests pass without edits.

### 42.6 As built (2026-12-27, branch `plan-k6-sim-clock`)
- **The pieces:** `adapters/clock.py` `now_s()` (in `adapters/`, not `app/`: adapters never import `app/`);
  `adapters/runner_pipe.py` `RunnerPipe` (`for_program`, `start`, `open`, `send`, `step_to`, `close`; a 10 s real
  watchdog on every answer, `RunnerError` for a stale, stuck or gone runner) and `PipeSocket` (what `SkillLink`
  uses of a websocket); `SkillLink.connector` (an attribute, default the websocket; `LinkSocket` is a `Protocol`
  the websocket already fits); `app/virtual_loop.py` `StepSelector`, `VirtualClockLoop`, `FreeStepper`,
  `InlineExecutor`, `run_virtual`; `app/sim_result.py` `SimResult`, `SlowTicks`; `sim_serve.run_sim_virtual`
  (`VirtualCase`); `cq-drive serve --sim ROOM --clock virtual --sim-program FILE [--sim-library on|off]`;
  `tools/sim/compare.py --clock virtual|real -j N` with the case set split out to `tools/sim/sim_cases.py`.
- **Differences from §42.2-§42.4:** no wake socket of our own - the selector runs on the loop's thread, so a frame
  it delivers wakes its reader through `call_soon` (the loop's own self-pipe stays for a real thread's wake-up);
  after the runner's end (or a stuck runner) the loop keeps a free clock (timers still fire, the runner is never
  asked again) and the engine stops 0.5 virtual s later, having read the last frames (a `skill_end`'s why); a word
  still open then gets `ended:run_end`. `run_virtual` builds and closes its loop by hand (`asyncio.run`'s executor
  shutdown waits on a real thread with a 300 s timeout that virtual time reaches at once). The sim is built inside
  the virtual loop (every clock read in a constructor reads the virtual clock). A busy-wait guard: a million waits
  of 0 in a row with the time standing still raise.
- **Slow ticks:** counted by the job's CPU time (`time.thread_time`, >= 100 ms), the wall time beside it - a busy
  laptop that only descheduled the engine is not counted.
- **Wall dates stay:** `time.time()` dates (the memory's `seen_wall_s`, records' `wall`) only order memories within
  a run - ties within one tick keep their order - so the decisions are the same; the determinism test leaves them out.
- **Measured:** a FIND in the open room, 7.1 virtual s in 2.4 s of wall time. `today.yaml --library off -j 4`:
  105 s for the round (load 2.2-4.6; the real-time round was ~45 min on an idle laptop), 41 of 42 as expected,
  0 touches, 0 slow ticks; 2663 virtual s in 401 s of case wall time (~6.6x real time per case). Against the
  real-time round of 2026-12-18 (40 of 42): `boxes-find-s2-t0` now ends 7050 (expected; 7024 then),
  `boxes-explore-s1` 7024 in both. A second round gave all 42 cases the same code, time, touches, cells and edges.
  Not a before / after check of K1-K5: a different clock, so a different run.
- **Found while building:** a `close()` race (the runner exits after its end line between the poll and the kill;
  macOS says EPERM) and a relative `--out` that reached the engine as a relative program path (every case `no
  result` - the missing-value rule caught it); both fixed with tests.
- **Final review (fresh reviewer):** ready after two fixes in `compare.py`'s real-clock path, both with tests that
  failed first - its `--record` folder is now a whole path too (a relative `--out` made every real case `no
  result`), and each row goes to `results.jsonl` as its case ends (a stopped round keeps what finished). Deferred
  minors: a runner that fails at start is not closed; `PipeSocket` is single-use (a reconnect gets a dead socket -
  no case reaches it today); a stale comment in `virtual_loop.py`; one test name promises the canary; `--clock
  virtual` without `--sim` is ignored silently; a real-clock word ended by a lost link has no row (totals right).
