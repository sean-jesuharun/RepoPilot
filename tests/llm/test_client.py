"""Tests for repopilot.llm.client.

All HTTP traffic goes through httpx.MockTransport; no real API calls are made.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tenacity import wait_fixed, wait_none

import repopilot.llm.client as client_module
from repopilot.exceptions import ModelError
from repopilot.llm.client import (
    INVALID_ARGUMENTS_KEY,
    LLMClient,
    _RetryableError,
    retry_after_seconds,
    wait_retry_after,
)
from repopilot.models import (
    Message,
    MessageRole,
    ModelConfig,
    ToolCall,
    ToolDefinition,
    ToolParameter,
)

READ_TOOL = ToolDefinition(
    name="read_file_lines",
    description="Read a range of lines from a file.",
    parameters=[
        ToolParameter(name="path", type="string", description="Path."),
        ToolParameter(name="start_line", type="integer", description="Start.", required=False),
        ToolParameter(name="end_line", type="integer", description="End.", required=False),
    ],
)
GREP_TOOL = ToolDefinition(
    name="grep_search",
    description="Search for a pattern.",
    parameters=[
        ToolParameter(name="pattern", type="string", description="Regex."),
        ToolParameter(name="path", type="string", description="Dir.", required=False),
    ],
)
EDIT_TOOL = ToolDefinition(
    name="edit_file",
    description="Replace a string.",
    parameters=[
        ToolParameter(name="path", type="string", description="Path."),
        ToolParameter(name="old_str", type="string", description="Old."),
        ToolParameter(name="new_str", type="string", description="New."),
    ],
)
TOOLS = [READ_TOOL, GREP_TOOL, EDIT_TOOL]
MESSAGES = [
    Message(role=MessageRole.SYSTEM, content="You are RepoPilot."),
    Message(role=MessageRole.USER, content="Fix divide()."),
]


def completion(
    content: str | None = "",
    tool_calls: list[dict[str, Any]] | None = None,
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build an OpenAI-style chat completion response body."""
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    body: dict[str, Any] = {"choices": [{"index": 0, "message": message}]}
    if usage is not None:
        body["usage"] = usage
    return body


def native_call(call_id: str, name: str, arguments: Any) -> dict[str, Any]:
    """Build one native tool_calls entry."""
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


class Recorder:
    """MockTransport handler that replays scripted responses and records requests."""

    def __init__(self, responses: list[httpx.Response | Exception]) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def payloads(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]


@pytest.fixture
def make_client() -> Callable[..., tuple[LLMClient, Recorder]]:
    def factory(
        responses: list[httpx.Response | Exception], **config: Any
    ) -> tuple[LLMClient, Recorder]:
        recorder = Recorder(responses)
        http = httpx.AsyncClient(transport=httpx.MockTransport(recorder))
        client = LLMClient(ModelConfig(**config), http_client=http, retry_wait=wait_none())
        return client, recorder

    return factory


@pytest.fixture
def client() -> LLMClient:
    return LLMClient(ModelConfig(), http_client=httpx.AsyncClient(), retry_wait=wait_none())


# --- Plan §5.3 tests ---


def test_format_tools_produces_openai_schema(client: LLMClient) -> None:
    mode = ToolParameter(
        name="mode", type="string", description="M.", required=False, enum=["a", "b"]
    )
    tool = ToolDefinition(name="t", description="d", parameters=[*READ_TOOL.parameters, mode])
    (formatted,) = client.format_tools_for_model([tool])
    assert formatted == {
        "type": "function",
        "function": {
            "name": "t",
            "description": "d",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path."},
                    "start_line": {"type": "integer", "description": "Start."},
                    "end_line": {"type": "integer", "description": "End."},
                    "mode": {"type": "string", "description": "M.", "enum": ["a", "b"]},
                },
                "required": ["path"],
            },
        },
    }


def test_parse_native_tool_calls(client: LLMClient) -> None:
    raw = completion(
        content=None,
        tool_calls=[
            native_call("call_1", "read_file_lines", '{"path": "src/a.py", "end_line": 5}')
        ],
    )
    (call,) = client.parse_tool_calls(raw, TOOLS)
    assert call == ToolCall(
        tool_name="read_file_lines", arguments={"path": "src/a.py", "end_line": 5}, call_id="call_1"
    )


