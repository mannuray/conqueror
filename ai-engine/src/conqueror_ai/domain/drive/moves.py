"""The moves (AI engine LLD §29.5, Spec 11 §4): the small words a Tank Logo program builds a search from -
GOTO (goto, goto_near, goto_for), APPROACH, SPIN, LOOKSTILL and CHECK - each a part of RoamSkill or the chase
taken out, not rewritten.

A move never fails for not getting there: it ends with Result.DONE and an end word (Tank Logo LLD §29.3:
done, seen, glimpse, nearer, blocked, no_route, time, outside_area, no_room); only a stale map (7064) or a
cancel is a failure. A move that drives (GOTO, APPROACH) stops before coming within 30 cm of a person the
engine sees and ends `person`, in every mode (owner option A, design-notes §275.4; the bridge's keep-out stays
under it in game mode). During a move only the move writes the run's memory (one writer, so a replay sees it
all): looked-at floor from its own still pictures (the pan it sent - the serve's first camera is ahead),
and with LOOKFOR the thing's maybes inside the play area and its glimpses."""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import replace

from conqueror_ai.domain.broken import Broken
from conqueror_ai.domain.drive.chase import ChaseSkill
from conqueror_ai.domain.drive.clock import Seeing, SkillClock
from conqueror_ai.domain.drive.costmap import CostSettings
from conqueror_ai.domain.drive.costmaps import CostMaps
from conqueror_ai.domain.drive.curves import STOP, Command, XYTh
from conqueror_ai.domain.drive.goal import TargetFix
from conqueror_ai.domain.drive.goals import frontier, reach_rule
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.drive.maybe_fix import maybe_fix
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.planner import Planner, bearing_deg
from conqueror_ai.domain.drive.recovery import TurnMeter
from conqueror_ai.domain.drive.roam import SECOND_LOOK_GAP_S, nearer_candidate
from conqueror_ai.domain.drive.route import XY, RoutePlanner
from conqueror_ai.domain.drive.route_follower import NO_WAY_OUT, POINT_DONE_M, RouteFollower
from conqueror_ai.domain.drive.search_book import (
    RULE_M,
    Cell,
    Confirmed,
    SearchBook,
    glimpse_known,
    looked_key,
)
from conqueror_ai.domain.drive.shared import LOST_AFTER_S, PAN_LIMIT_DEG
from conqueror_ai.domain.drive.skill import Result, SkillInput, SkillOut
from conqueror_ai.domain.person import PersonEst
from conqueror_ai.domain.reach import CHECK_HITS, EDGE_IN_M, SAME_SPOT_M
from conqueror_ai.domain.room_map import MapSnapshot
from conqueror_ai.generated.logo_wire import EndWord

Area = tuple[float, float, float]  # (x, y, r) in the map frame

CAM_PAN_MAX_DEG = 90.0  # the camera's reach either side (a spot further round: as far as it goes)
GOTO_DONE_M = 0.05  # GOTO / GOTO.FOR: the centre within this of the spot (owner, design-notes §283) ...
GOTO_COAST_M = 0.03  # ... ending this far before it: the tank coasts on after the stop (§276.5)
SPIN_DONE_DEG = 5.0  # a spin this near its angle is done (play tolerance; the tank coasts on a little)
SPIN_COAST_S = (
    0.2  # SPIN stops this many seconds of its turn rate early: it coasts on (floor, design-notes §283.5)
)
SPIN_RATE_WINDOW_S = 0.2  # ... the rate measured over at least this long
SPIN_SLACK_S = 3.0  # a spin not done by its time at spin_dps plus this ends blocked (a held track)
LOOK_SLACK_S = 3.0  # LOOKSTILL / CHECK: pictures that never settle end it after its time plus this
CHECK_LOOK_S = 2.0  # CHECK: still pictures this long at most (Tank Logo LLD §29.2, Z9's close look)
CHECK_LENS_M = 0.50  # CHECK: pictures count with the lens this near the spot (GOTO.NEAR's measure, §277.1)
PERSON_STOP_M = 0.30  # a driving move never brings its front nearer a person than this (§275.4)
PERSON_AHEAD_DEG = 90.0  # ... one in the front half (the moves drive forward; one behind is left behind)
CONFIRMED_S = 5.0  # APPROACH chases what CHECK said TRUE to this recently, from maybes (§31.2)
PERSON_LEAD_S = 0.3  # the way the tank covers before it stops: a tick and a picture's age at its speed


