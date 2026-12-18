"""The planner (AI engine LLD §17.4, spec 8 §3): a fan of curves the tank can drive smoothly, each rolled out
1.5 s and scored on progress, smoothness and, on the room map, the cost the body meets (AI engine LLD
§18.13.3); the best one wins."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from conqueror_ai.domain.drive.costmap import CostMap
from conqueror_ai.domain.drive.curves import STOP, Command, XYTh, roll_out
from conqueror_ai.domain.drive.footprint import Footprint
from conqueror_ai.domain.drive.limits import Limits

RADII_M = (1.5, 0.8, 0.5)  # plus straight on and the tightest smooth arc
# More than this far off, the tank turns on the spot first. (Floor chase 5: the tightest arcs the inner track
# allows are 30-50 cm, so a target 40 deg off at 80 cm was swept past by a curve; design-notes §157.)
SPIN_FROM_DEG = 35.0
# Once spinning, keep spinning until the target is this near straight ahead. The tank coasts on after the stop
# and the pose lags: floor chase 6 turned 55 deg for a ball 40 deg off with 8 (design-notes §157.2); the
# drive's arc aims the rest.
SPIN_UNTIL_DEG = 15.0
SPIN_CHECK_DEG = 90.0  # a turn on the spot is checked this far round (the look's step)
TURN_OUT_DEG = 30.0  # no move allowed: turn on the spot this far, if driving is allowed after it (§184)
SPEED_AHEAD_M = 0.5  # speed from the highest cost the body meets this far along its move (LLD §18.13.3)


@dataclass(frozen=True)
class Weights:
    progress: float = 1.0  # per 0.3 m nearer
    heading: float = 1.0  # per 90 deg still off at the end
    smooth: float = 0.5  # per 30 deg/s of steering change while driving
    blocked: float = -10.0


def bearing_deg(at: XYTh, target: tuple[float, float]) -> float:
    """The target's direction from the tank's heading, -180..180, + = left."""
    b = math.degrees(math.atan2(target[1] - at[1], target[0] - at[0]) - at[2])
    return (b + 180.0) % 360.0 - 180.0


class Planner:
    def __init__(
        self,
        lim: Limits,
        weights: Weights | None = None,
        spin_from_deg: float = SPIN_FROM_DEG,
        blind_spin: bool = False,
        unknown_slows: bool = True,
    ) -> None:
        """spin_from_deg: beyond this far off, a turn on the spot first. FOLLOW gives 90 (design-notes §250):
        it curves for anything nearer ahead, even inside the tightest circle - a person, not a small ball.
        blind_spin: a turn on the spot may sweep unseen floor (known things still count) - ESCAPE's run, owner
        design-notes §254. unknown_slows: False - unknown floor alone does not lower the speed (ESCAPE's run:
        behind is always unknown, LLD §28.26); near things still do."""
        self.blind_spin = blind_spin
        self.unknown_slows = unknown_slows
        self.lim = lim
        self.w = weights or Weights()
        self.spin_from_deg = spin_from_deg
        self.foot = Footprint(lim)

    def with_lim(self, lim: Limits) -> Planner:
        """This planner with other limits: every other setting (weights, spin_from_deg, blind_spin,
        unknown_slows) kept (review S-E2)."""
        return Planner(lim, self.w, self.spin_from_deg, self.blind_spin, self.unknown_slows)

    def blind(self) -> Planner:
        """This planner turning on the spot over unseen floor too (things on the map still count): GOTO's,
        like SPIN's (design-notes §283, §292)."""
        return Planner(self.lim, self.w, self.spin_from_deg, True, self.unknown_slows)

    def slowed(self) -> Planner:
        """The slow planner (camera angle not trusted, no depth, the last stretch to a point): capped at
        slow_cms, turning and spinning as this one does."""
        lim = self.lim
        return self.with_lim(replace(lim, v_cap_cms=min(lim.v_cap_cms, lim.slow_cms)))

    def can_spin(
        self,
        at: XYTh,
        cost: CostMap | None,
        left: bool = True,
        deg: float = SPIN_CHECK_DEG,
        seen: bool = True,
    ) -> bool:
        """Whether turning on the spot this way (deg round) keeps the body's rule on the room map, over seen
        floor unless seen=False (Footprint.turn_ok; no map: yes)."""
        return cost is None or self.foot.turn_ok(cost, at, left, deg, seen and not self.blind_spin)

    def speed_cap(self, cost: CostMap, at: XYTh, cmd: Command) -> float:
        """The top speed for this move: v_top on open seen floor, toward v_min as the highest cost the body
        meets over its first SPEED_AHEAD_M rises (near things, unknown floor), never under v_min."""
        lim = self.lim
        top = min(lim.v_cruise_cms, lim.v_cap_cms)
        poses = roll_out(at, cmd, cmd, lim)
        c = self.foot.highest_cost(cost, at, poses, ahead_m=SPEED_AHEAD_M, unknown_counts=self.unknown_slows)
        return max(lim.v_min_cms, top - (top - lim.v_min_cms) * c)

    def lens_distance(self, at: XYTh, target: tuple[float, float]) -> float:
        return math.hypot(target[0] - at[0], target[1] - at[1]) - self.lim.cam_x_m

    def fan(
        self,
        at: XYTh,
        target: tuple[float, float],
        now: Command = STOP,
        far_m: float | None = None,
        cost: CostMap | None = None,
    ) -> list[Command]:
        """far_m: how far the way's end still is (lens distance) when the target is only an aim point on a
        route (Plan Z5): the speed follows the end, the steering the aim point."""
        lim = self.lim
        b = bearing_deg(at, target)
        spin = Command(0.0, math.copysign(lim.spin_dps, b))
        spin_ok = self.can_spin(at, cost, left=b >= 0)
        if now.v_cms == 0 and abs(now.w_dps) >= lim.spin_dps and abs(b) > SPIN_UNTIL_DEG and spin_ok:
            return [spin]  # finish the turn on the spot: no spin-drive-spin stutter
        top = lim.top_speed(self.lens_distance(at, target) if far_m is None else far_m)
        out: list[Command] = [STOP]
        cruise = min(lim.v_cruise_cms, lim.v_cap_cms)
        # cruise's arcs are always offered: near v_min the tank can't curve at all (its inner track can't go
        # slower), so turning near the target needs the speed; slowing is for the straight final approach
        for v in sorted({top, lim.v_min_cms, cruise}):
            r_min = lim.r_min_m(v)
            out.append(Command(v, 0.0))
            for r in (*RADII_M, r_min):
                if math.isfinite(r_min) and r >= r_min:
                    w = math.degrees(v / 100.0 / r)
                    out += [Command(v, w), Command(v, -w)]
        # no curve reaches it: a turn on the spot - except a curving planner (FOLLOW: its aim point 0.5 m
        # along the route is "inside" from ~27 deg off; it holds itself when its spot is inside, §250)
        inside = (
            self.spin_from_deg <= SPIN_FROM_DEG and self.inside_turn(at, target) and abs(b) > SPIN_UNTIL_DEG
        )
        if spin_ok and (abs(b) > self.spin_from_deg or inside):
            # well off to one side, or no curve reaches it: turn on the spot first. Nearly ahead, straight on
            # passes close enough - at the slowest speed no curve reaches anything off-centre, and turning to
            # it exactly overshot back and forth for ever (Plan Z5)
            return [STOP, spin]
        # too near something to turn on the spot (review C1): the forward curves, to drive out first
        return list(dict.fromkeys(out))

    def _turn_out(
        self,
        at: XYTh,
        target: tuple[float, float],
        obstacle_m: float | None,
        cost: CostMap,
        far_m: float | None,
    ) -> Command:
        """... and no small turn helps: a turn on the spot by TURN_OUT_DEG (the body's rule; unseen floor
        allowed - it is the last resort, §176) to the side whose best forward move after it scores best; STOP
        when after neither side a forward move is allowed (then the ways out). Floor run g3: a thing at the
        front corner, every curve dipping under the keep-out (design-notes §184)."""
        best: tuple[float, bool] | None = None
        for left in (True, False):
            if not self.can_spin(at, cost, left, TURN_OUT_DEG, seen=False):
                continue
            th = at[2] + math.radians(TURN_OUT_DEG if left else -TURN_OUT_DEG)
            a2 = (at[0], at[1], th)
            for c in self.fan(a2, target, STOP, far_m, cost):
                if c.v_cms <= 0:  # driving on after it, not another turn
                    continue
                sc, forbidden = self._score(a2, STOP, c, target, obstacle_m, cost, far_m)
                if not forbidden and (best is None or sc > best[0]):
                    best = (sc, left)
        if best is None:
            return STOP
        return Command(0.0, self.lim.spin_dps if best[1] else -self.lim.spin_dps)

    def inside_turn(self, at: XYTh, target: tuple[float, float]) -> bool:
        """The target lies inside the tightest circle the tank can drive toward it (at cruise speed): every
        forward curve passes it by, so only turning on the spot gets the tank facing it."""
        lim = self.lim
        r = lim.r_min_m(min(lim.v_cruise_cms, lim.v_cap_cms))
        side = 1.0 if bearing_deg(at, target) >= 0 else -1.0
        cx = at[0] - side * r * math.sin(at[2])
        cy = at[1] + side * r * math.cos(at[2])
        return math.hypot(target[0] - cx, target[1] - cy) < r

    def score(
        self,
        at: XYTh,
        now: Command,
        want: Command,
        target: tuple[float, float],
        obstacle_m: float | None,
        cost: CostMap | None = None,
        far_m: float | None = None,
    ) -> float:
        """The move's score; a forbidden move (the echo kept clear of, the body's rule) gets w.blocked."""
        s, forbidden = self._score(at, now, want, target, obstacle_m, cost, far_m)
        return s + (self.w.blocked if forbidden else 0.0)

    def _score(
        self,
        at: XYTh,
        now: Command,
        want: Command,
        target: tuple[float, float],
        obstacle_m: float | None,
        cost: CostMap | None,
        far_m: float | None,
    ) -> tuple[float, bool]:
        lim, w = self.lim, self.w
        forbidden = False
        path = roll_out(at, now, want, lim)
        end = path[-1]
        if far_m is None:
            d0 = max(self.lens_distance(at, target), lim.stop_range_m)
            d1 = max(self.lens_distance(end, target), lim.stop_range_m)
            gain = d0 - d1
        else:  # an aim point on a route: the way goes on past it, so progress is distance made toward it
            a = math.atan2(target[1] - at[1], target[0] - at[0])
            gain = (end[0] - at[0]) * math.cos(a) + (end[1] - at[1]) * math.sin(a)
        s = w.progress * gain / 0.3 - w.heading * abs(bearing_deg(end, target)) / 90.0
        if now.v_cms > 0:  # steering changes while driving cost (speed changes are the ramp's job)
            s -= w.smooth * abs(want.w_dps - now.w_dps) / 30.0
        moves = want.v_cms > 0 or now.v_cms > 0  # a turn on the spot from driving coasts on first
        if obstacle_m is not None and moves:
            ox = at[0] + obstacle_m * math.cos(at[2])
            oy = at[1] + obstacle_m * math.sin(at[2])
            # keep clear_m between the tank's front (where the sonar is) and the echo, as the chase does
            fx = lim.sonar_x_m
            if any(
                math.hypot(px + fx * math.cos(th) - ox, py + fx * math.sin(th) - oy) < lim.clear_m
                for px, py, th in path
            ):
                forbidden = True
        if cost is not None:
            spin = want.v_cms == 0 and want.w_dps != 0 and not moves  # a turn on the spot: its own way
            if spin:
                path = self.foot.spin_poses(at, want.w_dps > 0)
            if (spin and not self.can_spin(at, cost, want.w_dps > 0, 90.0)) or (
                (moves or want.w_dps != 0) and not self.foot.allowed(cost, at, path)
            ):
                forbidden = True
            else:
                s -= cost.settings.cost_w * self.foot.mean_cost(cost, at, path)
        return s, forbidden

    def choose(
        self,
        at: XYTh,
        now: Command,
        target: tuple[float, float],
        obstacle_m: float | None = None,
        cost: CostMap | None = None,
        far_m: float | None = None,
    ) -> Command:
        """The best curve to the target; obstacle_m: an echo straight ahead (from the tank's centre) that is
        not the target; cost: the room map's costs (Plan Z6), None for slice 1's sonar-only check; far_m:
        see fan(); within slow_from_m of the end it is slice 1's approach again (the aim is the end). On the
        map the speed is capped by cost (the curve kept: the turn rate scaled with it)."""
        if far_m is not None and far_m < self.lim.slow_from_m:
            far_m = None
        moving = [c for c in self.fan(at, target, now, far_m, cost) if c != STOP]
        scored = [(self._score(at, now, c, target, obstacle_m, cost, far_m), c) for c in moving]
        allowed = [(sc[0], c) for sc, c in scored if not sc[1]]
        if not allowed:  # stop only when every move is forbidden (review M8: not merely dear) ...
            return STOP if cost is None else self._turn_out(at, target, obstacle_m, cost, far_m)
        best = max(allowed, key=lambda sc: sc[0])[1]
        if cost is not None and best.v_cms > 0:
            cap = self.speed_cap(cost, at, best)
            if best.v_cms > cap:
                best = Command(cap, best.w_dps * cap / best.v_cms)
        return best
