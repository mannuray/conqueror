"""The game skills (AI engine LLD §28.3, Spec 10): FACE, ESCAPE and FOLLOW behind the Z7 Skill interface.

The person is kept as a floor point made from each new estimate (PersonEst: from the front edge, pessimistic),
so a turn knows where they are while the camera's pictures are skipped (the gate drops pictures taken spinning
faster than GATE_DPS). Unseen time counts only while the tank is not spinning: a spin is not "lost". The
bridge's keep-out, game cap and caught sit under every command (bridge LLD R34)."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

from conqueror_ai.domain.broken import Broken
from conqueror_ai.domain.drive.clock import Seeing, SkillClock
from conqueror_ai.domain.drive.costmap import CostMap
from conqueror_ai.domain.drive.costmaps import CostMaps
from conqueror_ai.domain.drive.curves import STOP, Command, XYTh, roll_out
from conqueror_ai.domain.drive.footprint import Footprint
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.phases import EscapePhase, FaceState, FollowState, OrbitState
from conqueror_ai.domain.drive.planner import Planner
from conqueror_ai.domain.drive.route import XY, RoutePlanner
from conqueror_ai.domain.drive.route_follower import Phase, RouteFollower
from conqueror_ai.domain.drive.skill import Result, SkillInput, SkillOut
from conqueror_ai.domain.objects import GATE_DPS
from conqueror_ai.domain.person import CONFIRM_PICS, PersonEst
from conqueror_ai.generated import bridge_limits as lim

FACE_PAN_DEG = 35.0  # the camera's comfortable pan; beyond it FACE turns the tank (LLD §28.3)
FACE_DONE_DEG = 10.0  # turned this near the person's direction: facing them
FACE_LOOKS = 3  # FACE turns at most this many times on side-edge sightings, then ends done (LLD §28.12)
FACE_LOOK_FROM_DEG = 30.0  # nobody in view, last seen beyond this: the camera looks that way first (§28.13)
FACE_LOOK_PAN_DEG = 60.0  # ... this far at most (the camera then covers ~100 deg to that side)
SWEEP_STILL_S = (
    0.4  # nobody in view: the camera looks three ways, each this long once it is there (§248, §293)
)
CAM_PAN_DPS = 120.0  # the camera servo turns about this fast (floor 2026-12-16): a look can't start sooner
# ... not found: the tank turns to look only when last seen this far (bridge R34.14) - or seen in fewer than
# CONFIRM_PICS pictures (a lone close sighting, design-notes §273, bridge R34.19)
BLIND_TURN_M = lim.GAME_BLIND_TURN_CM / 100
FACE_STEP_LOOK_S = 1.0  # ... in TURN_STEP_DEG steps, looking this long after each, a full circle at most
TURN_FROM_M = lim.GAME_TURN_CM / 100  # a turn on the spot only with the person this far or farther (R34.14)
LOST_S = 1.0  # not seen this long (while not spinning): lost
START_WAIT_S = LOST_S  # ESCAPE waits this long for a fresh sighting before no_way (§267: one missed picture)
VIEW_DEG = 41.0  # half the camera's view: ESCAPE knows where the person is only inside it
FACE_MIN_S = 0.5  # FACE is done no sooner: a program looping on it runs ~2 a second (design-notes §251)
FOLLOW_MIN_M = 0.30  # FOLLOW never nearer than this, whatever the setting (S4, §248)
FOLLOW_SPIN_FROM_DEG = (
    90.0  # FOLLOW curves up to this far off; behind it, a turn on the spot (design-notes §250)
)
FOLLOW_PAN_DEG = 60.0  # FOLLOW keeps the camera on the person up to this pan
PERSON_PAN_STEP_DEG = 3.0  # the camera on the person is sent again only when it should move more than this
TURN_STEP_DEG = 30.0  # FACE's blind steps this big (design-notes §241, §248)
ESCAPE_PAN_DEG = 90.0  # driving sideways away the person drifts behind the side: the servo's whole pan
BACK_OFF_M = 0.30  # ESCAPE backs off this far at once, over any floor (owner, design-notes §254)
WALL_S = 0.5  # ... a move commanded this long with no progress: a wall (or the bridge holding the tracks)
WALL_M = 0.02  # ... progress: moved this far
WALL_DEG = 5.0  # ... or turned this far
WALL_START_S = (
    1.0  # ... never moved at all since the command began: a wall after this (a slow start, review M1)
)
RUN_TURNS_DEG = (0.0, 80.0, -80.0, 40.0, -40.0)  # straight away, sideways (left first), diagonals (§261)
RUN_BEHIND_DEG = 90.0  # a run drives forward only with the person this far off the heading (B, owner §261)
RUN_SPIN_FROM_DEG = 60.0  # the run turns on the spot beyond this, then curves - never a curve's start towards
# the person (the keep-out's ahead is ±60, S4; final review M2)
RUN_TOWARDS_M = 0.05  # a run's route never passes nearer the person than the tank is now, less this (S4)
RUN_MAX_S = 2.8  # the run drives forward at most this long, summed over tries (in the bridge's 3 s, R34.17)
ESCAPE_FROM_M = (
    0.80  # ESCAPE watches the person until they are this near the front (owner, design-notes §257)
)
RUN_SHORTER_M = (0.50, 0.30)  # no run of `cm`: these, when shorter (owner §257)
RUN_GAP_S = lim.RATE_DEADMAN_MS / 1000  # a tick this soon after the last counts as forward time (kRunGapMs)
RUN_COUNTS_M = 0.10  # a run try counts once the tank is this far from where it began (LLD §28.25)
RUN_START_S = 1.0  # ... before that, no forward move this long after its start or its last turn: dropped
RUN_TURN_MAX_S = 3.5  # ... or never a forward move this long after it began (a 180 deg spin ~2.8 s)
RUN_TRIES = 3  # run tries per ESCAPE at most (my call, §257)
REPLAN_M = 0.15  # FOLLOW's goal moved this far: a new route
GAME_V_CAP_CMS = 30.0  # a game drives at most this fast (owner, design-notes §263; LLD §28.26)
GAME_RAMP_CMS2 = 25.0  # a game's speed ramp, cm/s per s (owner, §263)
FOLLOW_SLOW_FROM_M = 0.30  # FOLLOW slows down only this far before its spot (owner, §263)
# ESCAPE's pass round the person (AI engine LLD §33, owner 2026-12-23)
PASS_M = 0.50  # never nearer than this, from the body's nearest edge to the person's pessimistic spot (owner)
PASS_TOO_FAST = 0.20  # m/s: a person this quick cannot be passed - stay and face (owner)
REACT_S = 1.0  # the radius allows this long of the person's crawling
PASS_R_MAX = 1.5  # a wider circle is not a pass round them (a back-off from 80 cm leaves ~1.25 m, §33.8)
PASS_STEP_DEG = 15.0  # exits looked for this often along the arc
PASS_MAX_DEG = 180.0  # ... up to half round
PASS_ARC_STEP_M = 0.05  # the arc checked on the map this often
LOOK_S = 1.0  # the check each tick looks this far ahead (the tank on its arc, the person at their velocity)
PASS_CLOSE_SPARE_M = 0.05  # ... and aborts when the gap would go under PASS_M less this
PASS_NEAR_SPARE_M = 0.10  # the estimate's own distance under PASS_M less this: abort now
PASS_AHEAD_DEG = 60.0  # the person this near ahead: abort (the bridge's keep-out ahead, R34)
PASS_MAX_S = 30.0  # a pass longer than this ends aborted (180 deg at 1.5 m is ~4.7 m, §33.8)
PASS_ARC_SPARE = (
    0.8  # the pass's speed lets the tank drive an arc this much tighter than the plan's (C1, §33.8)
)
PASS_W_MAX = 40.0  # deg/s: the pass turns no faster (under GATE_DPS: the pictures keep coming)
VEL_FLOOR = 0.10  # m/s: a fitted speed under this is a still person's jitter (I2, §33.8)
PASS_CONFIRM = 3  # ticks in a row before "closing in" / "too near" aborts the pass (I2)
PASS_K_R = 60.0  # deg/s of turn per metre of radius error
PASS_K_B = 1.0  # deg/s of turn per degree of bearing error (the person abeam)


@dataclass(frozen=True)
class PassPlan:
    """An arc round the person's spot `centre` at radius `r`: side +1 counter-clockwise (the person on the
    tank's left), -1 clockwise; `arc_deg` of it to `exit`, a pose facing straight away from the centre."""

    centre: XY
    r: float
    side: int
    arc_deg: float
    exit: XYTh


