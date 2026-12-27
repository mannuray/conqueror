"""Plan K4 final review I1: when the bridge ends a word (caught, held, STOP, deadman) the engine's word is
cancelled - /ai must still go back to ready, with no Why? lines and no stale notes for the ROOM tab."""

from __future__ import annotations

import asyncio

import pytest

from conqueror_ai.adapters.skill_link import SkillLink
from conqueror_ai.app.feed import FeedPublisher
from conqueror_ai.app.serve import ServeApp
from tests.fake_bridge import FakeBridge
from tests.test_feed_publisher import FakeServer
from tests.test_serve import NAMES, FakeModels, FakePerception, Maker, Scripted, Serving, msgs, until
from tests.test_world import world


@pytest.mark.parametrize(
    ("word", "why"), [("follow", "caught"), ("follow", "held"), ("wander", "stop"), ("wander", "deadman")]
)
async def test_a_word_the_bridge_ends_leaves_the_card_ready(word: str, why: str) -> None:
    b = FakeBridge()
    await b.start()
    p = FakePerception()
    link = SkillLink(f"ws://127.0.0.1:{b.ws_port}/ws", NAMES.wire())
    app = ServeApp(
        link, p, world(), NAMES, None, None, skills=Maker(lambda: Scripted(None)), models=FakeModels()
    )
    pub = FeedPublisher(FakeServer(), lambda: [])  # pyright: ignore[reportArgumentType]
    app.pages.publisher = pub
    app.words.publisher = pub
    stop = asyncio.Event()
    s = Serving(app, asyncio.create_task(app.run(stop)), stop, p)
    try:
        await until(lambda: app.state == "idle")
        await b.to_skill_server({"t": "game", "on": True})
        thing = "baby" if word == "follow" else ""
        await b.to_skill_server({"t": "skill_start", "id": 5, "skill": word, "thing": thing, "s": 10})
        await until(lambda: len(msgs(b, "skill_drive")) >= 3)
        assert pub.greeting()[0]["say"] != "Ready to play!"  # the word is on the card
        await b.to_skill_server({"t": "skill_end", "id": 5, "why": why})
        await until(lambda: app.state == "idle")
        await asyncio.sleep(0.2)
        status, why_msg = pub.greeting()[0], pub.greeting()[1]
        assert status["say"] == "Ready to play!"
        assert why_msg == {"t": "why", "lines": []}
    finally:
        await s.close()
        await b.stop()
