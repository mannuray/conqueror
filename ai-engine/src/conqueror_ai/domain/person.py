"""Where the person is (AI engine LLD §28.2, Plan G2): a person box turned into a distance from the tank's
front edge and a direction (shared with the seeing test, Plan P0), and PersonWatch - the game's estimate,
pessimistic: unsure means nearer. Only the people games read it; the tracker, the memory and the map never
see a person."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from conqueror_ai.domain.camera import CameraModel
from conqueror_ai.generated.bridge_limits import GAME_CONFIRM_PICS

CUT_PX = 4.0  # a box whose bottom is this near the picture's bottom edge is cut, not standing on the floor
EDGE_PX = 4.0  # a box this near the picture's side edge: the person is at least that far round (LLD §28.12)
SONAR_DEG = 12.0  # within this of ahead the sonar's echo may be the person's
SONAR_MAX_M = 4.0
SONAR_AGREE_M = 0.50  # an echo more than this nearer than the camera is something in between, not them (§246)
CUT_M = 0.35  # a box cut by the picture's bottom: close, below the picture
WINDOW_US = 300_000  # the distance's median window
COMING_US = 500_000  # ... and how far back "coming / going" looks
COMING_M = 0.05
SIGMA_NEAR_M = 0.10  # ±10 cm up to 1 m, ±10 % beyond: one rule, no jump at 1 m (2sigma is taken off, §246)
SIGMA_FAR = 0.10
SKY_HOLD_US = 1_000_000  # a sky box takes the last measured distance this long (design-notes §239)
RESTART_US = 1_000_000  # a picture this much older than the last: the tank restarted, its clock began again
PICS_US = 1_000_000  # a sighting's pics: the pictures with the person this far back (design-notes §273)
PICS_WIRE_MAX = 9  # ... sent capped at this
VEL_US = 600_000  # the person's velocity: a straight-line fit of their spots this far back (LLD §33.2)
VEL_SPAN_US = 300_000  # ... over at least this long
VEL_MIN_SPOTS = 3  # ... and this many spots
CONFIRM_PICS = GAME_CONFIRM_PICS  # a close sighting in fewer pictures: no block on a blind turn (R34.19)


@dataclass(frozen=True)
class PersonRange:
    """One person box read: from the tank's front edge (m) and its direction (deg, + left), or why not."""

    dist_m: float | None
    bearing_deg: float | None
    reason: (
        str  # "" ranged, "cut" the box runs off the picture's bottom, "sky" its bottom is above the horizon
    )
    edge: int = 0  # +1 the box touches the picture's left edge, -1 its right, 0 neither (LLD §28.12)


def side_edge(cam: CameraModel, box: tuple[float, ...]) -> int:
    """+1 a box at the picture's left edge (the person further left), -1 the right, 0 neither."""
    if box[0] <= EDGE_PX:
        return 1
    return -1 if box[2] >= cam.cal.size[0] - EDGE_PX else 0


def person_range(cam: CameraModel, box: tuple[float, ...]) -> PersonRange:
    """The box's bottom centre (the hands on the floor) through the camera to the floor, in the tank's
    frame."""
    x1, _, x2, y2 = box
    edge = side_edge(cam, box)
    if y2 >= cam.cal.size[1] - CUT_PX:
        return PersonRange(None, None, "cut", edge)
    p = cam.pixel_to_floor((x1 + x2) / 2.0, y2)
    if p is None:
        return PersonRange(None, _ray_bearing(cam, (x1 + x2) / 2.0, y2), "sky", edge)
    pose = cam.pose
    dx, dy = p[0] - pose.x_m, p[1] - pose.y_m
    c, s = math.cos(pose.th_rad), math.sin(pose.th_rad)
    tx, ty = c * dx + s * dy, -s * dx + c * dy  # the tank's frame: x ahead, y left
    ax = tx - cam.cal.track_front_m  # from the front edge's middle, where the tape starts
    return PersonRange(math.hypot(ax, ty), math.degrees(math.atan2(ty, ax)), "", edge)


