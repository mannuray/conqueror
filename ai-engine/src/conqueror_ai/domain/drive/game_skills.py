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
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.phases import FaceState, FollowState, OrbitState
from conqueror_ai.domain.drive.planner import Planner
from conqueror_ai.domain.drive.route import XY
from conqueror_ai.domain.drive.route_follower import RouteFollower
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


def wrap_deg(deg: float) -> float:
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
        return wrap_deg(math.degrees(math.atan2(self.xy[1] - fy, self.xy[0] - fx) - at[2]))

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


class Ticks(Protocol):
    def tick(self, now_s: float, inp: SkillInput) -> SkillOut: ...


class GameSkill:
    """The ramp, the clock, the endings and a spin to a heading, shared by the three skills."""

    def __init__(self, lim: Limits) -> None:
        self.lim = game_limits(lim)
        self.sight = Sight(self.lim)
        self.cmd = STOP
        self.state: str = "start"  # each skill's own StrEnum (phases.py); the same strings
        self.clock = SkillClock(self.lim)  # the ramp by the real time between ticks (review 2026-12-14 B2)
        self.pan: float | None = None

    def _clock(self, now_s: float, inp: SkillInput) -> SkillOut | None:
        """The tick's clock and the stale rule (LLD §30.1, review 2026-12-25 P1.3): None - go on; else the
        tick's out (a stale map: stop at once, STALE_GIVE_UP_S of it ends stale). Stale ticks are not unseen
        time: the person is unseen only while the tank could see. The skills inside get the stale ticks too
        (their output dropped): they stop and keep time, so they start again from standing, never lost for
        the stall."""
        self.clock.tick(now_s)  # ticks come per picture: ramp by the real time, a stall as MAX_TICK_S ...
        seeing = self.clock.seeing(now_s, inp.map_ok)
        if seeing == Seeing.GIVE_UP:
            return self.end(Result.STALE)  # the runner says why (the perception state)
        if seeing == Seeing.STOP:
            for inner in self._inner():
                inner.tick(now_s, inp)
            return self.halt()
        self.sight.update(inp, self.clock.gap_s, abs(self.cmd.w_dps) > GATE_DPS)  # ... unseen time all of it
        return None

    def fresh(self) -> float:
        """The skill's timer clock: the time it could see (a stale gap is not waiting, not standing and not
        watching - LLD §36). now_s stays for the inner skills (their own clocks) and the camera's travel."""
        return self.clock.fresh_s

    def _inner(self) -> list[Ticks]:
        """The skills this one drives through now (none here)."""
        return []

    def out(self, want: Command, cam: tuple[float, float] | None = None) -> SkillOut:
        self.cmd = self.clock.ramp(self.cmd, want)
        return SkillOut(self.cmd, cam)

    def halt(self, cam: tuple[float, float] | None = None) -> SkillOut:
        self.cmd = STOP
        return SkillOut(STOP, cam)

    def end(self, result: Result, detail: str = "", cam: tuple[float, float] | None = None) -> SkillOut:
        self.state = "done" if result == Result.DONE else "failed"
        self.cmd = STOP
        return SkillOut(STOP, cam, result, detail)

    def cam_to(
        self, at: XYTh, limit_deg: float, step_deg: float = PERSON_PAN_STEP_DEG
    ) -> tuple[float, float] | None:
        """The camera on the person (pan + = right), sent when it should move more than `step_deg`."""
        pan = max(-limit_deg, min(limit_deg, -self.sight.bearing(at)))
        if self.pan is not None and abs(pan - self.pan) <= step_deg:
            return None
        self.pan = pan
        return (pan, self.lim.drive_tilt_deg)

    def spin_to(self, at: XYTh, th: float) -> SkillOut | None:
        """A turn on the spot toward heading `th`; None when within FACE_DONE_DEG (the tank stops)."""
        err = wrap_deg(math.degrees(th - at[2]))
        if abs(err) <= FACE_DONE_DEG:
            self.cmd = STOP
            return None
        return self.out(Command(0.0, math.copysign(self.lim.spin_dps, err)))

    def notes(self) -> SkillNotes:
        return SkillNotes(
            extra={"state": self.state, "person": self.sight.xy, "unseen_s": round(self.sight.unseen_s, 2)}
        )

    def cancel(self) -> SkillOut:
        return self.end(Result.CANCELLED)


