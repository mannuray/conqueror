# Plan N11 - the engine words (Spec 11 Part 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give Tank Logo a word for every engine capability a search needs (questions about the map and the things,
and small safe moves), so FIND / WANDER / EXPLORE can later be written in Logo (Spec 11 Part 3).

**Architecture:** The words, their kinds and their ends are one table (Tank Logo LLD §29.2-§29.3). Questions go
`skill_ask` → `skill_answer` (a list answer read into a fixed `WireList` on the link task, built into the list pool);
moves go `skill_start` under the R26 lease and end with `skill_done {ended, value}`; `LOOKFOR` and `AREA` are
settings sent at once (`skill_look`, `skill_area`); every run starts with `skill_run`, and the engine owns the run
frame. On the engine a `RunBook` keeps one run's search memory, `WordQuestions` answers without side effects off the
event loop, and five moves are taken out of `RoamSkill`.

**Tech Stack:** C++17 (ESP32-S3; `env:native` host tests with Unity), `logogen` (Python, uv), the AI engine (Python
3.12, uv, asyncio, pytest, ruff, pyright strict).

**Spec:** `docs/superpowers/specs/2026-11-29-11-logo-brain-design.md` §4 (amended 2026-12-07); design
`docs/lld/tank-logo-lld.md` §29, `docs/lld/esp32-bridge-lld.md` R35, `docs/lld/ai-engine-lld.md` §29;
`docs/design-notes.md` §274-§275.

