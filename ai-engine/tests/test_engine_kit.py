"""EngineKit: one place loads what the engine knows and builds its World (Spec 14 item 1, LLD §37)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from conqueror_ai.adapters.detector_config import load_ball_names, load_balls, load_vocabulary
from conqueror_ai.adapters.drive_config import load_drive
from conqueror_ai.adapters.taught_words import pick_words
from conqueror_ai.app.engine_kit import EngineKit, KitError, KitPaths, RunStart, floor_classes
from conqueror_ai.app.paths import BALLS, DRIVE, MODELS, TAUGHT, VOCABULARY
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.room_map import RoomMap


def test_the_kit_equals_the_loaders_one_by_one() -> None:
    kit = EngineKit.load()
    lim, table = load_drive(DRIVE)
    model, vocab = pick_words(VOCABULARY, MODELS, TAUGHT)
    assert (kit.lim, kit.table, kit.model) == (lim, table, model)
    assert kit.vocab == vocab
    assert kit.floor == floor_classes(vocab, BALLS)
    assert kit.sizes == {f"ball:{b.name}": b.size_cm for b in load_balls(BALLS) if b.size_cm is not None}
    assert kit.ball_names == load_ball_names(BALLS)
    assert kit.balls == BALLS
    assert kit.names().wire() == Names(vocab, load_ball_names(BALLS)).wire()


def test_world_with_depth_elsewhere() -> None:
    w = EngineKit.load().world(True)
    assert w.map_run.has_depth
    assert w.map_run.depth is None


def test_world_without_depth() -> None:
    assert not EngineKit.load().world(False).map_run.has_depth


def test_run_start_reaches_the_world() -> None:
    kit = EngineKit.load()
    room = RoomMap(kit.cfg.map)
    w = kit.world(True, RunStart(area_m=1.5, run_id="r1", room=room))
    assert (w.area_m, w.run_id) == (1.5, "r1")
    assert w.map_run.room is room


def test_the_world_carries_the_kits_limits_and_sizes() -> None:
    kit = EngineKit.load()
    w = kit.world(False)
    assert w.lim is kit.lim
    assert w.sizes == kit.sizes
    assert w.map_run.p.floor_classes() == kit.floor


def test_names_follow_the_vocab(tmp_path: Path) -> None:
    v = tmp_path / "v.yaml"
    v.write_text("words:\n  - word: dragon\n    names: [toy dragon]\n")
    kit = dataclasses.replace(EngineKit.load(), vocab=load_vocabulary(v))
    words = [str(r["word"]) for r in kit.names().wire()]
    assert "dragon" in words


def test_a_given_model_uses_its_own_vocabulary(tmp_path: Path) -> None:
    """cq-objects --model X --vocabulary Y: X with Y's words, not the picked taught words (Review Focus 3)."""
    v = tmp_path / "v.yaml"
    v.write_text("words:\n  - word: dragon\n    names: [toy dragon]\n")
    m = tmp_path / "m.mlpackage"
    kit = EngineKit.load(KitPaths(model=m, vocabulary=v))
    assert kit.model == m
    assert kit.vocab == load_vocabulary(v)


def test_a_missing_calibration_raises(tmp_path: Path) -> None:
    with pytest.raises(KitError, match=r"none\.yaml"):
        EngineKit.load(KitPaths(calibration=tmp_path / "none.yaml"))


def test_a_calibration_of_another_size_raises(tmp_path: Path) -> None:
    """Review Focus 4 with a real file: a calibration made for another picture size."""
    from conqueror_ai.app.paths import CALIBRATION

    c = tmp_path / "cal.yaml"
    c.write_text(CALIBRATION.read_text().replace("- 320", "- 400", 1))
    with pytest.raises(KitError):
        EngineKit.load(KitPaths(calibration=c))


def test_an_unknown_drive_key_raises(tmp_path: Path) -> None:
    d = tmp_path / "drive.yaml"
    d.write_text("limits:\n  turbo: 9\n")
    with pytest.raises(KitError, match="turbo"):
        EngineKit.load(KitPaths(drive=d))


def test_the_test_kit_builds_a_world() -> None:
    from conqueror_ai.domain.drive.limits import Limits
    from tests.kit import make_kit

    assert make_kit().world(True).map_run.has_depth
    assert make_kit(lim=Limits(v_cap_cms=10.0)).world(False).lim.v_cap_cms == 10.0


def test_world_is_built_only_in_the_kit() -> None:
    """Spec 14 item 1: one place builds the engine's World."""
    import re

    src = Path(__file__).resolve().parents[1] / "src" / "conqueror_ai"
    hits = [p for p in src.rglob("*.py") if re.search(r"(?<![A-Za-z_])World\(", p.read_text())]
    assert [p.relative_to(src).as_posix() for p in hits] == ["app/engine_kit.py"]
