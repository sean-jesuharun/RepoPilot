# RepoPilot — Comprehensive Implementation Plan

> **Purpose of This Document:**  
> This is a step-by-step, module-by-module implementation guide for building RepoPilot from scratch. It is written so that a developer or an AI coding agent can follow it linearly, implementing, testing, and validating each module before proceeding to the next. Every module includes exact file paths, interface contracts, test specifications, and acceptance criteria. Regression testing is enforced at every boundary.

---

## Table of Contents

1. [Pre-Implementation: Analysis & Suggestions](#1-pre-implementation-analysis--suggestions)
2. [Ground Rules for the Implementer](#2-ground-rules-for-the-implementer)
3. [Module 0: Project Scaffolding & Toolchain](#3-module-0-project-scaffolding--toolchain)
4. [Module 1: Telemetry Foundation](#4-module-1-telemetry-foundation)
5. [Module 2: LLM Client Interface](#5-module-2-llm-client-interface)
6. [Module 3: Docker Sandbox & Container Lifecycle](#6-module-3-docker-sandbox--container-lifecycle)
7. [Module 4: Governance Layer (Tamper Prevention)](#7-module-4-governance-layer-tamper-prevention)
8. [Module 5: Tool Layer (Filesystem, Search, Shell)](#8-module-5-tool-layer-filesystem-search-shell)
9. [Module 6: Tool Router & Guardrails](#9-module-6-tool-router--guardrails)
10. [Module 7: Context Engineering — Repository Map](#10-module-7-context-engineering--repository-map)
11. [Module 8: Context Engineering — Output Compaction](#11-module-8-context-engineering--output-compaction)
12. [Module 9: Deterministic Post-Edit Hooks](#12-module-9-deterministic-post-edit-hooks)
13. [Module 10: Orchestrator — FSM & Budget Manager](#13-module-10-orchestrator--fsm--budget-manager)
14. [Module 11: Orchestrator — Agent Loop Integration](#14-module-11-orchestrator--agent-loop-integration)
15. [Module 12: CLI Interface](#15-module-12-cli-interface)
16. [Module 13: Reporter & PR Artifact Generation](#16-module-13-reporter--pr-artifact-generation)
17. [Module 14: End-to-End Integration Testing](#17-module-14-end-to-end-integration-testing)
18. [Module 15: Benchmarking Framework (Ablation Study)](#18-module-15-benchmarking-framework-ablation-study)
19. [Regression Testing Strategy](#19-regression-testing-strategy)
20. [Dependency Graph](#20-dependency-graph)

---

## 1. Pre-Implementation: Analysis & Suggestions

After a thorough review of the specification, the following gaps, ambiguities, and suggestions have been identified. Each is categorized as a **Gap** (something missing that is required), **Ambiguity** (something that could be interpreted multiple ways), or **Suggestion** (something not in the spec that would genuinely improve the system).

### 1.1 Gaps Identified

| # | Type | Area | Issue | Resolution Applied in This Plan |
|---|------|------|-------|-------------------------------|
| G1 | Gap | LLM Client | The spec says "structured tool schema enforcement" but does not define the tool-call protocol. Open-weight models have wildly different tool-calling capabilities (Qwen3 uses `<tool_call>` XML, DeepSeek uses JSON function calls, Llama uses a different format). | This plan adds a **tool-call parser abstraction** in `client.py` with per-model format adapters. This is essential — without it, the system only works with one model family. |
| G2 | Gap | Sandbox | The spec mentions running Docker with `--network=none` and unprivileged user, but does not specify how the host communicates with the container (exec? bind-mount? API?). | This plan uses `docker exec` for command execution and bind-mounts for the workspace, which is the standard approach for SWE-bench style agents. |
| G3 | Gap | Reproduction Gate | The spec says "Only when the reproduction confirms the expected failure does the FSM unlock source-file editing." But it does not define **how** the harness programmatically determines that a reproduction "confirms the expected failure." Is it a non-zero exit code? A specific exception string match? | This plan defines it as: **the reproduction script must exit with a non-zero exit code AND the stderr/stdout must contain a user-specified or heuristically-detected error signal**. A simple non-zero exit code is the minimum bar; the agent can also specify an `expected_error` string in its reproduction script's comments for stricter matching. |
| G4 | Gap | Stagnation Detection | The spec says "exact same error hash" triggers stagnation. It doesn't define what constitutes the error hash. | This plan defines the error hash as `sha256(normalized_traceback_last_frame + exit_code)` — normalize by stripping line numbers, file paths, and memory addresses from the traceback's last frame to catch semantically identical errors even if line numbers shift due to edits. |
| G5 | Gap | Environment Discovery | The spec says the harness inspects `pyproject.toml`, `pytest.ini`, etc., to discover `test_command` and `lint_command`, but doesn't describe the parsing logic or fallback order. | This plan specifies a priority chain: `repopilot.yaml` > `pyproject.toml [tool.pytest]` > `pytest.ini` > `setup.cfg [tool:pytest]` > `Makefile` (grep for `test:` target) > fallback `python -m pytest`. |
| G6 | Gap | Configuration | The spec references `default_harness.yaml` and `ablation_profiles.yaml` but doesn't define their schemas. | This plan defines exact YAML schemas for both files. |

### 1.2 Ambiguities Resolved

| # | Area | Ambiguity | Decision |
|---|------|-----------|----------|
| A1 | Test Protection | "Test files" — does this include `conftest.py` at every level, or only the top-level one? | **All** `conftest.py` files at every directory level are protected. |
| A2 | Patch Application | `apply_patch` — is this a unified diff? String replacement? Line-based edit? | This plan implements **string-based targeted replacement** (search/replace blocks) as the primary tool, plus a `apply_unified_diff` secondary tool for multi-hunk changes. String replacement is more reliable for LLMs than line-number-based editing. |
| A3 | Scratchpad | `.repopilot_tmp/` — is this inside the container or on the host? | **Inside the container only.** It is a bind-mounted tmpdir that is cleaned up before final diff generation. |
| A4 | "Relevant existing unit tests" | The spec says to run "relevant existing unit tests" in the PATCH stage. How are they identified? | Heuristic: tests in files whose name contains any module name that was edited. Fallback: run the full test suite if the filtered set is empty. |

### 1.3 Genuine Suggestions (Not in Spec, But Important)

| # | Suggestion | Rationale |
|---|-----------|-----------|
| S1 | **Add a `repopilot.yaml` schema validator** using Pydantic. | The spec mentions an optional `repopilot.yaml` manifest but doesn't enforce structure. A Pydantic model gives clear errors if users provide malformed configs. |
| S2 | **Implement a conversation message protocol, not raw string concatenation.** | Open-weight models perform significantly better with structured `[{"role": "system", ...}, {"role": "user", ...}, {"role": "assistant", ...}]` message lists rather than concatenated prompt strings. The plan structures the agent loop around typed `Message` objects. |
| S3 | **Add a `--dry-run` mode to the CLI** that runs everything except actual file writes. | Useful for debugging the harness itself. The spec doesn't mention it, but it's near-zero cost to add and invaluable for development. |
| S4 | **Add token-budget tracking with early termination.** | The spec mentions "token governance" but doesn't detail it. This plan tracks cumulative prompt+completion tokens and hard-stops the loop when a configurable `max_total_tokens` is reached, producing a partial trace and clean exit rather than a crash. |
| S5 | **Add a `--model` CLI flag for easy model switching.** | The spec implies hot-swapping models. Making it a CLI flag rather than only a config file change dramatically improves ergonomics for the ablation benchmark. |
| S6 | **Use `asyncio` for the Docker exec calls and LLM API calls.** | LLM API calls (especially to OpenRouter/Together) can take 10-60 seconds. Async I/O prevents the event loop from blocking and enables future parallelism (e.g., running lint + tests concurrently). The spec doesn't mandate sync/async, but async is the production-grade choice. |
| S7 | **Add an `inspect-trace` CLI subcommand with filtering.** | The spec mentions `inspect-trace` in the directory structure but doesn't detail it. This plan makes it filter by state, by tool, or by time range, and render a human-readable timeline in the terminal. |
| S8 | **Add a `.repopilot_tmp/` cleanup verification step.** | Before generating the final diff, assert that no `.repopilot_tmp/` files exist in the diff. This is a belt-and-suspenders check on top of the cleanup step. |
| S9 | **Define the exact tool schemas the LLM sees.** | The spec lists tool names but not their parameter schemas. This plan defines exact JSON schemas for every tool, which is critical for structured tool calling with open-weight models. |

---

## 2. Ground Rules for the Implementer

These rules MUST be followed throughout the entire implementation:

### 2.1 Testing Philosophy

1. **No module proceeds until the previous module's test suite is 100% green.**
2. **Tests must assert expected behavior, not just "it doesn't crash."** Every test must have at least one meaningful assertion about the output/state.
3. **No mocking the thing being tested.** Mock only external dependencies (Docker daemon, LLM API, filesystem outside the test fixture). The module under test must run its real code.
4. **Regression suite runs after every module.** After completing Module N, run `pytest tests/ -x --tb=short` to verify Modules 0 through N-1 still pass. If anything breaks, fix it before proceeding.
5. **Test files are named `test_<module>.py`** and live in `tests/` mirroring the `src/` structure.

### 2.2 Code Quality Standards

1. **Type hints on every function signature.** Use `from __future__ import annotations` at the top of every file.
2. **Docstrings on every public class and function.** Use Google-style docstrings.
3. **`ruff` linting must pass with zero errors** before committing any module. Run `ruff check src/ tests/` after every file save.
4. **No `# type: ignore` without an adjacent comment explaining why.**
5. **Pydantic `BaseModel` for all configuration and data structures** that cross module boundaries.

### 2.3 Git Discipline

1. **One commit per module completion** (after all tests pass). Commit message format: `feat(module-N): <description>`.
2. **Tag after each module:** `git tag module-N-complete`.
3. **Never commit failing tests.**

---

## 3. Module 0: Project Scaffolding & Toolchain

**Goal:** Set up the repository structure, dependency management, and development toolchain so every subsequent module has a clean foundation.

### 3.0.1 Create Directory Structure

Create exactly this directory tree:

```
repopilot/
├── pyproject.toml
├── README.md
├── configs/
│   ├── default_harness.yaml
│   └── ablation_profiles.yaml
├── src/
│   └── repopilot/
│       ├── __init__.py
│       ├── cli.py
│       ├── models.py              # Shared Pydantic models & enums
│       ├── exceptions.py          # Custom exception hierarchy
│       ├── orchestrator/
│       │   ├── __init__.py
│       │   ├── state_machine.py
│       │   └── budget.py
│       ├── llm/
│       │   ├── __init__.py
│       │   └── client.py
│       ├── context/
│       │   ├── __init__.py
│       │   ├── repo_map.py
│       │   └── compaction.py
│       ├── sandbox/
│       │   ├── __init__.py
│       │   ├── docker_env.py
│       │   └── governance.py
│       ├── tools/
│       │   ├── __init__.py
│       │   ├── router.py
│       │   ├── filesystem.py
│       │   ├── shell.py           # run_command tool (separate from filesystem)
│       │   └── hooks.py
│       └── telemetry/
│           ├── __init__.py
│           ├── tracer.py
│           └── reporter.py
├── benchmarks/
│   ├── run_ablation.py
│   └── results/
│       └── .gitkeep
├── tests/
│   ├── __init__.py
│   ├── conftest.py                # Shared fixtures
│   ├── test_models.py
│   ├── test_exceptions.py
│   ├── orchestrator/
│   │   ├── __init__.py
│   │   ├── test_state_machine.py
│   │   └── test_budget.py
│   ├── llm/
│   │   ├── __init__.py
│   │   └── test_client.py
│   ├── context/
│   │   ├── __init__.py
│   │   ├── test_repo_map.py
│   │   └── test_compaction.py
│   ├── sandbox/
│   │   ├── __init__.py
│   │   ├── test_docker_env.py
│   │   └── test_governance.py
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── test_router.py
│   │   ├── test_filesystem.py
│   │   ├── test_shell.py
│   │   └── test_hooks.py
│   ├── telemetry/
│   │   ├── __init__.py
│   │   ├── test_tracer.py
│   │   └── test_reporter.py
│   └── integration/
│       ├── __init__.py
│       └── test_end_to_end.py
└── docker/
    └── Dockerfile.sandbox         # Dockerfile for the agent sandbox
```

### 3.0.2 `pyproject.toml` Definition

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "repopilot"
version = "0.1.0"
description = "Agent Harness for Autonomous Software Maintenance"
requires-python = ">=3.11"
dependencies = [
    "pydantic>=2.5,<3",
    "pyyaml>=6.0,<7",
    "click>=8.1,<9",
    "httpx>=0.27,<1",          # Async HTTP client for LLM APIs
    "docker>=7.0,<8",          # Docker SDK for Python
    "tree-sitter>=0.23,<1",
    "tree-sitter-python>=0.23,<1",
    "rich>=13.0,<14",          # Terminal output formatting
    "tenacity>=8.2,<9",        # Retry logic for API calls
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0,<9",
    "pytest-asyncio>=0.23,<1",
    "pytest-cov>=5.0,<6",
    "pytest-mock>=3.12,<4",
    "ruff>=0.8,<1",
    "mypy>=1.8,<2",
]

[project.scripts]
repopilot = "repopilot.cli:main"

[tool.ruff]
target-version = "py311"
line-length = 100

[tool.ruff.lint]
select = ["E", "F", "W", "I", "UP", "B", "SIM", "RUF"]

[tool.pytest.ini_options]
testpaths = ["tests"]
asyncio_mode = "auto"
markers = [
    "integration: marks tests requiring Docker (deselect with '-m not integration')",
    "slow: marks tests that take >10s",
]

[tool.hatch.build.targets.wheel]
packages = ["src/repopilot"]
```

### 3.0.3 Shared Data Models (`src/repopilot/models.py`)

Define these Pydantic models and enums that the entire system will reference:

```python
"""Shared data models and enums used across all RepoPilot modules."""
from __future__ import annotations

import enum
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from pydantic import BaseModel, Field


# --- FSM States ---
class AgentState(str, enum.Enum):
    INIT = "INIT"
    EXPLORE = "EXPLORE"
    REPRODUCE = "REPRODUCE"
    PATCH = "PATCH"
    VERIFY = "VERIFY"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


# --- Configuration ---
class BudgetConfig(BaseModel):
    max_steps: int = Field(default=40, ge=1, description="Maximum agent loop iterations")
    max_retries: int = Field(default=4, ge=1, description="Max PATCH→VERIFY retry cycles")
    max_total_tokens: int = Field(default=200_000, ge=1000, description="Total token hard limit")
    max_step_tokens: int = Field(default=16_000, ge=256, description="Max tokens per single LLM call")


class ModelConfig(BaseModel):
    provider: str = Field(default="openrouter", description="'ollama', 'openrouter', 'together', 'openai_compat'")
    model_name: str = Field(default="qwen/qwen3-coder", description="Model identifier")
    base_url: str = Field(default="https://openrouter.ai/api/v1", description="API base URL")
    api_key: str = Field(default="", description="API key (empty for local Ollama)")
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_completion_tokens: int = Field(default=8192, ge=128)


class SandboxConfig(BaseModel):
    docker_image: str = Field(default="repopilot-sandbox:latest")
    network_mode: str = Field(default="none", description="Docker network mode. Must be 'none' for production.")
    workspace_mount: str = Field(default="/workspace", description="Mount point inside container")
    timeout_seconds: int = Field(default=300, description="Max time for a single command execution")


class HarnessConfig(BaseModel):
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    model: ModelConfig = Field(default_factory=ModelConfig)
    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)
    lint_command: str = Field(default="ruff check --fix", description="Lint command discovered or configured")
    test_command: str = Field(default="python -m pytest", description="Test command discovered or configured")


# --- Tool Definitions ---
class ToolParameter(BaseModel):
    name: str
    type: str
    description: str
    required: bool = True
    enum: list[str] | None = None


class ToolDefinition(BaseModel):
    name: str
    description: str
    parameters: list[ToolParameter]


class ToolCall(BaseModel):
    tool_name: str
    arguments: dict[str, Any]
    call_id: str = ""


class ToolResult(BaseModel):
    call_id: str
    tool_name: str
    success: bool
    output: str
    error: str = ""
    governance_blocked: bool = False


# --- Messages ---
class MessageRole(str, enum.Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class Message(BaseModel):
    role: MessageRole
    content: str
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None  # For tool results


# --- Telemetry ---
class TraceEvent(BaseModel):
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    event_type: str  # "state_transition", "tool_call", "tool_result", "llm_call", "governance_block", "hook_result"
    state: AgentState | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    tokens_prompt: int = 0
    tokens_completion: int = 0
    duration_ms: float = 0.0


class ExecutionTrace(BaseModel):
    run_id: str
    repo: str
    issue: str
    base_sha: str
    model: str
    harness_config: str  # "baseline", "governance", "full"
    events: list[TraceEvent] = Field(default_factory=list)
    final_state: AgentState = AgentState.INIT
    total_tokens: int = 0
    total_duration_ms: float = 0.0
    patch_diff: str = ""
    resolved: bool = False
```

### 3.0.4 Custom Exceptions (`src/repopilot/exceptions.py`)

```python
"""Custom exception hierarchy for RepoPilot."""

class RepoPilotError(Exception):
    """Base exception for all RepoPilot errors."""

class GovernanceViolation(RepoPilotError):
    """Raised when the agent attempts a blocked action (edit test file, destructive command)."""

class BudgetExhausted(RepoPilotError):
    """Raised when step, retry, or token budgets are exhausted."""

class SandboxError(RepoPilotError):
    """Raised when Docker sandbox operations fail."""

class StagnationDetected(RepoPilotError):
    """Raised when the agent produces the same error hash consecutively."""

class ReproductionNotConfirmed(RepoPilotError):
    """Raised when trying to transition past REPRODUCE without confirmed reproduction."""

class ModelError(RepoPilotError):
    """Raised when the LLM client encounters an unrecoverable error."""
```

### 3.0.5 Acceptance Criteria for Module 0

- [ ] `pip install -e ".[dev]"` succeeds with no errors.
- [ ] `ruff check src/ tests/` returns zero errors.
- [ ] `pytest tests/test_models.py tests/test_exceptions.py` passes. Write tests that:
  - Instantiate every Pydantic model with defaults and verify field values.
  - Instantiate every model with custom values and verify they stick.
  - Test validation errors (e.g., `BudgetConfig(max_steps=-1)` should raise `ValidationError`).
  - Test enum values (`AgentState.INIT.value == "INIT"`).
  - Test the exception hierarchy (`isinstance(GovernanceViolation(), RepoPilotError) == True`).
- [ ] `repopilot --help` prints a help message (can be a placeholder at this point).

### 3.0.6 Config File Schemas

**`configs/default_harness.yaml`:**

```yaml
budget:
  max_steps: 40
  max_retries: 4
  max_total_tokens: 200000
  max_step_tokens: 16000

model:
  provider: "openrouter"
  model_name: "qwen/qwen3-coder"
  base_url: "https://openrouter.ai/api/v1"
  api_key: ""  # Set via REPOPILOT_API_KEY env var
  temperature: 0.0
  max_completion_tokens: 8192

sandbox:
  docker_image: "repopilot-sandbox:latest"
  network_mode: "none"
  workspace_mount: "/workspace"
  timeout_seconds: 300

lint_command: "ruff check --fix"
test_command: "python -m pytest"
```

**`configs/ablation_profiles.yaml`:**

```yaml
profiles:
  baseline:
    description: "Raw model + basic tools. No repo map, no reproduction gate, no hooks."
    enable_repo_map: false
    enable_reproduction_gate: false
    enable_post_edit_hooks: false
    enable_governance_locks: false
    enable_stagnation_detector: false
    enable_observation_masking: false

  governance:
    description: "Adds AST repo map, observation masking, and test file locks."
    enable_repo_map: true
    enable_reproduction_gate: false
    enable_post_edit_hooks: false
    enable_governance_locks: true
    enable_stagnation_detector: false
    enable_observation_masking: true

  full:
    description: "Full RepoPilot harness with all features enabled."
    enable_repo_map: true
    enable_reproduction_gate: true
    enable_post_edit_hooks: true
    enable_governance_locks: true
    enable_stagnation_detector: true
    enable_observation_masking: true
```

---

## 4. Module 1: Telemetry Foundation

**Goal:** Build the structured event logger first so every subsequent module can emit telemetry from day one. This inverts the spec's phasing order intentionally — telemetry is a cross-cutting concern that every other module depends on. Building it first means zero modules are "dark."

**Files:** `src/repopilot/telemetry/tracer.py`

### 4.1 Interface Contract

```python
class ExecutionTracer:
    """Thread-safe structured event logger for a single RepoPilot run."""

    def __init__(self, run_id: str, repo: str, issue: str, base_sha: str, model: str, harness_config: str) -> None:
        """Initialize a new tracer for a run."""

    def record_event(self, event_type: str, state: AgentState | None = None, data: dict | None = None,
                     tokens_prompt: int = 0, tokens_completion: int = 0, duration_ms: float = 0.0) -> None:
        """Append a TraceEvent to the execution trace."""

    def record_state_transition(self, from_state: AgentState, to_state: AgentState, reason: str = "") -> None:
        """Record a state machine transition."""

    def record_tool_call(self, tool_name: str, arguments: dict, state: AgentState) -> str:
        """Record a tool invocation. Returns a correlation ID."""

    def record_tool_result(self, correlation_id: str, tool_name: str, success: bool,
                           output: str, error: str = "", governance_blocked: bool = False) -> None:
        """Record a tool's result."""

    def record_llm_call(self, tokens_prompt: int, tokens_completion: int, duration_ms: float,
                        state: AgentState) -> None:
        """Record an LLM API call with token counts."""

    def record_governance_block(self, tool_name: str, target_path: str, reason: str, state: AgentState) -> None:
        """Record a governance violation block."""

    def record_hook_result(self, hook_name: str, passed: bool, output: str, state: AgentState) -> None:
        """Record a post-edit hook execution result."""

    def finalize(self, final_state: AgentState, patch_diff: str = "", resolved: bool = False) -> ExecutionTrace:
        """Mark the trace complete, compute totals, return the ExecutionTrace."""

    def save_to_file(self, path: Path) -> None:
        """Write the trace as JSON to a file."""

    def get_total_tokens(self) -> int:
        """Return cumulative tokens consumed so far."""
```

### 4.2 Implementation Details

- Use `threading.Lock` around `self._events` list to be thread-safe.
- `record_tool_call` generates a UUID4 as correlation ID.
- `finalize()` computes `total_tokens` and `total_duration_ms` from the events.
- `save_to_file()` writes `ExecutionTrace.model_dump_json(indent=2)`.

### 4.3 Test Specification (`tests/telemetry/test_tracer.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_tracer_init_creates_empty_trace` | A new tracer has zero events, correct metadata fields. |
| `test_record_event_appends` | After 3 `record_event` calls, `len(trace.events) == 3`. |
| `test_record_state_transition_captures_from_to` | Event data contains `from_state`, `to_state`, `reason`. |
| `test_record_tool_call_returns_unique_ids` | Two calls return different correlation IDs. |
| `test_record_tool_result_links_to_call` | The correlation ID in the result matches a prior call. |
| `test_record_llm_call_tracks_tokens` | `get_total_tokens()` returns sum of prompt + completion across calls. |
| `test_record_governance_block_captures_path` | Event data includes `target_path` and `reason`. |
| `test_finalize_computes_totals` | `total_tokens` equals sum of all LLM call tokens. `final_state` matches argument. |
| `test_save_to_file_writes_valid_json` | File exists after save, `json.loads()` succeeds, contains `run_id`. |
| `test_tracer_is_thread_safe` | Spawn 10 threads each recording 100 events concurrently. Final count == 1000. |

### 4.4 Acceptance Criteria

- [ ] `pytest tests/telemetry/test_tracer.py -v` — all pass.
- [ ] `ruff check src/repopilot/telemetry/tracer.py` — zero errors.
- [ ] Regression: `pytest tests/ -v` — all prior tests still pass.

---

## 5. Module 2: LLM Client Interface

**Goal:** Build the abstraction layer that talks to open-weight LLMs via OpenAI-compatible APIs and parses structured tool calls from their responses.

**Files:** `src/repopilot/llm/client.py`

### 5.1 Interface Contract

```python
class LLMClient:
    """Async client for open-weight LLMs with tool-call parsing."""

    def __init__(self, config: ModelConfig) -> None: ...

    async def chat(self, messages: list[Message], tools: list[ToolDefinition] | None = None,
                   tool_choice: str = "auto") -> tuple[Message, int, int, float]:
        """
        Send a chat completion request.

        Returns:
            (assistant_message, prompt_tokens, completion_tokens, duration_ms)

        The assistant_message may contain tool_calls if the model decided to call tools.
        """

    def format_tools_for_model(self, tools: list[ToolDefinition]) -> list[dict]:
        """Convert internal ToolDefinitions to the OpenAI-compatible tools format."""

    def parse_tool_calls(self, raw_response: dict) -> list[ToolCall]:
        """
        Parse tool calls from the model's raw response.

        Handles multiple formats:
        - Standard OpenAI tool_calls field
        - Text-embedded tool calls (XML-style like Qwen3: <tool_call>...</tool_call>)
        - JSON function calls in content (DeepSeek style)
        """
```

### 5.2 Implementation Details

- Use `httpx.AsyncClient` for all HTTP calls.
- Use `tenacity` with exponential backoff for transient API errors (429, 500, 502, 503).
- The `parse_tool_calls` method must handle three cases:
  1. **Native `tool_calls` field** in the response (most OpenAI-compatible APIs).
  2. **XML-embedded tool calls** (`<tool_call>{"name": "...", "arguments": {...}}</tool_call>`) — parse with regex + JSON.
  3. **Freeform JSON in content** — detect JSON blocks that match tool schemas and extract.
- If no tool calls are detected, return a plain assistant message with `tool_calls=None`.
- Validate parsed arguments against the tool's parameter schema (best-effort, log warnings on schema mismatches).

### 5.3 Test Specification (`tests/llm/test_client.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_format_tools_produces_openai_schema` | Output matches OpenAI's `tools` JSON schema structure. |
| `test_parse_native_tool_calls` | Given a mock API response with `tool_calls` field, correctly extracts `ToolCall` objects. |
| `test_parse_xml_embedded_tool_calls` | Given content with `<tool_call>` XML, extracts tool name and arguments. |
| `test_parse_json_embedded_tool_calls` | Given content with raw JSON function call, extracts correctly. |
| `test_parse_no_tool_calls_returns_none` | Plain text response has `tool_calls=None`. |
| `test_chat_returns_token_counts` | Mock httpx response includes `usage` field; returned token counts match. |
| `test_chat_retries_on_429` | Mock httpx returns 429 twice then 200; chat succeeds (verify retry behavior). |
| `test_chat_raises_on_persistent_error` | Mock httpx returns 500 five times; raises `ModelError`. |
| `test_multiple_tool_calls_in_one_response` | Model returns two tool calls; both are parsed. |

**Note:** All tests in this module mock `httpx` responses. No real API calls.

### 5.4 Acceptance Criteria

- [ ] `pytest tests/llm/test_client.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v` — all prior tests still pass.

---

## 6. Module 3: Docker Sandbox & Container Lifecycle

**Goal:** Build the ephemeral Docker container manager that provides isolated code execution environments.

**Files:** `src/repopilot/sandbox/docker_env.py`, `docker/Dockerfile.sandbox`

### 6.1 Interface Contract

```python
class SandboxManager:
    """Manages ephemeral Docker containers for isolated code execution."""

    def __init__(self, config: SandboxConfig) -> None: ...

    async def create(self, repo_path: Path, base_sha: str | None = None) -> str:
        """
        Create and start an ephemeral container.
        - Bind-mounts repo_path to config.workspace_mount
        - Sets --network=none
        - Creates unprivileged 'agent_user' (UID 1000)
        - If base_sha provided, checks out that commit
        - Creates .repopilot_tmp/ scratchpad directory
        Returns the container ID.
        """

    async def exec_as_root(self, container_id: str, command: str, timeout: int | None = None) -> tuple[int, str, str]:
        """Execute a command as root inside the container. Returns (exit_code, stdout, stderr)."""

    async def exec_as_agent(self, container_id: str, command: str, timeout: int | None = None,
                            workdir: str | None = None) -> tuple[int, str, str]:
        """Execute a command as agent_user (UID 1000). Returns (exit_code, stdout, stderr)."""

    async def destroy(self, container_id: str) -> None:
        """Stop and remove the container."""

    async def is_alive(self, container_id: str) -> bool:
        """Check if container is still running."""

    async def get_file_content(self, container_id: str, file_path: str) -> str:
        """Read a file from inside the container."""

    async def write_file_content(self, container_id: str, file_path: str, content: str) -> None:
        """Write content to a file inside the container (as agent_user)."""
```

### 6.2 `docker/Dockerfile.sandbox`

```dockerfile
FROM python:3.11-slim

# Install common Python dev tools
RUN pip install --no-cache-dir ruff pytest

# Create unprivileged user
RUN useradd -m -u 1000 -s /bin/bash agent_user

# Create workspace and scratchpad
RUN mkdir -p /workspace/.repopilot_tmp && \
    chown agent_user:agent_user /workspace/.repopilot_tmp

WORKDIR /workspace

# Default to staying alive for exec commands
CMD ["sleep", "infinity"]
```

### 6.3 Test Specification (`tests/sandbox/test_docker_env.py`)

**Mark all tests with `@pytest.mark.integration`** (requires Docker daemon).

| Test Name | What It Asserts |
|-----------|----------------|
| `test_create_starts_running_container` | After `create()`, `is_alive()` returns True. |
| `test_container_has_no_network` | `exec_as_agent("curl google.com")` fails (no network). |
| `test_exec_as_root_runs_as_uid_0` | `exec_as_root("id -u")` returns `0`. |
| `test_exec_as_agent_runs_as_uid_1000` | `exec_as_agent("id -u")` returns `1000`. |
| `test_workspace_is_mounted` | A file created in `repo_path` on host is visible via `exec_as_agent("cat ...")`. |
| `test_scratchpad_exists_and_writable` | `exec_as_agent("touch /workspace/.repopilot_tmp/test")` succeeds. |
| `test_destroy_removes_container` | After `destroy()`, `is_alive()` returns False. |
| `test_exec_timeout` | A `sleep 999` command with `timeout=2` returns a timeout error. |
| `test_get_file_content_reads_file` | Write a file, then `get_file_content()` returns its content. |
| `test_write_file_content_creates_file` | `write_file_content()` then `get_file_content()` roundtrips. |

### 6.4 Acceptance Criteria

- [ ] `pytest tests/sandbox/test_docker_env.py -v -m integration` — all pass (requires Docker).
- [ ] Container is cleaned up even if test fails (use fixture with `yield` and cleanup).
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all non-Docker tests still pass.

---

## 7. Module 4: Governance Layer (Tamper Prevention)

**Goal:** Implement the three-layer tamper prevention system: pre-boot file locks, runtime path checking, and post-execution git-diff audit.

**Files:** `src/repopilot/sandbox/governance.py`

### 7.1 Interface Contract

```python
class GovernanceManager:
    """Three-layer tamper prevention for test and config files."""

    def __init__(self) -> None: ...

    # --- Layer 1: Pre-Agent File Discovery & Locking ---
    def discover_protected_paths(self, workspace_root: str) -> list[str]:
        """
        Scan workspace for test files and config files.

        Protected patterns:
        - Directories: tests/, test/
        - Files: test_*.py, *_test.py, conftest.py (at any depth)
        - Config: pyproject.toml, pytest.ini, setup.cfg, setup.py, tox.ini
        - CI: .github/workflows/*, .gitlab-ci.yml, Jenkinsfile
        - Build: Makefile, Dockerfile*

        Returns list of paths relative to workspace_root.
        """

    async def apply_os_locks(self, sandbox: SandboxManager, container_id: str, protected_paths: list[str]) -> None:
        """
        Run as root inside container:
        - chown root:root <path>
        - chmod 444 <path>
        for each protected path.
        """

    # --- Layer 2: Runtime Path Checking ---
    def is_path_protected(self, file_path: str) -> bool:
        """Check if a given path matches any protected pattern."""

    def check_write_allowed(self, file_path: str) -> None:
        """Raise GovernanceViolation if file_path is protected."""

    # --- Layer 3: Post-Execution Git Diff Audit ---
    async def audit_diff(self, sandbox: SandboxManager, container_id: str, base_sha: str) -> list[str]:
        """
        Run `git diff --name-only <base_sha>` inside the container.
        Return list of any modified files that are protected.
        """

    async def revert_unauthorized_changes(self, sandbox: SandboxManager, container_id: str,
                                           base_sha: str, unauthorized_files: list[str]) -> None:
        """Run `git checkout <base_sha> -- <path>` for each unauthorized file."""
```

### 7.2 Implementation Details

- `discover_protected_paths` uses `glob`/`pathlib` patterns. It runs inside the container via `exec_as_root("find /workspace ...")`.
- Protected path patterns are stored as a compiled list of regex patterns for fast matching.
- `is_path_protected` checks against both the discovered paths list AND the pattern regexes (to catch newly created test files too).
- Special case: files in `.repopilot_tmp/` are NEVER protected (the agent needs to write reproduction scripts there).

### 7.3 Test Specification (`tests/sandbox/test_governance.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_discover_finds_test_directories` | Given a mock workspace with `tests/test_foo.py`, it's discovered. |
| `test_discover_finds_nested_test_files` | `src/module/test_bar.py` is discovered. |
| `test_discover_finds_conftest_at_all_levels` | Both `conftest.py` and `tests/sub/conftest.py` are found. |
| `test_discover_finds_config_files` | `pyproject.toml`, `pytest.ini`, `setup.cfg` are found. |
| `test_discover_finds_ci_files` | `.github/workflows/test.yml` is found. |
| `test_discover_ignores_repopilot_tmp` | `.repopilot_tmp/test_repro.py` is NOT discovered. |
| `test_is_path_protected_matches_patterns` | `test_foo.py`, `conftest.py`, `pyproject.toml` → True. |
| `test_is_path_protected_allows_source_files` | `src/module/core.py`, `src/utils.py` → False. |
| `test_check_write_allowed_raises_on_protected` | Calling with `tests/test_x.py` raises `GovernanceViolation`. |
| `test_check_write_allowed_passes_on_source` | Calling with `src/core.py` does not raise. |
| `test_scratchpad_path_is_never_protected` | `.repopilot_tmp/anything.py` → `is_path_protected` returns False. |
| `test_audit_diff_detects_unauthorized` | (Integration) After modifying a test file as root, `audit_diff` returns it. |
| `test_revert_restores_original` | (Integration) After `revert_unauthorized_changes`, file matches base SHA. |

**Note:** Tests for `discover_protected_paths`, `is_path_protected`, `check_write_allowed` can use a temporary directory on the host (no Docker needed). Tests for `apply_os_locks`, `audit_diff`, `revert_unauthorized_changes` require Docker (mark `@pytest.mark.integration`).

### 7.4 Acceptance Criteria

- [ ] `pytest tests/sandbox/test_governance.py -v` — all non-integration pass.
- [ ] `pytest tests/sandbox/test_governance.py -v -m integration` — all integration pass (with Docker).
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 8. Module 5: Tool Layer (Filesystem, Search, Shell)

**Goal:** Implement the individual tools the LLM can invoke: file reading, code search, file editing, and shell command execution.

**Files:** `src/repopilot/tools/filesystem.py`, `src/repopilot/tools/shell.py`

### 8.1 Tool Definitions (JSON Schemas the LLM Sees)

Define these tools with exact parameter schemas:

#### `read_file_lines`
```json
{
  "name": "read_file_lines",
  "description": "Read a range of lines from a file. Returns the content with line numbers.",
  "parameters": [
    {"name": "path", "type": "string", "description": "Path relative to workspace root.", "required": true},
    {"name": "start_line", "type": "integer", "description": "1-indexed start line (inclusive). Default: 1.", "required": false},
    {"name": "end_line", "type": "integer", "description": "1-indexed end line (inclusive). Default: start_line + 100.", "required": false}
  ]
}
```

#### `grep_search`
```json
{
  "name": "grep_search",
  "description": "Search for a pattern across files. Returns matching file paths and line numbers.",
  "parameters": [
    {"name": "pattern", "type": "string", "description": "Regex pattern to search for.", "required": true},
    {"name": "path", "type": "string", "description": "Directory or file to search in (relative to workspace). Default: '.'", "required": false},
    {"name": "include_glob", "type": "string", "description": "File glob to include (e.g., '*.py'). Default: all files.", "required": false}
  ]
}
```

#### `find_symbol`
```json
{
  "name": "find_symbol",
  "description": "Find where a Python symbol (class, function, variable) is defined across the codebase.",
  "parameters": [
    {"name": "symbol", "type": "string", "description": "Name of the symbol to find.", "required": true},
    {"name": "path", "type": "string", "description": "Directory to search in. Default: '.'", "required": false}
  ]
}
```

#### `edit_file`
```json
{
  "name": "edit_file",
  "description": "Replace a specific string in a file with new content. The old_str must match exactly one location in the file.",
  "parameters": [
    {"name": "path", "type": "string", "description": "Path relative to workspace root.", "required": true},
    {"name": "old_str", "type": "string", "description": "Exact string to find and replace. Must match exactly once.", "required": true},
    {"name": "new_str", "type": "string", "description": "Replacement string.", "required": true}
  ]
}
```

#### `create_file`
```json
{
  "name": "create_file",
  "description": "Create a new file with the given content.",
  "parameters": [
    {"name": "path", "type": "string", "description": "Path relative to workspace root.", "required": true},
    {"name": "content", "type": "string", "description": "Full file content.", "required": true}
  ]
}
```

#### `run_command`
```json
{
  "name": "run_command",
  "description": "Execute a shell command in the workspace. Output is truncated to 10000 characters.",
  "parameters": [
    {"name": "command", "type": "string", "description": "Shell command to execute.", "required": true},
    {"name": "workdir", "type": "string", "description": "Working directory (relative to workspace). Default: workspace root.", "required": false}
  ]
}
```

### 8.2 Implementation Details

#### `filesystem.py`

- All file operations go through the `SandboxManager` (read/write inside the container).
- `read_file_lines`: Caps at 200 lines per read. Returns lines prefixed with line numbers (`"  42 |  content here"`).
- `grep_search`: Executes `grep -rn` inside the container. Caps results at 50 matches. Returns formatted results.
- `find_symbol`: Executes `grep -rn "def {symbol}\|class {symbol}"` as a simple heuristic. For better results, integrate with the repo map (Module 7).
- `edit_file`: Reads the file, asserts `old_str` appears exactly once, replaces it, writes back. If `old_str` appears 0 times or >1 times, returns an error (not an exception — a ToolResult with `success=False`).
- `create_file`: Checks the file doesn't already exist. Writes content.

#### `shell.py`

- `run_command`: Calls `sandbox.exec_as_agent(container_id, command)`.
- **Command sanitizer**: Before execution, check the command against a blocklist:
  - Blocked: `rm -rf /`, `chmod` (agent shouldn't change permissions), `chown`, `sudo`, `su`, `kill -9`, `shutdown`, `reboot`, `mkfs`, `dd if=`, `> /dev/`, `curl`, `wget`, `pip install` (no network).
  - Pattern matching, not exact string matching. Use regex.
- Truncate output to 10,000 characters. If truncated, append `"\n... [OUTPUT TRUNCATED - {total_chars} chars total, showing first 10000]"`.

### 8.3 Test Specification

**`tests/tools/test_filesystem.py`** (use temp directories on host, mock SandboxManager):

| Test Name | What It Asserts |
|-----------|----------------|
| `test_read_file_lines_returns_numbered_lines` | Output lines are prefixed with numbers. |
| `test_read_file_lines_respects_range` | Only lines in [start, end] are returned. |
| `test_read_file_lines_caps_at_200` | Requesting 500 lines returns at most 200. |
| `test_read_file_lines_nonexistent_file` | Returns `ToolResult(success=False)` with meaningful error. |
| `test_grep_search_finds_matches` | Pattern found in file returns correct paths and line numbers. |
| `test_grep_search_caps_results` | >50 matches returns exactly 50 with truncation notice. |
| `test_grep_search_no_matches` | Returns empty results, `success=True` (no match is not an error). |
| `test_edit_file_replaces_exact_match` | After edit, file contains `new_str` where `old_str` was. |
| `test_edit_file_fails_on_no_match` | `old_str` not in file → `success=False`. |
| `test_edit_file_fails_on_multiple_matches` | `old_str` appears twice → `success=False` with helpful message. |
| `test_create_file_writes_content` | New file exists with correct content. |
| `test_create_file_fails_if_exists` | Existing file → `success=False`. |

**`tests/tools/test_shell.py`**:

| Test Name | What It Asserts |
|-----------|----------------|
| `test_run_command_returns_stdout` | Simple `echo hello` returns "hello". |
| `test_run_command_returns_exit_code` | `false` command returns non-zero exit code. |
| `test_run_command_blocks_rm_rf` | `rm -rf /` → `GovernanceViolation` or blocked result. |
| `test_run_command_blocks_sudo` | `sudo anything` → blocked. |
| `test_run_command_blocks_chmod` | `chmod 777 file` → blocked. |
| `test_run_command_blocks_curl` | `curl http://example.com` → blocked. |
| `test_run_command_truncates_long_output` | Output >10000 chars is truncated with notice. |
| `test_run_command_respects_timeout` | Long-running command is killed after timeout. |

### 8.4 Acceptance Criteria

- [ ] `pytest tests/tools/test_filesystem.py tests/tools/test_shell.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 9. Module 6: Tool Router & Guardrails

**Goal:** Build the central tool dispatcher that receives tool calls from the LLM, enforces governance checks, routes to the correct tool handler, and returns results.

**Files:** `src/repopilot/tools/router.py`

### 9.1 Interface Contract

```python
class ToolRouter:
    """Central tool dispatcher with governance guardrails."""

    def __init__(self, sandbox: SandboxManager, container_id: str, governance: GovernanceManager,
                 tracer: ExecutionTracer, current_state: AgentState) -> None: ...

    def get_available_tools(self) -> list[ToolDefinition]:
        """
        Return tools available in the current FSM state.

        - EXPLORE: read_file_lines, grep_search, find_symbol, run_command (read-only commands only)
        - REPRODUCE: all EXPLORE tools + create_file (only in .repopilot_tmp/) + run_command
        - PATCH: all tools (edit_file, create_file unlocked for source files)
        - VERIFY: read_file_lines, grep_search, run_command
        - Others: no tools
        """

    def update_state(self, new_state: AgentState) -> None:
        """Update the current FSM state, which controls tool availability."""

    async def execute(self, tool_call: ToolCall) -> ToolResult:
        """
        Execute a tool call:
        1. Verify tool is available in current state.
        2. For write operations, check governance (is_path_protected).
        3. Dispatch to the appropriate handler.
        4. Record the call and result in the tracer.
        5. Return the ToolResult.
        """
```

### 9.2 Implementation Details

- **State-dependent tool availability** is the key mechanism for the reproduction gate. In `EXPLORE` and `REPRODUCE` states, `edit_file` is simply not in the available tools list. The LLM never even sees the tool schema for editing until it reaches `PATCH`.
- In `REPRODUCE` state, `create_file` is allowed ONLY for paths starting with `.repopilot_tmp/`.
- Every `execute()` call records a `tool_call` event and a `tool_result` event in the tracer.
- If a tool call targets a protected path, return `ToolResult(success=False, governance_blocked=True, error="GOVERNANCE_VIOLATION: ...")` without executing the tool.

### 9.3 Test Specification (`tests/tools/test_router.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_explore_state_only_has_read_tools` | `get_available_tools()` in EXPLORE doesn't include `edit_file` or `create_file`. |
| `test_reproduce_state_allows_create_in_scratchpad` | `create_file` for `.repopilot_tmp/repro.py` succeeds. |
| `test_reproduce_state_blocks_create_outside_scratchpad` | `create_file` for `src/main.py` → blocked or unavailable. |
| `test_patch_state_has_all_tools` | `get_available_tools()` in PATCH includes `edit_file`. |
| `test_edit_protected_file_returns_governance_violation` | `edit_file` on `tests/test_foo.py` in PATCH → `governance_blocked=True`. |
| `test_edit_source_file_succeeds` | `edit_file` on `src/core.py` in PATCH → succeeds. |
| `test_unavailable_tool_returns_error` | Calling `edit_file` in EXPLORE → error result. |
| `test_execute_records_telemetry` | After a tool call, tracer has both call and result events. |
| `test_update_state_changes_available_tools` | After `update_state(PATCH)`, `edit_file` appears in tools. |

### 9.4 Acceptance Criteria

- [ ] `pytest tests/tools/test_router.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 10. Module 7: Context Engineering — Repository Map

**Goal:** Build the AST-based repository map generator that gives the LLM a concise structural overview of the codebase without reading every file.

**Files:** `src/repopilot/context/repo_map.py`

### 10.1 Interface Contract

```python
class RepoMapper:
    """Generates concise structural maps of Python repositories using AST parsing."""

    def __init__(self) -> None: ...

    def generate_map(self, workspace_root: str, file_contents: dict[str, str]) -> str:
        """
        Generate a human-readable repo map from Python source files.

        Args:
            workspace_root: Root path for display purposes.
            file_contents: Dict of {relative_path: file_content_string} for all .py files.

        Returns:
            A formatted string like:
            ```
            src/repopilot/orchestrator/state_machine.py
              class AgentFSM
                def __init__(self, config: HarnessConfig)
                def transition(self, to_state: AgentState) -> bool
                def get_current_state(self) -> AgentState
              def validate_transition(from_s: AgentState, to_s: AgentState) -> bool

            src/repopilot/tools/router.py
              class ToolRouter
                def __init__(self, sandbox, container_id, governance, tracer, current_state)
                async def execute(self, tool_call: ToolCall) -> ToolResult
            ```
        """

    def parse_file(self, file_path: str, content: str) -> list[dict]:
        """
        Parse a single Python file and return a list of symbol entries.

        Each entry: {"type": "class"|"function"|"method", "name": str, "line": int,
                      "signature": str, "parent": str|None}
        """

    def format_map(self, symbols_by_file: dict[str, list[dict]]) -> str:
        """Format the parsed symbols into a readable tree string."""
```

### 10.2 Implementation Details

- Use Python's built-in `ast` module for parsing (simpler, more reliable for Python-only than tree-sitter at this stage).
- **Fallback to tree-sitter** only if `ast.parse()` fails (syntax errors in the target repo). Tree-sitter is more tolerant of partial/broken files.
- Extract: module-level functions, classes, methods, class variables with type annotations.
- Include function signatures (parameter names and type hints) but NOT function bodies.
- Sort files alphabetically for deterministic output.
- Cap the total map at 8000 characters. If longer, prioritize files with more symbols and truncate the rest with `"... and N more files"`.

### 10.3 Test Specification (`tests/context/test_repo_map.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_parse_file_extracts_classes` | A file with `class Foo:` → entry with `type="class", name="Foo"`. |
| `test_parse_file_extracts_methods` | Methods inside a class have `parent="ClassName"`. |
| `test_parse_file_extracts_functions` | Module-level `def bar():` → `type="function", parent=None`. |
| `test_parse_file_includes_signatures` | `def foo(x: int, y: str) -> bool` → signature captured. |
| `test_parse_file_handles_syntax_error` | A file with invalid Python → returns empty list (not crash). |
| `test_generate_map_produces_readable_output` | Output contains file paths, indented class/function names. |
| `test_generate_map_sorts_alphabetically` | File `a.py` appears before `z.py`. |
| `test_generate_map_caps_at_8000_chars` | With 100 large files, output ≤ 8000 chars with truncation notice. |
| `test_generate_map_excludes_non_python` | `.txt`, `.md`, `.yaml` files are excluded. |
| `test_format_map_indents_methods` | Methods are indented under their class. |

### 10.4 Acceptance Criteria

- [ ] `pytest tests/context/test_repo_map.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 11. Module 8: Context Engineering — Output Compaction

**Goal:** Build the output compaction system that keeps the LLM's context window clean by truncating verbose outputs, extracting key information from tracebacks, and masking stale observations.

**Files:** `src/repopilot/context/compaction.py`

### 11.1 Interface Contract

```python
class OutputCompactor:
    """Compacts verbose outputs to keep the LLM's context window focused."""

    def compact_pytest_output(self, raw_output: str, max_chars: int = 3000) -> str:
        """
        Extract the essential information from pytest output:
        - Number of passed/failed/errored tests.
        - For failures: the test name, the assertion line, and the last frame of the traceback.
        - Strips all passing test verbose output.

        Returns a compact summary string.
        """

    def compact_traceback(self, raw_traceback: str, max_frames: int = 3) -> str:
        """
        Reduce a Python traceback to the last N frames + the exception line.
        Strips absolute paths to relative paths.
        Strips memory addresses (0x...).
        """

    def compact_command_output(self, raw_output: str, max_chars: int = 5000) -> str:
        """
        Generic output compaction:
        - If output ≤ max_chars, return as-is.
        - Otherwise, keep the first 20% and last 60% of max_chars, with a
          "[... {N} chars omitted ...]" separator.
        """

    def compute_error_hash(self, error_output: str) -> str:
        """
        Compute a normalized hash of an error for stagnation detection.

        Normalization:
        - Strip line numbers from tracebacks.
        - Strip absolute file paths (keep only basename).
        - Strip memory addresses.
        - Strip timestamps.
        - sha256 of the normalized string.
        """

    def mask_stale_observations(self, messages: list[Message], max_tool_results: int = 10) -> list[Message]:
        """
        In the conversation history, collapse old tool results to one-line summaries
        to prevent context rot. Keep only the most recent `max_tool_results` in full.

        For older tool results, replace content with:
        "[Previous {tool_name} result - {success/failure} - {first_line_of_output}]"
        """
```

### 11.2 Test Specification (`tests/context/test_compaction.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_compact_pytest_extracts_summary_line` | "2 passed, 1 failed" is in the output. |
| `test_compact_pytest_includes_failure_details` | Failed test name and assertion error are present. |
| `test_compact_pytest_strips_passing_tests` | Individual "PASSED" lines are removed. |
| `test_compact_traceback_keeps_last_n_frames` | With 10 frames and `max_frames=3`, output has exactly 3 frames + exception. |
| `test_compact_traceback_strips_abs_paths` | `/home/user/project/src/foo.py` → `src/foo.py`. |
| `test_compact_traceback_strips_memory_addresses` | `<object at 0x7f1234>` → `<object at 0x...>`. |
| `test_compact_command_output_short_passthrough` | Output under max_chars is unchanged. |
| `test_compact_command_output_long_truncation` | Output over max_chars is truncated with ellipsis marker. |
| `test_compute_error_hash_same_error_same_hash` | Same error with different line numbers → same hash. |
| `test_compute_error_hash_different_error_different_hash` | Different exceptions → different hashes. |
| `test_mask_stale_observations_keeps_recent` | Last 10 tool results are preserved in full. |
| `test_mask_stale_observations_collapses_old` | 11th-oldest tool result is replaced with one-line summary. |

### 11.3 Acceptance Criteria

- [ ] `pytest tests/context/test_compaction.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 12. Module 9: Deterministic Post-Edit Hooks

**Goal:** Build the automatic hooks that fire immediately after every file edit — without waiting for the LLM to request them — to validate syntax and run tests.

**Files:** `src/repopilot/tools/hooks.py`

### 12.1 Interface Contract

```python
class PostEditHookRunner:
    """Runs deterministic checks after every file edit."""

    def __init__(self, sandbox: SandboxManager, container_id: str, tracer: ExecutionTracer,
                 lint_command: str, test_command: str) -> None: ...

    async def run_syntax_check(self, edited_file_path: str) -> HookResult:
        """
        Run `python -c "import ast; ast.parse(open('{path}').read())"` to check syntax.
        Returns HookResult with pass/fail and any error message.
        """

    async def run_lint_check(self, edited_file_path: str) -> HookResult:
        """
        Run the configured lint command (e.g., `ruff check {path}`).
        Returns HookResult with pass/fail and compact output.
        """

    async def run_tests(self, edited_file_path: str, reproduction_script: str | None = None) -> HookResult:
        """
        Run:
        1. The reproduction script (if provided): `python .repopilot_tmp/reproduce.py`
        2. Related test files (heuristically matched by module name).

        Returns HookResult with aggregated pass/fail and compact output.
        """

    async def run_all_hooks(self, edited_file_path: str, reproduction_script: str | None = None) -> list[HookResult]:
        """
        Run syntax → lint → tests in sequence.
        If syntax fails, skip lint and tests (file is broken).
        Records all results in the tracer.
        Returns list of HookResults.
        """

    def find_related_tests(self, edited_file_path: str, all_test_files: list[str]) -> list[str]:
        """
        Heuristically find test files related to the edited source file.

        Strategy:
        - If edited file is `src/module/foo.py`, look for `test_foo.py` or `foo_test.py`
          in any test directory.
        - If no match, return empty list (caller decides whether to run full suite).
        """


class HookResult(BaseModel):
    hook_name: str  # "syntax_check", "lint_check", "test_run"
    passed: bool
    output: str     # Compacted output
    file_path: str
```

### 12.2 Implementation Details

- **Syntax check** is ultra-fast (pure Python AST parse). Always runs first.
- **Lint check** runs `ruff check --output-format=text {path}` and parses output for errors vs warnings. Only errors cause failure.
- **Test run** uses `OutputCompactor.compact_pytest_output()` on the raw test output.
- If syntax check fails, the hook system should suggest the LLM revert or fix the syntax error. Include the exact syntax error with line number in the result.
- All hook results are recorded in the tracer.

### 12.3 Test Specification (`tests/tools/test_hooks.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_syntax_check_passes_valid_python` | Valid Python file → `passed=True`. |
| `test_syntax_check_fails_invalid_python` | File with syntax error → `passed=False`, error includes line number. |
| `test_lint_check_passes_clean_code` | Clean code → `passed=True`. |
| `test_lint_check_fails_on_errors` | Code with lint errors → `passed=False`. |
| `test_run_tests_passes_on_success` | Tests pass → `passed=True`. |
| `test_run_tests_fails_on_failure` | Tests fail → `passed=False`, output includes failure info. |
| `test_run_all_hooks_skips_later_on_syntax_fail` | Syntax fail → returns only syntax result, no lint/test. |
| `test_run_all_hooks_runs_all_on_syntax_pass` | Syntax pass → all three hooks run. |
| `test_find_related_tests_matches_by_name` | `src/foo.py` → finds `tests/test_foo.py`. |
| `test_find_related_tests_no_match_returns_empty` | No matching test file → empty list. |
| `test_hooks_record_telemetry` | After running hooks, tracer has `hook_result` events. |

### 12.4 Acceptance Criteria

- [ ] `pytest tests/tools/test_hooks.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 13. Module 10: Orchestrator — FSM & Budget Manager

**Goal:** Implement the Finite State Machine that controls the agent's execution lifecycle and the budget manager that enforces resource limits.

**Files:** `src/repopilot/orchestrator/state_machine.py`, `src/repopilot/orchestrator/budget.py`

### 13.1 FSM Interface Contract

```python
class AgentFSM:
    """Finite State Machine governing the agent's execution lifecycle."""

    VALID_TRANSITIONS: ClassVar[dict[AgentState, set[AgentState]]] = {
        AgentState.INIT: {AgentState.EXPLORE},
        AgentState.EXPLORE: {AgentState.REPRODUCE, AgentState.FAILED},
        AgentState.REPRODUCE: {AgentState.PATCH, AgentState.EXPLORE, AgentState.FAILED},
        AgentState.PATCH: {AgentState.VERIFY, AgentState.FAILED},
        AgentState.VERIFY: {AgentState.PATCH, AgentState.COMPLETE, AgentState.FAILED},
        AgentState.COMPLETE: set(),  # Terminal state
        AgentState.FAILED: set(),    # Terminal state
    }

    def __init__(self, config: HarnessConfig, tracer: ExecutionTracer) -> None: ...

    @property
    def current_state(self) -> AgentState: ...

    def transition(self, to_state: AgentState, reason: str = "") -> None:
        """
        Transition to a new state.
        Raises ValueError if the transition is not valid.
        Records the transition in the tracer.
        """

    def is_terminal(self) -> bool:
        """Check if current state is COMPLETE or FAILED."""

    def can_transition_to(self, to_state: AgentState) -> bool:
        """Check if a transition is valid without performing it."""

    def get_system_prompt(self) -> str:
        """Return the system prompt appropriate for the current state."""

    def get_state_instruction(self) -> str:
        """Return specific instructions for what the agent should do in the current state."""
```

### 13.2 Budget Manager Interface

```python
class BudgetManager:
    """Tracks and enforces step, retry, and token budgets."""

    def __init__(self, config: BudgetConfig) -> None: ...

    def consume_step(self) -> None:
        """Increment step counter. Raises BudgetExhausted if max_steps reached."""

    def consume_retry(self) -> None:
        """Increment retry counter. Raises BudgetExhausted if max_retries reached."""

    def consume_tokens(self, prompt_tokens: int, completion_tokens: int) -> None:
        """Add tokens to running total. Raises BudgetExhausted if max_total_tokens reached."""

    @property
    def steps_remaining(self) -> int: ...

    @property
    def retries_remaining(self) -> int: ...

    @property
    def tokens_remaining(self) -> int: ...

    @property
    def tokens_consumed(self) -> int: ...

    def get_budget_summary(self) -> str:
        """Return human-readable budget status string for injection into prompts."""
```

### 13.3 Stagnation Detector

Include in `state_machine.py`:

```python
class StagnationDetector:
    """Detects when the agent is stuck in a loop producing the same error."""

    def __init__(self, max_consecutive_duplicates: int = 2) -> None: ...

    def record_error(self, error_hash: str) -> None:
        """Record an error hash. Raises StagnationDetected if same hash seen consecutively."""

    def reset(self) -> None:
        """Reset the detector (called on successful state transition)."""
```

### 13.4 Test Specification

**`tests/orchestrator/test_state_machine.py`:**

| Test Name | What It Asserts |
|-----------|----------------|
| `test_initial_state_is_init` | FSM starts in `INIT`. |
| `test_valid_transition_succeeds` | `INIT → EXPLORE` works. |
| `test_invalid_transition_raises` | `INIT → PATCH` raises `ValueError`. |
| `test_complete_is_terminal` | `is_terminal()` returns True in `COMPLETE`. |
| `test_failed_is_terminal` | `is_terminal()` returns True in `FAILED`. |
| `test_full_happy_path` | `INIT → EXPLORE → REPRODUCE → PATCH → VERIFY → COMPLETE` succeeds. |
| `test_verify_can_loop_back_to_patch` | `VERIFY → PATCH` is valid. |
| `test_reproduce_can_go_back_to_explore` | `REPRODUCE → EXPLORE` is valid (re-exploration). |
| `test_transition_records_telemetry` | After transition, tracer has a `state_transition` event. |
| `test_get_state_instruction_varies_by_state` | Different states return different instruction strings. |

**`tests/orchestrator/test_budget.py`:**

| Test Name | What It Asserts |
|-----------|----------------|
| `test_initial_budget_values` | Steps remaining equals max_steps, etc. |
| `test_consume_step_decrements` | After 1 step, `steps_remaining == max_steps - 1`. |
| `test_consume_step_raises_at_limit` | After max_steps calls, next call raises `BudgetExhausted`. |
| `test_consume_retry_raises_at_limit` | After max_retries calls, next call raises `BudgetExhausted`. |
| `test_consume_tokens_accumulates` | After consuming 1000+2000 tokens, `tokens_consumed == 3000`. |
| `test_consume_tokens_raises_at_limit` | Exceeding max_total_tokens raises `BudgetExhausted`. |
| `test_budget_summary_is_readable` | `get_budget_summary()` contains steps, retries, and tokens info. |
| `test_stagnation_detector_allows_different_errors` | Two different error hashes → no exception. |
| `test_stagnation_detector_raises_on_consecutive_same` | Same hash twice → `StagnationDetected`. |
| `test_stagnation_detector_reset_clears_history` | After reset, same hash doesn't trigger immediately. |

### 13.5 Acceptance Criteria

- [ ] `pytest tests/orchestrator/ -v` — all pass.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 14. Module 11: Orchestrator — Agent Loop Integration

**Goal:** Wire everything together into the main agent loop that drives the LLM through the FSM stages, calling tools, handling responses, and managing the conversation.

**Files:** `src/repopilot/orchestrator/agent_loop.py` (new file, add to directory structure)

### 14.1 Interface Contract

```python
class AgentLoop:
    """Main agent loop that drives the LLM through the FSM."""

    def __init__(self, config: HarnessConfig, repo_path: Path, issue_text: str,
                 base_sha: str | None = None) -> None: ...

    async def run(self) -> ExecutionTrace:
        """
        Execute the full agent lifecycle:

        1. INIT:
           a. Create Docker sandbox.
           b. Discover environment (test command, lint command).
           c. Apply governance locks.
           d. Generate repo map.
           e. Transition to EXPLORE.

        2. EXPLORE:
           a. Send system prompt + issue + repo map to LLM.
           b. LLM uses read-only tools to explore.
           c. When LLM signals readiness, transition to REPRODUCE.

        3. REPRODUCE:
           a. LLM writes reproduction script to .repopilot_tmp/.
           b. LLM runs the script.
           c. If reproduction confirms failure (non-zero exit), transition to PATCH.
           d. If reproduction doesn't confirm, stay in REPRODUCE or go back to EXPLORE.

        4. PATCH:
           a. LLM uses edit_file to modify source code.
           b. Post-edit hooks fire automatically after each edit.
           c. When LLM signals done editing, transition to VERIFY.

        5. VERIFY:
           a. Run full test suite + reproduction script.
           b. If all pass → COMPLETE.
           c. If fail → compact error, check stagnation, decrement retry, → PATCH.

        6. COMPLETE:
           a. Clean up .repopilot_tmp/.
           b. Run final full test suite.
           c. Audit git diff for unauthorized changes.
           d. Generate patch diff.
           e. Finalize trace.

        Returns the ExecutionTrace.
        """

    async def _run_init_stage(self) -> None:
        """Handle INIT stage logic."""

    async def _run_agent_step(self) -> None:
        """
        Execute one iteration of the agent loop:
        1. Build messages (system prompt + conversation history with masking).
        2. Call LLM.
        3. Parse response for tool calls or state transition signals.
        4. Execute tool calls via router.
        5. If write tool, run post-edit hooks.
        6. Append results to conversation.
        7. Check budgets.
        """

    def _build_system_prompt(self) -> str:
        """Construct the system prompt for the current state, including repo map, budget summary."""

    def _detect_state_transition_signal(self, assistant_message: Message) -> AgentState | None:
        """
        Detect if the LLM is signaling a state transition.

        The LLM signals transitions via special tool calls:
        - `signal_reproduce_ready` → transition to REPRODUCE
        - `signal_bug_reproduced` → transition to PATCH (with reproduction evidence)
        - `signal_patch_complete` → transition to VERIFY
        - `signal_exploration_needed` → back to EXPLORE

        Returns the target state, or None if no transition signal.
        """

    async def _discover_environment(self) -> None:
        """
        Discover test_command and lint_command by inspecting config files.
        Priority: repopilot.yaml > pyproject.toml > pytest.ini > setup.cfg > Makefile > defaults.
        """

    async def _cleanup_scratchpad(self) -> None:
        """Remove all files in .repopilot_tmp/."""
```

### 14.2 State Transition Signals (Special Tools)

Add these pseudo-tools to the tool definitions. They don't perform filesystem operations — they're signals:

```python
TRANSITION_TOOLS = [
    ToolDefinition(
        name="signal_reproduce_ready",
        description="Signal that you have finished exploring and are ready to write a reproduction script.",
        parameters=[]
    ),
    ToolDefinition(
        name="signal_bug_reproduced",
        description="Signal that the reproduction script has confirmed the bug. Include the evidence.",
        parameters=[
            ToolParameter(name="evidence", type="string",
                         description="The key error output proving the bug is reproduced.", required=True)
        ]
    ),
    ToolDefinition(
        name="signal_patch_complete",
        description="Signal that you have finished editing and want to verify the fix.",
        parameters=[]
    ),
]
```

### 14.3 System Prompt Template

The system prompt should be structured like this:

```
You are RepoPilot, an autonomous software maintenance agent. You resolve GitHub issues by exploring code, reproducing bugs, implementing fixes, and verifying solutions.

## Current State: {state}
{state_specific_instructions}

## Repository Map
{repo_map}

## Issue to Resolve
{issue_text}

## Available Tools
{tool_descriptions}

## Budget Status
{budget_summary}

## Rules
1. NEVER modify test files, config files, or CI files. You will be blocked.
2. Write reproduction scripts ONLY in .repopilot_tmp/.
3. Focus on minimal, targeted fixes. Do not refactor unrelated code.
4. When you encounter an error, analyze it carefully before retrying.
5. Signal state transitions using the appropriate signal tools.
```

### 14.4 Test Specification (`tests/orchestrator/test_agent_loop.py`)

These tests mock the LLM client to control responses:

| Test Name | What It Asserts |
|-----------|----------------|
| `test_init_stage_creates_sandbox` | After init, sandbox is running. |
| `test_init_stage_discovers_environment` | `test_command` is set based on config files. |
| `test_init_stage_generates_repo_map` | Repo map is non-empty. |
| `test_init_stage_applies_governance_locks` | Governance locks are applied (mocked verification). |
| `test_explore_to_reproduce_transition` | LLM calling `signal_reproduce_ready` triggers transition. |
| `test_reproduce_gate_blocks_without_evidence` | Trying to transition to PATCH without reproduction → stays in REPRODUCE. |
| `test_reproduce_to_patch_with_evidence` | Successful reproduction → transition to PATCH. |
| `test_post_edit_hooks_fire_after_edit` | After `edit_file`, hooks are automatically called. |
| `test_verify_success_goes_to_complete` | All tests pass in VERIFY → COMPLETE. |
| `test_verify_failure_loops_to_patch` | Tests fail in VERIFY → back to PATCH, retry decremented. |
| `test_budget_exhaustion_goes_to_failed` | Exceeding step budget → FAILED state. |
| `test_stagnation_goes_to_failed` | Same error twice → FAILED with stagnation reason. |
| `test_complete_cleans_scratchpad` | After COMPLETE, `.repopilot_tmp/` is empty. |
| `test_complete_audits_diff` | After COMPLETE, git diff audit runs. |
| `test_full_happy_path_integration` | Mock LLM through full INIT→...→COMPLETE lifecycle. |

### 14.5 Acceptance Criteria

- [ ] `pytest tests/orchestrator/test_agent_loop.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 15. Module 12: CLI Interface

**Goal:** Build the user-facing CLI with `solve`, `benchmark`, and `inspect-trace` commands.

**Files:** `src/repopilot/cli.py`

### 15.1 CLI Commands

```
repopilot solve --repo <path> --issue <file_or_text> [--base-sha <sha>] [--model <model>]
                [--config <yaml>] [--output-dir <dir>] [--dry-run] [--verbose]

repopilot benchmark --tasks <dir_or_file> --profile <baseline|governance|full>
                    [--model <model>] [--output-dir <dir>] [--max-workers <n>]

repopilot inspect-trace <trace_file> [--filter-state <state>] [--filter-tool <tool>]
                        [--format text|json|html]
```

### 15.2 Implementation Details

- Use `click` for CLI framework.
- `solve`:
  1. Load config (merge CLI args > config file > defaults).
  2. Read issue text from file or stdin.
  3. Instantiate `AgentLoop` and call `await loop.run()`.
  4. Save outputs to `output-dir`: `patch.diff`, `pr_description.md`, `trace.json`.
  5. Print summary to terminal using `rich`.
- `benchmark`:
  1. Load task list (SWE-bench format or custom format).
  2. For each task, run `solve` with the specified profile.
  3. Aggregate results and save summary.
- `inspect-trace`:
  1. Load `trace.json`.
  2. Apply filters.
  3. Render as terminal table, raw JSON, or HTML.

### 15.3 Test Specification (`tests/test_cli.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_solve_requires_repo_flag` | Missing `--repo` → error message. |
| `test_solve_requires_issue_flag` | Missing `--issue` → error message. |
| `test_solve_loads_config_file` | `--config custom.yaml` → config values are applied. |
| `test_solve_cli_model_overrides_config` | `--model qwen3` overrides config file model. |
| `test_inspect_trace_renders_text` | Given a valid trace file, text output is produced. |
| `test_inspect_trace_filters_by_state` | `--filter-state PATCH` → only PATCH events shown. |
| `test_inspect_trace_invalid_file` | Non-existent file → clean error message. |
| `test_help_shows_all_commands` | `--help` lists solve, benchmark, inspect-trace. |

### 15.4 Acceptance Criteria

- [ ] `pytest tests/test_cli.py -v` — all pass.
- [ ] `repopilot --help` shows all commands.
- [ ] `repopilot solve --help` shows all options.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 16. Module 13: Reporter & PR Artifact Generation

**Goal:** Generate the final deliverables: `patch.diff`, `pr_description.md`, and HTML trace summary.

**Files:** `src/repopilot/telemetry/reporter.py`

### 16.1 Interface Contract

```python
class ReportGenerator:
    """Generates final deliverables from an execution trace."""

    def generate_patch_diff(self, sandbox: SandboxManager, container_id: str, base_sha: str) -> str:
        """Run `git diff <base_sha>` and return the unified diff string."""

    def generate_pr_description(self, trace: ExecutionTrace, issue_text: str, patch_diff: str) -> str:
        """
        Generate a structured PR description in markdown:

        ## Summary
        [One-paragraph description of the fix]

        ## Issue
        [Original issue text]

        ## Changes Made
        [List of files changed with brief descriptions]

        ## Verification
        - Reproduction script: [pass/fail]
        - Test suite: [pass/fail]
        - Lint: [pass/fail]

        ## Agent Telemetry
        - Total steps: N
        - Total tokens: N
        - Retries: N
        - Duration: N seconds
        """

    def generate_trace_summary(self, trace: ExecutionTrace, format: str = "text") -> str:
        """
        Generate a human-readable trace summary.
        Formats: 'text' (terminal), 'html' (rich report), 'json' (raw).
        """

    def save_artifacts(self, output_dir: Path, patch_diff: str, pr_description: str,
                       trace: ExecutionTrace) -> dict[str, Path]:
        """
        Save all artifacts to output_dir:
        - patch.diff
        - pr_description.md
        - trace.json
        Returns dict of artifact_name → file_path.
        """
```

### 16.2 Test Specification (`tests/telemetry/test_reporter.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_generate_pr_description_has_all_sections` | Output contains "Summary", "Issue", "Changes Made", "Verification", "Telemetry". |
| `test_generate_pr_description_includes_issue_text` | The original issue text appears in the PR description. |
| `test_generate_trace_summary_text_format` | Text format is human-readable, contains state transitions. |
| `test_generate_trace_summary_json_format` | JSON format is valid JSON. |
| `test_save_artifacts_creates_files` | All three files exist in output_dir after save. |
| `test_save_artifacts_patch_is_valid_diff` | `patch.diff` starts with `diff --git` or is empty (if no changes). |
| `test_save_artifacts_returns_paths` | Return dict has keys `patch_diff`, `pr_description`, `trace`. |

### 16.3 Acceptance Criteria

- [ ] `pytest tests/telemetry/test_reporter.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v -m "not integration"` — all prior tests still pass.

---

## 17. Module 14: End-to-End Integration Testing

**Goal:** Validate the entire system works end-to-end with a controlled test repository and a mock LLM.

**Files:** `tests/integration/test_end_to_end.py`, `tests/integration/fixtures/` (test repo fixtures)

### 17.1 Test Fixtures

Create a minimal Python repository fixture in `tests/integration/fixtures/sample_repo/`:

```
sample_repo/
├── pyproject.toml          # Minimal config with pytest
├── src/
│   └── calculator/
│       ├── __init__.py
│       └── math_ops.py     # Has a deliberate bug (e.g., divide doesn't handle zero)
└── tests/
    └── test_math_ops.py    # Existing tests (some pass, some fail due to the bug)
```

**The bug:** `math_ops.divide(a, b)` doesn't handle `b == 0`, raising an unhandled `ZeroDivisionError` instead of a custom `DivisionByZeroError`.

**The issue:** "When calling `divide(10, 0)`, the function raises a raw `ZeroDivisionError` instead of a descriptive `DivisionByZeroError` as documented."

### 17.2 Mock LLM Behavior

Create a `MockLLMClient` that returns scripted responses to simulate the happy path:

1. **EXPLORE**: Returns tool calls to `read_file_lines("src/calculator/math_ops.py")` and `grep_search("divide")`.
2. **REPRODUCE**: Returns `create_file(".repopilot_tmp/repro.py", ...)` with a script that calls `divide(10, 0)`.
3. **PATCH**: Returns `edit_file("src/calculator/math_ops.py", old_str="...", new_str="...")` to add the zero check.
4. **VERIFY**: (Hooks run automatically and pass).

### 17.3 End-to-End Test Cases

| Test Name | What It Asserts |
|-----------|----------------|
| `test_e2e_happy_path_resolves_bug` | Full run produces a patch that fixes the divide-by-zero bug. Final state is COMPLETE. |
| `test_e2e_patch_diff_is_clean` | The generated diff only modifies `src/calculator/math_ops.py`. No test files touched. |
| `test_e2e_trace_is_complete` | Trace contains events for all states: INIT through COMPLETE. |
| `test_e2e_pr_description_generated` | PR description file exists and contains all sections. |
| `test_e2e_governance_blocks_test_edit` | Mock LLM tries to edit `tests/test_math_ops.py` → blocked, logged in trace. |
| `test_e2e_retry_on_bad_patch` | Mock LLM's first patch is wrong (syntax error), hook catches it, retry produces correct patch. |
| `test_e2e_budget_exhaustion_fails_cleanly` | With `max_steps=3`, system runs out of budget and enters FAILED gracefully. |
| `test_e2e_stagnation_detection` | Mock LLM produces same wrong patch twice → FAILED with stagnation. |
| `test_e2e_scratchpad_cleaned` | After completion, `.repopilot_tmp/` is empty. |
| `test_e2e_unauthorized_changes_reverted` | If somehow a test file is modified, the diff audit reverts it. |

### 17.4 Acceptance Criteria

- [ ] `pytest tests/integration/test_end_to_end.py -v -m integration` — all pass.
- [ ] The entire test suite passes: `pytest tests/ -v` — zero failures.

---

## 18. Module 15: Benchmarking Framework (Ablation Study)

**Goal:** Build the framework to run controlled experiments comparing Config A, B, and C on SWE-bench Lite tasks.

**Files:** `benchmarks/run_ablation.py`, `configs/ablation_profiles.yaml`

### 18.1 Implementation

```python
"""
Ablation benchmark runner.

Usage:
    python benchmarks/run_ablation.py --tasks tasks.json --profile full --model qwen/qwen3-coder
"""

# 1. Load tasks from SWE-bench format JSON
# 2. For each task:
#    a. Set up repo at the specified commit
#    b. Apply the ablation profile config
#    c. Run repopilot solve
#    d. Check if the gold patch's test passes with the generated patch
#    e. Record result
# 3. Aggregate and save results

class AblationRunner:
    def __init__(self, tasks_path: Path, profile: str, model: str, output_dir: Path) -> None: ...
    async def run_all(self) -> BenchmarkResults: ...
    async def run_single(self, task: dict) -> TaskResult: ...
    def aggregate_results(self, results: list[TaskResult]) -> BenchmarkResults: ...
    def save_report(self, results: BenchmarkResults) -> None: ...

class TaskResult(BaseModel):
    task_id: str
    resolved: bool
    governance_violations: int
    total_tokens: int
    total_steps: int
    duration_seconds: float
    final_state: AgentState
    error: str = ""

class BenchmarkResults(BaseModel):
    profile: str
    model: str
    total_tasks: int
    resolved: int
    resolve_rate: float
    avg_tokens: float
    avg_steps: float
    avg_duration: float
    governance_violations: int
    stagnation_count: int
    budget_exhaustion_count: int
    results: list[TaskResult]
```

### 18.2 Test Specification (`tests/test_benchmark.py`)

| Test Name | What It Asserts |
|-----------|----------------|
| `test_ablation_runner_loads_tasks` | Tasks file is parsed correctly. |
| `test_ablation_runner_applies_profile` | Config A disables repo map, governance, etc. Config C enables all. |
| `test_aggregate_results_computes_rates` | With 2/5 resolved, resolve_rate == 0.4. |
| `test_save_report_creates_file` | Report file exists after save. |

### 18.3 Acceptance Criteria

- [ ] `pytest tests/test_benchmark.py -v` — all pass.
- [ ] Regression: `pytest tests/ -v` — all prior tests still pass.
- [ ] The full test suite (all modules) is green: `pytest tests/ -v --tb=short`.

---

## 19. Regression Testing Strategy

This strategy ensures no module breaks when subsequent modules are added.

### 19.1 After Every Module

Run:
```bash
# Full non-integration test suite
pytest tests/ -v -m "not integration" --tb=short

# If Docker is available, also run integration tests
pytest tests/ -v --tb=short
```

### 19.2 Test Pyramid

```
                    ┌─────────────────┐
                    │   E2E Tests     │  ← Module 14 (few, slow, high confidence)
                    │   (5-10 tests)  │
                    ├─────────────────┤
                    │  Integration    │  ← Modules 3,4,14 (Docker-dependent)
                    │  (15-20 tests)  │
                    ├─────────────────┤
                    │   Unit Tests    │  ← Modules 0-13 (fast, no Docker)
                    │  (80-100 tests) │
                    └─────────────────┘
```

### 19.3 CI-Equivalent Local Check

Before considering any module complete, run:
```bash
ruff check src/ tests/
pytest tests/ -v -m "not integration" --tb=short --cov=src/repopilot --cov-report=term-missing
```

Coverage target: **≥80%** line coverage across all modules.

---

## 20. Dependency Graph

This diagram shows which modules depend on which, and therefore the strict build order:

```
Module 0 (Scaffolding)
    │
    ├── Module 1 (Telemetry) ──────────────────────────┐
    │       │                                           │
    │       ├── Module 2 (LLM Client)                   │
    │       │                                           │
    │       ├── Module 3 (Docker Sandbox) ──┐           │
    │       │                               │           │
    │       │   Module 4 (Governance) ◄─────┘           │
    │       │       │                                   │
    │       │       ├── Module 5 (Tools) ◄──────────────┤
    │       │       │       │                           │
    │       │       │       └── Module 6 (Router) ◄─────┤
    │       │       │                                   │
    │       ├── Module 7 (Repo Map)                     │
    │       │                                           │
    │       ├── Module 8 (Compaction)                    │
    │       │                                           │
    │       ├── Module 9 (Hooks) ◄──────────────────────┤
    │       │                                           │
    │       └── Module 10 (FSM + Budget) ◄──────────────┘
    │               │
    │               └── Module 11 (Agent Loop)
    │                       │
    │                       ├── Module 12 (CLI)
    │                       │
    │                       ├── Module 13 (Reporter)
    │                       │
    │                       ├── Module 14 (E2E Tests)
    │                       │
    │                       └── Module 15 (Benchmarks)
```

**Parallelizable groups** (can be built simultaneously by separate developers):
- Modules 2, 3 (independent of each other, both depend only on Module 0+1)
- Modules 7, 8 (independent context engineering modules)
- Modules 12, 13 (independent output modules, both depend on Module 11)

---

## Appendix A: Environment Discovery Priority Chain

When RepoPilot boots a container, it discovers the test and lint commands in this order:

1. **`repopilot.yaml`** (explicit manifest):
   ```yaml
   test_command: "python -m pytest tests/ -x"
   lint_command: "ruff check --fix"
   install_command: "pip install -e ."
   python_version: "3.11"
   ```

2. **`pyproject.toml`** `[tool.pytest.ini_options]`:
   - If present, use `python -m pytest` with any `testpaths` and `addopts`.

3. **`pytest.ini`**: If present, use `python -m pytest`.

4. **`setup.cfg`** `[tool:pytest]`: If present, use `python -m pytest`.

5. **`Makefile`**: Grep for a `test:` target. If found, use `make test`.

6. **Fallback**: `python -m pytest` with no additional args.

For lint command: Always default to `ruff check` (installed in the sandbox image). If `ruff` config exists in `pyproject.toml`, it's picked up automatically.

---

## Appendix B: Error Hash Normalization Algorithm

```python
import hashlib
import re

def compute_error_hash(error_output: str) -> str:
    normalized = error_output
    # Strip line numbers: "line 42" → "line N"
    normalized = re.sub(r'line \d+', 'line N', normalized)
    # Strip file paths: keep only basename
    normalized = re.sub(r'File ".*[/\\]([^/\\"]+)"', r'File "\1"', normalized)
    # Strip memory addresses
    normalized = re.sub(r'0x[0-9a-fA-F]+', '0x...', normalized)
    # Strip timestamps
    normalized = re.sub(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}', 'TIMESTAMP', normalized)
    # Collapse whitespace
    normalized = re.sub(r'\s+', ' ', normalized).strip()
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]
```

---

## Appendix C: Checklist for the Implementer

Use this checklist to track progress. Check off each item as it's completed:

- [ ] **Module 0**: Scaffolding done, `pip install -e ".[dev]"` works, models/exceptions tested
- [ ] **Module 1**: Telemetry tracer implemented and tested
- [ ] **Module 2**: LLM client with tool-call parsing implemented and tested
- [ ] **Module 3**: Docker sandbox manager implemented and integration-tested
- [ ] **Module 4**: Governance layer (3 layers) implemented and tested
- [ ] **Module 5**: Filesystem + shell tools implemented and tested
- [ ] **Module 6**: Tool router with state-dependent availability implemented and tested
- [ ] **Module 7**: AST repo map generator implemented and tested
- [ ] **Module 8**: Output compaction + error hashing implemented and tested
- [ ] **Module 9**: Post-edit hooks (syntax, lint, test) implemented and tested
- [ ] **Module 10**: FSM + budget manager + stagnation detector implemented and tested
- [ ] **Module 11**: Agent loop wiring all modules together, implemented and tested
- [ ] **Module 12**: CLI (solve, benchmark, inspect-trace) implemented and tested
- [ ] **Module 13**: Reporter (patch.diff, pr_description.md, trace summary) implemented and tested
- [ ] **Module 14**: End-to-end integration tests all passing
- [ ] **Module 15**: Benchmarking framework implemented and tested
- [ ] **Final**: `pytest tests/ -v --tb=short` — ZERO failures, ≥80% coverage
