"""ClaudeWriter (AI engine LLD §34.2, Plan T1): the program writer on the Anthropic SDK's async client - one
request per ask, the fixed system text cached, low effort, a JSON answer shape, the server-side refusal
fallback on. Never the sync client: the engine's event loop sends the drive frames."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import anthropic
import yaml

from conqueror_ai.app.talk_prompt import LogoPrompt
from conqueror_ai.domain.talk import (
    PROGRAM_MAX,
    SAY_MAX,
    Cannot,
    Failed,
    Program,
    Usage,
    WriteReply,
    WriteRequest,
)

MAX_TOKENS = 4000  # a program is at most 8 KB (the tank's check limit)
FALLBACK_BETA = "server-side-fallback-2026-07-01"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["program", "cannot"]},
        "program": {"type": "string"},
        "say": {"type": "string"},
    },
    "required": ["kind", "say"],
    "additionalProperties": False,
}
NO_MODEL = "no model set up"


@dataclass(frozen=True)
class TalkConfig:
    model: str = "claude-opus-5-5"
    effort: str = "low"
    limit_s: float = 12.0
    history: int = 6

    @staticmethod
    def load(path: Path) -> TalkConfig:
        raw = cast("dict[str, Any]", yaml.safe_load(path.read_text()) or {})
        d = TalkConfig()
        return TalkConfig(
            model=str(raw.get("model", d.model)),
            effort=str(raw.get("effort", d.effort)),
            limit_s=float(raw.get("limit_s", d.limit_s)),
            history=int(raw.get("history", d.history)),
        )


def _answer(kind: str, program: str | None, say: str) -> str:
    obj: dict[str, str] = {"kind": kind, "say": say}
    if program is not None:
        obj["program"] = program
    return json.dumps(obj, sort_keys=True)


def messages_for(req: WriteRequest) -> list[dict[str, str]]:
    """The earlier turns as user / assistant pairs, then this request (with the program now and, on a fix, the
    checker's messages)."""
    out: list[dict[str, str]] = []
    for t in req.history:
        out.append({"role": "user", "content": f"Request: {t.text}"})
        out.append(
            {"role": "assistant", "content": _answer("program" if t.program else "cannot", t.program, t.say)}
        )
    parts: list[str] = []
    if req.base:
        parts.append(f"The program now:\n{req.base.rstrip()}\n")
    parts.append(f"Request: {req.text}")
    if req.fix:
        lines = "\n".join(f"line {d.line} col {d.col}: {d.msg} ({d.code})" for d in req.fix)
        parts.append(
            f"The tank's checker found mistakes in your last program:\n{lines}\nAnswer with it corrected."
        )
    out.append({"role": "user", "content": "\n".join(parts)})
    return out


class ClaudeWriter:
    def __init__(
        self, cfg: TalkConfig, prompt: LogoPrompt, client: anthropic.AsyncAnthropic | None = None
    ) -> None:
        self.cfg = cfg
        self.prompt = prompt
        self._client = client

    def _get_client(self) -> anthropic.AsyncAnthropic:
        if self._client is None:
            self._client = (
                anthropic.AsyncAnthropic()
            )  # credentials from the environment, resolved at the call
        return self._client

    async def write(self, req: WriteRequest) -> WriteReply:
        try:
            client = self._get_client().with_options(timeout=self.cfg.limit_s, max_retries=1)
            resp = await client.beta.messages.create(
                model=self.cfg.model,
                max_tokens=MAX_TOKENS,
                system=[
                    {
                        "type": "text",
                        "text": self.prompt.system(req.lib),
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=cast("Any", messages_for(req)),
                output_config=cast(
                    "Any", {"effort": self.cfg.effort, "format": {"type": "json_schema", "schema": SCHEMA}}
                ),
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.CredentialsError):
            return Failed(NO_MODEL)
        except TypeError as e:  # the SDK's "Could not resolve authentication method": no credentials at all
            if "authentication" in str(e).lower():
                return Failed(NO_MODEL)
            raise
        except (anthropic.APITimeoutError, anthropic.APIConnectionError):
            return Failed("no answer")
        except anthropic.RateLimitError:
            return Failed("busy, try again")
        except anthropic.APIStatusError as e:
            return Failed(f"the model said {e.status_code}")
        except (
            anthropic.APIError
        ):  # any other SDK error (a reply that does not validate, ...): final review I4
            return Failed("a bad answer")
        return self._read(resp)

    @staticmethod
    def _read(resp: Any) -> WriteReply:
        usage = _usage(getattr(resp, "usage", None))
        stop = getattr(resp, "stop_reason", None)
        if stop == "refusal":
            return Cannot("I can't help with that.", usage)
        if stop == "max_tokens":
            return Failed("a bad answer")
        text = next((b.text for b in getattr(resp, "content", []) if getattr(b, "type", "") == "text"), None)
        try:
            obj = json.loads(text) if text is not None else None
        except json.JSONDecodeError:
            obj = None
        if not isinstance(obj, dict):
            return Failed("a bad answer")
        got = cast("dict[str, Any]", obj)
        say, kind, program = got.get("say"), got.get("kind"), got.get("program")
        if not isinstance(say, str) or not say.strip() or len(say) > SAY_MAX:
            return Failed("a bad answer")
        if kind == "cannot":
            return Cannot(say, usage)
        if kind != "program" or not isinstance(program, str) or not program.strip():
            return Failed("a bad answer")
        if len(program.encode()) > PROGRAM_MAX:
            return Failed("a bad answer")
        return Program(program, say, usage)


def _usage(u: Any) -> Usage:
    if u is None:
        return Usage()

    def n(name: str) -> int:
        v = getattr(u, name, None)
        return int(v) if isinstance(v, int) else 0

    return Usage(
        n("input_tokens"), n("output_tokens"), n("cache_read_input_tokens"), n("cache_creation_input_tokens")
    )
