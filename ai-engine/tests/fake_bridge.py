"""A stand-in bridge for tests: the WebSocket (`welcome`, `td` at 50 Hz after `debug`,
`pong` with `bridge_us`, `calib`) and the camera stream (parts with `X-Frame-Us` / `X-Frame-Seq`),
on local ports, with the bridge clock running 1000 s ahead of the laptop's monotonic clock."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from http import HTTPStatus
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.http11 import Request, Response

OFFSET_S = 1000.0
JPEG = b"\xff\xd8" + b"\x00" * 200 + b"\xff\xd9"


def chunk(data: bytes) -> bytes:
    """One HTTP chunk: <hex length>\\r\\n<data>\\r\\n."""
    return b"%x\r\n" % len(data) + data + b"\r\n"


def bridge_us() -> int:
    return int((time.monotonic() + OFFSET_S) * 1e6)


class FakeBridge:
    def __init__(
        self,
        frame_age_s: float = 0.1,
        fps: float = 20.0,
        send_td: bool = True,
        jpeg: bytes = JPEG,
        frames_for_s: float | None = None,
        pan_tilt: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        self.frame_age_s = frame_age_s
        self.fps = fps
        self.jpeg = jpeg  # the picture it streams (a real JPEG for tests that decode it)
        self.frames_for_s = frames_for_s  # stop streaming pictures after this long (telemetry carries on)
        self.pan_tilt = pan_tilt  # the servos' angles in td (90, 90 = straight ahead)
        self.send_td = send_td  # False: a bridge whose telemetry went silent (the socket stays open)
        self.connections = 0
        # the one skill server (bridge LLD R26): a 2nd gets BUSY
        self.skill_ws: ServerConnection | None = None
        self.things_nack: str | None = None  # a reason (TOO_BIG, BAD_FIELD): skill_things is refused
        self.things_delay_s = 0.0  # each skill_things reply comes this late (other messages go on meanwhile)
        self.reject_handshakes = 0  # this many next WebSocket handshakes get HTTP 503 (a flaky bridge)
        self.drop_hellos = 0  # this many next ai-skills hellos: the socket closes, no welcome (WiFi)
        self.answer_pings = True  # False: a bridge that went silent (WiFi lost, the socket stays open)
        self.received: list[dict[str, Any]] = []
        self.received_at: list[float] = []  # time.monotonic() of each, as `received`
        self.ws_port = 0
        self.stream_port = 0
        self._ws_server: Server | None = None
        self._stream_server: asyncio.Server | None = None

    async def start(self) -> None:
        self._ws_server = await serve(self._ws, "127.0.0.1", 0, process_request=self._handshake)
        self.ws_port = next(iter(self._ws_server.sockets)).getsockname()[1]
        self._stream_server = await asyncio.start_server(self._stream, "127.0.0.1", 0)
        self.stream_port = self._stream_server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()
        if self._stream_server is not None:
            self._stream_server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._stream_server.wait_closed(), 1)

    def _handshake(self, ws: ServerConnection, request: Request) -> Response | None:
        if self.reject_handshakes > 0:
            self.reject_handshakes -= 1
            return ws.respond(HTTPStatus.SERVICE_UNAVAILABLE, "busy\n")
        return None

    async def _ws(self, ws: ServerConnection) -> None:
        self.connections += 1
        sender: asyncio.Task[None] | None = None
        try:
            async for raw in ws:
                m = json.loads(raw)
                self.received.append(m)
                self.received_at.append(time.monotonic())
                t = m.get("t")
                if t == "hello" and m.get("client") == "ai-skills" and self.drop_hellos > 0:
                    self.drop_hellos -= 1
                    await ws.close(1011, "gone")  # mid-hello: the client's recv fails
                    return
                if t == "hello" and m.get("client") == "ai-skills":
                    if self.skill_ws is not None:
                        busy = {
                            "t": "nack",
                            "code": "COMMAND_3005",
                            "reason": "BUSY",
                            "message": "Busy, try again",
                        }
                        await ws.send(json.dumps(busy))
                    else:
                        self.skill_ws = ws
                        await ws.send(json.dumps({"t": "welcome", "you": "ai-1"}))
                elif t == "hello":
                    await ws.send(json.dumps({"t": "welcome", "you": "ai-1"}))
                elif t == "debug" and m.get("on") and sender is None and self.send_td:
                    sender = asyncio.create_task(self._td(ws))
                elif (
                    t == "skill_things"
                ):  # the router's exact replies (command_router.cpp onThings, ws_json_reply.cpp)
                    mid = m.get("id")
                    if self.things_delay_s > 0:
                        await asyncio.sleep(self.things_delay_s)
                    if self.things_nack is None:
                        await ws.send(f'{{"t":"ack","id":{mid}}}')
                    else:
                        code = {"TOO_BIG": 3020, "BAD_FIELD": 3019}[self.things_nack]
                        msg = {"TOO_BIG": "Too many things or names, or one is too long"}.get(
                            self.things_nack, "A field is missing or wrong"
                        )
                        await ws.send(
                            f'{{"t":"nack","id":{mid},"code":"COMMAND_{code}",'
                            f'"reason":"{self.things_nack}","message":"{msg}"}}'
                        )
                elif t == "ping" and not self.answer_pings:
                    pass
                elif t == "ping":
                    await ws.send(
                        json.dumps({"t": "pong", "t0": m["t0"], "tank_ms": 1, "bridge_us": bridge_us()})
                    )
                elif t == "calib":
                    await ws.send(json.dumps({"t": "calib", "counts_per_m": 7514, "roll_mm": 27}))
                elif t == "cam_set":  # bridge LLD R22: pan -90..90, tilt -20..60 degrees
                    ok = -90 <= m["pan"] <= 90 and -20 <= m["tilt"] <= 60
                    reply = (
                        {"t": "ack", "id": m["id"]}
                        if ok
                        else {
                            "t": "nack",
                            "id": m["id"],
                            "code": "COMMAND_3018",
                            "reason": "OUT_OF_RANGE",
                            "message": "Out of range - pan -90..90, tilt -20..60 degrees",
                        }
                    )
                    await ws.send(json.dumps(reply))
        finally:
            if self.skill_ws is ws:
                self.skill_ws = None
            if sender is not None:
                sender.cancel()

    async def to_skill_server(self, msg: dict[str, Any]) -> None:
        """A bridge message to the skill server (skill_ask, skill_start, skill_end...)."""
        assert self.skill_ws is not None
        await self.skill_ws.send(json.dumps(msg))

    async def _td(self, ws: ServerConnection) -> None:
        seq = 0
        while True:
            seq += 1
            await ws.send(
                json.dumps(
                    {
                        "t": "td",
                        "seq": seq,
                        "uno_ms": seq * 20,
                        "bus_us": bridge_us(),
                        "enc": [seq, seq],
                        "pwm": [0, 0],
                        "cmd": [0, 0],
                        "act": [0, 0],
                        "yaw": 1.5,
                        "rate": 0.1,
                        "pitch": 0.0,
                        "roll": 0.0,
                        "dist_mm": 500,
                        "closing": 0,
                        "pan": self.pan_tilt[0],
                        "tilt": self.pan_tilt[1],
                        "flags": 0,
                        "prim": 0,
                        "pct": 0,
                    }
                )
            )
            await asyncio.sleep(0.02)

    async def _stream(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        # as esp_http_server: httpd_resp_send_chunk always sends HTTP chunked encoding
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace;boundary=cqframe\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n"
        )
        seq = 0
        t0 = time.monotonic()
        try:
            while True:
                if self.frames_for_s is not None and time.monotonic() - t0 > self.frames_for_s:
                    await asyncio.sleep(0.05)  # the stream stays open, but no more pictures
                    continue
                seq += 1
                cap = bridge_us() - int(self.frame_age_s * 1e6)  # taken frame_age_s ago
                head = (
                    b"\r\n--cqframe\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n"
                    b"X-Frame-Us: %d\r\nX-Frame-Seq: %d\r\n\r\n" % (len(self.jpeg), cap, seq)
                )
                writer.write(
                    chunk(head) + chunk(self.jpeg)
                )  # the bridge: part header and picture, one chunk each
                await writer.drain()
                await asyncio.sleep(1.0 / self.fps)
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            writer.close()
