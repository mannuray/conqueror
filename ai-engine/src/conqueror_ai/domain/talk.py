"""Talk to it (Spec 13, AI engine LLD §34.2): what the program writer is asked and what it answers. Pure."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

PROGRAM_MAX = 8192  # the tank's check limit (words.yaml limits.source_bytes)
SAY_MAX = 200
TEXT_MAX = 500
DIAGS_MAX = 20


@dataclass(frozen=True)
class Diag:
    """One of the tank checker's messages (POST /logo/check's diags)."""

    line: int
    col: int
    code: int
    msg: str


@dataclass(frozen=True)
class Turn:
    """An earlier request on this page and what came of it (the program, or None for a cannot)."""

    text: str
    program: str | None
    say: str


@dataclass(frozen=True)
class WriteRequest:
    text: str
    base: str | None = None  # the editor's AI draft now: a follow-up builds on it (the learner's edits kept)
    lib: bool = False  # the developer switch logo_lib: the library's words may be used
    history: tuple[Turn, ...] = ()
    fix: tuple[Diag, ...] | None = None  # the checker's messages on the last answer: one try to fix it


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0


@dataclass(frozen=True)
class Program:
    program: str
    say: str
    usage: Usage = Usage()


@dataclass(frozen=True)
class Cannot:
    say: str
    usage: Usage = Usage()


@dataclass(frozen=True)
class Failed:
    why: str  # "no model set up", "no answer", "busy, try again", "a bad answer", ...


WriteReply = Program | Cannot | Failed


class ProgramWriter(Protocol):
    """A language model that answers a request with a Tank Logo program (or a reason it cannot)."""

    async def write(self, req: WriteRequest) -> WriteReply: ...
