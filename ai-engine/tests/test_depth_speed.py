"""The seeing's speed (AI engine LLD §36, review P2.3): the same answers as before, sooner."""

from __future__ import annotations

import math
import time

import numpy as np
import pytest

from conqueror_ai.domain.camera import Calibration, CameraModel, FloatArray, undistorted_grid
from conqueror_ai.domain.depth import (  # pyright: ignore[reportPrivateUsage]
    MIN_R2,
    MIN_ROWS,
    DepthScaler,
    _fit,  # pyright: ignore[reportPrivateUsage]
    depth_tilt_deg,
)
from conqueror_ai.domain.types import Pose


def vga(k1: float = -0.05, tilt0: float = 0.7) -> Calibration:
    return Calibration(
        k=np.array([[365.0, 0.0, 320.0], [0.0, 365.0, 240.0], [0.0, 0.0, 1.0]]),
        dist=np.array([k1, 0.0, 0.0, 0.0, 0.0]),
        size=(640, 480),
        cam_height_m=0.178,
        cam_x_m=0.05,
        cam_y_m=0.0,
        track_front_m=0.10,
        tilt0_deg=tilt0,
    )


def old_depth_tilt_deg(cam: CameraModel, inv: FloatArray, offset_deg: float) -> float | None:
    """depth_tilt_deg as it was at 4101dcb, copied verbatim (the masked median)."""
    w = inv.shape[1]
    col = min(w - 1, max(0, round(float(cam.cal.k[0, 2]))))
    c0, c1 = w // 4, 3 * w // 4
    _, yn, good = undistorted_grid(cam.cal)
    rows = np.nonzero(cam.floor_mask()[:, col] & good[:, col])[0]
    seg = inv[rows, c0:c1]
    ok = np.isfinite(seg) & (seg > 0)
    enough = ok.sum(axis=1) >= (c1 - c0) // 2
    if int(enough.sum()) < MIN_ROWS:
        return None
    with np.errstate(invalid="ignore"):
        meds = np.nanmedian(np.where(ok, seg, np.nan)[enough], axis=1)
    x, y = yn[rows[enough], col], meds
    p, q, _ = _fit(x, y)
    res = y - (p * x + q)
    keep = np.abs(res) <= 3 * max(float(res.std()), 1e-12)
    if keep.sum() < MIN_ROWS:
        return None
    p, q, r2 = _fit(x[keep], y[keep])
    if p <= 0 or r2 < MIN_R2:
        return None
    return math.degrees(math.atan(-q / p)) - offset_deg


def old_floor_depths(cam: CameraModel) -> FloatArray:
    """CameraModel._floor_depths as it was at 4101dcb (with the camera's own pan and heading)."""
    xn, yn, good = undistorted_grid(cam.cal)
    right, down, fwd = cam.axes()
    rz = xn * right[2] + yn * down[2] + fwd[2]
    norm = np.sqrt(
        (xn * right[0] + yn * down[0] + fwd[0]) ** 2 + (xn * right[1] + yn * down[1] + fwd[1]) ** 2 + rz**2
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(good & (rz < -1e-9), -cam.cal.cam_height_m / rz * norm, np.inf)
    return out.astype(np.float64)


def floor_inv(cam: CameraModel, rng: np.random.Generator, noise: float) -> FloatArray:
    with np.errstate(divide="ignore", invalid="ignore"):
        z = old_floor_depths(cam) / np.sqrt(
            undistorted_grid(cam.cal)[0] ** 2 + undistorted_grid(cam.cal)[1] ** 2 + 1
        )
        inv = np.where(np.isfinite(z) & (z > 0), 1.7 / z + 0.05, 0.0)
    return inv + rng.normal(0.0, noise, inv.shape)


def varied_pictures() -> list[tuple[CameraModel, FloatArray]]:
    """Tilts, pans, headings, noise, holes (NaN, 0, negative), a box on the floor, a blank picture."""
    rng = np.random.default_rng(7)
    out: list[tuple[CameraModel, FloatArray]] = []
    for i, (tilt, pan, th, noise) in enumerate(
        [
            (-15.0, 0.0, 0.0, 0.0),
            (-15.0, 30.0, 1.1, 0.01),
            (-25.0, -60.0, -2.0, 0.02),
            (-8.0, 10.0, 0.4, 0.05),
        ]
    ):
        cal = vga(tilt0=0.7 + 0.3 * i)
        cam = CameraModel(cal, tilt_fix_deg=0.5 * i).for_frame(Pose(0, 0.2, -0.1, th, 0.0, 0.0), pan, tilt)
        inv = floor_inv(cam, rng, noise)
        if i >= 1:  # holes: every kind the old function filtered
            hole = rng.random(inv.shape)
            inv[hole < 0.1] = np.nan
            inv[(hole >= 0.1) & (hole < 0.15)] = 0.0
            inv[(hole >= 0.15) & (hole < 0.18)] = -1.0
            inv[(hole >= 0.18) & (hole < 0.2)] = np.inf
        if i == 2:  # a box: nearer than the floor in a block of rows
            inv[300:360, 250:400] *= 1.6
        out.append((cam, inv))
    cam = CameraModel(vga()).for_frame(Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0), 0.0, -15.0)
    out.append((cam, np.zeros((480, 640))))  # nothing to fit
    half = floor_inv(cam, rng, 0.01)
    half[:, ::2] = np.nan  # exactly half the columns: the "enough" edge, even counts
    out.append((cam, half))
    return out


