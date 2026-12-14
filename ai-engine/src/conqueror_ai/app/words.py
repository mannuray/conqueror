"""The action words (AI engine LLD §21.2, §28.3, §29.5): one SkillCall per word, the skill for it, the
run's memory it uses and its decisions log - one factory and one log head for `cq-drive` and `cq-drive serve`
(review 2026-12-14 S-E5: they were built in both, and drive and serve imported each other)."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from conqueror_ai.adapters.decisions import DecisionLog
from conqueror_ai.adapters.skill_link import Start
from conqueror_ai.app.game_serve import GAME_SKILLS, game_refusal, game_skill
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.domain.drive.costmap import CostSettings
from conqueror_ai.domain.drive.goal import kind_of
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.moves import ApproachMove, CheckMove, GotoMove, LookStillMove, SpinMove
from conqueror_ai.domain.drive.planner import Planner
from conqueror_ai.domain.drive.roam import RoamSkill
from conqueror_ai.domain.drive.search_book import SearchBook
from conqueror_ai.domain.drive.skill import Skill
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.names import Names

if TYPE_CHECKING:
    from conqueror_ai.app.world import World

MOVES = ("goto", "goto_near", "goto_for", "approach", "spin", "lookstill", "check")  # the moves (LLD §29.5)
THING_MOVES = ("approach", "check")  # moves with a thing of their own (not LOOKFOR's)
SKILLS = ("find", "wander", "explore", "setxy", *GAME_SKILLS, *MOVES)
GOTOS = ("goto", "goto_near", "goto_for")
NEEDS_DEPTH = ("find", "explore")  # without depth find would end at once, explore has nowhere to go


@dataclass(frozen=True)
class SkillCall:
    """One action word, its places in the map frame (`to` from the run's frame, the run's area; LLD §29.2)."""

    skill: str  # find, wander, explore, setxy; the game words face, escape, follow (LLD §28.3)
    word: str | None  # find: the resolved word (never a person; the game words' person is not a word)
    seconds: float | None  # wander
    point: tuple[float, float] | None  # setxy: the map point
    area_m: float | None  # the play area's radius (None: anywhere, AREA 0)
    centre: tuple[float, float] | None  # its centre (None: round the word's first pose)
    back_m: float | None = None  # escape: how far
    stop_m: float | None = None  # follow: the follow distance (None: the default)
    near_m: float | None = None  # goto_near: the lens this near the spot
    deg: float | None = None  # spin: right +
    pan: float | None = None  # lookstill: cam_set's pan, right +
    ms: int | None = None  # lookstill: still pictures this long
    look_for: str | None = None  # a move: the LOOKFOR thing it watches for (the resolved word)


PlaceSpot = Callable[[str], tuple[float, float] | None]  # a name on the map -> its GO THERE spot


def skill_call(ev: Start, book: RunBook, names: Names, places: PlaceSpot | None = None) -> SkillCall | str:
    """The call for a `skill_start`, or the `skill_failed` reason it gets at once (no frame sent): a thing
    the engine doesn't know (a person never resolves) is `unknown_thing`; a word it can't start `stale`; a
    spot in a run whose origin the engine doesn't have `no_frame` (LLD §29.2); a GOTO to a name the map
    doesn't have `no_place` (Tank Logo LLD §29.2, 7068)."""
    if ev.skill not in SKILLS:
        return "stale"
    if ev.skill in GAME_SKILLS and (no := game_refusal(ev.skill, ev.thing, ev.cm, ev.seconds)) is not None:
        return no
    word = None
    if ev.skill in ("find", *THING_MOVES):
        word = names.resolve(ev.thing or "")
        if word is None:
            return "unknown_thing"
    look_for = None
    if ev.skill in MOVES and ev.skill not in THING_MOVES and ev.look_for:
        look_for = names.resolve(ev.look_for)
        if look_for is None:
            return "unknown_thing"
    if ev.skill in ("find", "wander", "explore") and ev.run is not None and not book.ready(ev.run):
        return "no_frame"  # a run the engine missed: its AREA too (review 2026-12-13)
    point = None
    if ev.skill in GOTOS and ev.to is None:  # a name on the map instead of a spot
        if ev.place is None:
            return "stale"
        point = None if places is None else places(ev.place)
        if point is None:
            return "no_place"
    elif ev.skill in ("setxy", "check", *GOTOS):
        spot = ev.at if ev.skill == "check" else ev.to
        if spot is None:
            return "stale"  # no place given
        if book.frame is None or not book.ready(ev.run):
            return "no_frame"
        point = book.frame.to_map(spot)
    area_m, centre = (None, None) if book.area is None else (book.area[2], book.area[:2])
    cm_m = None if ev.cm is None else ev.cm / 100
    back_m = cm_m if ev.skill in GAME_SKILLS else None
    near_m = cm_m if ev.skill in ("goto_near", "approach") else None
    stop_m = None if ev.stop_cm is None else ev.stop_cm / 100
    return SkillCall(
        ev.skill,
        word,
        ev.seconds,
        point,
        area_m,
        centre,
        back_m,
        stop_m,
        near_m,
        ev.deg,
        ev.pan,
        None if ev.ms is None else round(ev.ms),
        look_for,
    )


