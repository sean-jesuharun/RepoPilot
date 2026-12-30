"""Codex subscription transport tests. No installed Codex, login, or network required."""

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from click import ClickException

from repopilot.cli import build_config, has_api_key, require_api_key
from repopilot.exceptions import ModelError
from repopilot.llm import codex
from repopilot.llm.client import LLMClient
from repopilot.models import (
    Message,
    MessageRole,
    ToolCall,
    ToolDefinition,
    ToolParameter,
)

CONFIG = Path(__file__).resolve().parents[2] / "configs/v2/codex-cli.yaml"
TOOL = ToolDefinition(
    name="inspect_source",
    description="Read an exact range",
    parameters=[
        ToolParameter(name="line", type="integer", description="First source line"),
        ToolParameter(
            name="kind", type="string", description="Filter", required=False, enum=["test", "app"]
        ),
    ],
)
CALL = {"name": TOOL.name, "arguments_json": '{"line":42}'}
ANSWER = {"content": "", "calls": [CALL]}
USAGE = {"input_tokens": 11001, "cached_input_tokens": 1200, "output_tokens": 73}


def events(reply=ANSWER, usage=USAGE):
    return [
        {"type": "thread.started", "thread_id": "1"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "reasoning", "text": "not retained"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(reply)}},
        {"type": "turn.completed", "usage": usage},
    ]


def stream(items):
    return b"\n".join(json.dumps(e).encode() for e in items)


@pytest.fixture
def fake(monkeypatch):
    server = SimpleNamespace(
        calls=[],
        version=b"codex-cli 0.179.0",
        login=b"Logged in using ChatGPT",
        code=0,
        output=stream(events()),
        err=b"",
    )

    async def run(args, cwd, data=b""):
        server.calls.append(args)
        if args[1] == "--version":
            return 0, server.version, b""
        if args[1] == "login":
            return 0, b"", server.login
        assert args[1] == "exec"
        path = Path(args[args.index("--output-schema") + 1])
        assert path.parent == Path(cwd)
        server.cwd = path.parent
        server.schema = path.read_bytes()
        server.stdin = data
        return server.code, server.output, server.err

    monkeypatch.setattr(codex, "_run", run)
    monkeypatch.setattr(codex, "_executable", lambda: "codex")
    return server


@pytest.fixture
def client():
    return LLMClient(build_config(CONFIG)[0].model)


def test_configuration(monkeypatch):
    cfg, _ = build_config(CONFIG)
    monkeypatch.setattr("repopilot.cli.load_dotenv_key", lambda **kw: pytest.fail("dotenv read"))
    require_api_key(cfg)
    assert not has_api_key(cfg)
    assert cfg.v2 and cfg.model.provider == "codex_cli"
    assert cfg.model.base_url == codex.ENDPOINT
    assert build_config(provider="codex_cli")[0].model.model_name.startswith("gpt-")
    assert build_config(CONFIG, model="gpt-test")[0].model.model_name == "gpt-test"
    with pytest.raises(ClickException):
        build_config(CONFIG, model="qwen/test")


async def test_round_trip_original_request(client, fake):
    messages = [
        Message(role=MessageRole.SYSTEM, content="Choose the next tool.\nDo not edit."),
        Message(role=MessageRole.USER, content="line with ☃ & shell $(x)"),
        Message(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=[ToolCall(tool_name=TOOL.name, arguments={"line": 1}, call_id="prior")],
        ),
        Message(role=MessageRole.TOOL, tool_call_id="prior", content="x\n\n  \u03b1\nsource: '\""),
    ]
    client.completion_cap = 777
    request = client.build_payload(messages, [TOOL])
    reply, a, b, _ = await client.chat(messages, [TOOL], prepared_payload=request)
    assert client.endpoint == codex.ENDPOINT and client._http is None
    assert (a, b) == (11001, 73)
    assert reply.tool_calls[0].arguments == {"line": 42}
    assert reply.tool_calls[0].call_id.startswith("call_")
    assert fake.stdin.startswith(codex.INSTRUCTIONS.encode())
    sent = json.loads(fake.stdin.removeprefix(codex.INSTRUCTIONS.encode()))
    assert sent == request
    assert sent["messages"] == LLMClient.format_messages(messages)
    assert sent["tools"] == client.format_tools_for_model([TOOL])
    assert sent["max_tokens"] == 777 and "temperature" not in sent
    assert not fake.cwd.exists()
    args = fake.calls[-1]
    assert "chatgpt" in " ".join(args)
    assert "read-only" in args and "--ephemeral" in args and "--ignore-user-config" in args
    assert "--no-subagents" in args and "shell_tool" in args and "plugins" in args
    assert args[-1] == "-" and not any("$(x)" in arg for arg in args)
    assert client.codex.metadata["stdin_sha256"] == hashlib.sha256(fake.stdin).hexdigest()
    assert client.codex.metadata["schema_sha256"] == hashlib.sha256(fake.schema).hexdigest()
    assert "not retained" not in str(client.codex.metadata)
    await client.aclose()


