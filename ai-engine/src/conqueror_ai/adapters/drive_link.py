"""The only part of the engine that moves the tank (AI engine LLD §17.7). `BridgeLink` stays motion-free (§6).

Its own WebSocket ("ai-drive"):
- `drive_rate` (speed % and turn rate, gyro-held on the bridge, R4.4), refreshed at least every 0.2 s, so
  the bridge's 0.3 s deadman fires only when the engine stalls (the pacing is `frame_pacer`'s, shared with
  LeaseDriver, LLD §36);
- `cam_set` (as the driver it may move the camera);
- `release_control` at the end.
A refused drive_rate (a nack without an id: STOPPED - someone pressed STOP -, NOT_OWNER, INVALID_COMMAND
...) is kept in `refused`, and the app ends the run; a refused camera move ends it only when the tank isn't
ours."""

from __future__ import annotations

import asyncio
import itertools
import json
import time
from typing import Any, cast

from websockets.asyncio.client import ClientConnection, connect

from conqueror_ai.adapters.frame_pacer import FRESH_FOR_S as FRESH_FOR_S
from conqueror_ai.adapters.frame_pacer import MIN_GAP_S as MIN_GAP_S
from conqueror_ai.adapters.frame_pacer import PacedFrames, PaceRule
from conqueror_ai.domain.drive.curves import Command

# cm/s -> drive_rate v % (design-notes §69-§71: the Uno's dead-band lift makes it non-linear); measured
# again in the floor checks and kept in config/drive.yaml
SPEED_TABLE: tuple[tuple[float, float], ...] = ((0.0, 0.0), (17.7, 15.0), (22.0, 40.0), (33.5, 100.0))
REFRESH_S = 0.2  # a fresh moving command repeated this often (under the bridge's 0.3 s deadman)
PING_S = 1.0  # the bridge drops a client silent for 3 s
CAM_ENDS = ("NOT_OWNER", "STOPPED")  # a refused camera move ends the run only for these (not BUSY)


def to_percent(v_cms: float, table: tuple[tuple[float, float], ...] = SPEED_TABLE) -> int:
    """The drive_rate speed for a speed in cm/s, linear between the table's points, -100..100 (backward the
    same table, design-notes §165)."""
    if v_cms < 0:
        return -to_percent(-v_cms, table)
    if v_cms == 0:
        return 0
    for (v0, p0), (v1, p1) in itertools.pairwise(table):
        if v_cms <= v1:
            return round(p0 + (p1 - p0) * (v_cms - v0) / (v1 - v0))
    return 100


def drive_msg(cmd: Command, table: tuple[tuple[float, float], ...] = SPEED_TABLE) -> dict[str, Any]:
    return {"t": "drive_rate", "v": to_percent(cmd.v_cms, table), "yaw_rate": round(cmd.w_dps, 1)}


class DriveLink:
    def __init__(
        self, host: str, port: int = 80, table: tuple[tuple[float, float], ...] = SPEED_TABLE
    ) -> None:
        self.url = f"ws://{host}:{port}/ws"
        self.table = table
        self.refused: str | None = None  # the bridge refused driving: the run must end
        self._ws: ClientConnection | None = None
        self._next_id = 0
        self._drove = False  # a drive command was sent: the end must stop and hand control back
        self._frames = PacedFrames(PaceRule(REFRESH_S, hold=False), self._send_drive)

    @property
    def connected(self) -> bool:
        return self._ws is not None

    @property
    def cmd(self) -> Command:
        return self._frames.pacer.cmd

    async def run(self, stop: asyncio.Event) -> None:
        async with connect(self.url, ping_interval=None, open_timeout=5) as ws:
            self._ws = ws
            await ws.send(json.dumps({"t": "hello", "client": "ai-drive", "proto": 1}))
            keep = [
                asyncio.create_task(self._pings(ws, stop)),
                asyncio.create_task(self._frames.run(stop, lambda: self._ws is not None)),
            ]
            try:
                async for raw in ws:
                    if stop.is_set():
                        break
                    self._on_text(raw if isinstance(raw, str) else raw.decode("utf-8", "replace"))
            finally:
                for k in keep:
                    k.cancel()
                self._ws = None

    def _on_text(self, raw: str) -> None:
        try:
            m: Any = json.loads(raw)
        except ValueError:
            return
        if not isinstance(m, dict):
            return
        msg = cast("dict[str, Any]", m)
        if msg.get("t") == "nack":
            # no id: a stream message refused - the drive_rate (any reason, INVALID_COMMAND too); with an
            # id: a camera move, which ends the run only when the tank is no longer ours
            reason = str(msg.get("reason") or "refused")
            if msg.get("id") is None or reason in CAM_ENDS:
                self.refused = self.refused or reason

    async def _pings(self, ws: ClientConnection, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await ws.send(json.dumps({"t": "ping", "t0": round(time.monotonic() * 1000, 3)}))
            await asyncio.sleep(PING_S)

    async def _send_drive(self, cmd: Command) -> None:
        ws = self._ws
        if ws is None:
            return
        self._drove = True
        await ws.send(json.dumps(drive_msg(cmd, self.table)))

    async def drive(self, cmd: Command) -> None:
        """The new command: sent at once if MIN_GAP_S has passed since the last frame, else exactly when it
        has (a stop after motion too - the bridge's 25 a second, any refusal ends the run); then refreshed
        every REFRESH_S while the engine keeps giving commands."""
        if self._ws is None:
            raise ConnectionError("not connected to the bridge")
        await self._frames.drive(cmd)

    async def cam(self, pan_deg: float, tilt_deg: float) -> None:
        """The camera (pan + = right, tilt + = up). Not waited for: a refused one is only noted."""
        ws = self._ws
        if ws is None:
            return
        self._next_id += 1
        await ws.send(
            json.dumps(
                {"t": "cam_set", "pan": round(pan_deg, 1), "tilt": round(tilt_deg, 1), "id": self._next_id}
            )
        )

    async def finish(self) -> None:
        """Stop, then hand control back - only if it drove: a stop from a run that never drove would hold a
        phone driver's tank until they let go of the stick (bridge R9.6)."""
        ws = self._ws
        self._frames.pacer.drop()  # the `stop` below, not a drive_rate frame
        if ws is None or not self._drove:
            return
        await ws.send(json.dumps({"t": "stop"}))
        await ws.send(json.dumps({"t": "release_control"}))