def word_skill(
    call: SkillCall,
    lim: Limits,
    cost: CostSettings | None,
    memory: ThingMemory | None,
    seed: int,
    book: SearchBook | None = None,
) -> Skill:
    """The skill for a word (LLD §21.2, the game words §28.3), from what the decisions log keeps (so a
    replay builds the same one); seed: wander's random choices; book: the run's memory for the word's thing
    (LLD §29.3)."""
    if call.skill in GAME_SKILLS:
        return game_skill(call.skill, lim, call.back_m, call.seconds, call.stop_m)
    planner, rng = Planner(lim), random.Random(seed)
    area_m, centre = call.area_m, call.centre
    if call.skill in MOVES:
        return move_skill(call, planner, cost, rng, book)
    if call.skill == "find":
        kind = kind_of(call.word or "")
        return RoamSkill(
            planner,
            "find",
            rng=rng,
            cost=cost,
            area_m=area_m,
            centre=centre,
            memory=memory,
            kind=kind,
            book=book,
        )
    if call.skill == "setxy":
        return RoamSkill(
            planner, "point", rng=rng, cost=cost, area_m=area_m, centre=centre, point=call.point, book=book
        )
    mode = "wander" if call.skill == "wander" else "explore"
    return RoamSkill(
        planner, mode, seconds=call.seconds, rng=rng, cost=cost, area_m=area_m, centre=centre, book=book
    )


def move_skill(
    call: SkillCall,
    planner: Planner,
    cost: CostSettings | None,
    rng: random.Random,
    book: SearchBook | None,
) -> Skill:
    """A move (LLD §29.5) in the run's area, watching for its LOOKFOR thing."""
    area = None if call.area_m is None or call.centre is None else (*call.centre, call.area_m)
    look = call.look_for is not None
    if call.skill == "spin":
        return SpinMove(planner, call.deg or 0.0, area=area, book=book, cost=cost)
    if call.skill == "lookstill":
        return LookStillMove(planner.lim, call.pan or 0.0, call.ms or 0, look_for=look, area=area, book=book)
    if call.skill == "approach":
        return ApproachMove(planner, call.near_m or planner.lim.stop_range_m, area=area, book=book, cost=cost)
    if call.point is None:
        raise ValueError(f"{call.skill} needs a point")
    if call.skill == "check":
        return CheckMove(planner.lim, call.point, area=area, book=book)
    return GotoMove(
        planner,
        call.point,
        near_m=call.near_m if call.skill == "goto_near" else None,
        for_s=call.seconds if call.skill == "goto_for" else None,
        look_for=look,
        area=area,
        book=book,
        cost=cost,
        rng=rng,
    )


def sought(call: SkillCall) -> str | None:
    """The thing a word looks for: find's, APPROACH's and CHECK's own, another move's LOOKFOR."""
    return call.word if call.skill in ("find", *THING_MOVES) else call.look_for


def remember_found(memory: ThingMemory, word: str, at: tuple[float, float], wall_s: float, run: str) -> None:
    """What a CHECK found is remembered for the run (Tank Logo LLD §29.2: TRUE = found and remembered)."""
    memory.remember(word, at, wall_s, run)


def book_for(call: SkillCall, world: World) -> SearchBook:
    """The run's memory for a word: find's or a move's own thing, the others the LOOKFOR thing's (§29.3)."""
    own = call.skill == "find" or call.skill in MOVES
    return world.book.search_book(sought(call) if own else world.book.look_for)


def make_word_skill(call: SkillCall, world: World, seed: int) -> Skill:
    return word_skill(call, world.lim, world.cfg.cost, world.memory, seed, book_for(call, world))


def word_log(
    folder: Path,
    call: SkillCall,
    seed: int,
    lim: Limits,
    cost: CostSettings,
    memory: ThingMemory,
    book: SearchBook | None = None,
) -> DecisionLog:
    """A word's decisions log: the mission, the limits, cost settings and memory, the word's point and area
    centre, and the run's memory it starts from - all `cq-drive --replay` needs to rebuild the skill
    (`call_of`, `book_of`)."""
    folder.mkdir(parents=True, exist_ok=True)
    mission = {"action": call.skill, "thing": call.word, "seconds": call.seconds, "area_m": call.area_m}
    log = DecisionLog(folder / "decisions.jsonl", mission, seed)
    things = memory.things()
    log.head(
        limits=asdict(lim),
        cost=asdict(cost),
        remembered=[asdict(r) for r in things],
        point=call.point,
        centre=call.centre,
        back_m=call.back_m,
        stop_m=call.stop_m,
        near_m=call.near_m,
        deg=call.deg,
        pan=call.pan,
        ms=call.ms,
        look_for=call.look_for,
        book=None if book is None else book.to_json(things),
    )
    return log


def book_of(head: dict[str, Any], memory: ThingMemory) -> SearchBook | None:
    """The run's memory a serve word started from, from its log's first line (None: an older log - a fresh
    one, as the word had then)."""
    d = head.get("book")
    return None if d is None else SearchBook.from_json(d, memory.things())


def call_of(head: dict[str, Any]) -> SkillCall | None:
    """A serve word's call from its log's first line, None for a cq-drive run's (no `centre` key)."""
    if "centre" not in head:
        return None
    m = head["mission"]

    def xy(v: Any) -> tuple[float, float] | None:
        return None if v is None else (float(v[0]), float(v[1]))

    return SkillCall(
        m["action"],
        m["thing"],
        m["seconds"],
        xy(head["point"]),
        m["area_m"],
        xy(head["centre"]),
        head.get("back_m"),
        head.get("stop_m"),
        head.get("near_m"),
        head.get("deg"),
        head.get("pan"),
        head.get("ms"),
        head.get("look_for"),
    )


SkillMaker = Callable[[SkillCall, "World", int], Skill]


def mission_call(action: str, thing: str | None, seconds: float | None, area_m: float | None) -> SkillCall:
    """cq-drive's mission (find / wander / explore, an area round the start) as a word's call: the same
    skill as serve builds (a find with no thing seeks a ball, as cq-drive always did)."""
    word = (thing or "ball") if action == "find" else None
    return SkillCall(action, word, seconds, None, area_m, None)