**Branch:** `plan-s11-engine-words` (worktree `~/code/conquorer/wt/plan-s11-engine-words`), stacked on
`plan-n10-lists`. Execution: native, one Opus final review (owner's standing rule).

## Global Constraints

- Generated files are never edited by hand: change `logo/spec/*`, run `cd logo && uv run logogen write`.
- Safety unchanged under every word: the keep-out and game mode (R34), the Uno's brake, the deadman, link loss,
  STOP from any page, the play area. The lease rules of R26.1 stay exactly as they are.
- The old words keep their old ends: `FIND` 7050 / 7051 / 7054 / 7055, `SETXY` 7054 / 7055, `blocked` 7024 unless
  `BLOCKED?`; `SEE?` / `HOWFAR` 300 ms → FALSE / -1. Only the new moves report through `ENDED`.
- End words (generated, `words.yaml` `end_words:`): `done seen glimpse nearer blocked person outside_area no_route
  time no_room lost`; `ENDED` is the empty word before the first move of a run.
- New errors: **7067 "{word} needs a spot - two numbers like [30 50]."**, **7068 "I don't know a place called
  {thing}."**; a map question with no answer in **1000 ms** (`kMapAskMs`) → 7052; `no_frame` → 7052; `stale` → 7064.
- List answers: ≤ 8 spots (`MAYBES`, `EDGES`), ≤ 6 glimpses `[[x y] lo hi]`; engine frames under 200 B inbound
  (trimmed to ≤ 190 B); `WireList` 64 tokens, depth ≤ 3.
- `SkillKind`'s new kinds go **before `kFace`**; "a game word" is `isGameWord(kind)` everywhere.
- A person (owner, §275.4): `GOTO` / `GOTO.NEAR` / `GOTO.FOR` / `APPROACH` stop before 30 cm of a seen person and
  end `"person`, outside game mode too; `BLOCKED?` stays the sonar's.
- `LOOK AHEAD` = pan 0, tilt -15 (`words.yaml` `look_deg`), equal to the engine's driving tilt.
- Checks: `cd firmware/esp32 && pio test -e native` all pass and `pio run -e bridge` builds (size check in the hook);
  `cd logo && uv run pytest -q && uv run logogen check`; `cd ai-engine && uv run pytest -q -p no:randomly`, `uv run
  ruff check`, `uv run ruff format --check`, `uv run pyright`.

## Review Focus

1. A program ends (STOP, 7052) while a list answer or a `skill_done` for its last word is still on the way: the next
   run never takes it (ids and `run` numbers) - Task 4's `test_late_answer_after_stop_is_dropped`.
2. A launched part asking `MAYBES` every tick while the main program's `GOTO` drives: `skill_drive` never gaps past
   300 ms and answers stay in order - Task 8's `test_questions_during_a_move_keep_the_drive_stream`.
3. An engine restarted mid-run: frame words end 7052, but `SEE?` / `FIND` keep working - Task 5's
   `test_no_frame_only_for_frame_words` and Task 4's running case.
4. A spot with fractions or out of range (`GOTO [10.6 2000]`), computed at run time: 7067 for range, rounding as
   `SETXY` - Task 3's running cases.
5. A person walking into a `GOTO.NEAR` 20 cm approach outside game mode: it ends `"person` at 30 cm, never
   closer - Task 9's `test_goto_near_stops_for_a_person`.

---

### Task 1: The words in `words.yaml`, the checker and the conformance cases

**Files:**
- Modify: `logo/spec/words.yaml` (the words of Tank Logo LLD §29.2 at level 3 with `needs`, `group: move` for the
  moving ones; `end_words:`; `look_deg` `AHEAD: [0, -15]` and `presets.look` gains `AHEAD`; errors 7067, 7068),
  `logo/generator/logogen/*` (emit `end_words` as an `EndWord` enum + names table; the new input kinds `spot`,
  `place`), `logo/spec/tests/*.yaml` (cases)
- Modify: `firmware/esp32/src/logo/checker*.cpp` (a literal spot input: two numbers in range else 7067; the person
  refusal for the thing inputs of §29.2; `LOOKFOR "` allowed)
- Regenerate: `cd logo && uv run logogen write`
- Test: `test_logo_conformance`, `test_logo_checker`, `cd logo && uv run pytest -q`

**Interfaces:**
- Produces: generated `logo::gen::EndWord` (`kNone, kDone, kSeen, kGlimpse, kNearer, kBlocked, kPerson,
  kOutsideArea, kNoRoute, kTime, kNoRoom, kLost`) and `const char* endWordName(EndWord)` /
  `bool endWordFrom(const char*, EndWord*)`; generated word ids for every new word; `Preset` `kAhead`.

- [ ] **Step 1: Write the failing cases** (`logo/spec/tests/`, `tank: {ai: true, things: {ball: [ball]}}`):
  `GOTO [1 2 3]` → 7067; `GOTO 5` → 7067; `GOTO [10 20]` fine; `GOTO "door` fine (a place name);
  `LOOKFOR "person` → 7053; `LOOKFOR "` fine; `LAUNCH [GOTO [0 10]]`, `LAUNCH [LOOKFOR "ball]`,
  `LAUNCH [MISSED [0 0]]` → 7057; `LAUNCH [SAY POS]` fine; `SAY CHECK "ball [10 10]` fine;
  `CHECK "ball [10 10]` alone → 7004; `TO CHECK END` → reserved; `GOTO.NEAR [0 10] 10` → 7025 (cm 20-150);
  `APPROACH "ball 20` → 7025 (28-100); `SPIN 400` → 7025; `LOOKSTILL 100 1` → 7025; with `ai: false` → 7020.
- [ ] **Step 2: Run** `cd logo && uv run pytest -q` and `cd firmware/esp32 && pio test -e native -f test_logo_conformance -f test_logo_checker` — Expected: FAIL (unknown words).
- [ ] **Step 3: Implement** the yaml entries, the generator's `end_words` / input kinds, the checker rules; run `uv run logogen write`.
- [ ] **Step 4: Run** the same commands plus `uv run logogen check` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(logo): the engine words in words.yaml and the checker (Tank Logo LLD §29.2)`.

### Task 2: The wire on the bridge - `WireList`, the codec, the messages, a deadline per question

**Files:**
- Create: `firmware/esp32/src/core/wire_list.h`, `wire_list.cpp`
- Modify: `core/ws_codec_keys.cpp` / `ws_codec.cpp` (`value` as a list into a `WireList` beside the `WsCommand`;
  `skill_done` `ended` / `value`; `skill_failed` `no_frame` / `no_place`), `core/ws_json_skill.{h,cpp}`
  (`jsonSkillRun`, `jsonSkillLook`, `jsonSkillArea`, asks with `run` and `thing` / `at`, starts of the new skills
  with `run`, `to`, `place`, `cm`, `s`, `deg`, `pan`, `ms`, `thing`, `at`, `look_for`; `area` leaves the start;
  `FwdLeft` removed), `core/skill_hub.{h,cpp}` (`m_ask {id, q, deadline_ms}`; `kAskMs` 300 for `see?` / `howfar` /
  `back_ok`, `kMapAskMs` 1000 for the rest, used by `answerFor` and `tick`)
- Test: `test_ws_codec`, `test_ws_json`, `test_skill_hub`

**Interfaces:**
- Consumes: Task 1's `EndWord`, `endWordFrom`.
- Produces: `struct WireList { enum class K : uint8_t { kOpen, kNum, kClose }; struct Tok { K k; int32_t n; };
  Tok toks[64]; uint8_t n; bool push(K, int32_t); }`; `bool parseWireList(const char* json, size_t len, WireList*)`;
  `struct MoveEnd { EndWord ended = EndWord::kNone; bool has_value = false; bool value = false; }`;
  `SkillHub::ask(id, AskQ, const AskArg&, uint16_t run, uint32_t now)`; `SkillHub::runStart(uint16_t run)`,
  `look(run, thing)`, `area(run, r_m)` returning JSON; `SkillHub::onAnswer(fd, id, const Answer&)` where
  `Answer {kind: kBool|kNum|kList|kAck; int32_t n; WireList list}`.

- [ ] **Step 1: Write the failing tests:** `test_wire_list_spots` (`[[120,40],[-30,200]]` → 10 tokens),
  `test_wire_list_empty` (`[]` → 2), `test_wire_list_limits` (8 spots → 34 accepted, 6 glimpses `[[x,y],lo,hi]` → 50
  accepted; 65 tokens, depth 4, `1.5`, `"a"` refused); `test_codec_answer_list`, `test_codec_done_ended_and_value`,
  `test_codec_done_unknown_ended_is_bad_field`, `test_codec_frame_199_read_200_refused`;
  `test_json_skill_run_look_area` (and `"thing":""`, `"r_m":0`), `test_json_start_goto_fields`,
  `test_json_start_check_largest_fits_out_max`; `test_hub_map_answer_after_600ms_taken`,
  `test_hub_map_answer_after_1000ms_dropped`, `test_hub_see_answer_after_400ms_dropped`,
  `test_hub_lookstill_takes_and_returns_lease`, `test_hub_stop_during_goto_sends_skill_end_stop`.
- [ ] **Step 2: Run** `cd firmware/esp32 && pio test -e native -f test_ws_codec -f test_ws_json -f test_skill_hub` — Expected: build FAIL (no `wire_list.h`).
- [ ] **Step 3: Implement** per bridge LLD R35.2-R35.3. The list is parsed on the link task from `LinkCommand.text`,
  never inside `WsCommand` (it is also built on the httpd task).
- [ ] **Step 4: Run** the same command — Expected: PASS.
- [ ] **Step 5: Commit** `feat(bridge): the engine words' wire - list answers, new messages, a deadline per question (bridge LLD R35)`.

### Task 3: Compiling the words - effects, end words as values, the simulator

**Files:**
- Modify: `firmware/esp32/src/logo/program.h` (`AskQ` gains `kPos … kMissed`; `SkillKind` becomes `kFind, kWander,
  kExplore, kSetxy, kGoto, kGotoNear, kGotoFor, kApproach, kSpin, kLookStill, kCheck, kFace, kEscape, kFollow`;
  `bool isGameWord(SkillKind)`; `EffectKind::kSetting` for `LOOKFOR`; `kEndWordBase` 0x30000000), `logo/words*`
  / `WordView` (reads an end-word value), `logo/effects_ai.cpp` (`Mapper`: spot inputs → 7067 or two whole cm,
  rounded; a place name; `look_for`), `ws_json_skill.cpp` / `run_controller.cpp` (the `>= kFace` tests →
  `isGameWord`), `logo/compiler*.cpp`, `logo/sim*.cpp` (preview rules of Tank Logo LLD §29.6)
- Test: `test_logo_effects`, `test_logo_compiler`, `test_logo_sim`, `test_logo_vm`

**Interfaces:**
- Consumes: Task 1's word ids and `EndWord`.
- Produces: `Value endWordValue(EndWord)`; `SkillCall` gains `to_x_cm, to_y_cm, place, cm, s, deg, pan, ms, thing,
  at_x_cm, at_y_cm, look_for` and loses `to_fwd_cm / to_left_cm / area`; `AskCall {q, thing, at_x_cm, at_y_cm}`.

- [ ] **Step 1: Write the failing tests:** `test_goto_is_not_a_game_word` (`isGameWord(kGoto) == false`,
  `isGameWord(kFace) == true`); `test_mapper_spot_rounds_like_setxy` (`[10.6 -3.4]` → 11, -3);
  `test_mapper_spot_out_of_range_7067` (`[10 2000]`, `[1 2 3]`, `[]`, `"a` → 7067);
  `test_end_word_value_equals_word` (`endWordValue(kSeen) = "seen` TRUE, `SAY` prints `seen`, `WORD?` TRUE);
  `test_sim_goto_literal_draws_dashed_line`, `test_sim_check_ends_unknown`, `test_sim_questions_give_empty`,
  `test_sim_ended_gives_done`.
- [ ] **Step 2: Run** `pio test -e native -f test_logo_effects -f test_logo_compiler -f test_logo_sim -f test_logo_vm` — Expected: FAIL.
- [ ] **Step 3: Implement** per Tank Logo LLD §29.2, §29.3 (the value), §29.6.
- [ ] **Step 4: Run** the same command and the whole `pio test -e native` — Expected: PASS (the game words' tests
  unchanged).
- [ ] **Step 5: Commit** `feat(logo): compile the engine words; end words are word values (Tank Logo LLD §29.3, §29.6)`.

### Task 4: Running the words - `ENDED`, settings, lists from answers, the run frame

**Files:**
- Modify: `firmware/esp32/src/logo/run_controller.{h,cpp}` (`m_ended`, `m_new_move`, `m_look_for`; `answerList`;
  `onSkillEnd(SkillEnd, const MoveEnd&)`: a new move's ends go to `m_ended`; the bridge's `kBlocked` with
  `m_new_move` → `"blocked` and `m_blocked`, no 7024; `LOOKSTILL` / `CHECK` push `value` (FALSE when absent);
  map questions' deadline `kMapAskMs` → 7052), `app/logo_controller.cpp` / `app/logo_skills.cpp` (`skill_run` at
  every run start while a server is connected; `skill_look` / `skill_area` at once; `onSkillAnswer` hands a
  `WireList` to `answerList`; `SETXY` sends its run-frame spot), `logo/relative.h` (removed) and its tests in
  `test_logo_odometry`, `logo/spec/tests/running.yaml` (cases; the fake world gains list answers, `ended`, `value`
  and the bridge-side sonar stop)
- Test: `test_logo_running`, `test_logo_run`, `test_logo_controller`, `test_logo_lists`

**Interfaces:**
- Consumes: Task 2's `WireList`, `MoveEnd`, `SkillHub` messages; Task 3's `SkillCall` / `AskCall`, `endWordValue`.
- Produces: `RunOut RunController::answerList(const WireList&)`; `RunOut RunController::onSkillEnd(SkillEnd, const
  MoveEnd&)`; `uint16_t LogoController::runNumber() const`.

- [ ] **Step 1: Write the failing running cases** (Tank Logo LLD §29.7): `GOTO [100 0]  SAY ENDED` with the sonar's
  stop → `blocked`, no 7024, `BLOCKED?` TRUE; with `ended: no_route` → `no_route`; with `ended: person` →
  `person`, `BLOCKED?` FALSE; `SETXY 100 0` with the sonar's stop → 7024; `FIND "ball` not found → 7050;
  `SAY ENDED` first → empty; `SAY FIRST MAYBES "ball` with `[[120 40] [-30 200]]` → `120 40`; answer at 600 ms taken;
  none in 1 s → 7052; `IF SEE? "ball [BEEP]` with none in 300 ms → no beep; `IF LOOKSTILL 45 1 [BEEP]` with
  `value: true` → beep, without → none; `LOOKFOR "ball  GOTO [0 100]` → `look_for: ball`, after `LOOKFOR "` absent;
  `SETXY 30 50` → `to: [30, 50]` after a `FORWARD 50`; `AREA 2` → `skill_area 2`; every run → `skill_run` first;
  `FIND "ball` with a `no_frame` engine still runs; `GOTO [10 0]` with `no_frame` → 7052; `GOTO "attic` with
  `no_place` → 7068; STOP during `GOTO` → 7040 and `skill_end stop`.
- [ ] **Step 2: Write the failing unit tests:** `test_answer_list_built_in_pool` (8 spots, the pool nearly full →
  collects first; full → 7035); `test_late_answer_after_stop_is_dropped` (Review Focus 1: a `skill_answer` / `skill_done`
  for the ended run's id after STOP and a new RUN is ignored).
- [ ] **Step 3: Run** `cd logo && uv run logogen write`, then `pio test -e native -f test_logo_running -f test_logo_run -f test_logo_controller -f test_logo_lists -f test_logo_odometry` — Expected: FAIL.
- [ ] **Step 4: Implement** per Tank Logo LLD §29.3-§29.5 (all on the link task).
- [ ] **Step 5: Run** the same command, the whole `pio test -e native`, and `pio run -e bridge` — Expected: PASS,
  builds (note the flash % in the ledger).
- [ ] **Step 6: Commit** `feat(logo): ENDED, LOOKFOR, list answers and the engine's run frame on the runner (Tank Logo LLD §29.3-§29.5)`.

### Task 5: The engine's run frame, the `RunBook` and the new messages

**Files:**
- Create: `ai-engine/src/conqueror_ai/app/run_book.py`
- Modify: `domain/drive/places.py` (`RunFrame`), `adapters/skill_link.py` (events `Run(run)`, `Look(run, thing)`,
  `Area(run, r_m)`; `Ask` gains `run`, `at`; `Start` gains `run`, `to` as `[x, y]`, `place`, `cm`, `s`, `deg`, `pan`,
  `ms`, `at`, `look_for`; `answer(id, value: bool | int | list)`; `done(id, ended=None, value=None)`),
  `app/serve.py` (`_on_run`, `_on_look`, `_on_area`; `no_frame` for frame requests with an unknown run; `skill_call`
  converts `setxy` with `RunFrame`; `_drive_word` takes the area from the `RunBook`), `app/world.py` (`goal` is a view
  of `RunBook.look_for`; an old `find` sets it and puts the old one back), `adapters/lease_driver.py` (the `stale`
  comment says 7064)
- Test: `tests/test_run_book.py` (new), `tests/test_skill_link.py`, `tests/test_serve.py`

**Interfaces:**
- Produces: `class RunFrame: origin: Pose; def to_map(self, spot: tuple[float, float]) -> XY; def to_run(self, pose:
  Pose) -> tuple[float, float]`; `class RunBook: run: int | None; frame: RunFrame | None; area: Area | None;
  look_for: str | None; looked: LookedFloor; edges_reached: set[Cell]; maybes: dict[str, Candidates];
  glimpses: dict[str, GlimpseBook]; visited: VisitLog; def start(self, run: int) -> None; def on_pose(self, pose:
  Pose) -> None; def set_area(self, r_m: float, pose: Pose) -> None; def ruleout(self, spot: XY) -> None; def
  missed(self, spot: XY) -> None`; `ServeApp.book: RunBook`.

- [ ] **Step 1: Write the failing tests:** `test_run_frame_to_map_turned_90` (origin heading 90° left: `to_map((0,
  100))` is 1 m ahead of it), `test_run_frame_round_trip`, `test_request_before_first_pose_is_no_frame`;
  `test_run_book_start_clears_all_but_memory` (looked, maybes, glimpses, area cleared; `ThingMemory` kept);
  `test_goal_follows_look_for`, `test_old_find_puts_look_for_back`; `test_area_between_moves`
  (`skill_area` then a question sees the area); `test_link_parses_run_look_area`, `test_link_start_new_fields`,
  `test_link_answer_list`, `test_link_done_ended_value`; `test_no_frame_only_for_frame_words` (Review Focus 3: an ask
  `maybes` with an old run → `no_frame`; `see?` and `find` with no run work); `test_setxy_lands_where_it_did`
  (`to: [0, 100]` from a run started at a known pose → the same map point as today's `fwd 100`).
- [ ] **Step 2: Run** `cd ai-engine && uv run pytest -q -p no:randomly tests/test_run_book.py tests/test_skill_link.py tests/test_serve.py` — Expected: FAIL.
- [ ] **Step 3: Implement** per AI engine LLD §29.2-§29.3 (fields not yet filled by pictures stay empty here; Task 6
  fills them).
- [ ] **Step 4: Run** the same command, then the whole engine suite, ruff, pyright — Expected: PASS.
- [ ] **Step 5: Commit** `feat(ai-engine): one run frame and the RunBook; skill_run / skill_look / skill_area (AI engine LLD §29.2-§29.3)`.

### Task 6: The search memory moves into the `RunBook`; pure picks

**Files:**
- Modify: `domain/drive/goals.py` (`SearchGoal` and `WanderGoal`: `pick(...) -> XY | None` without side effects +
  `commit(spot)`; `destination` = `pick` then `commit`; their state from the `RunBook`), `domain/drive/roam.py`
  (`RoamSkill` takes the `RunBook`'s looked floor, candidates, glimpses, visited instead of its own),
  `app/world.py` (marks looked floor from every still picture while a run is live, with `camera_pan_left_deg`;
  maybes and glimpses of `look_for` into the `RunBook` between words), `app/serve.py` (`word_skill` passes the
  `RunBook`)
- Test: `tests/test_drive_goals.py`, `tests/test_drive_roam.py`, `tests/test_drive_roam_sim.py`, `tests/test_world.py`,
  the replay tests

**Interfaces:**
- Consumes: Task 5's `RunBook`.
- Produces: `SearchGoal.pick(now_s, at, cost, planner, book) -> XY | None`, `SearchGoal.commit(spot, book) -> None`;
  the same pair on `WanderGoal`; `RunBook.looked.mark(at, pan_deg, cam_x_m)`.

- [ ] **Step 1: Write the failing tests:** `test_pick_twice_same_spot_no_side_effects` (Search and Wander);
  `test_looked_floor_marked_by_any_still_picture` (no word running, a run live: floor marked);
  `test_glimpses_gathered_between_words` (after `skill_look`, a turning picture's glimpse lands in the book);
  `test_roam_shares_book_with_questions` (a `find` sees floor looked at before it).
- [ ] **Step 2: Run** the test files above — Expected: FAIL.
- [ ] **Step 3: Implement** per AI engine LLD §29.3, §29.6. `RoamSkill`'s behaviour must not change.
- [ ] **Step 4: Run** the whole engine suite (`RoamSkill`'s own tests and the Z6-Z10 replays unchanged), ruff,
  pyright — Expected: PASS.
- [ ] **Step 5: Commit** `refactor(ai-engine): the search memory lives in the RunBook; goals pick without side effects (AI engine LLD §29.3, §29.6)`.

### Task 7: The questions - `WordQuestions`

**Files:**
- Create: `ai-engine/src/conqueror_ai/app/word_questions.py`
- Modify: `app/serve.py` (`_on_ask` answers the new `q`s with `await asyncio.to_thread(...)` over a snapshot; a
  person word → `unknown_thing`), `adapters/skill_link.py` (encode, then drop the farthest items until ≤ 190 B)
- Test: `tests/test_word_questions.py` (new), `tests/test_skill_link.py`

**Interfaces:**
- Consumes: Task 5's `RunBook`, `RunFrame`; Task 6's `pick`.
- Produces: `def answer(q: str, arg: str | tuple[int, int] | None, snap: WorldSnapshot, book: RunBook) -> bool | int
  | list[object]` (run-frame whole cm; ≤ 8 spots, ≤ 6 glimpses).

- [ ] **Step 1: Write the failing tests** (a fixed map): `test_unseen_nearest_by_route_not_line` (a wall between);
  `test_edges_sorted_by_route_max_8`; `test_only_inside_the_area`; `test_maybes_of_another_thing`;
  `test_glimpses_run_frame_bearings`; `test_free_false_on_low_mark`; `test_inarea_true_without_area`;
  `test_person_word_unknown_thing`; `test_ruleout_marks_memory_gone_third_time_kept`;
  `test_ruleout_then_failed_check_counts_one_try`; `test_answer_fits_190_bytes` (8 spots at ±1000; 6 glimpses at
  ±1000 / ±180 trimmed); `test_pos_in_run_frame`; `test_where_seen_now_else_empty` (a sighting 0.6 s old → `[]`);
  `test_remember_nearest_of_run_and_home`; `test_wanderspot_free_away_from_visited`.
- [ ] **Step 2: Run** `uv run pytest -q -p no:randomly tests/test_word_questions.py tests/test_skill_link.py` — Expected: FAIL.
- [ ] **Step 3: Implement** per AI engine LLD §29.4.
- [ ] **Step 4: Run** the whole engine suite, ruff, pyright — Expected: PASS.
- [ ] **Step 5: Commit** `feat(ai-engine): the map questions, pure and off the loop (AI engine LLD §29.4)`.

### Task 8: The moves - `GotoMove`, `SpinMove`, `LookStillMove`

**Files:**
- Create: `ai-engine/src/conqueror_ai/domain/drive/moves.py`
- Modify: `domain/drive/roam.py` (the shared parts - plan, drive, stuck / recover, glimpse, nearer - become functions
  both use), `app/serve.py` (`word_skill` builds the moves; `skill_done` with `ended` / `value`; `_save_home` at most
  every 10 s for the new moves; `word_log` / `call_of` record `skill_run` / `skill_look` / `skill_area`, questions with
  answers, the new fields), `domain/drive/limits.py` or the driving-tilt home (one `DRIVE_TILT_DEG` used by moves,
  `RoamSkill` and `person_walk.py`)
- Test: `tests/test_moves.py` (new), `tests/test_serve.py`

**Interfaces:**
- Consumes: Tasks 5-7.
- Produces: `class GotoMove(Skill)` (`to: XY | None, place: str | None, near_cm: float | None, for_s: float | None,
  look_for: str | None`), `class SpinMove(Skill)` (`deg`), `class LookStillMove(Skill)` (`pan_deg`, `ms`); their
  `Result` carries `ended: str` and `value: bool | None`.

- [ ] **Step 1: Write the failing tests** (the replay fixtures of Plans Z6-Z10): `test_goto_ends_seen_mid_route`;
  `test_goto_ends_glimpse`; `test_goto_ends_nearer`; `test_goto_no_route_boxed_in` (→ `no_route`);
  `test_goto_for_ends_time`; `test_goto_outside_area`; `test_goto_unknown_place_no_place`;
  `test_goto_near_camera_on_spot`, `test_goto_camera_ahead_at_end`; `test_spin_no_room_by_wall`;
  `test_lookstill_true_when_look_for_seen_camera_stays`; `test_questions_during_a_move_keep_the_drive_stream`
  (Review Focus 2: 10 `edges` asks during a `goto`; `skill_drive` gaps < 300 ms); `test_drive_tilt_equals_ahead_preset`
  (reads `logo/spec/words.yaml`); `test_replay_log_has_new_messages`; `test_home_saved_at_most_every_10s`.
- [ ] **Step 2: Run** `uv run pytest -q -p no:randomly tests/test_moves.py tests/test_serve.py` — Expected: FAIL.
- [ ] **Step 3: Implement** per AI engine LLD §29.5.
- [ ] **Step 4: Run** the whole engine suite (`RoamSkill` unchanged), ruff, pyright — Expected: PASS.
- [ ] **Step 5: Commit** `feat(ai-engine): GOTO, SPIN and LOOKSTILL moves taken out of RoamSkill (AI engine LLD §29.5)`.

### Task 9: The moves - `ApproachMove`, `CheckMove`, and the person rule

**Files:**
- Modify: `domain/drive/moves.py`, `domain/drive/roam.py` (chase and check shared), `app/serve.py`
- Test: `tests/test_moves.py`

**Interfaces:**
- Consumes: Task 8's moves and shared functions.
- Produces: `class ApproachMove(Skill)` (`thing`, `cm`), `class CheckMove(Skill)` (`thing`, `at: XY`); the person
  rule as one function used by `GotoMove` and `ApproachMove`: `def person_too_close(world_person, at, ahead_m) -> bool`
  (30 cm).

- [ ] **Step 1: Write the failing tests:** `test_approach_done_at_cm`; `test_approach_lost_leaves_maybe`;
  `test_check_found_on_two_close_pictures_remembered`; `test_check_not_found_rules_nothing_out`;
  `test_check_camera_stays_on_spot`; `test_goto_near_stops_for_a_person` (Review Focus 5: a person walks in during a
  20 cm `goto_near` → `person`, never under 30 cm); `test_approach_stops_for_a_person`;
  `test_spin_not_stopped_by_a_person`; `test_person_rule_outside_game_mode`.
- [ ] **Step 2: Run** `uv run pytest -q -p no:randomly tests/test_moves.py` — Expected: FAIL.
- [ ] **Step 3: Implement** per AI engine LLD §29.5 and design-notes §275.4.
- [ ] **Step 4: Run** the whole engine suite, ruff, pyright — Expected: PASS.
- [ ] **Step 5: Commit** `feat(ai-engine): APPROACH and CHECK moves; moves stop 30 cm from a person (AI engine LLD §29.5, design-notes §275.4)`.

### Task 10: Timing under load, the saved programs, the tank check (stand), as built

**Files:**
- Create: `tools/smoke/ask_time.py` (asks each map question 50 times through the bridge and prints median / p90 /
  max answer time and the longest `skill_drive` gap during a `GOTO`)
- Modify: `docs/design-notes.md` (§276: results), the three LLDs (as built notes)

- [ ] **Step 1: Before flashing:** `uv run python tools/smoke/logo.py list --host 192.168.31.167` and check each saved
  program against the new reserved names (Tank Logo LLD §29.2); report any clash to the owner and wait.
- [ ] **Step 2: Flash** the bridge by OTA (the OTA password rules), start the helper; check `uptime` and the AGE line.
- [ ] **Step 3: Measure** `ask_time.py` on a quiet laptop and on a busy one (say how each was made busy). Expected:
  map answers p90 < 1000 ms quiet; `skill_drive` gaps < 300 ms. If the busy p90 passes 1000 ms, record it and ask
  the owner (raise `kMapAskMs`, or accept).
- [ ] **Step 4: Stand check** (tank on the stand, tracks off the ground; say what moves first): from `/logo`,
  `SAY POS`, `SAY UNSEEN`, `SAY EDGES`, `LOOKFOR "ball  SAY LOOKSTILL 45 1  LOOK AHEAD`, `SPIN 90  SAY ENDED`,
  `GOTO [0 30]  SAY ENDED`, STOP during a `GOTO` → 7040. Record what each said.
- [ ] **Step 5: Floor check (owner runs it):** `AREA 2  LOOKFOR "ball  GOTO [0 150]  SAY ENDED` with the ball
  placed to one side (expect `seen`), `GOTO.NEAR <spot> 50  SAY CHECK "ball <spot>`, `APPROACH "ball 30`; a person
  stepping in front of a `GOTO` (expect `person`, never under 30 cm).
- [ ] **Step 6: Commit** `docs: Plan N11 tank checks (design-notes §276)` and push.
