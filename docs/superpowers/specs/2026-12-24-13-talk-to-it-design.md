# Spec 13 — Talk to it: a language model writes the tank's Logo

**Status:** approved by the owner 2026-12-24 ("yes"); builder-checked, its questions answered (owner: the budget, typed text). LLD: AI engine LLD §34, Tank Logo LLD §32. Design-notes §264, §312. Spec 4 §1 (natural-language
commands, the first priority), §3 (the LLM router).

## 1. What and why

Someone types what they want - "find the ball and bring the camera back", "draw a square", "play the baby game for
two minutes" - and the tank does it. A language model turns the request into a **Tank Logo program**; the program
appears in the `/logo` editor, the tank checks it as it checks anything typed there, and it runs.

Why (owner): the end goal of the platform (§264); the first priority since Spec 4. Why this shape (owner
2026-12-24, approach A): Tank Logo is the tank's brain (Spec 11) and the child's door (spec 0 §1.1) - a request turned
into a program anyone can read keeps "everything visible" and is itself a lesson. **Who talks to it (owner
2026-12-24):** anyone. A child watches the tank act; an older learner reads the program, changes it and runs it
again.

## 2. Goals, non-goals, anti-goals

**Goals**
- G1. A request in plain words becomes a Tank Logo program, shown in the `/logo` editor, checked by the tank's own
  checker, and run - without the person writing any Logo.
- G2. The program is the whole answer: what runs is exactly what is shown. Plus one short sentence of what it will
  do ("I'll look round for the ball, then drive to it.").
