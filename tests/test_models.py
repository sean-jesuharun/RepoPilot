"""Tests for repopilot.models."""

from __future__ import annotations

import json
from datetime import UTC
from pathlib import Path

import pytest
from pydantic import ValidationError

from repopilot.models import (
    AblationProfile,
    AgentState,
    BudgetConfig,
    ExecutionTrace,
    FeatureFlags,
    HarnessConfig,
    Message,
    MessageRole,
    ModelConfig,
    SandboxConfig,
    ToolCall,
    ToolDefinition,
    ToolParameter,
    ToolResult,
    TraceEvent,
    load_ablation_profiles,
)

# --- Enums ---


def test_agent_state_values() -> None:
    assert AgentState.INIT.value == "INIT"
    assert [s.value for s in AgentState] == [
        "INIT",
        "EXPLORE",
        "REPRODUCE",
        "PATCH",
        "VERIFY",
        "COMPLETE",
        "FAILED",
    ]
    assert AgentState("PATCH") is AgentState.PATCH


def test_message_role_values() -> None:
    assert [r.value for r in MessageRole] == ["system", "user", "assistant", "tool"]


# --- Config defaults ---


def test_budget_config_defaults() -> None:
    b = BudgetConfig()
    assert (b.max_steps, b.max_retries, b.max_total_tokens, b.max_step_tokens) == (
        40,
        4,
        200_000,
        16_000,
    )


def test_model_config_defaults() -> None:
    m = ModelConfig()
    assert m.provider == "openrouter"
    assert m.model_name == "qwen/qwen3-coder"
    assert m.base_url == "https://openrouter.ai/api/v1"
    assert m.api_key == ""
    assert m.temperature == 0.0
    assert m.max_completion_tokens == 8192


def test_sandbox_config_defaults() -> None:
    s = SandboxConfig()
    assert s.docker_image == "repopilot-sandbox:latest"
    assert s.network_mode == "none"
    assert s.workspace_dir == "/workspace"
    assert s.timeout_seconds == 300


def test_feature_flags_default_to_full_harness() -> None:
    f = FeatureFlags()
    assert all(f.model_dump().values())
    assert len(f.model_dump()) == 7


def test_harness_config_defaults() -> None:
    h = HarnessConfig()
    assert h.budget == BudgetConfig()
    assert h.model == ModelConfig()
    assert h.sandbox == SandboxConfig()
    assert h.features == FeatureFlags()
    assert h.test_command == "python -m pytest"
    # F7: the lint command must never auto-fix.
    assert "--no-fix" in h.lint_command
    assert "--fix " not in h.lint_command + " "


def test_harness_config_default_factories_are_independent() -> None:
    a, b = HarnessConfig(), HarnessConfig()
    a.budget.max_steps = 1
    assert b.budget.max_steps == 40


# --- Config custom values ---


def test_config_custom_values_stick() -> None:
    h = HarnessConfig(
        budget=BudgetConfig(
            max_steps=10, max_retries=2, max_total_tokens=5000, max_step_tokens=512
        ),
        model=ModelConfig(provider="ollama", model_name="qwen3-coder:30b", temperature=0.7),
        sandbox=SandboxConfig(docker_image="img:1", workspace_dir="/testbed", timeout_seconds=60),
        features=FeatureFlags(enable_repo_map=False),
        lint_command="ruff check --no-fix x",
        test_command="./tests/runtests.py",
    )
    assert h.budget.max_steps == 10
    assert h.budget.max_step_tokens == 512
    assert h.model.provider == "ollama"
    assert h.model.temperature == 0.7
    assert h.sandbox.workspace_dir == "/testbed"
    assert h.features.enable_repo_map is False
    assert h.features.enable_post_edit_hooks is True
    assert h.test_command == "./tests/runtests.py"


# --- Validation errors ---


@pytest.mark.parametrize(
    ("model_cls", "kwargs"),
    [
        (BudgetConfig, {"max_steps": -1}),
        (BudgetConfig, {"max_steps": 0}),
        (BudgetConfig, {"max_retries": 0}),
        (BudgetConfig, {"max_total_tokens": 999}),
        (BudgetConfig, {"max_step_tokens": 255}),
        (ModelConfig, {"temperature": -0.1}),
        (ModelConfig, {"temperature": 2.1}),
        (ModelConfig, {"max_completion_tokens": 127}),
        (SandboxConfig, {"timeout_seconds": 0}),
    ],
)
def test_config_validation_errors(model_cls: type, kwargs: dict) -> None:
    with pytest.raises(ValidationError):
        model_cls(**kwargs)


def test_feature_flags_reject_unknown_keys() -> None:
    with pytest.raises(ValidationError):
        FeatureFlags.model_validate({"enable_repo_mapp": False})


def test_message_rejects_invalid_role() -> None:
    with pytest.raises(ValidationError):
        Message(role="robot", content="hi")


# --- Shipped YAML configs ---


def test_default_harness_yaml_matches_model_defaults(configs_dir: Path) -> None:
    loaded = HarnessConfig.from_yaml(configs_dir / "legacy/defaults.yaml")
    assert loaded == HarnessConfig()


