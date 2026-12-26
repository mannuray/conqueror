"""The picture board (Plan K2 Task 3, AI engine LLD §38.2): the one reader handshake the real and the sim
picture loops share - a picture finished since the reader's last call counts, an error is the reader's once,
the listeners hear a picture at once without waking the reader."""

from __future__ import annotations

import pytest

from conqueror_ai.app.picture_board import PictureBoard


async def test_a_picture_finished_since_the_last_call_counts() -> None:
    b = PictureBoard()
    b.post("turning")
    assert await b.next_picture(0.01) == "turning"
    assert b.done == 1


async def test_none_when_no_picture_comes_in_time() -> None:
    b = PictureBoard()
    b.post("used")
    await b.next_picture(0.01)
    assert await b.next_picture(0.02) is None  # the one before was read already


async def test_begin_drops_an_error_from_before_the_word() -> None:
    b = PictureBoard()
    b.post(RuntimeError("the model died"))
    b.begin()
    assert await b.next_picture(0.02) is None


async def test_begin_keeps_a_picture_since_for_the_first_call() -> None:
    b = PictureBoard()
    b.post("used")
    b.begin()
    assert await b.next_picture(0.01) == "used"


async def test_an_error_is_raised_once() -> None:
    b = PictureBoard()
    b.post(RuntimeError("the model died"))
    with pytest.raises(RuntimeError):
        await b.next_picture(0.01)
    assert await b.next_picture(0.02) is None


async def test_went_in_calls_the_listeners_without_waking_the_reader() -> None:
    """The game's person stream sends when the World took a picture, before seeing (review 2026-12-14 E-E9);
    the reader's picture is posted after seeing."""
    b = PictureBoard()
    heard: list[int] = []
    b.listen(lambda: heard.append(1))
    b.went_in()
    assert heard == [1]
    assert await b.next_picture(0.02) is None
    assert b.done == 0
