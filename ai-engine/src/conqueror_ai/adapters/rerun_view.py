"""The live view (AI engine LLD §4 LiveView): the camera picture and the telemetry in the Rerun viewer, on the
bridge's clock. Also writes a `.rrd` when given a path (open it later with `rerun file.rrd`)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rerun as rr
from numpy.typing import NDArray

from conqueror_ai.domain.camera import FloatArray
from conqueror_ai.domain.depth import AngleFix, Marks
from conqueror_ai.domain.drive.notes import SkillNotes
from conqueror_ai.domain.drive.skill import SkillInput, SkillOut
from conqueror_ai.domain.map_view import map_image, skill_image
from conqueror_ai.domain.room_map import MapSnapshot
from conqueror_ai.domain.types import Detection, Frame, ObjectEstimate, Pose, TelemSample


class RerunView:
    def __init__(self, spawn: bool = True, save: Path | None = None) -> None:
        rr.init("conqueror-ai", spawn=spawn)
        if save is not None:
            rr.save(str(save))

    def telemetry(self, s: TelemSample) -> None:
        rr.set_time("bridge", duration=s.bus_us / 1e6)
        rr.log("tank/heading_deg", rr.Scalars(s.yaw_deg))
        rr.log("tank/turn_rate_dps", rr.Scalars(s.rate_dps))
        rr.log("tank/encoders", rr.Scalars([float(s.enc_l), float(s.enc_r)]))
        if s.dist_mm is not None:
            rr.log("tank/ultrasonic_cm", rr.Scalars(s.dist_mm / 10.0))

    def frame(self, f: Frame, age_s: float | None) -> None:
        rr.set_time("bridge", duration=f.cap_us / 1e6)
        rr.log("camera/image", rr.EncodedImage(contents=f.jpeg, media_type="image/jpeg"))
        if age_s is not None:
            rr.log("camera/age_on_arrival_ms", rr.Scalars(age_s * 1000.0))

    def detections(self, f: Frame, dets: list[Detection]) -> None:
        """The detector's boxes over the picture (AI engine LLD §15.6)."""
        rr.set_time("bridge", duration=f.cap_us / 1e6)
        rr.log(
            "camera/image/boxes",
            rr.Boxes2D(
                array=[list(d.box) for d in dets],
                array_format=rr.Box2DFormat.XYXY,
                labels=[f"{d.cls} {d.score:.2f}" for d in dets],
            ),
        )

    def plan(self, t_us: int, pose: Pose | None, objs: list[ObjectEstimate], skipped: str | None) -> None:
        """The room from above: the tank and the things (seen: solid, remembered: faded); y left is up."""
        rr.set_time("bridge", duration=t_us / 1e6)
        if pose is not None:
            rr.log("plan/tank", rr.Points2D([[pose.x_m, pose.y_m]], radii=0.08, colors=[[80, 160, 255]]))
        rr.log(
            "plan/things",
            rr.Points2D(
                [[o.x_m, o.y_m] for o in objs],
                radii=[max(0.05, o.sigma_m) for o in objs],
                colors=[[255, 200, 0] if o.state == "seen" else [120, 100, 40] for o in objs],
                labels=[f"#{o.oid} {o.cls}" for o in objs],
            ),
        )
        rr.log("plan/skipped", rr.TextLog(skipped or "used"))

    # ---- seeing (AI engine LLD §18)
    def depth(self, f: Frame, depth_m: FloatArray | None) -> None:
        """The depth picture in metres along the camera's axis (0 = unknown); None clears it (no floor)."""
        rr.set_time("bridge", duration=f.cap_us / 1e6)
        if depth_m is None:
            rr.log("camera/depth", rr.Clear(recursive=False))
            return
        range_m = depth_m
        rr.log(
            "camera/depth",
            rr.DepthImage(np.where(np.isfinite(range_m), range_m, 0.0).astype(np.float32), meter=1.0),
        )

    def marks(self, t_us: int, marks: Marks | None) -> None:
        """Every point by height, from above: floor grey, low red, high orange, above light blue; None (no
        floor to scale on) empties them, so old points don't stay."""
        rr.set_time("bridge", duration=t_us / 1e6)
        none = np.zeros((0, 2))
        for name, xy, colour in (
            ("floor", none if marks is None else marks.floor_xy, [150, 150, 150]),
            ("low", none if marks is None else marks.low_xy, [230, 40, 40]),
            ("high", none if marks is None else marks.high_xy, [255, 150, 0]),
            ("above", none if marks is None else marks.above_xy, [140, 200, 255]),
        ):
            rr.log(f"plan/{name}", rr.Points2D(xy, radii=0.02, colors=[colour]))

    def angle(self, t_us: int, fix: AngleFix) -> None:
        """The tilt fix (degrees) and whether it is trusted."""
        rr.set_time("bridge", duration=t_us / 1e6)
        rr.log("camera/tilt_fix_deg", rr.Scalars(fix.tilt_fix_deg))
        rr.log("camera/tilt_trusted", rr.Scalars(1.0 if fix.trusted else 0.0))

    def room_map(self, t_us: int, snap: MapSnapshot, seen_before: NDArray[np.bool_] | None = None) -> None:
        """The room map as a picture (AI engine LLD §18.5): red low, orange high, grey seen, black unseen, the
        tank white, floor an earlier home run saw dim blue-grey (Plan Z8); and whether it is stale."""
        rr.set_time("bridge", duration=t_us / 1e6)
        rr.log("map/image", rr.Image(map_image(snap, seen_before)))
        rr.log("map/stale", rr.Scalars(1.0 if snap.stale else 0.0))

    def skill(self, t_us: int, snap: MapSnapshot, notes: SkillNotes, state: str) -> None:
        """What the skill thinks, over the map (Plan Z8, LLD §20.7): route, candidates, looked-at floor."""
        rr.set_time("bridge", duration=t_us / 1e6)
        rr.log("map/skill", rr.Image(skill_image(snap, notes)))
        rr.log("skill/state", rr.TextLog(state))


class SkillView:
    """The runner's view (cq-drive --view, --replay --view): each tick the map and the skill's notes."""

    def __init__(self, view: RerunView) -> None:
        self.view = view

    def tick(self, now_s: float, inp: SkillInput, out: SkillOut, state: str, notes: SkillNotes) -> None:
        if inp.snap is not None:
            self.view.room_map(inp.snap.t_us, inp.snap)
            self.view.skill(inp.snap.t_us, inp.snap, notes, state)
