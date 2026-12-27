"""`cq-drive serve --sim` (AI engine LLD §31.4, Plan S1 Task 3): loopback only, a FIND in the open room ends
found with the lease kept alive, a box on the route never touched, a program's LOOK and the engine's camera
both reach the sim - the newest wins."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from conqueror_ai.app import serve, sim_serve
from conqueror_ai.app.sim_serve import build_sim, sim_host_ok
from conqueror_ai.domain.sim_world import ROOMS
from tests.fake_bridge import FakeBridge


@pytest.fixture
async def bridge() -> AsyncIterator[FakeBridge]:
    b = FakeBridge()
    await b.start()
    yield b
    await b.stop()


async def until(cond: Callable[[], bool], timeout_s: float) -> None:
    async with asyncio.timeout(timeout_s):
        while not cond():
            await asyncio.sleep(0.05)


def msgs(b: FakeBridge, kind: str) -> list[dict[str, Any]]:
    return [m for m in b.received if m.get("t") == kind]


def test_sim_host_ok() -> None:
    for h in ("127.0.0.1:8765", "localhost:1", "[::1]:8765", "::1", "127.0.0.1"):
        assert sim_host_ok(h), h
    for h in ("192.168.31.167:80", "192.168.31.167", "tank.lan"):
        assert not sim_host_ok(h), h
    # final review I1: the link's URL is ws://HOST/ws - judge the host websockets would dial, not the text
    for h in (
        "127.0.0.1:8080@example.com",
        "localhost@tank.lan",
        "127.0.0.1/x@tank.lan:80",
        "127.0.0.1:80#@x",
    ):
        assert not sim_host_ok(h), h


def test_sim_refuses_a_real_host(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_bridge(*a: object) -> None:
        raise AssertionError("a BridgeLink was built")

    monkeypatch.setattr("conqueror_ai.adapters.bridge_ws.BridgeLink", no_bridge)
    with pytest.raises(SystemExit, match="--sim needs a loopback host"):
        serve.main(["--sim", "open", "--host", "192.168.31.167"])
    with pytest.raises(SystemExit, match="--home"):
        serve.main(["--sim", "open", "--host", "127.0.0.1:1", "--home", "room2"])


@contextlib.asynccontextmanager
async def running(b: FakeBridge, room: str, start: int, thing: int | None) -> AsyncGenerator[sim_serve.Sim]:
    sim = build_sim(ROOMS / f"{room}.yaml", start, thing, 0, f"127.0.0.1:{b.ws_port}", None, 0)
    stop = asyncio.Event()
    task = asyncio.create_task(sim.app.run(stop))
    try:
        await until(lambda: sim.app.state == "idle", 10.0)
        yield sim
    finally:
        stop.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)


def gaps(b: FakeBridge, id: int) -> list[float]:
    at = [
        t
        for m, t in zip(b.received, b.received_at, strict=True)
        if m.get("t") == "skill_drive" and m["id"] == id
    ]
    return [b2 - a for a, b2 in itertools.pairwise(at)]


async def test_find_in_the_open_room_is_found(bridge: FakeBridge, capsys: pytest.CaptureFixture[str]) -> None:
    async with running(bridge, "open", 0, 0):
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_area", "run": 1, "r_m": 2.5})
        await bridge.to_skill_server({"t": "skill_start", "id": 4, "skill": "find", "thing": "ball"})
        await until(lambda: bool(msgs(bridge, "skill_done") or msgs(bridge, "skill_failed")), 60.0)
        assert msgs(bridge, "skill_done") == [{"t": "skill_done", "id": 4}], msgs(bridge, "skill_failed")
        assert max(gaps(bridge, 4)) <= 0.3  # the lease kept alive: no deadman
        assert msgs(bridge, "sim_telem")  # the runner's telemetry
    out = capsys.readouterr().out
    assert "sim: word 4 find result done touches 0" in out


async def test_a_box_on_the_route_is_never_touched(
    bridge: FakeBridge, capsys: pytest.CaptureFixture[str]
) -> None:
    async with running(bridge, "boxes", 1, None):
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_start", "id": 5, "skill": "wander", "s": 20})
        await until(lambda: bool(msgs(bridge, "skill_done") or msgs(bridge, "skill_failed")), 40.0)
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("sim: word 5"))
    assert " touches 0 " in line


async def test_look_while_a_word_moves_the_camera(bridge: FakeBridge) -> None:
    async with running(bridge, "open", 0, 0) as sim:
        await bridge.to_skill_server({"t": "sim_cam", "pan": 20, "tilt": -10})  # a program's LOOK
        await until(lambda: sim.world.camera() == (20.0, -10.0), 3.0)
        now = sim.clock()
        await sim.link.cam(-30.0, -15.0)  # then the engine's word turns it: the newest wins
        assert sim.world.camera() == (-30.0, -15.0)
        assert sim.world.step(now + 0.1).kind == "camera moving"


def test_sim_result_json(tmp_path: Path) -> None:
    sim_serve.write_result(tmp_path, {"word": 1, "skill": "find", "result": "done"})
    sim_serve.write_result(tmp_path, {"word": 2, "skill": "wander", "result": "done"})
    got = json.loads((tmp_path / "sim_result.json").read_text())
    assert [r["word"] for r in got] == [1, 2]


# ---- the sim from the EngineKit (Spec 14 item 1, LLD §37)
def test_the_sim_takes_the_kits_table_and_limits() -> None:
    from conqueror_ai.app.engine_kit import EngineKit

    kit = EngineKit.load()
    sim = build_sim(ROOMS / "open.yaml", 0, 0, 0, "127.0.0.1:9", None, 0)
    assert sim.link.table == kit.table
    assert sim.engine.lim == kit.lim
    assert sim.engine.map_run.depth is None and sim.engine.map_run.has_depth


def test_the_sim_says_a_bad_config_plainly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review Focus 4: a bad config file ends the sim with one plain line, not a traceback."""
    from conqueror_ai.app.engine_kit import EngineKit, KitError

    def bad(*_: object) -> EngineKit:
        raise KitError("x")

    async def never(sim: object) -> None:  # the config is read before the sim runs
        raise RuntimeError("the sim ran")

    monkeypatch.setattr(EngineKit, "load", bad)
    monkeypatch.setattr(sim_serve, "_with_totals", never)
    with pytest.raises(SystemExit) as e:
        serve.main(["--sim", "open", "--host", "127.0.0.1:1"])
    assert str(e.value) == "x"


