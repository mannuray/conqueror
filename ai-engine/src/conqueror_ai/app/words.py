"""The action words (AI engine LLD §21.2, §28.3, §29.5): one SkillCall per word, the skill for it, the
run's memory it uses and its decisions log - one factory and one log head for `cq-drive` and `cq-drive serve`
(review 2026-12-14 S-E5: they were built in both, and drive and serve imported each other)."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from conqueror_ai.adapters.decisions import DecisionLog
from conqueror_ai.adapters.skill_link import Start
from conqueror_ai.app.game_serve import game_refusal, game_skill
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.domain.drive.costmap import CostSettings
from conqueror_ai.domain.drive.goal import kind_of
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.moves import ApproachMove, CheckMove, GotoMove, LookStillMove, SpinMove
from conqueror_ai.domain.drive.planner import Planner
from conqueror_ai.domain.drive.roam import RoamSkill
from conqueror_ai.domain.drive.route_follower import RouteFollower
from conqueror_ai.domain.drive.search_book import SearchBook
from conqueror_ai.domain.drive.skill import Skill
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.names import Names

if TYPE_CHECKING:
    from conqueror_ai.app.world import World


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

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> SkillCall:
        """Read back by keyword (JSON makes the places lists)."""
        kw = dict(d)
        for k in ("point", "centre"):
            v = kw.get(k)
            kw[k] = None if v is None else (float(v[0]), float(v[1]))
        return cls(**kw)


PlaceSpot = Callable[[str], tuple[float, float] | None]  # a name on the map -> its GO THERE spot


@dataclass(frozen=True)
class Make:
    """What a word's skill is made from: its call, the planner (its limits), the cost settings, the memory of
    things, wander's rng and the run's memory for the word's thing."""

    call: SkillCall
    planner: Planner
    cost: CostSettings | None
    memory: ThingMemory | None
    rng: random.Random
    book: SearchBook | None

    @property
    def area(self) -> tuple[float, float, float] | None:
        c = self.call
        return None if c.area_m is None or c.centre is None else (*c.centre, c.area_m)

    @property
    def area_wait_m(self) -> float | None:
        """An AREA asked before the run's first pose: its radius, round the move's own first pose."""
        c = self.call
        return c.area_m if c.centre is None else None

    @property
    def point(self) -> tuple[float, float]:
        if self.call.point is None:
            raise ValueError(f"{self.call.skill} needs a point")
        return self.call.point


Build = Callable[[Make], Skill]
Thing = Literal["own", "look_for", "person"] | None  # what the word's thing is
Spot = Literal["to", "at"] | None  # where its spot comes from


@dataclass(frozen=True)
class WordSpec:
    """What one action word needs and how its skill is made (review 2026-12-14 S-E4: one row a word instead
    of name tuples and if-chains in ten places). VARIANT POINT: a new word is a new row in WORDS."""

    build: Build
    thing: Thing = None  # own: the word's thing (unknown_thing); look_for: a move's LOOKFOR; person: a game's
    spot: Spot = None  # the run-frame spot it goes to (no_frame without the run's origin)
    place: bool = False  # or a name on the map instead of `to` (GOTO, no_place)
    run_ready: bool = False  # a run it names must be one the engine has (its AREA too, else no_frame)
    needs_depth: bool = False  # without the depth model it is refused (stale) before any frame
    move: bool = False  # a move (LLD §29.5): the home saved at most every HOME_SAVE_S after it
    game: bool = False  # only in the bridge's game mode; the camera stays where it points
    cm_to: Literal["back_m", "near_m"] | None = None  # what the start's cm means


def _roam(m: Make, mode: Literal["find", "wander", "explore", "point"]) -> Skill:
    c = m.call
    follower = None  # setxy: a RouteFollower to the point (review S-E1), in a RoamSkill for its book
    if mode == "point":
        follower = RouteFollower(m.planner, m.point, cost=m.cost, area_m=c.area_m, centre=c.centre)
    return RoamSkill(
        m.planner,
        mode,
        seconds=c.seconds if mode in ("wander", "explore") else None,
        rng=m.rng,
        cost=m.cost,
        area_m=c.area_m,
        centre=c.centre,
        memory=m.memory if mode == "find" else None,
        kind=kind_of(c.word or "") if mode == "find" else None,
        book=m.book,
        follower=follower,
    )


def _goto(m: Make) -> Skill:
    c = m.call
    return GotoMove(
        m.planner,
        m.point,
        near_m=c.near_m if c.skill == "goto_near" else None,
        for_s=c.seconds if c.skill == "goto_for" else None,
        look_for=c.look_for is not None,
        area=m.area,
        area_wait_m=m.area_wait_m,
        book=m.book,
        cost=m.cost,
        rng=m.rng,
        keep_near=_remembered(m),
    )


