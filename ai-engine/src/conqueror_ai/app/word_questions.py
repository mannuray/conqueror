"""The map questions of the engine words (AI engine LLD §29.4): POS, WHERE, INAREA?, REMEMBER, MAYBES,
GLIMPSES, UNSEEN, EDGES, FREE?, WANDERSPOT - and RULEOUT / MISSED, which change the run's memory.

A question never changes the search: `answer` reads a snapshot of the World and a copy of the run's memory,
so it runs in a worker thread (`asyncio.to_thread`) while a word drives. Answers are in the run's frame (x
right, y ahead of the run's origin), whole cm; only reachable spots inside the play area; "nearest" is by
route (one planner pass per question). RULEOUT / MISSED run on the loop (`rule_out`, `missed`)."""

from __future__ import annotations

import copy
import math
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace

import cv2
import numpy as np
from numpy.typing import NDArray

from conqueror_ai.app.game_serve import is_person
from conqueror_ai.app.questions import SEEN_S
from conqueror_ai.app.run_book import RULE_M, RunBook
from conqueror_ai.app.tick_gate import tick_gate
from conqueror_ai.app.world import World
from conqueror_ai.domain.camera import FloatArray
from conqueror_ai.domain.drive.costmap import CostMap, CostSettings
from conqueror_ai.domain.drive.costmaps import CostMaps
from conqueror_ai.domain.drive.goal import kind_of
from conqueror_ai.domain.drive.goals import SearchGoal, WanderGoal
from conqueror_ai.domain.drive.goals import frontier as frontier_of
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.places import XY, RunFrame
from conqueror_ai.domain.drive.route import RouteGrid, RoutePlanner
from conqueror_ai.domain.drive.search_book import LookedFloor, VisitLog, looked_key
from conqueror_ai.domain.memory import Remembered, ThingMemory
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.objects import Located
from conqueror_ai.domain.reach import CHECK_CLOSE_M, EDGE_IN_M, SAME_SPOT_M
from conqueror_ai.domain.room_map import MapSnapshot
from conqueror_ai.domain.types import Pose

SPOTS_MAX = 8  # MAYBES, EDGES (Tank Logo LLD §29.2)
GLIMPSES_MAX = 6
GONE_RULINGS_MAX = (
    2  # RULEOUT marks a remembered thing gone the first two times at a spot, not the third (Z9)
)
WANDER_SEED = 0  # WANDERSPOT's own random numbers: the same spot when asked again

Answer = bool | int | list[object]
Arg = str | tuple[float, float] | None


@dataclass(frozen=True)
class WorldSnapshot:
    """What a question reads of the World, taken on the loop (copies: the World goes on meanwhile)."""

    pose: Pose | None
    snap: MapSnapshot
    settings: CostSettings
    lim: Limits
    seen: list[tuple[str, XY]]  # things seen now: confirmed within SEEN_S and single sightings (SEE?'s rule)
    maybes: list[Located]  # the newest picture's sightings, sure or not
    remembered: list[Remembered]  # the memory of things (this run's and the home's), not gone
    skill_now_s: float  # the skills' clock (wander's visit times)


def snapshot_of(world: World, now_s: float | None, skill_now_s: float) -> WorldSnapshot:
    """The World now, for a question. now_s: the bridge clock (None: nothing counts as seen now)."""
    pose = world.pose()
    snap = world.map_run.snapshot(0 if pose is None else pose.t_us, False)
    seen: list[tuple[str, XY]] = []
    if now_s is not None:
        seen += [
            (o.cls, (o.x_m, o.y_m))
            for o in world.objects()
            if o.state == "seen" and now_s - o.last_seen_us / 1e6 <= SEEN_S
        ]
        seen += [(s.cls, (s.x, s.y)) for s in world.recent_sightings(round(now_s * 1e6))]
    remembered = [replace(r) for r in world.memory.things() if not r.gone]
    return WorldSnapshot(
        pose, snap, world.cfg.cost, world.lim, seen, list(world.maybes()), remembered, skill_now_s
    )


def resolve_thing(names: Names, thing: str) -> str | None:
    """The word a question asks about; a person is never one (as FIND: `unknown_thing`, 7053)."""
    return None if is_person(thing) else names.resolve(thing)


async def copy_book(book: RunBook, tick_lock: threading.Lock) -> RunBook:
    """The run's memory as it is now, for a question in a worker thread - copied between the running skill's
    ticks (`tick_lock`, held by SkillRunner while it ticks in its thread and writes the memory; final review
    I1: a dict that grew during the copy ended the session). Waits at the tick gate, never blocking the loop
    (LLD §36); the copy itself stays on the loop, as code there changes the book without the lock (a word's
    start adds its maybes, telemetry sets the origin) and a copy in a thread would race them."""
    async with tick_gate(tick_lock):
        return copy.deepcopy(book)


