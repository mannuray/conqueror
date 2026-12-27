"""The sim's world (AI engine LLD §31.4, Plan S1): a room file (boxes, walls, things, starts, the play
area), a simulated tank in it, the camera's pan and its settle time, and what each 0.1 s picture would give
the engine - map marks, the sonar, sure and unsure sightings, glimpses - all in the start's frame, as the
tank's odometry is (the run starts at 0, 0, 0)."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import numpy as np
import yaml

from conqueror_ai.domain.camera import FloatArray
from conqueror_ai.domain.depth import Marks
from conqueror_ai.domain.drive.curves import Command, XYTh
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.sim import Box, SimRoom, SimTank
from conqueror_ai.domain.grid import cell_key
from conqueror_ai.domain.objects import GATE_DPS, Glimpse, Located
from conqueror_ai.generated.bridge_limits import RATE_DEADMAN_MS

ROOMS = Path(__file__).resolve().parents[3] / "sim" / "rooms"
DIM_SURE_M = 1.1  # a dim thing is recognised for sure only this near, standing still (design-notes §179)
SETTLE_S = 0.35  # after a camera move, pictures are "still" only after this
DEADMAN_S = RATE_DEADMAN_MS / 1000  # the bridge's lease deadman: no drive this long, the tank stops
TOUCH_M = 0.005  # the body nearer than this to a box or wall is a touch
VIEW_HALF_DEG = 41.0
VIEW_M = 4.0
GLIMPSE_HALF_DEG = 3.0
SIGMA_M = 0.05
VISIT_M = 0.20
STOP = Command(0.0, 0.0)


class RoomError(ValueError):
    pass


@dataclass(frozen=True)
class Thing:
    cls: str
    x: float
    y: float
    dim: bool = False


@dataclass(frozen=True)
class Start:
    x: float
    y: float
    th_deg: float


@dataclass(frozen=True)
class RoomSpec:
    """starts / things: the comparison's starts and the goal thing's places (one at a time); outside: a place
    beyond the play area (7054); walled_in: a start with no way out (7024 / 7050)."""

    name: str
    boxes: list[Box]
    walls: tuple[float, float, float, float]
    things: list[Thing]
    starts: list[Start]
    area_m: float | None
    stop_cm: int = 10
    false_maybe_rate: float = 0.0
    dim_sure_m: float = DIM_SURE_M
    outside: Thing | None = None
    walled_in: Start | None = None

    def start(self, k: int) -> Start:
        """k < 0: the walled-in start."""
        if k < 0:
            if self.walled_in is None:
                raise RoomError(f"{self.name}: no walled_in start")
            return self.walled_in
        return self.starts[k]

    def thing(self, k: int | None) -> Thing | None:
        """k < 0: the thing outside the area; None: nothing to find."""
        if k is None:
            return None
        if k < 0:
            if self.outside is None:
                raise RoomError(f"{self.name}: no outside thing")
            return self.outside
        return self.things[k]


def _floats(v: object, n: int, where: str) -> list[float]:
    if not isinstance(v, list) or len(cast(list[object], v)) < n:
        raise RoomError(f"{where}: needs {n} numbers")
    return [float(cast(float, x)) for x in cast(list[object], v)]


def _thing(v: object, where: str) -> Thing:
    if not isinstance(v, dict):
        raise RoomError(f"{where}: needs cls, x, y")
    d = cast(dict[str, Any], v)
    missing = [k for k in ("cls", "x", "y") if k not in d]
    if missing:
        raise RoomError(f"{where}: needs {', '.join(missing)}")
    return Thing(str(d["cls"]), float(d["x"]), float(d["y"]), bool(d.get("dim", False)))


def _start(v: object, where: str) -> Start:
    x, y, th = _floats(v, 3, where)[:3]
    return Start(x, y, th)


def load_room(path: Path) -> RoomSpec:
    """A room file (ai-engine/sim/rooms/*.yaml); an odd one (a start or thing inside a box or outside the
    walls, a play area smaller than the body) is refused naming the file and the field."""
    try:
        raw = cast(dict[str, Any], yaml.safe_load(path.read_text()) or {})
        boxes = [Box(*_floats(b, 4, f"box {k}")[:6]) for k, b in enumerate(raw.get("boxes") or [])]
        x0, y0, x1, y1 = _floats(raw.get("walls", [-2.5, -2.5, 2.5, 2.5]), 4, "walls")[:4]
        spec = RoomSpec(
            name=str(raw.get("name", path.stem)),
            boxes=boxes,
            walls=(x0, y0, x1, y1),
            things=[_thing(t, f"thing {k}") for k, t in enumerate(raw.get("things") or [])],
            starts=[_start(s, f"start {k}") for k, s in enumerate(raw.get("starts") or [])],
            area_m=None if raw.get("area_m") is None else float(raw["area_m"]),
            stop_cm=int(raw.get("stop_cm", 10)),
            false_maybe_rate=float(raw.get("false_maybe_rate", 0.0)),
            dim_sure_m=float(raw.get("dim_sure_m", DIM_SURE_M)),
            outside=None if raw.get("outside") is None else _thing(raw["outside"], "outside"),
            walled_in=None if raw.get("walled_in") is None else _start(raw["walled_in"], "walled_in"),
        )
        _check(spec)
    except RoomError as e:
        raise RoomError(f"{path.name}: {e}") from None
    except (KeyError, TypeError, ValueError, yaml.YAMLError) as e:
        raise RoomError(f"{path.name}: {e}") from None
    return spec


def _check(spec: RoomSpec) -> None:
    room, lim = SimRoom(spec.boxes, spec.walls), Limits()
    if not spec.starts or not spec.things:
        raise RoomError("needs starts and things")
    x0, y0, x1, y1 = spec.walls
    if x0 >= x1 or y0 >= y1:
        raise RoomError(f"walls {list(spec.walls)} need x0 < x1 and y0 < y1")
    places = [(f"start {k}", s.x, s.y) for k, s in enumerate(spec.starts)]
    places += [(f"thing {k}", t.x, t.y) for k, t in enumerate(spec.things)]
    places += [] if spec.outside is None else [("outside", spec.outside.x, spec.outside.y)]
    places += [] if spec.walled_in is None else [("walled_in", spec.walled_in.x, spec.walled_in.y)]
    for name, x, y in places:  # the walls are slabs: a point beyond them is in no box (final review I2)
        if not (x0 < x < x1 and y0 < y < y1):
            raise RoomError(f"{name} is outside the walls")
    named = [(f"start {k}", s) for k, s in enumerate(spec.starts)]
    named += [] if spec.walled_in is None else [("walled_in", spec.walled_in)]
    for name, s in named:
        if room.body_gap((s.x, s.y, math.radians(s.th_deg)), lim) <= 0.0:
            raise RoomError(f"{name} is inside a box or a wall")
    things = [(f"thing {k}", t) for k, t in enumerate(spec.things)]
    things += [] if spec.outside is None else [("outside", spec.outside)]
    for name, t in things:
        if min(b.gap(t.x, t.y) for b in room.boxes + room.walls) <= 0.0:
            raise RoomError(f"{name} is inside a box or a wall")
    if spec.area_m is not None and spec.area_m < 2 * (lim.body_front_m + lim.body_rear_m):
        raise RoomError(f"area_m {spec.area_m} is smaller than the tank")


def seen(boxes: list[Box], at: XYTh, pan_right_deg: float, xy: tuple[float, float]) -> bool:
    """The thing at xy is in the camera's view (+-41 deg round the pan, within 4 m) and no standing box
    hides it (a ray from the tank's centre)."""
    d = math.dist(xy, at[:2])
    if d < 1e-9:
        return True
    left_deg = math.degrees(math.atan2(xy[1] - at[1], xy[0] - at[0]) - at[2])
    left_deg = (left_deg + 180.0) % 360.0 - 180.0
    if abs(left_deg + pan_right_deg) > VIEW_HALF_DEG or d > VIEW_M:  # pan + = right, bearing + = left
        return False
    ux, uy = (xy[0] - at[0]) / d, (xy[1] - at[1]) / d
    return not any(b.z0 < 0.02 and (h := b.ray(at[0], at[1], ux, uy)) is not None and h < d for b in boxes)


@dataclass(frozen=True)
class SimPicture:
    t_us: int
    at: XYTh
    pan_left_deg: float
    kind: str  # "used" | "turning" | "camera moving"
    marks: Marks | None
    sonar_m: float | None
    sure: list[Located]
    unsure: list[Located]
    glimpses: list[Glimpse]
    tilt_deg: float = 0.0  # up + (from_servo), the newest cam_set


@dataclass
class _Cam:
    pan_right_deg: float = 0.0
    tilt_deg: float = 0.0
    settle_until_s: float = 0.0


@dataclass
class _Cmd:
    cmd: Command = STOP
    at_s: float = -math.inf


@dataclass
class SimWorld:
    """One run: the room, the tank at start k, the goal thing (k < 0: outside the area), the seeded dice."""

    spec: RoomSpec
    start_k: int
    thing_k: int | None
    seed: int
    touches: int = 0
    _cam: _Cam = field(default_factory=_Cam)
    _cmd: _Cmd = field(default_factory=_Cmd)

    def __post_init__(self) -> None:
        s = self.spec.start(self.start_k)
        self.origin = (s.x, s.y, math.radians(s.th_deg))
        self.room = SimRoom(list(self.spec.boxes), self.spec.walls)
        self.tank = SimTank(*self.origin)
        self.goal = self.spec.thing(self.thing_k)
        self.lim = Limits()
        self._rng = random.Random(self.seed)
        self._now_s: float | None = None
        self._touching = False
        self.visited: set[tuple[int, int]] = (
            set()
        )  # 20 cm cells the tank's centre has been in (WANDER's score)

    # ---- inputs
    def set_cmd(self, cmd: Command, now_s: float) -> None:
        self._cmd = _Cmd(cmd, now_s)

    def camera(self) -> tuple[float, float]:
        """The camera's newest pan (+ = right) and tilt (up +)."""
        return self._cam.pan_right_deg, self._cam.tilt_deg

    def set_cam(self, pan_right_deg: float, tilt_deg: float, now_s: float) -> None:
        """The newest wins; the settle time restarts."""
        self._cam = _Cam(pan_right_deg, tilt_deg, now_s + SETTLE_S)

    # ---- the frame
    def local(self, x: float, y: float) -> tuple[float, float]:
        ox, oy, oth = self.origin
        c, s = math.cos(oth), math.sin(oth)
        dx, dy = x - ox, y - oy
        return (dx * c + dy * s, -dx * s + dy * c)

    def _local_at(self, at: XYTh) -> XYTh:
        x, y = self.local(at[0], at[1])
        return (x, y, at[2] - self.origin[2])

    def _local_xy(self, a: FloatArray) -> FloatArray:
        ox, oy, oth = self.origin
        c, s = math.cos(oth), math.sin(oth)
        dx, dy = a[:, 0] - ox, a[:, 1] - oy
        return np.stack([dx * c + dy * s, -dx * s + dy * c], axis=1).reshape(-1, 2)

    @property
    def at(self) -> XYTh:
        return self._local_at(self.tank.at)

    # ---- one tick
    def _command(self, now_s: float) -> Command:
        c = self._cmd
        return STOP if now_s - c.at_s > DEADMAN_S else c.cmd

    def _drive(self, cmd: Command, dt: float) -> None:
        v = cmd.v_cms
        if v > 0:  # the Uno's brake: never past the stop distance
            echo = self.room.sonar(self.tank.at)
            if echo is not None:
                v = min(v, max(0.0, echo - self.spec.stop_cm / 100.0) / dt * 100.0)
        self.tank.step(Command(v, cmd.w_dps), dt)
        touching = self.room.body_gap(self.tank.at, self.lim) < TOUCH_M
        self.touches += touching and not self._touching
        self._touching = touching
        self.visited.add(cell_key((self.tank.at[0], self.tank.at[1]), VISIT_M))

    def step(self, now_s: float) -> SimPicture:
        cmd = self._command(now_s)
        if self._now_s is not None and now_s > self._now_s:
            self._drive(cmd, now_s - self._now_s)
        self._now_s = now_s
        at = self.tank.at
        pan = self._cam.pan_right_deg
        if abs(cmd.w_dps) > GATE_DPS:
            kind = "turning"
        elif now_s < self._cam.settle_until_s:
            kind = "camera moving"
        else:
            kind = "used"
        t_us = round(now_s * 1e6)
        still = cmd.v_cms == 0 and cmd.w_dps == 0
        sure, unsure, glimpses = self._sightings(at, pan, kind, still, t_us)
        marks = None
        if kind == "used":
            m = self.room.marks(at, pan_deg=pan)
            lx = self._local_xy
            marks = Marks(lx(m.floor_xy), lx(m.low_xy), lx(m.high_xy), lx(m.above_xy))
        return SimPicture(
            t_us, self._local_at(at), -pan, kind, marks, self.room.sonar(at), sure, unsure, glimpses
        )

    def _sightings(
        self, at: XYTh, pan: float, kind: str, still: bool, t_us: int
    ) -> tuple[list[Located], list[Located], list[Glimpse]]:
        sure: list[Located] = []
        unsure: list[Located] = []
        glimpses: list[Glimpse] = []
        g = self.goal
        if g is not None and seen(self.room.boxes, at, pan, (g.x, g.y)):
            lx, ly = self.local(g.x, g.y)
            if kind == "turning":  # a turning picture's sightings are maybes only (LLD §25 A1)
                unsure.append(Located(g.cls, lx, ly, SIGMA_M, (0.0, 0.0, 0.0, 0.0)))
            elif kind == "camera moving":  # glimpses: bearings only (§25 A2)
                here = self._local_at(at)
                b = math.atan2(ly - here[1], lx - here[0])
                h = math.radians(GLIMPSE_HALF_DEG)
                glimpses.append(Glimpse(g.cls, (here[0], here[1]), b - h, b + h, t_us))
            elif not g.dim or (math.dist((g.x, g.y), at[:2]) <= self.spec.dim_sure_m and still):
                sure.append(Located(g.cls, lx, ly, SIGMA_M, (0.0, 0.0, 0.0, 0.0)))
            else:
                unsure.append(Located(g.cls, lx, ly, SIGMA_M, (0.0, 0.0, 0.0, 0.0)))
        if kind == "used":
            unsure += self._false_maybe(at, pan)
        return sure, unsure, glimpses

    def _false_maybe(self, at: XYTh, pan: float) -> list[Located]:
        """With false_maybe_rate per used picture, a maybe of the goal's class on free floor in view. Always
        three draws, so the dice stay in step whatever happens."""
        r, d, a = self._rng.random(), self._rng.uniform(0.5, 2.0), self._rng.uniform(-35.0, 35.0)
        if r >= self.spec.false_maybe_rate:
            return []
        th = at[2] - math.radians(pan) + math.radians(a)
        x, y = at[0] + d * math.cos(th), at[1] + d * math.sin(th)
        x0, y0, x1, y1 = self.spec.walls
        if not (x0 + 0.1 < x < x1 - 0.1 and y0 + 0.1 < y < y1 - 0.1) or any(
            b.gap(x, y) < 0.1 for b in self.room.boxes
        ):
            return []
        lx, ly = self.local(x, y)
        return [Located(self.goal.cls if self.goal else "ball", lx, ly, SIGMA_M, (0.0, 0.0, 0.0, 0.0))]

    def telem(self) -> dict[str, int]:
        """What the runner reads as the Uno's telemetry (bridge LLD R37.2): heading + = left, as the
        engine's."""
        x, y, th = self.at
        echo = self.room.sonar(self.tank.at)
        return {
            "yaw_cdeg": round(math.degrees(th) * 100),
            "distance_mm": 0 if echo is None else round(echo * 1000),
            "x_mm": round(x * 1000),
            "y_mm": round(y * 1000),
        }