def _remembered(m: Make) -> list[tuple[float, float]]:
    """The remembered things (not gone) of the move's LOOKFOR kind (design-notes §307)."""
    word = m.call.look_for
    if word is None or m.memory is None:
        return []
    kind = kind_of(word)
    return [(r.x_m, r.y_m) for r in m.memory.things() if not r.gone and kind(r.word)]


def _approach(m: Make) -> Skill:
    near = m.call.near_m or m.planner.lim.stop_range_m
    return ApproachMove(
        m.planner,
        near,
        area=m.area,
        area_wait_m=m.area_wait_m,
        book=m.book,
        cost=m.cost,
        word=m.call.word,
    )


def _spin(m: Make) -> Skill:
    return SpinMove(
        m.planner,
        m.call.deg or 0.0,
        look_for=m.call.look_for is not None,
        area=m.area,
        area_wait_m=m.area_wait_m,
        book=m.book,
        cost=m.cost,
    )


def _lookstill(m: Make) -> Skill:
    c = m.call
    look = c.look_for is not None
    return LookStillMove(
        m.planner.lim,
        c.pan or 0.0,
        c.ms or 0,
        look_for=look,
        area=m.area,
        area_wait_m=m.area_wait_m,
        book=m.book,
    )


def _check(m: Make) -> Skill:
    return CheckMove(
        m.planner.lim, m.point, area=m.area, area_wait_m=m.area_wait_m, book=m.book, word=m.call.word
    )


def _game(m: Make) -> Skill:
    c = m.call
    return game_skill(c.skill, m.planner.lim, c.back_m, c.seconds, c.stop_m)


_GAME = WordSpec(_game, thing="person", game=True, cm_to="back_m")
WORDS: dict[str, WordSpec] = {
    "find": WordSpec(lambda m: _roam(m, "find"), thing="own", run_ready=True, needs_depth=True),
    "wander": WordSpec(lambda m: _roam(m, "wander"), run_ready=True),
    "explore": WordSpec(lambda m: _roam(m, "explore"), run_ready=True, needs_depth=True),
    "setxy": WordSpec(lambda m: _roam(m, "point"), spot="to"),
    "face": _GAME,
    "escape": _GAME,
    "follow": _GAME,
    "goto": WordSpec(_goto, thing="look_for", spot="to", place=True, move=True),
    "goto_near": WordSpec(_goto, thing="look_for", spot="to", place=True, move=True, cm_to="near_m"),
    "goto_for": WordSpec(_goto, thing="look_for", spot="to", place=True, move=True),
    "approach": WordSpec(_approach, thing="own", move=True, cm_to="near_m"),
    "spin": WordSpec(_spin, thing="look_for", move=True),
    "lookstill": WordSpec(_lookstill, thing="look_for", move=True),
    "check": WordSpec(_check, thing="own", spot="at", move=True),
}
SKILLS = tuple(WORDS)


def _thing_of(spec: WordSpec, ev: Start, names: Names) -> tuple[str | None, str | None] | str:
    """The word's own thing and its LOOKFOR (resolved), or why not."""
    if spec.game:
        no = game_refusal(ev.skill, ev.thing, ev.cm, ev.seconds)
        return (None, None) if no is None else no
    if spec.thing == "own":
        word = names.resolve(ev.thing or "")
        return "unknown_thing" if word is None else (word, None)
    if spec.thing == "look_for" and ev.look_for:
        look = names.resolve(ev.look_for)
        return "unknown_thing" if look is None else (None, look)
    return None, None


def _point_of(
    spec: WordSpec, ev: Start, book: RunBook, places: PlaceSpot | None
) -> tuple[float, float] | str | None:
    """The word's map point (None: it has none), or why not."""
    if spec.place and ev.to is None:  # a name on the map instead of a spot
        if ev.place is None:
            return "stale"
        point = None if places is None else places(ev.place)
        return "no_place" if point is None else point
    if spec.spot is None:
        return None
    spot = ev.at if spec.spot == "at" else ev.to
    if spot is None:
        return "stale"  # no place given
    if book.frame is None or not book.ready(ev.run):
        return "no_frame"
    return book.frame.to_map(spot)


