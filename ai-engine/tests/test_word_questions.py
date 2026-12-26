"""The map questions (AI engine LLD §29.4): pure answers over a snapshot of the World and a copy of the run's
memory, in the run's frame, whole cm."""

from __future__ import annotations

import itertools
import math
import time
from typing import Any, cast

import numpy as np
import pytest

from conqueror_ai.app import word_questions as wq
from conqueror_ai.app.run_book import RunBook
from conqueror_ai.app.word_questions import WorldSnapshot, answer, resolve_thing, rule_out, snapshot_of
from conqueror_ai.domain.drive.costmap import CostSettings
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.search_book import LOOKED_M
from conqueror_ai.domain.memory import Remembered, ThingMemory
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.objects import Glimpse, Located
from conqueror_ai.domain.room_map import MapSnapshot, RoomMap
from conqueror_ai.domain.types import ObjectEstimate, Pose
from conqueror_ai.domain.vocabulary import Vocabulary

ORIGIN = Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0)  # facing map +x: run y = map x, run x = -map y
BOX = (0.0, 0.0, 1.0, 1.0)


def area(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [
        (float(x), float(y)) for x in np.arange(x0, x1 + 1e-9, 0.025) for y in np.arange(y0, y1 + 1e-9, 0.025)
    ]


def room(
    seen: list[tuple[float, float]] | None = None,
    walls: list[tuple[float, float]] | None = None,
    all_seen: bool = True,
    pose: Pose = ORIGIN,
) -> MapSnapshot:
    r = RoomMap()
    r.seen[:] = all_seen
    if seen:
        r.seen.reshape(-1)[r.cells(np.array(seen, dtype=np.float64))] = True
    if walls:
        c = r.cells(np.array(walls, dtype=np.float64))
        r.hit(c, "low")
        r.hit(c, "low")
        r.seen.reshape(-1)[c] = True
    return r.snapshot(0, pose, False, True)


def snap_of(m: MapSnapshot, pose: Pose = ORIGIN, **kw: Any) -> WorldSnapshot:
    return WorldSnapshot(
        pose,
        m,
        CostSettings(),
        Limits(),
        kw.get("seen", []),
        kw.get("maybes", []),
        kw.get("remembered", []),
        kw.get("skill_now_s", 100.0),
    )


def spot(v: object) -> tuple[int, int]:
    """An answer that is one spot [x, y]."""
    assert isinstance(v, list) and len(v) == 2  # pyright: ignore[reportUnknownArgumentType]
    x, y = cast("list[int]", v)
    return x, y


def spots(v: object) -> list[tuple[int, int]]:
    assert isinstance(v, list)
    return [spot(e) for e in cast("list[object]", v)]


def book_at(origin: Pose = ORIGIN) -> RunBook:
    b = RunBook()
    b.start(1)
    b.on_pose(origin)
    return b


def look_all_but(book: RunBook, keep: list[tuple[float, float]]) -> None:
    """Every looked-at cell round the tank, except the ones holding the `keep` points."""
    skip = {(math.floor(x / LOOKED_M), math.floor(y / LOOKED_M)) for x, y in keep}
    book.looked.cells = {(i, j) for i in range(-12, 12) for j in range(-12, 12)} - skip


# ---- unseen / edges: nearest by route (one planner pass per question)
def test_unseen_nearest_by_route_not_line() -> None:
    """Unlooked floor 0.9 m ahead behind a wall, and 1.25 m behind the tank in the open: behind is nearer."""
    wall = area(0.5, -2.0, 0.6, 1.5)
    book = book_at()
    look_all_but(book, [(0.95, 0.05), (-1.25, 0.05)])
    before = set(book.looked.cells)
    got = answer("unseen", None, snap_of(room(walls=wall)), book)
    assert spot(got)[1] < -100  # run y: behind the origin
    assert answer("unseen", None, snap_of(room(walls=wall)), book) == got  # asked twice: the same spot
    assert book.looked.cells == before  # nothing marked by asking


def test_edges_sorted_by_route_max_8() -> None:
    """Ten pockets of unseen floor round the tank: one spot per pocket's edge, nearest first, at most 8."""
    m = RoomMap()
    m.seen[:] = True
    pockets = [
        (1.0 * math.cos(a), 1.0 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 10, endpoint=False)
    ]
    pockets = [(x * (1 + 0.15 * k), y * (1 + 0.15 * k)) for k, (x, y) in enumerate(pockets)]
    for x, y in pockets:
        m.seen.reshape(-1)[m.cells(np.array(area(x - 0.2, y - 0.2, x + 0.2, y + 0.2), dtype=np.float64))] = (
            False
        )
    got = answer("edges", None, snap_of(m.snapshot(0, ORIGIN, False, True)), book_at())
    assert len(spots(got)) == 8
    d = [math.hypot(x, y) for x, y in spots(got)]
    assert all(b >= a - 15 for a, b in itertools.pairwise(d))  # nearest first (route ~ line here)
    assert max(d) < 1.0 * (1 + 0.15 * 8) * 100  # the two farthest pockets left out


def test_only_inside_the_area() -> None:
    book = book_at()
    look_all_but(book, [(1.6, 0.05)])  # the only unlooked floor is outside the area
    book.area = (0.0, 0.0, 1.0)
    book.maybes_of("toy").add((0.5, 0.0))
    book.maybes_of("toy").add((2.0, 0.0))
    s = snap_of(room())
    assert answer("unseen", None, s, book) == []
    assert answer("maybes", "toy", s, book) == [[0, 50]]
    assert answer("inarea?", (0, 90), s, book) is True and answer("inarea?", (0, 120), s, book) is False


def test_inarea_true_without_area() -> None:
    assert answer("inarea?", (0, 5000), snap_of(room()), book_at()) is True


def test_maybes_of_another_thing() -> None:
    """MAYBES of a thing other than LOOKFOR's: the run's maybes of it and this picture's sightings of it."""
    book = book_at()
    book.look_for = "ball"
    book.maybes_of("ball").add((0.4, 0.0))
    book.maybes_of("toy").add((1.0, 0.5))
    now = [Located("toy", 0.6, -0.3, 0.1, BOX), Located("ball", 0.7, 0.0, 0.1, BOX)]
    got = answer("maybes", "toy", snap_of(room(), maybes=now), book)
    assert got == [[30, 60], [-50, 100]]


def test_maybes_include_the_edge_of_a_thing_seen_outside_the_area() -> None:
    book = book_at()
    book.area = (0.0, 0.0, 1.0)
    got = answer("maybes", "toy", snap_of(room(), seen=[("toy", (3.0, 0.0))]), book)
    assert got == [[0, 70]]  # EDGE_IN_M inside the edge, toward it (as RoamSkill._inside)


def test_a_ruled_out_edge_spot_is_not_given_again() -> None:
    """Found by the sim (Plan S2, Review Focus 1): the edge spot toward a thing seen outside the area is made
    afresh from every picture - RULEOUT there must still cross it off, or the library's search loops on it
    (GOTO.NEAR, CHECK FALSE, RULEOUT, the same spot again ...) and never asks OUTSIDE?."""
    book = book_at()
    book.area = (0.0, 0.0, 1.0)
    seen = [("toy", (3.0, 0.0))]
    got = answer("maybes", "toy", snap_of(room(), seen=seen), book)
    assert got == [[0, 70]]
    rule_out(book, ThingMemory([]), (0.71, 0.01))  # the CHECK looked from near, a cm or so off: nothing there
    assert answer("maybes", "toy", snap_of(room(), seen=[("toy", (3.0, 0.05))]), book) == []


def test_glimpses_run_frame_bearings() -> None:
    """The run is turned to map +y: a glimpse along +y is 0 degrees, ahead; looked at again: left out; newest
    first."""
    origin = Pose(0, 0.0, 0.0, math.pi / 2, 0.0, 0.0)
    book = book_at(origin)
    gb = book.glimpses_of("toy")
    ahead = Glimpse("toy", (0.0, 1.0), math.pi / 2 - 0.1, math.pi / 2 + 0.1, 1)
    right = Glimpse("toy", (0.0, 0.0), -0.2, 0.2, 2)  # map +x: the run's right, 90 degrees
    looked = Glimpse("toy", (0.5, 0.5), 1.0, 1.2, 3)
    gb.add([ahead, right, looked])
    gb.looks.append(((0.5, 0.5), 1.1, 99.0))
    got = answer("glimpses", "toy", snap_of(room(), pose=origin), book)
    assert got == [[[0, 0], 79, 101], [[0, 100], -6, 6]]


def test_free_false_on_low_mark() -> None:
    m = room(walls=area(0.5, -0.05, 0.6, 0.05), seen=area(-1.0, -1.0, 1.0, 1.0), all_seen=False)
    s, b = snap_of(m), book_at()
    assert answer("free?", (0, 55), s, b) is False  # on the low mark
    assert answer("free?", (50, 0), s, b) is True  # open, seen floor
    assert answer("free?", (0, 300), s, b) is False  # never seen


def test_person_word_unknown_thing() -> None:
    words = [
        {"word": "toy", "floor": True, "names": ["car"]},
        {"word": "person", "floor": True, "names": ["man"]},
    ]
    vocab = Vocabulary.from_dict({"words": words})
    names = Names(vocab, ["football"])
    assert resolve_thing(names, "car") == "toy"
    assert resolve_thing(names, "man") is None and resolve_thing(names, "baby") is None
    assert resolve_thing(names, "dragon") is None


def test_ruleout_marks_memory_gone_third_time_kept() -> None:
    """RULEOUT marks a remembered thing there gone; the third ruling-out of a spot leaves memory as it is
    (Z9's rule: a thing seen there again and again is not dropped for good)."""
    r = Remembered("toy", 1.0, 0.0, 0.0, "home")
    memory, book = ThingMemory([r]), book_at()
    for k in range(3):
        r.gone = False  # seen there again
        rule_out(book, memory, (1.05, 0.0))
        assert r.gone is (k < 2)


def test_ruleout_then_failed_check_counts_one_try() -> None:
    """RULEOUT rules the maybe out and counts no try (CHECK rules nothing out: a try is counted once)."""
    book = book_at()
    book.maybes_of("toy").add((1.0, 0.0))
    rule_out(book, ThingMemory(), (1.0, 0.1))
    c = book.maybes_of("toy").all()[0]
    assert c.state == "ruled_out" and c.tries == 0


def test_pos_in_run_frame() -> None:
    origin = Pose(0, 1.0, 2.0, math.pi / 2, 0.0, 0.0)
    book = book_at(origin)
    assert answer("pos", None, snap_of(room(), pose=Pose(1, 0.5, 3.0, 0.0, 0.0, 0.0)), book) == [
        -50,
        100,
    ]  # left of the run's y axis


def test_where_seen_now_else_empty() -> None:
    """WHERE: a thing seen within 0.5 s, its spot; one seen 0.6 s ago is not there now."""
    from tests.test_world import world

    w = world()
    toy = ObjectEstimate(1, "toy", 1.0, 0.0, 0.0, 0.0, 0.05, 0, 9_400_000, "seen")
    w.map_run.p.objects = lambda: [toy]  # type: ignore[method-assign]
    w.map_run.p.pose = lambda: ORIGIN  # type: ignore[method-assign]
    book = book_at()
    assert answer("where", "toy", snapshot_of(w, 9.7, 1.0), book) == [0, 100]
    assert answer("where", "toy", snapshot_of(w, 10.0, 1.0), book) == []


def test_remember_nearest_of_run_and_home() -> None:
    """Of the remembered things (this run's and the home's), the nearest by route; a gone one never."""
    wall = area(0.5, -2.0, 0.6, 1.5)
    behind_wall = Remembered("toy", 0.9, 0.0, 0.0, "now")
    behind_tank = Remembered("toy", -1.3, 0.0, 0.0, "home")
    gone = Remembered("toy", -0.5, 0.0, 0.0, "home", gone=True)
    s = snap_of(room(walls=wall), remembered=[behind_wall, behind_tank, gone])
    assert answer("remember", "toy", s, book_at()) == [0, -130]
    assert answer("remember", "ball", s, book_at()) == []


def test_wanderspot_free_away_from_visited() -> None:
    from conqueror_ai.domain.drive.goals import VISIT_CELL_M, VISIT_NEAR_M

    book = book_at()
    visited = [(x, y) for x in np.arange(0.5, 2.5, 0.25) for y in np.arange(-0.5, 0.75, 0.25)]  # ahead
    for x, y in visited:
        book.visited.visits[(math.floor(x / VISIT_CELL_M), math.floor(y / VISIT_CELL_M))] = 99.0
    s = snap_of(room(), skill_now_s=100.0)
    got = answer("wanderspot", None, s, book)
    x, y = spot(got)
    p = (y / 100, -x / 100)  # the map point
    assert min(math.dist(p, v) for v in visited) > VISIT_NEAR_M - 0.15
    assert answer("wanderspot", None, s, book) == got  # the same spot when asked again
    assert len(book.visited.visits) == len(visited)  # no visit recorded by asking


def test_a_map_point_outside_the_map_is_not_reachable() -> None:
    assert answer("free?", (0, 100000), snap_of(room()), book_at()) is False


@pytest.mark.parametrize("q", ["pos", "unseen", "edges", "wanderspot"])
def test_questions_without_a_pose_give_empty(q: str) -> None:
    s = snap_of(room())
    no_pose = WorldSnapshot(None, s.snap, s.settings, s.lim, [], [], [], 0.0)
    assert answer(q, None, no_pose, book_at()) == []


async def test_copy_book_waits_for_the_tick() -> None:
    """Final review I1: the running skill writes the run's memory in the runner's thread (wander's visits);
    a question's copy is taken under the same lock as the tick, so it never sees a dict change size."""
    import threading

    from conqueror_ai.app.tick_gate import TickGate

    book, gate, done = RunBook(), TickGate(), threading.Event()
    book.start(1)

    def writer() -> None:
        i = 0
        while not done.is_set():
            with gate.ticking():  # as SkillRunner's tick
                if len(book.visited.visits) > 2000:
                    book.visited.visits.clear()
                for _ in range(50):
                    book.visited.visits[(i, i)] = float(i)
                    i += 1
            time.sleep(0.0005)  # between ticks the gate is free (a real tick comes ~10 times a second)

    t = threading.Thread(target=writer)
    t.start()
    try:
        for _ in range(300):
            await wq.copy_book(book, gate)
    finally:
        done.set()
        t.join()


# ---- OUTSIDE? (Plan S2 Task 3)
def test_outside_after_a_sighting_outside_the_area() -> None:
    book = book_at()
    book.area = (0.0, 0.0, 1.0)
    assert answer("outside?", "ball", snap_of(room()), book) is False
    book.saw_outside("ball", 3.0)
    assert answer("outside?", "ball", snap_of(room()), book) is True
    assert answer("outside?", "cup", snap_of(room()), book) is False


def test_outside_cleared_once_confirmed_inside() -> None:
    book = book_at()
    book.saw_outside("ball", 3.0)
    book.confirmed_inside("ball")
    assert answer("outside?", "ball", snap_of(room()), book) is False


def test_outside_is_a_thing_question() -> None:
    """An unknown thing is refused as for the other thing questions (unknown_thing, the bridge's 7053)."""
    assert "outside?" in wq.THING_QUESTIONS and "outside?" in wq.QUESTIONS


# ---- the final review (Plan S2): MAYBES never offers a spot the run gave up on
def test_a_sighting_at_a_ruled_out_spot_is_not_offered_again() -> None:
    book = book_at()
    rule_out(book, ThingMemory([]), (0.5, 0.0))
    s = snap_of(room(), maybes=[Located("toy", 0.5, 0.02, 0.1, (0.0, 0.0, 1.0, 1.0))])
    assert answer("maybes", "toy", s, book) == []


def test_an_edge_spot_missed_three_times_is_not_offered_again() -> None:
    book = book_at()
    book.area = (0.0, 0.0, 1.0)
    seen = [("toy", (3.0, 0.0))]
    assert answer("maybes", "toy", snap_of(room(), seen=seen), book) == [[0, 70]]
    for _ in range(3):  # GOTO.NEAR ends no_route each time: MISSED
        wq.missed(book, (0.7, 0.0))
    assert answer("maybes", "toy", snap_of(room(), seen=seen), book) == []