def _ray_bearing(cam: CameraModel, u: float, v: float) -> float | None:
    """The pixel's direction in the tank's frame (deg, + left), for a box with no floor point (§239)."""
    ray = cam.pixel_ray(u, v)
    if ray is None:
        return None
    th = cam.pose.th_rad
    c, s = math.cos(th), math.sin(th)
    return math.degrees(math.atan2(-s * ray[0] + c * ray[1], c * ray[0] + s * ray[1]))


def pick_person(ranges: Sequence[PersonRange]) -> PersonRange | None:
    """The person at the mark: the nearest ranged one, else any seen one (cut / sky), else None."""
    ranged = [r for r in ranges if r.dist_m is not None]
    if ranged:
        return min(ranged, key=lambda r: r.dist_m if r.dist_m is not None else math.inf)
    return ranges[0] if ranges else None


def moving_range(cams: tuple[CameraModel, CameraModel], box: tuple[float, ...]) -> PersonRange:
    """A box in a picture taken while the camera panned (design-notes §249): read through the camera at the
    move's start and at the reported pan, pessimistic - the nearer distance, the bearing nearest straight
    ahead (0 when the two lie either side), cut when either is cut."""
    a, b = (person_range(c, box) for c in cams)
    if a.reason == "cut" or b.reason == "cut":
        return a if a.reason == "cut" else b
    ds = [r.dist_m for r in (a, b) if r.dist_m is not None]
    bs = [r.bearing_deg for r in (a, b) if r.bearing_deg is not None]
    if len(bs) == 2 and bs[0] * bs[1] < 0.0:
        bearing: float | None = 0.0
    else:
        bearing = min(bs, key=abs) if bs else None
    near = a if a.dist_m is not None and (b.dist_m is None or a.dist_m <= b.dist_m) else b
    return PersonRange(min(ds) if ds else None, bearing, near.reason, b.edge)


def nearest_person(ranges: Sequence[PersonRange]) -> PersonRange | None:
    """The game's person (final review C1): a box cut by the picture's bottom is the nearest by definition
    (close, below the picture), then the nearest ranged one; a box above the horizon never hides either. P0's
    grading keeps `pick_person` (one person at the mark)."""
    cut = [r for r in ranges if r.reason == "cut"]
    if cut:
        return cut[0]
    ranged = [r for r in ranges if r.dist_m is not None]
    return min(ranged, key=lambda r: r.dist_m if r.dist_m is not None else math.inf) if ranged else None


def sigma_m(d: float) -> float:
    return SIGMA_NEAR_M if d <= 1.0 else SIGMA_FAR * d