def person_too_close(person: PersonEst | None, ahead_m: float) -> bool:
    """The person rule (owner option A, design-notes §275.4): a person seen - or out of sight for less than
    the estimate's `sure` seconds - in the front half, within PERSON_STOP_M plus `ahead_m` of the tank's front
    (the estimate is pessimistic already). A false sighting only stops the tank."""
    p = person
    if p is None or p.d_m is None or not (p.seen or p.sure > 0):
        return False
    return abs(p.bearing_deg) <= PERSON_AHEAD_DEG and p.d_m <= PERSON_STOP_M + ahead_m + 1e-9


def lead_m(cmd: Command) -> float:
    """How far the tank goes before it stops, at this command's speed (forward only)."""
    return max(0.0, cmd.v_cms) / 100 * PERSON_LEAD_S


_ENDS: dict[Result, EndWord] = {
    Result.DONE: "done",
    Result.NO_WAY: "no_route",
    Result.BLOCKED: "blocked",
}  # GOTO's from its route's


class _Move:
    """What every move shares: the stale rule (stop at once, 2 s ends it), the run's memory, the end."""

    def __init__(
        self,
        lim: Limits,
        book: SearchBook | None,
        look_for: bool,
        area: Area | None,
        area_wait_m: float | None = None,
    ) -> None:
        """area_wait_m: an AREA asked before the run's first pose - round the move's first pose (the S1
        review's minor; the run book centres it on the same pose)."""
        self.lim = lim
        self.book = book if book is not None else SearchBook()
        self.look_for = look_for
        self.area = area
        self.area_wait_m = area_wait_m
        self._now = 0.0
        self.ended: str | None = None
        self.cmd = STOP
        self._pan = 0.0  # where the camera was last sent (the serve sends it ahead before the move)
        self.clock = SkillClock(lim)
        self._costs: CostMaps | None = None
        self._settings = CostSettings()

    def _seeing(self, now_s: float, inp: SkillInput) -> SkillOut | None:
        """None while it can see; else a stop, or STALE after STALE_GIVE_UP_S."""
        seeing = self.clock.seeing(now_s, inp.map_ok and inp.at is not None and inp.snap is not None)
        if seeing == Seeing.OK:
            return None
        self.cmd = STOP
        if seeing == Seeing.GIVE_UP:
            return self._fail(Result.STALE)
        return SkillOut(STOP)

    def _here(self, now_s: float, inp: SkillInput) -> None:
        """Where the tank is, into the run's memory before the move's own logic (AI engine LLD §31.2): a
        visit (WANDERSPOT), and the floor at the tank looked at and reached (UNSEEN, EDGES)."""
        self._now = now_s
        at = inp.at
        if at is None:
            return
        if self.area is None and self.area_wait_m is not None:
            self.area = (at[0], at[1], self.area_wait_m)
        self.book.visited.visit(at[:2], now_s)
        reach_rule(at[:2], self.book.looked, self.book.edges_reached)

    def _inside(self, p: XY) -> bool:
        a = self.area
        return a is None or math.dist(p, a[:2]) <= a[2]

    def _observe(self, inp: SkillInput, glimpses: bool = True) -> None:
        """The move's pictures into the run's memory (LLD §29.3, §29.6)."""
        at = inp.at
        if at is not None and inp.map_ok and inp.used:
            self.book.looked.mark(at, self._pan, self.lim.cam_x_m)
        if not self.look_for:
            return
        if glimpses:
            self.book.glimpses.add(inp.glimpses)
        for spot in inp.maybes if inp.fresh else ():
            if self._inside(spot):
                self.book.candidates.add(spot)
            else:
                self.book.saw_outside(self._now)  # OUTSIDE? (AI engine LLD §31.2)
        fix = inp.fix
        if fix is not None and fix.seen_age_s < LOST_AFTER_S and not self._inside((fix.x_m, fix.y_m)):
            self.book.saw_outside(self._now)

    def _costs_for(self, inp: SkillInput, snap: MapSnapshot) -> CostMaps:
        c = inp.costs
        if c is not None and c.snap is snap and c.area == self.area and c.settings == self._settings:
            return c
        self._costs = CostMaps.of(self._costs, snap, self._settings, self.area)
        return self._costs

    def _end(
        self, word: EndWord, cam: tuple[float, float] | None = None, value: bool | None = None
    ) -> SkillOut:
        self.ended, self.cmd = word, STOP
        return SkillOut(STOP, cam, Result.DONE, "", word, value)

    def _fail(self, result: Result, detail: str = "") -> SkillOut:
        self.ended, self.cmd = str(result), STOP
        return SkillOut(STOP, None, result, detail)

    @property
    def ahead(self) -> tuple[float, float]:
        return (0.0, self.lim.drive_tilt_deg)

    def cancel(self) -> SkillOut:
        return self._fail(Result.CANCELLED)