def skill_call(ev: Start, book: RunBook, names: Names, places: PlaceSpot | None = None) -> SkillCall | str:
    """The call for a `skill_start`, or the `skill_failed` reason it gets at once (no frame sent): a thing
    the engine doesn't know (a person never resolves) is `unknown_thing`; a word it can't start `stale`; a
    spot in a run whose origin the engine doesn't have `no_frame` (LLD §29.2); a GOTO to a name the map
    doesn't have `no_place` (Tank Logo LLD §29.2, 7068)."""
    spec = WORDS.get(ev.skill)
    if spec is None:
        return "stale"
    things = _thing_of(spec, ev, names)
    if isinstance(things, str):
        return things
    if spec.run_ready and ev.run is not None and not book.ready(ev.run):
        return "no_frame"  # a run the engine missed: its AREA too (review 2026-12-13)
    point = _point_of(spec, ev, book, places)
    if isinstance(point, str):
        return point
    area_m, centre = (book.area_waiting_m, None) if book.area is None else (book.area[2], book.area[:2])
    cm_m = None if ev.cm is None else ev.cm / 100
    return SkillCall(
        skill=ev.skill,
        word=things[0],
        seconds=ev.seconds,
        point=point,
        area_m=area_m,
        centre=centre,
        back_m=cm_m if spec.cm_to == "back_m" else None,
        stop_m=None if ev.stop_cm is None else ev.stop_cm / 100,
        near_m=cm_m if spec.cm_to == "near_m" else None,
        deg=ev.deg,
        pan=ev.pan,
        ms=None if ev.ms is None else round(ev.ms),
        look_for=things[1],
    )


def word_skill(
    call: SkillCall,
    lim: Limits,
    cost: CostSettings | None,
    memory: ThingMemory | None,
    seed: int,
    book: SearchBook | None = None,
) -> Skill:
    """The skill for a word (LLD §21.2, the game words §28.3, the moves §29.5), from what the decisions log
    keeps (so a replay builds the same one); seed: wander's random choices; book: the run's memory for the
    word's thing (LLD §29.3)."""
    return WORDS[call.skill].build(Make(call, Planner(lim), cost, memory, random.Random(seed), book))


def sought(call: SkillCall) -> str | None:
    """The thing a word looks for: find's, APPROACH's and CHECK's own, another move's LOOKFOR."""
    return call.word if WORDS[call.skill].thing == "own" else call.look_for


def remember_found(memory: ThingMemory, word: str, at: tuple[float, float], wall_s: float, run: str) -> None:
    """What a CHECK found is remembered for the run (Tank Logo LLD §29.2: TRUE = found and remembered)."""
    memory.remember(word, at, wall_s, run)


def book_for(call: SkillCall, world: World) -> SearchBook:
    """The run's memory for a word: find's or a move's own thing, the others the LOOKFOR thing's (§29.3)."""
    own = WORDS[call.skill].thing in ("own", "look_for")
    return world.book.search_book(sought(call) if own else world.book.look_for)


def make_word_skill(call: SkillCall, world: World, seed: int) -> Skill:
    return word_skill(call, world.lim, world.cfg.cost, world.memory, seed, book_for(call, world))


def word_log(
    folder: Path,
    call: SkillCall,
    seed: int,
    lim: Limits,
    cost: CostSettings | None,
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
        cost=None if cost is None else asdict(cost),
        remembered=[asdict(r) for r in things],
        call=call.to_json(),  # the whole call, read back by keyword (review S-E4)
        book=None if book is None else book.to_json(things),
    )
    return log


def book_of(head: dict[str, Any], memory: ThingMemory) -> SearchBook | None:
    """The run's memory a serve word started from, from its log's first line (None: an older log - a fresh
    one, as the word had then)."""
    d = head.get("book")
    return None if d is None else SearchBook.from_json(d, memory.things())


def call_of(head: dict[str, Any]) -> SkillCall | None:
    """A word's call from its log's first line; a serve log from before S-E4 had its fields beside the
    mission (`centre`); None for an older cq-drive run's (its mission only)."""
    if "call" in head:
        return SkillCall.from_json(head["call"])
    if "centre" not in head:
        return None
    m = head["mission"]
    old = {k: head.get(k) for k in ("point", "centre", "back_m", "stop_m", "near_m", "deg", "pan", "ms")}
    return SkillCall.from_json(
        {
            "skill": m["action"],
            "word": m["thing"],
            "seconds": m["seconds"],
            "area_m": m["area_m"],
            "look_for": head.get("look_for"),
            **old,
        }
    )


SkillMaker = Callable[[SkillCall, "World", int], Skill]


def mission_call(action: str, thing: str | None, seconds: float | None, area_m: float | None) -> SkillCall:
    """cq-drive's mission (find / wander / explore, an area round the start) as a word's call: the same
    skill as serve builds (a find with no thing seeks a ball, as cq-drive always did)."""
    word = (thing or "ball") if action == "find" else None
    return SkillCall(skill=action, word=word, seconds=seconds, point=None, area_m=area_m, centre=None)