def pass_plan(
    lim: Limits,
    at: XYTh,
    centre: XY,
    vel: XY | None,
    costs: CostMaps,
    run_open: Callable[[XYTh], bool],
) -> PassPlan | None:
    """The pass (LLD §33.2 steps 2-4): None when the person is too quick, the circle too wide, or no exit -
    a point every PASS_STEP_DEG along the arc, the arc to it clear for the body on the map and in the play
    area, where `run_open` says a run away opens. The shorter arc wins, counter-clockwise on a tie."""
    speed = 0.0 if vel is None else math.hypot(*vel)
    if speed >= PASS_TOO_FAST - 1e-9:
        return None
    r = max(math.dist(at[:2], centre), PASS_M + lim.body_half_w_m + speed * REACT_S)
    if r > PASS_R_MAX + 1e-9 or pass_speed(lim, r) is None:
        return None
    cost, foot = costs.base(), Footprint(lim)
    phi0 = math.atan2(at[1] - centre[1], at[0] - centre[0])
    best: PassPlan | None = None
    best_k = 0  # the first open step of the best side: the tie-break is on it, not on the margin step
    for side in (1, -1):
        prev: XYTh = _arc_pose(centre, r, phi0, side)
        for k in range(1, round(PASS_MAX_DEG / PASS_STEP_DEG) + 1):
            if best is not None and k >= best_k:
                break  # no nearer exit this way
            a0, a1 = (
                phi0 + side * math.radians((k - 1) * PASS_STEP_DEG),
                phi0 + side * math.radians(k * PASS_STEP_DEG),
            )
            n = max(1, math.ceil(r * abs(a1 - a0) / PASS_ARC_STEP_M))
            poses = [_arc_pose(centre, r, a0 + (a1 - a0) * j / n, side) for j in range(1, n + 1)]
            if not foot.allowed(cost, prev, poses) or not _inside(cost, foot, poses):
                break  # this way is blocked from here on
            prev = poses[-1]
            out = (prev[0], prev[1], a1)  # facing straight away from the person
            if run_open(out):
                best, best_k = _with_margin(lim, centre, r, side, k, prev, out, cost, foot, run_open), k
                break
    return best


