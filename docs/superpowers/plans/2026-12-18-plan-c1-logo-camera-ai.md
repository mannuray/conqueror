# Plan C1 — the camera's AI layer on `/logo` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the `/logo` camera gets a `[ CLEAN | AI ]` switch; AI draws the helper's boxes with their names and numbers ("ball 82 %"), the running word's thing thick.

**Architecture:** a new shared `web/cam_feed.js` (frame split, box geometry and labels, `drawBoxes`, the camera source state machine) is inlined into `/ai` and `/logo` by `pack_web.py`, like `link.js`. `/logo` opens the engine's feed (port 8770) when the bridge tells it where it is (`ai_at`), shows the feed's picture on a canvas and falls back to the tank's `:81` stream without it. The bridge sends `ai_at` to `logo` clients too (today only `ai-page`).

**Tech Stack:** plain ES5 browser JS (no build step), `node --test` for web unit tests, Python 3 `unittest` for the packer, C++ (ESP32, PlatformIO native Unity tests) for the one bridge change.

**Spec:** `docs/lld/tank-logo-lld.md` §30 (approved 2026-12-18, design-notes §298). Feed format: `docs/lld/ai-engine-lld.md` §22.2; `ai_at`: `docs/lld/esp32-bridge-lld.md` R27.1.

## Global Constraints

- Label copy: `word NN %` - the word as sent (lower case), the score × 100 rounded, a space, `%` (e.g. `ball 82 %`). Same on `/ai` and `/logo`.
- The switch reads `CLEAN` / `AI`; remembered per device in `localStorage` key `logo.camview` (`"clean"` or `"ai"`); default `ai`.
- AI greyed out without the feed, title `start the AI helper on the laptop`.
- The running word's thing = the feed's last `status.word` (absent: none); its box line width 4, others 2.
- `/logo` budget **34 KB** gzipped (owner 2026-12-18): `LOGO_BUDGET = 34 * 1024`, the raise noted on the same line ("C1: 34 KB with the camera's AI layer (owner 2026-12-18)").
- Feed version: the page speaks `PROTO` of `ai.js` (`protoOk`); any other → tank stream.
- Nothing on the feed drives the tank; no change to STOP, the link, or the `:81` viewer limit.
- Generated files untouched. Comments are stripped at packing (R31), so comments cost nothing.

## Review Focus

1. The feed closes mid-run (helper killed) → the tank stream within ~2 s, AI greyed; the feed back → the AI view again (Task 4 test `camSource` + Task 5 tank check).
2. A frame without `boxes` (older engine, or a depth-only moment) → the picture drawn, no boxes, no error (Task 2 test `drawBoxes with no boxes`).
3. HIDE pressed while on the feed → the feed socket closed, not just hidden (Task 4 test `feedWanted`).
4. A box at the picture's top edge → its label drawn inside the picture, not above it (Task 2 test `labelY`).
5. `ai_at` with a version this page does not speak → tank stream, note says so (Task 4 test `camSource` with `ai_at_bad`).

---

### Task 1: The bridge sends `ai_at` to `/logo` too

**Files:**
- Modify: `firmware/esp32/src/core/ai_pages.h` (+ `.cpp` if the class has one)
- Modify: `firmware/esp32/src/app/skill_server_controller.cpp:20-24`
- Test: `firmware/esp32/test/test_ai_pages/test_main.cpp`
- Docs: `docs/lld/esp32-bridge-lld.md` R27.1 (a line: "`logo` clients get `ai_at` too (Plan C1, Tank Logo LLD §30); game events stay `ai-page` only"); `docs/lld/tank-logo-lld.md` §30.2 (the same line - the design assumed `/logo` already got `ai_at`)

**Interfaces:**
- Produces: `static bool core::AiPages::wantsAiAt(const char* client)` - true for `"ai-page"` and `"logo"`, false otherwise and for `nullptr`.

- [ ] **Step 1: Write the failing test** in `test_ai_pages/test_main.cpp`:
```cpp
void test_wants_ai_at() {
  TEST_ASSERT_TRUE(core::AiPages::wantsAiAt("ai-page"));
  TEST_ASSERT_TRUE(core::AiPages::wantsAiAt("logo"));
  TEST_ASSERT_FALSE(core::AiPages::wantsAiAt("drive"));
  TEST_ASSERT_FALSE(core::AiPages::wantsAiAt(""));
  TEST_ASSERT_FALSE(core::AiPages::wantsAiAt(nullptr));
}
```
plus `RUN_TEST(test_wants_ai_at);`.
- [ ] **Step 2: Run** `cd firmware/esp32 && ~/.platformio/penv/bin/pio test -e native -f test_ai_pages` - Expected: FAIL (no `wantsAiAt`).
- [ ] **Step 3: Implement** `wantsAiAt`; in `onPageHello` register and `sendAiAt` when `wantsAiAt(c.client)`; keep `m_game.on_page(fd)` for `"ai-page"` only.
- [ ] **Step 4: Run** the test again, then the whole native suite `pio test -e native` - Expected: all PASS.
- [ ] **Step 5: Commit** `feat(bridge): ai_at to /logo clients too (Plan C1, Tank Logo LLD §30)`.

