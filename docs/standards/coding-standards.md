# Conqueror Platform — Coding Standards

Status: **v2, the practised standard** (owner 2026-12-24, design-notes §313) · v1 PROPOSED 2026-10-10
Applies to: `firmware/uno`, `firmware/esp32` (incl. the web pages in `firmware/esp32/web`), `ai-engine`, `protocol`,
`logo`, `tools`, `scripts`; `hub` is parked (design-notes §79) and keeps §4 for when it returns.

v2 brings the standard to what the specs and LLDs decided after v1 (mainly §5, the AI engine) and makes the checks
automatic: where v1 and an approved LLD differ, the LLD's decision is recorded here.

---

## 1. Common rules (all codebases)

### 1.1 SOLID, applied per platform
| Principle | Rule everywhere |
|---|---|
| **S** | One module/class = one reason to change. Files stay small and focused. |
| **O** | Extend by **adding** (new table row, new implementation, new handler), not by editing core logic. Closed sets of variants are allowed at one marked place (`VARIANT POINT`). |
| **L** | Every implementation of a contract honours it fully: units, ranges, timing, failure value. Contracts are written on the interface/port. |
| **I** | Small, role-specific interfaces/ports (1–5 members). No "god" interfaces. |
| **D** | Core/domain code depends on **ports** (abstractions); adapters/drivers implement them; wiring happens only in a **composition root**. No hidden globals/singletons outside it. |

How polymorphism is realised differs by platform (by design):
| Platform | Dependency inversion mechanism |
|---|---|
| Uno | port headers + **link-time** implementation selection; **no `virtual`** |
| ESP32 | same as Uno; `virtual` only when ≥ 2 implementations are active at runtime |
| Hub (TS) | interfaces + constructor injection |
| AI engine (Python) | `typing.Protocol` ports + constructor injection; runtime swapping is a core feature (LLM/perception providers) |

### 1.2 Layering (hexagonal / ports and adapters)
```
composition root  →  application (use cases, orchestration)  →  domain (pure logic)
                                     ↓ ports (interfaces)
                         adapters / drivers (hardware, network, DB, models)
```
- **Domain is pure:** no I/O, no framework, no hardware, no clock — time and I/O come through ports.
- Dependencies point **inward** only.

### 1.3 Shared conventions
- **Protocol single source:** all messages are defined in `protocol/` and generated into each language. **Generated code is never hand-edited.**
- **Units are explicit:** strong types or unit suffixes (`dist_mm`, `yaw_ddeg`, `timeout_ms`, `speed_pct`). No unit-less magic numbers; named constants only.
- **Fail safe:** on doubt or unexpected state, the safe action wins (stop motors, reject command, hold position).
- **Safety by structure:** the paths that can move the tank are few, explicit and reviewed (Uno: only `SafetySupervisor` holds the motor output).
- **Comments explain *why*,** not what. Each public type documents its contract (units, ranges, timing, thread/ISR safety).
- **Function size:** aim ≤ ~40 lines, cyclomatic complexity ≤ 10, ≤ 4 parameters (else a parameter struct/object).
- **Errors are never silently swallowed.** Every caught error is handled, converted, or logged with context.
- **Commits:** Conventional Commits (`feat(uno): …`, `fix(hub): …`, `docs: …`), one logical change per commit.
- **Formatting and linting are automatic** and must pass before commit (configs live in the repo). The pre-commit
  hook (`.githooks/pre-commit`) runs the generators' checks, the size check (§3.1) and, for every Python package with
  staged files, `ruff check`, `ruff format --check` and `pyright` strict. There is no JS linter; the web pages have
  their own tests (`firmware/esp32/web/test`) and size budgets (§4.6).

---

## 2. Firmware — Arduino Uno (`firmware/uno`)

### 2.1 Structure
```
src/main.cpp        composition root: all objects static, wiring, scheduler start
src/app/            scheduler, comms dispatcher, telemetry builder
src/domain/         control, safety, arbitration, primitives, UI catalogues — NO Arduino.h
src/ports/          port headers (yaw_source.h, motor_output.h, encoder.h, clock.h, …)
src/drivers/        port implementations for the Uno (Arduino.h allowed only here)
src/generated/      protocol codec (generated)
(host tests)        firmware/uno/test: the host build compiles domain/ and types/ with test doubles in the tests
```

### 2.2 Polymorphism
- **No `virtual` functions.**
- Closed sets of variants (speed controller modes, primitives) = **enum + switch** in one place marked `// VARIANT POINT`.
- Extensibility through **flash tables** (`PROGMEM`): sounds, LED patterns, IR codes, settings descriptors.
- Templates only for small generic utilities (`Pid<T>`, `RingBuffer<T,N>`, `Filter<T>`).

