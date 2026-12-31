"""Offline state-machine regression through the real adapter with scripted CLI events."""

import hashlib
import json
from pathlib import Path

import pytest

from repopilot.cli import build_config
from repopilot.llm import codex
from repopilot.orchestrator.agent_loop import AgentLoop
from tests._support import requires_docker
from tests.integration.test_end_to_end import FIX, ISSUE, MATH, ORIGINAL
from tests.integration.test_v2 import EXAMPLE

pytestmark = [pytest.mark.integration, requires_docker]


@pytest.mark.parametrize("mode", ["classic", "guided", "refined"])
async def test_codex_full_profile(sample_repo, monkeypatch, mode):
    actions = iter(
        [
            ("read_file_lines", {"path": MATH, "start_line": 1, "end_line": 30}),
            EXAMPLE,
            ("edit_file", {"path": MATH, "old_str": ORIGINAL, "new_str": FIX}),
            ("check_example", {}),
            ("signal_patch_complete", {}),
        ]
    )
    inputs = []

    async def run(args, cwd, data=b""):
        if args[1] == "--version":
            return 0, b"codex-cli 0.179.0", b""
        if args[1] == "login":
            return 0, b"", b"Logged in using ChatGPT"
        assert args[1] == "exec"
        request = json.loads(data.removeprefix(codex.INSTRUCTIONS.encode()))
        inputs.append((request, hashlib.sha256(data).hexdigest()))
        name, params = next(actions)
        assert name in [tool["function"]["name"] for tool in request["tools"]]
        content = {"content": "", "calls": [{"name": name, "arguments_json": json.dumps(params)}]}
        stream = [
            {"type": "turn.started"},
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": json.dumps(content)},
            },
            {"type": "turn.completed", "usage": {"input_tokens": 10000, "output_tokens": 120}},
        ]
        return 0, b"\n".join(json.dumps(row).encode() for row in stream), b""

    monkeypatch.setattr(codex, "_run", run)
    monkeypatch.setattr(codex, "_executable", lambda: "codex")
    cfg, _ = build_config(Path(__file__).resolve().parents[2] / "configs/v2/codex-cli.yaml")
    cfg = cfg.model_copy(
        update={
            "investigation_mode": "guided" if mode == "refined" else mode,
            "guidance_version": 2 if mode == "refined" else 1,
        }
    )
    loop = AgentLoop(cfg, sample_repo, ISSUE)
    trace = await loop.run()
    assert trace.resolved and trace.check_verdict == "passed", trace.stop_reason
    assert len(inputs) == 5 and trace.total_tokens == 50600
    assert inputs[0][0] == trace.initial_llm_request["payload"]
    example = next(
        tool["function"]
        for tool in inputs[0][0]["tools"]
        if tool["function"]["name"] == "run_example"
    )
    assert ("expected_error" in example["parameters"]["required"]) == (mode == "classic")
    assert ("Investigation data" in inputs[1][0]["messages"][1]["content"]) == cfg.guided
    assert trace.initial_llm_request["endpoint"] == codex.ENDPOINT
    assert [h for _, h in inputs] == [
        e.data["stdin_sha256"] for e in trace.events if e.event_type == "codex_inference"
    ]
    history = inputs[1][0]["messages"]
    assert history[-1]["role"] == "tool" and "return a / b" in history[-1]["content"]
    assert history[-1]["tool_call_id"] == history[-2]["tool_calls"][0]["id"]
    assert "run_example" not in [t["function"]["name"] for t in inputs[2][0]["tools"]]
    assert trace.manifest["temperature"] is None
