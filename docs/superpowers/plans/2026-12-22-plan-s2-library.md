# Plan S2 - the library (Spec 11 Part 3, second of two plans) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Write `FIND`, `FIND?`, `WANDER` and `EXPLORE` in Tank Logo as a built-in library compiled beside the
child's program, behind a developer switch, with the engine memory they need and the new question `OUTSIDE?`; then
run the sim set both ways and tune the library until it matches today's words.

**Architecture:** The engine keeps the memory, Logo the decisions (Spec 11 §4.1). The engine side (Tasks 1-3)
closes the gaps of AI engine LLD §31.2 in the moves and the run's book and adds `q: "outside?"`. The tank side
(Tasks 4-8): `logo/library/library.logo` → `logogen` → `generated/library.h`; the Logo worker compiles it once at
boot in library mode into a `LibraryImage`; each child's check is unchanged and the compiler starts from the image,
so library procedures are ordinary procedures called by index; the preview treats them as opaque skills. The
bridge side (Task 9): `logo_lib` in NVS through `calib`, a Developer toggle on `/settings`. The sim (Tasks 10-11):
`cq-logo-run --library on`, `compare.py --library both` with Tank Logo LLD §31.9's pass rule, then tuning.

**Tech Stack:** C++17 (PlatformIO `native` / `esp32s3` / `host_runner`, Unity), Python 3.12 (uv, pytest, ruff,
pyright strict), `logogen` (Python), Tank Logo v1.1.

**Spec:** `docs/superpowers/specs/2026-11-29-11-logo-brain-design.md` §5-§6; design `docs/lld/tank-logo-lld.md`
§31, `docs/lld/ai-engine-lld.md` §31.1-§31.3, §31.5-§31.7, `docs/lld/esp32-bridge-lld.md` R37.1, R37.3-R37.4;
`docs/design-notes.md` §277-§282, §302.

**Branch:** `plan-s11-library` (worktree `~/code/conquorer/wt/plan-s11-library`), reset to main `555266a`.
Execution: native, one Opus final review (owner's standing rule).

**Not in this plan:** the replacement (Tank Logo LLD §31.10, AI engine LLD §31.5: deleting the switch, the skills
and their wire names) - only after the owner accepts the floor checks; the floor checks of Z6 / Z8 / Z9 / Z10 with
the switch on (the owner runs them).

## Global Constraints

- Generated files are never edited by hand: `firmware/esp32/src/logo/generated/` (now also `library.h`),
  `firmware/esp32/test/test_logo_conformance/cases.h`, `test_logo_running/cases.h`, `firmware/esp32/web/generated/`.
  Change `logo/spec/*` or `logo/library/library.logo`, run `cd logo && uv run logogen write`.
- The obstacle brake, deadman (300 ms), link-loss stop, STOP, play area and game mode are unchanged. With the switch
  on a sonar stop still ends `FIND` 7024 unless the program uses `BLOCKED?` (owner §279.3).
- A child's check does not see the library: its 64 procedures, 2048 instructions, 256 constants, 512 items and
  4096 text bytes are its own (Tank Logo LLD §31.3).
- The library uses only Tank Logo v1.1, §29's words, `OUTSIDE?`, and the two library-only things: `FAIL` and names
  starting with `$`. No `MAKE`, no globals; every loop is a tail call; nesting ≤ 6 frames.
- `logo_lib` defaults **off**; set only by the driver, `BUSY` while a Logo program runs, `kUnavailable` with no
  image; no button confirm (R37.1).
- Errors: **7069** "FAIL is only for the tank's own procedures."; **7070** "FIND? needs the tank's Logo FIND
  (Settings ▸ Developer)." `fail_codes: [7024, 7050, 7054]`.
- Page budgets stay: `/logo` 35 KB, `/settings` 36 KB gzipped (`scripts/pack_web.py`); only the owner raises one.
- Python: type hints, ruff (lines ≤ 110) + pyright strict clean, no blocking on the event loop. C++: `-Wall -Wextra
  -Werror`, no heap in `src/logo` / `src/core`, the size check (ccn ≤ 10, nloc ≤ 40) holds.
- The sim runs in real time on an idle laptop (load under 2, design-notes §302); no retry hides a 7052.
- Commits: Conventional Commits, one logical change each, ending
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A library loop that never ends** (a spot `UNSEEN` keeps giving that has no route; a remembered spot `REMEMBER`
   keeps giving after two `RULEOUT`s; a glimpse never counted as looked at): FIND must still end within the 300 s run
   limit with 7041 at worst, and the running cases must show it moves on. Tests in Tasks 1 and 8.
2. **The child's settings after a library word** (`ENDED`, `LOOKFOR`, the camera's `skill_look` thing) when the word
   ends by `FAIL` with `BLOCKED?` handled, by STOP mid-word, or by a run error inside the library: as before the call,
   and STOP / 7052 still end the run with the child's line. Tests in Task 7.
3. **The switch changed between a check and a RUN** (the page checked with it off, the toggle turned on, RUN): the
   tank never runs a program compiled for the other setting - the `CheckBox` is emptied and RUN asks for a new
   check. Test in Task 9.
4. **A child's program at its own limits with the library in** (64 procedures, 2048 instructions, a 100-deep word):
   it fits as before, `Frame::proc` stays below 127, 7011 counts the child's nesting plus the library's ≤ 6. Test in
   Task 6.
5. **A library that does not build** (a bad edit to `library.logo`): `logogen check` and the native image test fail
   the build; on a tank that boots anyway the switch refuses to turn on (`kUnavailable`) and today's words run. Tests
   in Tasks 4, 5 and 9.

---

### Task 1: The moves keep the run's memory (visits, reached floor and edges, SPIN's sightings, the glimpse pace)

**Files:**
- Modify: `ai-engine/src/conqueror_ai/domain/drive/moves.py`, `domain/drive/search_book.py`,
  `domain/drive/goals.py`, `app/run_book.py`, `app/world.py`
- Test: `ai-engine/tests/test_moves.py`, `ai-engine/tests/test_word_questions.py`

**Interfaces:**
- Produces: `goals.reach_rule(at: XY, looked: LookedFloor, reached: set[Cell]) -> None` (marks the `LOOKED_M` cells
  whose centre is within `REACHED_M` 0.4 m of `at` looked at and reached; `SearchGoal.choose` uses it for its own
  "at the tank" cells); `search_book.RunMemo` (dataclass, shared by every word of a run: `last_glimpse_s: float =
  -inf`, `confirmed: Confirmed | None = None`); `SearchBook.memo: RunMemo` with properties `last_glimpse_s` /
  `confirmed` delegating to it (AI engine LLD §31.2's fields; a float cannot be shared by reference, so the run's
  `RunBook.memo` is handed to every `SearchBook`); `VisitLog.visit(at: XY, t: float) -> None` (the visit cell as
  `WanderGoal._visit_key`).
