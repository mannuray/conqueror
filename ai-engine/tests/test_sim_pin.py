"""A pin of the sim path's numbers (Plan K2 Task 1, AI engine LLD §38.5): a scripted SimWorld run into a
World - still, turning, the camera sweeping, between words and during a word. `SimWorld` reads no clock, so
the numbers are the same on any laptop; Plan K2 moves code under this path and must leave every number as it
is."""

from __future__ import annotations

from typing import Any

from conqueror_ai.app.sim_serve import sim_picture_in
from conqueror_ai.app.world import World
from conqueror_ai.domain.drive.curves import Command
from conqueror_ai.domain.drive.sim import Box
from conqueror_ai.domain.sim_world import RoomSpec, SimWorld, Start, Thing
from tests.test_world_sim import world


def _r(v: float) -> float:
    return round(v, 6)


def run() -> World:
    spec = RoomSpec(
        "pin",
        [Box(0.8, -0.3, 1.0, 0.3, 0.0, 0.08)],
        (-2.5, -2.5, 2.5, 2.5),
        [Thing("ball", 1.2, 0.6)],
        [Start(0.0, 0.0, 0.0)],
        None,
    )
    s = SimWorld(spec, 0, 0, seed=0)
    w = world()
    now = [0.0]
    w.skill_clock = lambda: now[0]
    w.book.start(1)
    w.book.look_for = "ball"
    for k in range(40):
        t = 0.1 * (k + 1)
        now[0] = t
        if k == 10:
            s.set_cmd(Command(0.0, 60.0), t)  # a turn
        elif k == 15:
            s.set_cmd(Command(0.0, 0.0), t)
            s.set_cam(30.0, 0.0, t)  # a camera sweep
        elif k == 20:
            s.set_cam(0.0, 0.0, t)
            s.set_cmd(Command(5.0, 0.0), t)  # between words, driving slowly
            w.book.area = (0.0, 0.0, 1.0)  # the ball is outside it from now
        elif k == 30:
            w.start_word("ball")  # during a word
        sim_picture_in(w, s.step(t))
    return w


def digest(w: World) -> dict[str, Any]:
    room, b = w.map_run.room, w.book
    last = w.map_run.p.pose()
    t_us = 0 if last is None else last.t_us
    inp = w.input(4.0, 4.0, True)
    return {
        "maybes": sorted((_r(c.x_m), _r(c.y_m), c.state) for c in b.maybes_of("ball").all()),
        "glimpses": len(b.glimpses_of("ball").glimpses),
        "visits": sorted(_r(v) for v in b.visited.visits.values()),
        "looked": len(b.looked.cells),
        "outside": {k: _r(v) for k, v in b.outside.items()},
        "sightings": len(w.recent_sightings(t_us)),
        "low": _r(float(room.low.sum())),
        "high": _r(float(room.high.sum())),
        "seen": _r(float(room.seen.sum())),
        "person_us": w._person_us,  # pyright: ignore[reportPrivateUsage]
        "person": None if inp.person is None else repr(inp.person),
        "fix": None if inp.fix is None else (_r(inp.fix.x_m), _r(inp.fix.y_m)),
        "at": None if inp.at is None else tuple(_r(v) for v in inp.at),
        "glimpses_in": len(inp.glimpses),
        "maybes_in": len(inp.maybes),
    }


PIN: dict[str, Any] = {
    "maybes": [(1.2, 0.6, "pending")],
    "glimpses": 8,
    "visits": [2.1],
    "looked": 10,
    "outside": {"ball": 3.0},
    "sightings": 6,
    "low": -3552.399902,
    "high": -3560.399902,
    "seen": 1049.0,
    "person_us": 4000000,
    "person": None,
    "fix": (1.2, 0.6),
    "at": (0.014266, 0.004635, 0.314159),
    "glimpses_in": 0,
    "maybes_in": 1,
}  # from the base commit (2366b09): 29 used, 8 camera-moving and 3 turning pictures


def test_the_sim_path_is_pinned() -> None:
    assert digest(run()) == PIN