class GotoMove(_Move):
    """GOTO / GOTO.NEAR / GOTO.FOR: a RouteFollower (plan, drive, ways out) to a map point, with the move's
    ends round it. near_m: done once the lens is this near the spot (the way may end beside a
    thing's marks); for_s: ends `time`. look_for: ends `seen` (a sighting inside the area), `glimpse` (a new
    one, not toward a known maybe nor looked at again), `nearer` (a maybe much nearer than the spot, §25 B).
    The camera ends ahead (goto, goto_for) or on the spot (goto_near)."""

    def __init__(
        self,
        planner: Planner,
        to: XY,
        *,
        near_m: float | None = None,
        for_s: float | None = None,
        look_for: bool = False,
        area: Area | None = None,
        area_wait_m: float | None = None,
        book: SearchBook | None = None,
        cost: CostSettings | None = None,
        rng: random.Random | None = None,
        keep_near: Sequence[XY] = (),
    ) -> None:
        """rng: unused (a route to a point draws no random numbers); kept for the callers. keep_near: the
        remembered things of the LOOKFOR kind - a spot near one is driven to near_m (design-notes §307)."""
        super().__init__(planner.lim, book, look_for, area, area_wait_m)
        # a spot behind after a SPIN: turn round on the spot over unseen floor, not a wide loop away from it
        # (owner 2026-12-16, design-notes §292); things on the map still stop the turn
        planner = planner.blind()
        self.planner = planner
        self.to, self.near_m, self.for_s = to, near_m, for_s
        self._settings = cost or CostSettings()
        self.routes = RoutePlanner(self.lim)
        self.follower = RouteFollower(
            planner,
            to,
            cost=self._settings,
            area_m=area_wait_m if area is None else area[2],
            centre=None if area is None else area[:2],
            stand_s=0.0,  # the camera is already ahead (the serve's first cam); a Logo search is many moves
            near_m=near_m or 0.0,
            # GOTO / GOTO.FOR's own finish (design-notes §283); GOTO.NEAR keeps the old one (ends on the lens)
            done_m=POINT_DONE_M if near_m is not None else GOTO_DONE_M,
            coast_m=None if near_m is not None else GOTO_COAST_M,
            on_stuck=self._stuck,
        )
        self._was_stuck = False
        self._keep_near = list(keep_near)
        self._floor_spot = False  # LOOKFOR, plain floor not looked at yet: done once looked at (§307)
        self._t0: float | None = None
        self._target_edge: Cell | None = None  # the spot is an edge of the unseen floor (EDGES)
        self._edge_known = False

    @property
    def state(self) -> str:
        return self.ended or self.follower.phase

    def _note_edge(self, inp: SkillInput) -> None:
        """At the first tick with a map: is the spot on the frontier (an EDGES spot)?"""
        snap = inp.snap
        if self._edge_known or snap is None or not inp.map_ok:
            return
        self._edge_known = True
        cost = self._costs_for(inp, snap).base()
        try:
            ij = self.routes.grid(cost).cell(*self.to)
        except ValueError:
            return
        if frontier(cost, self.routes.half_w)[ij]:
            self._target_edge = looked_key(self.to)
        self._floor_spot = (
            self.near_m is not None
            and self.look_for
            and self._target_edge is None
            and looked_key(self.to) not in self.book.looked.cells
            and not any(math.dist(p, self.to) <= RULE_M for p in self._keep_near)
        )

    def _stuck(self) -> None:
        self._was_stuck = True

    def _floor_looked_at(self) -> bool:
        """A plain floor spot (noted at the first tick with a map) a picture has now looked at, with no maybe
        near it."""
        return (
            self._floor_spot
            and looked_key(self.to) in self.book.looked.cells
            and not any(math.dist(c.spot, self.to) <= RULE_M for c in self.book.candidates.pending())
        )

    def _end(
        self, word: EndWord, cam: tuple[float, float] | None = None, value: bool | None = None
    ) -> SkillOut:
        """An edge driven to is reached however the GOTO ends; a spot it cannot get to (no_route,
        outside_area) is given up - looked at - so UNSEEN moves on (Plan S2 ruling, design-notes §303.1)."""
        if word in ("done", "blocked") and self._target_edge is not None:
            self.book.edges_reached.add(self._target_edge)
        if word == "done" and self.near_m is not None:
            # the lens within near_m, the camera ending on it: looked at, even ended at once before the
            # camera turned (sim round 4: UNSEEN offered the same spot ~200 times, design-notes §305.2)
            self.book.looked.cells.add(looked_key(self.to))
        if word in ("no_route", "outside_area"):  # an edge or not (outside the area no frontier is drawn)
            self.book.looked.cells.add(looked_key(self.to))
            self.book.edges_reached.add(looked_key(self.to))
        return super()._end(word, cam, value)

    def notes(self) -> SkillNotes:
        c = self.book.candidates  # what the viewer and the logs read, as when a RoamSkill drove it
        n = self.follower.notes()
        return replace(
            n,
            pending=[p.spot for p in c.pending()],
            ruled_out=c.ruled_out(),
            extra={**n.extra, "to": self.to, "ended": self.ended},
        )

    def _edge_candidate(self, fix: TargetFix | None) -> None:
        """The thing seen outside the play area: a candidate at the area's edge nearest it, EDGE_IN_M inside
        (§196) - as every roam leaves one (GOTO drove a RoamSkill before review S-E1)."""
        a = self.area
        if fix is None or a is None:
            return
        d = math.dist((fix.x_m, fix.y_m), a[:2])
        if d > a[2]:
            k = (a[2] - EDGE_IN_M) / d
            edge = (a[0] + (fix.x_m - a[0]) * k, a[1] + (fix.y_m - a[1]) * k)
            if not self.book.gave_up(edge):  # ruled out there: not a maybe again (sim round 5, §305.2)
                self.book.candidates.add(edge)

    def _end_cam(self, at: XYTh) -> tuple[float, float]:
        if self.near_m is None:
            return self.ahead
        pan = max(-CAM_PAN_MAX_DEG, min(CAM_PAN_MAX_DEG, -bearing_deg(at, self.to)))
        return (pan, self.lim.drive_tilt_deg)

    def _seen(self, now_s: float, fix: TargetFix | None) -> bool:
        """A sighting since the move started (the goal's fix lasts between words: review 2026-12-13)."""
        since = 0.0 if self._t0 is None else now_s - self._t0
        return (
            fix is not None
            and fix.seen_age_s < LOST_AFTER_S
            and fix.seen_age_s <= since + 1e-9
            and self._inside((fix.x_m, fix.y_m))
        )

    def _new_glimpse(self, inp: SkillInput) -> bool:
        c = self.book.candidates
        spots = [p.spot for p in c.pending()] + c.ruled_out() + [self.to]  # the spot driven to, as RoamSkill
        if inp.fix is not None:  # where the thing was last fixed (seen outside the area: sim round 6, §305.2)
            spots.append((inp.fix.x_m, inp.fix.y_m))
        return any(
            not glimpse_known(g, spots) and not self.book.glimpses.looked_again(g) for g in inp.glimpses
        )

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if self.ended is not None:
            return SkillOut(STOP)
        self._here(now_s, inp)
        self._note_edge(inp)
        if self._t0 is None:
            self._t0 = now_s
            if not self._inside(self.to):
                return self._end("outside_area")
        self._observe(inp, glimpses=False)
        self.book.glimpses.add(inp.glimpses)  # every glimpse, LOOKFOR or not (for the GLIMPSES question)
        if not self.follower.done and inp.map_ok and inp.at is not None and inp.snap is not None:
            self._edge_candidate(inp.fix)
        out = self.follower.tick(now_s, inp)
        self.cmd = out.cmd
        if out.cam is not None:
            self._pan = out.cam[0]
        at, snap = inp.at, inp.snap
        if out.result is not None:
            word = _ENDS.get(out.result)
            if word is None or at is None:  # stale, cancelled: a failure, as the old words
                return self._fail(out.result, out.detail)
            if (
                word == "blocked" and out.detail == NO_WAY_OUT
            ):  # owner 2026-12-22: nothing in front - no_route
                word = "no_route"
            return self._end(word, self._end_cam(at))
        if self._was_stuck and self.near_m is not None and self._target_edge is not None and at is not None:
            # an edge is a place to look from: stuck short of it (a thing in front not on the map yet, the
            # route over unseen floor still there) it is given up, not fought for with the ways out (§307)
            return self._end("no_route", self._end_cam(at))
        if at is None or snap is None or not inp.map_ok:
            return out
        if person_too_close(inp.person, lead_m(out.cmd)):
            return self._end("person", self._end_cam(at))
        if self.for_s is not None and now_s - self._t0 >= self.for_s - 1e-9:
            return self._end("time", self._end_cam(at))
        if self.near_m is not None and self.planner.lens_distance(at, self.to) <= self.near_m:
            return self._end("done", self._end_cam(at))
        if self._floor_looked_at():  # as today's FIND drops a floor spot once looked at (§307)
            return self._end("done", self._end_cam(at))
        if self.look_for:
            if self._seen(now_s, inp.fix):
                return self._end("seen", self._end_cam(at))
            paced = now_s - self.book.last_glimpse_s >= SECOND_LOOK_GAP_S - 1e-9  # one end per 3 s
            if inp.glimpses and paced and self._new_glimpse(inp):
                self.book.memo.last_glimpse_s = now_s
                return self._end("glimpse", self._end_cam(at))
            d = math.dist(at[:2], self.to)
            if nearer_candidate(self.book.candidates, at, d, self._costs_for(inp, snap), self.routes):
                return self._end("nearer", self._end_cam(at))
        return out


