"""The cost map's settings (AI engine LLD §18.13.8, `config/map.yaml` `cost:`): the type lives with the other
settings types in `domain/config_types.py` (review S-E8); still importable from here."""

from __future__ import annotations

from conqueror_ai.domain.config_types import CostSettings

__all__ = ["CostSettings"]
