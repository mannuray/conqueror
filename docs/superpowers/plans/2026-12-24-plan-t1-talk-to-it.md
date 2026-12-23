# Plan T1 — Talk to it Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A request typed on `/logo` becomes a Tank Logo program written by a language model, shown as the AI draft, checked by the tank and run.

**Architecture:** The engine gains a `ProgramWriter` port with a Claude adapter (async SDK client, cached prompt from `logo/spec/` + curated examples + taught words, a JSON answer shape) and `Talk`, which keeps a conversation per page and answers the AI feed's `ask` / `fix` / `start_over`. The `/logo` page gains `web/ask.js`: the Ask line, the AI draft, the tank's check, one fix, the run. The laptop Logo runner gains `--check` for the measuring tool. Tank firmware, the checker and all safety are unchanged.

**Tech Stack:** Python 3.12 / uv / asyncio / `anthropic` SDK (`ai-engine/`); C++17 host build (`firmware/esp32` env `host_runner`); plain JS + `node --test` (`firmware/esp32/web/`).

**Spec:** `docs/superpowers/specs/2026-12-24-13-talk-to-it-design.md`; LLD: AI engine LLD §34, Tank Logo LLD §32 (approved 2026-12-24).

## Global Constraints

- The model never reaches the tank except as text the page shows; the page runs only a program whose check reply is `ok` for the draft's `prog` number. No new drive path; checker, game mode, envelope, keep-out, STOP unchanged.
- `AsyncAnthropic` only (never the sync client); every call bounded: writer `limit_s` 12 s, `Talk.LIMIT_S` 15 s per ask and per fix.
- Default model `claude-opus-5-5`, effort `low`, from `ai-engine/config/talk.yaml`; credentials only from the environment (`ant auth login` / `ANTHROPIC_API_KEY`), never in config, repo, logs or `talk.jsonl`.
- Nothing but the request, the base program, the history, the diags and the fixed prompt (grammar, words, examples, taught thing words) goes to the model. No pictures, map, homes.
- Text limits: `text` ≤ 500 chars, `base` and program ≤ 8 KB, `say` ≤ 200 chars, `diags` ≤ 20.
- `/logo` gzipped ≤ 38 KB (`LOGO_BUDGET` raised from 35, owner 2026-12-24, reason in `pack_web.py`); `logo.html` ≤ 780 lines.
- No billed model calls in tests; the measuring tool's real run only on the owner's say-so.

## Review Focus

1. A check reply for a different program number (the person typed during the check, or another page) must never start a run (Task 5 `a check reply for another program never runs`).
2. Two asks racing on one page, or answers arriving after the page closed or after "start over", must never land in the editor or run (Task 4 `an answer after start_over is dropped`, Task 5 `a late answer after start over is ignored`).
3. A model reply that is valid JSON but not a usable program (empty, over 8 KB, `kind` program without a program) must become `ask_failed`, not an empty draft (Task 3 tests).
4. The cached system prompt must be byte-identical between calls (no time, order or dict-order drift) or every ask pays full price (Task 2 `the system text is byte-identical`).
5. No credentials, or the SDK not reachable, must leave the engine running and every ask answering "no model set up" (Task 3, Task 4).

---

### Task 1: `cq-logo-run --check`

**Files:** Modify `firmware/esp32/src/host/runner_main.cpp`; Test `firmware/esp32/test/test_host_runner/` (a check case).

**Interfaces:** Produces `cq-logo-run --check FILE` → prints the checker's JSON (the `POST /logo/check` reply shape: `ok`, `prog`, `diags[]`, `words[]`, game flag if present) and exits 0 when `ok`, 1 otherwise; `--lib on|off` as the run mode's switch.