def test_parse_xml_embedded_tool_calls(client: LLMClient) -> None:
    content = (
        "Let me look at the file.\n<tool_call>\n"
        '{"name": "read_file_lines", "arguments": {"path": "src/calculator/math_ops.py"}}\n'
        "</tool_call>"
    )
    (call,) = client.parse_tool_calls(completion(content=content), TOOLS)
    assert call.tool_name == "read_file_lines"
    assert call.arguments == {"path": "src/calculator/math_ops.py"}
    assert call.call_id.startswith("call_")


def test_parse_qwen3_coder_xml_tool_calls(client: LLMClient) -> None:
    content = (
        "<tool_call>\n<function=edit_file>\n"
        "<parameter=path>\nsrc/math_ops.py\n</parameter>\n"
        "<parameter=old_str>\n    return a / b\n</parameter>\n"
        "<parameter=new_str>\n    if b == 0:\n        raise DivisionByZeroError()\n"
        "    return a / b\n</parameter>\n"
        "</function>\n</tool_call>\n"
        "<tool_call>\n<function=read_file_lines>\n"
        "<parameter=path>\nsrc/math_ops.py\n</parameter>\n"
        "<parameter=start_line>\n10\n</parameter>\n"
        "</function>\n</tool_call>"
    )
    edit, read = client.parse_tool_calls(completion(content=content), TOOLS)
    assert edit.tool_name == "edit_file"
    assert edit.arguments == {
        "path": "src/math_ops.py",
        "old_str": "    return a / b",
        "new_str": "    if b == 0:\n        raise DivisionByZeroError()\n    return a / b",
    }
    # Converted to the schema's integer type, like vLLM's qwen3_coder parser.
    assert read.arguments == {"path": "src/math_ops.py", "start_line": 10}
    assert edit.call_id != read.call_id


def test_parse_json_embedded_tool_calls(client: LLMClient) -> None:
    content = (
        "I'll search for it.\n```json\n"
        '{"name": "grep_search", "arguments": {"pattern": "def divide", "path": "src"}}\n```'
    )
    (call,) = client.parse_tool_calls(completion(content=content), TOOLS)
    assert call.tool_name == "grep_search"
    assert call.arguments == {"pattern": "def divide", "path": "src"}


def test_parse_no_tool_calls_returns_empty(client: LLMClient) -> None:
    assert client.parse_tool_calls(completion(content="The bug is in divide()."), TOOLS) == []
    assert client.parse_tool_calls(completion(content=None), TOOLS) == []


async def test_parse_no_tool_calls_returns_none(make_client: Callable) -> None:
    client, _ = make_client([httpx.Response(200, json=completion(content="Done exploring."))])
    message, *_ = await client.chat(MESSAGES, TOOLS)
    assert message.tool_calls is None
    assert message.content == "Done exploring."
    assert message.role is MessageRole.ASSISTANT


async def test_chat_returns_token_counts(make_client: Callable) -> None:
    body = completion(content="hi", usage={"prompt_tokens": 1234, "completion_tokens": 56})
    client, _ = make_client([httpx.Response(200, json=body)])
    _, prompt_tokens, completion_tokens, duration_ms = await client.chat(MESSAGES)
    assert (prompt_tokens, completion_tokens) == (1234, 56)
    assert duration_ms >= 0.0


async def test_chat_retries_on_429(make_client: Callable) -> None:
    client, recorder = make_client(
        [
            httpx.Response(429, text="rate limited"),
            httpx.Response(429, text="rate limited"),
            httpx.Response(200, json=completion(content="ok")),
        ]
    )
    message, *_ = await client.chat(MESSAGES)
    assert message.content == "ok"
    assert len(recorder.requests) == 3


async def test_chat_raises_on_persistent_error(make_client: Callable) -> None:
    client, recorder = make_client([httpx.Response(500, text="boom")])
    with pytest.raises(ModelError, match=r"after 5 attempts.*HTTP 500"):
        await client.chat(MESSAGES)
    assert len(recorder.requests) == 5


