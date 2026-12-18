# The sim: the tank's Logo against the engine, on the laptop (Plan S1)

Spec 11 Part 3; bridge LLD R37.2, AI engine LLD §31.4. Three processes on `127.0.0.1`, nothing talks to a tank:

| Process | What it is |
|---|---|
| `tools/sim/bin/cq-logo-run` | the bridge's own Logo reader, checker, runner, SkillHub and motion layer, built for the laptop (`env:host_runner`), with a laptop Uno (telemetry from the sim, the brake at the stop distance) |
| `tools/sim/host_link.py` | the runner's bridge socket: serves `ws://127.0.0.1:PORT/ws` to one engine, relays frames, keeps `run.jsonl` |
| `cq-drive serve --sim ROOM` | the engine against a simulated room (`ai-engine/sim/rooms/`), its lease deadman on |

## Build the runner

```bash
./tools/sim/build_runner.sh        # pio run -e host_runner, copied to tools/sim/bin/cq-logo-run (git-ignored)
```

## One run

```bash
printf 'AREA 2\nFIND "ball\n' > /tmp/find.logo
ai-engine/.venv/bin/python tools/sim/host_link.py --program /tmp/find.logo --port 8765 --record /tmp/run1 &
(cd ai-engine && uv run cq-drive serve --sim open --sim-start 0 --sim-thing 0 --host 127.0.0.1:8765 --seed 0)
```

`host_link.py` prints the runner's last line, `{"fd":0,"end":{"code":N,"s":S,"line":L}}` (code 0 = finished), and
exits 0; a runner that dies without that line prints `runner_failed` and exits 3. Stop the engine with Ctrl-C.

## Real time: run it on a quiet laptop

The sim runs in real time against the bridge's 300 ms lease deadman (never raised). A laptop that starves the engine
of CPU ends a word 7052, as it would on the tank: on 2026-12-18 a sim step of 2.6 ms took up to 296 ms at load 8.7.
Close heavy apps first; `uptime` well under the core count. The end-to-end test runs only with `CQ_SIM_E2E=1`:

```bash
cd ai-engine && CQ_SIM_E2E=1 uv run pytest tests/test_sim_host_link.py -q
```
