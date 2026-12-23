"""What the picture models give, and how they fail (AI engine LLD §32.2): shared by the `Models` port
(app/models.py) and the model process (adapters/model_process.py)."""

from __future__ import annotations

from dataclasses import dataclass, field

from conqueror_ai.domain.camera import FloatArray
from conqueror_ai.domain.types import Detection


class ModelsDown(Exception):
    """No model result for this picture. failed: this picture's request failed (the child died or timed out) -
    the reader gets it as an error; otherwise the picture is just skipped (loading, restarting, down)."""

    def __init__(self, reason: str, failed: bool) -> None:
        super().__init__(reason)
        self.reason, self.failed = reason, failed


class ModelError(Exception):
    """A taught word's model that did not load: the teach fails, nothing changed."""


@dataclass(frozen=True)
class ModelOut:
    dets: list[Detection] = field(default_factory=list[Detection])
    inv: FloatArray | None = None  # the picture's size, as DepthFn gives it; None: depth not run