def _with_margin(
    lim: Limits,
    centre: XY,
    r: float,
    side: int,
    k: int,
    prev: XYTh,
    out: XYTh,
    cost: CostMap,
    foot: Footprint,
    run_open: Callable[[XYTh], bool],
) -> PassPlan:
    """The first exit where a run opens, one PASS_STEP_DEG further when that step is clear and a run opens
    there too - the first is often at the very end of what blocks the run, and a run from there is marginal
    (§33.8)."""
    if (k + 1) * PASS_STEP_DEG <= PASS_MAX_DEG + 1e-9:
        phi0 = math.atan2(prev[1] - centre[1], prev[0] - centre[0])
        a1 = phi0 + side * math.radians(PASS_STEP_DEG)
        n = max(1, math.ceil(r * math.radians(PASS_STEP_DEG) / PASS_ARC_STEP_M))
        poses = [_arc_pose(centre, r, phi0 + (a1 - phi0) * j / n, side) for j in range(1, n + 1)]
        nxt = (poses[-1][0], poses[-1][1], a1)
        if foot.allowed(cost, prev, poses) and _inside(cost, foot, poses) and run_open(nxt):
            return PassPlan(centre, r, side, (k + 1) * PASS_STEP_DEG, nxt)
    return PassPlan(centre, r, side, k * PASS_STEP_DEG, out)


def pass_speed(lim: Limits, r: float) -> float | None:
    """The slowest speed (cm/s) whose tightest arc (the inner track at its lowest speed, `Limits.r_min_m`)
    is at most PASS_ARC_SPARE x r; None when not even the game's cap can curve that tight (LLD §33.8 C1)."""
    tight = PASS_ARC_SPARE * r
    half = lim.track_m / 2
    if tight <= half or tight < lim.r_floor_m:
        return None
    v = max(lim.v_min_cms, lim.inner_min_cms * tight / (tight - half) + 0.1)
    return None if v > GAME_V_CAP_CMS + 1e-9 else v


def _arc_pose(centre: XY, r: float, phi: float, side: int) -> XYTh:
    """On the circle at angle phi, heading along it (counter-clockwise for side +1)."""
    return (centre[0] + r * math.cos(phi), centre[1] + r * math.sin(phi), phi + side * math.pi / 2)


def _inside(cost: CostMap, foot: Footprint, poses: list[XYTh]) -> bool:
    """No point of the body's outline in a lethal cell (an obstacle, or outside the play area)."""
    pts = foot.world_all(poses).reshape(-1, 2)
    return bool((cost.outline_cost(pts, unknown_counts=False) < 1.0).all())


FRESH_US = 300_000  # ESCAPE starts only on an estimate this recent (the bridge's deadman; final review M1)


