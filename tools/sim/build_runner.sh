#!/usr/bin/env bash
# Builds cq-logo-run, the tank's Logo runner for the laptop (bridge LLD R37.2), into tools/sim/bin/.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
top="$(cd "$here/../.." && pwd)"
pio_bin="$(command -v pio || echo "$HOME/.platformio/penv/bin/pio")"
(cd "$top/firmware/esp32" && "$pio_bin" run -e host_runner -s)
mkdir -p "$here/bin"
cp "$top/firmware/esp32/.pio/build/host_runner/program" "$here/bin/cq-logo-run"
echo "built $here/bin/cq-logo-run"