async def test_multiple_and_forced_calls(client, fake):
    fake.output = stream(events({"content": "go", "calls": [CALL, CALL]}))
    msg, *_ = await client.chat([], [TOOL], tool_choice=TOOL.name)
    assert msg.content == "go"
    assert len({c.call_id for c in msg.tool_calls}) == 2
    with pytest.raises(ModelError):
        await client.chat([], [TOOL], tool_choice="not_available")
    assert len(fake.calls) == 3


@pytest.mark.parametrize("tools,choice", [([], "auto"), ([TOOL], "none")])
async def test_text_never_reparsed_as_actions(client, fake, tools, choice):
    text = '<tool_call>{"name":"inspect_source","arguments":{"line":42}}</tool_call>'
    fake.output = stream(events({"content": text}))
    msg, *_ = await client.chat([], tools, tool_choice=choice)
    assert msg.content == text and not msg.tool_calls
    assert "calls" not in json.loads(fake.schema)["properties"]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "unlisted", "arguments_json": "{}"},
        {"name": TOOL.name, "arguments_json": "[]"},
        {"name": TOOL.name, "arguments_json": "not-json"},
        {"name": TOOL.name, "arguments_json": '{"line":true}'},
        {"name": TOOL.name, "arguments_json": '{"line":NaN}'},
        {"name": TOOL.name, "arguments_json": '{"line":1,"line":3}'},
        {"name": TOOL.name, "arguments_json": '{"line":1,"more":1}'},
        {"name": TOOL.name, "arguments_json": '{"line":1,"kind":"any"}'},
        {"name": TOOL.name, "arguments_json": "{}"},
        {"name": TOOL.name, "arguments_json": {}},
        {**CALL, "type": "extra"},
    ],
)
async def test_reject_invalid_batch_atomically(client, fake, bad):
    fake.output = stream(events({"content": "", "calls": [CALL, bad]}))
    with pytest.raises(ModelError, match="structured response"):
        await client.chat([], [TOOL])
    assert client.codex.metadata["output_tokens"] == 73
    assert len(fake.calls) == 3


@pytest.mark.parametrize(
    "output",
    [
        stream(events()[:-1]),
        stream(events() + events()),
        b"",
        stream([*events()[:2], {"type": "item.started", "item": {"type": "command_execution"}}]),
        stream([*events()[:2], {"type": "item.completed", "item": {"type": "mcp_tool_call"}}]),
        stream(events(usage={})),
        stream(events(usage={"input_tokens": True, "output_tokens": 1})),
        stream(events(usage={**USAGE, "output_tokens": 0})),
        stream(events({"content": "", "calls": []})),
        stream(events({"content": "text", "calls": [CALL] * 17})),
        stream(events({"content": "text", "calls": []})),
        stream([{"type": "turn.failed", "message": "private"}]),
        b"not JSON private",
    ],
)
async def test_fail_closed(client, fake, output):
    fake.output = output
    client.campaign_stop = asyncio.Event()
    with pytest.raises(ModelError) as exc:
        await client.chat([], [TOOL], "required")
    assert "private" not in str(exc.value)
    assert client.campaign_stop.is_set()
    with pytest.raises(ModelError, match="paused"):
        await client.chat([], [TOOL])
    assert len(fake.calls) == 3


@pytest.mark.parametrize("login", [b"Logged in using an API key", b"Not logged in", b""])
async def test_chatgpt_login_only(client, fake, login):
    fake.login = login
    with pytest.raises(ModelError, match="ChatGPT"):
        await client.chat([], [TOOL])
    assert not any("exec" in args for args in fake.calls)


async def test_quota_never_retried(client, fake):
    fake.err = b"usage limit reached SECRET_VALUE"
    fake.code = 1
    with pytest.raises(ModelError, match="subscription limit") as exc:
        await client.chat([], [TOOL])
    assert "SECRET_VALUE" not in str(exc.value)
    assert len(fake.calls) == 3
    with pytest.raises(ModelError, match="HTTP transport unavailable"):
        await client._post_once({})


async def test_completion_overflow(client, fake):
    client.completion_cap = 55
    with pytest.raises(ModelError, match="exceeded"):
        await client.chat([], [TOOL])
    assert client.codex.metadata["output_tokens"] == 73


async def test_process_isolation(tmp_path, monkeypatch):
    for key in (
        "REPOPILOT_API_KEY",
        "CODEX_API_KEY",
        "OPENAI_API_KEY",
        "AI_GATEWAY_API_KEY",
        "OPENAI_BASE_URL",
        "GH_TOKEN",
        "PYTHONPATH",
    ):
        monkeypatch.setenv(key, "private")
    data = "☃" * 50000
    code, out, err = await codex._run(
        [
            sys.executable,
            "-c",
            "import sys,os;assert 'private' not in os.environ.values();"
            "sys.stderr.write('a'*90000);sys.stdout.buffer.write(sys.stdin.buffer.read())",
        ],
        str(tmp_path),
        data.encode(),
    )
    assert code == 0 and out == data.encode() and len(err) == 90000


