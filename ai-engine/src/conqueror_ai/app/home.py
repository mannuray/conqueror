"""The home spot for a run or a session (AI engine LLD §20, Plan Z8): load its map and things at the start,
save what the run learned at the end. One place for cq-drive, cq-drive serve and cq-map (review 2026-12-14
S-E5: serve reached into the cq-drive tool for these)."""

from __future__ import annotations

from collections.abc import Sequence

from conqueror_ai.adapters.home_store import HomeStore
from conqueror_ai.app import paths
from conqueror_ai.domain.depth import MapSettings
from conqueror_ai.domain.home import Home
from conqueror_ai.domain.memory import ThingMemory
from conqueror_ai.domain.places import Place
from conqueror_ai.domain.room_map import RoomMap


def home_store() -> HomeStore:
    """The homes folder (paths.HOMES, read when called: tests point it elsewhere)."""
    return HomeStore(paths.HOMES)


def start_home(
    store: HomeStore, name: str, settings: MapSettings
) -> tuple[RoomMap | None, ThingMemory | None, Home | None, str]:
    """The home's starting map and memory (LLD §20.2), the home itself, and what to say."""
    home = store.load(name, size_m=settings.size_m, cell_m=settings.cell_m)
    if home is None:
        return None, None, None, f"home '{name}': new - it is saved at the end of this run"
    room = home.room_for_run(settings)
    cells = int(((room.low > settings.blocked) | (room.high > settings.blocked)).sum())
    runs, things = len(home.runs), len(home.things)
    return (
        room,
        home.memory(),
        home,
        (
            f"home '{name}': {runs} run{'s' * (runs != 1)}, {cells} obstacle cell{'s' * (cells != 1)}, "
            f"{things} thing{'s' * (things != 1)} - "
            "put the tank on the home mark, facing the way it faced last time"
        ),
    )


def save_home(store: HomeStore, name: str, home: Home) -> str:
    """Write a home; a failed save is said, never raised (the result stays)."""
    try:
        store.save(name, home)
    except OSError as e:
        return f"home '{name}' not saved ({e})"
    return f"home '{name}' saved"


def end_home(
    store: HomeStore,
    name: str,
    earlier: Home | None,
    room: RoomMap,
    memory: ThingMemory,
    run_id: str,
    places: Sequence[Place] | None = None,
) -> str:
    """Save what this run leaves for the next. places: the names on the map (None: the earlier home's carried
    through, LLD §23.3)."""
    return save_home(store, name, Home.from_run(room, memory, earlier, run_id, places))
