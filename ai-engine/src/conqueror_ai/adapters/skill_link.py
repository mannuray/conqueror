"""The engine's WebSocket as the bridge's skill server (AI engine LLD §21.5, bridge LLD R26.2).

`hello ai-skills` (no things), then the things in `skill_things` parts; the bridge sends `skill_ask`,
`skill_start` and `skill_end`, the engine answers with `skill_answer`, `skill_drive`, `skill_done` and
`skill_failed`; with the engine words (LLD §29, bridge LLD R35.2) also `skill_run`, `skill_look` and
`skill_area`, list answers and `skill_done {ended, value}`. Pings keep the link alive (the bridge drops a
client silent for 3 s, design-notes §142).
The link never decides to drive: `LeaseDriver` does, and only while a `skill_start` lease is held."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from conqueror_ai.adapters.clock import now_s
from conqueror_ai.adapters.drive_link import SPEED_TABLE, SpeedTable, drive_msg
from conqueror_ai.adapters.page_proto import PROTO as PAGE_PROTO
from conqueror_ai.domain.drive.curves import Command
from conqueror_ai.generated.bridge_limits import SKILL_THING_BYTES, SKILL_THINGS_PARTS, WS_MESSAGE_BYTES

FRAME_MAX = WS_MESSAGE_BYTES - 10  # under the bridge's buffer (R26.2), a margin; list answers too (§29.4)
PARTS_MAX = SKILL_THINGS_PARTS  # skill_things' part / of, as the bridge takes them
THING_MAX_BYTES = SKILL_THING_BYTES  # skill_failed's thing, as the bridge bounds it
PING_S = 1.0
HELLO_WAIT_S = 3.0


class _Aborts(Protocol):
    def abort(self) -> None: ...


class LinkSocket(Protocol):
    """What the link uses of its socket: the bridge's websocket, or the sim's pipe to the laptop runner in
    virtual time (Plan K6, AI engine LLD §42.3)."""

    async def send(self, message: str) -> None: ...

    async def recv(self) -> str | bytes: ...

    async def close(self) -> None: ...

    def __aiter__(self) -> AsyncIterator[str | bytes]: ...

    @property
    def transport(self) -> _Aborts: ...


Connector = Callable[[], Awaitable[LinkSocket]]


class SkillBusy(Exception):
    """The bridge already has a skill server (`nack BUSY`)."""


class ThingsRefused(Exception):
    """The bridge refused the things list (`nack TOO_BIG` / `BAD_FIELD`); it keeps the list it had."""


Spot = tuple[float, float]  # a run-frame spot [x, y] in cm (x right, y ahead of the run's origin, LLD §29.2)
AnswerValue = bool | int | list[Any]


@dataclass(frozen=True)
class Ask:
    id: int
    q: str  # "see?", "howfar", "back_ok" (a game's backward move, bridge R34.2), or a map question (R35.2)
    thing: str  # "" when the question has none
    cm: int | None = None  # back_ok: how far back
    game: bool = False  # asked inside a game run: the person words answer (LLD §28.1)
    arc: bool = False  # back_ok for an ARC: not checked yet - always no (final review I3)
    run: int | None = None  # a map question's run (its frame); None for see? / howfar / back_ok
    at: Spot | None = None  # inarea? / free? / ruleout / missed: the spot


@dataclass(frozen=True)
class Start:
    id: int
    skill: str  # find, wander, explore, setxy, the moves (LLD §29.5), the game words
    thing: str | None
    seconds: float | None  # wander, follow, goto_for: "s"
    to: Spot | None  # setxy / goto / goto_near / goto_for: a run-frame spot
    run: int | None = None  # setxy and the moves: the run whose frame `to` / `at` are in
    place: str | None = None  # goto: a name on the map instead of `to`
    cm: float | None = None  # escape: how far (LLD §28.3); goto_near / approach: how near
    stop_cm: float | None = None  # follow: the follow distance (default 50, never under 50)
    deg: float | None = None  # spin
    pan: float | None = None  # lookstill: the camera's pan
    ms: float | None = None  # lookstill: how long
    at: Spot | None = None  # check: where
    look_for: str | None = None  # a move's LOOKFOR thing


@dataclass(frozen=True)
class Run:
    """`skill_run`: a run of the tank's program starts (its frame is the engine's next pose)."""

    run: int


@dataclass(frozen=True)
class Look:
    """`skill_look`: `LOOKFOR thing` ("" clears it)."""

    run: int
    thing: str


@dataclass(frozen=True)
class Area:
    """`skill_area`: `AREA r_m` round the tank now (0 clears it)."""

    run: int
    r_m: float


@dataclass(frozen=True)
class End:
    id: int
    why: str  # stop, deadman, page, owner, ended


@dataclass(frozen=True)
class Game:
    """The bridge's game mode on / off (bridge LLD R34.3): the person stream runs only between."""

    on: bool


