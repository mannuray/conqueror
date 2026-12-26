"""The skill server's side of the /ai pages and the word list (AI engine LLD §22-§23; review 2026-12-14
S-E3: out of ServeApp): the feed server and its publisher, the ROOM tab, names on the map, teach a word,
and everything a new word list touches (the detector, the names, the floor words, the things lists)."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast

from conqueror_ai.adapters.feed_server import FeedServer
from conqueror_ai.adapters.skill_link import SkillLink
from conqueror_ai.app.asker import quietly
from conqueror_ai.app.feed import FeedPublisher, Telemetry
from conqueror_ai.app.room_feed import RoomFeed, RoomWorld
from conqueror_ai.app.talk import Talk
from conqueror_ai.app.teach import Reply, Teacher
from conqueror_ai.app.world import World
from conqueror_ai.domain.names import Names
from conqueror_ai.domain.places import Places
from conqueror_ai.domain.vocabulary import Vocabulary

FloorOf = Callable[[Vocabulary], frozenset[str]]  # a word list -> the classes the floor trick places


class Detecting(Protocol):
    """The picture models as a new word list uses them (LLD §32.4; the sim's do nothing)."""

    async def prepare(self, model: Path, vocab: Vocabulary) -> None: ...

    async def switch(self) -> None: ...

    async def discard(self) -> None: ...


class PageHub:
    def __init__(
        self,
        link: SkillLink,
        world: World,
        names: Names,
        detecting: Detecting,
        feed: tuple[FeedServer, FeedPublisher] | None = None,
    ) -> None:
        """names: the session's names (a taught word replaces them, `names`). feed: the /ai pages' AI feed
        and its publisher (§22; None: --page-port 0)."""
        self.link, self.world, self.names, self.detecting = link, world, names, detecting
        self.server, self.publisher = feed if feed is not None else (None, None)
        self.teacher: Teacher | None = None  # set by the composition root: it calls back into this hub
        self.floor_of: FloorOf | None = None  # a word list's floor classes (§22.4), no model loaded
        self.ball_names: list[str] = []  # the names of the word "ball" (balls.yaml), kept when names change
        self._teaching: set[asyncio.Task[None]] = set()
        self.talk: Talk | None = (
            None  # asks from the /logo pages (Spec 13, LLD §34); set by the composition root
        )

    def learning(self) -> bool:
        return self.teacher is not None and self.teacher.learning is not None

    def tasks(
        self,
        stop: asyncio.Event,
        telemetry: Telemetry,
        room_world: Callable[[], RoomWorld],
        places: Places,
        home: str | None,
        busy: Callable[[], bool],
    ) -> list[asyncio.Task[None]]:
        """The /ai pages' feed server, the status publisher (§22.1) and the pages' requests, until `stop`.
        busy: a word runs (a teach waits for none)."""
        if self.server is None or self.publisher is None:
            return []
        self.publisher.set_room(RoomFeed(self.server, room_world, places, home))
        server = asyncio.create_task(self.server.run(stop))
        server.add_done_callback(_said_if_failed)
        return [
            server,
            asyncio.create_task(self.publisher.run(stop, telemetry)),
            asyncio.create_task(self._requests(busy)),
        ]

    async def _requests(self, busy: Callable[[], bool]) -> None:
        """The pages' requests: teach a word (§22.4), each in its own task so the reading goes on."""
        if self.server is None:
            return
        try:
            async for page, msg in self.server.requests():
                if msg.get("t") == "teach":
                    task = asyncio.create_task(self._on_teach(page, msg, busy()))
                    self._teaching.add(task)
                    task.add_done_callback(self._teaching.discard)
                elif msg.get("t") in ("name", "unname"):  # names on the map (LLD §23.3)
                    room = None if self.publisher is None else self.publisher.room
                    if room is not None:
                        self.server.reply(page, room.on_name(msg))
                elif self.talk is not None:  # ask / fix / start_over / a page closed (LLD §34.3)
                    try:
                        self.talk.on_message(page, msg)
                    except Exception as e:  # one bad page message never ends this loop (final review I3)
                        print(f"talk: a page message was refused: {type(e).__name__}: {e}")
        finally:
            if self.talk is not None:
                await self.talk.close()
            for task in list(self._teaching):  # Ctrl-C: the teach takes its word out again
                task.cancel()
            await asyncio.gather(*self._teaching, return_exceptions=True)

    async def _on_teach(self, page: int, msg: dict[str, Any], busy: bool) -> None:
        word, names = msg.get("word"), cast("object", msg.get("names") or [])
        if self.teacher is None or not isinstance(word, str) or not isinstance(names, list):
            reply = Reply(False, "I can't learn words here.")
        else:
            reply = await self.teacher.teach(
                word,
                [str(n) for n in cast("list[Any]", names)],
                lambda n: self.names.resolve(n) is not None,
                busy=busy,
            )
        if self.server is not None:
            self.server.reply(page, {"t": "rep", "id": msg.get("id"), "ok": reply.ok, "msg": reply.msg})

    async def on_learning(self, word: str | None) -> None:
        """Around a teach: the pages see it, the bridge gives 7056 for AI words meanwhile."""
        if self.publisher is not None:
            self.publisher.learning(word)
        await quietly(self.link.learning(word is not None))

    async def apply_words(self, vocab: Vocabulary, model: Path) -> None:
        """Everything a word list touches (§22.4): the detector (swapped between two pictures), the names,
        the floor words, the things list the bridge checks (sent again on every reconnect) and the pages'."""
        if self.floor_of is None:
            raise RuntimeError("no floor classes")
        names = Names(vocab, self.ball_names)
        floor = self.floor_of(vocab)
        # the new detector loaded beside the old (LLD §32.4); ModelError: the teach fails, nothing changed
        await self.detecting.prepare(model, vocab)
        # the tank's list first: a refused list (ThingsRefused) fails the teach with nothing swapped
        # (review M7); a lost link is fine - a reconnect sends link.things
        try:
            with contextlib.suppress(ConnectionError):
                await self.link.set_things(names.wire())
        except BaseException:
            await self.detecting.discard()
            raise
        self.link.things = names.wire()
        await self.detecting.switch()
        self.names = names
        self.world.set_floor_classes(floor)
        if self.publisher is not None:
            self.publisher.set_things(self.names.page_list)


def _said_if_failed(task: asyncio.Task[None]) -> None:
    """The /ai pages' feed server ended with an error (port 8770 taken: another cq-drive serve) - said at once
    (final review M6); the words still work, only the /ai page has no AI feed."""
    if not task.cancelled() and task.exception() is not None:
        print(f"the AI feed for the /ai page could not start: {task.exception()} (try --page-port)")
