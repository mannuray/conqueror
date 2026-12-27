# The sim: the tank's Logo against the engine, on the laptop (Plans S1, K6)

Spec 11 Part 3; bridge LLD R37.2 / R37.6, AI engine LLD §31.4 / §42. Nothing talks to a tank.

## Virtual time (the default, Plan K6)

The engine owns the clock: `cq-drive serve --sim ROOM --clock virtual --sim-program FILE` starts the laptop runner
itself (`cq-logo-run --step`, over its stdin / stdout) and moves its time only when the engine would wait - at most
10 ms a step, stopping at the runner's first frame to the engine. The engine's own thinking takes no virtual time, so
**a run is the same whatever else the laptop is doing**: no idle laptop, one run per case, cases in parallel. The
300 ms lease deadman is the runner's own and still ends a word 7052 when the engine stops sending - in virtual time
such a 7052 is always a real one.

The trade-off: a slow engine tick cannot end a word 7052 here (on the tank it can). Each worker job's CPU time is
measured instead; `result.json`'s `slow_ticks.count` (and the table's `slow`) counts ticks of 100 ms CPU or more.

```bash
./tools/sim/build_runner.sh
printf 'AREA 2\nFIND "ball\n' > /tmp/find.logo
(cd ai-engine && uv run cq-drive serve --sim open --sim-start 0 --sim-thing 0 --seed 0 \
    --clock virtual --sim-program /tmp/find.logo --record /tmp/run1)
cat /tmp/run1/result.json   # end (the runner's end line), every word's row, the totals, the slow ticks
ai-engine/.venv/bin/python tools/sim/compare.py tools/sim/sets/today.yaml --library off -j 4 --out ai-engine/sim/results/<date>-today
```

A missing `result.json` value is an error (`no result`), never a pass. A runner built before Plan K6 is refused
(rebuild it); a runner that does not answer for 10 real seconds ends the case `runner_stuck`.

## Real time (soak runs)

`--clock real` keeps the three processes below - the engine on the laptop's clock, as on the tank:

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

## Real time: run it on an idle laptop

The sim runs in real time against the bridge's 300 ms lease deadman (never raised). A laptop that starves the engine
of CPU ends a word 7052, as it would on the tank. On 2026-12-18 the whole set ended 13 of 42 cases 7052 at load
2.4-3.8 and none at load 1.2-1.7 (design-notes §302): close heavy apps and start at `uptime` load under 2.
`compare.py` runs a canary process beside each case and calls a 7052 `stalled` when the canary woke > 100 ms late.
The end-to-end test runs only with `CQ_SIM_E2E=1`:

```bash
cd ai-engine && CQ_SIM_E2E=1 uv run pytest tests/test_sim_host_link.py -q
```

## The comparison

```bash
ai-engine/.venv/bin/python tools/sim/compare.py tools/sim/sets/today.yaml --library off --clock real --out ai-engine/sim/results/<date>-today
```

In real time: 42 cases (AI engine LLD §31.6.1), about 45 min. `results.jsonl` and `table.md` are kept in git; the per-case folders
(`run.jsonl`, `engine.log`, `canary.log`) stay on the laptop.

### Today's words against the tank's Logo library (Plan S2)

```bash
ai-engine/.venv/bin/python tools/sim/compare.py tools/sim/sets/today.yaml --library both --out ai-engine/sim/results/<date>-library
```

`both` runs each case off (today's engine words) then on (`cq-logo-run --library on`: FIND / WANDER / EXPLORE from
`logo/library/library.logo`), the same seed, about 1.5 h. `table.md` gains a **pass** column (Tank Logo LLD §31.9):
the same result, at most 1.2x today's time, no touch; WANDER visits at least as many cells; EXPLORE leaves no edge
where today's left none. `again` = a laptop stall (7052 `stalled`) on either side: run that case again. A library run
is many engine words: touches and cells are the run's totals (the engine prints `sim: total ...` once a second).

In real time each case and version runs **3 times** by default (`--runs N`, design-notes §307: one run is too noisy to judge), in
`DIR/CASE/VERSION/rK`; the table shows a summary of each side - the most common code, the median time, cells and
edges left, the most touches - and judges those; runs a laptop stall spoiled are left out. A full `both` round is
about 3 h on the Ubuntu laptop. `--runs 1` keeps the old layout.
