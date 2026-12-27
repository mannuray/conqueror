"""What the tank says on the /ai page, in a child's words (AI engine LLD §22.3, §40): the state, the mood and
one sentence from the word running and its skill's phase; and Why? in three short lines from its notes. One
table, `WORD_TALK`, word by word (Plan K4: every word but FIND and SETXY used to say "exploring"); a word not
in it is `BUSY`. Pure: no clock (the time running is handed in)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.phases import RoamState
from conqueror_ai.generated.logo_wire import REASON_TEXT


@dataclass(frozen=True)
class Thought:
    state: str
    mood: str
    say: str


# A failed word says the sentence /logo shows for it: the code the tank ends the program with for that
# skill_failed reason, generated from words.yaml (Tank Logo LLD §34; review 2026-12-25 F3: "stale" said
# 7052's words here while /logo showed 7064). 7024's "on line N" is left out: /ai has no line.
FAILED_SAY: dict[str, str] = {**REASON_TEXT}
FIND_SAY: dict[str, tuple[str, str, str]] = {  # by the roam's state (RoamState: the same words as strings)
    RoamState.START: ("looking", "curious", "I'm looking round for the {thing}."),
    RoamState.DRIVE: ("searching", "curious", "I'm searching for the {thing}."),
    RoamState.CHECK: ("checking", "puzzled", "Is that the {thing}? Let me check."),
    RoamState.CHASE: ("chasing", "excited", "I see the {thing}! Going to it."),
}
UNSTUCK = ("unsticking", "puzzled", "Oops - I'm getting myself unstuck.")


@dataclass(frozen=True)
class Say:
    state: str
    mood: str  # one of the /ai page's faces (`MOUTH` in ai.html)
    text: str


@dataclass(frozen=True)
class WordTalk:
    """What one word says (LLD §40.3): the sentence while it runs (per state word, else `run`), Why?'s
    purpose, its process line per state word, its time line and what it says when done. keep_when_done: a
    move keeps its sentence when it ends (the page says each new sentence, and the library's FIND is many
    moves - no "Done!" between them)."""

    purpose: str
    run: Say
    phases: Mapping[str, Say] = field(default_factory=dict[str, Say])
    process: Mapping[str, str] = field(default_factory=dict[str, str])
    spent: str = "I've been going for {secs}."
    keep_when_done: bool = False
    done: str = "Done!"
    failed: Mapping[str, str] = field(default_factory=dict[str, str])  # its own words for a failure reason

    def say(self, state: str | None) -> Say:
        return self.phases.get(state or "", self.run)

    def reason(self, state: str | None) -> str | None:
        return self.process.get(state or "")


PLAYING = "I've been playing for {secs}."
GAME_FAILED = {"lost": "I lost sight of you."}  # a person is not a word: no "the thing" (review I2)
GOING = Say("going", "busy", "I'm going there.")
_FACE_LOOK = Say("looking", "curious", "Where are you? I'm looking for you.")
_ESC_WATCH = Say("watching", "excited", "I'm watching you... come and get me!")
_ESC_RUN = Say("running", "excited", "I'm running away!")
_FOL_LOOK = Say("looking", "curious", "I'm looking for you.")


def _move(purpose: str, run: Say, process: Mapping[str, str] | None = None) -> WordTalk:
    return WordTalk(purpose, run, process=process or {}, keep_when_done=True)


_GOTO = _move("I want to get to the place you gave me.", GOING)
BUSY = WordTalk(
    "I'm doing what you asked.", Say("busy", "busy", "I'm busy."), spent="I've been at it for {secs}."
)
WORD_TALK: dict[str, WordTalk] = {
    "find": WordTalk(
        "I want the {thing}.",
        Say("looking", "curious", "I'm looking round for the {thing}."),
        done="I found the {thing}!",
    ),
    "explore": WordTalk(
        "I want to explore the room.",
        Say("exploring", "curious", "I'm exploring the room."),
        spent="I've been exploring for {secs}.",
    ),
    "wander": WordTalk(
        "I want to wander about.",
        Say("wandering", "curious", "I'm wandering about."),
        spent="I've been wandering for {secs}.",
    ),
    "setxy": WordTalk("I want to get to the place you gave me.", GOING),
    "goto": _GOTO,
    "goto_near": _GOTO,
    "goto_for": _GOTO,
    "approach": _move("I want to get close to it.", Say("going", "busy", "I'm going up to it.")),
    "spin": _move("I want to turn round.", Say("turning", "busy", "I'm turning round.")),
    "lookstill": _move("I want to have a look round.", Say("looking", "curious", "I'm having a look.")),
    "check": _move(
        "I want to check a spot.",
        Say("checking", "puzzled", "I'm checking a spot."),
        {"check": "I'm looking closely at the spot from here."},
    ),
    "face": WordTalk(
        "I want to keep looking at you.",
        _FACE_LOOK,
        phases={
            "start": _FACE_LOOK,
            "look": _FACE_LOOK,
            "watch": Say("watching", "happy", "I'm watching you."),
            "turn": Say("turning", "busy", "I'm turning to face you."),
        },
        process={
            "start": "I can't see you, so I'm looking round.",
            "look": "I can't see you, so I'm looking round.",
            "watch": "I can see you.",
            "turn": "You moved, so I'm turning to you.",
        },
        spent=PLAYING,
        failed=GAME_FAILED,
    ),
    "escape": WordTalk(
        "I want to stay away from you.",
        _ESC_WATCH,
        phases={
            "start": _ESC_WATCH,
            "watch": _ESC_WATCH,
            "back": _ESC_RUN,
            "turn": _ESC_RUN,
            "run": _ESC_RUN,
            "pass": Say("dodging", "excited", "I'm going round you!"),
            "search": Say("looking", "puzzled", "Where did you go?"),
        },
        process={
            "start": "I'm waiting for you to come close.",
            "watch": "I'm waiting for you to come close.",
            "back": "You came close, so I'm backing away.",
            "turn": "I'm turning to run.",
            "run": "I'm running where it's open.",
            "pass": "There's no room behind me, so I'm going round you.",
            "search": "I lost you, so I'm looking round.",
        },
        spent=PLAYING,
        failed=GAME_FAILED,
    ),
    "follow": WordTalk(
        "I want to follow you.",
        _FOL_LOOK,
        phases={
            "start": _FOL_LOOK,
            "watch": _FOL_LOOK,
            "near": Say("waiting", "happy", "You're close - I'm waiting."),
            "follow": Say("following", "excited", "I'm following you!"),
        },
        process={
            "start": "I'm looking for you.",
            "watch": "I'm looking for you.",
            "near": "You're close enough, so I'm staying here.",
            "follow": "You moved away, so I'm going after you.",
        },
        spent=PLAYING,
        failed=GAME_FAILED,
    ),
}


def _thought(word: str | None, phase: str | None, result: str | None, thing: str | None) -> Thought:
    t = thing or "thing"
    if word is None:
        return Thought("ready", "happy", "Ready to play!")
    talk = WORD_TALK.get(word, BUSY)
    if result is not None:
        return _ended(talk, phase, result, t)
    if phase == RoamState.RECOVER:
        state, mood, say = UNSTUCK
    elif word == "find":
        state, mood, say = FIND_SAY.get(phase or RoamState.START, FIND_SAY[RoamState.START])
    else:
        s = talk.say(phase)
        state, mood, say = s.state, s.mood, s.text
    return Thought(state, mood, say.format(thing=t))


def _ended(talk: WordTalk, phase: str | None, result: str, t: str) -> Thought:
    """A word's ending: a move keeps its sentence when done, the rest say done; a failure says why."""
    if result == "done" and talk.keep_when_done:
        s = talk.say(phase)
        return Thought(s.state, s.mood, s.text)
    if result == "done":
        return Thought("done", "happy", talk.done.format(thing=t))
    own = talk.failed.get(result)
    return Thought("failed", "sad", own or FAILED_SAY.get(result, "I stopped.").format(thing=t))


