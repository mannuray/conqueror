"""`cq-objects`: the things in the room (AI engine LLD §15.6, §16) - phase 4 of the map. It only watches; it
never
drives. What spots things: YOLO-World asked for the words in config/vocabulary.yaml, and the colour ball
finder for
the balls in config/balls.yaml (§16); the camera at VGA.

    uv run cq-objects recordings/20261024-101500      # replay: every picture, in order; prints what was found
    uv run cq-objects --live                          # the tank: the live view (picture + boxes, the plan)

With the depth model (models/DepthAnythingV2SmallF16.mlpackage, AI engine LLD §18) it also finds the camera's
real tilt, and shows the depth picture and every point's height; --no-depth leaves it out.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from conqueror_ai.adapters import calibration_store
from conqueror_ai.adapters.jpeg import decode
from conqueror_ai.adapters.map_config import load_map_config
from conqueror_ai.adapters.model_process import Loaded, ModelSpec
from conqueror_ai.adapters.session import replay
from conqueror_ai.app.paths import (
    BALLS,
    CALIBRATION,
    DEFAULT_HOST,
    DEPTH_MODEL,
    MAP_CONFIG,
    MODEL,
    MODELS,
    TAUGHT,
    VGA,
    VOCABULARY,
)
from conqueror_ai.domain.balls import BallColour, find_balls
from conqueror_ai.domain.camera import Calibration, CameraModel, FloatArray
from conqueror_ai.domain.depth import MapConfig, Seeing, Seen
from conqueror_ai.domain.detectors import MultiDetector
from conqueror_ai.domain.objects import MAYBE_SCORE, Detector, ObjectPipeline
from conqueror_ai.domain.see import DepthFn, camera_of, depth_due, see
from conqueror_ai.domain.telemetry import parse_td
from conqueror_ai.domain.types import ObjectEstimate
from conqueror_ai.domain.vocabulary import Vocabulary

__all__ = [  # kept here for the tools and tests that import them from cq-objects (review S-E5 moved them)
    "BALLS",
    "CALIBRATION",
    "DEFAULT_HOST",
    "DEPTH_MODEL",
    "MAP_CONFIG",
    "MODEL",
    "TAUGHT",
    "VGA",
    "DepthFn",
    "camera_of",
    "decode",
    "depth_due",
    "see",
]


@dataclass
class Thing:
    """What the replay says about one thing it found."""

    cls: str
    first_us: int
    last_us: int
    x_m: float
    y_m: float
    sigma_m: float


@dataclass
class ReplayResult:
    things: dict[int, Thing] = field(default_factory=lambda: dict[int, Thing]())
    used: int = 0
    skips: dict[str, int] = field(default_factory=lambda: dict[str, int]())
    start_us: int | None = None
    depth: bool = False
    angle_fixes: list[float] = field(default_factory=lambda: list[float]())  # trusted fixes, per estimate
    estimates: int = 0  # pictures that gave a tilt from depth
    trusted: int = 0
    seconds: float = 0.0  # laptop time spent on the pictures


def load_depth(path: Path) -> DepthFn | None:
    """The depth model, or None (said plainly) when its file is missing: everything runs without depth."""
    if not path.exists():
        print(f"no depth model at {path} - running without depth (copy it from tools/measure/models/da2s)")
        return None
    from conqueror_ai.adapters.depth_coreml import DepthCoreml

    try:
        model = DepthCoreml(path)
    except Exception as e:  # a broken file or a CoreML error: say it, and go on without depth
        print(f"the depth model at {path} didn't load ({e}) - running without depth")
        return None
    return lambda rgb: model.infer(rgb).astype(np.float64)


async def see_off_loop(
    seeing: Seeing, p: ObjectPipeline, cam: CameraModel, inv: FloatArray, t_us: int, full: bool = True
) -> Seen:
    """see() in a worker thread, so telemetry keeps flowing (final review C1); the fix is set back here."""
    seen = await asyncio.to_thread(seeing.see if full else seeing.angle_only, cam, inv, t_us)
    p.set_tilt_fix(seen.fix.tilt_fix_deg)
    return seen


def _note_angle(res: ReplayResult, seen: Seen) -> None:
    if seen.fix.fresh:
        res.estimates += 1
        if seen.fix.trusted:
            res.trusted += 1
            res.angle_fixes.append(seen.fix.tilt_fix_deg)


def _note(res: ReplayResult, objs: list[ObjectEstimate]) -> None:
    for o in objs:
        res.things[o.oid] = Thing(o.cls, o.first_seen_us, o.last_seen_us, o.x_m, o.y_m, o.sigma_m)


def run_replay(
    folder: Path,
    cal: Calibration,
    det: Detector,
    floor_classes: frozenset[str],
    depth: DepthFn | None = None,
    cfg: MapConfig | None = None,
) -> ReplayResult:
    """Every recorded picture, in order, through the detector and the list (the same answer every time); with
    depth, each used picture also through Seeing (the tilt fix)."""
    p = ObjectPipeline(cal, floor_classes)
    res = ReplayResult(depth=depth is not None)
    seeing = Seeing(cfg or MapConfig())
    every = (cfg or MapConfig()).depth.every_n
    t0 = time.monotonic()
    for e in replay(folder):
        if e.text is not None:
            m = json.loads(e.text)
            if m.get("t") == "calib" and isinstance(m.get("counts_per_m"), int):
                p.on_calib(int(m["counts_per_m"]))
                continue
            s = parse_td(m)
            if s is not None:
                if res.start_us is None:
                    res.start_us = s.bus_us
                p.on_telem(s)
        elif e.frame is not None:
            rgb = decode(e.frame)
            if rgb is None:
                continue
            cam = p.camera_at(e.frame.cap_us)
            dets = det.detect(rgb, camera_of(cam))
            cam = p.on_frame(e.frame, (rgb.shape[1], rgb.shape[0]), dets, cam)
            if not isinstance(cam, str):
                res.used += 1
                _note(res, p.objects())
                if depth is not None and depth_due(res.used, every):
                    _note_angle(res, see(seeing, p, cam, depth(rgb), e.frame.cap_us))
    res.skips = p.skips()
    res.seconds = time.monotonic() - t0
    return res


def report(res: ReplayResult) -> str:
    t0 = res.start_us or 0
    lines = [f"{res.used} pictures used" + (f"; skipped: {res.skips}" if res.skips else "")]
    if res.depth:
        if res.angle_fixes:
            med = float(np.median(res.angle_fixes))
            lines.append(f"camera angle: fix {med:+.1f} deg, trusted {res.trusted}/{res.estimates} estimates")
        else:
            lines.append(
                f"camera angle: no estimate ({res.estimates} untrusted)"
                if res.estimates
                else "camera angle: no estimate"
            )
        if res.seconds > 0:
            lines.append(f"laptop: {res.used / res.seconds:.1f} pictures/s with depth")
    if not res.things:
        lines.append("nothing found")
    for oid, th in sorted(res.things.items()):
        lines.append(
            f"#{oid} {th.cls}: seen {(th.first_us - t0) / 1e6:.1f}-{(th.last_us - t0) / 1e6:.1f} s, "
            f"last at x {th.x_m * 100:.0f} cm, y {th.y_m * 100:.0f} cm (+-{th.sigma_m * 100:.0f} cm), "
            f"{math.hypot(th.x_m, th.y_m) * 100:.0f} cm from the start"
        )
    return "\n".join(lines)


async def run_live(
    host: str,
    cal: Calibration,
    model: Path,
    vocab: Vocabulary,
    balls: Path,
    depth_model: Path | None = None,
    cfg: MapConfig | None = None,
) -> None:
    """The tank through Perception (LLD §19.5): telemetry and the newest picture; the detector and the depth
    model in their own process (LLD §32; latest picture wins); boxes, depth, marks, the angle and the plan to
    the view."""
    from conqueror_ai.adapters.bridge_ws import BridgeLink
    from conqueror_ai.adapters.mjpeg_source import MjpegSource
    from conqueror_ai.adapters.rerun_view import RerunView
    from conqueror_ai.app.models import start_models
    from conqueror_ai.app.perception import Perception
    from conqueror_ai.app.world import World
    from conqueror_ai.domain.drive.limits import Limits

    view = RerunView(spawn=True)
    models = await start_models(model, vocab, balls, depth_model)
    floor = floor_classes(vocab, balls)
    world = World(cal, cfg or MapConfig(), None, floor, {}, Limits(), None, depth_elsewhere=models.has_depth)
    p = Perception(BridgeLink(host), MjpegSource(host), world, models, None)
    stop = asyncio.Event()
    p.start(stop)
    try:
        while not stop.is_set():
            if (failed := p.failure()) is not None:  # a helper that stops with an error ends the run, plainly
                print(f"stopped: failed - {failed}")
                break
            used = await p.next_picture(1.0)
            f = world.last_frame
            if used is None or f is None:
                continue
            view.frame(f, None)
            view.detections(f, p.last_dets)
            seen = p.last_seen
            if seen is not None:
                view.depth(f, None if seen.scaled is None else seen.scaled.range_m / seen.cam.ray_norms())
                view.marks(f.cap_us, seen.marks)
                view.angle(f.cap_us, seen.fix)
            pl = world.map_run.p
            view.plan(f.cap_us, pl.pose(), pl.objects(), used if isinstance(used, str) else None)
    finally:
        stop.set()
        await p.close()
        await models.close()


def detector_words() -> tuple[Path, Vocabulary]:
    """The detector model and its vocabulary - the measured words, and the taught ones when the taught model
    was made with exactly them (§22.4). One choice for cq-drive and cq-drive serve."""
    from conqueror_ai.adapters.taught_words import pick_words

    return pick_words(VOCABULARY, MODELS, TAUGHT)


def detectors(model: Path, vocab: Vocabulary, balls_path: Path) -> tuple[Detector, frozenset[str]]:
    """YOLO-World and the colour ball finder as one detector, and the classes the floor trick places (§16)."""
    from conqueror_ai.adapters.detector_config import load_balls
    from conqueror_ai.adapters.yolo_world import YoloWorld

    world = YoloWorld(model, vocab, MAYBE_SCORE)
    balls: list[BallColour] = load_balls(balls_path)
    multi = MultiDetector([world.detect, lambda rgb, cam: find_balls(rgb, balls, cam)])
    return multi, floor_classes(vocab, balls_path)


def floor_classes(vocab: Vocabulary, balls_path: Path) -> frozenset[str]:
    """The classes the floor trick places (§16): the vocabulary's floor words and every ball colour - no model
    loaded (the teach computes them in the engine while the child loads the model, LLD §32.4)."""
    from conqueror_ai.adapters.detector_config import load_balls

    return vocab.floor_classes | frozenset(f"ball:{b.name}" for b in load_balls(balls_path))


def load_models(spec: ModelSpec) -> Loaded:
    """The model process's real models (AI engine LLD §32.2): today's detector and the depth model's raw
    output; a depth model that is missing or does not load is said, and left out, as `load_depth` does."""
    det = None if spec.model is None else detectors(spec.model, spec.vocab, spec.balls)[0]
    if spec.depth_model is None:
        return det, None
    if not spec.depth_model.exists():
        print(f"no depth model at {spec.depth_model} - running without depth")
        return det, None
    from conqueror_ai.adapters.depth_coreml import DepthCoreml

    try:
        return det, DepthCoreml(spec.depth_model).infer_raw
    except Exception as e:  # a broken file or a CoreML error
        print(f"the depth model at {spec.depth_model} didn't load ({e}) - running without depth")
        return det, None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path, nargs="?")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--calibration", type=Path, default=CALIBRATION)
    ap.add_argument("--model", type=Path, default=MODEL)
    ap.add_argument("--vocabulary", type=Path, default=VOCABULARY)
    ap.add_argument("--balls", type=Path, default=BALLS)
    ap.add_argument("--depth-model", type=Path, default=DEPTH_MODEL)
    ap.add_argument("--no-depth", action="store_true", help="leave the depth model out")
    a = ap.parse_args()
    if a.live == (a.folder is not None):
        raise SystemExit("give a recording folder, or --live")
    try:
        cal = calibration_store.load(a.calibration, VGA)
        from conqueror_ai.adapters.detector_config import load_vocabulary

        vocab = load_vocabulary(a.vocabulary)
        cfg = load_map_config(MAP_CONFIG)
    except (FileNotFoundError, ValueError, KeyError) as err:
        raise SystemExit(str(err)) from None
    if a.live:  # the models in their own process (LLD §32)
        try:
            with contextlib.suppress(KeyboardInterrupt):
                asyncio.run(
                    run_live(a.host, cal, a.model, vocab, a.balls, None if a.no_depth else a.depth_model, cfg)
                )
        except RuntimeError as err:  # models that won't load: said plainly
            raise SystemExit(str(err)) from None
        return
    try:
        det, floor = detectors(a.model, vocab, a.balls)
    except (FileNotFoundError, ValueError, KeyError) as err:
        raise SystemExit(str(err)) from None
    depth = None if a.no_depth else load_depth(a.depth_model)
    print(report(run_replay(a.folder, cal, det, floor, depth, cfg)))


if __name__ == "__main__":
    main()
