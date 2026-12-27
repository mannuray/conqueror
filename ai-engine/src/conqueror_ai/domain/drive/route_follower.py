"""Follow a route to a map point (AI engine LLD §18.13, §21.2, §30; review S-E1): the part of roaming every
skill that drives uses - SETXY (RoamSkill "point"), GOTO, FOLLOW's route to its spot, ESCAPE's run, and in
waypoint mode wander / explore / find's legs (RoamSkill's own destinations).

Each tick: a route on the cost map to the point, slice 1's fan aiming 0.5 m along it (scored and slowed by
cost), the camera following the aim in steps. Stuck - no progress for stuck_s - the standard ways out run
(`Recovery`). Done at the point (SETXY: the centre within done_m; GOTO: the coast rule, design-notes §283);
no route for NO_ROUTE_S, or no nearer for POINT_PATIENCE_S, ends no_way. Safety (spec 9 §5): a stale map
stops the tank at once (2 s ends it); an echo nearer than clear_m ends it blocked; the slow planner while the
camera angle isn't trusted or there is no depth (unless slow_untrusted is False) and over the last
POINT_SLOW_M (unless slow_at_point is False). `retarget()` moves the point and keeps the speed and the
progress watch / ways out (FOLLOW's replans, review B1).

Waypoint mode (`RouteFollower.waypoints`, review S-E1's rest): no point and no tick of its own - the caller
(RoamSkill) runs the tick and the stop rules, picks each destination and its route, and drives through the
parts: `see` (the clock and the stale rule), `stand`, `pick`, `drive_along`, `stuck`, `recover`. No finish,
no patience, no no-route timer (no route is the caller's stuck); a new destination keeps the camera's last
pan, the clock and the stand (unlike retarget(), which starts the way again). The caller may keep its own
state words in `phase` (RoamSkill's RoamState: the same strings for start / drive / recover / done /
failed)."""

from __future__ import annotations

import math
from collections.abc import Callable

from conqueror_ai.domain.broken import Broken
from conqueror_ai.domain.drive.clock import Seeing, SkillClock
from conqueror_ai.domain.drive.costmap import CostMap, CostSettings
from conqueror_ai.domain.drive.costmaps import CostMaps
from conqueror_ai.domain.drive.curves import STOP, Command, XYTh
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.phases import Phase
from conqueror_ai.domain.drive.planner import Planner, bearing_deg
from conqueror_ai.domain.drive.recovery import ProgressWatch, Recovery
from conqueror_ai.domain.drive.route import XY, RoutePlanner, aim_point
from conqueror_ai.domain.drive.shared import DRIVE_PAN_STEP_DEG, PAN_LIMIT_DEG
from conqueror_ai.domain.drive.skill import Result, SkillInput, SkillOut
from conqueror_ai.domain.room_map import MapSnapshot

START_STAND_S = 1.0  # at the start: stand with the camera ahead so the map takes still pictures
NO_WAY_OUT = "no way out"  # a blocked end's detail: the ways out gave up (nothing in front - not the sonar)
POINT_DONE_M = 0.15  # setxy: the tank's centre this near the point is there (play tolerance, spec 0 §1.1)
NO_ROUTE_S = 5.0  # setxy: no route to the point for this long ends no_way
POINT_PROGRESS_M = 0.3  # setxy: a nearer best distance by this much is progress ...
POINT_PATIENCE_S = 40.0  # ... and this long without any ends no_way (unseen floor is passable: a point behind
# an unseen wall is explored toward until here)
POINT_SLOW_M = 0.5  # setxy: the last stretch at the slow speed, so it stops where it was sent


