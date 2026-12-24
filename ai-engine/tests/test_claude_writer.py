"""ClaudeWriter (AI engine LLD §34.2, Plan T1 Task 3): one request per ask on the async SDK client, faked here
at `beta.messages.create` - nothing billed."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from conqueror_ai.adapters.claude_writer import ClaudeWriter, TalkConfig
from conqueror_ai.app.talk_prompt import EXAMPLES, SPEC_DIR, LogoPrompt
from conqueror_ai.domain.talk import Cannot, Diag, Failed, Program, Turn, WriteRequest

CFG = TalkConfig(model="claude-opus-5-5", effort="low", limit_s=12.0, history=6)
REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def reply(obj: Any, stop: str = "end_turn") -> SimpleNamespace:
    text = obj if isinstance(obj, str) else json.dumps(obj)
    usage = SimpleNamespace(
        input_tokens=10, output_tokens=20, cache_read_input_tokens=900, cache_creation_input_tokens=0
    )
    return SimpleNamespace(
        stop_reason=stop,
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        usage=usage,
    )


class FakeClient:
    def __init__(self, answer: Any = None, error: BaseException | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.answer, self.error = answer, error
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))
        self.options: dict[str, Any] = {}

    def with_options(self, **kw: Any) -> FakeClient:
        self.options = kw
        return self

    async def _create(self, **kw: Any) -> Any:
        self.calls.append(kw)
        if self.error is not None:
            raise self.error
        return self.answer


def writer(client: FakeClient) -> ClaudeWriter:
    prompt = LogoPrompt(SPEC_DIR, EXAMPLES, lambda: ["ball"])
    return ClaudeWriter(CFG, prompt, client)  # type: ignore[arg-type]


GOOD = {"kind": "program", "program": "FORWARD 20\n", "say": "I'll drive 20 cm."}


async def test_the_request_is_cached_low_effort_with_the_schema_and_the_fallback() -> None:
    c = FakeClient(reply(GOOD))
    hist = (Turn("draw a square", "REPEAT 4 [ FORWARD 30 RIGHT 90 ]\n", "A square."),)
    out = await writer(c).write(
        WriteRequest("faster", base="REPEAT 4 [ FORWARD 30 RIGHT 90 ]\n", history=hist)
    )
    assert isinstance(out, Program) and out.program == "FORWARD 20\n" and out.usage.cache_read == 900
    kw = c.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert kw["output_config"]["effort"] == "low"
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    roles = [m["role"] for m in kw["messages"]]
    assert roles == ["user", "assistant", "user"]
    assert "draw a square" in kw["messages"][0]["content"]
    last = kw["messages"][-1]["content"]
    assert "faster" in last and "The program now" in last and "REPEAT 4" in last
    assert c.options["timeout"] == 12.0


async def test_a_fix_sends_the_checkers_messages() -> None:
    c = FakeClient(reply(GOOD))
    await writer(c).write(WriteRequest("go", fix=(Diag(2, 1, 7001, "I don't know how to FROB."),)))
    last = c.calls[0]["messages"][-1]["content"]
    assert "line 2" in last and "FROB" in last and "7001" in last


async def test_the_library_switch_picks_the_system_text() -> None:
    c = FakeClient(reply(GOOD))
    w = writer(c)
    await w.write(WriteRequest("go", lib=False))
    await w.write(WriteRequest("go", lib=True))
    assert c.calls[0]["system"][0]["text"] != c.calls[1]["system"][0]["text"]


async def test_cannot() -> None:
    out = await writer(FakeClient(reply({"kind": "cannot", "say": "I can't climb."}))).write(
        WriteRequest("climb")
    )
    assert out == Cannot("I can't climb.", out.usage) if isinstance(out, Cannot) else False


async def test_a_refusal_is_cannot() -> None:
    out = await writer(FakeClient(reply("", stop="refusal"))).write(WriteRequest("x"))
    assert isinstance(out, Cannot) and out.say == "I can't help with that."


@pytest.mark.parametrize(
    "bad",
    [
        reply("not json"),
        reply({"kind": "program", "say": "no program"}),
        reply({"kind": "program", "program": "   ", "say": "empty"}),
        reply({"kind": "program", "program": "FORWARD 1\n" * 1000, "say": "too long"}),
        reply({"kind": "program", "program": "FORWARD 1", "say": "x" * 201}),
        reply({"kind": "dance", "say": "?"}),
        reply(GOOD, stop="max_tokens"),
    ],
)
async def test_a_bad_answer_fails(bad: SimpleNamespace) -> None:
    out = await writer(FakeClient(bad)).write(WriteRequest("x"))
    assert isinstance(out, Failed)


@pytest.mark.parametrize(
    ("error", "why"),
    [
        (
            anthropic.AuthenticationError("no", response=httpx2.Response(401, request=REQ), body=None),
            "no model set up",
        ),
        (TypeError("Could not resolve authentication method. Expected one of api_key"), "no model set up"),
        (anthropic.APITimeoutError(request=REQ), "no answer"),
        (anthropic.APIConnectionError(request=REQ), "no answer"),
        (
            anthropic.RateLimitError("slow", response=httpx2.Response(429, request=REQ), body=None),
            "busy, try again",
        ),
        (  # final review I4: any other SDK error is a page message, never a stuck "thinking"
            anthropic.APIResponseValidationError(response=httpx2.Response(200, request=REQ), body=None),
            "a bad answer",
        ),
    ],
)
async def test_sdk_errors_become_failed(error: BaseException, why: str) -> None:
    out = await writer(FakeClient(error=error)).write(WriteRequest("x"))
    assert out == Failed(why)


def test_the_config_file_loads() -> None:
    cfg = TalkConfig.load(Path(__file__).resolve().parents[1] / "config" / "talk.yaml")
    assert cfg.model == "claude-opus-5-5" and cfg.effort == "low" and cfg.limit_s == 12.0 and cfg.history == 6


async def test_no_sdk_retry_since_a_second_try_cannot_fit_in_the_ask_limit() -> None:
    """Review 2026-12-24: Talk gives an ask 15 s and a try may take limit_s (12 s), so an SDK retry
    could never finish - the page says the ask failed and the person asks again."""
    c = FakeClient(reply(GOOD))
    await writer(c).write(WriteRequest("drive"))
    assert c.options["max_retries"] == 0