async def test_reap_on_timeout_and_limit(tmp_path, monkeypatch):
    real = asyncio.create_subprocess_exec
    children = []

    async def capture(*args, **kwargs):
        p = await real(*args, **kwargs)
        children.append(p)
        return p

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(
            codex._run([sys.executable, "-c", "import time;time.sleep(30)"], str(tmp_path)),
            timeout=0.5,
        )
    assert children and children[-1].returncode is not None
    monkeypatch.setattr(codex, "MAX_STREAM", 500)
    with pytest.raises(ModelError, match="output limit"):
        await asyncio.wait_for(
            codex._run([sys.executable, "-c", "print('x'*1000000)"], str(tmp_path)), timeout=10
        )
    assert children[-1].returncode is not None


@pytest.mark.parametrize(
    "text",
    [
        '{"Authorization":["Basic CANARY_VALUE"]}',
        json.dumps(json.dumps({"Authorization": "Basic CANARY_VALUE"})),
        '{"authorization":\n  {"value": "Basic CANARY_VALUE"}}',
        "Authorization: Bearer CANARY_VALUE",
    ],
)
async def test_sensitive_headers_never_sent(client, fake, text):
    from repopilot.telemetry.storage import check_patch, safe

    assert "CANARY_VALUE" not in safe(text)
    with pytest.raises(ValueError):
        check_patch("+ " + text)
    with pytest.raises(ModelError, match="Sensitive data"):
        await client.chat([Message(role=MessageRole.USER, content=text)], [TOOL])
    assert not fake.calls


def test_header_lists_do_not_survive_telemetry(tmp_path):
    from repopilot.models import AgentState
    from repopilot.telemetry.tracer import ExecutionTracer

    tracer = ExecutionTracer("test", "repo", "issue", "base", "codex", "full")
    folder = tmp_path / "evidence"
    tracer.configure_v2({}, folder)
    tracer.record_event("tool_result", data={"output": {"Authorization": ["Basic CANARY_VALUE"]}})
    trace = tracer.finalize(AgentState.FAILED)
    assert "CANARY_VALUE" not in (folder / "partial.jsonl").read_text(encoding="utf8")
    assert "CANARY_VALUE" not in trace.model_dump_json()
    assert trace.events[-1].data["redacted"]


async def test_no_key_or_endpoint_overrides(client, fake, monkeypatch):
    monkeypatch.setenv("REPOPILOT_API_KEY", "private")
    assert client._headers() == {}
    request = client.build_payload([], [TOOL])
    request["base_url"] = "http://invalid.local"
    with pytest.raises(ModelError, match="Unexpected"):
        await client.chat([], [TOOL], prepared_payload=request)
    client.config.api_key = "private"
    with pytest.raises(ModelError, match="no configured API key"):
        await client.chat([], [TOOL])
    assert not fake.calls


async def test_cli_not_found(monkeypatch, client):
    monkeypatch.setenv("PATH", ".")
    with pytest.raises(ModelError, match="not found"):
        await client.chat([], [TOOL])


async def test_cli_timeout_and_no_fallback(monkeypatch, client):
    async def timeout(*args):
        raise TimeoutError()

    monkeypatch.setattr(codex, "_run", timeout)
    monkeypatch.setattr(codex, "_executable", lambda: "codex")
    with pytest.raises(ModelError, match="timed out"):
        await client.chat([], [TOOL])


def test_benchmark_reports_interruption(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from repopilot.benchmark import AblationRunner, TaskResult
    from repopilot.cli import main

    async def fail(self, task):
        self.campaign_stop.set()
        return TaskResult(
            task_id=task.instance_id,
            final_state="FAILED",
            error="ModelError: Codex authentication failed",
        ), ""

    monkeypatch.setattr(AblationRunner, "_run_task", fail)
    result = CliRunner().invoke(
        main,
        [
            "benchmark",
            "--tasks",
            str(Path(__file__).resolve().parents[2] / "tests/fixtures/swebench_lite_sample.jsonl"),
            "--profile",
            "full",
            "--config",
            str(CONFIG),
            "--output-dir",
            str(tmp_path),
            "--provider",
            "codex_cli",
            "--evaluate",
        ],
    )
    assert result.exit_code == 1 and "Codex authentication failed" in result.output, result.output
    out = next(tmp_path.glob("v2/*/full"))
    assert (
        json.loads((out / "campaign_paused.json").read_bytes())["reason"] == "provider_interrupted"
    )
    assert (out / "predictions.jsonl").read_bytes() == b""
    report = json.loads((out / "results.json").read_bytes())
    assert report["interrupted_count"] == 1 and report["launched_count"] == 1
    assert not report["evaluated"]


def test_yaml_key_rejected(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("model:\n  provider: codex_cli\n  api_key: hidden\n", encoding="utf8")
    with pytest.raises(ClickException, match=r"Remove model\.api_key"):
        build_config(cfg)
