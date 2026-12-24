# Whole-code review against the coding standards (2026-12-24)

Scope: all hand-written code on main `fc6bc56` against `docs/standards/coding-standards.md`: Uno firmware, ESP32
core / app / net / Tank Logo, the web pages, the AI engine (domain, app, adapters), protocol, logo generator, tools,
scripts. Seven read-only reviewers, one per area; the main findings were re-checked by hand.

Automated: ruff, ruff format and pyright strict clean in `ai-engine/`, `protocol/`; `logo/` lint and pyright clean but
**`ruff format --check` fails on 3 files**; `scripts/size_check.py` passes (38 allow-listed Uno functions);
`protogen check` / `logogen check` pass (no generated file edited by hand); web tests 199 pass, protocol 165 pass.

## Safety

No safety feature is weakened anywhere. Checked by reading: only `SafetySupervisor` builds `PwmOutput` (Uno); the
300 ms deadman, telemetry-gap stop, STOP hold and barrier, the game keep-out inside `BodyLink::sendDrive` (both DRIVE
senders pass it), the child-play envelope; FOLLOW ≥ 30 cm, the ESCAPE pass 50 cm checked each tick, skills stop in a
`finally`; drive commands never retried blindly; STOP reachable on every page; no XSS from engine or LLM text; the OTA
password and WiFi passwords never printed; LLM credentials from the environment only.

Small gaps worth fixing:
1. `firmware/esp32/src/logo/vm_ops.cpp:281` writes `e.args[i-1]` for `i = in.n..1` into `Value args[3]`
   (`vm.h:34`) with no bound. Safe today (most inputs 3, `ARC`); a 4-input effect word in `words.yaml` would overrun.
   Fix: `logogen` refuses effect / skill / ask words over `kMaxEffectArgs`, plus a `static_assert`.
2. `net/ota_service.cpp:40` ignores a failed `linkPost(kOtaStart)` (flash goes on without the link task's STOP);
   `net/http_server.cpp:148` drops a page STOP when the queue is full with only a counter. The Uno's link-loss stop and
   deadman are the backstop. Fix: log, retry or abort.

## Rule breaks

- **Parameter count > 4 (§1.3)** everywhere; `size_check.py` doesn't test it. Uno ~10 (`HeadingController::update` 8,
  drifted from its LLD's `HeadingInputs`), ESP32 core 39 (`MotionService::startMove` / `startArc` 8), Logo 20, engine
  domain 53 (`make_input` 15), engine app 55, tools several.
- **Python function size**: no size check for Python. Engine domain 11 functions > 40 lines, 49 over complexity 10;
  app 22 / 39; six app files > 400 lines; `drive/game_skills.py` 1,001 lines with six behaviours in it.
- **Layering (§1.2)**: `domain/sim_world.py:114` reads a file; app modules import concrete adapters outside the
  composition roots (`word_session.py`, `page_hub.py`, `words.py`, …); `adapters/claude_writer.py` imports
  `app.talk_prompt`; ESP32 `net/link_task.cpp` holds `standingStill()` and op builders (should live in controllers).
- **Port size (§1.1 I)**: `ports/motion_store.h` 12 members (holds the game cap and `logo_lib` too); engine
  `Driver` port 6.
- **Swallowed errors (§1.3)**: `app/home.py:162` `except Exception: pass`; ESP32 `body_link.cpp` decode failures
  uncounted; `http_server.cpp:99` `postWsOpen` result ignored; `settings_controller.cpp` dropped `queue_op` feedback;
  `tools/measure/bridge.py:87`; `settings.html:504` empty `.catch`.
- **Plain enums (§2.4)**: ESP32 `acked_ops.h:15`, `wifi_types.h:12,23`.
- **`tools/talk/measure.py`** (before the billed run): `subprocess.run` and `compare.run_case` block inside the async
  `measure()`; a `TimeoutExpired` escapes and loses all rows (written only at the end); temp files never deleted.
- **`claude_writer.py:107`**: `max_retries=1` with a 12 s client timeout inside Talk's 15 s limit - the retry can never
  finish. Fix: `max_retries=0` or a per-try timeout that fits.
- **Tools unchecked**: `tools/sim`, `tools/talk`, `tools/icons`, `scripts/` have no pyright config; `add_icon.py` has
  10 strict errors.

## Minor

Unnamed numbers (Uno obstacle-brake PWM threshold `forward > 10` in `safety_supervisor.cpp:29`, sonar sentinels 65535 /
65534 on the ESP32, error codes 7060-7066 in `game_controller.cpp`, the Logo milli factor 1000 ~40 times, REPEAT /
RANDOM limits copied from `words.yaml`); units only in comments (`PASS_*` constants); missing `VARIANT POINT` markers;
`roam.py:157` unseeded `random.Random()` fallback; 21 runtime `assert`s in skills (gone under `python -O`); stale
`size_allow.txt` entry `lite_frames.cpp:frameUse`; `kChildPlay` hand copy in `game_controller.h:37`; `talk.py:194`
writes talk.jsonl on the event loop.

## Docs that drifted

Standard §2.1 and Uno LLD describe a `test-fakes/` folder that doesn't exist; bridge LLD R15 lists 4 members for
`motion_store.h` and an `app_store.h` that doesn't exist; Tank Logo LLD says "no `virtual`" but `RootVisitor` has one
(allowed: two live implementations); AI engine LLD §7 heading still says pydantic-settings.

## Where the standard and practice differ (decided later, not defects)

The standard (2026-10-10, still "PROPOSED") predates the engine's design. Practice, recorded in the LLDs: dataclass +
YAML config, not pydantic-settings; `print` and `decisions.jsonl`, not structlog; a `Result` enum and the bridge's 70xx
codes, not a `ConquerorError` hierarchy; websockets servers, not FastAPI; ports in `domain/ports.py` and beside their
users; several entry modules as composition roots; tasks kept and cancelled by hand, no `TaskGroup`; §4.5 (React /
MobX) does not apply to the plain-JS tank pages, which follow R31's MVC. §1.3 "lint and format automatic before
commit": the pre-commit hook runs only the generators' checks and the firmware size check - no ruff, pyright or JS lint.
