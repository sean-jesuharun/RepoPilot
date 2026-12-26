import json
from urllib.parse import quote

import pytest

from repopilot.llm.client import LLMClient
from repopilot.models import AgentState, HarnessConfig, Message
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.telemetry.reporter import ReportGenerator
from repopilot.telemetry.storage import check_patch, safe
from tests._support import ScriptedLLM

SECRET = "AUTH_SENTINEL_712"
HEADER = json.dumps({"headers": {"Authorization": ["Basic " + SECRET]}}, indent=2)


@pytest.mark.parametrize(
    "value",
    [
        HEADER,
        json.dumps(HEADER),
        json.dumps(json.dumps(HEADER)),
        HEADER.replace("Authorization", r"\u0041uthorization"),
        quote(HEADER),
        quote(quote(HEADER)),
        "trace=" + HEADER,
        '{"access_token":[{"nested":"' + SECRET + '"}]}',
        '{"Proxy-Authorization":\n ["Basic ' + SECRET + '"]}',
        "Authorization: Basic abc\n  " + SECRET,
        "Authorization: Basic\n" + SECRET + " further text",
        r"\u0041uthorization: Basic " + SECRET,
        "Authorization%3A%20Basic " + SECRET,
        '{"credentials":{"name":"' + SECRET + '"}}',
        '{"authorization": [\n+   "Basic ' + SECRET + '"]}',
    ],
)
async def test_all_boundaries(tmp_path, value):
    cfg = HarnessConfig(harness_revision="v2")
    loop = AgentLoop(cfg, None, value, llm=ScriptedLLM([]))
    loop.available_tools = lambda: []
    loop.history = [Message(role="tool", content=value)]
    tracer = loop.tracer
    target = tmp_path / "run"
    tracer.configure_v2({}, target)
    tracer.record_event("tool_result", data={"output": value})
    assert SECRET not in (target / "partial.jsonl").read_text()
    async with LLMClient(cfg.model) as client:
        payload = client.build_payload(loop.build_messages())
        assert SECRET not in json.dumps(payload)
        tracer.record_initial_llm_request(client.endpoint, {"messages": [{"content": value}]})
    with pytest.raises(ValueError):
        tracer.checkpoint(value)
    with pytest.raises(ValueError):
        check_patch("+ " + value)
    trace = tracer.finalize(AgentState.FAILED)
    assert trace.manifest["redacted"] and trace.events[-1].data["redacted"]
    ReportGenerator().save_artifacts(target, "", value, trace)
    assert all(SECRET not in p.read_text(encoding="utf8") for p in target.iterdir())


def test_sensitive_subtree_and_benign_controls():
    for key in ("Authorization", "Proxy-Authorization", "COOKIE", "worker_token", "api_key"):
        assert safe({key: {"nested": [SECRET]}}) == {key: "[redacted]"}
    for key in (r"\u0041uthorization", "%41uthorization", " Authorization "):
        assert SECRET not in json.dumps(safe({key: [SECRET]}))
    benign = '{"authorization_required":true,"token_count":7,"status":"ok"}'
    assert safe(benign) == benign
    assert safe("Unicode café 95% passed") == "Unicode café 95% passed"
