"""ESCAPE (AI engine LLD §28.24, §33; Plan K3 moved it here from game_skills.py, LLD §39)."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace

from conqueror_ai.domain.broken import Broken
from conqueror_ai.domain.drive.curves import STOP, Command, XYTh
from conqueror_ai.domain.drive.game_skills import (
    BACK_OFF_M,
    ESCAPE_FROM_M,
    ESCAPE_PAN_DEG,
    FACE_PAN_DEG,
    FRESH_US,
    GAME_V_CAP_CMS,
    PASS_M,
    RUN_BEHIND_DEG,
    RUN_COUNTS_M,
    RUN_GAP_S,
    RUN_MAX_S,
    RUN_SHORTER_M,
    RUN_SPIN_FROM_DEG,
    RUN_START_S,
    RUN_TOWARDS_M,
    RUN_TRIES,
    RUN_TURN_MAX_S,
    RUN_TURNS_DEG,
    START_WAIT_S,
    VIEW_DEG,
    WALL_DEG,
    WALL_M,
    WALL_S,
    WALL_START_S,
    FaceSkill,
    GameSkill,
    OrbitSkill,
    PassPlan,
    Ticks,
    area_of,
    pass_plan,
    wrap_deg,
)
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.phases import EscapePhase
from conqueror_ai.domain.drive.planner import Planner
from conqueror_ai.domain.drive.route import XY, RoutePlanner
from conqueror_ai.domain.drive.route_follower import Phase, RouteFollower
from conqueror_ai.domain.drive.skill import Result, SkillInput, SkillOut


class Progress:
    """The wall rule (LLD §28.24): a move commanded at least WALL_S, and in the last WALL_S the pose moved
    less than WALL_M and turned less than WALL_DEG - a wall, or the bridge holding the tracks."""

    def __init__(self) -> None:
        self._since: float | None = None  # when the commanded move began
        self._moved: float | None = None  # when the pose first changed after it (the real tank starts late)
        self._first: XYTh | None = None
        self._trail: list[tuple[float, XYTh]] = []

    def note(self, now_s: float, at: XYTh, moving: bool) -> None:
        if not moving:
            self._since, self._moved, self._first, self._trail = None, None, None, []
            return
        if self._since is None:
            self._since, self._first = now_s, at
        elif self._moved is None and self._first is not None and self._changed(self._first, at):
            self._moved = now_s
        self._trail.append((now_s, at))
        while len(self._trail) > 1 and self._trail[1][0] <= now_s - WALL_S + 1e-9:
            self._trail.pop(0)

    def stuck(self, now_s: float) -> bool:
        if self._since is None or not self._trail:
            return False
        if self._moved is None:  # not moved at all yet: a slow start, or already against a wall
            return now_s - self._since >= WALL_START_S - 1e-9
        if now_s - self._moved < WALL_S - 1e-9:
            return False
        (_, a), (_, b) = self._trail[0], self._trail[-1]
        turned = abs(wrap_deg(math.degrees(b[2] - a[2])))
        return math.dist(a[:2], b[:2]) < WALL_M and turned < WALL_DEG

    @staticmethod
    def _changed(a: XYTh, b: XYTh) -> bool:
        return math.dist(a[:2], b[:2]) >= 0.005 or abs(wrap_deg(math.degrees(b[2] - a[2]))) >= 1.0


@dataclass
class Runs:
    """What lasts across ESCAPE's phases (LLD §39.2); everything else belongs to one phase."""

    tried: set[tuple[float, float]] = field(
        default_factory=lambda: set[tuple[float, float]]()
    )  # (length, turn)
    tries: int = 0
    ran: bool = False  # a run try counted (moved RUN_COUNTS_M)
    fwd_used_s: float = 0.0  # forward driving, summed over the tries (owner §259, bridge R34.17)
    run_prev_s: float | None = None  # the run's previous tick
    passed: bool = False  # the pass round the person was tried (once per ESCAPE, LLD §33)
    pass_failed: bool = False  # ... and aborted: the search ends "no way past"


class Step(ABC):
    """One phase of ESCAPE (LLD §39.2): its own fields and its own wall rule (`progress`, noted each tick)."""

    def __init__(self, name: EscapePhase) -> None:
        self.name = name
        self.progress = Progress()

    @abstractmethod
    def tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut: ...

    def inner(self) -> list[Ticks]:
        """The skill this phase drives through now: a stale map still reaches it (GameSkill._clock)."""
        return []