@dataclass(frozen=True)
class Lost:
    """The link closed: the bridge ends the program with 7052 by its own rule."""


@dataclass(frozen=True)
class SimCam:
    """The sim only (bridge LLD R37.2): a program's LOOK reached the laptop runner; the sim's camera turns.
    A real bridge never sends it; the sim's link takes it before the dispatch."""

    pan: float
    tilt: float


SkillEvent = Ask | Start | End | Game | Run | Look | Area | Lost | SimCam


def _frame(part: int, of: int, entries: list[dict[str, object]], id: int | None = None) -> str:
    m: dict[str, object] = {"t": "skill_things", "part": part, "of": of}
    if id is not None:
        m["id"] = id  # the bridge acks (or nacks) a frame that has one
    m["things"] = entries
    return json.dumps(m, separators=(",", ":"))


def things_parts(things: Sequence[dict[str, object]], first_id: int | None = None) -> list[str]:
    """The list as `skill_things` frames, each at most FRAME_MAX bytes. A word that doesn't fit whole is
    split by its names (it appears again in a later part, which adds names). With `first_id`, the parts
    carry the ids first_id, first_id + 1, ..."""
    worst = (PARTS_MAX, PARTS_MAX)  # measure with two-digit part / of
    groups: list[list[dict[str, object]]] = [[]]

    def fits(entries: list[dict[str, object]]) -> bool:
        return len(_frame(*worst, entries, 99999999).encode()) <= FRAME_MAX

    for t in things:
        word = str(t["word"])
        names = [str(n) for n in t.get("names", [])]  # type: ignore[attr-defined]
        whole: dict[str, object] = {"word": word, "names": names}
        if fits([whole]):
            if not fits([*groups[-1], whole]):
                groups.append([])
            groups[-1].append(whole)
            continue
        chunk: list[str] = []
        for n in names:
            if not fits([{"word": word, "names": [*chunk, n]}]):
                if not chunk:
                    raise ValueError(f"the word '{word}' and its name '{n}' do not fit one frame")
                groups.append([{"word": word, "names": chunk}])
                chunk = []
            chunk.append(n)
        groups.append([{"word": word, "names": chunk}])
    if len(groups) > PARTS_MAX:
        raise ValueError(f"the things need {len(groups)} parts; the tank takes at most {PARTS_MAX}")
    return [
        _frame(i + 1, len(groups), g, None if first_id is None else first_id + i)
        for i, g in enumerate(groups)
    ]


def _number(v: object) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _num(m: dict[str, Any], key: str) -> float | None:
    return _number(m.get(key))


def _int(m: dict[str, Any], key: str) -> int | None:
    v = m.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _str(m: dict[str, Any], key: str) -> str | None:
    v = m.get(key)
    return v if isinstance(v, str) else None


def _spot(m: dict[str, Any], key: str) -> Spot | None:
    """`[x, y]`, two numbers, or None."""
    v = m.get(key)
    if not isinstance(v, list) or len(v) != 2:  # pyright: ignore[reportUnknownArgumentType]
        return None
    xy = [_number(n) for n in cast("list[Any]", v)]
    return (xy[0], xy[1]) if xy[0] is not None and xy[1] is not None else None