# ---- RULEOUT / MISSED: on the loop, they change the run's memory
def rule_out(book: RunBook, memory: ThingMemory, spot: XY) -> None:
    """Every thing's maybes near the spot ruled out; a remembered thing there marked gone - the first
    GONE_RULINGS_MAX times at that spot only (a thing seen there again and again stays remembered)."""
    book.ruleout(spot)
    k = looked_key(spot)
    book.ruled[k] = n = book.ruled.get(k, 0) + 1
    if n > GONE_RULINGS_MAX:
        return
    for r in memory.things():
        if not r.gone and math.dist((r.x_m, r.y_m), spot) <= RULE_M:
            memory.mark_gone(r)


def missed(book: RunBook, spot: XY) -> None:
    book.missed(spot)


# ---- the questions: pure
class _Ask:
    """One question's map: the cost map with the play area, one planner pass from the tank."""

    def __init__(self, ws: WorldSnapshot, book: RunBook, frame: RunFrame, pose: Pose) -> None:
        self.ws, self.book, self.frame, self.pose = ws, book, frame, pose
        self.at = (pose.x_m, pose.y_m, pose.th_rad)
        self.cost: CostMap = CostMaps(ws.snap, ws.settings, book.area).base()
        self.planner = RoutePlanner(ws.lim)
        self._reach: FloatArray | None = None

    @property
    def grid(self) -> RouteGrid:
        return self.planner.grid(self.cost)  # made once, kept on the cost map

    def reach(self) -> FloatArray:
        if self._reach is None:
            self._reach = self.planner.costs(self.cost, self.at[:2])
        return self._reach

    def run(self, p: XY) -> list[object]:
        x, y = self.frame.spot_of(p)
        return [round(x), round(y)]

    def inside(self, p: XY) -> bool:
        a = self.book.area
        return a is None or math.dist(p, a[:2]) <= a[2]

    def cost_to(self, p: XY, near_m: float = 0.0) -> float:
        """The route cost to the spot (or to within near_m of it: a thing sits on its own marks); inf when
        there is no way, or it lies off the map."""
        r = self.reach()
        g = r.shape[0]
        try:
            i0, j0 = self.grid.cell(*p)
        except ValueError:
            return math.inf
        if near_m <= 0:
            return float(r[i0, j0])
        cell = self.grid.centre(1, 0)[0] - self.grid.centre(0, 0)[0]
        n = math.ceil(near_m / cell)
        best = math.inf
        for i in range(max(0, i0 - n), min(g, i0 + n + 1)):
            for j in range(max(0, j0 - n), min(g, j0 + n + 1)):
                if math.dist(self.grid.centre(i, j), p) <= near_m:
                    best = min(best, float(r[i, j]))
        return best

    def nearest(self, points: list[XY], limit: int, near_m: float = CHECK_CLOSE_M) -> list[list[object]]:
        """The reachable points inside the area, nearest by route first, at most `limit`."""
        costed = [(c, p) for p in points if self.inside(p) and math.isfinite(c := self.cost_to(p, near_m))]
        costed.sort(key=lambda e: e[0])
        return [self.run(p) for _, p in costed[:limit]]


def answer(q: str, arg: Arg, ws: WorldSnapshot, book: RunBook) -> Answer:
    """The answer to a map question. `arg`: the resolved word, or a run-frame spot (cm). `book` is a copy
    (copy_book): nothing here changes the search."""
    frame, pose = book.frame, ws.pose
    if frame is None:
        return []
    if q == "inarea?":
        a = book.area
        p = frame.to_map(_spot(arg))
        return a is None or math.dist(p, a[:2]) <= a[2]
    if pose is None:
        return False if q == "free?" else []
    ask = _Ask(ws, book, frame, pose)
    if q in _BY_SPOT:
        return _BY_SPOT[q](ask, frame.to_map(_spot(arg)))
    if q in _BY_THING:
        return _BY_THING[q](ask, str(arg))
    return _PLAIN[q](ask)


def _spot(arg: Arg) -> tuple[float, float]:
    if not isinstance(arg, tuple):
        raise ValueError("this question needs a spot")
    return arg


def _pos(a: _Ask) -> list[object]:
    return a.run((a.pose.x_m, a.pose.y_m))


def _free(a: _Ask, p: XY) -> bool:
    """The body rule (as the routes): seen floor the tank's centre can stand on, inside the area."""
    return a.cost.seen_at(*p) and a.cost.dist_m(*p) >= a.planner.half_w


def _where(a: _Ask, word: str) -> list[object]:
    kind = kind_of(word)
    here = [p for c, p in a.ws.seen if kind(c)]
    if not here:
        return []
    return a.run(min(here, key=lambda p: math.dist(p, a.at[:2])))


def _remember(a: _Ask, word: str) -> list[object]:
    kind = kind_of(word)
    got = a.nearest([(r.x_m, r.y_m) for r in a.ws.remembered if kind(r.word) and not r.gone], 1)
    return got[0] if got else []