class Thinking:
    """Keeps the last state and thing, so `changed` is true only when the sentence is new (said once)."""

    def __init__(self) -> None:
        self._last: tuple[str, str | None] | None = None

    def update(
        self,
        word: str | None,
        phase: str | None,
        result: str | None,
        thing: str | None,
        *,
        battery_low: bool,
        learning: str | None,
    ) -> tuple[Thought, bool]:
        if learning is not None:
            th, thing = Thought("learning", "thinking", f"I'm learning what a {learning} is."), learning
        else:
            th = _thought(word, phase, result, thing)
        key = (th.state, thing)
        changed = key != self._last
        self._last = key
        if battery_low:
            th = Thought(th.state, "tired", th.say)
        return th, changed


def why_lines(
    word: str,
    thing: str | None,
    state: str,
    notes: SkillNotes,
    pose_xy: tuple[float, float] | None,
    elapsed_s: float,
) -> list[str]:
    """Purpose, process, performance (§20.7): the phase from the runner's state, the rest from the skill's
    notes (LLD §40.2)."""
    t = thing or "thing"
    talk = WORD_TALK.get(word, BUSY)
    purpose = talk.purpose.format(thing=t)
    own = talk.reason(state)
    check, away = notes.check, None
    if check is not None and pose_xy is not None:
        away = (t, math.dist(check, pose_xy))
    process = own if own is not None else _route_process(word == "find", state, notes, away)
    secs = f"{elapsed_s:.0f} s"
    if word == "find":
        done = len(notes.ruled_out)
        performance = f"I've checked {done} of {done + len(notes.pending)} maybes in {secs}."
    else:
        performance = talk.spent.format(secs=secs)
    return [purpose, process, performance]


def _route_process(find: bool, state: str, notes: SkillNotes, away: tuple[str, float] | None) -> str:
    """Why?'s middle line from what the route and the maybes show (away: the thing and how far off the spot
    being checked is)."""
    if state == RoamState.CHECK and away is not None:
        return f"There might be a {away[0]} {away[1]:.1f} m away - I'm going to look closer."
    if state == RoamState.CHASE:
        return "I can see it, so I'm driving to it."
    if state == RoamState.RECOVER:
        return "I got stuck, so I'm backing out."
    if state == RoamState.START:
        return "I'm looking round from where I stand."
    if notes.dest is not None:
        return (
            "I'm looking where I haven't looked yet." if find else "I'm going to a place I haven't seen yet."
        )
    return "I'm thinking where to go next."
