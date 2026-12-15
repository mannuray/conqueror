"""PlatformIO post-build step: fail the build when the firmware is over its budget (review 2026-12-14 B4).

Runs scripts/size_gate.py on the linked ELF of this env (the limits live there, LLD §9.20 / uno-lite §2)."""

import subprocess
import sys
from pathlib import Path

Import("env")  # noqa: F821 - SCons injects it

GATE = Path(env.subst("$PROJECT_DIR")) / "scripts" / "size_gate.py"  # noqa: F821


def _gate(target, source, env):  # noqa: ARG001 - SCons action signature
    return subprocess.call([sys.executable, str(GATE), env["PIOENV"]])  # non-zero fails the build


env.AddPostAction("$BUILD_DIR/${PROGNAME}.elf", env.VerboseAction(_gate, "size gate $PIOENV"))  # noqa: F821