- `SECOND_LOOK_GAP_S` 3.0 is the existing constant (roam.py); `GotoMove` imports it.

- [ ] **Step 1: Write the failing tests** in `test_moves.py` (the existing fake-input helpers):
  - `test_a_goto_records_visits_and_wanderspot_avoids_them`: a `GotoMove` from (0, 0) to (1.5, 0) on open floor;
    afterwards `book.visited.visits` has the visit cells along the way; a `WANDERSPOT` answer (`word_questions.answer`)
    is not within `VISIT_NEAR_M` of any of them.
  - `test_the_floor_under_a_move_is_looked_at_and_reached`: after any move tick at `at`, `looked_key(at)` is in
    `book.looked.cells` and in `book.edges_reached`.
  - `test_a_goto_to_an_edge_marks_it_reached` (parametrised over `done`, `no_route`, `blocked`, `outside_area`): the
    target is a frontier cell (`goals.frontier(cost, half_w)` true there); after the move ends that way,
    `looked_key(target) in book.edges_reached` and the next `EDGES` answer leaves it out.
  - `test_a_goto_with_no_route_gives_its_target_up`: a target on seen floor not looked at, walled off; the move ends
    `no_route`; the next `UNSEEN` answer is not that spot (Review Focus 1; see the ruling below).
  - `test_a_spin_past_a_ball_leaves_a_maybe`: `SpinMove` with `look_for` on and fresh maybes in the input during the
    turn; `book.candidates.pending()` has the spot; the move still ends `done`.
  - `test_a_glimpse_ends_a_move_at_most_once_per_3_s`: two `GotoMove`s sharing a `RunMemo`; the first ends `glimpse`
    at t = 10.0; the second, given a new glimpse at t = 11.0, drives on; at t = 13.1 a new glimpse ends it `glimpse`.
- [ ] **Step 2: Run them**: `cd ai-engine && uv run pytest tests/test_moves.py -q -p no:randomly`.
  Expected: the six new tests FAIL (no visits, nothing reached, `SpinMove` takes no `look_for`, every glimpse ends).
- [ ] **Step 3: Implement.**
  - `_Move._observe(now_s, inp, glimpses=True)`: every move, before its own logic, records `book.visited.visit(at,
    now_s)` and `reach_rule(at[:2], book.looked, book.edges_reached)`. All callers pass `now_s`.
  - `GotoMove`: at its first tick with a snapshot, `self._target_edge = looked_key(to)` when `goals.frontier(cost,
    half_w)` is true at the target's grid cell, else `None`; `_end` marks `_target_edge` reached for `done`,
    `no_route`, `blocked`, `outside_area`. `goals.frontier` is cached per `MapSnapshot` (one dict entry keyed by
    `id(snap)` and the cost settings, the newest only).
  - **Ruling (record in the ledger and design-notes §303):** a `GOTO` that ends `no_route` or `outside_area` also
    marks its target cell looked at - else `UNSEEN` gives the same unreachable spot forever and the library's search
    never moves on (AI engine LLD §31.2 named only edges). Costs if wrong: floor behind a gap that later opens is not
    searched again in that run.
  - `GotoMove._new_glimpse` ends only when `now_s - book.last_glimpse_s >= SECOND_LOOK_GAP_S`; ending `glimpse` sets
    `book.memo.last_glimpse_s = now_s`.
  - `SpinMove(..., look_for: bool = False)`; `words._spin` passes `look_for=c.look_for is not None`; it records
    maybes and glimpses through `_observe` and never ends early on them.
  - `RunBook.start` makes `self.memo = RunMemo()`; `search_book()` hands it to every `SearchBook`.
  - `World`: between words (no word running) it records a visit at the pose once a second (`VISIT_EVERY_S` 1.0)
    into `book.visited`.
- [ ] **Step 4: Run the engine suite**: `cd ai-engine && uv run pytest -q -p no:randomly && uv run ruff check . &&
  uv run ruff format --check . && uv run pyright`. Expected: all pass, 0 errors (today 1323 passed, 4 skipped, plus
  the new ones).
- [ ] **Step 5: Commit** `feat(ai): the moves keep the run's memory - visits, reached floor and edges, SPIN's
  sightings, one glimpse end per 3 s`.

### Task 2: CHECK's confirmation carries into APPROACH; LOOKSTILL and CHECK send their own pan first

**Files:**
- Create: `ai-engine/src/conqueror_ai/domain/drive/maybe_fix.py`
- Modify: `domain/drive/roam.py` (`RoamSkill._maybe_fix` → the new function), `domain/drive/moves.py`,
  `domain/drive/search_book.py`, `app/word_session.py`
- Test: `ai-engine/tests/test_moves.py`, `ai-engine/tests/test_word_session.py` (or the file that tests
  `_first_pan` today)

**Interfaces:**
- Consumes: `RunMemo` (Task 1).
- Produces: `maybe_fix(maybes: Sequence[XY], spot: XY, now_s: float) -> TargetFix | None` (today's
  `RoamSkill._maybe_fix` body moved, its `SAME_SPOT_M` rule unchanged); `search_book.Confirmed(word: str, spot: XY,
  at_s: float)`; `CONFIRMED_S = 5.0` in moves.py.

- [ ] **Step 1: Write the failing tests:**
  - `test_check_true_on_a_dim_ball_then_approach_reaches_it`: a `CheckMove` on a ball seen only as maybes (no tracker
    fix) ends `value=True`; an `ApproachMove` built on the same `SearchBook` right after, with fresh maybes within
    `SAME_SPOT_M` of the spot and still no fix, ends `done` near it (today: `lost` after ~10 s).
  - `test_an_old_confirmation_is_not_chased`: the same, the approach starting 5.1 s after the check: ends `lost`.
  - `test_lookstill_and_check_send_their_own_pan_first`: `WordSession._first_pan` for a `lookstill` call with pan 45
    gives 45; for `check` the bearing to its spot; `goto` still 0; a game word still the camera's own pan.
  - `test_roam_find_unchanged`: the existing RoamSkill find tests pass untouched (the moved function).
- [ ] **Step 2: Run**: `uv run pytest tests/test_moves.py tests/test_word_session.py -q -p no:randomly`.
  Expected: the three new tests FAIL.
