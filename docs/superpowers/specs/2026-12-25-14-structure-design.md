# Spec 14: the structure work from the 2026-12-25 review (draft for the owner)

Status: **approved 2026-12-26** (owner: "skip mega, rest is good"): items 1-7 in this order, each with its own plan
for approval before code; item 8 needs Spec 15 first. The Mega Full profile is skipped (§3).
Source: `docs/reviews/2026-12-25-solid-arch-speed-review.md` P3 and the area reports beside it.

## 1. Why

The review found the parts in the right places, but a few classes that do too much and some knowledge written more
than once. Each item below either caused a bug already (the engine assembled in four places caused P1.1; the drifted
7064 / 7052 text) or makes the next feature harder (a second robot type, a deterministic sim). Fun first: none of
this changes what a child sees, except that `/ai` stops saying "exploring" during the games.

Not goals: rewriting working code for style; changing any safety rule; changing the wire or the protocol version.

## 2. The items, in the order I recommend

Each is one plan, one branch, built test-first, with the existing tests as the guard (pure refactors keep every test
green; behaviour changes get a test that fails first).

| # | Item | What it becomes | Size | Why this order |
|---|---|---|---|---|
| 1 | The engine is assembled in four places (engine-app F8) | One `EngineKit.load(paths, models)` returning world, names, limits and speed table; `serve`, `cq-drive`, the sim and the tests differ only in their links | M | Caused P1.1; everything below gets easier once there is one assembly |
| 2 | `World` and `Perception` each have several jobs; the sim copies their insides (engine-app F5, system F6) | `Perception` keeps the picture loop; a `TickGate` owns the tick lock; the sim plugs in through ports, not copies | M | Needed for 6; builds on 1 |
| 3 | `EscapeSkill`: a string state machine with ~25 phase fields (engine-domain A2) and `RoamSkill`'s mode string (A5) | Phase objects that own their fields (`Watch`, `RunTry`, `Pass`, `Face`); roam modes as small strategy objects | M | ESCAPE is safety-relevant and hardest to read; the phases also feed 4 |
| 4 | `/ai` says "I'm exploring" during FACE / ESCAPE / FOLLOW (engine-domain A1) and `Skill.debug()` is an untyped dict with four readers (A3) | A word → (state, mood, sentence) table with a neutral default; a frozen `SkillNotes` dataclass | S-M | Visible to the child; small once 3 is done |
| 5 | Grid geometry copied ~10 times (engine-domain A4) | One `Grid` value object (`to_cell`, `centre`, `cells_of`, `coarsen`) | M | Pure refactor, any time |
| 6 | The sim runs on wall-clock time and judges runs by regex over logs (logo S1, S2) | A virtual clock injected through the ports from 2, so a sim run is deterministic, parallel and independent of laptop load; results read from the decisions log | L | Ends the "busy laptop" flakes; needs 1 and 2 |
| 7 | Bridge controllers: `LogoController` (5 jobs) and `GameController` call each other through hooks; the lease state over 5 objects; motion word traits in 6 places; `SettingsController` covers WiFi, settings and calibration (bridge-core F5-F13) | One `Lease` object; one motion-trait table; `SettingsController` split in three; Logo and Game talk through one small interface | M-L | Firmware: each split needs a stand check after |
| 8 | The next robot type (system F5) | A robot profile (body facts in one YAML, emitted to C++ and Python) plus capability packs of words, so Tank Logo's words carry over (spec 0 §1.1) | L | Needs its own spec first (Spec 15) |

## 3. The Mega Full profile - skipped (owner 2026-12-26)

**Decided:** skipped. No work on the Mega Full profile; its code stays as it is and keeps building as today. It
comes back when our own base board exists. The options as they were put:

**The Mega Full profile** is a fork of the Lite firmware that has drifted (~30 duplicated modules; it lacks Plans
I / J / S / W). Two ways:
- **(a) Freeze it** (recommended now): tag it, drop it from the default build and the pre-commit build, keep the code.
  Costs nothing; the work returns when our own base board exists.
- **(b) One core:** make `domain/lite` the one pipeline and the Mega "Lite + extras". Right long term, but M-L work for
  a board that is not on the tank.

## 4. Left to the builder

File names, exact class names and test names inside each plan; each plan's own LLD section with class and sequence
diagrams (CLAUDE.md), written when that plan starts.