class SpinMove(_Move):
    """SPIN deg (right +): on the spot at the slowest smooth spin, where the map's body rule allows the whole
    turn (`can_spin` over unseen floor too - only things on the map refuse it, design-notes §283);
    `no_room` at once otherwise. Measured from the pose (TurnMeter);
    a spin that does not get round in its time ends `blocked`. The camera ends ahead."""

    def __init__(
        self,
        planner: Planner,
        deg: float,
        *,
        look_for: bool = False,
        area: Area | None = None,
        area_wait_m: float | None = None,
        book: SearchBook | None = None,
        cost: CostSettings | None = None,
    ) -> None:
        """look_for: the LOOKFOR thing's maybes and glimpses seen while turning go into the run's memory; the
        spin never ends early on them (AI engine LLD §31.2)."""
        super().__init__(planner.lim, book, look_for, area, area_wait_m)
        self.planner, self.deg = planner, deg
        self._settings = cost or CostSettings()
        self.meter = TurnMeter()
        self._t0: float | None = None
        self._turns: list[tuple[float, float]] = []  # (now_s, turned): the rate for the coast

    @property
    def state(self) -> str:
        return self.ended or "spin"

    def notes(self) -> SkillNotes:
        return SkillNotes(extra={"state": self.state, "deg": self.deg, "turned": self.meter.deg})

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if self.ended is not None:
            return SkillOut(STOP)
        self._here(now_s, inp)
        if (s := self._seeing(now_s, inp)) is not None:
            return s
        at, snap = inp.at, inp.snap
        if at is None or snap is None:
            raise Broken("at, snap unset")
        self._observe(inp)
        self.clock.tick(now_s)
        turned = abs(self.meter.update(at[2]))
        want = abs(self.deg)
        if self._t0 is None:
            self._t0 = now_s
            if want < SPIN_DONE_DEG:
                return self._end("done", self.ahead)
            if not self.planner.can_spin(
                at, self._costs_for(inp, snap).base(), self.deg < 0, want, seen=False
            ):
                return self._end("no_room", self.ahead)
        if turned >= want - SPIN_DONE_DEG or turned + self._rate(now_s, turned) * SPIN_COAST_S >= want:
            return self._end("done", self.ahead)
        if now_s - self._t0 >= want / self.lim.spin_dps + SPIN_SLACK_S - 1e-9:
            return self._end("blocked", self.ahead)
        self.cmd = self.clock.ramp(self.cmd, Command(0.0, -math.copysign(self.lim.spin_dps, self.deg)))
        return SkillOut(self.cmd)

    def _rate(self, now_s: float, turned: float) -> float:
        """The turn rate (deg/s) over the last >= SPIN_RATE_WINDOW_S; 0 until there is that much history."""
        self._turns.append((now_s, turned))
        while len(self._turns) > 2 and now_s - self._turns[1][0] >= SPIN_RATE_WINDOW_S - 1e-9:
            self._turns.pop(0)
        t0, a0 = self._turns[0]
        if now_s - t0 < SPIN_RATE_WINDOW_S - 1e-9:
            return 0.0
        return max(0.0, (turned - a0) / (now_s - t0))


