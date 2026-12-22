# Developer machine setup (macOS and Linux)

The implementation plans show macOS commands. This page gives the Linux equivalents. Use the column for your machine.

## 1. Base tools
| Need | macOS | Linux (Debian/Ubuntu) |
|---|---|---|
| Git + C/C++ compiler | `xcode-select --install` | `sudo apt install -y git build-essential` |
| uv (Python 3.12 is installed by uv automatically) | `brew install uv` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` then open a new shell |
| PlatformIO (Plans B, C) | `uv tool install --python 3.12 platformio` | `uv tool install --python 3.12 platformio` |
| esptool (Plan C, ESP32-S3) | `uv tool install --python 3.12 esptool` | `uv tool install --python 3.12 esptool` |
| Claude Code + superpowers plugin | same on both — install Claude Code, then add the superpowers plugin | same |
| GitHub access | SSH key added to GitHub | same (`ssh-keygen -t ed25519`, add the public key to GitHub) |

> `--python 3.12`: without it uv may reuse the system Python (macOS ships 3.9), which the pioarduino ESP32 platform and our build scripts (`datetime.UTC`) do not support. Re-run with `--force` to switch an existing install.

## 1b. After every fresh clone (macOS and Linux)
Run these once in the repo root; the commands are the same on both:
```sh
git config core.hooksPath .githooks   # enables the protocol staleness hook
cd protocol && uv sync                # uv picks Python 3.12 from protocol/.python-version
```
The pre-commit hook (`.githooks/pre-commit` → `scripts/check-protocol.sh`) runs `uv run protogen check` in `protocol/`. It fails the commit if `protocol/defs/*.yaml` changed without regenerating the outputs; fix with `cd protocol && uv run protogen write`. Without `core.hooksPath` the hook never runs. It also runs `scripts/size_check.py` (coding standard §3.1: files ≤ 400 lines, functions ≤ 40 NLOC / complexity ≤ 10; exceptions in `scripts/size_allow.txt`), which needs `uv` (`uvx lizard@1.24.1`).

## 2. Serial ports (Uno and ESP32 over USB)
| | macOS | Linux |
|---|---|---|
| Port names | `/dev/tty.usbserial-*`, `/dev/tty.usbmodem*`, `/dev/tty.wchusbserial*` | `/dev/ttyACM0` (Uno with 16U2), `/dev/ttyUSB0` (CH340: ESP32 board, Uno clones) |
| Permissions | none | `sudo usermod -aG dialout $USER`, then **log out and back in** |
| PlatformIO udev rules | not needed | `curl -fsSL https://raw.githubusercontent.com/platformio/platformio-core/develop/platformio/assets/system/99-platformio-udev.rules \| sudo tee /etc/udev/rules.d/99-platformio-udev.rules && sudo udevadm control --reload-rules && sudo udevadm trigger` |
| List ports | `ls /dev/tty.*` or `pio device list` | `ls /dev/ttyACM* /dev/ttyUSB*` or `pio device list` |
If a plan says `--port /dev/tty.usbserial-XXXX`, use `--port /dev/ttyACM0` (or `/dev/ttyUSB0`) on Linux.

## 3. Finding the WiFi bridge (mDNS)
| | macOS | Linux |
|---|---|---|
| `.local` name resolution | built in | `sudo apt install -y avahi-daemon libnss-mdns` (usually preinstalled on desktop Ubuntu) |
| Browse the bridge service | `dns-sd -B _http._tcp` | `avahi-browse -rt _http._tcp` (package `avahi-utils`) |
| Ping | `ping conqueror-bridge.local` | same |

## 4. Bench tool
Retired 2026-10-18 (design-notes §74); the laptop tools are `tools/smoke/` (`move.py`, `turn.py`, `td_record.py`, `straight_report.py`).

## 4b. AI engine (laptop)
- `cd ai-engine && uv sync` (Python 3.12; macOS on Apple Silicon for the CoreML models later).
- Watch and record the tank (read only, never drives): `uv run cq-record --host 192.168.31.167 [--seconds 60] [--no-view]` — the Rerun viewer opens with the camera and the telemetry; Ctrl-C ends it with a summary. Replay: `uv run cq-replay recordings/<folder>`.
- Recordings show the home: they stay in `ai-engine/recordings/` (git-ignored) on the laptop.
- Tests: `uv run pytest -q && uv run pyright` (a stand-in bridge, no tank needed).

## 4c. The sim: the tank's Logo against the engine, no tank (Plan S1)
- Build the laptop Logo runner once (and after bridge changes): `./tools/sim/build_runner.sh` (PlatformIO,
  `env:host_runner`; it lands in `tools/sim/bin/cq-logo-run`, git-ignored).
- One run, the comparison set, and what the results mean: `tools/sim/README.md`. Everything stays on `127.0.0.1`;
  `cq-drive serve --sim` refuses any other host.
- It runs in real time against the 300 ms lease deadman: close heavy apps first (a starved engine ends a word 7052,
  marked `stalled` in the comparison). The real-time test is opt-in: `CQ_SIM_E2E=1 uv run pytest
  tests/test_sim_host_link.py`.
- **Today's words against the tank's Logo library** (Plan S2): `compare.py ... --library both` (about 1.5-2 h for the
  42 cases both ways; `tools/sim/README.md`). The library runs only from the runner built after a `library.logo`
  change (`build_runner.sh` again).
- **On a quiet Linux machine** (Plan S2 ran it on the Ubuntu 26.04 laptop): clone the branch, `cd ai-engine && uv
  sync`, `uv tool install platformio` (puts `pio` in `~/.local/bin`), `PATH=~/.local/bin:$PATH
  ./tools/sim/build_runner.sh`. GCC 15 is stricter than macOS clang under `-Werror` (`8bec91d` fixed what it found).
  Start the comparison detached (`setsid -f sh -c "... > compare.out 2>&1 < /dev/null"`) so a dropped SSH session
  does not stop it; stop one only by its process ids (a `pkill -f` pattern also matches the shell that runs it).

## 5. Firewall
The laptop connects **out** to the bridge on HTTP 80 / 81 and OTA 3232; no inbound ports are needed. If a strict firewall blocks mDNS, allow UDP 5353 on the local network or connect by IP.

## 6. Working on two machines
- One branch per plan (`plan-a`, `plan-b`, …); merge Plan A to `main` before starting B/C/D.
- The machine physically connected to the tank runs the hardware steps of Plans B and C; Plans A and D (and B's host tests) run anywhere.
