"""The comparison's canary (Plan S1): sleeps 10 ms in a loop and logs every wake more than 100 ms late,
`<monotonic> late <ms>`. A late wake means the laptop took the CPU away from everyone, not the engine."""

import sys
import time

LATE_S = 0.1

with open(sys.argv[1], "w", buffering=1) as out:
    while True:
        t = time.monotonic()
        time.sleep(0.01)
        late = time.monotonic() - t - 0.01
        if late > LATE_S:
            out.write(f"{time.monotonic():.3f} late {late * 1000:.0f}\n")