class LookStillMove(_Move):
    """LOOKSTILL pan ms: the camera to pan (cam_set's: + right), the tank still; done once the pictures have
    been still ms. Its value: the LOOKFOR thing was seen in a still picture meanwhile (a maybe, or the
    tracker's fix seen since). The look is kept (a glimpse that way is looked at); the camera stays."""

    def __init__(
        self,
        lim: Limits,
        pan_deg: float,
        ms: int,
        *,
        look_for: bool = False,
        area: Area | None = None,
        area_wait_m: float | None = None,
        book: SearchBook | None = None,
    ) -> None:
        super().__init__(lim, book, look_for, area, area_wait_m)
        self.pan_deg = max(-CAM_PAN_MAX_DEG, min(CAM_PAN_MAX_DEG, pan_deg))
        self.wait_s = ms / 1000
        self.seen = False
        self._t0: float | None = None
        self._still_t0: float | None = None

    @property
    def state(self) -> str:
        return self.ended or "look"

    def notes(self) -> SkillNotes:
        return SkillNotes(extra={"state": self.state, "pan": self.pan_deg, "seen": self.seen})

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if self.ended is not None:
            return SkillOut(STOP)
        self._here(now_s, inp)
        if (s := self._seeing(now_s, inp)) is not None:
            return s
        at = inp.at
        if at is None:
            raise Broken("at unset")
        if self._t0 is None:
            self._t0, self._pan = now_s, self.pan_deg
            self.book.glimpses.looks.append((at[:2], at[2] - math.radians(self.pan_deg), now_s))
            return SkillOut(STOP, (self.pan_deg, self.lim.drive_tilt_deg))
        self._observe(inp)
        if not inp.cam_still:
            self._still_t0 = None
        elif inp.used:
            if self._still_t0 is None:
                self._still_t0 = now_s
            fix = inp.fix
            fresh_fix = fix is not None and fix.seen_age_s <= now_s - self._still_t0 + 1e-9
            if self.look_for and ((inp.fresh and inp.maybes) or fresh_fix):
                self.seen = True
        still = self._still_t0 is not None and now_s - self._still_t0 >= self.wait_s - 1e-9
        if still or now_s - self._t0 >= self.wait_s + LOOK_SLACK_S - 1e-9:
            return self._end("done", None, self.seen)
        return SkillOut(STOP)