class Start(Step):
    """Decides only on a fresh sighting in view (it must know where they are); without one it stands still up
    to START_WAIT_S first - one missed picture is not "gone" (design-notes §267)."""

    def __init__(self) -> None:
        super().__init__(EscapePhase.START)
        self.start_s: float | None = None  # the first tick: the start waits from here

    def tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        if self.start_s is None:
            self.start_s = esc.fresh()
        why = self._why_not(inp)
        if why is not None:
            waited = esc.fresh() - self.start_s >= START_WAIT_S - 1e-9
            return esc.end(Result.NO_WAY, why) if waited else esc.halt()
        if esc.near(inp):
            return esc.to_back(at)
        return esc.go(Watch(), now_s, at, inp)

    @staticmethod
    def _why_not(inp: SkillInput) -> str | None:
        p, snap = inp.person, inp.snap
        if p is None or not p.seen or p.d_m is None or abs(p.bearing_deg) > VIEW_DEG:
            return "the person is not in view"
        if snap is None or snap.t_us - p.t_us > FRESH_US:
            return "no fresh picture of the person"
        return None


class Watch(Step):
    """Farther than ESCAPE_FROM_M: FACE them (again each time FACE is done) until they come near."""

    def __init__(self) -> None:
        super().__init__(EscapePhase.WATCH)
        self.face: FaceSkill | None = None

    def inner(self) -> list[Ticks]:
        return [] if self.face is None else [self.face]

    def tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        if esc.near(inp):
            return esc.to_back(at)
        if self.progress.stuck(now_s):  # a turn the bridge holds (R34.14): not for ever
            return esc.end(Result.LOST, "could not turn to look")
        if self.face is None:
            self.face = FaceSkill(esc.lim, esc.pan)  # the camera is where it is
        out = self.face.tick(now_s, inp)
        if out.cam is not None:
            esc.pan = out.cam[0]
        if out.result == Result.LOST:
            return esc.end(Result.LOST, out.detail, out.cam)
        if out.result is not None:  # facing them: watch on with a new FACE
            self.face = None
            return esc.halt(out.cam)
        esc.cmd = out.cmd
        return SkillOut(out.cmd, out.cam)


class Back(Step):
    """Straight back (from v_min up the ramp to the game cap) until BACK_OFF_M along the start heading, or a
    wall."""

    def __init__(self, origin: XYTh) -> None:
        super().__init__(EscapePhase.BACK)
        self.origin = origin

    def tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        x0, y0, th0 = self.origin
        moved = -((at[0] - x0) * math.cos(th0) + (at[1] - y0) * math.sin(th0))
        if moved < BACK_OFF_M - 1e-6 and not self.progress.stuck(now_s):
            return esc.out(Command(-GAME_V_CAP_CMS, 0.0), esc.cam_to(at, ESCAPE_PAN_DEG))
        return esc.start_run(now_s, at, inp)


class Turn(Step):
    """A run try's turn on the spot to its spot (within FACE_DONE_DEG); held (the wall rule): the next
    option. The try's first command carries the camera ahead (A, owner §261), once."""

    def __init__(self, spot: XY, cam: tuple[float, float]) -> None:
        super().__init__(EscapePhase.TURN)
        self.spot = spot
        self.cam: tuple[float, float] | None = cam

    def tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        cam, self.cam = self.cam, None
        if self.progress.stuck(now_s):
            return esc.start_run(now_s, at, inp)
        out = esc.spin_to(at, math.atan2(self.spot[1] - at[1], self.spot[0] - at[0]))
        if out is not None:
            return SkillOut(out.cmd, cam)
        route = RouteFollower(
            Planner(esc.lim, spin_from_deg=RUN_SPIN_FROM_DEG, blind_spin=True, unknown_slows=False),
            self.spot,
            stand_s=0.0,
            slow_at_point=False,
            slow_untrusted=False,
            area_m=area_of(inp)[0],
            centre=area_of(inp)[1],  # the camera looks back at the person; behind is always unknown (§263)
        )
        run = Run(route, at, esc.fresh(), self.progress)
        run.cam = cam
        return esc.go(run, now_s, at, inp)