### 2.3 Memory and real time
- **No heap:** no `new`, `malloc`, Arduino `String`, STL containers. Static allocation, fixed capacities, `constexpr` sizes.
- **No blocking:** no `delay()`, `pulseIn()`, busy-waits > 50 µs. Every task is a non-blocking `update()` called by the scheduler.
- **ISRs:** < 10 µs, capture only (timestamps/counters); shared data `volatile`; multi-byte reads in `ATOMIC_BLOCK`.
- **Time only via the clock port;** wrap-safe comparisons `(now - start) >= interval`.
- **No exceptions, no RTTI.** Results are explicit enums (`enum class Status`).
- Stack depth kept shallow; no recursion. RAM budget tracked in CI/build output; flash/RAM report on every build.

### 2.4 Style and tooling
- C++17 (`-std=gnu++17`), `-Wall -Wextra -Werror`, `-fno-exceptions -fno-rtti`.
- `clang-format` (repo config), `.h`/`.cpp` pairs, `#pragma once`.
- Naming: `PascalCase` types, `camelCase` functions, `snake_case_unit` variables, `kConstant`, `m_member`, ports named for their role (`MotorOutput`, `YawSource`).
- `clang-tidy` + `cppcheck`, curated MISRA-C++-inspired rule set (no full MISRA compliance).
- `enum class` over plain enums; `static_cast` only; no implicit narrowing; `const` by default.

---

## 3. Firmware — ESP32 (`firmware/esp32`)
Same as §2 except:
- `virtual` allowed only where ≥ 2 implementations are active at runtime.
- **FreeRTOS:** tasks communicate via **queues/messages**; shared state has one owner or a mutex; no blocking calls inside high-priority tasks; every task feeds the task watchdog.
- **Allocation at startup only;** none in hot paths (video, control, body link). No Arduino `String` in hot paths; JSON via fixed-capacity documents.
- Domain (arbitration, navigation, auth rules) is pure C++, host-buildable.
- Secrets (key hashes, passwords) never logged.
- **Bridge layout (bridge LLD R15, design-notes §98):** `net/link_task.cpp` is the link task's composition root and loop only — no handler logic. Application logic lives in `app/` controllers that reach the outside through `ports/` (link-time implementations); pure deciders stay in `core/`. **Every new behaviour names its controller in the LLD before it is planned.**

### 3.1 Size check (firmware and Python)
`scripts/size_check.py` runs in the pre-commit hook on `firmware/esp32/src`, `firmware/uno/src` and the hand-written
Python (`ai-engine/src`, `protocol`, `logo/generator`, `tools`, `scripts`; tests and generated code excluded): file ≤
400 lines, function ≤ 40 lines of code, cyclomatic complexity ≤ 10, ≤ 4 parameters (a Python method's `self` / `cls`
not counted). The web pages' own files have line budgets in the same script (§4.6). Exceptions only through
`scripts/size_allow.txt`, each with a reason: `path`, `path:function`, or `path:function@params` for the parameter
count alone. The lists of 2026-10-19 and 2026-12-24 are baselines - what existed that day; a new break fails, and an
entry goes when its code is next reworked. Final reviews report whole-file numbers, not only the diff.

---

## 4. Hub — Node.js + TypeScript (`hub`) — NestJS house standard

**Parked with the hub (design-notes §79).** §4.1-§4.5 apply only when the hub returns; the tank's own web pages
follow §4.6.