class ApproachMove(_Move):
    """APPROACH thing cm: the chase (ChaseSkill, as find's - no search when lost) until the lens is cm from
    the thing (28-100 cm). Ends `done`; `lost` when it got away or was never seen (its last seen spot a maybe
    in the run's memory, Z9 / Z10); `blocked`; `person`. A sighting outside the play area is not chased. The
    camera ends ahead."""

    def __init__(
        self,
        planner: Planner,
        cm_m: float,
        *,
        area: Area | None = None,
        area_wait_m: float | None = None,
        book: SearchBook | None = None,
        cost: CostSettings | None = None,
        word: str | None = None,
    ) -> None:
        """word: its thing - a CHECK TRUE of it less than CONFIRMED_S ago is chased from maybes when the
        tracker has no fix (a thing the detector names only weakly, AI engine LLD §31.2)."""
        super().__init__(planner.lim, book, True, area, area_wait_m)
        self._settings = cost or CostSettings()
        self.word = word
        self._mfix: TargetFix | None = None  # the confirmed spot followed by its maybes ...
        self._mseen_s = 0.0  # ... last seen then
        self._started = False
        near = planner.with_lim(replace(planner.lim, stop_range_m=cm_m))
        self.cm_m = cm_m
        self.chase = ChaseSkill(near, self._settings, search_when_lost=False)

    @property
    def state(self) -> str:
        return self.ended or self.chase.state

    def notes(self) -> SkillNotes:
        n = self.chase.notes()
        return replace(n, extra={**n.extra, "ended": self.ended})

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if self.ended is not None:
            return SkillOut(STOP)
        self._here(now_s, inp)
        if (s := self._seeing(now_s, inp)) is not None:
            return s
        self._observe(inp)
        inp = self._from_confirmed(now_s, inp)
        fix = inp.fix
        if fix is not None and not self._inside((fix.x_m, fix.y_m)):
            inp = replace(inp, fix=None)  # seen outside the play area: never chased (§196)
        out = self.chase.tick(now_s, inp)
        self.cmd = out.cmd
        if out.cam is not None:
            self._pan = out.cam[0]
        if out.result in (Result.LOST, Result.NOT_FOUND):
            last = self.chase.last_seen
            if last is not None and self._inside(last):
                self.book.candidates.add(last)
            return self._end("lost", self.ahead)
        if out.result is not None:
            word = _ENDS.get(out.result)
            if word == "done":
                self.book.confirmed_inside()
            return self._fail(out.result, out.detail) if word is None else self._end(word, self.ahead)
        if person_too_close(inp.person, lead_m(out.cmd)):
            return self._end("person", self.ahead)
        return out

    def _from_confirmed(self, now_s: float, inp: SkillInput) -> SkillInput:
        """No tracker fix: the spot CHECK confirmed (at the first tick, if recent), moved by its maybes."""
        if not self._started:
            self._started = True
            c = self.book.confirmed
            if c is not None and c.word == self.word and now_s - c.at_s <= CONFIRMED_S + 1e-9:
                self._mfix, self._mseen_s = TargetFix(-1, *c.spot, now_s - c.at_s), c.at_s
        if inp.fix is not None:
            self._mfix = None
            return inp
        if self._mfix is None:
            return inp
        maybes = inp.maybes if inp.fresh else ()
        self._mfix, self._mseen_s = maybe_fix(self._mfix, self._mseen_s, maybes, inp.used, now_s)
        return replace(inp, fix=self._mfix)


