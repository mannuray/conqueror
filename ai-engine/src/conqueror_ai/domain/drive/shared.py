"""Settings the driving skills share (review S-E8: they lived in the chase, and roam and the moves imported
them from there)."""

from __future__ import annotations

LOST_AFTER_S = 3.0  # unseen this long while the camera looks at the thing's spot: lost (design-notes §187)
PAN_LIMIT_DEG = 60.0  # the camera follows the way / the thing this far round at most while driving
DRIVE_PAN_STEP_DEG = 8.0  # ... in steps this big, not constantly (the games' person: PERSON_PAN_STEP_DEG)
TARGET_R_M = 0.12  # on the room map, the target's own marks (the ball is 12 cm) don't count as an obstacle