def parse_event(m: dict[str, Any]) -> SkillEvent | None:
    """One bridge message as an event, or None for any other (and for a malformed one)."""
    kind, mid, run = m.get("t"), m.get("id"), _int(m, "run")
    if kind == "game":
        on = m.get("on")
        return Game(on) if isinstance(on, bool) else None
    if kind in ("skill_run", "skill_look", "skill_area"):
        return _setting(kind, run, m)
    if kind == "sim_cam":
        pan, tilt = _num(m, "pan"), _num(m, "tilt")
        return None if pan is None or tilt is None else SimCam(pan, tilt)
    if not isinstance(mid, int) or isinstance(mid, bool):
        return None
    if kind == "skill_ask":
        return _ask(mid, m)
    if kind == "skill_end":
        why = m.get("why")
        return End(mid, why) if isinstance(why, str) else None
    if kind == "skill_start":
        skill = m.get("skill")
        if not isinstance(skill, str):
            return None
        return Start(
            mid,
            skill,
            _str(m, "thing"),
            _num(m, "s"),
            _spot(m, "to"),
            run=run,
            place=_str(m, "place"),
            cm=_num(m, "cm"),
            stop_cm=_num(m, "stop_cm"),
            deg=_num(m, "deg"),
            pan=_num(m, "pan"),
            ms=_num(m, "ms"),
            at=_spot(m, "at"),
            look_for=_str(m, "look_for"),
        )
    return None


def _setting(kind: str, run: int | None, m: dict[str, Any]) -> Run | Look | Area | None:
    """`skill_run` / `skill_look` / `skill_area` (bridge LLD R35.2): sent at once, no id, no answer."""
    if run is None:
        return None
    if kind == "skill_run":
        return Run(run)
    if kind == "skill_look":
        thing = _str(m, "thing")
        return None if thing is None else Look(run, thing)
    r_m = _num(m, "r_m")
    return None if r_m is None else Area(run, r_m)


def _ask(mid: int, m: dict[str, Any]) -> Ask | None:
    q, thing, game = m.get("q"), m.get("thing"), m.get("game") is True
    if q == "back_ok":  # a malformed one is still answered: cm None is a no (final review M5)
        cm = m.get("cm")
        ok = isinstance(cm, int) and not isinstance(cm, bool)
        return Ask(mid, q, "", cm if ok else None, game, "arc" in m)
    if not isinstance(q, str):
        return None
    run = _int(m, "run")
    if run is None and not isinstance(thing, str):  # see? / howfar always name a thing
        return None
    return Ask(mid, q, thing if isinstance(thing, str) else "", None, game, run=run, at=_spot(m, "at"))