class CheckMove(_Move):
    """CHECK thing spot: from where the tank stands, the camera on the spot and up to CHECK_LOOK_S of still
    pictures (Z9's close look): found on CHECK_HITS pictures with a maybe at the spot taken within 0.55 m of
    it, or the tracker's fix there; `value` TRUE then and `found` is where (the serve remembers it). Not
    found rules nothing out - that is the program's RULEOUT. The camera stays on the spot."""

    def __init__(
        self,
        lim: Limits,
        spot: XY,
        *,
        area: Area | None = None,
        area_wait_m: float | None = None,
        book: SearchBook | None = None,
        word: str | None = None,
    ) -> None:
        """word: the thing checked - a TRUE is kept in the run's memo for APPROACH (CONFIRMED_S)."""
        super().__init__(lim, book, True, area, area_wait_m)
        self.spot, self.word = spot, word
        self.found: XY | None = None
        self.hits = 0
        self._t0: float | None = None
        self._still_t0: float | None = None

    @property
    def state(self) -> str:
        return self.ended or "check"

    def notes(self) -> SkillNotes:
        return SkillNotes(
            check=self.spot, extra={"state": self.state, "hits": self.hits, "found": self.found}
        )

    def _found(self, now_s: float, at: XY) -> SkillOut:
        self.found = at
        if self.word is not None:
            self.book.memo.confirmed = Confirmed(self.word, at, now_s)
        self.book.confirmed_inside()
        return replace(self._end("done", None, True), found=at)  # remembered by the serve (review S-E7)

    def tick(self, now_s: float, inp: SkillInput) -> SkillOut:
        if self.ended is not None:
            return SkillOut(STOP)
        self._here(now_s, inp)
        if (s := self._seeing(now_s, inp)) is not None:
            return s
        at = inp.at
        if at is None:
            raise Broken("at unset")
        if self._t0 is None:
            self._t0 = now_s
            self._pan = max(-PAN_LIMIT_DEG, min(PAN_LIMIT_DEG, -bearing_deg(at, self.spot)))
            return SkillOut(STOP, (self._pan, self.lim.drive_tilt_deg))
        self._observe(inp)
        if not inp.cam_still:
            self._still_t0 = None
        elif inp.used:
            if self._still_t0 is None:
                self._still_t0 = now_s
            fix = inp.fix
            if (
                fix is not None
                and fix.seen_age_s <= now_s - self._still_t0 + 1e-9
                and math.dist((fix.x_m, fix.y_m), self.spot) <= SAME_SPOT_M
            ):
                return self._found(now_s, (fix.x_m, fix.y_m))
            near = math.dist(at[:2], self.spot) - self.lim.cam_x_m <= CHECK_LENS_M  # hits only from near
            close = [p for p in inp.maybes if math.dist(p, self.spot) <= SAME_SPOT_M] if inp.fresh else []
            if near and close:
                self.hits += 1
                if self.hits >= CHECK_HITS:
                    return self._found(now_s, close[-1])
        looked = self._still_t0 is not None and now_s - self._still_t0 >= CHECK_LOOK_S - 1e-9
        if looked or now_s - self._t0 >= CHECK_LOOK_S + LOOK_SLACK_S - 1e-9:
            return self._end("done", None, False)
        return SkillOut(STOP)
