"""Shared data models and enums used across all RepoPilot modules."""

from __future__ import annotations

import enum
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_serializer, model_validator


# --- FSM States ---
class AgentState(enum.StrEnum):
    """States of the agent's execution lifecycle (finite state machine)."""

    INIT = "INIT"
    EXPLORE = "EXPLORE"
    REPRODUCE = "REPRODUCE"
    PATCH = "PATCH"
    VERIFY = "VERIFY"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


# --- Configuration ---
class BudgetConfig(BaseModel):
    """Resource limits for a single run."""

    max_steps: int = Field(default=40, ge=1, description="Maximum agent loop iterations")
    max_retries: int = Field(default=4, ge=1, description="Max PATCH->VERIFY retry cycles")
    max_total_tokens: int = Field(default=200_000, ge=1000, description="Total token hard limit")
    max_elapsed_seconds: int = Field(default=3600, ge=1)
    context_window: int = Field(default=128000, ge=256)
    max_step_tokens: int = Field(
        default=16_000, ge=256, description="Max tokens per single LLM call"
    )


class ModelConfig(BaseModel):
    """Settings for a chat endpoint or the opt-in Codex CLI transport."""

    provider: str = Field(
        default="openrouter",
        description="'ollama', 'openrouter', 'together', 'vercel', 'openai_compat', 'codex_cli'",
    )
    model_name: str = Field(default="qwen/qwen3-coder", description="Model identifier")
    base_url: str = Field(default="https://openrouter.ai/api/v1", description="API base URL")
    api_key: str = Field(default="", description="API key (empty for local Ollama)")
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    codex_effort: Literal["low", "medium", "high", "xhigh"] = "low"
    codex_timeout_seconds: int = Field(default=180, ge=1, le=1800)
    max_completion_tokens: int = Field(default=8192, ge=128)
    min_request_interval_seconds: float = Field(
        default=0.0,
        ge=0.0,
        description="Minimum gap between request starts (e.g. 13 for a 5 requests/min limit)",
    )


class SandboxConfig(BaseModel):
    """Settings for the ephemeral Docker sandbox."""

    docker_image: str = Field(default="repopilot-sandbox:latest")
    network_mode: str = Field(
        default="none", description="Docker network mode. Must be 'none' for production."
    )
    workspace_dir: str = Field(
        default="/workspace",
        description=(
            "Repo location inside the container. The repo is copied in, never bind-mounted "
            "(VERIFICATION_FINDINGS F5). SWE-bench tasks use '/testbed' (F10)."
        ),
    )
    timeout_seconds: int = Field(
        default=300, ge=1, description="Max time for a single command execution"
    )
    shell_init: str = Field(
        default="",
        description=(
            "Shell lines run before every command, e.g. activating a SWE-bench conda env: "
            "'source /opt/miniconda3/bin/activate && conda activate testbed' (F10)."
        ),
    )


class FeatureFlags(BaseModel):
    """Harness features toggled by ablation profiles (VERIFICATION_FINDINGS F9).

    Defaults describe the full harness. Unknown keys are rejected so that a typo in a
    profile file cannot silently leave a feature switched on.
    """

    model_config = ConfigDict(extra="forbid")

    enable_repo_map: bool = True
    enable_reproduction_gate: bool = True
    enable_post_edit_hooks: bool = True
    enable_governance_locks: bool = True
    enable_stagnation_detector: bool = True
    enable_observation_masking: bool = True
    # Spec Config C: retry after a failed verification. Not in the plan's flag list; added
    # so profiles A/B end after one verification instead of retrying.
    enable_retry_loop: bool = True


class AblationProfile(FeatureFlags):
    """A named ablation configuration from configs/legacy/ablation-profiles.yaml."""

    description: str = ""

    def to_feature_flags(self) -> FeatureFlags:
        """Return only the feature flags, without the description."""
        return FeatureFlags.model_validate(self.model_dump(exclude={"description"}))


