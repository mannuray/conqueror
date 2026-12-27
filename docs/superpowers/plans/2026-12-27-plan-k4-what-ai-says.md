# Plan K4 — What `/ai` says, word by word, and typed skill notes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (owner's choice: plans run natively, one fresh reviewer at the end). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/ai` says what each word is really doing (no more "I'm exploring the room." during the games and the moves), from one word table, and the skills hand their notes to the page and the log as a typed `SkillNotes` instead of an untyped dict.

**Architecture:** A `WORD_TALK` table in `domain/thinking.py` (word → purpose, sentence per state word, Why? process line per state word, time line) with a neutral default; FIND, EXPLORE, SETXY and RECOVER pinned unchanged. `Skill.debug() -> dict` becomes `Skill.notes() -> SkillNotes` (`domain/drive/notes.py`); every reader uses attributes; "no notes" is `None`. One line in `ai.html`.

**Tech Stack:** Python 3.12 (uv, pytest, ruff, pyright strict), plain JS page (`firmware/esp32/web`, node tests).

**Spec:** `docs/superpowers/specs/2026-12-25-14-structure-design.md` item 4; design `docs/lld/ai-engine-lld.md` §40 (the sentence table is §40.3 — copy it exactly); review `docs/reviews/2026-12-25-solid-arch-speed/engine-domain.md` A1, A3.

## Global Constraints
- No safety, timing, wire or decision change. No skill decides differently; only text and the notes' type change.
- FIND, EXPLORE, SETXY and the RECOVER sentence and Why? lines stay byte-identical (Task 1 pin).
- Moods only from `ai.html`'s `MOUTH`: happy excited curious puzzled busy sad tired thinking.
- New sentences contain no `{thing}`.
- `looked` is never written to `decisions.jsonl` (`test_runner.py:221`).
- The hook's checks pass on every commit (ruff 110, pyright strict, size check ≤4 parameters / ccn ≤10); never `--no-verify`.
- `ai.html` stays within its size-check line budget (920) and the packed `/ai` within `AI_BUDGET` (35 KB gz).