def test_multiple_tool_calls_in_one_response(client: LLMClient) -> None:
    raw = completion(
        tool_calls=[
            native_call("a", "read_file_lines", '{"path": "src/a.py"}'),
            native_call("b", "grep_search", '{"pattern": "divide"}'),
        ]
    )
    calls = client.parse_tool_calls(raw, TOOLS)
    assert [(c.call_id, c.tool_name) for c in calls] == [
        ("a", "read_file_lines"),
        ("b", "grep_search"),
    ]
    assert calls[1].arguments == {"pattern": "divide"}


# --- Native parsing edge cases ---


def test_native_arguments_already_a_dict(client: LLMClient) -> None:
    raw = completion(tool_calls=[native_call("x", "grep_search", {"pattern": "foo"})])
    assert client.parse_tool_calls(raw)[0].arguments == {"pattern": "foo"}


def test_native_invalid_json_arguments_are_flagged(client: LLMClient) -> None:
    raw = completion(tool_calls=[native_call("x", "grep_search", '{"pattern": "foo"')])
    (call,) = client.parse_tool_calls(raw, TOOLS)
    assert call.arguments == {INVALID_ARGUMENTS_KEY: '{"pattern": "foo"'}
    assert client.validate_tool_call(call, TOOLS) == ["grep_search: arguments are not valid JSON"]


def test_native_missing_id_gets_generated(client: LLMClient) -> None:
    raw = completion(tool_calls=[{"type": "function", "function": {"name": "grep_search"}}])
    (call,) = client.parse_tool_calls(raw)
    assert call.call_id.startswith("call_")
    assert call.arguments == {}


def test_parse_accepts_bare_message_dict(client: LLMClient) -> None:
    message = {"role": "assistant", "tool_calls": [native_call("m", "grep_search", "{}")]}
    assert client.parse_tool_calls(message)[0].call_id == "m"


# --- Text-embedded parsing edge cases ---


def test_qwen3_coder_without_tool_call_wrapper(client: LLMClient) -> None:
    content = "<function=grep_search>\n<parameter=pattern>\nclass Foo\n</parameter>\n</function>"
    (call,) = client.parse_tool_calls(completion(content=content), TOOLS)
    assert call.arguments == {"pattern": "class Foo"}


def test_qwen3_coder_unclosed_parameter(client: LLMClient) -> None:
    content = (
        "<tool_call>\n<function=grep_search>\n<parameter=pattern>\nx\n</function>\n</tool_call>"
    )
    (call,) = client.parse_tool_calls(completion(content=content), TOOLS)
    assert call.arguments == {"pattern": "x"}


def test_qwen3_coder_bad_integer_stays_text_and_is_flagged(client: LLMClient) -> None:
    content = (
        "<tool_call><function=read_file_lines><parameter=path>\na.py\n</parameter>"
        "<parameter=start_line>\nten\n</parameter></function></tool_call>"
    )
    (call,) = client.parse_tool_calls(completion(content=content), TOOLS)
    assert call.arguments["start_line"] == "ten"
    assert client.validate_tool_call(call, TOOLS) == [
        "read_file_lines: parameter 'start_line' should be integer, got str"
    ]


def test_json_function_wrapper_and_list(client: LLMClient) -> None:
    content = json.dumps(
        [
            {
                "type": "function",
                "function": {"name": "grep_search", "arguments": {"pattern": "a"}},
            },
            {"name": "read_file_lines", "parameters": {"path": "b.py"}},
        ]
    )
    calls = client.parse_tool_calls(completion(content=content), TOOLS)
    assert [(c.tool_name, c.arguments) for c in calls] == [
        ("grep_search", {"pattern": "a"}),
        ("read_file_lines", {"path": "b.py"}),
    ]


def test_json_with_unknown_tool_name_is_ignored(client: LLMClient) -> None:
    content = 'Example config: {"name": "my-project", "arguments": {"debug": true}}'
    assert client.parse_tool_calls(completion(content=content), TOOLS) == []


def test_json_without_tools_requires_arguments_field(client: LLMClient) -> None:
    assert client.parse_tool_calls(completion(content='{"name": "Alice"}')) == []
    (call,) = client.parse_tool_calls(completion(content='{"name": "x", "arguments": {}}'))
    assert call.tool_name == "x"