- G3. Follow-ups change the last program: "faster", "and then come back", "not the ball, the cup".
- G4. A request the tank cannot do gets a plain reason, no program ("I can't climb stairs - I only drive on the
  floor.").
- G5. Quick enough to play with: the page shows "thinking…" at once; a program within ~3 s typically; never a wait
  over 15 s (then "I couldn't think of a program - try again").
- G6. The model is swappable: a cloud model first, a small model on the laptop later, behind one interface
  (spec 4 §3's router, built only as far as one model needs now).

**Non-goals (this spec)**
- Voice. The bridge serves its pages over plain http on the home network; browsers give the microphone only to
  secure pages. Typing first; voice is its own later design (open item O1).
- The model looking at camera pictures ("what do you see?"). Text only in v1; the program can use the engine's
  own seeing (`FIND`, `SEE?`, …).
- A chat companion. It answers with programs and short reasons, not conversation.
- The model driving step by step (approach B, not chosen).

**Anti-goals (a failure even if it works)**
- The model ever moving the tank by any way but a checked program on the tank's normal run path. No new drive
  path, no bypass of the checker, game mode, the envelope, the keep-out or STOP.
- A program shown that is not the program run.
- Free-form chat with a child (anything off-task gets "I can only help the tank do things").
- Pictures, the map, or names the tank holds (taught names, homes) sent to a cloud model. **What a person types is
  sent as typed** (owner 2026-12-24): a note under the Ask box says "what you type goes to the AI service"; no name
  filter (it cannot be reliable and garbles requests).
- The run waiting on the model: once a program runs, the model is out of the loop.

## 3. Safety

Everything a typed program meets, a written one meets: the checker, the run limits (5 min, 15 min in a game), game
mode for any program with a person word (S1-S12, Spec 10), the seeing-test lock (7061), STOP from any page, the
deadman. The model adds no permission. Two extra rules:
- **S13-1 Runs only after a clean check.** A program with a checker error never runs; the model gets one try to fix
  it from the checker's own messages, then the person sees the error and the program in the editor.
- **S13-2 A person can always see and stop it.** The program is in the editor before it runs; the run shows on the
  page like any run; STOP works as always.

## 4. How it works

1. **Ask.** `/logo` gains an "Ask the tank" line (a text box, a button, the note on what is sent). The text goes to
   the engine over the existing AI feed (port 8770, the same socket teach-a-word uses): page → engine
   `{"t":"ask","id":n,"text":…,"program":…,"lib":bool}` - `program` the editor's text now when it is the AI's
   draft (the base for a follow-up, with the learner's own edits), `lib` the developer switch `logo_lib`.
2. **Write.** The engine's **program writer** sends the model: a fixed system prompt (what the tank is, the safety
   rules in the child's words, the Tank Logo grammar and word list from `logo/spec/`, the library words, a handful of
   example requests with their programs from the built-in lessons; the library words only when `lib` is on; the
   thing words the tank was taught, from the engine's vocabulary), the conversation so far (this page's last few
   requests and programs, for follow-ups), and the request. The model answers in a fixed shape: either
   `{program, say}` or `{cannot, say}`. The fixed parts are cached between requests (they are the bulk of the prompt).
3. **Show and check.** engine → page `{"t":"answer","id":n,"program":…,"say":…}`. The page puts the program into the
   editor as the AI's draft - one unsaved program, replaced by each answer, never a saved one (design-notes §294's
   lesson); the learner may save it under a name like any program and the tank checks it
   (`POST /logo/check`, as typing does).
4. **Fix once.** A check error: the page sends the checker's messages back (`{"t":"fix","id":n,"diags":[…]}`); the
   model gets one try; the new program is checked again. Still wrong: no run; the editor shows the program with
   its errors and the sentence "I wrote this but it has a mistake - can you fix it?".
5. **Run.** A clean check: the page starts the run as RUN does, at once (owner: a child just watches it act). STOP,
   the run's events and its end show as for any run.
6. **Follow up.** The next request on the same page carries the conversation, and the editor's text as the base
   (my call: a learner's own edits are kept, not overwritten by the model's older copy); "start over" clears it and
   the draft. The
   conversation lives in the engine per page connection and ends when the page closes.

## 5. The model

- **v1:** Claude through the Anthropic SDK on the laptop: **Claude Opus 5.5 (`claude-opus-5-5`) at low effort** by
  default; the model, the effort and the time limit are settings in the engine's config (the owner may choose a
  faster or cheaper one; spec 4 §3's "Fast" profile). Structured output for the `{program, say}` / `{cannot, say}`
  shape. Prompt caching on the fixed system prompt.
- **Credentials:** on the laptop only (`ant auth login`, or `ANTHROPIC_API_KEY`); never on the tank, never in the
  repo. No credentials → the "Ask" line says "The AI helper has no model set up" and nothing else changes.
- **What leaves the laptop:** the request text, the conversation's earlier requests and programs, and the fixed
  prompt. No pictures, no map, no names taught to the tank beyond the word list a program may use.
- **Later:** a local model (Ollama / MLX) behind the same `ProgramWriter` interface - its own small plan when the
  owner wants it.

## 6. Measuring it

A fixed set of requests (from the lessons and the earlier floor runs: find, wander, explore, shapes, games,
"can't" requests, follow-ups), each with what a right program must do, run through the writer and the **sim**
(`cq-logo-run` + `cq-drive serve --sim`, Spec 11 Part 3) where the program moves: checked-clean rate, "does what was
asked" (by the sim's end code and path), the time to answer, the cost per request. The sim has no person, so a game
request is judged by a clean check, the game flag and the right words (my call). No fixed pass mark: the owner
judges the table before the floor (my call).

## 7. What changes where

| Where | What |
|---|---|
| AI engine | the program writer (`ProgramWriter` port, a Claude adapter), the feed's `ask` / `answer` / `fix` messages, the prompt built from `logo/spec/` and the lessons, the conversation per page, config |
| Bridge `/logo` page | the "Ask the tank" line, the AI's draft program, the auto-check and auto-run, the fix round-trip, the "thinking…" state; **the `/logo` budget raised from 35 KB to 38 KB gzipped** (owner 2026-12-24; 333 B were left), the reason written beside it in `pack_web.py` |
| Tank firmware | nothing (the checker, runner and safety unchanged) |
| Tools | the request set and its runner over the sim |

## 8. Open items (decided in the LLD or later)

- O1. Voice: needs a secure page (a certificate on the bridge, or the laptop serving the page) - its own design.
- O2. Which model is the default after measuring (§6): Opus 5.5 low vs a faster one.
- O3. `/ai`'s PLAY tab gets the same "Ask" line later (one place first: `/logo`, where the program is visible).
- O4. Whether a child's program run from a request counts as a game (S8) is the checker's flag, as for any program -
  no change; noted so the LLD checks the request set covers a game request.

## 9. Approaches considered

- **A. One program per request (chosen, owner 2026-12-24).** What runs is what is shown; safety from the checker and
  the bridge; follow-ups edit the program.
- B. The model as an agent calling the tank's words one at a time: reacts mid-task but each step waits seconds for
  the model, and the learner sees a transcript, not a program.
- C. The model only picks a prebuilt lesson and fills its numbers: fast and offline, but only what is in the list.