### Task 2: `web/cam_feed.js` - the shared camera code

**Files:**
- Create: `firmware/esp32/web/cam_feed.js` (global `CamFeed`, `module.exports` as `ai.js` does)
- Create: `firmware/esp32/web/test/cam_feed.test.js`
- Modify: `firmware/esp32/web/ai.js` (remove `splitFrame`, `headText`, `boxRect`; `ai.html` uses `CamFeed.*`)
- Modify: `firmware/esp32/web/test/ai.test.js` (move the `splitFrame` / `headText` / `boxRect` tests to `cam_feed.test.js`)

**Interfaces:**
- Produces (all on `CamFeed`):
  - `splitFrame(buf, head?) -> {header, cam, depth, ...}` and `headText(buf) -> string|null` - moved unchanged from `ai.js`.
  - `boxRect(b, cw, ch) -> {word, score, x, y, w, h}` - moved unchanged.
  - `boxLabel(b) -> string` - `"ball 82 %"` from `["ball", 0.823, ...]`.
  - `isWant(b, want) -> bool` - `b[0] === want` (want null/undefined → false).
  - `labelY(r) -> number` - baseline of the label: `r.y - 3` when `r.y >= 14`, else `r.y + 11` (inside the box).
  - `drawBoxes(ctx, boxes, w, h, want, cols)` - `cols = {thing, person, tag}`; for each box: outline in `person` ink when the word is `person`, else `thing`; line width 4 if `isWant`, else 2; a `tag`-filled label background and the label text. `boxes` missing or empty: draws nothing.

- [ ] **Step 1: Write the failing tests** in `cam_feed.test.js` (`const C = require("../cam_feed.js")`):
  - the moved `splitFrame` / `headText` / `boxRect` tests, now on `C`;
  - `boxLabel`: `["ball",0.823,0,0,1,1]` → `"ball 82 %"`; `["person",1,0,0,1,1]` → `"person 100 %"`; `["toy",0.005,...]` → `"toy 1 %"`;
  - `isWant`: (`["ball",..]`,"ball") true; ("person") false; (null) false;
  - `labelY`: `{y:40}` → 37; `{y:5}` → 16;
  - `drawBoxes with no boxes`: a fake ctx recording calls; `drawBoxes(ctx, undefined, 640, 480, null, cols)` and `[]` make no calls;
  - `drawBoxes draws the wanted box thick`: two boxes, want `"ball"` - the recorded `lineWidth` is 4 for the ball's `strokeRect`, 2 for the other; `strokeStyle` is `cols.person` for the person box.
- [ ] **Step 2: Run** `node --test firmware/esp32/web/test/cam_feed.test.js` - Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `cam_feed.js`; remove the three moved functions from `ai.js`; in `ai.html` replace `A.splitFrame` / `A.headText` / `A.boxRect` with `CamFeed.*` and replace the box loop in `draw()` with `CamFeed.drawBoxes(x1, boxes, w, h, want, cols)` where `want` is the feed's last `status.word` and `cols` from `--g` / `--amber` / `--box-tag` (as `boxCols()` does).
- [ ] **Step 4: Run** `node --test firmware/esp32/web/test/` - Expected: all PASS.
- [ ] **Step 5: Commit** `refactor(web): one camera script for /ai and /logo - frames, boxes and labels (Plan C1)`.

### Task 3: The packer inlines `cam_feed.js`

**Files:**
- Modify: `firmware/esp32/scripts/pack_web.py` (a `CAMFEED_MARKER = "<!--CQ:CAMFEED-->"`, `with_cam_feed(text, project, page)` in the `assemble_page` chain, like `with_link`)
- Modify: `firmware/esp32/web/ai.html` (the marker before `<!--CQ:AI_JS-->`'s script), `firmware/esp32/web/logo.html` (the marker before `<!--CQ:LOGO_JS-->`'s script)
- Modify: `firmware/esp32/scripts/test_page_budgets.py:52` (34 KB, the note from Global Constraints)
- Create: `firmware/esp32/scripts/test_cam_feed_pack.py`

**Interfaces:**
- Produces: `with_cam_feed(text: str, project: pathlib.Path, page: str) -> str` - the marker becomes `<script>\n{cam_feed.js with "</" escaped}</script>`; a page using `CamFeed.` without the marker → `SystemExit`; neither → unchanged.

- [ ] **Step 1: Write the failing tests** (as `test_strip_pack.py`): the marker becomes one `window`-level `CamFeed` script with no `</` inside; a page with `CamFeed.` but no marker raises `SystemExit`; a page with neither is unchanged; the packed `/ai` and `/logo` each contain `CamFeed` exactly once.
- [ ] **Step 2: Run** `cd firmware/esp32 && python3 -m unittest discover -s scripts -p 'test_*.py'` - Expected: FAIL.
- [ ] **Step 3: Implement** `with_cam_feed`, the markers, the budget line.
- [ ] **Step 4: Run** the unittest command and `python3 scripts/pack_web.py .` - Expected: PASS; `/logo` and `/ai` sizes printed, `/logo` under 34 816 B.
- [ ] **Step 5: Commit** `feat(web): pack cam_feed.js into /ai and /logo; /logo budget 34 KB (owner, Plan C1)`.