class SkillLink:
    def __init__(
        self,
        url: str,
        things: Sequence[dict[str, object]],
        silent_s: float = 3.0,
        page_port: int | None = None,
    ) -> None:
        """page_port: where this engine serves the /ai pages' AI feed (§22.1); the hello tells the bridge."""
        self.url = url
        self.page_port = page_port
        self.connector: Connector = self._websocket  # the sim in virtual time puts its runner pipe here (K6)
        self.table: SpeedTable = SPEED_TABLE  # the words' cm/s -> drive_rate %, from drive.yaml (review F3)
        self.people = False  # the hello's `people`: the seeing test passed (LLD §28.6), set before connect
        self.things = things
        self.last_nack: str | None = None  # the reason of the bridge's latest nack (TOO_BIG, BAD_FIELD...)
        self._ws: LinkSocket | None = None
        self._queue: asyncio.Queue[SkillEvent] = asyncio.Queue()
        self.silent_s = silent_s  # nothing heard from the bridge for this long: the link is lost
        self._tasks: list[asyncio.Task[None]] = []
        self._next_id = 0
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._heard_s = now_s()
        self._lost = False

    @property
    def connected(self) -> bool:
        return self._ws is not None

    async def connect(self) -> None:
        """Opens the link, registers as the skill server and sends the things. SkillBusy on `nack BUSY`,
        ThingsRefused on a refused list; every link failure (websockets' own errors too) is a
        ConnectionError."""
        things_parts(self.things)  # a list that cannot be sent is refused before connecting
        try:
            ws = await self.connector()
        except WebSocketException as e:  # a refused or broken handshake: one error type for every caller
            raise ConnectionError(f"the bridge refused the link: {e}") from e
        try:
            hello: dict[str, object] = {
                "t": "hello",
                "client": "ai-skills",
                "proto": 1,
                "people": self.people,
            }
            if self.page_port:
                hello["page"] = {"port": self.page_port, "proto": PAGE_PROTO}
            await ws.send(json.dumps(hello))
            async with asyncio.timeout(HELLO_WAIT_S):
                while True:
                    raw = await ws.recv()
                    m = _load(raw)
                    if m is None:
                        continue
                    if m.get("t") == "nack":
                        if m.get("reason") == "BUSY":
                            raise SkillBusy(str(m.get("message", "a skill server is already connected")))
                        raise ConnectionError(f"the bridge refused the hello: {m.get('reason')}")
                    if m.get("t") == "welcome":
                        break
        except WebSocketException as e:  # the socket closed during the hello (WiFi)
            await ws.close()
            raise ConnectionError(f"the bridge link closed during the hello: {e}") from e
        except BaseException:
            await ws.close()
            raise
        self._ws, self._lost, self._heard_s = ws, False, now_s()
        self._queue = asyncio.Queue()  # a new session: nothing from the old socket
        self._tasks = [asyncio.create_task(self._read(ws)), asyncio.create_task(self._pings(ws))]
        try:
            await self.set_things(self.things)
        except BaseException:
            await self.close()
            raise

    async def events(self) -> AsyncIterator[SkillEvent]:
        """The bridge's questions, starts and ends, in order; ends after Lost."""
        while True:
            ev = await self._queue.get()
            yield ev
            if isinstance(ev, Lost):
                return

    async def set_things(self, things: Sequence[dict[str, object]]) -> None:
        """Sends the list in parts and waits for the bridge's ack of each; ThingsRefused on a nack (the
        bridge keeps its old list). Call it again when the list changes (Plan Z2b)."""
        parts = things_parts(things, self._next_id + 1)
        # the parts' ids are reserved before any wait: a cam_set sent meanwhile takes the next one
        self._next_id += len(parts)
        for raw in parts:
            mid = int(json.loads(raw)["id"])
            reply: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            self._waiting[mid] = reply
            try:
                await self._send_raw(raw)
                async with asyncio.timeout(HELLO_WAIT_S):
                    m = await reply
            except TimeoutError:
                raise ConnectionError("the bridge did not answer the things list") from None
            finally:
                self._waiting.pop(mid, None)
            if m.get("t") == "nack":
                raise ThingsRefused(f"{m.get('reason')}: {m.get('message', '')}")
        self.things = things

    async def close(self) -> None:
        ws, self._ws = self._ws, None
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        if ws is not None:
            await ws.close()

    async def answer(self, id: int, value: AnswerValue) -> None:
        """A question's answer: true / false, a whole number, or a list (bridge LLD R35.3). A list is trimmed
        from its end (the farthest spots, the oldest glimpses) until the frame fits FRAME_MAX."""
        m: dict[str, Any] = {"t": "skill_answer", "id": id, "value": value}
        raw = json.dumps(m, separators=(",", ":"))
        while isinstance(value, list) and value and len(raw.encode()) > FRAME_MAX:
            value = value[:-1]
            m["value"] = value
            raw = json.dumps(m, separators=(",", ":"))
        await self._send_raw(raw)

    async def learning(self, on: bool) -> None:
        """Around a teach (§22.4): the bridge's checker gives 7056 for AI words while it is on."""
        await self._send({"t": "skill_learning", "on": on})

    async def done(self, id: int, ended: str | None = None, value: bool | None = None) -> None:
        """A word ended well; a new move says how (`ended`, Tank Logo LLD §29.3), LOOKSTILL / CHECK its
        `value`."""
        m: dict[str, Any] = {"t": "skill_done", "id": id}
        if ended is not None:
            m["ended"] = ended
        if value is not None:
            m["value"] = value
        await self._send(m)

    async def failed(self, id: int, reason: str, thing: str) -> None:
        thing = thing.encode()[:THING_MAX_BYTES].decode("utf-8", "ignore")
        await self._send({"t": "skill_failed", "id": id, "reason": reason, "thing": thing})

    async def person(self, msg: dict[str, Any]) -> None:
        """One `person` message (bridge LLD R34.3), while the bridge's game mode is on."""
        await self._send(msg)

    async def drive(self, id: int, cmd: Command) -> None:
        m = drive_msg(cmd, self.table)
        await self._send({"t": "skill_drive", "id": id, "v": m["v"], "yaw_rate": m["yaw_rate"]})

    async def cam(self, pan_deg: float, tilt_deg: float) -> None:
        """The camera, allowed to the lease holder (bridge LLD R26.1). Not waited for."""
        self._next_id += 1
        await self._send(
            {"t": "cam_set", "pan": round(pan_deg, 1), "tilt": round(tilt_deg, 1), "id": self._next_id}
        )

    async def _send(self, msg: dict[str, Any]) -> None:
        await self._send_raw(json.dumps(msg, separators=(",", ":")))

    async def _send_raw(self, raw: str) -> None:
        """Every send ends as a ConnectionError when the link is gone: between the socket closing and the
        reader's clean-up, websockets raises its own ConnectionClosed (review I1)."""
        ws = self._ws
        if ws is None:
            raise ConnectionError("not connected to the bridge")
        try:
            await ws.send(raw)
        except ConnectionClosed as e:
            raise ConnectionError("the bridge link closed") from e

    async def _websocket(self) -> LinkSocket:
        return await connect(self.url, ping_interval=None, open_timeout=5)

    async def _read(self, ws: LinkSocket) -> None:
        try:
            async for raw in ws:
                m = _load(raw)
                if m is None:
                    continue
                self._heard_s = now_s()
                mid = m.get("id")
                if m.get("t") == "ping":
                    await ws.send(json.dumps({"t": "pong", "t0": m.get("t0")}))
                elif m.get("t") in ("ack", "nack"):
                    if m.get("t") == "nack":
                        self.last_nack = str(m.get("reason") or "refused")
                    fut = self._waiting.get(mid) if isinstance(mid, int) else None
                    if fut is not None and not fut.done():
                        fut.set_result(m)
                elif (ev := parse_event(m)) is not None:
                    self._queue.put_nowait(ev)
        except ConnectionClosed:
            pass
        finally:
            self._lose()
            for t in self._tasks:
                if t is not asyncio.current_task():
                    t.cancel()

    def _lose(self) -> None:
        """The link is gone (closed, or silent): the events end with one Lost; waiting sends give up."""
        self._ws = None
        if not self._lost:
            self._lost = True
            self._queue.put_nowait(Lost())
        for fut in self._waiting.values():
            if not fut.done():
                fut.set_exception(ConnectionError("the bridge link closed"))

    async def _pings(self, ws: LinkSocket) -> None:
        with contextlib.suppress(ConnectionClosed):
            while True:
                await ws.send(json.dumps({"t": "ping", "t0": round(now_s() * 1000, 3)}))
                await asyncio.sleep(min(PING_S, self.silent_s / 2))
                if now_s() - self._heard_s > self.silent_s:  # WiFi lost, the socket still open
                    self._lose()
                    ws.transport.abort()
                    return


def _load(raw: str | bytes) -> dict[str, Any] | None:
    try:
        m: Any = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return m if isinstance(m, dict) else None  # pyright: ignore[reportUnknownVariableType]