## Review Focus
1. A game word ended by the bridge (caught / held → silent lease end) shows "Ready to play!", never a stale running sentence — test in Task 3.
2. ESCAPE's back → turn → run flips do not give the page a new sentence each step — test in Task 3.
3. A finished move keeps its running sentence (no "Done!" between the library's moves); a failed move still says its failure — test in Task 3.
4. Why? is empty before a word's first tick (`None` notes, not an always-truthy dataclass) — test in Task 2.
5. A word with no thing of its own (games, LOOKFOR moves) never says "the thing" — test in Task 3.

---

### Task 1: Pins on today's code

**Files:**
- Create: `ai-engine/tests/test_thinking_pin.py`

**Interfaces:**
- Produces: `PIN_SAY`, `PIN_WHY` (dicts recorded from the base commit) that Tasks 2–3 must keep green.

- [ ] **Step 1:** Write `test_today_sentences_are_kept`: for word in (`find`, `explore`, `setxy`), phase in every `RoamState` and `Phase` value plus `None`, result in (`None`, `"done"`, every key of `REASON_TEXT`), thing in (`"ball"`, `None`): record `_thought(...)` as `(state, mood, say)`.
- [ ] **Step 2:** Write `test_today_why_lines_are_kept`: for the same words and every `RoamState` / `Phase`, with notes dicts covering `check` set with a pose, `dest` set, neither, and `ruled_out` / `pending` of lengths (0, 2) / (1, 3): record `why_lines(...)`. Keep the call through a small local adapter `why(word, state, notes_dict)` so Task 2 only edits the adapter.
- [ ] **Step 3:** Generate the dicts on the base commit with a scratch script, paste them as literals, run three times: PASS.
- [ ] **Step 4:** Commit `test(ai): pin today's /ai sentences and Why? lines (Plan K4)`.

### Task 2: `SkillNotes` replaces `debug()`

**Files:**
- Create: `ai-engine/src/conqueror_ai/domain/drive/notes.py`, `ai-engine/tests/test_notes.py`
- Modify: `domain/drive/skill.py` (`Skill.debug` → `notes`, `TickSink`), every `debug()` in `roam.py`, `route_follower.py`, `chase.py`, `moves.py` (5), `game_skills.py`, `escape.py`; readers `app/runner.py:117`, `app/feed.py` (`TickFan`, `FeedPublisher.tick` / `_why` / `run`), `app/room_feed.py:174-189`, `domain/map_view.py:89-107`, `adapters/decisions.py:209-221,277`, `adapters/rerun_view.py:111`, `domain/thinking.py` (`why_lines` signature); tests that call `debug()` (`test_drive_roam.py`, `test_route_follower.py`, `test_serve.py`, `test_decisions.py`, `test_runner.py`) and `tests/test_thinking_pin.py`'s adapter.

**Interfaces:**
- Produces:
  - `Point = tuple[float, float]`
  - `@dataclass(frozen=True, slots=True) class SkillNotes: dest: Point | None = None; route: Sequence[Point] | None = None; pending: Sequence[Point] = (); ruled_out: Sequence[Point] = (); check: Point | None = None; looked: Sequence[Point] = (); target: Point | None = None; extra: Mapping[str, object] = field(default_factory=dict)`
  - `SkillNotes.log(self) -> dict[str, object]`: the typed fields that are not `None` and not empty, except `looked`, then `extra` — no `dataclasses.asdict` (it deep-copies the route every tick).
  - `Skill.notes(self) -> SkillNotes`; `TickSink.tick(now_s, inp, out, state: str, notes: SkillNotes | None)`.
  - `why_lines(word: str, thing: str | None, state: str, notes: SkillNotes, pose_xy: Point | None, elapsed_s: float) -> list[str]` — the phase from the runner's `state`, not from the notes.
- Ruling to keep: `state`, `route_len`, `check_phase`, `second`, `to`, `ended`, `deg`, `turned`, `pan`, `seen`, `hits`, `found`, `recovering`, `person`, `unseen_s`, `ran` go in `extra` under today's names.

- [ ] **Step 1:** Write `test_notes.py`: `test_log_leaves_out_looked_and_empty`, `test_log_keeps_extra_names`, and one `test_<family>_logs_todays_keys` per family (roam find, route follower, chase, goto, spin, lookstill, approach, check, face, escape) asserting `notes().log()` equals today's `debug()` minus `looked` and minus `None` values — record today's on the base commit first. Add `test_why_is_empty_before_the_first_tick` to `test_feed_publisher.py`: after `pub.word("escape", None, 1)` and before any `tick`, `pub.greeting()`'s `why` lines are `[]`.
- [ ] **Step 2:** Run: FAIL (no `notes` module).
- [ ] **Step 3:** Add `SkillNotes`; switch every skill and reader; the runner passes `None` when it has no log and no view (today `{}`); `FeedPublisher` keeps `_notes: SkillNotes | None`, `_why` returns `[]` when it is `None`; `room_feed` gets `None` when no word runs.
- [ ] **Step 4:** Run `uv run pytest -q tests/test_notes.py tests/test_thinking_pin.py tests/test_feed_publisher.py tests/test_runner.py tests/test_decisions.py tests/test_room_feed.py tests/test_room_map.py tests/test_drive_roam.py tests/test_route_follower.py` : PASS; then `uv run pyright` 0 errors.
- [ ] **Step 5:** Commit `refactor(ai): typed SkillNotes instead of the debug() dict (Plan K4, review A3)`.

### Task 3: The word table

**Files:**
- Modify: `ai-engine/src/conqueror_ai/domain/thinking.py`, `app/feed.py` (pass `move` for the word)
- Create: `ai-engine/tests/test_word_talk.py`

**Interfaces:**
- Consumes: `why_lines(word, thing, state, notes, pose_xy, elapsed_s)` from Task 2; `EscapePhase`, `FaceState`, `FollowState`, `RoamState`, `Phase` from `phases.py`.
- Produces:
  - `@dataclass(frozen=True) class Say: state: str; mood: str; text: str` (the old `Thought` keeps its name as an alias or is replaced; `FeedPublisher._status` reads `.state`, `.mood`, `.say` — keep those field names on `Thought`).
  - `@dataclass(frozen=True) class WordTalk: purpose: str; run: Say; phases: Mapping[str, Say] = {}; process: Mapping[str, str] = {}; spent: str = "I've been going for {secs}."` with `say(self, state: str | None) -> Say`.
  - `WORD_TALK: dict[str, WordTalk]`, `BUSY: WordTalk`.
  - `Thinking.update(..., move: bool = False)`: a `"done"` result of a move word gives its running sentence.
- Values: exactly LLD §40.3's table and Why? lines.

- [ ] **Step 1:** Write `test_word_talk.py`:
  - `test_every_word_has_a_row`: `set(WORDS) <= set(WORD_TALK)` (imports `app.words.WORDS`; domain can't import app, so the test links them).
  - `test_every_game_state_has_a_sentence_and_a_reason`: for each non-final member of `EscapePhase`, `FaceState`, `FollowState` (all but `done`, `failed`), `WORD_TALK[word].phases` and `.process` have it (`start` may share `watch`'s / `look`'s row: assert the lookup, not the key).
  - `test_moods_are_the_pages_faces`: every mood in `WORD_TALK`, `BUSY`, `FIND_SAY`, `UNSTUCK` and the fixed thoughts is a key of the `MOUTH` object parsed from `firmware/esp32/web/ai.html` by regex.
  - `test_no_new_sentence_names_a_thing`: no `WORD_TALK` text except find's contains `{thing}`.
  - `test_escape_says_one_sentence_while_running`: `_thought("escape", s, None, None).say` is the same for `back`, `turn`, `run`.
  - `test_a_finished_move_keeps_its_sentence` (spin done → "I'm turning round.") and `test_a_failed_move_says_why` (spin + `"blocked"` → `REASON_TEXT["blocked"]`).
  - `test_an_unknown_word_is_busy`: `"dance"` → `("busy", "busy", "I'm busy.")`.
  - `test_the_games_no_longer_explore`: face / escape / follow and every move: no sentence or Why? line contains "explor".
  - `test_a_bridge_ended_game_is_ready` in `test_feed_publisher.py`: word escape, tick in `run`, then `pub.word(None, None, None)` → status `say == "Ready to play!"`.
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** Build `WORD_TALK` from §40.3; `_thought` and `why_lines` look the word up (find keeps its own branch; RECOVER first, as today); `FeedPublisher.word` remembers `WORDS[word].move` through a `move: bool` argument passed by `word_session` (it has the `WordSpec`).
- [ ] **Step 4:** Run `uv run pytest -q tests/test_word_talk.py tests/test_thinking_pin.py tests/test_feed_publisher.py tests/test_thinking.py`: PASS; the pin unchanged.
- [ ] **Step 5:** Commit `feat(ai): /ai says what each word is doing, from one table (Plan K4, review A1)`.

### Task 4: The page's second line

**Files:**
- Modify: `firmware/esp32/web/ai.html` (`showStatus`'s `sayWhat` line), its web test.

- [ ] **Step 1:** Write the web test: status `{word:"ball"}` → "Looking for: ball"; `{health:"no depth"}` → the health; `{state:"ready"}` → "Ready for a job"; `{state:"running"}` → "".
- [ ] **Step 2:** Run the web tests (`cd firmware/esp32/web && node --test test/*.test.js`): FAIL.
- [ ] **Step 3:** Change the line; move it into `AiCore` (`ai.js`) as `whatLine(m)` if the test needs a pure function.
- [ ] **Step 4:** Run the web tests: PASS; `python3 scripts/size_check.py` 0; the pack test (`cd firmware/esp32 && python3 -m pytest -q scripts/test_ai_pack.py`) PASS within `AI_BUDGET`.
- [ ] **Step 5:** Commit `fix(web): /ai's second line is blank while a word with no thing runs (Plan K4)`.

### Task 5: Docs as built

- [ ] LLD §40.7 as built (rulings, numbers), design-notes §323 built line, CLAUDE.md line; full engine suite to a file (`uv run pytest -q`), its tail read; commit `docs: Plan K4 as built (design-notes §323)`.

Then the final review (one fresh reviewer, opus) of the whole branch with this plan's Review Focus.