class ReviewedFailure(BaseModel):
    """An operator-reviewed exception for a particular unrelated baseline failure."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)
    signature: str = Field(min_length=1)
    justification: str = Field(min_length=8)
    base: str = Field(min_length=1)


class SimpleVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    mode: Literal["simple"] = "simple"


class ContextualVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    mode: Literal["contextual"] = "contextual"
    timeout_seconds: int = Field(default=60, ge=1, le=60)
    max_tokens: int = Field(default=20000, ge=1024, le=20000)
    output_tokens: int = Field(default=1024, ge=128, le=1024)


class HarnessConfig(BaseModel):
    """Top-level configuration for a RepoPilot run."""

    model_config = ConfigDict(hide_input_in_errors=True)
    _command_pins: frozenset[str] = PrivateAttr(default=frozenset())

    def model_post_init(self, context: Any) -> None:
        self._command_pins = frozenset(self.model_fields_set & {"test_command", "lint_command"})

    def command_pinned(self, name: str) -> bool:
        return name in self._command_pins

    guidance_version: Literal[1, 2] = 1
    investigation_mode: Literal["classic", "guided"] = "classic"
    harness_revision: Literal["legacy", "v2"] = "legacy"
    verification: SimpleVerification | ContextualVerification = Field(
        default_factory=SimpleVerification, discriminator="mode"
    )

    @model_validator(mode="before")
    @classmethod
    def reject_retired_switches(cls, data):
        if isinstance(data, dict) and {
            "review",
            "verification_policy",
            "verification_mode",
        }.intersection(data):
            raise ValueError(
                "Replace review and verification_policy with verification.mode "
                "(simple or contextual). Use the v2.5 tag for strict, proof or shadow."
            )
        return data

    @model_serializer(mode="wrap")
    def serialize_config(self, handler):
        data = handler(self)
        if not self.refined:
            data.pop("guidance_version", None)
        if not self.guided:
            data.pop("investigation_mode", None)
        if not self.v2:
            data.pop("verification", None)
        return data

    @property
    def v2(self) -> bool:
        return self.harness_revision == "v2"

    @property
    def guided(self) -> bool:
        return self.investigation_mode == "guided"

    @property
    def refined(self) -> bool:
        return self.guidance_version == 2

    @property
    def release(self) -> str:
        if self.refined:
            return "v3.1"
        return "v3" if self.guided else self.harness_revision

    def validate_revision(self, profile: str) -> None:
        if self.refined and not self.guided:
            raise ValueError("guidance_version 2 requires guided investigation")
        if self.guided and (not self.v2 or profile != "full" or self.verification.mode != "simple"):
            raise ValueError(
                "Guided investigation requires v2, explicit full profile and simple verification"
            )
        if not self.v2 and "verification" in self.model_fields_set:
            raise ValueError("Verification configuration requires v2")
        if self.verification.mode == "contextual" and (not self.v2 or profile != "full"):
            raise ValueError("Contextual verification requires v2 and explicit full profile")
        if self.v2 and (profile not in ("full", "custom") or self.features != FeatureFlags()):
            raise ValueError("v2 requires the full profile and all capabilities")

    attempt: int = Field(default=1, ge=1)
    require_lint: bool = False
    required_tests: tuple[str, ...] = ()
    case_tests: dict[str, str] = Field(default_factory=dict)
    unrelated_failures: dict[str, ReviewedFailure] = Field(default_factory=dict)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    model: ModelConfig = Field(default_factory=ModelConfig)
    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)
    features: FeatureFlags = Field(default_factory=FeatureFlags)
    lint_command: str = Field(
        default="ruff check --no-fix --output-format=concise --select E9,F63,F7,F82",
        description="Lint command. Never uses --fix (VERIFICATION_FINDINGS F7).",
    )
    test_command: str = Field(
        default="python -m pytest", description="Test command discovered or configured"
    )

    @classmethod
    def from_yaml(cls, path: Path) -> HarnessConfig:
        """Load and validate a harness config from a YAML file.

        Args:
            path: Path to a YAML file following the configs/legacy/defaults.yaml schema.

        Returns:
            The validated HarnessConfig. Keys missing from the file take their defaults.
        """
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        config = cls.model_validate(data)
        shipped = Path(__file__).resolve().parents[2] / "configs" / "legacy/defaults.yaml"
        if Path(path).resolve() == shipped:
            config._command_pins = frozenset()
        return config


def load_ablation_profiles(path: Path) -> dict[str, AblationProfile]:
    """Load and validate every profile in an ablation profiles YAML file.

    Args:
        path: Path to a YAML file following the configs/legacy/ablation-profiles.yaml schema.

    Returns:
        Mapping of profile name to its validated AblationProfile.
    """
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {
        name: AblationProfile.model_validate(body)
        for name, body in (data.get("profiles") or {}).items()
    }


# --- Tool Definitions ---
class ToolParameter(BaseModel):
    """One parameter of a tool as exposed to the LLM."""

    name: str
    type: str
    description: str
    required: bool = True
    enum: list[str] | None = None


class ToolDefinition(BaseModel):
    """A tool's name, description, and parameter schema as exposed to the LLM."""

    name: str
    description: str
    parameters: list[ToolParameter]