class RouteFollower:
    def __init__(
        self,
        planner: Planner,
        point: XY | None,
        *,
        cost: CostSettings | None = None,
        area_m: float | None = None,
        centre: XY | None = None,
        stand_s: float = START_STAND_S,
        slow_at_point: bool = True,
        slow_untrusted: bool = True,
        near_m: float = 0.0,
        done_m: float = POINT_DONE_M,
        coast_m: float | None = None,
        cmd: Command = STOP,
        on_stuck: Callable[[], None] | None = None,
    ) -> None:
        """point: None - waypoint mode (use `waypoints()`). area_m / centre: the play area (centre None:
        round the first pose). stand_s: 0 - no stand at the start. slow_at_point: the last POINT_SLOW_M at
        the slow speed (False for FOLLOW, which must keep curving, design-notes §252). slow_untrusted: False -
        the given planner even while the camera angle is not trusted (ESCAPE's run, LLD §28.26). near_m: the
        way may end at any open cell this near the point (GOTO.NEAR). done_m / coast_m: None coast - done
        with the centre within done_m (SETXY); with coast_m (GOTO, design-notes §283) - within POINT_DONE_M
        and either the point at most coast_m ahead and done_m beside, or passed. cmd: the command it starts
        from (it may be moving already). on_stuck: called each time it gets stuck (wander drops its
        destination)."""
        self.planner = planner
        self.slow = planner.slowed()
        self.lim = planner.lim
        self.settings = cost or CostSettings()
        self.routes = RoutePlanner(self.lim)
        self.recovery = Recovery(self.lim, planner.foot, self.lim.drive_tilt_deg)
        self.progress = ProgressWatch(self.recovery, self.settings.stuck_s)
        self.stand_s = stand_s
        self.slow_at_point, self.slow_untrusted = slow_at_point, slow_untrusted
        self.near_m, self.done_m, self.coast_m = near_m, done_m, coast_m
        self.on_stuck = on_stuck
        self.area_m = area_m
        self.area: tuple[float, float, float] | None = (  # (x, y, r); round the start once it is known
            None if centre is None or area_m is None else (centre[0], centre[1], area_m)
        )
        self.clock = SkillClock(self.lim)
        self._costs: CostMaps | None = None
        self.cmd = cmd
        self.point = point
        self._fresh()

    @classmethod
    def waypoints(
        cls,
        planner: Planner,
        *,
        cost: CostSettings | None = None,
        stand_s: float = START_STAND_S,
        slow_untrusted: bool = True,
        on_stuck: Callable[[], None] | None = None,
    ) -> RouteFollower:
        """Waypoint mode: the caller's destinations and routes, driven by the parts (see the module)."""
        return cls(
            planner,
            None,
            cost=cost,
            stand_s=stand_s,
            slow_at_point=False,
            slow_untrusted=slow_untrusted,
            on_stuck=on_stuck,
        )

    def _fresh(self) -> None:
        """Everything about the way to the point, as at the start."""
        self.phase: str = Phase.START  # a Phase (a waypoint caller's own words may be kept here too)
        self.route: list[XY] | None = None
        self.dest: XY | None = None
        self.clock.restart()
        self.pan: float | None = None  # where the camera was last sent
        self._start_t0: float | None = None
        self._no_route_t0: float | None = None
        self._best_m = math.inf  # the nearest it has been, as of the last progress ...
        self._best_t = 0.0  # ... and when

    def retarget(self, point: XY, cmd: Command) -> None:
        """A new point (FOLLOW's spot moved): the way and its timers start again; the speed (cmd) and the
        progress watch / ways out go on - a wedged follower still finds a way out (review B1)."""
        self.point, self.cmd = point, cmd
        self._fresh()

    @property
    def state(self) -> str:
        return self.phase

    @property
    def done(self) -> bool:
        return self.phase in (Phase.DONE, Phase.FAILED)

    def notes(self) -> SkillNotes:
        n = None if self.route is None else len(self.route)
        return SkillNotes(dest=self.dest, route=self.route, extra={"state": self.phase, "route_len": n})

    def cancel(self) -> SkillOut:
        return self.end(Result.CANCELLED)

    # ---- out
    def out(self, want: Command, cam: tuple[float, float] | None = None) -> SkillOut:
        """Toward `want` by the speed ramp."""
        self.cmd = self.clock.ramp(self.cmd, want)
        return SkillOut(self.cmd, cam)

    def halt(self, cam: tuple[float, float] | None = None) -> SkillOut:
        """Stop at once, not by the speed ramp: the way ahead is blocked (simulated wander: the ramp coasted
        the tank 2 s on into a bed edge)."""
        self.cmd = STOP
        return SkillOut(STOP, cam)

    def end(self, result: str | Result, detail: str = "") -> SkillOut:
        self.phase = Phase.DONE if result == "done" else Phase.FAILED
        self.cmd = STOP
        return SkillOut(STOP, None, Result(result), detail)

    def at_point(self, at: XYTh) -> bool:
        """The finish (design-notes §283): SETXY's centre-within-done_m, or GOTO's coast rule."""
        if self.point is None:
            raise Broken("self.point unset")
        d = math.dist(at[:2], self.point)
        if self.coast_m is None:
            return d <= self.done_m
        if d > POINT_DONE_M:
            return False
        dx, dy = self.point[0] - at[0], self.point[1] - at[1]
        c, s = math.cos(at[2]), math.sin(at[2])
        along, beside = dx * c + dy * s, -dx * s + dy * c
        return along <= 0.0 or (along <= self.coast_m and abs(beside) <= self.done_m)

    def _costmap(self, snap: MapSnapshot) -> CostMap:
        """One set of cost maps per map (LLD §19.3), the play area in them."""
        self._costs = CostMaps.of(self._costs, snap, self.settings, self.area)
        return self._costs.base()

    # ---- the parts (each tick's, and a waypoint caller's)
    def see(self, now_s: float, ok: bool) -> SkillOut | None:
        """The tick's clock and the stale rule (ok: the map, the pose and a snapshot are there): None - drive
        on; else the tick's out (it can't see: stop at once; 2 s of it ends stale)."""
        self.clock.tick(now_s)
        seeing = self.clock.seeing(now_s, ok)
        if seeing == Seeing.GIVE_UP:
            return self.end("stale")
        if seeing == Seeing.STOP:
            self.cmd = STOP
            return SkillOut(STOP)
        return None

    def stand(self, now_s: float) -> SkillOut | None:
        """At the start: stand stand_s with the camera ahead (the out), then None - driving."""
        if self.phase == Phase.START and self.stand_s <= 0.0:
            self.phase = Phase.DRIVE
        if self.phase == Phase.START:
            if self._start_t0 is None:
                self._start_t0, self.pan = now_s, 0.0
                return self.halt((0.0, self.lim.drive_tilt_deg))
            if now_s - self._start_t0 < self.stand_s - 1e-9:
                return self.halt()
            self.phase = Phase.DRIVE
        return None

    def pick(self, snap: MapSnapshot) -> Planner:
        """The planner: the slow one while the camera angle isn't trusted or there is no depth (unless
        slow_untrusted is False)."""
        trusted = snap.angle_trusted and snap.depth_ok
        return self.planner if trusted or not self.slow_untrusted else self.slow

    def drive_along(
        self,
        now_s: float,
        at: XYTh,
        cost: CostMap,
        planner: Planner,
        sonar_m: float | None,
        dest: XY,
        route: list[XY],
    ) -> SkillOut:
        """One step along `route` to `dest` (waypoint mode: the caller planned it; a new destination keeps
        the pan, the clock and the progress watch)."""
        self.dest, self.route = dest, route
        aim = aim_point(route, (at[0], at[1]))
        obstacle = None if sonar_m is None else sonar_m + self.lim.sonar_x_m
        # a waypoint is not a stop: cruise (the costs slow it near things; SETXY's last stretch is slowed by
        # the slow planner)
        want = planner.choose(at, self.cmd, aim, obstacle, cost, far_m=math.inf)
        if not self.progress.ok(now_s, at):
            return self.stuck(now_s, at)
        pan = max(-PAN_LIMIT_DEG, min(PAN_LIMIT_DEG, -bearing_deg(at, aim)))
        cam = None
        if self.pan is None or abs(pan - self.pan) > DRIVE_PAN_STEP_DEG:
            self.pan = pan
            cam = (pan, self.lim.drive_tilt_deg)
        return self.halt(cam) if want == STOP else self.out(want, cam)

    # ---- stuck: the standard ways out
    def stuck(self, now_s: float, at: XYTh) -> SkillOut:
        self.recovery.start(now_s, at)
        self.phase = Phase.RECOVER
        self.progress.reset()
        if self.on_stuck is not None:
            self.on_stuck()
        return self.halt()

    def recover(self, now_s: float, at: XYTh, cost: CostMap) -> SkillOut:
        out = self.recovery.tick(now_s, at, cost)
        if self.recovery.step == "blocked":
            return self.end("blocked", NO_WAY_OUT)
        if out is None:  # a step finished: try driving again
            self.phase, self.pan = Phase.DRIVE, 0.0
            return self.halt((0.0, self.lim.drive_tilt_deg))
        cmd, cam = out
        if cam is not None:
            self.pan = cam[0]
        return self.halt(cam) if cmd == STOP else self.out(cmd, cam)

    # ---- the tick (not in waypoint mode)
    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if self.point is None:
            raise RuntimeError("a waypoint follower has no tick: its caller drives the parts")
        at, snap = inp.at, inp.snap
        if self.area_m is not None and self.area is None and at is not None:  # play area: round the start
            self.area = (at[0], at[1], self.area_m)
        c = inp.costs  # the run's cost maps, built once - when they carry this area and settings
        if c is not None and c.area == self.area and c.settings == self.settings:
            self._costs = c
        if self.done:
            return SkillOut(STOP)
        stop = self.see(now_s, inp.map_ok and at is not None and snap is not None)
        if stop is not None:
            return stop
        if at is None or snap is None:
            raise Broken("at, snap unset (see() was ok)")
        d = math.dist(at[:2], self.point)
        if self.at_point(at):
            return self.end("done")
        if self._best_m - d >= POINT_PROGRESS_M:
            self._best_m, self._best_t = d, now_s
        elif now_s - self._best_t >= POINT_PATIENCE_S - 1e-9:
            return self.end(Result.NO_WAY, "no nearer to the point")
        if inp.sonar_m is not None and inp.sonar_m < self.lim.clear_m:
            return self.end("blocked")
        cost = self._costmap(snap)
        if (standing := self.stand(now_s)) is not None:
            return standing
        planner = self.pick(snap)
        if self.slow_at_point and d < POINT_SLOW_M:
            planner = self.slow
        if self.phase == Phase.RECOVER:
            return self.recover(now_s, at, cost)
        return self._drive(now_s, at, cost, planner, inp.sonar_m)

    def _drive(
        self, now_s: float, at: XYTh, cost: CostMap, planner: Planner, sonar_m: float | None
    ) -> SkillOut:
        if self.point is None:
            raise Broken("self.point unset")
        near = self.near_m
        route = self.routes.route(cost, (at[0], at[1]), self.point, goal_ok=near > 0, near_m=near)
        if route is None:  # no way for NO_ROUTE_S ends it (the tank stands and waits meanwhile)
            if self._no_route_t0 is None:
                self._no_route_t0 = now_s
            if now_s - self._no_route_t0 >= NO_ROUTE_S - 1e-9:
                return self.end(Result.NO_WAY, "no route to the point")
            return self.halt()
        self._no_route_t0 = None
        return self.drive_along(now_s, at, cost, planner, sonar_m, self.point, route)