def _maybes(a: _Ask, word: str) -> list[object]:
    """The run's maybes of the thing, this picture's sightings of it, and the edge spot of one seen outside
    the play area (EDGE_IN_M inside, toward it - RoamSkill._inside)."""
    kind = kind_of(word)
    cands = a.book.maybes.get(word)
    points = [] if cands is None else [c.spot for c in cands.pending()]
    points += [(m.x, m.y) for m in a.ws.maybes if kind(m.cls)]
    area = a.book.area
    if area is not None:
        for c, p in a.ws.seen:
            d = math.dist(p, area[:2])
            if kind(c) and d > area[2]:
                k = (area[2] - EDGE_IN_M) / d
                edge = (area[0] + (p[0] - area[0]) * k, area[1] + (p[1] - area[1]) * k)
                # made afresh per picture: a RULEOUT there crosses it off too (Plan S2, found by the sim)
                if all(math.dist(edge, r) > RULE_M for r in a.book.given_up):
                    points.append(edge)
    given_up = a.book.given_up  # a spot the run gave up on is never offered again (Plan S2 final review)
    points = [p for p in points if all(math.dist(p, r) > RULE_M for r in given_up)]
    return list[object](a.nearest(_distinct(points), SPOTS_MAX))


def _distinct(points: list[XY]) -> list[XY]:
    out: list[XY] = []
    for p in points:
        if all(math.dist(p, q) > SAME_SPOT_M / 5 for q in out):
            out.append(p)
    return out


def _glimpses(a: _Ask, word: str) -> list[object]:
    """The thing's glimpses not looked at again, newest first: [[x, y], lo, hi] - where the tank was and the
    bearings in the run's frame (0 = ahead at the origin, right +)."""
    gb = a.book.glimpses.get(word)
    if gb is None:
        return []
    out: list[object] = []
    for g in reversed(gb.glimpses):
        if gb.looked_again(g):
            continue
        lo, hi = _run_bearing(a.frame, g.hi_rad), _run_bearing(a.frame, g.lo_rad)
        out.append([a.run(g.at), round(lo), round(hi)])
        if len(out) == GLIMPSES_MAX:
            break
    return out


def _run_bearing(frame: RunFrame, b: float) -> float:
    """A map bearing (rad, counter-clockwise) as the run's (degrees from ahead at the origin, right +)."""
    return -math.degrees(math.remainder(b - frame.origin.th_rad, math.tau))


def _unseen(a: _Ask) -> list[object]:
    goal = SearchGoal(LookedFloor(set(a.book.looked.cells)), set(a.book.edges_reached))
    p = goal.pick(a.ws.skill_now_s, a.at, a.cost, a.planner)
    return [] if p is None else a.run(p)


def _edges(a: _Ask) -> list[object]:
    """One spot per stretch of frontier not reached yet - its nearest cell by route - nearest first."""
    frontier = frontier_of(a.cost, a.planner.half_w).copy()  # marked below: a copy
    reach = a.reach()
    reached = a.book.edges_reached
    g = frontier.shape[0]
    for i, j in zip(*np.nonzero(frontier), strict=True):
        if looked_key(a.grid.centre(int(i), int(j))) in reached:
            frontier[i, j] = False
    labels = _labels(frontier)
    best: dict[int, tuple[float, int, int]] = {}
    for i, j in zip(*np.nonzero(frontier & np.isfinite(reach[:g, :g])), strict=True):
        lab, c = int(labels[i, j]), float(reach[i, j])
        if lab not in best or c < best[lab][0]:
            best[lab] = (c, int(i), int(j))
    spots = sorted(best.values())[:SPOTS_MAX]
    return [a.run(a.grid.centre(i, j)) for _, i, j in spots]


def _labels(mask: NDArray[np.bool_]) -> NDArray[np.int32]:
    _, labels = cv2.connectedComponents(mask.astype(np.uint8), connectivity=8)
    return labels.astype(np.int32)


def _wanderspot(a: _Ask) -> list[object]:
    goal = WanderGoal(random.Random(WANDER_SEED), a.ws.lim, VisitLog(dict(a.book.visited.visits)))
    p = goal.pick(a.ws.skill_now_s, a.at, a.cost, a.planner, random.Random(WANDER_SEED))
    return [] if p is None else a.run(p)


_PLAIN: dict[str, Callable[[_Ask], list[object]]] = {
    "pos": _pos,
    "unseen": _unseen,
    "edges": _edges,
    "wanderspot": _wanderspot,
}


def _outside(a: _Ask, word: str) -> bool:
    """Seen only outside the play area this run (and not found inside since): AI engine LLD §31.2."""
    return word in a.book.outside


_BY_THING: dict[str, Callable[[_Ask, str], Answer]] = {
    "where": _where,
    "remember": _remember,
    "maybes": _maybes,
    "glimpses": _glimpses,
    "outside?": _outside,
}
_BY_SPOT: dict[str, Callable[[_Ask, XY], Answer]] = {"free?": _free}
THING_QUESTIONS = frozenset(_BY_THING)
SPOT_QUESTIONS = frozenset({*_BY_SPOT, "inarea?", "ruleout", "missed"})
QUESTIONS = frozenset({*_PLAIN, *_BY_THING, *SPOT_QUESTIONS})