- [ ] **Step 3: Implement.** `CheckMove._found` sets `book.memo.confirmed = Confirmed(word, at, now_s)` (the
  `CheckMove` gets the word it checks: `words._check` passes `m.call.word`). `ApproachMove.tick`: with no tracker fix
  and `book.confirmed` of its own thing younger than `CONFIRMED_S`, `inp = replace(inp, fix=maybe_fix(inp.maybes,
  confirmed.spot, now_s))` when fresh. `_first_pan(call)`: `lookstill` → its pan clamped to ±90; `check` → `-bearing`
  from the pose to its spot clamped to `PAN_LIMIT_DEG`; others as today.
- [ ] **Step 4: Run the engine suite** (Task 1 Step 4's command). Expected: all pass.
- [ ] **Step 5: Commit** `feat(ai): APPROACH chases what CHECK confirmed; LOOKSTILL and CHECK pan first`.

### Task 3: `OUTSIDE?`, and a waiting AREA kept by every move

**Files:**
- Modify: `ai-engine/src/conqueror_ai/app/run_book.py`, `app/world.py`, `domain/drive/moves.py`,
  `app/word_questions.py`, `app/questions.py` (the question names the server accepts), `app/words.py`
- Test: `ai-engine/tests/test_run_book.py`, `tests/test_word_questions.py`, `tests/test_moves.py`

**Interfaces:**
- Produces: `RunBook.outside: dict[str, float]`, `RunBook.saw_outside(word: str, now_s: float) -> None`,
  `RunBook.confirmed_inside(word: str) -> None`; the question `q: "outside?"` with a thing, answered `true` /
  `false`; unknown thing or a person word → the existing `unknown_thing` refusal (the bridge's 7053).
- The `_Move` keeps `area_wait_m: float | None`.

- [ ] **Step 1: Write the failing tests:**
  - `test_outside_after_a_sighting_outside_the_area`: AREA 1 m; the World sees the ball (a fix) 1.6 m away;
    `answer("outside?", "ball", …)` is `True`; before it, `False`.
  - `test_outside_cleared_once_confirmed_inside`: then a `CHECK` TRUE inside the area (or an `APPROACH` `done`):
    `False`.
  - `test_a_maybe_outside_counts_too`: a move's fresh maybe outside the area sets it (moves drop such maybes from the
    candidates, as today, but tell the book).
  - `test_outside_of_an_unknown_thing_is_refused`: `"outside?"` of `"unicorn"` → `unknown_thing`.
  - `test_a_move_started_before_the_first_pose_keeps_a_waiting_area` (the S1 review's minor): `ask_area(1.0, None)`,
    then a `GotoMove` built at once (its `SkillCall.centre` is `None`); at its first tick at (2, 0) it treats a target
    1.5 m from (2, 0) as `outside_area`; the feed's `area` is that ring.
- [ ] **Step 2: Run**: `uv run pytest tests/test_run_book.py tests/test_word_questions.py tests/test_moves.py -q -p
  no:randomly`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** as AI engine LLD §31.2's last table row: `World._into_book` and the moves call
  `book.saw_outside(word, now_s)` for a fix or maybe of the `LOOKFOR` / own thing outside `area`; `CheckMove` TRUE and
  `ApproachMove` `done` call `confirmed_inside`. `OUTSIDE? "thing` = `word in book.outside`. `_Move.__init__` takes
  `area_wait_m`; on its first tick with `inp.at` and `area is None` it sets `area = (x, y, area_wait_m)` and writes it
  to the World's book (`world.book.set_area`), so the questions and the feed see the same ring. `words.Make` passes
  `call.area_m` as `area_wait_m` when `call.centre is None`.
- [ ] **Step 4: Run the engine suite.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(ai): OUTSIDE? remembers a thing seen only outside the area; a waiting AREA holds for
  every move`.

### Task 4: words.yaml and logogen - the library's words, `library.h`, the checks

**Files:**
- Create: `logo/library/library.logo` (Task 8's text; here a first version of the four public words, each one
  line - `TO FIND :thing  $END.FIND :thing "none  END` and so on - so the generator and Task 5 have something to
  build; Task 8 writes the real one)
- Modify: `logo/spec/words.yaml`, `logo/generator/logogen/model.py`, `logo/generator/logogen/emit.py`,
  `logo/generator/logogen/cli.py`, `logo/spec/tests/` conformance cases, `logo/spec/grammar.md` (§2: `$` in library
  mode; §11: 7069 / 7070)
- Generated (by `uv run logogen write`): `firmware/esp32/src/logo/generated/words.h`, `generated/library.h`,
  `test_logo_conformance/cases.h`, `test_logo_running/cases.h`, `web/generated/*`, `docs` word tables if generated
- Test: `logo/tests/test_library.py` (new), the existing logogen tests

**Interfaces:**
- words.yaml (Tank Logo LLD §31.7): `FIND`, `WANDER`, `EXPLORE` gain `library: true`; new `FIND?` (level 2,
  reporter, `group: move`, `moves: true`, `needs: [ai, encoders]`, `library: true`, `needs_library: true`,
  `inputs: [{name: thing, type: thing}]`); new `FAIL` (`library_only: true`, command, inputs `code` number and
  `thing` word); new `OUTSIDE?` (level 3, reporter, `group: sense`, `needs: [ai]`, `wire: {ask: "outside?", run:
  true, send: [thing]}`); `fail_codes: [7024, 7050, 7054]`; `library_limits: {code: 1536, consts: 160, items: 96,
  text: 1536, procs: 56}` (Task 5 trims them to the measured counts × 1.25); errors 7069, 7070 (Global Constraints'
  text). `FIND?`, `FAIL`, `OUTSIDE?` are reserved by being words.
- `generated/words.h` gains per word `library`, `library_only`, `needs_library` (in `WordSpec`), `kFailCodes[]`,
  `kLibCode` … `kLibProcs`; `generated/library.h` holds `const char kLibrarySource[]` and `kLibrarySourceLen`.
- `RunCase` gains `library: bool` (a case field `library: on`), emitted into `test_logo_running/cases.h`.

- [ ] **Step 1: Write the failing tests** in `logo/tests/test_library.py`: `logogen check` refuses a library that
  (a) defines `FIND` twice, (b) defines `WANDER` with no input, (c) has a `FIND?` with no `OUTPUT`, (d) defines `$X`
  twice, (e) has a statement outside `TO … END`, (f) leaves `EXPLORE` undefined - each with the line in the message;
  and accepts the first version. Add the conformance case field `library: off|on` (default off) to the model; the
  cases themselves come in Task 5, where the firmware can pass them.
- [ ] **Step 2: Run**: `cd logo && uv run pytest -q`. Expected: the new tests FAIL (no `library` key, no checks).
- [ ] **Step 3: Implement** the yaml entries, the model fields, the checks in `cli.py check` (a light text scan of
  `TO name :in …` headers, `OUTPUT` inside reporter bodies, nothing outside definitions - logogen cannot compile;
  Task 5's native test compiles it), and the emitters.
- [ ] **Step 4: Run**: `cd logo && uv run pytest -q && uv run logogen write && uv run logogen check`; `cd
  firmware/esp32 && pio test -e native -f test_logo_words -f test_logo_conformance`. Expected: all pass (the
  firmware run proves the generated headers compile).
- [ ] **Step 5: Commit** `feat(logo): words.yaml and logogen for the library - FIND?, FAIL, OUTSIDE?, library.h`.

### Task 5: The reader in library mode and the `LibraryImage`

**Files:**
- Create: `firmware/esp32/src/logo/library_image.h`, `library_image.cpp`
- Modify: `logo/lexer.h/.cpp` (`LexMode`), `logo/parser*.cpp`, `logo/checker.h/.cpp`, `logo/checker_launch.cpp` (if
  it lists moving words), `logo/check_job.h/.cpp`
- Test: `firmware/esp32/test/test_logo_library/test_main.cpp` (new), `test_logo_lexer`, `test_logo_checker`,
  `test_logo_conformance`

**Interfaces:**
- Produces: `enum class LexMode : uint8_t { kChild, kLibrary }`; `lex(src, len, out, diags, LexMode mode =
  LexMode::kChild)`; `Parser::parse(src, toks, bool library = false)`; `Caps::library` (bool, the switch: 7070 when a
  `needs_library` word is used and it is off); `class LibraryImage` as Tank Logo LLD §31.3's class diagram:
  `bool build(const char* src, uint16_t len, CheckSpace& s)`, `int8_t procOf(uint8_t gen_word) const`, `ok`, `err`,
  `err_line`, arrays sized `gen::kLib*`; `ProcEntry::word` (int16, -1 for a `$` helper or a child's word).
- Library mode: `$` may start a name; `TO` may define a `library: true` word with its words.yaml inputs and kind
  (else a library error); `FAIL code thing` with `code` a literal in `kFailCodes`; no statement outside `TO … END`;
  **no tail calls marked in a public library procedure** (its `kLibLeave` must run, Task 6) - `$` helpers keep the
  tail rule. In child mode `FAIL` → 7069, `$` → 7016, `TO FIND` → 7008 as today.

- [ ] **Step 1: Write the failing tests:** `test_logo_library`: `test_the_library_builds_within_its_limits` (builds
  `kLibrarySource` with `Caps{ai, encoders, things none}`, `TEST_ASSERT_TRUE(img.ok)`, prints `n_code`, `n_consts`,
  `n_items`, `n_text`, `n_procs` and asserts each ≤ its `kLib*`); `test_proc_of_maps_the_public_words` (`procOf` of
  `FIND`, `FIND?`, `WANDER`, `EXPLORE` ≥ 0, of `FORWARD` -1); `test_a_bad_library_reports_its_line` (a source with
  `FAIL 7041 "x` on line 2 → `ok` false, `err_line` 2); `test_public_procedures_have_no_tail_calls`. Lexer: `$X` in
  child mode 7016, in library mode a name. Conformance cases: `$X 1` → 7016; `TO FIND :t END` → 7008; `TO A FAIL
  7050 "x END A` → 7069; `FIND? "ball` with the switch off → 7070.
- [ ] **Step 2: Run**: `cd firmware/esp32 && pio test -e native -f test_logo_library -f test_logo_lexer -f
  test_logo_conformance`. Expected: FAIL (no `LibraryImage`, no modes).
- [ ] **Step 3: Implement.** `LibraryImage::build` runs lex → parse → check → compile (Task 6's `Compiler` with
  `library_mode = true`: `Compiler::line` emits nothing) into its own arrays. Until Task 6 lands, `build` compiles
  into a scratch `Program` and copies the arrays out - Task 6 keeps that shape. Trim `library_limits` in words.yaml to
  the printed counts × 1.25 (rounded up to 16), regenerate.
- [ ] **Step 4: Run** `pio test -e native` (all suites). Expected: all pass (today 1194, plus the new ones).
- [ ] **Step 5: Commit** `feat(logo): the reader in library mode and the LibraryImage built from library.h`.

### Task 6: The compiler starts from the image

**Files:**
- Modify: `firmware/esp32/src/logo/program.h/.cpp`, `compiler.h/.cpp`, `compiler_expr.cpp`, `compiler_stmt.cpp`,
  `vm.h`, `check_job.h/.cpp`
- Test: `test_logo_compiler`, `test_logo_check`, `test_logo_library`

**Interfaces:**
- Consumes: `LibraryImage` (Task 5).
- Produces: `Program` arrays sized limit + `kLib*`; `Program::lib_code`, `lib_procs`, `main_entry`,
  `childCode()`; `Compiler::compile(const Node* program, bool handles_obstacles, Program& out, bool game, const
  LibraryImage* lib = nullptr, bool use_library = false)`; `EffectKind::kLibEnter`, `kLibLeave` (emitted as `kEffect`
  with no arguments at a public library procedure's entry and before its one return - effects, so the Vm needs no
  new opcode; the names are the LLD's); `checkProgram(src, len, caps, s, const LibraryImage* lib = nullptr)` (uses
  the library when `lib != nullptr && lib->ok && caps.library`); `static_assert(gen::kMaxProcs + gen::kLibProcs <=
  127)`.

- [ ] **Step 1: Write the failing tests:** `test_find_compiles_to_a_library_call` (switch on: the child's `FIND
  "ball` is `kCall procOf(FIND)`; off: today's `kEffect kSkill`); `test_the_child_starts_at_main_entry`
  (`main_entry == lib_code`, the first child instruction there); `test_child_procedure_indexes_are_offset`;
  `test_a_child_at_its_limits_still_fits` (64 procedures and 2048 instructions of its own compile with the image in;
  2049 → 7010) - Review Focus 4; `test_a_child_line_marker_only` (no `kLine` in the image's code);
  `test_handles_obstacles_is_the_childs`.
- [ ] **Step 2: Run**: `pio test -e native -f test_logo_compiler -f test_logo_check -f test_logo_library`.
  Expected: FAIL.
- [ ] **Step 3: Implement** Tank Logo LLD §31.3's list: copy the image's arrays in instead of `clear()`; offset child
  procedure indexes by `lib_procs` in `out.procs`, `stepDef`, `stepProcCall` (`kCall` / `kTCall`); the limit checks
  count `n_code - lib_code` etc.; the role of a `library: true` word is a call with `use_library`, the skill without.
- [ ] **Step 4: Run** `pio test -e native` and the size check (`scripts/size_check` as the pre-commit hook runs it).
  Expected: all pass, size check clean.
- [ ] **Step 5: Commit** `feat(logo): the compiler starts from the library image; the child's limits are its own`.

### Task 7: Running and ending - `FAIL`, enter / leave, the entry, the opaque preview

**Files:**
- Modify: `firmware/esp32/src/logo/effects.h/.cpp`, `run_controller.h/.cpp`, `run_parts.cpp`, `vm.h/.cpp`,
  `simulator.h/.cpp`
- Test: `test_logo_run`, `test_logo_sim`, `test_logo_controller`

**Interfaces:**
- Consumes: `Program::main_entry`, `ProcEntry::word`, `kLibEnter` / `kLibLeave` (Task 6).
- Produces: `EffectKind::kFail` (args code, thing); `Vm::setOpaqueLibrary(bool)`; `RunController::start` loads at
  `main_entry`; `Simulator::plan` sets the opaque library and loads at `main_entry`.

- [ ] **Step 1: Write the failing tests** (Tank Logo LLD §31.11's run list, hand-written programs against a library
  image built from a small test library so the cases are exact):
  - `test_find_on_line_3_ends_7050_on_line_3`: no line but 3 is sent, the end is 7050 with `end_line` 3 and "I
    couldn't find the ball".
  - `test_fail_7024_with_blocked_goes_on`: a program using `BLOCKED?`; the library's `FAIL 7024` leaves `BLOCKED?`
    TRUE and the next line runs; `FIND? "ball` then gives FALSE.
  - `test_ended_and_lookfor_are_restored`: `LOOKFOR "cup  GOTO [0 50]  FIND "ball  SAY ENDED` - `ENDED` is the GOTO's
    end, `skill_look` goes back to `cup` after FIND (Review Focus 2).
  - `test_stop_inside_the_library_ends_with_the_childs_line` (STOP key mid-FIND: 7040 on the calling line; 7052 the
    same).
  - `test_launch_of_find_is_7057`; `test_the_preview_shows_todays_find_guess` (the simulator does not step in:
    the same path and time as with the switch off); `test_the_preview_answers_find_false`.
- [ ] **Step 2: Run**: `pio test -e native -f test_logo_run -f test_logo_sim -f test_logo_controller`.
  Expected: FAIL.
- [ ] **Step 3: Implement** Tank Logo LLD §31.4-§31.5: `carry(kFail)` sets `m_thing` and ends with the code, except
  7024 with `handles_obstacles` (sets `m_blocked`, goes on); `kLibEnter` pushes `{m_ended, look_for}` on a small
  stack (depth 2: LAUNCH's part cannot call a moving library word, so one per Vm plus margin), `kLibLeave` pops and
  sends `skill_look` back when the thing changed; opaque `kCall` of a `word >= 0` procedure pops its inputs and
  yields `kSkill` with the word's `SkillKind` (`FIND?` yields `kFind` and the simulator pushes FALSE).
- [ ] **Step 4: Run** `pio test -e native`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(logo): FAIL, the library's enter / leave and the opaque preview`.

### Task 8: The library itself, and its running cases

**Files:**
- Modify: `logo/library/library.logo` (the text below), `logo/spec/tests/running.yaml` (library cases),
  `firmware/esp32/src/logo/vm.h/.cpp` (`uint8_t Vm::maxDepth() const`: the deepest frame count since `load`),
  `firmware/esp32/test/test_logo_running/test_main.cpp` (a case with `library: on` builds the image once and compiles
  with it)
- Generated: `generated/library.h`, `test_logo_running/cases.h`

The first version (Tank Logo LLD §31.2's table and end list; Task 11 tunes it in the sim). Library calls made here
(ledger them): a remembered spot is tried at most 3 times in all (`REMEMBER` keeps giving a spot after two
`RULEOUT`s); a remembered spot that cannot be reached is `RULEOUT` (not `MISSED`: `MISSED` never rules out a
remembered thing); only glimpses taken within 30 cm of the tank are looked at (`GLIMPSES` counts a look only from
where the glimpse was taken; today's FIND looks from where it stands - a known difference, measured); `WANDER` and
`EXPLORE` clear `LOOKFOR` for their run (today's skills never look for a thing; it is restored on leave).

```
; The tank's own FIND, FIND?, WANDER and EXPLORE (Tank Logo LLD §31.2). logogen turns this file into
; firmware/esp32/src/logo/generated/library.h. Only the library may use FAIL and names that start with $.
; Every loop is a tail call; a $ word that ends a search gives back "found, "outside, "none or "blocked.

TO FIND :thing
  $END.FIND :thing $FIND.WHY :thing
END

TO FIND? :thing
  OUTPUT $ANSWER :thing $FIND.WHY :thing
END

TO WANDER :seconds
  $END.MOVE $WANDER.START :seconds
END

TO EXPLORE
  $END.MOVE $EXPLORE.START
END

TO $END.FIND :thing :why
  IFELSE :why = "blocked [FAIL 7024 :thing] [
    IFELSE :why = "outside [FAIL 7054 :thing] [
      IF NOT :why = "found [FAIL 7050 :thing]]]
END

TO $ANSWER :thing :why
  IF :why = "blocked [FAIL 7024 :thing]
  OUTPUT (:why = "found)
END

TO $END.MOVE :why
  IF :why = "blocked [FAIL 7024 "]
END

; ---- FIND: the memory of things, the look round, the search, the close-in
TO $FIND.WHY :thing
  LOOKFOR :thing
  OUTPUT $MEMORY :thing REMEMBER :thing 3
END

TO $MEMORY :thing :spot :left
  IFELSE (EMPTY? :spot) OR (:left < 1) [OUTPUT $LOOKROUND :thing 1] [OUTPUT $MEMORY.GO :thing :spot :left]
END

TO $MEMORY.GO :thing :spot :left
  GOTO.NEAR :spot 45
  OUTPUT $MEMORY.ENDED :thing :spot :left ENDED
END

TO $MEMORY.ENDED :thing :spot :left :e
  IFELSE :e = "done [OUTPUT $MEMORY.CHECK :thing :spot :left] [
    IFELSE :e = "person [WAIT 1  OUTPUT $MEMORY.GO :thing :spot :left] [
      IFELSE MEMBER? :e [no_route time outside_area] [
        RULEOUT :spot
        OUTPUT $MEMORY :thing REMEMBER :thing :left - 1] [
        OUTPUT $ENDED.ELSE :thing :e]]]
END

TO $MEMORY.CHECK :thing :spot :left
  IFELSE CHECK :thing :spot [OUTPUT $CLOSEIN :thing :spot] [
    RULEOUT :spot
    OUTPUT $MEMORY :thing REMEMBER :thing :left - 1]
END

TO $LOOKROUND :thing :round
  OUTPUT $PANS :thing :round [0 -45 45 -90 90]
END

TO $PANS :thing :round :pans
  IFELSE EMPTY? :pans [OUTPUT $TURNROUND :thing :round] [
    IFELSE LOOKSTILL FIRST :pans 0.8 [OUTPUT $SAW :thing] [
      IFELSE $HINT? :thing [OUTPUT $SEARCH :thing] [
        OUTPUT $PANS :thing :round BUTFIRST :pans]]]
END

TO $HINT? :thing
  OUTPUT (NOT ((EMPTY? MAYBES :thing) AND (EMPTY? GLIMPSES :thing)))
END

TO $TURNROUND :thing :round
  IFELSE :round = 2 [OUTPUT $SEARCH :thing] [
    SPIN 180
    IFELSE ENDED = "done [OUTPUT $LOOKROUND :thing 2] [OUTPUT $ENDED.ELSE :thing ENDED]]
END

TO $SAW :thing
  OUTPUT $SAW.AT :thing WHERE :thing
END

TO $SAW.AT :thing :spot
  IFELSE EMPTY? :spot [OUTPUT $SEARCH :thing] [OUTPUT $CLOSEIN :thing :spot]
END

; every move's other ends: seen -> close in, blocked -> stop, the rest (glimpse, nearer, lost, no_room) -> search
TO $ENDED.ELSE :thing :e
  IFELSE :e = "seen [OUTPUT $SAW :thing] [
    IFELSE :e = "blocked [OUTPUT "blocked] [OUTPUT $SEARCH :thing]]
END

TO $SEARCH :thing
  OUTPUT $SEARCH.MAYBE :thing MAYBES :thing
END

TO $SEARCH.MAYBE :thing :maybes
  IFELSE EMPTY? :maybes [OUTPUT $SEARCH.GLIMPSE :thing GLIMPSES :thing] [OUTPUT $NEAR :thing FIRST :maybes]
END

TO $NEAR :thing :spot
  GOTO.NEAR :spot 45
  OUTPUT $NEAR.ENDED :thing :spot ENDED
END

TO $NEAR.ENDED :thing :spot :e
  IFELSE :e = "done [OUTPUT $NEAR.CHECK :thing :spot] [
    IFELSE :e = "person [WAIT 1  OUTPUT $NEAR :thing :spot] [
      IFELSE MEMBER? :e [no_route time outside_area] [MISSED :spot  OUTPUT $SEARCH :thing] [
        OUTPUT $ENDED.ELSE :thing :e]]]
END

TO $NEAR.CHECK :thing :spot
  IFELSE CHECK :thing :spot [OUTPUT $CLOSEIN :thing :spot] [RULEOUT :spot  OUTPUT $SEARCH :thing]
END

TO $SEARCH.GLIMPSE :thing :gs
  IFELSE EMPTY? :gs [OUTPUT $SEARCH.FLOOR :thing UNSEEN] [
    IFELSE $HERE? FIRST FIRST :gs [OUTPUT $GLIMPSE :thing FIRST :gs] [
      OUTPUT $SEARCH.GLIMPSE :thing BUTFIRST :gs]]
END

TO $HERE? :spot
  OUTPUT (((ABS (FIRST :spot) - (FIRST POS)) < 30) AND ((ABS (LAST :spot) - (LAST POS)) < 30))
END

; a glimpse [[x y] lo hi]: turn toward it when it is beyond the camera's 90, look at its middle or, when wider
; than 50, at both ends
TO $GLIMPSE :thing :g
  OUTPUT $GLIMPSE.TURN :thing $WRAP ((ITEM 2 :g) + (ITEM 3 :g)) / 2 - HEADING  (ITEM 3 :g) - (ITEM 2 :g)
END

TO $WRAP :a
  IFELSE :a > 180 [OUTPUT $WRAP :a - 360] [IFELSE :a < -180 [OUTPUT $WRAP :a + 360] [OUTPUT :a]]
END

TO $PAN :a
  IFELSE :a > 90 [OUTPUT 90] [IFELSE :a < -90 [OUTPUT -90] [OUTPUT :a]]
END

TO $GLIMPSE.TURN :thing :pan :wide
  IFELSE (ABS :pan) > 90 [SPIN :pan  OUTPUT $GLIMPSE.SPUN :thing :wide ENDED] [
    OUTPUT $GLIMPSE.LOOK :thing :pan :wide]
END

TO $GLIMPSE.SPUN :thing :wide :e
  IFELSE :e = "blocked [OUTPUT "blocked] [OUTPUT $GLIMPSE.LOOK :thing 0 :wide]
END

TO $GLIMPSE.LOOK :thing :pan :wide
  IFELSE :wide > 50 [OUTPUT $GLIMPSE.ENDS :thing :pan :wide / 2] [
    OUTPUT $LOOKED :thing LOOKSTILL $PAN :pan 0.8]
END

TO $GLIMPSE.ENDS :thing :pan :half
  IFELSE LOOKSTILL $PAN :pan - :half 0.8 [OUTPUT $SAW :thing] [
    OUTPUT $LOOKED :thing LOOKSTILL $PAN :pan + :half 0.8]
END

TO $LOOKED :thing :seen
  IFELSE :seen [OUTPUT $SAW :thing] [OUTPUT $SEARCH :thing]
END

TO $SEARCH.FLOOR :thing :spot
  IFELSE EMPTY? :spot [OUTPUT $GIVEUP :thing 1] [OUTPUT $FLOOR.GO :thing :spot]
END

TO $FLOOR.GO :thing :spot
  GOTO :spot
  OUTPUT $FLOOR.ENDED :thing :spot ENDED
END

TO $FLOOR.ENDED :thing :spot :e
  IFELSE :e = "done [OUTPUT $SEARCH :thing] [
    IFELSE :e = "person [WAIT 1  OUTPUT $FLOOR.GO :thing :spot] [
      IFELSE MEMBER? :e [no_route time outside_area] [MISSED :spot  OUTPUT $SEARCH :thing] [
        OUTPUT $ENDED.ELSE :thing :e]]]
END

; nothing left on two asks 1 s apart: the thing was seen only outside the area, or not at all
TO $GIVEUP :thing :ask
  IFELSE $LEFT? :thing [OUTPUT $SEARCH :thing] [
    IFELSE :ask = 1 [WAIT 1  OUTPUT $GIVEUP :thing 2] [
      IFELSE OUTSIDE? :thing [OUTPUT "outside] [OUTPUT "none]]]
END

TO $LEFT? :thing
  OUTPUT (NOT ((EMPTY? MAYBES :thing) AND (EMPTY? UNSEEN) AND (EMPTY? EDGES)))
END

TO $CLOSEIN :thing :spot
  APPROACH :thing 30
  OUTPUT $CLOSEIN.ENDED :thing :spot ENDED
END

TO $CLOSEIN.ENDED :thing :spot :e
  IFELSE :e = "done [OUTPUT "found] [
    IFELSE :e = "person [WAIT 1  OUTPUT $CLOSEIN :thing :spot] [
      IFELSE :e = "blocked [OUTPUT "blocked] [
        IFELSE :e = "lost [RULEOUT :spot  OUTPUT $SEARCH :thing] [OUTPUT $SEARCH :thing]]]]
END

; ---- WANDER: new spots until the seconds are used, at most 6 s a spot
TO $WANDER.START :seconds
  LOOKFOR "
  OUTPUT $WANDER TIMER + :seconds
END

TO $WANDER :until
  IFELSE (:until - TIMER) < 1 [OUTPUT "done] [OUTPUT $WANDER.GO :until WANDERSPOT]
END

TO $WANDER.GO :until :spot
  IFELSE EMPTY? :spot [WAIT 1  OUTPUT $WANDER :until] [
    GOTO.FOR :spot $FOR :until - TIMER
    IFELSE ENDED = "blocked [OUTPUT "blocked] [OUTPUT $WANDER :until]]
END

TO $FOR :s
  IFELSE :s > 6 [OUTPUT 6] [IFELSE :s < 1 [OUTPUT 1] [OUTPUT :s]]
END

; ---- EXPLORE: the edges of the unseen floor until none is left
TO $EXPLORE.START
  LOOKFOR "
  OUTPUT $EXPLORE.TO EDGES
END

TO $EXPLORE.TO :edges
  IFELSE EMPTY? :edges [OUTPUT "done] [
    GOTO FIRST :edges
    IFELSE ENDED = "blocked [OUTPUT "blocked] [
      IFELSE ENDED = "person [WAIT 1  OUTPUT $EXPLORE.TO :edges] [OUTPUT $EXPLORE.TO EDGES]]]
END
```

- [ ] **Step 1: Write the running cases** (`library: on`, the scripted engine's `answers` / `skill_ends`, Tank Logo
  LLD §31.11): found from memory; the second remembered spot after the first is gone; found after the look round;
  a maybe that is not it (`RULEOUT`, then the next); three missed tries; lost then found again; **30 lost / seen
  cycles with no 7011** (Review Focus 1 - also asserts `Vm::maxDepth()` ≤ 6 plus the child's own frames); nothing anywhere → 7050; seen only outside → 7054; a sonar stop → 7024; an unreachable
  `UNSEEN` spot then the next; `WANDER 3` with an empty `WANDERSPOT` then a spot; `EXPLORE` with two edges then none;
  `FIND? "ball` TRUE and FALSE. Each case lists the asks and moves in its `does`.
- [ ] **Step 2: Run**: `cd logo && uv run logogen write` and `cd firmware/esp32 && pio test -e native -f
  test_logo_running -f test_logo_library`. Expected: the cases FAIL against the one-line Task 4 library.
- [ ] **Step 3: Put the library text above into `logo/library/library.logo`**, regenerate, and fix what the cases
  show (each fix to the text is a ledger line).
- [ ] **Step 4: Run** `pio test -e native` and `cd logo && uv run pytest -q`. Expected: all pass; the image's counts
  are printed and inside `library_limits`.
- [ ] **Step 5: Commit** `feat(logo): the built-in library - FIND, FIND?, WANDER and EXPLORE in Tank Logo`.

### Task 9: The developer switch on the bridge, and the library on `/logo`

**Files:**
- Modify: `firmware/esp32/src/core/ws_codec.h`, `ws_codec_person.cpp` (or `ws_codec_keys.cpp`: `logo_lib`),
  `core/ws_json.h/.cpp` (`jsonCalib` gains `logo_lib`, the welcome gains it), `app/settings_controller.h/.cpp`,
  `net/motion_store.h/.cpp` (`saveLogoLib` / load), `net/logo_worker.cpp` (the image at boot, the atomic),
  `logo/check_box.h/.cpp` (`clear()`), `net/link_task.cpp`, `src/host/host_bridge.cpp` (the same hooks - the wiring
  checklist, R37.2.1), `logo/program_names.h/.cpp` (`Example::library`, the `library` built-in), `app/logo_actions.cpp`
  (`doList` adds `"library":true`), `web/settings.html` (a Developer group), `web/logo.js` / `logo.html` (read-only
  `library` with "Copy to edit", "Logo FIND" by the program name)
- Test: `test_settings_controller`, `test_logo_box`, `test_logo_controller`, the web tests under `web/test/`

**Interfaces:**
- Produces: `WsCommand::has_logo_lib`, `logo_lib`; `SettingsHooks::set_logo_lib(bool) -> bool` (false: no image),
  `SettingsHooks::logo_running() -> bool`; `CheckBox::clear()`; `ports::saveLogoLib(bool)`, `loadLogoLib()`.

- [ ] **Step 1: Write the failing tests** (R37.4): `calib {"logo_lib": true}` from a non-driver → `kNotOwner`; while a
  program runs → `kBusy`; with no image → `kUnavailable`; accepted → saved, confirmed, `calib`'s reply carries
  `"logo_lib":true`; a change empties the `CheckBox` so a RUN of the old check gets "check again" (Review Focus 3);
  the list has `library` read-only; a saved program named `library` is renamed like the other built-ins'
  (`renameShadowed`).
- [ ] **Step 2: Run**: `pio test -e native -f test_settings_controller -f test_logo_box -f test_logo_controller`.
  Expected: FAIL.
- [ ] **Step 3: Implement.** At boot the Logo worker builds the `LibraryImage` once in PSRAM (a failure is logged
  "library 70xx line n"); `logo_lib` loads from NVS into an atomic; the worker passes `caps.library` from it and the
  image to `checkProgram`. The `/settings` toggle reads "FIND / WANDER / EXPLORE in Logo (testing)".
- [ ] **Step 4: Run** `pio test -e native`, `pio run -e esp32s3` (with the temporary `secrets.h` placeholder from
  `secrets.example.h`, deleted afterwards; never print the OTA password), `python scripts/pack_web.py` (budgets),
  the web tests. Expected: all pass; `/logo` ≤ 35 KB and `/settings` ≤ 36 KB gzipped (if over, stop and ask the
  owner - only the owner raises a budget). Write down flash before / after.
- [ ] **Step 5: Commit** `feat(bridge): the developer switch logo_lib and the library on /logo`.

### Task 10: The sim both ways - `cq-logo-run --library on`, `compare.py --library both`

**Files:**
- Modify: `firmware/esp32/src/host/runner_main.cpp`, `src/host/host_bridge.cpp`, `tools/sim/compare.py`,
  `tools/sim/host_link.py` (passes `--library`), `tools/sim/README.md`
- Test: `firmware/esp32/test/test_host_runner/test_main.cpp`, `ai-engine/tests/test_sim_compare.py`

**Interfaces:**
- `cq-logo-run --library on|off` (on: builds the image, `caps.library = true`; a bad image ends `{"code":-1,
  "why":"library"}`).
- `compare.py --library off|on|both`: `both` runs each case off then on with the same seed; `table.md` gets one row
  per case with both results, seconds, touches, cells visited, edges left and a **pass** column (Tank Logo LLD §31.9:
  the same result - found / 7050 / 7054 / 7024 -, time ≤ 1.2× today's, no touch; WANDER without touches and cells
  visited ≥ today's; EXPLORE ending with 0 edges left where today's ends done). A 7052 marked `stalled` counts as
  "run again", never as pass or fail.
- `RESULT` regex: `edges_left (-?\d+)`; a word the bridge ends (no `sim: word` line) gives `touches` from the run's
  own count, not blank (the two S1 minors).

- [ ] **Step 1: Write the failing tests:** host runner `test_find_runs_from_the_library` (a scripted engine on stdin
  answers `REMEMBER` with `[]`, `LOOKSTILL` TRUE, `WHERE` a spot, `APPROACH` done: the run ends 0 and the asks come in
  the library's order); `test_sim_compare`: `test_both_ways_compares_by_the_pass_rule` (fixtures: same result and
  1.1× → pass; 1.3× → fail; a touch → fail; 7052 stalled → "again"), `test_edges_left_minus_one_is_read`,
  `test_a_bridge_ended_word_keeps_its_touches`.
- [ ] **Step 2: Run**: `pio test -e native -f test_host_runner`; `cd ai-engine && uv run pytest
  tests/test_sim_compare.py -q -p no:randomly`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** both suites and `tools/sim/build_runner.sh`, then one case by hand on an idle laptop: `python
  tools/sim/compare.py tools/sim/sets/today.yaml --library both --only open-find-s0-t0 --out
  /private/tmp/claude-501/s/542561350626/scratchpad/sim-one` (only processes this run started are stopped, by pid).
  Expected: both rows present, the library row ends found.
- [ ] **Step 5: Commit** `feat(tools): the sim runs the library - cq-logo-run --library on, compare.py --library both`.

### Task 11: Tune the library in the sim until it passes

**Files:**
- Modify: `logo/library/library.logo` only (and its running cases when a change alters an order they pin);
  generated `library.h`
- Create: `ai-engine/sim/results/<run date>-library/results.jsonl`, `table.md` (the per-case recordings stay
  git-ignored)

- [ ] **Step 1: Check the laptop is idle** (`uptime`: load under 2; nothing else heavy running). If not, wait or ask
  the owner.
- [ ] **Step 2: Run the whole set both ways**: `python tools/sim/compare.py tools/sim/sets/today.yaml --library both
  --out ai-engine/sim/results/<date>-library` in the background; a canary runs beside each case (as S1). Expected:
  ~1.5 h (today's set took 44 min one way).
- [ ] **Step 3: Read the table.** For each failing case read its recording (`decisions.jsonl` and the runner's
  lines) and name the cause. A cause in the library → change `library.logo` (one change per cause, a ledger line
  each: the case, the cause, the change). A cause in the engine words → stop and bring it to the owner (it is a
  design change, not tuning). Known differences (Tank Logo LLD §31.9: `SPIN` `"no_room`, the glimpse pace, glimpses
  looked at only from where they were taken) are listed, not failures by themselves.
- [ ] **Step 4: After each change:** `pio test -e native -f test_logo_running -f test_logo_library`, then the
  failing cases alone (`--only`), then the whole set again. Stop when every case passes, or after **3 whole-set
  rounds**, and report the table to the owner either way.
- [ ] **Step 5: Commit** each library change `fix(logo): the library's <what> (sim case <name>)`, and the final
  results `test(sim): the library against today's words - <n> of 42 pass`.

### Task 12: Sizes and the as-built docs

**Files:**
- Modify: `docs/lld/tank-logo-lld.md` (§31.12 as built: the library's final text summary, the image's counts,
  flash before / after, `Program` growth in PSRAM, the source archive's bytes by `pack_source.py`'s method),
  `docs/lld/ai-engine-lld.md` (§31.8 as built: the memory changes, the `no_route` ruling, the sim table),
  `docs/lld/esp32-bridge-lld.md` (R37.5 as built, with a Mermaid class diagram of `LibraryImage` / `Program` /
  `CheckBox` / `SettingsController` as built), `docs/design-notes.md` (§303: every ruling of this plan, the numbers),
  `CLAUDE.md` (the plans-table row and a status line), `docs/dev-setup.md` §4c (`--library both`),
  `tools/sim/README.md`
- [ ] **Step 1: Measure** and write the numbers (each with how it was measured).
- [ ] **Step 2: Run everything**: the engine suite + ruff + pyright, `pio test -e native`, `test_host_runner`, the
  size check, `pio run -e esp32s3`, `pack_web.py`, `cd logo && uv run pytest -q && uv run logogen check`. Expected:
  all pass.
- [ ] **Step 3: Commit** `docs: Plan S2 as built - the library, its numbers (design-notes §303)` and push the
  branch.
