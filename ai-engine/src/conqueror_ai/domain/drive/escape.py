"""ESCAPE (AI engine LLD §28.24, §33; Plan K3 moved it here from game_skills.py, LLD §39)."""

from __future__ import annotations

import math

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


class EscapeSkill(GameSkill):
    """ESCAPE "baby cm (owner, design-notes §254; LLD §28.24): the person in view with a fresh picture, else
    no_way (after up to START_WAIT_S for a sighting, §267). Back off at once, straight back up to BACK_OFF_M
    over any floor (a wall: no progress); then run `run_m` to the first open direction away from them
    (RUN_TURNS_DEG: straight away, then ±80 deg sideways, ±40 deg, left first), one smooth turn, the camera
    ahead, at most RUN_MAX_S of driving forward (never its route's backing recovery, C1); then turn to where
    they were and FACE them: done facing them (no_way when there was no run), lost when not found or the turn
    is held."""

    def __init__(self, lim: Limits, run_m: float) -> None:
        super().__init__(lim)
        self.run_m = run_m
        self._from: XYTh | None = None
        self._run: RouteFollower | None = None
        self._ran = False  # a run try counted (moved RUN_COUNTS_M)
        self._watch: FaceSkill | None = None
        self._spot: XY | None = None  # the try's spot
        self._tried: set[tuple[float, float]] = set()  # run options tried: (length, turn)
        self._tries = 0
        self._try_from: XYTh | None = None
        self._try_t0 = 0.0  # when this try began
        self._try_s = 0.0  # ... or its last move command (a turn or forward)
        self._try_fwd = False  # this try sent a forward move
        self._fwd_used_s = 0.0  # forward driving, summed over the tries (owner §259, bridge R34.17)
        self._run_prev_s: float | None = None  # the run's previous tick
        self._face: FaceSkill | None = None
        self._th: float | None = None
        self._progress = Progress()
        self._start_s: float | None = None  # the first tick: the start waits from here (START_WAIT_S)
        self._passed = False  # the pass round the person was tried (once per ESCAPE, LLD §33)
        self._pass_failed = False  # ... and aborted: the search ends "no way past"
        self._plan: PassPlan | None = None
        self._pass_th: float | None = None  # the pass's first turn: to the arc's tangent
        self._orbit: OrbitSkill | None = None

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if (stale := self._clock(now_s, inp)) is not None:
            return stale
        at = inp.at
        if at is None:
            return self._halt()
        if self.state != EscapePhase.START:
            self._progress.note(now_s, at, self.cmd != STOP)
        if self.state == EscapePhase.START:
            return self._start(now_s, at, inp)
        if self.state == EscapePhase.WATCH:
            return self._watching(now_s, at, inp)
        if self.state == EscapePhase.BACK:
            return self._back(now_s, at, inp)
        if self.state == EscapePhase.TURN:
            return self._turning(now_s, at, inp)
        if self.state == EscapePhase.RUN:
            return self._running(now_s, at, inp)
        if self.state == EscapePhase.PASS:
            return self._passing(now_s, at, inp)
        return self._search(now_s, at, inp)

    def _inner(self) -> list[Ticks]:
        inner: list[Ticks | None] = [self._watch, self._run, self._face, self._orbit]
        return [s for s in inner if s is not None]

    def _start(self, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        """Decides only on a fresh sighting in view (it must know where they are); without one it stands still
        up to START_WAIT_S first - one missed picture is not "gone" (design-notes §267)."""
        p, snap = inp.person, inp.snap
        if self._start_s is None:
            self._start_s = self._fresh()
        waited = self._fresh() - self._start_s >= START_WAIT_S - 1e-9
        if p is None or not p.seen or p.d_m is None or abs(p.bearing_deg) > VIEW_DEG:
            if not waited:
                return self._halt()
            return self._end(Result.NO_WAY, "the person is not in view")
        if snap is None or snap.t_us - p.t_us > FRESH_US:
            if not waited:
                return self._halt()
            return self._end(Result.NO_WAY, "no fresh picture of the person")
        if self._near(inp):
            return self._to_back(at)
        self.state = EscapePhase.WATCH
        return self._watching(now_s, at, inp)

    @staticmethod
    def _near(inp: SkillInput) -> bool:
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

    def _to_back(self, at: XYTh) -> SkillOut:
        self._from, self.state, self._progress = at, EscapePhase.BACK, Progress()
        return self._out(Command(-GAME_V_CAP_CMS, 0.0), self._cam_to(at, ESCAPE_PAN_DEG))

    def _watching(self, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        """Farther than ESCAPE_FROM_M: FACE them (again each time FACE is done) until they come near."""
        if self._near(inp):
            return self._to_back(at)
        if self._progress.stuck(now_s):  # a turn the bridge holds (R34.14): not for ever
            return self._end(Result.LOST, "could not turn to look")
        if self._watch is None:
            self._watch = FaceSkill(self.lim, self._pan)  # the camera is where it is
        out = self._watch.tick(now_s, inp)
        if out.cam is not None:
            self._pan = out.cam[0]
        if out.result == Result.LOST:
            return self._end(Result.LOST, out.detail, out.cam)
        if out.result is not None:  # facing them: watch on with a new FACE
            self._watch = None
            return self._halt(out.cam)
        self.cmd = out.cmd
        return SkillOut(out.cmd, out.cam)

    def _back(self, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        """Straight back (from v_min up the ramp to the game cap) until BACK_OFF_M along the start heading, or
        a wall."""
        if self._from is None:
            raise Broken("self._from unset")
        x0, y0, th0 = self._from
        moved = -((at[0] - x0) * math.cos(th0) + (at[1] - y0) * math.sin(th0))
        if moved < BACK_OFF_M - 1e-6 and not self._progress.stuck(now_s):
            return self._out(Command(-GAME_V_CAP_CMS, 0.0), self._cam_to(at, ESCAPE_PAN_DEG))
        return self._start_run(now_s, at, inp)

    def _start_run(self, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        """The next run try (LLD §28.25): the first open option not tried; none, or RUN_TRIES made: search."""
        self._progress = Progress()
        option = None if self._tries >= RUN_TRIES else self._run_spot(at, inp)
        if option is None:
            plan = self._pass_plan(at, inp)
            if plan is not None:
                return self._to_pass(now_s, at, inp, plan)
            return self._to_search(at)
        key, spot = option
        self._tried.add(key)
        self._tries += 1
        self._spot, self._run = spot, None
        self.state, self._pan = (
            EscapePhase.TURN,
            0.0,
        )  # A (owner §261): ESCAPE turns its back itself, the camera ahead
        return self._turning(now_s, at, inp, cam=(0.0, self.lim.drive_tilt_deg))

    def _pass_plan(self, at: XYTh, inp: SkillInput) -> PassPlan | None:
        """No run opens (LLD §33.2 step 1): a pass, once, before any run counted, with them seen fresh and at
        least PASS_M away."""
        p, snap = inp.person, inp.snap
        if self._passed or self._ran or inp.costs is None or self.sight.xy is None:
            return None
        if p is None or not p.seen or p.d_m is None or p.d_m < PASS_M - 1e-9:
            return None
        if snap is None or snap.t_us - p.t_us > FRESH_US:
            return None
        self._passed = True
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

    def _to_pass(self, now_s: float, at: XYTh, inp: SkillInput, plan: PassPlan) -> SkillOut:
        """Turn on the spot to the arc's tangent (them abeam), then the orbit."""
        self._plan, self.state, self._progress = plan, EscapePhase.PASS, Progress()
        phi = math.atan2(at[1] - plan.centre[1], at[0] - plan.centre[0])
        self._pass_th = phi + plan.side * math.pi / 2
        return self._passing(now_s, at, inp)

    def _passing(self, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        if self._plan is None:
            raise Broken("self._plan unset")
        cam = self._cam_to(at, ESCAPE_PAN_DEG)
        if self._progress.stuck(now_s):  # a turn or a forward move the bridge holds: no pass
            return self._pass_aborted(at)
        if self._pass_th is not None:
            out = self._spin_to(at, self._pass_th)
            if out is not None:
                return SkillOut(out.cmd, cam)
            self._pass_th = None
            turned_us = None if inp.snap is None else inp.snap.t_us  # pictures after this see them (I4)
            self._orbit = OrbitSkill(self.lim, self._plan, self._pan, turned_us)
        if self._orbit is None:
            raise Broken("self._orbit unset")
        out = self._orbit.tick(now_s, inp)
        if out.cam is not None:
            self._pan = out.cam[0]
        if out.result == Result.DONE:  # round them: the runs are new from here
            self._tried.clear()
            self._tries = 0
            return self._start_run(now_s, at, inp)
        if out.result is not None:
            return self._pass_aborted(at)
        self.cmd = out.cmd
        return SkillOut(out.cmd, out.cam)

    def _pass_aborted(self, at: XYTh) -> SkillOut:
        """Stay and face them (S11): the search's FACE, then no_way "no way past"."""
        self._pass_failed = True
        return self._to_search(at)

    def _turning(
        self, now_s: float, at: XYTh, inp: SkillInput, cam: tuple[float, float] | None = None
    ) -> SkillOut:
        """On the spot to the try's spot (within FACE_DONE_DEG); held (the wall rule): the next option."""
        if self._spot is None:
            raise Broken("self._spot unset")
        if self._progress.stuck(now_s):
            return self._start_run(now_s, at, inp)
        out = self._spin_to(at, math.atan2(self._spot[1] - at[1], self._spot[0] - at[0]))
        if out is not None:
            return SkillOut(out.cmd, cam)
        self._try_from, self._try_t0, self._try_s, self._try_fwd = at, self._fresh(), self._fresh(), False
        self._run = RouteFollower(
            Planner(self.lim, spin_from_deg=RUN_SPIN_FROM_DEG, blind_spin=True, unknown_slows=False),
            self._spot,
            stand_s=0.0,
            slow_at_point=False,
            slow_untrusted=False,
            area_m=area_of(inp)[0],
            centre=area_of(inp)[1],  # the camera looks back at the person; behind is always unknown (§263)
        )
        self.state = EscapePhase.RUN
        return self._running(now_s, at, inp, cam)

    def _behind(self, at: XYTh) -> bool:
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
                if (length, turn) in self._tried:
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

    def _running(
        self, now_s: float, at: XYTh, inp: SkillInput, cam: tuple[float, float] | None = None
    ) -> SkillOut:
        if self._run is None or self._try_from is None:
            raise Broken("self._run, self._try_from unset")
        out = self._run.tick(now_s, inp)
        if out.cmd.v_cms > 0 and not self._behind(at):  # B (owner §261): never forward with them ahead
            return self._to_search(at) if self._ran else self._start_run(now_s, at, inp)
        gap = None if self._run_prev_s is None else now_s - self._run_prev_s
        step = gap if gap is not None and gap <= RUN_GAP_S + 1e-9 else self.lim.dt_s  # a longer gap: a turn
        self._run_prev_s = now_s
        if out.cmd.v_cms > 0:
            self._try_fwd = True
            self._fwd_used_s += (
                step  # the time to this tick drove forward (the bridge counts the same, R34.17)
            )
        if out.cmd != STOP:
            self._try_s = self._fresh()  # moving: the 1 s standing counts from its last move
        if not self._ran and math.dist(at[:2], self._try_from[:2]) >= RUN_COUNTS_M - 1e-9:
            self._ran = True
        late = self._fwd_used_s >= RUN_MAX_S - 1e-9
        ended = out.result is not None or self._progress.stuck(now_s)
        recovering = self._run.phase == Phase.RECOVER or out.cmd.v_cms < 0
        if late or (
            self._ran and (ended or recovering)
        ):  # never its route's recovery: it backs blind (C1, S4)
            return self._to_search(at)
        if not self._ran and (ended or recovering or self._dropped()):
            return self._start_run(now_s, at, inp)  # dropped before it counted: the next option
        self.cmd = out.cmd
        return SkillOut(out.cmd, cam)

    def _dropped(self) -> bool:
        """A try that does not get going (LLD §28.25): in its route skill's stuck recovery, standing
        RUN_START_S since its start or its last move, or no forward move RUN_TURN_MAX_S after it began."""
        if self._run is not None and self._run.phase == Phase.RECOVER:
            return True
        if self._fresh() - self._try_s >= RUN_START_S - 1e-9:
            return True
        return not self._try_fwd and self._fresh() - self._try_t0 >= RUN_TURN_MAX_S - 1e-9

    def _to_search(self, at: XYTh) -> SkillOut:
        self.state, self._progress = EscapePhase.SEARCH, Progress()
        self._th = None if self.sight.xy is None else self.sight.heading(at)
        return self._halt(self._cam_to(at, FACE_PAN_DEG))

    def _search(self, now_s: float, at: XYTh, inp: SkillInput) -> SkillOut:
        """Turn to the last spot's heading, then FACE; a held turn (no progress) ends lost."""
        if self._progress.stuck(now_s):
            return self._end(Result.LOST, "could not turn to look")
        if self._th is not None:
            out = self._spin_to(at, self._th)
            if out is not None:
                return out
            self._th = None
        if (
            self._face is None
        ):  # final review I1: FACE from nobody in view - only a newer sighting counts, so it
            self._face = FaceSkill(
                self.lim
            )  # looks round (the side the estimate now places them first, §248)
            self._face.sight.t_us = self.sight.t_us
        out = self._face.tick(now_s, inp)
        self.cmd = out.cmd
        if out.result == Result.DONE and not self._ran:
            return self._end(Result.NO_WAY, "no way past" if self._pass_failed else "no way to run", out.cam)
        if out.result is not None:
            return self._end(out.result, out.detail, out.cam)
        return SkillOut(out.cmd, out.cam)

    def debug(self) -> dict[str, object]:
        return {**super().debug(), "ran": self._ran}