class ToolCall(BaseModel):
    """A tool invocation requested by the LLM."""

    tool_name: str
    arguments: dict[str, Any]
    call_id: str = ""


class ToolResult(BaseModel):
    """The outcome of executing a tool call."""

    call_id: str
    tool_name: str
    success: bool
    output: str
    error: str = ""
    governance_blocked: bool = False
    # Structured facts for the harness (never shown to the LLM), e.g. run_command's
    # exit_code / timed_out, or edit_file's edited path. Used by the router and FSM.
    metadata: dict[str, Any] = Field(default_factory=dict)


# --- Messages ---
class MessageRole(enum.StrEnum):
    """Role of a message in the conversation."""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class Message(BaseModel):
    """A single typed message in the conversation history."""

    role: MessageRole
    content: str
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None  # For tool results


# --- Telemetry ---
def _utc_now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


class TraceEvent(BaseModel):
    """One telemetry event recorded during a run."""

    # datetime.utcnow() is deprecated since Python 3.12, so use an aware UTC timestamp.
    timestamp: datetime = Field(default_factory=_utc_now)
    # "state_transition", "tool_call", "tool_result", "llm_call", "governance_block",
    # "hook_result"
    event_type: str
    state: AgentState | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    tokens_prompt: int = 0
    tokens_completion: int = 0
    duration_ms: float = 0.0


class ExecutionTrace(BaseModel):
    """The complete telemetry record of one run."""

    run_id: str
    repo: str
    issue: str
    base_sha: str
    model: str
    harness_config: str  # "baseline", "governance", "full"
    # First OpenAI-compatible request body and endpoint. Authorization is excluded.
    # Older traces leave these fields empty.
    initial_llm_request: dict[str, Any] | None = None
    initial_llm_request_sha256: str = ""
    initial_messages_sha256: str = ""
    events: list[TraceEvent] = Field(default_factory=list)
    final_state: AgentState = AgentState.INIT
    total_tokens: int = 0
    total_duration_ms: float = 0.0
    patch_diff: str = ""
    resolved: bool = False
    schema_version: int = 1
    manifest: dict[str, Any] = Field(default_factory=dict)
    stop_reason: str = ""
    candidate_hash: str = ""
    check_verdict: str = "unknown"

    @property
    def contextual_verification(self) -> bool:
        return self.manifest.get("verification_mode") == "contextual" or self.manifest.get(
            "policy_revision"
        ) in ("v2.3", "v2.4")

    @property
    def review_usage(self):
        if not self.contextual_verification:
            return None
        calls = [e for e in self.events if e.event_type == "llm_call"]
        reviews = [e for e in calls if e.data.get("role") == "reviewer"]
        return dict(
            calls=len(reviews),
            solver_calls=len(calls) - len(reviews),
            tokens=sum(e.tokens_prompt + e.tokens_completion for e in reviews),
            duration_ms=sum(e.duration_ms for e in reviews),
            estimated=any(not e.data.get("usage_known") for e in reviews),
        )