def test_a_bug_in_the_middle_of_a_sim_keeps_its_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Final review I1: only a bad config is one plain line; a KeyError while the sim runs is not hidden."""

    async def bug(sim: object) -> None:
        raise KeyError("cell")

    monkeypatch.setattr(sim_serve, "_with_totals", bug)
    with pytest.raises(KeyError):
        serve.main(["--sim", "open", "--host", "127.0.0.1:1"])


# ---- a teach in the sim (Plan K2 Task 4)
async def test_a_teach_in_the_sim_completes() -> None:
    """The sim has no detector: its teach goes to a no-op and the words still change."""
    from conqueror_ai.app.engine_kit import EngineKit
    from conqueror_ai.domain.vocabulary import Vocabulary, Word

    sim = build_sim(ROOMS / "open.yaml", 0, 0, 0, "127.0.0.1:9", None, 0)
    sim.app.floor_of = lambda v: frozenset({"ball", "cup"})
    vocab = Vocabulary.of((*EngineKit.load().vocab.words, Word("cup", True, names=("mug",), measured=False)))
    await sim.app.apply_words(vocab, Path("/taught/model"))
    assert sim.app.names.resolve("mug") == "cup"


async def test_a_bridge_ended_word_is_in_the_result(bridge: FakeBridge, tmp_path: Path) -> None:
    """Plan K6 Review Focus 4: a word the bridge ends (STOP, the deadman, caught) is in result.json."""
    sim = build_sim(ROOMS / "open.yaml", 0, 0, 0, f"127.0.0.1:{bridge.ws_port}", tmp_path, 0)
    stop = asyncio.Event()
    task = asyncio.create_task(sim.app.run(stop))
    try:
        await until(lambda: sim.app.state == "idle", 10.0)
        await bridge.to_skill_server({"t": "skill_run", "run": 1})
        await bridge.to_skill_server({"t": "skill_start", "id": 6, "skill": "wander", "s": 20})
        await until(lambda: bool(msgs(bridge, "skill_drive")), 10.0)
        await bridge.to_skill_server({"t": "skill_end", "id": 6, "why": "stop"})
        res = tmp_path / "result.json"
        await until(lambda: res.exists() and "ended:stop" in res.read_text(), 10.0)
    finally:
        stop.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
    got = json.loads((tmp_path / "result.json").read_text())
    assert [w["result"] for w in got["words"] if w["word"] == 6] == ["ended:stop"]
    assert set(got["totals"]) == {"touches", "visited"}