- [ ] Failing host test: a clean program → ok, exit 0; an unknown word → a diag with line/col, exit 1; a library word with `--lib off` → 7070.
- [ ] Run (`cd firmware/esp32 && pio test -e native -f test_host_runner`), expect FAIL.
- [ ] Implement in `runner_main.cpp` using the existing `Checker` and `check_json` writer.
- [ ] Run, expect PASS; `tools/sim/build_runner.sh` builds.
- [ ] Commit `feat(sim): cq-logo-run --check prints the tank's checker reply (Plan T1, AI engine LLD §34.6)`.

### Task 2: The talk types, the prompt and the examples

**Files:** Create `ai-engine/src/conqueror_ai/domain/talk.py` (`WriteRequest`, `Turn`, `Diag`, `Program`, `Cannot`, `Failed`, `Usage`, `WriteReply`, `ProgramWriter` Protocol), `ai-engine/src/conqueror_ai/app/talk_prompt.py` (`LogoPrompt`), `ai-engine/talk/examples.yaml`; Tests `ai-engine/tests/test_talk_prompt.py`, `ai-engine/tests/test_talk_examples.py`.

**Interfaces:** Produces `LogoPrompt(spec_dir: Path, examples: Path, taught: Callable[[], list[str]]).system(lib: bool) -> str`; `load_examples(path) -> list[Example]` (`ask`, `program | None`, `say`).

- [ ] Failing tests: `the system text is byte-identical` (two builds, and two calls); `library words only with lib` (a `library_only` word from `words.yaml` absent with `lib=False`, present with `True`); `taught words are listed`; `every example parses` (15-25 entries, each with `ask` and `say`, a program or `cannot`); `every example program checks clean` (skipped without `tools/sim/bin/cq-logo-run`; `--check`, the lib mode per example).
- [ ] Run, expect FAIL.
- [ ] Implement; write the examples from the lessons / examples in `program_names.cpp` and the floor runs (FIND, WANDER, EXPLORE, a square, GO / HOLD, a game, two follow-ups, three `cannot`s).
- [ ] Run, expect PASS; ruff + pyright.
- [ ] Commit `feat(ai): the talk types, the Logo prompt and its examples (Plan T1, LLD §34.2)`.

### Task 3: `ClaudeWriter`

**Files:** Modify `ai-engine/pyproject.toml` (`anthropic`); Create `ai-engine/src/conqueror_ai/adapters/claude_writer.py`, `ai-engine/config/talk.yaml`; Test `ai-engine/tests/test_claude_writer.py`.

**Interfaces:** Consumes Task 2. Produces `ClaudeWriter(cfg: TalkConfig, prompt: LogoPrompt, client: AsyncAnthropic | None = None)` implementing `ProgramWriter`; `TalkConfig.load(path)` (`model`, `effort`, `limit_s`, `history`).