class Run(Step):
    """A run try's drive away on its route: at most RUN_MAX_S forward over all tries, never forward with them
    ahead (B, owner §261), never its route's backing recovery (C1, S4). The try's wall rule goes on from its
    turn."""

    def __init__(self, route: RouteFollower, at: XYTh, t0: float, progress: Progress) -> None:
        super().__init__(EscapePhase.RUN)
        self.route = route
        self.try_from = at
        self.t0 = t0  # when the try's drive began
        self.moved_s = t0  # ... or its last move command (a turn or forward)
        self.fwd = False  # this try sent a forward move
        self.progress = progress  # the try's wall rule goes on from its turn
        self.cam: tuple[float, float] | None = None  # the try's first camera, when its turn was done at once

    def inner(self) -> list[Ticks]:
        return [self.route]

    def tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        cam, self.cam = self.cam, None
        out = self.route.tick(now_s, inp)
        runs = esc.runs
        if out.cmd.v_cms > 0 and not esc.behind(at):  # B (owner §261): never forward with them ahead
            return esc.to_search(at) if runs.ran else esc.start_run(now_s, at, inp)
        self._count(esc, now_s, at, out.cmd)
        stopping = self._stopping(now_s, out)
        if self._over(runs, stopping):  # never its route's recovery: it backs blind (C1, S4)
            return esc.to_search(at)
        if not runs.ran and (stopping or self._dropped(esc)):
            return esc.start_run(now_s, at, inp)  # dropped before it counted: the next option
        esc.cmd = out.cmd
        return SkillOut(out.cmd, cam)

    def _stopping(self, now_s: float, out: SkillOut) -> bool:
        """The route ended or is held (the wall rule), or it recovers or backs (never followed, C1)."""
        ended = out.result is not None or self.progress.stuck(now_s)
        return ended or self.route.phase == Phase.RECOVER or out.cmd.v_cms < 0

    @staticmethod
    def _over(runs: Runs, stopping: bool) -> bool:
        """The run ends: RUN_MAX_S of forward driving used, or a try that counted stops or recovers."""
        return runs.fwd_used_s >= RUN_MAX_S - 1e-9 or (runs.ran and stopping)

    def _count(self, esc: EscapeSkill, now_s: float, at: XYTh, cmd: Command) -> None:
        """The forward time (the bridge counts the same, R34.17), the last move, whether the try counted."""
        runs = esc.runs
        gap = None if runs.run_prev_s is None else now_s - runs.run_prev_s
        step = gap if gap is not None and gap <= RUN_GAP_S + 1e-9 else esc.lim.dt_s  # a longer gap: a turn
        runs.run_prev_s = now_s
        if cmd.v_cms > 0:
            self.fwd = True
            runs.fwd_used_s += step  # the time to this tick drove forward
        if cmd != STOP:
            self.moved_s = esc.fresh()  # moving: the 1 s standing counts from its last move
        if not runs.ran and math.dist(at[:2], self.try_from[:2]) >= RUN_COUNTS_M - 1e-9:
            runs.ran = True

    def _dropped(self, esc: EscapeSkill) -> bool:
        """A try that does not get going (LLD §28.25): in its route skill's stuck recovery, standing
        RUN_START_S since its start or its last move, or no forward move RUN_TURN_MAX_S after it began."""
        if self.route.phase == Phase.RECOVER:
            return True
        if esc.fresh() - self.moved_s >= RUN_START_S - 1e-9:
            return True
        return not self.fwd and esc.fresh() - self.t0 >= RUN_TURN_MAX_S - 1e-9


class Pass(Step):
    """Round them (LLD §33): turn on the spot to the arc's tangent (them abeam), then the orbit; round them,
    the runs are new; held or aborted: the search, then no_way "no way past"."""

    def __init__(self, plan: PassPlan, at: XYTh) -> None:
        super().__init__(EscapePhase.PASS)
        self.plan = plan
        phi = math.atan2(at[1] - plan.centre[1], at[0] - plan.centre[0])
        self.pass_th = phi + plan.side * math.pi / 2  # the first turn: to the arc's tangent
        self.orbit: OrbitSkill | None = None  # ... made when that turn is done

    def inner(self) -> list[Ticks]:
        return [] if self.orbit is None else [self.orbit]

    def tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        cam = esc.cam_to(at, ESCAPE_PAN_DEG)
        if self.progress.stuck(now_s):  # a turn or a forward move the bridge holds: no pass
            return esc.pass_aborted(at)
        if self.orbit is None:
            spin = esc.spin_to(at, self.pass_th)
            if spin is not None:
                return SkillOut(spin.cmd, cam)
            turned_us = None if inp.snap is None else inp.snap.t_us  # pictures after this see them (I4)
            self.orbit = OrbitSkill(esc.lim, self.plan, esc.pan, turned_us)
        out = self.orbit.tick(now_s, inp)
        if out.cam is not None:
            esc.pan = out.cam[0]
        if out.result == Result.DONE:  # round them: the runs are new from here
            esc.runs.tried.clear()
            esc.runs.tries = 0
            return esc.start_run(now_s, at, inp)
        if out.result is not None:
            return esc.pass_aborted(at)
        esc.cmd = out.cmd
        return SkillOut(out.cmd, out.cam)


