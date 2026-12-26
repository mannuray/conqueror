"""A test EngineKit (AI engine LLD §37): the tests' calibration and map settings, no config files read.
Named so pytest never collects it."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from conqueror_ai.adapters.detector_config import load_vocabulary
from conqueror_ai.adapters.drive_link import SPEED_TABLE
from conqueror_ai.app.engine_kit import EngineKit
from conqueror_ai.app.paths import BALLS, VOCABULARY
from conqueror_ai.domain.drive.limits import Limits
from tests.test_map_app import CFG
from tests.test_objects import CAL


def make_kit(**over: Any) -> EngineKit:
    """The kit with `over`'s fields replaced (dataclasses.replace)."""
    kit = EngineKit(
        CAL, CFG, Limits(), SPEED_TABLE, Path("none"), load_vocabulary(VOCABULARY), [], frozenset(), {}, BALLS
    )
    return dataclasses.replace(kit, **over)