def _wrap(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def game_limits(lim: Limits) -> Limits:
    """A game's quicker limits (LLD §28.26): the cap, cruise and backing at GAME_V_CAP_CMS and the ramp at
    GAME_RAMP_CMS2 - but a drive.yaml that made one more careful than the default keeps it."""
    base = Limits()

    def game(now: float, default: float, game_v: float) -> float:
        return now if now < default else game_v

    cap = game(lim.v_cap_cms, base.v_cap_cms, GAME_V_CAP_CMS)
    return replace(
        lim,
        v_cap_cms=cap,
        v_cruise_cms=min(cap, game(lim.v_cruise_cms, base.v_cruise_cms, GAME_V_CAP_CMS)),
        dv_cms_per_s=game(lim.dv_cms_per_s, base.dv_cms_per_s, GAME_RAMP_CMS2),
        back_cms=min(cap, game(lim.back_cms, base.back_cms, cap)),  # the file's lower backing wins (m3)
    )


class Sight:
    """The person as a floor point from each new estimate, and how long unseen while the tank could see."""

    def __init__(self, lim: Limits) -> None:
        self.lim = lim
        self.xy: XY | None = None
        self.t_us: int | None = None
        self.edge = 0  # the newest sighting at the picture's side edge (+1 left, -1 right)
        self.unseen_s = 0.0

    def update(self, inp: SkillInput, dt: float, spinning: bool) -> None:
        p, at = inp.person, inp.at
        if p is not None and p.seen and p.d_m is not None and at is not None and p.t_us != self.t_us:
            self.t_us, self.unseen_s, self.edge = p.t_us, 0.0, p.edge
            fx, fy = self.front(at)
            a = at[2] + math.radians(p.bearing_deg)
            self.xy = (fx + p.d_m * math.cos(a), fy + p.d_m * math.sin(a))
        elif not spinning:
            self.unseen_s += dt

    @property
    def lost(self) -> bool:
        return self.unseen_s >= LOST_S - 1e-9

    def front(self, at: XYTh) -> XY:
        return at[0] + self.lim.body_front_m * math.cos(at[2]), at[1] + self.lim.body_front_m * math.sin(
            at[2]
        )

    def bearing(self, at: XYTh) -> float:
        """From the front edge's middle, + left (deg); 0 with no point."""
        if self.xy is None:
            return 0.0
        fx, fy = self.front(at)
        return _wrap(math.degrees(math.atan2(self.xy[1] - fy, self.xy[0] - fx) - at[2]))

    def dist(self, at: XYTh) -> float:
        return math.inf if self.xy is None else math.dist(self.front(at), self.xy)

    def heading(self, at: XYTh) -> float:
        """The heading (rad) from the tank's centre to the person."""
        if self.xy is None:
            raise Broken("self.xy unset")
        return math.atan2(self.xy[1] - at[1], self.xy[0] - at[0])


def area_of(inp: SkillInput) -> tuple[float | None, XY | None]:
    """The run's play area (radius, centre) for a route a game skill drives (review 2026-12-14 B3, §28.3)."""
    a = None if inp.costs is None else inp.costs.area
    return (None, None) if a is None else (a[2], (a[0], a[1]))


class _Ticks(Protocol):
    def tick(self, now_s: float, inp: SkillInput) -> SkillOut: ...


class _Base:
    """The ramp, the clock, the endings and a spin to a heading, shared by the three skills."""

    def __init__(self, lim: Limits) -> None:
        self.lim = game_limits(lim)
        self.sight = Sight(self.lim)
        self.cmd = STOP
        self.state: str = "start"  # each skill's own StrEnum (phases.py); the same strings
        self.clock = SkillClock(self.lim)  # the ramp by the real time between ticks (review 2026-12-14 B2)
        self._pan: float | None = None

    def _clock(self, now_s: float, inp: SkillInput) -> SkillOut | None:
        """The tick's clock and the stale rule (LLD §30.1, review 2026-12-25 P1.3): None - go on; else the
        tick's out (a stale map: stop at once, STALE_GIVE_UP_S of it ends stale). Stale ticks are not unseen
        time: the person is unseen only while the tank could see. The skills inside get the stale ticks too
        (their output dropped): they stop and keep time, so they start again from standing, never lost for
        the stall."""
        self.clock.tick(now_s)  # ticks come per picture: ramp by the real time, a stall as MAX_TICK_S ...
        seeing = self.clock.seeing(now_s, inp.map_ok)
        if seeing == Seeing.GIVE_UP:
            return self._end(Result.STALE)  # the runner says why (the perception state)
        if seeing == Seeing.STOP:
            for inner in self._inner():
                inner.tick(now_s, inp)
            return self._halt()
        self.sight.update(inp, self.clock.gap_s, abs(self.cmd.w_dps) > GATE_DPS)  # ... unseen time all of it
        return None

    def _fresh(self) -> float:
        """The skill's timer clock: the time it could see (a stale gap is not waiting, not standing and not
        watching - LLD §36). now_s stays for the inner skills (their own clocks) and the camera's travel."""
        return self.clock.fresh_s

    def _inner(self) -> list[_Ticks]:
        """The skills this one drives through now (none here)."""
        return []

    def _out(self, want: Command, cam: tuple[float, float] | None = None) -> SkillOut:
        self.cmd = self.clock.ramp(self.cmd, want)
        return SkillOut(self.cmd, cam)

    def _halt(self, cam: tuple[float, float] | None = None) -> SkillOut:
        self.cmd = STOP
        return SkillOut(STOP, cam)

    def _end(self, result: Result, detail: str = "", cam: tuple[float, float] | None = None) -> SkillOut:
        self.state = "done" if result == Result.DONE else "failed"
        self.cmd = STOP
        return SkillOut(STOP, cam, result, detail)

    def _cam_to(
        self, at: XYTh, limit_deg: float, step_deg: float = PERSON_PAN_STEP_DEG
    ) -> tuple[float, float] | None:
        """The camera on the person (pan + = right), sent when it should move more than `step_deg`."""
        pan = max(-limit_deg, min(limit_deg, -self.sight.bearing(at)))
        if self._pan is not None and abs(pan - self._pan) <= step_deg:
            return None
        self._pan = pan
        return (pan, self.lim.drive_tilt_deg)

    def _spin_to(self, at: XYTh, th: float) -> SkillOut | None:
        """A turn on the spot toward heading `th`; None when within FACE_DONE_DEG (the tank stops)."""
        err = _wrap(math.degrees(th - at[2]))
        if abs(err) <= FACE_DONE_DEG:
            self.cmd = STOP
            return None
        return self._out(Command(0.0, math.copysign(self.lim.spin_dps, err)))

    def debug(self) -> dict[str, object]:
        return {"state": self.state, "person": self.sight.xy, "unseen_s": round(self.sight.unseen_s, 2)}

    def cancel(self) -> SkillOut:
        return self._end(Result.CANCELLED)


class FaceSkill(_Base):
    """FACE "baby: the camera pans to the person within ±35°; beyond, or seen at the picture's side edge (at
    least that far round, LLD §28.12), the tank turns on the spot (from 35 cm only) until within 10° and looks
    again on a newer sighting - at most FACE_LOOKS turns. done facing them, lost when not seen for 1 s. Nobody
    in view: the camera sweeps, then the tank turns in steps when last seen far enough (design-notes §248)."""

    def __init__(self, lim: Limits, pan_deg: float | None = None) -> None:
        """pan_deg: where the camera is now (None: not known - the first look sends it)."""
        super().__init__(lim)
        self._pan = pan_deg
        self._th: float | None = None
        self._looks = 0
        self._turned_at: int | None = None  # the sighting a turn ended on: decide again on a newer one
        self._look_s = 0.0  # when the camera's current look (or the last step's look) began
        self._sweep: list[float] | None = None  # the camera's pans, the side last seen first
        self._sweep_i = 0
        self._there_s = 0.0  # the sweep's camera can be at its look from this time (its travel, §293)
        self._still_s: float | None = None  # ... and has been still there since
        self._side = 1.0  # the steps' direction (+ left)
        self._step_th: float | None = None
        self._steps = 0
        self._t0: float | None = None

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if (stale := self._clock(now_s, inp)) is not None:
            return stale
        if self._t0 is None:
            self._t0 = self._fresh()
        at = inp.at
        if at is None or self.sight.xy is None:
            return self._unseen(now_s, inp)
        if self._th is not None:  # turning: by the odometry, toward where they were
            out = self._spin_to(at, self._th)
            if out is not None:
                return out
            self._th, self._turned_at, self.state = None, self.sight.t_us, FaceState.LOOK
        if self.sight.lost:
            return self._end(Result.LOST, "the person is not in view")
        if self._turned_at is not None and self.sight.t_us == self._turned_at:
            # a sighting from before the turn ended: the camera where they should be, wait for a new one
            return self._halt(self._cam_to(at, FACE_PAN_DEG))
        if not self._turns(at):
            if self._fresh() - self._t0 < FACE_MIN_S - 1e-9:  # facing them already: watch a moment (§251)
                self.state = FaceState.WATCH
                return self._halt(self._cam_to(at, FACE_PAN_DEG))
            return self._end(Result.DONE, cam=self._cam_to(at, FACE_PAN_DEG))
        self._looks += 1
        self._th, self.state = self.sight.heading(at), FaceState.TURN
        return self._spin_to(at, self._th) or self._halt()

    def _unseen(self, now_s: float, inp: SkillInput) -> SkillOut:
        """Nobody in view yet (§248): the camera sweeps - the side last seen first (§237), else ahead first
        (§242) - SWEEP_STILL_S each, counted from when the camera is there (§293); not found, last seen at
        BLIND_TURN_M or more: turns in TURN_STEP_DEG steps toward that side, a look after each, a full
        circle at most; else lost (no tank turn)."""
        at, p = inp.at, inp.person
        if at is None:
            return self._halt()
        if self._sweep is None:
            self._sweep = self._sweep_pans(p)
            return self._sweep_look(now_s, self._sweep[0])
        if self._sweep_i < len(self._sweep):
            if not self._looked(now_s, inp.cam_still):
                return self._halt()
            self._sweep_i += 1
            if self._sweep_i < len(self._sweep):
                return self._sweep_look(now_s, self._sweep[self._sweep_i])
            if p is None or p.d_m is None or (p.d_m < BLIND_TURN_M - 1e-9 and p.pics >= CONFIRM_PICS):
                return self._end(Result.LOST, "the person is not in view")  # a lone close sighting: §273
            self._side = -1.0 if p.bearing_deg < 0 else 1.0
            return self._look(0.0)
        return self._step(now_s, at)

    def _step(self, now_s: float, at: XYTh) -> SkillOut:
        """The blind steps: TURN_STEP_DEG, then FACE_STEP_LOOK_S still; a full circle, then lost."""
        if self._step_th is not None:
            out = self._spin_to(at, self._step_th)
            if out is not None:
                return out
            self._step_th, self._steps, self._look_s = None, self._steps + 1, self._fresh()
            return self._halt()
        if self._fresh() - self._look_s < FACE_STEP_LOOK_S - 1e-9:
            return self._halt()
        if self._steps * TURN_STEP_DEG >= 360.0 - 1e-9:
            return self._end(Result.LOST, "the person is not in view")
        # FACE_DONE_DEG short of the step is "there": aim past it so each step turns TURN_STEP_DEG
        self._step_th = at[2] + self._side * math.radians(TURN_STEP_DEG + FACE_DONE_DEG)
        return self._spin_to(at, self._step_th) or self._halt()

    def _sweep_pans(self, p: PersonEst | None) -> list[float]:
        """The side last seen first (beyond FACE_LOOK_FROM_DEG), then ahead, then the other side; else ahead
        first, then left, then right (pan + = right)."""
        if p is not None and abs(p.bearing_deg) > FACE_LOOK_FROM_DEG:
            side = max(-FACE_LOOK_PAN_DEG, min(FACE_LOOK_PAN_DEG, -p.bearing_deg))
            return [side, 0.0, -side]
        return [0.0, -FACE_LOOK_PAN_DEG, FACE_LOOK_PAN_DEG]

    def _sweep_look(self, now_s: float, pan: float) -> SkillOut:
        """A sweep's look: the camera there no sooner than its travel at CAM_PAN_DPS (§293)."""
        travel = 0.0 if self._pan is None else abs(pan - self._pan) / CAM_PAN_DPS
        self._there_s, self._still_s = now_s + travel, None
        return self._look(pan)

    def _looked(self, now_s: float, cam_still: bool) -> bool:
        """The look is done: the camera there and still (cam_moving off) for SWEEP_STILL_S - floor 2026-12-16,
        a look counted from its command ended before the camera got there (design-notes §293)."""
        if now_s < self._there_s - 1e-9 or not cam_still:
            self._still_s = None
            return False
        if self._still_s is None:  # still time in fresh time (deep review 2026-12-25); the travel stays real
            self._still_s = self._fresh()
        return self._fresh() - self._still_s >= SWEEP_STILL_S - 1e-9

    def _look(self, pan: float) -> SkillOut:
        self._pan = pan
        return self._halt((pan, self.lim.drive_tilt_deg))

    def _turns(self, at: XYTh) -> bool:
        """Turn the tank: beyond the camera's pan or at the picture's side edge, far enough, looks left."""
        far_round = abs(self.sight.bearing(at)) > FACE_PAN_DEG or self.sight.edge != 0
        return far_round and self.sight.dist(at) >= TURN_FROM_M and self._looks < FACE_LOOKS


class OrbitSkill(_Base):
    """ESCAPE's pass (LLD §33.2 steps 6-7): forward at v_min on an arc round the person (their live spot),
    them abeam, the camera on them; done once `plan.arc_deg` is swept round them; NO_WAY (aborted) when the
    next LOOK_S would bring them within PASS_M - 0.05, they are within PASS_AHEAD_DEG of ahead, their
    distance is under PASS_M - 0.10 now, they are lost, or PASS_MAX_S passes. The caller
    keeps the wall rule."""

    def __init__(self, lim: Limits, plan: PassPlan, pan: float | None, after_us: int | None) -> None:
        """after_us: the turn to the tangent ended then - the orbit waits for a newer sighting (I4)."""
        super().__init__(lim)
        self.plan = plan
        v = pass_speed(lim, plan.r)
        if v is None:
            raise Broken("v unset (pass_plan only plans a pass it can drive)")
        self.v = v
        self._pan = pan
        self.sight.xy, self.sight.t_us = plan.centre, after_us
        self._after_us = after_us
        self._t0: float | None = None
        self._moving_s: float | None = None
        self._phi: float | None = None
        self._swept = 0.0  # degrees round the person so far
        self._near = 0  # ticks in a row with "closing in" / "too near"
        self._foot = Footprint(lim)
        self.state = OrbitState.PASS

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if (stale := self._clock(now_s, inp)) is not None:
            return stale
        at = inp.at
        if at is None or self.sight.xy is None:
            return self._halt()
        if self._t0 is None:
            self._t0 = self._fresh()
        cam = self._cam_to(at, ESCAPE_PAN_DEG)
        if self._moving_s is None:  # the sighting must be newer than the turn (I4)
            p = inp.person
            fresh = p is not None and p.seen and (self._after_us is None or p.t_us > self._after_us)
            if not fresh:
                if self._fresh() - self._t0 >= LOST_S - 1e-9:
                    return self._end(Result.NO_WAY, "the person is not in view", cam)
                return self._halt(cam)
            self._moving_s = self._fresh()
        c = self.sight.xy
        phi = math.atan2(at[1] - c[1], at[0] - c[0])
        if self._phi is not None:
            self._swept += self.plan.side * _wrap(math.degrees(phi - self._phi))
        self._phi = phi
        if self._swept >= self.plan.arc_deg - 1e-9:
            return self._end(Result.DONE, "", cam)
        why = self._abort(now_s, at, inp)
        if why:
            return self._end(Result.NO_WAY, why, cam)
        side, r = self.plan.side, self.plan.r
        abeam = _wrap(math.degrees(self.sight.heading(at) - at[2]))  # from the centre: 90 on the circle (I1)
        w = side * math.degrees(self.v / 100.0 / r)
        w += side * PASS_K_R * (math.dist(at[:2], c) - r)  # too far out: turn in, towards the centre's side
        w -= PASS_K_B * (side * 90.0 - abeam)  # them ahead of abeam: turn away
        want = Command(self.v, max(-PASS_W_MAX, min(PASS_W_MAX, w)))
        if not self._room(at, want, inp):
            return self._end(Result.NO_WAY, "no room on the arc", cam)
        return self._out(want, cam)

    def _room(self, at: XYTh, want: Command, inp: SkillInput) -> bool:
        """The move's roll-out keeps the body rule and misses lethal cells (C1 / I3: the arc driven follows
        the person, not the arc checked when it was planned)."""
        if inp.costs is None:
            return True
        cost = inp.costs.base()
        poses = roll_out(at, self.cmd, want, self.lim)
        return self._foot.allowed(cost, at, poses) and _inside(cost, self._foot, poses)

    def _abort(self, now_s: float, at: XYTh, inp: SkillInput) -> str:
        if self._moving_s is None or self.sight.xy is None:
            raise Broken("self._moving_s, self.sight.xy unset")
        if self.sight.lost:
            return "the person is not in view"
        if self._fresh() - self._moving_s >= PASS_MAX_S - 1e-9:
            return "the pass took too long"
        if abs(_wrap(math.degrees(self.sight.heading(at) - at[2]))) < PASS_AHEAD_DEG:
            return "the person moved ahead"
        p = inp.person
        near = p is not None and p.seen and p.d_m is not None and p.d_m < PASS_M - PASS_NEAR_SPARE_M
        closing = self._closing(at, inp.person_vel)
        self._near = self._near + 1 if near or closing else 0
        if self._near >= PASS_CONFIRM:
            return "the person is too near" if near else "the person is closing in"
        return ""

    def _closing(self, at: XYTh, vel: XY | None) -> bool:
        """The reverse missile rule: over LOOK_S, the tank on this arc at the pass's speed and the person
        straight at `vel` (under VEL_FLOOR: still - the spot's jitter, I2)."""
        if self.sight.xy is None:
            raise Broken("self.sight.xy unset")
        vx, vy = vel if vel is not None and math.hypot(*vel) >= VEL_FLOOR else (0.0, 0.0)
        x, y, th = at
        v = self.v / 100.0
        w = self.plan.side * v / self.plan.r
        steps = 10
        dt = LOOK_S / steps
        for k in range(1, steps + 1):
            th += w * dt
            x, y = x + v * math.cos(th) * dt, y + v * math.sin(th) * dt
            px, py = self.sight.xy[0] + vx * k * dt, self.sight.xy[1] + vy * k * dt
            if math.dist((x, y), (px, py)) - self.lim.body_half_w_m < PASS_M - PASS_CLOSE_SPARE_M:
                return True
        return False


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
        turned = abs(_wrap(math.degrees(b[2] - a[2])))
        return math.dist(a[:2], b[:2]) < WALL_M and turned < WALL_DEG

    @staticmethod
    def _changed(a: XYTh, b: XYTh) -> bool:
        return math.dist(a[:2], b[:2]) >= 0.005 or abs(_wrap(math.degrees(b[2] - a[2]))) >= 1.0


class EscapeSkill(_Base):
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

    def _inner(self) -> list[_Ticks]:
        inner: list[_Ticks | None] = [self._watch, self._run, self._face, self._orbit]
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
        return abs(_wrap(math.degrees(self.sight.heading(at) - at[2]))) >= RUN_BEHIND_DEG - 1e-9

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


class FollowSkill(_Base):
    """FOLLOW "baby s: for `seconds`, a route to a spot the follow distance short of the person on the tank's
    side (never a route to them, S4; never nearer than FOLLOW_MIN_M); stops inside it and keeps facing them.
    done at `seconds`, lost when not seen for 1 s."""

    def __init__(self, lim: Limits, seconds: float, stop_m: float = 1.0) -> None:
        super().__init__(lim)
        self.seconds = seconds
        self.stop_m = max(FOLLOW_MIN_M, stop_m)
        self._t0: float | None = None
        self._route: RouteFollower | None = None
        self._goal: XY | None = None
        self._planner = Planner(
            replace(self.lim, slow_from_m=FOLLOW_SLOW_FROM_M), spin_from_deg=FOLLOW_SPIN_FROM_DEG
        )

    def _inner(self) -> list[_Ticks]:
        return [] if self._route is None else [self._route]

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if (stale := self._clock(now_s, inp)) is not None:
            return stale
        if self._t0 is None:
            self._t0 = self._fresh()
        if self._fresh() - self._t0 >= self.seconds - 1e-9:
            return self._end(Result.DONE)
        if self.sight.lost:
            return self._end(Result.LOST, "the person is not in view")
        at = inp.at
        if at is None or self.sight.xy is None:
            return self._halt()
        cam = self._cam_to(at, FOLLOW_PAN_DEG)
        if self.sight.dist(at) <= self.stop_m:
            self._route, self.state = None, FollowState.NEAR
            return self._halt(cam)
        goal = self._goal_for(at)
        if self._planner.inside_turn(at, goal) and abs(self.sight.bearing(at)) <= FOLLOW_PAN_DEG:
            self._route, self.state = (
                None,
                FollowState.WATCH,
            )  # no curve reaches the spot: hold, the camera on them (§250)
            return self._halt(cam)
        if self._route is None:
            area_m, centre = area_of(inp)
            self._route = RouteFollower(
                self._planner,
                goal,
                stand_s=0.0,
                slow_at_point=False,
                area_m=area_m,
                centre=centre,
                cmd=self.cmd,  # it is moving: the route starts from that (review 2026-12-14 B1, §247)
            )
            self._goal = goal
        elif self._goal is None or math.dist(goal, self._goal) > REPLAN_M:
            # the spot moved: the same follower, its speed and progress watch kept - a wedged FOLLOW still
            # finds a way out (B1)
            self._route.retarget(goal, self.cmd)
            self._goal = goal
        self.state = FollowState.FOLLOW
        out = self._route.tick(now_s, inp)
        if out.result is not None:  # there, or no way for now: wait facing them and plan again
            self._route = None
            return self._halt(cam)
        self.cmd = out.cmd
        return SkillOut(out.cmd, cam)

    def _goal_for(self, at: XYTh) -> XY:
        """The tank's centre stop_m + its front short of the person, on the line toward the tank."""
        if self.sight.xy is None:
            raise Broken("self.sight.xy unset")
        px, py = self.sight.xy
        d = math.dist((px, py), at[:2])
        k = min(1.0, (self.stop_m + self.lim.body_front_m) / max(d, 1e-6))
        return px + (at[0] - px) * k, py + (at[1] - py) * k
