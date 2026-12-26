"""EngineKit: one place loads what the engine knows and builds its World (Spec 14 item 1, AI engine LLD §37).

`cq-drive serve`, the sim, `cq-drive find / wander / explore` and `cq-objects --live` each call
`EngineKit.load`, start their models (or the sim) from the kit and ask it for the `World`; they differ only in
their links. The kit holds start values: a teach changes the live names, floor words and detector through
`PageHub.apply_words`, never the kit.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from conqueror_ai.adapters import calibration_store
from conqueror_ai.adapters.detector_config import load_ball_names, load_balls, load_vocabulary
from conqueror_ai.adapters.drive_config import load_drive
from conqueror_ai.adapters.drive_link import SpeedTable
from conqueror_ai.adapters.map_config import load_map_config
from conqueror_ai.adapters.taught_words import pick_words
from conqueror_ai.app.paths import BALLS, CALIBRATION, DRIVE, MAP_CONFIG, MODELS, TAUGHT, VGA, VOCABULARY
from conqueror_ai.app.world import World
from conqueror_ai.domain.camera import Calibration
from conqueror_ai.domain.depth import MapConfig
from conqueror_ai.domain.drive.limits import Limits
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.room_map import RoomMap
from conqueror_ai.domain.vocabulary import Vocabulary


class KitError(Exception):
    """A config file that is missing or wrong: each root ends with this one line (LLD §37.4). Only the kit's
    loading raises it, so a bug later in a run keeps its traceback (final review I1)."""


@dataclass(frozen=True)
class KitPaths:
    """The files the kit reads. model: a given detector model, used with `vocabulary`'s words as they are
    (cq-objects --model); none: the measured or taught model, as `pick_words` chooses (§22.4)."""

    calibration: Path = CALIBRATION
    map_config: Path = MAP_CONFIG
    drive: Path = DRIVE
    balls: Path = BALLS
    vocabulary: Path = VOCABULARY
    models_dir: Path = MODELS
    taught: Path = TAUGHT
    model: Path | None = None


@dataclass(frozen=True)
class RunStart:
    """What one cq-drive run adds to its World: the thing it seeks, a home's map and things, the play area."""

    kind: Callable[[str], bool] | None = None
    room: RoomMap | None = None
    memory: ThingMemory | None = None
    area_m: float | None = None
    run_id: str = ""


@dataclass(frozen=True)
class EngineKit:
    """What the engine knows at start: calibration, map settings, limits, the words' speed table, the detector
    model and its words, the ball names, the floor classes and the balls' sizes."""

    cal: Calibration
    cfg: MapConfig
    lim: Limits
    table: SpeedTable
    model: Path
    vocab: Vocabulary
    ball_names: list[str]
    floor: frozenset[str]
    sizes: dict[str, float]
    balls: Path  # the ball file: the model process's colour finder reads it too

    @classmethod
    def load(cls, paths: KitPaths | None = None) -> EngineKit:
        """Every config file once. A missing or bad one raises KitError, saying which (each root ends with
        that one line)."""
        p = paths or KitPaths()
        try:
            return cls._read(p)
        except FileNotFoundError as e:
            raise KitError(f"{e.filename or e}: no such file") from None
        except KeyError as e:
            raise KitError(
                f"a config file has no {e.args[0]!r} (calibration, map, drive, balls or words)"
            ) from None
        except ValueError as e:
            raise KitError(str(e)) from None

    @classmethod
    def _read(cls, p: KitPaths) -> EngineKit:
        if p.model is None:
            model, vocab = pick_words(p.vocabulary, p.models_dir, p.taught)
        else:
            model, vocab = p.model, load_vocabulary(p.vocabulary)
        lim, table = load_drive(p.drive)
        sizes = {f"ball:{b.name}": b.size_cm for b in load_balls(p.balls) if b.size_cm is not None}
        return cls(
            calibration_store.load(p.calibration, VGA),
            load_map_config(p.map_config),
            lim,
            table,
            model,
            vocab,
            load_ball_names(p.balls),
            floor_classes(vocab, p.balls),
            sizes,
            p.balls,
        )

    def names(self) -> Names:
        """The words and names a child may write (LLD §21.4), from the kit's words."""
        return Names(self.vocab, self.ball_names)

    def world(self, has_depth: bool, start: RunStart | None = None) -> World:
        """The engine's World. Depth always comes from the model process or the sim (LLD §32), never a
        function handed in: has_depth says whether pictures get it."""
        s = start or RunStart()
        return World(
            self.cal,
            self.cfg,
            None,
            self.floor,
            self.sizes,
            self.lim,
            s.kind,
            room=s.room,
            memory=s.memory,
            area_m=s.area_m,
            run_id=s.run_id,
            depth_elsewhere=has_depth,
        )


def detector_words() -> tuple[Path, Vocabulary]:
    """The detector model and its vocabulary - the measured words, and the taught ones when the taught model
    was made with exactly them (§22.4). One choice for cq-drive and cq-drive serve."""
    return pick_words(VOCABULARY, MODELS, TAUGHT)


def floor_classes(vocab: Vocabulary, balls_path: Path) -> frozenset[str]:
    """The classes the floor trick places (§16): the vocabulary's floor words and every ball colour - no model
    loaded (the teach computes them in the engine while the child loads the model, LLD §32.4)."""
    return vocab.floor_classes | frozenset(f"ball:{b.name}" for b in load_balls(balls_path))