@dataclass(frozen=True)
class PersonEst:
    """The game's estimate: d_m from the front edge, pessimistic (None: no distance); t_us the picture it
    rests on (its age is what the bridge's deadman reads, bridge LLD R34.9)."""

    seen: bool
    d_m: float | None
    bearing_deg: float
    coming: int
    sure: float
    t_us: int
    edge: int = 0  # the sighting's box at the picture's side edge (+1 left, -1 right): not on the wire
    pics: int = CONFIRM_PICS  # pictures with the person in the last PICS_US (§273); not counted: confirmed
    reason: str = ""  # the sighting's range: "" measured, "cut", "sky" - not on the wire (the close trace)

    def wire(self, now_us: int) -> dict[str, Any]:
        """The `person` message (bridge LLD R34.3)."""
        return {
            "t": "person",
            "seen": self.seen,
            "d_cm": -1 if self.d_m is None else min(1000, round(self.d_m * 100)),
            "bearing": max(-180, min(180, round(self.bearing_deg))),
            "coming": self.coming,
            "sure": round(max(0.0, min(1.0, self.sure)), 2),
            "age_ms": max(0, (now_us - self.t_us) // 1000),
            "pics": max(0, min(PICS_WIRE_MAX, self.pics)),
        }


class PersonWatch:
    """Each picture's person boxes into one estimate: the nearest person, the sonar when near and ahead, a
    median over 0.3 s, coming / going over 0.5 s, minus 2 sigma; last seen close and gone, it counts down to
    30 cm."""

    def __init__(self, front_m: float = 0.13) -> None:
        self.front_m = front_m  # the tank's centre to its front edge (Limits.body_front_m)
        self._spot: tuple[float, float] | None = None  # the last sighting's floor point (LLD §28.24)
        self._spots: deque[tuple[int, tuple[float, float]]] = deque()  # (t_us, spot) for the velocity (§33)
        self._raw: deque[tuple[int, float]] = deque()  # (t_us, raw distance) of the median window
        self._med: deque[tuple[int, float]] = deque()  # (t_us, median) for coming / going
        self._seen: PersonEst | None = None  # the last estimate with the person in sight
        self._last_us: int | None = None  # the newest picture's time
        self._ranged: tuple[int, float] | None = None  # (t_us, distance) of the last measured person (§239)
        self._pics: deque[int] = deque()  # the times of the pictures with a person, over PICS_US (§273)

    def update(
        self,
        boxes: Sequence[tuple[float, ...]],
        cam: CameraModel | tuple[CameraModel, CameraModel] | None,
        sonar_m: float | None,
        t_us: int,
        at: tuple[float, float, float] | None = None,
    ) -> PersonEst | None:
        """One picture's person boxes; `cam` a pair for a picture taken while the camera panned (§249); `at`
        the tank's pose: a sighting's floor point is kept for out-of-view estimates (LLD §28.24)."""
        if self._last_us is not None and t_us < self._last_us - RESTART_US:
            self._raw.clear()  # the old readings are from another clock (design-notes §238)
            self._med.clear()
            self._seen = None
            self._ranged = None
            self._spot = None
            self._spots.clear()
            self._pics.clear()
        self._last_us = t_us
        if cam is None:
            ranges: list[PersonRange] = []
        elif isinstance(cam, tuple):
            ranges = [moving_range(cam, b) for b in boxes]
        else:
            ranges = [person_range(cam, b) for b in boxes]
        r = nearest_person(ranges)
        if r is not None and r.dist_m is not None:
            self._ranged = (t_us, r.dist_m)
        r = self._or_sky(r, ranges, t_us)
        if r is None:
            return self.latest(t_us, at)
        d = r.dist_m if r.dist_m is not None else CUT_M
        bearing = r.bearing_deg if r.bearing_deg is not None else 0.0
        if (
            sonar_m is not None
            and 0.0 < sonar_m < SONAR_MAX_M
            and abs(bearing) <= SONAR_DEG
            and sonar_m >= d - SONAR_AGREE_M - 1e-9
        ):
            d = min(d, sonar_m)
        med = self._window(t_us, d)
        rep = max(0.0, med - 2.0 * sigma_m(med))
        sure = 0.9 if r.reason == "" else 0.6  # cut or sky: unsure
        coming = self._coming(t_us, med)
        self._seen = PersonEst(True, rep, bearing, coming, sure, t_us, r.edge, self._count(t_us), r.reason)
        self._spot = None if at is None else self._point(at, rep, bearing)
        if self._spot is not None:
            self._spots.append((t_us, self._spot))
            while t_us - self._spots[0][0] > VEL_US:
                self._spots.popleft()
        return self._seen

    def _count(self, t_us: int) -> int:
        """This sighting and the others within PICS_US (not "in a row": a flickering child still counts)."""
        self._pics.append(t_us)
        while t_us - self._pics[0] > PICS_US:
            self._pics.popleft()
        return len(self._pics)

    def _point(self, at: tuple[float, float, float], d: float, bearing_deg: float) -> tuple[float, float]:
        fx, fy = at[0] + self.front_m * math.cos(at[2]), at[1] + self.front_m * math.sin(at[2])
        a = at[2] + math.radians(bearing_deg)
        return fx + d * math.cos(a), fy + d * math.sin(a)

    def _or_sky(self, r: PersonRange | None, ranges: Sequence[PersonRange], t_us: int) -> PersonRange | None:
        """A box with no floor point is a person too (§239): at the last measured distance when at most
        SKY_HOLD_US old, else CUT_M; it wins when nearer (S2, unsure = nearer)."""
        sky = [x for x in ranges if x.reason == "sky" and x.bearing_deg is not None]
        if not sky:
            return r
        held = self._ranged is not None and t_us - self._ranged[0] <= SKY_HOLD_US
        d = self._ranged[1] if held and self._ranged is not None else CUT_M
        if r is not None and (r.dist_m if r.dist_m is not None else CUT_M) <= d:
            return r
        return PersonRange(d, sky[0].bearing_deg, "sky", sky[0].edge)

    @property
    def last_us(self) -> int | None:
        """The newest picture's time (with or without a person)."""
        return self._last_us

    def latest(self, now_us: int, at: tuple[float, float, float] | None = None) -> PersonEst | None:
        """The estimate now; unseen since the last sighting: its distance and direction (no countdown to
        caught - only sightings and touches catch, design-notes §248) - from the pose `at` to the sighting's
        floor point when both are known, so a turn is followed (LLD §28.24)."""
        s = self._seen
        if s is None:
            return None
        last = self._last_us if self._last_us is not None else s.t_us
        if last == s.t_us:
            return s
        gone_s = (now_us - s.t_us) / 1e6
        d, bearing = s.d_m, s.bearing_deg
        if at is not None and self._spot is not None:
            fx, fy = at[0] + self.front_m * math.cos(at[2]), at[1] + self.front_m * math.sin(at[2])
            d = math.dist((fx, fy), self._spot)
            a = math.degrees(math.atan2(self._spot[1] - fy, self._spot[0] - fx) - at[2])
            bearing = (a + 180.0) % 360.0 - 180.0
        return PersonEst(False, d, bearing, s.coming, max(0.0, s.sure - gone_s), last, pics=s.pics)

    def velocity(self, now_us: int) -> tuple[float, float] | None:
        """The person's floor velocity (m/s, the room's frame): a straight-line fit of their spots over the
        last VEL_US (AI engine LLD §33.2); None with fewer than VEL_MIN_SPOTS or spread over less than
        VEL_SPAN_US.
        The spots are pessimistic (§28.2), so a person coming reads at once and one going a little late."""
        pts = [(t, xy) for t, xy in self._spots if now_us - t <= VEL_US]
        if len(pts) < VEL_MIN_SPOTS or pts[-1][0] - pts[0][0] < VEL_SPAN_US:
            return None
        ts = [(t - pts[0][0]) / 1e6 for t, _ in pts]
        mt = sum(ts) / len(ts)
        var = sum((t - mt) ** 2 for t in ts)
        slope = [sum((t - mt) * xy[k] for t, (_, xy) in zip(ts, pts, strict=True)) / var for k in (0, 1)]
        return slope[0], slope[1]

    def _window(self, t_us: int, d: float) -> float:
        """The nearest over the 0.3 s window (final review I1: a median let a far parent hide a flickering
        near baby - unsure = nearer, S2)."""
        self._raw.append((t_us, d))
        while self._raw and t_us - self._raw[0][0] > WINDOW_US:
            self._raw.popleft()
        med = min(v for _, v in self._raw)
        self._med.append((t_us, med))
        while len(self._med) > 1 and t_us - self._med[1][0] >= COMING_US:
            self._med.popleft()
        return med

    def _coming(self, t_us: int, med: float) -> int:
        if not self._med or t_us - self._med[0][0] < COMING_US - WINDOW_US:
            return 0
        change = med - self._med[0][1]
        return 1 if change <= -COMING_M else (-1 if change >= COMING_M else 0)
