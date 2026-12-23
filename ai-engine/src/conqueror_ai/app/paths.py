"""Where the engine's files are (review 2026-12-14 S-E5): the config, the models, the taught words, the homes,
and the tank's default address - one place for every tool."""

from __future__ import annotations

from pathlib import Path

ENGINE = Path(__file__).resolve().parents[3]
CALIBRATION = ENGINE / "config" / "calibration.yaml"
MODELS = ENGINE / "models"
MODEL = MODELS / "yoloworld-s-640.mlpackage"
TAUGHT = ENGINE / "taught"  # words taught from the /ai page (git-ignored, AI engine LLD §22.4)
VOCABULARY = ENGINE / "config" / "vocabulary.yaml"
BALLS = ENGINE / "config" / "balls.yaml"
MAP_CONFIG = ENGINE / "config" / "map.yaml"
DRIVE = ENGINE / "config" / "drive.yaml"
TALK_CONFIG = ENGINE / "config" / "talk.yaml"  # Talk to it (Spec 13, AI engine LLD §34.5)
DEPTH_MODEL = MODELS / "DepthAnythingV2SmallF16.mlpackage"
HOMES = ENGINE / "homes"  # git-ignored: each home's map and things (Plan Z8)
VGA = (640, 480)
DEFAULT_HOST = "192.168.31.167"