### 4.1 Language, framework, tooling
- TypeScript `strict: true`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`. **No `any`** (use `unknown` + narrowing).
- **NestJS on the Fastify adapter**; Nest DI for constructor injection (no service locator); modules per domain area.
- Frozen stack: hub spec §11 (Node 24 LTS, pnpm workspace, Drizzle + SQLite, `ws`, secure-session + argon2, Vite + React 19 + MobX MVVM).
- ESLint (typescript-eslint strict + `no-floating-promises`) + Prettier.
- Layers inside each module: `domain/` (pure), `application/` (services/use cases), `adapters/` (tank WS client, SQLite, ffmpeg, mDNS), controllers/gateways at the edge; `main.ts` bootstraps.

### 4.2 API shape
- Global prefix `api/v1`, Helmet, compression, CORS allowlist, Swagger in non-production only, graceful shutdown hooks.
- **Validation:** zod schemas **generated from `protocol/`**, used as DTOs via `nestjs-zod` + global `ZodValidationPipe` (unknown fields rejected, query coercion). Hub-only DTOs are hand-written zod in the module's `dto.ts`.
- Resource-named controllers, class-level guards, path-segment nesting, inline parse pipes, `@CurrentUser()`.
- **Success envelope** via global `TransformInterceptor`: `{success:true, data, requestId, timestamp}`; page pagination `{page, limit, total, totalPages}` for small lists, cursor pagination `{limit, nextCursor}` for time-series. Pass-through: 204, health, metrics, WS, video, downloads.
- `ETag`/`If-Match` on editable resources; `Idempotency-Key` on action POSTs; 202 + operation resource for long-running work.
- Details: hub spec §7.

### 4.3 Error handling
- `BusinessException` hierarchy (category subclasses fix HTTP status + `isOperational`); adapters wrap foreign errors with `cause`; non-business errors → `InternalError` (non-operational).
- **Error registry** in `protocol/errors`: numeric **`code`** (e.g. `TANK_2003`, domain ranges, never reused) + symbolic **`reason`** (e.g. `TANK_OFFLINE`); generator enforces uniqueness and ranges.
- **Global exception filter** (HTTP + WS) → `{success:false, error:{code, reason, message, requestId, timestamp, path, details, validationErrors, stack(non-prod)}}`; logs operational at `warn`, non-operational at `error`; records on the active OTel span.
- Every external call has a timeout; reconnects use exponential backoff with jitter.
- **Never block the tank link:** latest-value telemetry buffers per client; STOP bypasses queues.
- Details: hub spec §8.

### 4.4 Logging and observability
- `nestjs-pino`; correlation ID from OTel trace → `X-Request-ID` headers → UUID, in AsyncLocalStorage; enriched with `userRole` + `tankId` after guards so every line carries them; forwarded as the tank command `id`.
- Redaction of passwords, keys, cookies, `Authorization`, API keys. JSON + rotated files in prod, pretty in dev. Health/metrics excluded from request lines; telemetry never logged.
- OpenTelemetry first-import; OTLP export no-op unless configured; **Prometheus `/metrics` on by default**; automatic HTTP/WS/DB instrumentation; typed `MetricsService.trackX()` business metrics with cardinality-safe buckets; Terminus `/health`, `/health/live`, `/health/ready`.
- Details: hub spec §9–§10.

### 4.5 Frontend (`hub/apps/web`) — React + MVVM (MobX)
- **Model / ViewModel / View separation is mandatory:**
  - Views are `observer` components with **no business logic and no data fetching**; they render ViewModel state and call ViewModel methods.
  - ViewModels are **MobX classes** (`makeAutoObservable`), contain **no JSX**, never call `fetch`/WS directly — Model services are **injected via the constructor**.
  - Models (API client, `TankLink` WS service, repositories) contain all I/O and no UI state.
- **Composition root:** one `createAppContainer()` wires Models and ViewModel factories; provided to React through a context; screens obtain their VM via `useViewModel(factory)`, which **disposes** it (reactions, subscriptions) on unmount.
- MobX strict mode (`enforceActions: "always"`); state changes only inside actions; derived values as `computed`, never duplicated state.
- **High-rate telemetry:** WS updates are applied in batched `runInAction` at ≤ 20 Hz; only fine-grained observers re-render (gauges, charts) — no whole-page re-renders.
- Components small and presentational; shared primitives in `packages/ui-kit` (shadcn/ui based).
- Forms: react-hook-form + generated zod schemas (same validation as the API).
- API errors surface as typed `ApiError { code, reason, message, details, validationErrors }` from the error envelope; VMs map `reason` to user messages — never parse message strings.
- Strict TypeScript, ESLint (react-hooks, jsx-a11y), Prettier; accessible components (keyboard + screen reader) by default.

### 4.6 The tank's web pages (`firmware/esp32/web`)
- Plain JavaScript, HTML and CSS served by the bridge from flash; no framework, no build step beyond packing
  (`firmware/esp32/scripts/pack_web.py`, comments stripped).
- **Model / view / controller (bridge LLD R31):** one link per page (`cqLink`, `link.js`); models (`TankModel`,
  `DriveModel`, `ask.js`'s state machine) hold state and never touch the page; views render; every tank socket goes
  through `cqLink`. Page-specific rules may stay in the page (R31.4).
- **STOP is always reachable** (the top bar, R29) and works when the link is down (its own socket).
- **Text from the engine or the language model is shown with `textContent`**, or escaped before `innerHTML`; only
  fixed strings, icons and numbers go into `innerHTML`.
- **Size budgets:** each page's gzipped budget (pack_web.py) and its line budget (§3.1) are never raised to let a
  change in - the change pays for itself first; only the owner raises one, written next to it with the plan.
- Errors are never silently dropped (§1.3): a failed fetch or socket says so on the page or in the console; an
  empty `catch` carries a comment saying why it is safe.
- Pure logic lives in modules with `node --test` tests in `web/test`.

---

## 5. AI engine — Python (`ai-engine`)

v2 records what the AI engine LLD decided (§19 the structure, §21-§22 the servers, §32 the model process, §34 the
program writer); v1's FastAPI / structlog / pydantic / `ConquerorError` plan was not built.

### 5.1 Language and tooling
- Python ≥ 3.12 via uv, **type hints everywhere**, `pyright --strict` and `ruff` (lint + format), clean before
  commit (the hook, §1.3). `Any` only at JSON / YAML edges, narrowed at once; a `pyright: ignore` names its rule.
- **Layers (LLD §19):** `domain/` - pure logic (World, skills, the cost map, the sims, byte parsers; numpy and
  OpenCV on arrays allowed); ports are `typing.Protocol`s in `domain/ports.py` or beside the code that uses them;
  `adapters/` - the bridge links, the models, the Claude SDK, files; `app/` - sessions, servers, the runner.
  **Composition roots** are the entry modules (`serve.py`, `drive.py`, `sim_serve.py`, `map.py`, …); other app
  modules get adapters injected, and adapters never import `app/`.
- **Configuration:** frozen dataclasses loaded from `ai-engine/config/*.yaml`, every value checked at load (a bad
  value stops start-up with its name). **Boundaries** (bridge and feed messages, LLM answers) are checked by hand at
  the edge: shape, types, ranges, sizes, before anything uses them.
- One-off tools in `tools/` follow §5.1's typing and §5.3's errors, not the layering.

### 5.2 Concurrency and real time
- `asyncio`; **never block the event loop:** model inference runs in its own process (LLD §32), other heavy work
  (skill ticks, decoding, saves, subprocesses) in `asyncio.to_thread`. Pictures are dropped, not queued, when
  perception is behind (latest-frame-wins).
- **No fire-and-forget tasks:** every task is kept (a set with a done callback, or a field) and cancelled and awaited
  at shutdown; `TaskGroup` where the tasks share one lifetime.
- **Every network, model and LLM call has a time limit** (`asyncio.wait_for` / `timeout`, the client's own timeout);
  on expiry the skill ends safely (the tank stops).

### 5.3 Error handling
- **Results, not exception trees:** a skill ends with a fixed `Result` that maps to the bridge's 70xx reason and
  code (LLD §19, §21); the error registry is `protocol/`. Exceptions are for the unexpected.
- No bare `except:`; `except Exception` only where the error is said (printed or answered) or the block is a
  commented clean-up path. Never `except ...: pass` without a comment saying why it is safe.
- **Skills fail safe:** an error in a skill ends it, the runner sends STOP in a `finally`, and the end is written to
  the decisions log. Runtime checks that guard safety raise real errors, not `assert` (which `python -O` removes).
- Retries only for idempotent calls, bounded, inside the call's time limit. Tank motion commands are **never**
  retried; a lost lease stops the tank.
- **LLM output is untrusted input:** the answer is validated against its schema (kind, sizes, types) before use, and
  a program the model writes is checked and run only by the tank's own Logo checker (LLD §34).

### 5.4 LLM-specific rules
- The language model writes Tank Logo, not tool calls (Spec 13). Its prompt is built from versioned files - the
  grammar and words in `logo/spec/`, the examples in `ai-engine/talk/examples.yaml` - plus a short fixed intro in
  the code; the answer's JSON schema lives with the adapter.
- Provider specifics stay in the adapter behind the `ProgramWriter` port (Claude via the Anthropic SDK today; a
  local model later behind the same port).
- With `--record`, every ask is logged to `talk.jsonl` (the text, the program, the usage, the time) - never a
  credential.

### 5.5 Operational
- Logs are `print` lines for the person running the engine, plus the replayable `decisions.jsonl` (`--record`, LLD
  §19) and `talk.jsonl`; no structured-log framework.
- **Secrets** (API keys, the OTA password) come from the environment or git-ignored files only; never printed,
  logged, written to a record, or sent to a page.
- Models are pinned: the exported model files are named by size and version and rebuilt by `tools/measure`.

---

## 6. Review checklist (every change)
- [ ] Layering respected (domain pure; dependencies inward; wiring only in the composition root)
- [ ] SOLID: single responsibility, extension without core edits, small ports
- [ ] Units explicit; no magic numbers
- [ ] Fail-safe behaviour on errors; no swallowed errors
- [ ] Firmware: no heap, no blocking, ISR rules, no `virtual` (Uno)
- [ ] AI engine: boundaries checked at the edge, time limits, `Result` + 70xx codes, no event-loop blocking, no fire-and-forget tasks
- [ ] Web pages: MVC through `cqLink`, `textContent` for engine / LLM text, budgets not raised
- [ ] Protocol changes made in `protocol/` and regenerated
- [ ] Lint/format/type-check clean; flash/RAM report checked (Uno)