@pytest.mark.parametrize("i", range(6))
def test_depth_tilt_is_the_same_as_before(i: int) -> None:
    cam, inv = varied_pictures()[i]
    old = old_depth_tilt_deg(cam, inv, 1.3)
    new = depth_tilt_deg(cam, inv, 1.3)
    if old is None:
        assert new is None
    else:
        assert new is not None and new == pytest.approx(old, abs=1e-9)


def test_the_varied_pictures_give_answers_too() -> None:
    answers = [old_depth_tilt_deg(c, inv, 0.0) for c, inv in varied_pictures()]
    assert sum(a is not None for a in answers) >= 4  # the comparison above is not all None == None


def test_the_floor_depth_does_not_depend_on_pan_or_heading() -> None:
    cal = vga()
    a = CameraModel(cal).for_frame(Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0), 0.0, -15.0)
    b = CameraModel(cal).for_frame(Pose(0, 1.0, 2.0, 2.3, 0.0, 0.0), 47.0, -15.0)
    da, db = a.expected_floor_depth(), b.expected_floor_depth()
    assert db is da  # one cache entry: the second pan is a hit
    fin = np.isfinite(old_floor_depths(b))
    assert np.array_equal(fin, np.isfinite(db))
    assert np.max(np.abs(old_floor_depths(b)[fin] - db[fin])) < 1e-9


def test_the_floor_depth_cache_keeps_the_most_used() -> None:
    cal = vga()

    def cam(tilt: float) -> CameraModel:
        return CameraModel(cal).for_frame(Pose(0, 0.0, 0.0, 0.0, 0.0, 0.0), 0.0, tilt)

    first = cam(-15.0).expected_floor_depth()
    for t in range(40):  # the driving tilt is asked again between other tilts: never evicted
        cam(-30.0 + t * 0.5).expected_floor_depth()
        assert cam(-15.0).expected_floor_depth() is first


def test_ray_norms_are_worked_out_once() -> None:
    cam = CameraModel(vga())
    assert cam.ray_norms() is cam.ray_norms()


def test_the_scaler_fits_the_same_as_before() -> None:
    cam, inv = varied_pictures()[1]
    s = DepthScaler().fit(cam, inv)
    # the old fit masked the whole picture, then thinned: the same pixels in the same order
    norms = np.where(
        undistorted_grid(cam.cal)[2],
        np.sqrt(undistorted_grid(cam.cal)[0] ** 2 + undistorted_grid(cam.cal)[1] ** 2 + 1),
        np.nan,
    )
    good = np.isfinite(inv) & (inv > 0)
    use = cam.floor_mask() & good & np.isfinite(norms)
    thin = np.zeros_like(use)
    thin[::3, ::3] = True
    use &= thin
    x = inv[use]
    y = norms[use] / old_floor_depths(cam)[use]
    a, c, _ = _fit(x, y)
    res = y - (a * x + c)
    keep = np.abs(res) <= 3 * max(float(res.std()), 1e-12)
    a, c, _ = _fit(x[keep], y[keep])
    assert s is not None and s.a == pytest.approx(a, rel=1e-9) and s.c == pytest.approx(c, rel=1e-9)
    assert s.n == int(keep.sum())


def test_depth_tilt_is_clearly_quicker() -> None:
    """Same picture, same machine, interleaved: robust to a loaded laptop (7.6 -> 2.8 ms at VGA, ~0.37x; the
    old code gives ~1.0x, so 0.7 is a generous margin)."""
    cam, inv = varied_pictures()[1]
    old_t: list[float] = []
    new_t: list[float] = []
    for _ in range(15):
        t = time.perf_counter()
        old_depth_tilt_deg(cam, inv, 0.0)
        old_t.append(time.perf_counter() - t)
        t = time.perf_counter()
        depth_tilt_deg(cam, inv, 0.0)
        new_t.append(time.perf_counter() - t)
    assert float(np.median(new_t)) <= 0.7 * float(np.median(old_t))
