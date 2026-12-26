"""HomeKeeper.finish (review 2026-12-24): a save in flight that fails with anything is said, never dropped."""

from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest

from conqueror_ai.app.home import HomeKeeper
from conqueror_ai.app.tick_gate import TickGate


async def test_a_failed_save_in_flight_is_printed(capsys: pytest.CaptureFixture[str]) -> None:
    async def broken() -> None:
        raise RuntimeError("disk said no")

    k = HomeKeeper("room", None, cast(Any, None), TickGate(), lambda: False)
    k._task = asyncio.get_running_loop().create_task(broken())  # pyright: ignore[reportPrivateUsage]
    await k.finish()
    assert "disk said no" in capsys.readouterr().out
