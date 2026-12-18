"""The engine's settings types (`config/map.yaml`; review S-E8): plain frozen dataclasses on their own, so the
perception (depth, the map) and the drive (the cost map) both read their settings without importing each
other."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Heights:
    """Heights above the floor (owner, design-notes §159): under floor_m is floor; up to low_top_m a low
    obstacle (the sonar's beam vouches for it); up to clear_m a high one; above, passable under."""

    floor_m: float = 0.02
    low_top_m: float = 0.10
    clear_m: float = 0.20
    below_m: float = -0.05  # a point this far under the floor is bad depth


@dataclass(frozen=True)
class Ranges:
    mark_max_m: float = 1.5  # obstacles (low / high) trusted this far (design-notes §169)
    free_max_m: float = 3.0  # floor and "above" this far
    sonar_max_m: float = 4.0  # an echo this far or more marks nothing (spec 9 §5)


@dataclass(frozen=True)
class DepthSettings:
    every_n: int = 1  # depth on every n-th picture used
    tilt_offset_deg: float = 3.0  # the depth reads this much less down than the truth (design-notes §161)
    trust_deg: float = 3.0  # a fix bigger than this isn't trusted (spec 9 §5)


@dataclass(frozen=True)
class MapSettings:
    """The room map (AI engine LLD §18.5): 8 x 8 m of 5 cm cells, log-odds steps and the blocked level."""

    size_m: float = 8.0
    cell_m: float = 0.05
    hit: float = 0.85  # a mark seen in a cell
    miss: float = -0.4  # floor seen in a cell
    clamp: float = 4.0  # log-odds stay within +-clamp
    blocked: float = 0.7  # a layer above this is an obstacle


@dataclass(frozen=True)
class CostSettings:
    keep_out_m: float = 0.075  # no point of the body nearer to a known obstacle (about one 5 cm cell)
    near_out_m: float = 0.20  # the fan: near cost from the outline, zero this far out
    near_c_m: float = 0.40  # routes: near cost from the tank's centre, zero this far out
    near_cost: float = 0.8  # the most a near cell costs
    unknown_cost: float = 0.3  # added for a cell never seen
    cost_w: float = 4.0  # the fan's score: this much per unit of the move's mean highest cost (§18.13.3)
    route_cost_w: float = 6.0  # a route step costs its length x (1 + this x the cell's cost)
    stuck_s: float = 3.0  # no allowed move or no progress this long: recovery
    back_m: float = 0.20  # recovery backs up at most this far


@dataclass(frozen=True)
class MapConfig:
    heights: Heights = field(default_factory=Heights)
    ranges: Ranges = field(default_factory=Ranges)
    depth: DepthSettings = field(default_factory=DepthSettings)
    map: MapSettings = field(default_factory=MapSettings)
    cost: CostSettings = field(default_factory=CostSettings)  # driving on the map (LLD §18.13, Plan Z6)