class FaceSkill(GameSkill):
    """FACE "baby: the camera pans to the person within ±35°; beyond, or seen at the picture's side edge (at
    least that far round, LLD §28.12), the tank turns on the spot (from 35 cm only) until within 10° and looks
    again on a newer sighting - at most FACE_LOOKS turns. done facing them, lost when not seen for 1 s. Nobody
    in view: the camera sweeps, then the tank turns in steps when last seen far enough (design-notes §248)."""

    def __init__(self, lim: Limits, pan_deg: float | None = None) -> None:
        """pan_deg: where the camera is now (None: not known - the first look sends it)."""
        super().__init__(lim)
        self.pan = pan_deg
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
            self._t0 = self.fresh()
        at = inp.at
        if at is None or self.sight.xy is None:
            return self._unseen(now_s, inp)
        if self._th is not None:  # turning: by the odometry, toward where they were
            out = self.spin_to(at, self._th)
            if out is not None:
                return out
            self._th, self._turned_at, self.state = None, self.sight.t_us, FaceState.LOOK
        if self.sight.lost:
            return self.end(Result.LOST, "the person is not in view")
        if self._turned_at is not None and self.sight.t_us == self._turned_at:
            # a sighting from before the turn ended: the camera where they should be, wait for a new one
            return self.halt(self.cam_to(at, FACE_PAN_DEG))
        if not self._turns(at):
            if self.fresh() - self._t0 < FACE_MIN_S - 1e-9:  # facing them already: watch a moment (§251)
                self.state = FaceState.WATCH
                return self.halt(self.cam_to(at, FACE_PAN_DEG))
            return self.end(Result.DONE, cam=self.cam_to(at, FACE_PAN_DEG))
        self._looks += 1
        self._th, self.state = self.sight.heading(at), FaceState.TURN
        return self.spin_to(at, self._th) or self.halt()

    def _unseen(self, now_s: float, inp: SkillInput) -> SkillOut:
        """Nobody in view yet (§248): the camera sweeps - the side last seen first (§237), else ahead first
        (§242) - SWEEP_STILL_S each, counted from when the camera is there (§293); not found, last seen at
        BLIND_TURN_M or more: turns in TURN_STEP_DEG steps toward that side, a look after each, a full
        circle at most; else lost (no tank turn)."""
        at, p = inp.at, inp.person
        if at is None:
            return self.halt()
        if self._sweep is None:
            self._sweep = self._sweep_pans(p)
            return self._sweep_look(now_s, self._sweep[0])
        if self._sweep_i < len(self._sweep):
            if not self._looked(now_s, inp.cam_still):
                return self.halt()
            self._sweep_i += 1
            if self._sweep_i < len(self._sweep):
                return self._sweep_look(now_s, self._sweep[self._sweep_i])
            if p is None or p.d_m is None or (p.d_m < BLIND_TURN_M - 1e-9 and p.pics >= CONFIRM_PICS):
                return self.end(Result.LOST, "the person is not in view")  # a lone close sighting: §273
            self._side = -1.0 if p.bearing_deg < 0 else 1.0
            return self._look(0.0)
        return self._step(now_s, at)

    def _step(self, now_s: float, at: XYTh) -> SkillOut:
        """The blind steps: TURN_STEP_DEG, then FACE_STEP_LOOK_S still; a full circle, then lost."""
        if self._step_th is not None:
            out = self.spin_to(at, self._step_th)
            if out is not None:
                return out
            self._step_th, self._steps, self._look_s = None, self._steps + 1, self.fresh()
            return self.halt()
        if self.fresh() - self._look_s < FACE_STEP_LOOK_S - 1e-9:
            return self.halt()
        if self._steps * TURN_STEP_DEG >= 360.0 - 1e-9:
            return self.end(Result.LOST, "the person is not in view")
        # FACE_DONE_DEG short of the step is "there": aim past it so each step turns TURN_STEP_DEG
        self._step_th = at[2] + self._side * math.radians(TURN_STEP_DEG + FACE_DONE_DEG)
        return self.spin_to(at, self._step_th) or self.halt()

    def _sweep_pans(self, p: PersonEst | None) -> list[float]:
        """The side last seen first (beyond FACE_LOOK_FROM_DEG), then ahead, then the other side; else ahead
        first, then left, then right (pan + = right)."""
        if p is not None and abs(p.bearing_deg) > FACE_LOOK_FROM_DEG:
            side = max(-FACE_LOOK_PAN_DEG, min(FACE_LOOK_PAN_DEG, -p.bearing_deg))
            return [side, 0.0, -side]
        return [0.0, -FACE_LOOK_PAN_DEG, FACE_LOOK_PAN_DEG]

    def _sweep_look(self, now_s: float, pan: float) -> SkillOut:
        """A sweep's look: the camera there no sooner than its travel at CAM_PAN_DPS (§293)."""
        travel = 0.0 if self.pan is None else abs(pan - self.pan) / CAM_PAN_DPS
        self._there_s, self._still_s = now_s + travel, None
        return self._look(pan)

    def _looked(self, now_s: float, cam_still: bool) -> bool:
        """The look is done: the camera there and still (cam_moving off) for SWEEP_STILL_S - floor 2026-12-16,
        a look counted from its command ended before the camera got there (design-notes §293)."""
        if now_s < self._there_s - 1e-9 or not cam_still:
            self._still_s = None
            return False
        if self._still_s is None:  # still time in fresh time (deep review 2026-12-25); the travel stays real
            self._still_s = self.fresh()
        return self.fresh() - self._still_s >= SWEEP_STILL_S - 1e-9

    def _look(self, pan: float) -> SkillOut:
        self.pan = pan
        return self.halt((pan, self.lim.drive_tilt_deg))

    def _turns(self, at: XYTh) -> bool:
        """Turn the tank: beyond the camera's pan or at the picture's side edge, far enough, looks left."""
        far_round = abs(self.sight.bearing(at)) > FACE_PAN_DEG or self.sight.edge != 0
        return far_round and self.sight.dist(at) >= TURN_FROM_M and self._looks < FACE_LOOKS