- [ ] Failing tests (the client faked at `beta.messages.create`): the request carries the system block with `cache_control`, `output_config` `{effort, format: json_schema}`, the history as alternating turns then the request (with `base` and, on a fix, the diags), `fallbacks="default"` + the beta; a good reply → `Program` with usage; `stop_reason` `refusal` → `Cannot("I can't help with that.")`; `max_tokens` → `Failed`; bad JSON / `kind` program with an empty program / over 8 KB / `say` over 200 → `Failed`; `AuthenticationError` and no credentials → `Failed("no model set up")`; `APITimeoutError` → `Failed("no answer")`; `RateLimitError` → `Failed("busy, try again")`.
- [ ] Run, expect FAIL.
- [ ] `uv add anthropic`; implement per LLD §34.2 (verify each SDK call against the claude-api skill's Python docs before writing it).
- [ ] Run, expect PASS; ruff + pyright.
- [ ] Commit `feat(ai): ClaudeWriter - the program writer on the Anthropic SDK (Plan T1, LLD §34.2)`.

### Task 4: `Talk` on the feed

**Files:** Create `ai-engine/src/conqueror_ai/app/talk.py`; Modify the feed server and `serve.py` (the messages of LLD §34.3, routing to `Talk`, `send_to(page, msg)`), the recorder (`talk.jsonl`); Test `ai-engine/tests/test_talk.py`, a feed test in `tests/test_serve.py`.

**Interfaces:** Consumes Tasks 2-3. Produces `Talk(writer: ProgramWriter, send: Callable[[Page, dict], None], rec: Recorder | None)` with `on_ask`, `on_fix`, `on_start_over`, `on_close`.

- [ ] Failing tests (fake writer): an ask answers its page only; a second ask while pending → `ask_failed` "still thinking"; the 15 s limit → `ask_failed` "no answer in time"; `start_over` clears the history and an answer arriving after it is dropped; the history keeps the last 6 turns; a fix re-sends the last request with the diags, once ("already fixed once" the second time); a closed page drops its conversation and its late answer; text over 500 refused; with `--record` a line per ask without credentials; the serve feed routes `ask` / `fix` / `start_over` and the engine starts with no credentials.
- [ ] Run, expect FAIL.
- [ ] Implement; wire in `serve_live` (a `ClaudeWriter` from `config/talk.yaml`).
- [ ] Run, expect PASS; ruff + pyright.
- [ ] Commit `feat(ai): Talk - asks and fixes on the AI feed (Plan T1, LLD §34.3-§34.5)`.

### Task 5: Ask the tank on `/logo`

**Files:** Create `firmware/esp32/web/ask.js`, `firmware/esp32/web/test/ask.test.js`; Modify `firmware/esp32/web/logo.html`, `firmware/esp32/web/logo.js` (the draft hooks), `firmware/esp32/scripts/pack_web.py` (inline `ask.js`, `LOGO_BUDGET` 38 KB with its reason).

**Interfaces:** Consumes the feed messages of Task 4. Produces the page states of Tank Logo LLD §32.2.

- [ ] Failing tests (`node --test`): an answer replaces the draft and checks it; check OK runs it; errors send one fix; errors after the fix show the mistake and do not run; ASK disabled while running and while the feed is closed; start over clears the draft and sends `start_over`; `cannot` shows the reason, no program; a check reply for another program never runs; a late answer after start over is ignored.
- [ ] Run, expect FAIL.
- [ ] Implement; `python3 scripts/pack_web.py` passes the 38 KB budget; `logo.html` ≤ 780 lines.
- [ ] Run, expect PASS (and the page's existing tests).
- [ ] Commit `feat(bridge): Ask the tank on /logo (Plan T1, Tank Logo LLD §32)`.

### Task 6: The measuring tool

**Files:** Create `tools/talk/requests.yaml`, `tools/talk/measure.py`; Test `ai-engine/tests/test_talk_measure.py` (a fake writer, the table's columns).

- [ ] Failing test: with a fake writer and `cq-logo-run --check`, the table lists per request: checked clean (first / after fix), right words, sim end (moving requests), game flag, time, tokens, cost.
- [ ] Implement (30-40 requests per Spec 13 §6; the sim through `compare.py`'s case runner).
- [ ] Run, expect PASS.
- [ ] Commit `feat(tools): the Talk measuring tool (Plan T1, LLD §34.6)`.
- [ ] **Ask the owner** before the real (billed) run; then run it and put the table in `ai-engine/talk/results/`.

### Task 7: Docs and the full suite

- [ ] AI engine LLD §34.8 and Tank Logo LLD §32.5 "as built", design-notes §312 "built", CLAUDE.md.
- [ ] `cd ai-engine && uv run pytest -q -p no:cacheprovider` → all pass; `node --test firmware/esp32/web/test/`; `pio test -e native` for the runner.
- [ ] Commit `docs: Plan T1 as built`.

### Task 8: On the tank (owner)

Flash the bridge with the new `/logo` (OTA; the page only - firmware unchanged otherwise), start `cq-drive serve` with credentials, check the laptop's load and memory (§310). Ask "stand or floor?" first. On the stand: "drive forward 20 cm then turn right" (runs, stops); a mistake fixed; a `cannot`; STOP during a run; the page with the engine off. On the floor: "find the ball", "play the baby game" with an adult (game mode).
