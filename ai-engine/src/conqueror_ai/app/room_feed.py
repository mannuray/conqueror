"""The ROOM tab's data on the AI feed (AI engine LLD §23.2-§23.4): the map as a picture of cell kinds and one
`room` message (trail, home, play area, remembered things with where words, names with their GO THERE spot,
the running skill's why, the floor seen), only to pages showing ROOM - the map at most once a second and the
room twice a second, each only when it changed. Names from the pages are answered here. Nothing here drives
the tank: FIND and GO THERE are the page's own Logo lines through the tank."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from conqueror_ai.domain.feed import encode_map
from conqueror_ai.domain.map_view import note_points
from conqueror_ai.domain.memory import NEVER, Remembered
from conqueror_ai.domain.places import Place, Places, Refusal, go_spots, nearest_spot, where_words
from conqueror_ai.domain.room_map import MapSnapshot
from conqueror_ai.domain.room_picture import Trail, crop, kinds, png
from conqueror_ai.domain.types import Pose

MAP_EVERY_S = 1.0
ROOM_EVERY_S = 0.5
MAX_THINGS = 20
NO_ROOM = "I can't see the room yet."


class RoomPages(Protocol):
    """FeedServer as RoomFeed uses it."""

    def rooms(self) -> set[int]: ...

    def room_frame(self, data: bytes) -> None: ...

    def send_rooms(self, msg: dict[str, Any]) -> None: ...


@dataclass(frozen=True)
class RoomWorld:
    """What RoomFeed reads from the engine each time it builds."""

    snap: MapSnapshot | None
    seen_before: NDArray[np.bool_] | None
    things: Sequence[Remembered]  # remembered, not gone, newest first
    known: set[str]  # the Logo words the things list knows


def word_of(cls: str) -> str:
    """The Logo word of a remembered class: a colour-finder ball (ball:<name>) is ball."""
    return "ball" if cls.startswith("ball:") else cls


def _xy(p: tuple[float, float]) -> list[float]:
    return [round(p[0], 2), round(p[1], 2)]


class RoomFeed:
    def __init__(
        self,
        server: RoomPages,
        world: Callable[[], RoomWorld],
        places: Places,
        home: str | None,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.server, self.world, self.places, self.home, self.wall = server, world, places, home, wall
        self.trail = Trail()
        self.seq = 0
        self._had: set[int] = set()
        self._kinds: NDArray[np.uint8] | None = None  # the last map sent
        self._map_s = -math.inf
        self._room: dict[str, Any] | None = None  # the last room sent
        self._room_s = -math.inf
        # every GO THERE spot per name (id, x, y), for the map the pages have; the tank's nearest is picked
        # each room message (review 2026-12-25 P2.1: worked out in a thread, once per map)
        self._spots: dict[tuple[int, float, float], NDArray[np.float64] | None] = {}

    async def tick(
        self,
        now_s: float,
        pose: Pose | None,
        area: tuple[float, float, float] | None,
        notes: dict[str, object],
    ) -> None:
        """~10 Hz from FeedPublisher.run: the trail always; the map and room only for pages showing ROOM,
        looked at twice a second (one snapshot for both: the map goes out at most once a second anyway). The
        GO THERE spots of a new map or name are worked out in a thread (up to ~10 ms each on walls)."""
        if pose is not None:
            self.trail.add(pose.x_m, pose.y_m)
        rooms = self.server.rooms()
        new = bool(rooms - self._had)
        self._had = rooms
        if not rooms:
            self._kinds, self._room = None, None
            return
        if not new and now_s - self._room_s < ROOM_EVERY_S:  # nothing may go yet: no snapshot (review E-E9)
            return
        w = self.world()
        if w.snap is not None:
            k = kinds(w.snap, w.seen_before)
            changed = self._kinds is None or not np.array_equal(k, self._kinds)
            if new or (changed and now_s - self._map_s >= MAP_EVERY_S):
                self._spots = {}  # the spots follow the map the pages have (final review I1)
                c = crop(k, w.snap.cell_m, k.shape[0] * w.snap.cell_m)
                if c.w > 0:
                    self.seq += 1
                    head = {
                        "seq": self.seq,
                        "cell_m": w.snap.cell_m,
                        "x0": round(c.x0, 3),
                        "y0": round(c.y0, 3),
                    }
                    self.server.room_frame(encode_map({**head, "w": c.w, "h": c.h}, png(c)))
                self._kinds, self._map_s = k, now_s
        await self._work_out_spots(w.snap)
        room = self._room_msg(w, pose, area, notes)
        if new or room != self._room:
            self.server.send_rooms(room)
            self._room = room
        self._room_s = now_s

    def on_name(self, msg: dict[str, Any]) -> dict[str, object]:
        """A page's name / rename / unname, answered with a rep (the next room carries the change)."""
        rid, name, place = msg.get("id"), msg.get("name"), msg.get("place")
        r: Place | Refusal | bool
        if msg.get("t") == "unname":
            r = isinstance(place, int) and self.places.unname(place)
            text = "Took the name off." if r else "I can't find that name."
        elif not isinstance(name, str):
            r, text = False, "Names are letters, spaces and - (up to 24)."
        elif isinstance(place, int):
            r = self.places.rename(place, name)
            text = r.msg if isinstance(r, Refusal) else f"Renamed it {r.name}."
        else:
            x, y, snap = msg.get("x"), msg.get("y"), self.world().snap
            if not _num(x) or not _num(y):
                r, text = False, "Tap a red or amber block to name it."
            elif snap is None:
                r, text = False, NO_ROOM
            else:
                r = self.places.name_at(snap, float(x), float(y), name)  # pyright: ignore[reportArgumentType]
                text = r.msg if isinstance(r, Refusal) else f"Named it {r.name}."
        ok = r is True or isinstance(r, Place)
        return {"t": "rep", "id": rid, "ok": ok, "msg": text}

    # ---- the room message
    def _room_msg(
        self,
        w: RoomWorld,
        pose: Pose | None,
        area: tuple[float, float, float] | None,
        notes: dict[str, object],
    ) -> dict[str, Any]:
        places = self.places.all()
        things = [t for t in w.things if word_of(t.word) in w.known and t.word not in NEVER][:MAX_THINGS]
        now = self.wall()
        out_things: list[dict[str, object]] = []
        for t in things:
            others = [(word_of(o.word), o.x_m, o.y_m) for o in things if o is not t]
            out_things.append(
                {
                    "word": word_of(t.word),
                    "x": round(t.x_m, 2),
                    "y": round(t.y_m, 2),
                    "ago_s": ago_step(now - t.seen_wall_s),
                    "where": where_words(t.x_m, t.y_m, places, others, self.home is not None),
                }
            )
        check = note_points(notes.get("check"))
        return {
            "t": "room",
            "trail": [_xy(p) for p in self.trail.points()],
            "home": self.home,
            "area": None if area is None else {"x": round(area[0], 2), "y": round(area[1], 2), "r": area[2]},
            "things": out_things,
            "names": [
                {"id": p.id, "name": p.name, "x": p.x_m, "y": p.y_m, "go": self._go_of(p, pose)}
                for p in places
            ],
            "why": {
                "route": [_xy(p) for p in note_points(notes.get("route"))],
                "pending": [_xy(p) for p in note_points(notes.get("pending"))],
                "check": _xy(check[0]) if check else None,
                "looked": [_xy(p) for p in note_points(notes.get("looked"))],
            },
            "seen_m2": 0.0 if w.snap is None else round(float(w.snap.seen.sum()) * w.snap.cell_m**2, 1),
        }

    async def _work_out_spots(self, snap: MapSnapshot | None) -> None:
        """The spots of the names not worked out on this map, in a thread on the snapshot (its own copies)."""
        if snap is None:
            return
        todo = [p for p in self.places.all() if _key(p) not in self._spots]
        if not todo:
            return
        spots = self._spots  # a new map while this runs gets a new dict: these go into the old one
        found = await asyncio.to_thread(lambda: [go_spots(snap, p) for p in todo])
        for p, g in zip(todo, found, strict=True):
            spots[_key(p)] = g

    def _go_of(self, p: Place, pose: Pose | None) -> list[float] | None:
        """The name's GO THERE spot: the nearest the tank of the spots on the map the pages have."""
        g = nearest_spot(self._spots.get(_key(p)), p, pose)
        return None if g is None else _xy(g)


def _key(p: Place) -> tuple[int, float, float]:
    return p.id, p.x_m, p.y_m


def ago_step(s: float) -> int:
    """Seconds since, in the steps the page says ("just now", "N min ago", "today", "earlier"): an idle room's
    message stays the same from one second to the next (final review M6)."""
    s = max(0.0, s)
    if s < 60:
        return 0
    if s < 3600:
        return int(s // 60) * 60
    return 3600 if s < 86400 else 86400


def _num(v: object) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