class OrbitSkill(GameSkill):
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
        self.pan = pan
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
            return self.halt()
        if self._t0 is None:
            self._t0 = self.fresh()
        cam = self.cam_to(at, ESCAPE_PAN_DEG)
        if self._moving_s is None:  # the sighting must be newer than the turn (I4)
            p = inp.person
            fresh = p is not None and p.seen and (self._after_us is None or p.t_us > self._after_us)
            if not fresh:
                if self.fresh() - self._t0 >= LOST_S - 1e-9:
                    return self.end(Result.NO_WAY, "the person is not in view", cam)
                return self.halt(cam)
            self._moving_s = self.fresh()
        c = self.sight.xy
        phi = math.atan2(at[1] - c[1], at[0] - c[0])
        if self._phi is not None:
            self._swept += self.plan.side * wrap_deg(math.degrees(phi - self._phi))
        self._phi = phi
        if self._swept >= self.plan.arc_deg - 1e-9:
            return self.end(Result.DONE, "", cam)
        why = self._abort(now_s, at, inp)
        if why:
            return self.end(Result.NO_WAY, why, cam)
        side, r = self.plan.side, self.plan.r
        abeam = wrap_deg(
            math.degrees(self.sight.heading(at) - at[2])
        )  # from the centre: 90 on the circle (I1)
        w = side * math.degrees(self.v / 100.0 / r)
        w += side * PASS_K_R * (math.dist(at[:2], c) - r)  # too far out: turn in, towards the centre's side
        w -= PASS_K_B * (side * 90.0 - abeam)  # them ahead of abeam: turn away
        want = Command(self.v, max(-PASS_W_MAX, min(PASS_W_MAX, w)))
        if not self._room(at, want, inp):
            return self.end(Result.NO_WAY, "no room on the arc", cam)
        return self.out(want, cam)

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
        if self.fresh() - self._moving_s >= PASS_MAX_S - 1e-9:
            return "the pass took too long"
        if abs(wrap_deg(math.degrees(self.sight.heading(at) - at[2]))) < PASS_AHEAD_DEG:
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


class FollowSkill(GameSkill):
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

    def _inner(self) -> list[Ticks]:
        return [] if self._route is None else [self._route]

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if (stale := self._clock(now_s, inp)) is not None:
            return stale
        if self._t0 is None:
            self._t0 = self.fresh()
        if self.fresh() - self._t0 >= self.seconds - 1e-9:
            return self.end(Result.DONE)
        if self.sight.lost:
            return self.end(Result.LOST, "the person is not in view")
        at = inp.at
        if at is None or self.sight.xy is None:
            return self.halt()
        cam = self.cam_to(at, FOLLOW_PAN_DEG)
        if self.sight.dist(at) <= self.stop_m:
            self._route, self.state = None, FollowState.NEAR
            return self.halt(cam)
        goal = self._goal_for(at)
        if self._planner.inside_turn(at, goal) and abs(self.sight.bearing(at)) <= FOLLOW_PAN_DEG:
            self._route, self.state = (
                None,
                FollowState.WATCH,
            )  # no curve reaches the spot: hold, the camera on them (§250)
            return self.halt(cam)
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
            return self.halt(cam)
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