async def test_chat_strips_tool_call_markup_from_content(make_client: Callable) -> None:
    content = (
        "Reading it now.\n<tool_call>\n"
        '{"name": "read_file_lines", "arguments": {"path": "a.py"}}\n</tool_call>'
    )
    client, _ = make_client([httpx.Response(200, json=completion(content=content))])
    message, *_ = await client.chat(MESSAGES, TOOLS)
    assert message.content == "Reading it now."
    assert message.tool_calls is not None
    assert message.tool_calls[0].tool_name == "read_file_lines"


# --- Payload & provider quirks ---


async def test_openrouter_payload(make_client: Callable) -> None:
    client, recorder = make_client(
        [httpx.Response(200, json=completion(content="x"))], temperature=0.2
    )
    await client.chat(MESSAGES, TOOLS)
    (payload,) = recorder.payloads
    assert recorder.requests[0].url == "https://openrouter.ai/api/v1/chat/completions"
    assert payload["model"] == "qwen/qwen3-coder"
    assert payload["temperature"] == 0.2
    assert payload["max_completion_tokens"] == 8192
    assert "max_tokens" not in payload
    assert payload["tool_choice"] == "auto"
    assert [t["function"]["name"] for t in payload["tools"]] == [t.name for t in TOOLS]
    assert payload["messages"] == [
        {"role": "system", "content": "You are RepoPilot."},
        {"role": "user", "content": "Fix divide()."},
    ]


async def test_ollama_payload_uses_max_tokens_and_no_tool_choice(make_client: Callable) -> None:
    client, recorder = make_client(
        [httpx.Response(200, json=completion(content="x"))],
        provider="ollama",
        base_url="http://localhost:11434/v1/",
        model_name="qwen3-coder:30b",
    )
    await client.chat(MESSAGES, TOOLS, tool_choice="required")
    (payload,) = recorder.payloads
    assert recorder.requests[0].url == "http://localhost:11434/v1/chat/completions"
    assert payload["max_tokens"] == 8192
    assert "max_completion_tokens" not in payload
    assert "tool_choice" not in payload
    assert "tools" in payload


async def test_together_payload_uses_max_tokens(make_client: Callable) -> None:
    client, recorder = make_client(
        [httpx.Response(200, json=completion(content="x"))], provider="together"
    )
    await client.chat(MESSAGES, TOOLS)
    (payload,) = recorder.payloads
    assert payload["max_tokens"] == 8192
    assert payload["tool_choice"] == "auto"


async def test_no_tools_omits_tools_and_tool_choice(make_client: Callable) -> None:
    client, recorder = make_client([httpx.Response(200, json=completion(content="x"))])
    await client.chat(MESSAGES)
    assert "tools" not in recorder.payloads[0]
    assert "tool_choice" not in recorder.payloads[0]


async def test_named_tool_choice(make_client: Callable) -> None:
    client, recorder = make_client([httpx.Response(200, json=completion(content="x"))])
    await client.chat(MESSAGES, TOOLS, tool_choice="grep_search")
    assert recorder.payloads[0]["tool_choice"] == {
        "type": "function",
        "function": {"name": "grep_search"},
    }


def test_format_messages_with_tool_calls_and_results() -> None:
    history = [
        Message(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=[
                ToolCall(tool_name="grep_search", arguments={"pattern": "a"}, call_id="c1")
            ],
        ),
        Message(
            role=MessageRole.TOOL, content="src/a.py:3: a", tool_call_id="c1", name="grep_search"
        ),
    ]
    assert LLMClient.format_messages(history) == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "grep_search", "arguments": '{"pattern": "a"}'},
                }
            ],
        },
        {"role": "tool", "content": "src/a.py:3: a", "tool_call_id": "c1"},
    ]


# --- Auth ---


async def test_auth_header_from_config(make_client: Callable) -> None:
    client, recorder = make_client(
        [httpx.Response(200, json=completion(content="x"))], api_key="sk-test-config"
    )
    await client.chat(MESSAGES)
    assert recorder.requests[0].headers["Authorization"] == "Bearer sk-test-config"