### Task 4: `/logo` - the feed, the canvas and the switch

**Files:**
- Modify: `firmware/esp32/web/cam_feed.js` (+ `camSource`, `feedWanted`, `viewFrom`)
- Modify: `firmware/esp32/web/logo.html` (markup, CSS, the camera code around `camUpdate` / `camStart` / `camStop` at lines ~694-718, `case "ai_at"` in the tank message switch at ~632)
- Modify: `firmware/esp32/web/theme.css` (`/* pages: /logo */` section: `--box-thing`, `--box-person`, `--box-tag` for Sunny) and `logo.html`'s cockpit `:root` (same three)
- Test: `firmware/esp32/web/test/cam_feed.test.js`

**Interfaces:**
- Consumes: Task 2's `CamFeed.splitFrame`, `drawBoxes`; `AiCore.protoOk` is not on `/logo` - `CamFeed.PROTO` (copy `ai.js`'s value; `ai.js` then uses `CamFeed.PROTO`) and `CamFeed.protoOk(n)`.
- Produces:
  - `camSource(state, ev) -> "tank" | "feed"` - events `feed_open` → `"feed"`; `feed_closed`, `ai_at_null`, `ai_at_bad` → `"tank"`; anything else → `state`.
  - `feedWanted(cameraWanted, url, proto) -> bool` - `cameraWanted && !!url && protoOk(proto)`.
  - `viewFrom(saved) -> "clean" | "ai"` - `"clean"` only for `"clean"`.

- [ ] **Step 1: Write the failing tests**: `camSource` for each event from both states (incl. `ai_at_bad` from `"feed"` → `"tank"`); `feedWanted(false, url, PROTO)` false (HIDE closes the feed), `(true, null, PROTO)` false, `(true, url, PROTO + 1)` false, `(true, url, PROTO)` true; `viewFrom("clean")` → `"clean"`, `viewFrom(null)` / `("ai")` / `("x")` → `"ai"`.
- [ ] **Step 2: Run** `node --test firmware/esp32/web/test/cam_feed.test.js` - Expected: FAIL.
- [ ] **Step 3: Implement** the three functions; then in `logo.html`:
  - markup: a `<canvas id="camCv">` over `#camImg` (same box), and `<span id="camView"><button id="camClean">CLEAN</button><button id="camAi">AI</button></span>` next to HIDE;
  - `case "ai_at"`: keep `feedUrl` / `feedProto`; event `ai_at_null` or (bad proto) `ai_at_bad`; then a single `camUpdate()`;
  - `camUpdate()`: `feedWanted(...)` → open the feed (one socket, `binaryType = "arraybuffer"`, retry 2 s while wanted) and stop the `:81` stream; otherwise close the feed and run today's `:81` logic;
  - on a binary frame: decode the JPEG once (`createImageBitmap` or an `Image` from a Blob URL, revoked after drawing), draw it on `#camCv`, then `drawBoxes` when the view is `ai`; on `{"t":"status"}` keep `want = m.word || null`; on the feed's `hello` → `camSource(..., "feed_open")`;
  - the switch: `aria-pressed` on the active button, both disabled-looking and AI `disabled` with the title from Global Constraints when the source is `tank`; a press stores `logo.camview` and redraws.
- [ ] **Step 4: Run** `node --test firmware/esp32/web/test/` and `cd firmware/esp32 && python3 -m unittest discover -s scripts -p 'test_*.py' && python3 scripts/pack_web.py .` - Expected: all PASS, `/logo` under budget.
- [ ] **Step 5: Commit** `feat(logo): the camera's AI layer - CLEAN / AI, boxes with how sure, the word's thing thick (Plan C1, Tank Logo LLD §30)`.

### Task 5: Flash the bridge and check it on the tank

**Files:**
- Docs: `docs/design-notes.md` (§ next: the tank check results), `docs/lld/tank-logo-lld.md` §30 (a "§30.8 as built" paragraph: sizes, anything changed), `CLAUDE.md` (Plan C1 in the plans list and execution order).

- [ ] **Step 1: Build and OTA-flash the bridge** (`docs/dev-setup.md`; password per the OTA rule - grep `^#define CQ_OTA_PASSWORD` only, never print it). Expected: `/info` shows the new commit; `/logo` 200.
- [ ] **Step 2: Tank checks** (the tank still; Playwright on `/logo`):
  - helper off → the tank stream, AI greyed with its title;
  - start `cq-drive serve` → the feed's picture within ~3 s, boxes with numbers on the ball / a person;
  - a new unsaved program `FIND "ball` (tank on the floor, owner confirms floor first) → the ball's box thick while it runs;
  - CLEAN / AI switching: the picture keeps going, boxes off / on; reload keeps the choice;
  - HIDE → the feed socket closed (the engine logs the page leaving);
  - stop the helper → the tank stream within ~2 s.
- [ ] **Step 3: Write the results and commit** `docs: Plan C1 tank checks (design-notes §NNN)`; push.