def test_from_yaml_partial_file_uses_defaults(tmp_path: Path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text("budget:\n  max_steps: 7\n", encoding="utf-8")
    loaded = HarnessConfig.from_yaml(cfg)
    assert loaded.budget.max_steps == 7
    assert loaded.budget.max_retries == 4
    assert loaded.model == ModelConfig()


def test_from_yaml_empty_file_uses_defaults(tmp_path: Path) -> None:
    cfg = tmp_path / "empty.yaml"
    cfg.write_text("", encoding="utf-8")
    assert HarnessConfig.from_yaml(cfg) == HarnessConfig()


def test_from_yaml_invalid_value_raises(tmp_path: Path) -> None:
    cfg = tmp_path / "bad.yaml"
    cfg.write_text("budget:\n  max_steps: -5\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        HarnessConfig.from_yaml(cfg)


def test_ablation_profiles_yaml_loads(configs_dir: Path) -> None:
    profiles = load_ablation_profiles(configs_dir / "legacy/ablation-profiles.yaml")
    assert set(profiles) == {"baseline", "governance", "context_only", "full"}
    assert all(isinstance(p, AblationProfile) for p in profiles.values())

    baseline = profiles["baseline"].to_feature_flags()
    assert not any(baseline.model_dump().values())

    gov = profiles["governance"].to_feature_flags()
    assert gov.enable_repo_map and gov.enable_observation_masking and gov.enable_governance_locks
    assert not gov.enable_reproduction_gate
    assert not gov.enable_post_edit_hooks
    assert not gov.enable_stagnation_detector
    assert not gov.enable_retry_loop

    ctx = profiles["context_only"].to_feature_flags()
    assert ctx.enable_repo_map and ctx.enable_observation_masking
    assert not ctx.enable_governance_locks
    assert not ctx.enable_reproduction_gate
    assert not ctx.enable_post_edit_hooks
    assert not ctx.enable_stagnation_detector
    assert not ctx.enable_retry_loop

    assert profiles["full"].to_feature_flags() == FeatureFlags()
    assert profiles["full"].description


def test_ablation_profile_typo_is_rejected(tmp_path: Path) -> None:
    cfg = tmp_path / "p.yaml"
    cfg.write_text("profiles:\n  x:\n    enable_hooks: false\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_ablation_profiles(cfg)


# --- Tools & messages ---


def test_tool_definition_roundtrip() -> None:
    td = ToolDefinition(
        name="read_file_lines",
        description="Read lines.",
        parameters=[
            ToolParameter(name="path", type="string", description="Path."),
            ToolParameter(
                name="mode", type="string", description="Mode.", required=False, enum=["a", "b"]
            ),
        ],
    )
    assert td.parameters[0].required is True
    assert td.parameters[0].enum is None
    assert td.parameters[1].required is False
    assert ToolDefinition.model_validate_json(td.model_dump_json()) == td


def test_tool_call_and_result_defaults() -> None:
    call = ToolCall(tool_name="grep_search", arguments={"pattern": "def"})
    assert call.call_id == ""
    result = ToolResult(call_id="c1", tool_name="grep_search", success=True, output="x")
    assert result.error == ""
    assert result.governance_blocked is False


def test_message_with_tool_calls() -> None:
    msg = Message(
        role=MessageRole.ASSISTANT,
        content="",
        tool_calls=[ToolCall(tool_name="edit_file", arguments={"path": "a.py"}, call_id="1")],
    )
    assert msg.tool_calls is not None
    assert msg.tool_calls[0].arguments == {"path": "a.py"}
    assert msg.tool_call_id is None
    assert Message(role="tool", content="ok", tool_call_id="1", name="edit_file").role is (
        MessageRole.TOOL
    )


# --- Telemetry ---


def test_trace_event_defaults() -> None:
    ev = TraceEvent(event_type="llm_call")
    assert ev.timestamp.tzinfo is not None
    assert ev.timestamp.utcoffset() == UTC.utcoffset(None)
    assert ev.state is None
    assert ev.data == {}
    assert (ev.tokens_prompt, ev.tokens_completion, ev.duration_ms) == (0, 0, 0.0)


def test_trace_event_data_is_not_shared() -> None:
    a, b = TraceEvent(event_type="x"), TraceEvent(event_type="x")
    a.data["k"] = 1
    assert b.data == {}


def test_execution_trace_defaults_and_json_roundtrip() -> None:
    trace = ExecutionTrace(
        run_id="r1",
        repo="repo",
        issue="bug",
        base_sha="abc",
        model="qwen/qwen3-coder",
        harness_config="full",
    )
    assert trace.events == []
    assert trace.final_state is AgentState.INIT
    assert (trace.total_tokens, trace.total_duration_ms, trace.patch_diff, trace.resolved) == (
        0,
        0.0,
        "",
        False,
    )

    trace.events.append(TraceEvent(event_type="state_transition", state=AgentState.EXPLORE))
    raw = trace.model_dump_json()
    assert json.loads(raw)["events"][0]["state"] == "EXPLORE"
    restored = ExecutionTrace.model_validate_json(raw)
    assert restored == trace
    assert restored.events[0].state is AgentState.EXPLORE
