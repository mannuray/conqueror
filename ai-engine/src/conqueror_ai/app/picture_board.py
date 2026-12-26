"""The picture board (Plan K2, AI engine LLD §38.2): how a picture loop hands its pictures to one reader (the
skill runner), shared by the tank's loop (Perception) and the sim's (SimPerception). Two events stay apart:
`went_in` when the World took a picture (the listeners - the game's person stream - hear it at once, before
seeing), `post` when the picture is finished (after seeing: the reader's)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from conqueror_ai.domain.camera import CameraModel

# the camera when the map used it, why it was skipped, or why it failed
Posted = CameraModel | str | Exception


class PictureBoard:
    def __init__(self) -> None:
        self._listeners: list[Callable[[], None]] = []
        self._done = 0  # pictures finished (decoded: used or skipped) ...
        self._read = 0  # ... of them the reader has had
        self._newest: Posted | None = None
        self._new = asyncio.Event()

    @property
    def done(self) -> int:
        return self._done

    def listen(self, fn: Callable[[], None]) -> None:
        """fn() right after each picture went into the World, before seeing (review 2026-12-14 E-E9). Called
        on the event loop; it must not block."""
        self._listeners.append(fn)

    def went_in(self) -> None:
        for fn in self._listeners:
            fn()

    def post(self, used: Posted) -> None:
        """A picture finished: the reader's next one."""
        self._done, self._newest = self._done + 1, used
        self._new.set()

    def begin(self) -> None:
        """A reader (a word) starts: an error from a picture before it is not its error (it was said - review
        2026-12-15). A picture since still counts for its first call."""
        if isinstance(self._newest, Exception):
            self._read = self._done

    async def next_picture(self, timeout_s: float) -> CameraModel | str | None:
        """The next picture, in the World already (one reader: a picture finished since its last call counts):
        its camera when the map used it, the reason when skipped, None when none came within `timeout_s`; a
        picture that failed raises its error, once."""
        if self._done == self._read:
            self._new.clear()
            try:
                await asyncio.wait_for(self._new.wait(), timeout_s)
            except TimeoutError:
                return None
        self._read, newest = self._done, self._newest
        if isinstance(newest, Exception):
            raise newest
        return newest