async def test_auth_header_from_env(make_client: Callable, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOPILOT_API_KEY", "sk-test-env")
    client, recorder = make_client([httpx.Response(200, json=completion(content="x"))])
    await client.chat(MESSAGES)
    assert recorder.requests[0].headers["Authorization"] == "Bearer sk-test-env"


async def test_no_auth_header_without_key(
    make_client: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("REPOPILOT_API_KEY", raising=False)
    client, recorder = make_client([httpx.Response(200, json=completion(content="x"))])
    await client.chat(MESSAGES)
    assert "Authorization" not in recorder.requests[0].headers


async def test_vercel_uses_its_own_key_never_the_default_one(
    make_client: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOPILOT_API_KEY", "sk-or-other-provider")
    monkeypatch.delenv("AI_GATEWAY_API_KEY", raising=False)
    client, recorder = make_client(
        [httpx.Response(200, json=completion(content="x"))] * 2, provider="vercel"
    )
    await client.chat(MESSAGES)
    assert "Authorization" not in recorder.requests[0].headers  # OpenRouter key not sent.
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "vck-test")
    await client.chat(MESSAGES)
    assert recorder.requests[1].headers["Authorization"] == "Bearer vck-test"


async def test_vercel_payload_uses_max_tokens_and_tool_choice(make_client: Callable) -> None:
    client, recorder = make_client(
        [httpx.Response(200, json=completion(content="x"))], provider="vercel", api_key="k"
    )
    await client.chat(MESSAGES, tools=[READ_TOOL])
    payload = json.loads(recorder.requests[0].content)
    assert payload["max_tokens"] == 8192
    assert "max_completion_tokens" not in payload
    assert payload["tool_choice"] == "auto"


# --- Rate limits (F21) ---

VERCEL_429_TEXT = (
    '{"error":{"message":"Rate limit exceeded for alibaba/qwen3-coder-next for provider '
    "bedrock: this team's limit of 5 requests per minute (across all regions) was reached. "
    'Retry after 60s.","type":"rate_limit_exceeded"}}'
)


def test_retry_after_from_header_then_body() -> None:
    assert retry_after_seconds(httpx.Response(429, headers={"retry-after": "7"})) == 7.0
    assert retry_after_seconds(httpx.Response(429, text=VERCEL_429_TEXT)) == 60.0
    assert retry_after_seconds(httpx.Response(503, text="busy")) is None


def test_wait_retry_after_uses_server_value_capped_else_fallback() -> None:
    def state(exc: Exception) -> SimpleNamespace:
        return SimpleNamespace(outcome=SimpleNamespace(exception=lambda: exc))

    wait = wait_retry_after(wait_fixed(3), cap=120)
    assert wait(state(_RetryableError("429", retry_after=60))) == 60
    assert wait(state(_RetryableError("429", retry_after=600))) == 120
    assert wait(state(_RetryableError("timeout"))) == 3


async def test_429_retry_carries_server_wait(make_client: Callable) -> None:
    client, _ = make_client(
        [httpx.Response(429, text=VERCEL_429_TEXT), httpx.Response(200, json=completion("x"))]
    )
    with pytest.raises(_RetryableError) as info:
        await client._post_once({})
    assert info.value.retry_after == 60.0


async def test_requests_are_paced(make_client: Callable, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", fake_sleep)
    client, recorder = make_client(
        [httpx.Response(200, json=completion(content="x"))] * 2, min_request_interval_seconds=13
    )
    await client.chat(MESSAGES)
    await client.chat(MESSAGES)
    assert len(recorder.requests) == 2
    assert len(sleeps) == 1 and 12.0 < sleeps[0] <= 13.0  # Only the second call waits.


# --- Errors & retries ---


async def test_client_error_is_not_retried(make_client: Callable) -> None:
    client, recorder = make_client([httpx.Response(401, text="bad key")])
    with pytest.raises(ModelError, match="HTTP 401"):
        await client.chat(MESSAGES)
    assert len(recorder.requests) == 1


async def test_transport_error_is_retried(make_client: Callable) -> None:
    client, recorder = make_client(
        [httpx.ConnectError("refused"), httpx.Response(200, json=completion(content="ok"))]
    )
    message, *_ = await client.chat(MESSAGES)
    assert message.content == "ok"
    assert len(recorder.requests) == 2


async def test_http_200_with_error_body(make_client: Callable) -> None:
    client, recorder = make_client(
        [
            httpx.Response(200, json={"error": {"code": 502, "message": "upstream"}}),
            httpx.Response(200, json={"error": {"code": 400, "message": "bad request"}}),
        ]
    )
    with pytest.raises(ModelError, match="bad request"):
        await client.chat(MESSAGES)
    assert len(recorder.requests) == 2  # 502 retried, 400 not


async def test_response_without_choices_raises(make_client: Callable) -> None:
    client, _ = make_client([httpx.Response(200, json={"choices": []})])
    with pytest.raises(ModelError, match="no choices"):
        await client.chat(MESSAGES)


async def test_non_json_response_raises(make_client: Callable) -> None:
    client, _ = make_client([httpx.Response(200, text="<html>oops</html>")])
    with pytest.raises(ModelError, match="not JSON"):
        await client.chat(MESSAGES)


async def test_missing_usage_gives_zero_tokens(make_client: Callable) -> None:
    client, _ = make_client([httpx.Response(200, json=completion(content="x"))])
    _, prompt_tokens, completion_tokens, _ = await client.chat(MESSAGES)
    assert (prompt_tokens, completion_tokens) == (0, 0)


# --- Schema validation ---


def test_validate_tool_call_reports_problems(client: LLMClient) -> None:
    call = ToolCall(
        tool_name="read_file_lines", arguments={"start_line": True, "extra": 1}, call_id="c"
    )
    assert client.validate_tool_call(call, TOOLS) == [
        "read_file_lines: missing required parameter 'path'",
        "read_file_lines: parameter 'start_line' should be integer, got bool",
        "read_file_lines: unexpected parameter 'extra'",
    ]
    assert client.validate_tool_call(ToolCall(tool_name="rm", arguments={}), TOOLS) == [
        "unknown tool 'rm'"
    ]
    good = ToolCall(tool_name="grep_search", arguments={"pattern": "x"})
    assert client.validate_tool_call(good, TOOLS) == []


async def test_chat_logs_schema_mismatch(
    make_client: Callable, caplog: pytest.LogCaptureFixture
) -> None:
    body = completion(tool_calls=[native_call("c", "edit_file", '{"path": "a.py"}')])
    client, _ = make_client([httpx.Response(200, json=body)])
    with caplog.at_level(logging.WARNING, logger="repopilot.llm.client"):
        message, *_ = await client.chat(MESSAGES, TOOLS)
    assert message.tool_calls is not None  # Still returned; the router decides.
    assert "missing required parameter 'old_str'" in caplog.text


async def test_client_context_manager_closes_owned_http_client() -> None:
    async with LLMClient(ModelConfig()) as client:
        http = client._http
        assert not http.is_closed
    assert http.is_closed


def test_qwen3_coder_value_types_follow_schema(client: LLMClient) -> None:
    tool = ToolDefinition(
        name="configure",
        description="d",
        parameters=[
            ToolParameter(name="ratio", type="number", description="r"),
            ToolParameter(name="whole", type="number", description="w"),
            ToolParameter(name="flag", type="boolean", description="f"),
            ToolParameter(name="opts", type="object", description="o"),
            ToolParameter(name="items", type="array", description="i"),
            ToolParameter(name="note", type="string", description="n"),
        ],
    )
    content = (
        "<tool_call><function=configure>"
        "<parameter=ratio>\n0.5\n</parameter>"
        "<parameter=whole>\n3.0\n</parameter>"
        "<parameter=flag>\nTrue\n</parameter>"
        '<parameter=opts>\n{"a": 1}\n</parameter>'
        "<parameter=items>\n['x', 'y']\n</parameter>"
        "<parameter=note>\nnull\n</parameter>"
        "</function></tool_call>"
    )
    (call,) = client.parse_tool_calls(completion(content=content), [tool])
    assert call.arguments == {
        "ratio": 0.5,
        "whole": 3,
        "flag": True,
        "opts": {"a": 1},
        "items": ["x", "y"],  # Python literal fallback, as in vLLM's parser
        "note": None,
    }