class Search(Step):
    """Turn to the last spot's heading, then FACE; a held turn (no progress) ends lost. Done facing them, or
    no_way when no run counted."""

    def __init__(self, th: float | None) -> None:
        super().__init__(EscapePhase.SEARCH)
        self.th = th
        self.face: FaceSkill | None = None

    def inner(self) -> list[Ticks]:
        return [] if self.face is None else [self.face]

    def tick(self, esc: EscapeSkill, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        if self.progress.stuck(now_s):
            return esc.end(Result.LOST, "could not turn to look")
        if self.th is not None:
            out = esc.spin_to(at, self.th)
            if out is not None:
                return out
            self.th = None
        if self.face is None:  # final review I1: FACE from nobody in view - only a newer sighting counts, so
            self.face = FaceSkill(
                esc.lim
            )  # it looks round (the side the estimate now places them first, §248)
            self.face.sight.t_us = esc.sight.t_us
        out = self.face.tick(now_s, inp)
        esc.cmd = out.cmd
        if out.result == Result.DONE and not esc.runs.ran:
            why = "no way past" if esc.runs.pass_failed else "no way to run"
            return esc.end(Result.NO_WAY, why, out.cam)
        if out.result is not None:
            return esc.end(out.result, out.detail, out.cam)
        return SkillOut(out.cmd, out.cam)


class EscapeSkill(GameSkill):
    """ESCAPE "baby cm (owner, design-notes §254; LLD §28.24, §39): the person in view with a fresh picture,
    else no_way (after up to START_WAIT_S for a sighting, §267). Back off at once, straight back up to
    BACK_OFF_M over any floor (a wall: no progress); then run `run_m` to the first open direction away from
    them (RUN_TURNS_DEG: straight away, then ±80 deg sideways, ±40 deg, left first), one smooth turn, the
    camera ahead, at most RUN_MAX_S of driving forward (never its route's backing recovery, C1); then turn to
    where they were and FACE them: done facing them (no_way when there was no run), lost when not found or the
    turn is held. Each tick goes to the phase it is in (`phase`, a Step); what lasts across them is `runs`."""

    def __init__(self, lim: Limits, run_m: float) -> None:
        super().__init__(lim)
        self.run_m = run_m
        self.runs = Runs()
        self.phase: Step = Start()

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if (stale := self._clock(now_s, inp)) is not None:
            return stale
        at = inp.at
        if at is None:
            return self.halt()
        if self.phase.name != EscapePhase.START:
            self.phase.progress.note(now_s, at, self.cmd != STOP)
        return self.phase.tick(self, now_s, at, inp)

    def _inner(self) -> list[Ticks]:
        return self.phase.inner()

    def go(self, step: Step, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        """Into `step` and its first tick now (a same-tick hand-over, as before)."""
        self._enter(step)
        return step.tick(self, now_s, at, inp)

    def _enter(self, step: Step) -> None:
        self.phase, self.state = step, step.name

    @staticmethod
    def near(inp: SkillInput) -> bool:
        """A fresh sighting within ESCAPE_FROM_M of the front and in the camera's view ahead (the back-off is
        straight back: a person found aside by the sweep is faced first - S4, final review I1)."""
        p, snap = inp.person, inp.snap
        return (
            p is not None
            and p.seen
            and p.d_m is not None
            and p.d_m <= ESCAPE_FROM_M + 1e-9
            and abs(p.bearing_deg) <= VIEW_DEG
            and snap is not None
            and snap.t_us - p.t_us <= FRESH_US
        )

    def to_back(self, at: XYTh) -> SkillOut:
        self._enter(Back(at))
        return self.out(Command(-GAME_V_CAP_CMS, 0.0), self.cam_to(at, ESCAPE_PAN_DEG))

    def start_run(self, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        """The next run try (LLD §28.25): the first open option not tried; none, or RUN_TRIES made: the pass
        (once), else search."""
        option = None if self.runs.tries >= RUN_TRIES else self._run_spot(at, inp)
        if option is None:
            plan = self._pass_plan(at, inp)
            if plan is not None:
                return self.go(Pass(plan, at), now_s, at, inp)
            return self.to_search(at)
        key, spot = option
        self.runs.tried.add(key)
        self.runs.tries += 1
        self.pan = 0.0  # A (owner §261): ESCAPE turns its back itself, the camera ahead
        return self.go(Turn(spot, (0.0, self.lim.drive_tilt_deg)), now_s, at, inp)

    def _pass_plan(self, at: XYTh, inp: SkillInput) -> PassPlan | None:
        """No run opens (LLD §33.2 step 1): a pass, once, before any run counted, with them seen fresh and at
        least PASS_M away."""
        p, snap = inp.person, inp.snap
        if self.runs.passed or self.runs.ran or inp.costs is None or self.sight.xy is None:
            return None
        if p is None or not p.seen or p.d_m is None or p.d_m < PASS_M - 1e-9:
            return None
        if snap is None or snap.t_us - p.t_us > FRESH_US:
            return None
        self.runs.passed = True
        xy, vel, costs = self.sight.xy, inp.person_vel, inp.costs
        return pass_plan(self.lim, at, xy, vel, costs, lambda q: self._opens(q, inp))

    def _opens(self, pose: XYTh, inp: SkillInput) -> bool:
        """A run away opens from `pose`: one length (the shortest the run would use first, at most 0.50 m) in
        each of RUN_TURNS_DEG - few route plans per exit looked at."""
        if inp.costs is None or self.sight.xy is None:
            return False
        length = min(self.run_m, RUN_SHORTER_M[0])
        away = math.atan2(pose[1] - self.sight.xy[1], pose[0] - self.sight.xy[0])
        cost, routes = inp.costs.base(), RoutePlanner(self.lim)
        for turn in RUN_TURNS_DEG:
            th = away + math.radians(turn)
            spot = (pose[0] + length * math.cos(th), pose[1] + length * math.sin(th))
            way = routes.route(cost, (pose[0], pose[1]), spot)
            if way is not None and self._away_all_the_way(pose, way):
                return True
        return False

    def pass_aborted(self, at: XYTh) -> SkillOut:
        """Stay and face them (S11): the search's FACE, then no_way "no way past"."""
        self.runs.pass_failed = True
        return self.to_search(at)

    def behind(self, at: XYTh) -> bool:
        """The person's place RUN_BEHIND_DEG or more off the heading, from the centre (unknown: no)."""
        if self.sight.xy is None:
            return False
        return abs(wrap_deg(math.degrees(self.sight.heading(at) - at[2]))) >= RUN_BEHIND_DEG - 1e-9

    def _run_spot(self, at: XYTh, inp: SkillInput) -> tuple[tuple[float, float], XY] | None:
        """The first open option not tried: each length (`run_m`, then the shorter RUN_SHORTER_M) in
        RUN_TURNS_DEG's order (owner §259: escaping always goes where it has not looked - no seen-floor
        preference). Open = a route on the cost map never towards the person. Returns ((length, turn),
        spot)."""
        if inp.costs is None or self.sight.xy is None:
            return None
        away = self.sight.heading(at) + math.pi
        cost, routes = inp.costs.base(), RoutePlanner(self.lim)
        for length in [self.run_m, *(m for m in RUN_SHORTER_M if m < self.run_m - 1e-6)]:
            for turn in RUN_TURNS_DEG:
                if (length, turn) in self.runs.tried:
                    continue
                th = away + math.radians(turn)
                spot = (at[0] + length * math.cos(th), at[1] + length * math.sin(th))
                way = routes.route(cost, (at[0], at[1]), spot)
                if way is not None and self._away_all_the_way(at, way):
                    return (length, turn), spot
        return None

    def _away_all_the_way(self, at: XYTh, way: list[XY]) -> bool:
        """Never towards them (S4): no point of the route nearer the person's spot than the tank is now."""
        if self.sight.xy is None:
            raise Broken("self.sight.xy unset")
        now_m = math.dist(at[:2], self.sight.xy)
        return all(math.dist(w, self.sight.xy) >= now_m - RUN_TOWARDS_M for w in way)

    def to_search(self, at: XYTh) -> SkillOut:
        self._enter(Search(None if self.sight.xy is None else self.sight.heading(at)))
        return self.halt(self.cam_to(at, FACE_PAN_DEG))

    def notes(self) -> SkillNotes:
        n = super().notes()
        return replace(n, extra={**n.extra, "ran": self.runs.ran})
