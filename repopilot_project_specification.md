# RepoPilot: Agent Harness for Autonomous Software Maintenance

> **Core Thesis:** $\text{Agent} = \text{Model} + \text{Harness}$
>
> A production-grade **Agent Harness** built around open-weight Large Language Models (LLMs) that transforms probabilistic reasoning into reliable, deterministic software maintenance—built systematically on top of three core engineering primitives: **Workflow**, **Architecture**, and **Observability**.

## 1. Executive Summary (The "What")

**RepoPilot** is an autonomous software maintenance agent designed to resolve real-world GitHub issues in Python repositories without human intervention. Given a repository, a base commit, and an issue description, RepoPilot spins up an isolated, network-restricted Docker sandbox, maps the codebase to prevent context dilution, reproduces the reported bug, implements a targeted source-code fix, verifies the solution against linters and test suites, self-corrects when tests fail, and outputs a verified Pull Request patch alongside complete execution telemetry.

Crucially, RepoPilot is built strictly using **open-weight models** (e.g., Qwen3-Coder, DeepSeek-V4.1-Flash, Llama-3.3) to prove that disciplined **Harness Engineering**—not merely relying on frontier proprietary APIs—is what makes an agentic system trustworthy, safe, and production-ready.

## 2. Motivation & Objectives (The "Why")

### 2.1 Practical Engineering Problem

Software engineers spend a massive portion of their time triaging unfamiliar repositories, reproducing bug reports, tracing dependencies, writing patches, and running regression tests. While raw LLMs can generate code snippets, wrapping an LLM in a naive `while` loop with bash access fails in real repositories due to:

* **Context Rot & Attention Dilution:** Dumping large files or verbose stack traces overwhelms open-weight models.

* **Premature Patching:** Models edit code before proving they have reproduced the actual bug.

* **Reward Hacking / Test Tampering:** Models modify or delete failing unit tests instead of fixing the underlying application bug.

* **Infinite Error Loops:** Models repeat the exact same failing edit until token budgets expire.

### 2.2 Project Goals

1. **Practical Mastery of Harness Engineering:** Translate theoretical harness concepts (tools, context management, sandboxes, hooks, guardrails) into a modular, deterministic runtime infrastructure built on **Workflow**, **Architecture**, and **Observability**.

2. **Empirical Proof via Ablation Benchmarking:** Demonstrate quantitatively—using subsets of **SWE-bench Lite**—that adding structured harness primitives dramatically increases the issue-resolution rate of the *exact same open-weight model*.

3. **Portfolio & Career Differentiation:** Provide a clean, inspectable, recruiter-ready systems engineering artifact that demonstrates senior-level AI reliability engineering rather than thin API wrapper development.

## 3. Core Engineering Primitives & System Architecture (The "How")

RepoPilot strictly decouples the **Probabilistic Brain (Open LLM)** from the **Deterministic Exoskeleton (Agent Harness)** across five architectural layers:

```
+-----------------------------------------------------------------------+
|                         ORCHESTRATION ENGINE                          |
|  Finite State Machine: EXPLORE -> REPRODUCE -> PATCH -> VERIFY -> PR  |
|  (Manages Retry Budgets, Stagnation Detection, and Token Governance)  |
+-----------------------------------+-----------------------------------+
                                    |
            +-----------------------+-----------------------+
            v                                               v
+-----------------------+                       +-----------------------+
|  MODEL INTERFACE      |                       |  CONTEXT MANAGER      |
|  - Open-Weight Client |                       |  - AST / Tree-Sitter  |
|    (Ollama/OpenRouter)|                       |    Repo Map Generator |
|  - Structured Tool    |                       |  - Observation Masking|
|    Schema Enforcement |                       |  - Error Compaction   |
+-----------------------+                       +-----------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
|                     GOVERNANCE & TOOL ROUTER LAYER                    |
|  - Path Allowlist/Denylist (Blocks Test & Config Modifications)       |
|  - Command Sanitizer (Blocks Destructive Shell Operations)            |
|  - Deterministic Post-Edit Hooks (Auto-Runs Linter & Test Suite)      |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
|                 ISOLATED SANDBOX & TELEMETRY LAYER                    |
|  - Ephemeral Docker Container (--network=none, unprivileged user)     |
|  - OS-Level Read-Only Locks on Discovered Test & Config Files         |
|  - Structured OpenTelemetry / JSON Execution Trace Logger             |
+-----------------------------------------------------------------------+

```

### 3.1 Primitive 1: Architecture (Separation of Concerns)

* **Orchestration Engine:** A deterministic Finite State Machine (FSM) governing valid state transitions, step budgets, and loop-breaking rules.

* **Model Interface Layer:** An OpenAI-compatible abstraction layer allowing seamless hot-swapping between local open models (via Ollama/vLLM) and hosted open-weight endpoints (via OpenRouter/Together) for benchmarking.

* **Context Manager:**

  * *AST Repository Map:* Uses `tree-sitter` / Python `ast` to extract file paths, class hierarchies, and function signatures at boot so the LLM locates relevant code without reading the entire repository.

  * *Observation Masking:* Truncates verbose terminal outputs and collapses resolved debugging logs so the active context window stays clean and focused.

* **Sandboxed Execution Environment:** Every issue runs inside a fresh, ephemeral Docker container with `--network=none` to prevent data exfiltration or unauthorized external downloads.

### 3.2 Primitive 2: Workflow (Loop Engineering & Deterministic Hooks)

RepoPilot enforces a gated, self-correcting execution lifecycle:

1. **Stage 1 — Initialization & Environment Discovery:**

   * Boots the Docker sandbox at `BASE_SHA`.

   * Inspects `pyproject.toml`, `pytest.ini`, `setup.cfg`, or `Makefile` to dynamically register the workspace's `test_command` and `lint_command` (or reads an optional `repopilot.yaml` manifest).

   * Generates the AST Repo Map.

2. **Stage 2 — Targeted Exploration (`EXPLORE`):**

   * The LLM receives the issue description + Repo Map and uses read-only tools (`read_file_lines`, `grep_search`, `find_symbol`) to locate the faulty module and existing tests.

3. **Stage 3 — Mandatory Reproduction Gate (`REPRODUCE`):**

   * **Hard Gate:** Source-code editing tools remain **locked** until the agent reproduces the bug.

   * The agent writes a temporary reproduction script inside a designated `.repopilot_tmp/` scratchpad and runs it.

   * Only when the reproduction confirms the expected failure (e.g., unhandled exception or failing assertion) does the FSM unlock source-file editing and transition to `PATCH`.

4. **Stage 4 — Patch Implementation & Post-Edit Hooks (`PATCH`):**

   * The LLM applies a targeted diff to application source files.

   * **Deterministic Post-Edit Hook:** Immediately upon file write—without waiting for the LLM to request it—the harness automatically runs:

     1. *Syntax & Lint Check (`ruff` / `ast.parse`):* Rejects and reverts malformed edits instantly with line-level feedback.

     2. *Test Suite Execution:* Runs the reproduction script alongside relevant existing unit tests.

5. **Stage 5 — Failure Recovery & Stagnation Governance (`VERIFY`):**

   * If tests fail, the harness compacts the traceback into a concise assertion summary and routes execution back to `PATCH` (decrementing `retry_budget`, e.g., max 4 attempts).

   * **Stagnation Detector:** If the model produces the exact same error hash twice consecutively, the harness injects a structured reflection prompt forcing it to re-inspect the failing test or halts cleanly if budgets are exhausted.

6. **Stage 6 — Packaging & Diff Sanitization (`COMPLETE`):**

   * Removes temporary scratchpad files, verifies a clean full test run, audits `git diff` against `BASE_SHA`, and generates the final deliverables.

### 3.3 Primitive 3: Observability (Telemetry & Evaluation)

Every execution generates structured telemetry (`trace_<run_id>.json`) capturing:

* State machine transitions and timestamps.

* Token usage (prompt vs. completion) and latency per step.

* Every tool invocation, argument payload, and execution output.

* Governance blocks triggered and post-edit hook pass/fail cycles.

## 4. Multi-Layer Governance & Tamper Prevention

Because Python repositories organize test suites inconsistently (`tests/`, `test/`, `src/**/test_*.py`), RepoPilot enforces **three deterministic defense layers** so the agent cannot cheat by modifying tests or config files:

1. **Layer 1 — Pre-Agent Heuristic Scan + OS-Level File Locks:**

   * At container boot (running as `root` before the LLM starts), the harness scans the workspace for test directories (`tests/`, `test/`), test files (`test_*.py`, `*_test.py`, `conftest.py`), and build/CI configs (`pyproject.toml`, `pytest.ini`, `.github/workflows/*`).

   * Ownership of all matched files is assigned to `root:root` with read-only permissions (`chmod 444`).

   * The agent runtime executes strictly as an unprivileged user (`agent_user`, UID 1000) without `sudo`, ensuring the **Linux kernel blocks unauthorized writes** even via raw shell commands (`sed`, `rm`, `echo >`).

2. **Layer 2 — Runtime Tool-Router Guardrails:**

   * File-editing tools check every target path against a `protected_paths` manifest before touching disk, returning a clear `GOVERNANCE_VIOLATION` error if a protected file is targeted.

3. **Layer 3 — Post-Execution Git-Diff Audit:**

   * Before finalizing a patch, the harness inspects `git diff --name-only BASE_SHA`. Any unauthorized changes to test/config patterns are automatically reverted (`git checkout BASE_SHA -- <path>`) and tests are re-executed against the untouched baseline suite.

## 5. Project Scope & Pragmatic Boundaries

To ensure high reliability and clean engineering execution, RepoPilot defines explicit scope boundaries:

* **Target Ecosystem:** Scoped to **Python repositories** (supporting `pytest` and `unittest`), enabling deep AST mapping, `ruff` syntax hooks, and Python traceback compaction.

* **Environment Provisioning:** Supports pre-built Docker environments (for SWE-bench evaluation) as well as local repositories via automatic test-runner discovery (`pyproject.toml` / `pytest.ini`) or an optional `repopilot.yaml` setup manifest.

## 6. Repository Directory Structure

```
repopilot/
├── README.md                    # Architecture overview, setup guide, and ablation benchmark results
├── pyproject.toml               # Project dependencies and CLI entrypoint (`repopilot`)
├── configs/
│   ├── default_harness.yaml     # Default budgets, retry limits, and model settings
│   └── ablation_profiles.yaml   # Configs for Baseline vs. Guardrailed vs. Full Harness runs
├── src/
│   └── repopilot/
│       ├── cli.py               # CLI commands (`solve`, `benchmark`, `inspect-trace`)
│       ├── orchestrator/
│       │   ├── state_machine.py # FSM states, transition gates, and stagnation detector
│       │   └── budget.py        # Token, step, and retry budget enforcement
│       ├── llm/
│       │   └── client.py        # Open-weight LLM client wrapper & structured tool parser
│       ├── context/
│       │   ├── repo_map.py      # Python AST / Tree-Sitter codebase mapper
│       │   └── compaction.py    # Observation masking & pytest traceback extractor
│       ├── sandbox/
│       │   ├── docker_env.py    # Ephemeral container lifecycle & network isolation
│       │   └── governance.py    # Heuristic test discovery, chmod 444 locks, & git diff audit
│       ├── tools/
│       │   ├── router.py        # Tool dispatcher & protected-path guardrail checks
│       │   ├── filesystem.py    # read_file_lines, grep_search, apply_patch
│       │   └── hooks.py         # Deterministic post-edit linter & test runner hooks
│       └── telemetry/
│           ├── tracer.py        # Structured JSON / OpenTelemetry event logger
│           └── reporter.py      # Markdown PR description & HTML/CLI trace summary generator
├── benchmarks/
│   ├── run_ablation.py          # Automated harness comparison script on SWE-bench Lite tasks
│   └── results/                 # Saved traces, patches, and benchmark comparison metrics
└── tests/                       # Unit and integration tests for RepoPilot's harness components

```

## 7. Phased Implementation Roadmap

### Phase 1: Core Sandbox, Governance & Tool Layer

* Build `docker_env.py` to boot isolated containers with `--network=none` and unprivileged user execution.

* Implement `governance.py` (pre-boot test file discovery + `chmod 444` locks + `git diff` sanitization).

* Implement core tools (`read_file_lines`, `grep_search`, `apply_patch`, `run_command`) behind `router.py` with path and command guardrails.

### Phase 2: Context Engineering & Deterministic Hooks

* Build `repo_map.py` using Python `ast` / `tree-sitter` to generate concise structural maps.

* Implement `hooks.py` to automatically trigger syntax/lint checks (`ruff`) and test execution after every source-file modification.

* Build `compaction.py` to strip boilerplate stack traces and mask stale terminal outputs.

### Phase 3: State Machine Orchestration & Self-Correction Loop

* Implement `state_machine.py` enforcing the `EXPLORE -> REPRODUCE -> PATCH -> VERIFY -> COMPLETE` workflow.

* Wire up the mandatory reproduction gate, retry budgets, and stagnation detector.

* Connect `client.py` to open-weight LLMs (local Ollama for dev + OpenRouter/Together API for evaluation).

### Phase 4: Observability & Harness Ablation Benchmark

* Implement `tracer.py` and `reporter.py` to export `patch.diff`, `pr_description.md`, and `trace.json`.

* Run a controlled **25–50 task benchmark** from **SWE-bench Lite** using a single open-weight model across three harness configurations:

  1. **Config A (Baseline):** Raw open model + basic bash/file tools (no repo map, no reproduction gate, no post-edit hooks).

  2. **Config B (+ Context & Governance):** Adds AST Repo Map, observation masking, and read-only test locks.

  3. **Config C (Full RepoPilot Harness):** Adds mandatory reproduction gate, automated post-edit test hooks, and self-correction retry loop.

## 8. Key Deliverables & Success Criteria

1. **Working CLI Application:** `repopilot solve --repo <path> --issue <file>` reliably resolves reproducible Python bugs end-to-end.

2. **Audit Artifacts per Run:** Produces a clean `patch.diff`, a structured `pr_description.md`, and a complete `trace.json` execution log.

3. **Empirical Benchmark Table:** Demonstrates measurable reliability gains (e.g., higher resolve rate, zero test-tampering violations, reduced infinite loops) on the exact same open-weight model across Configs A, B, and C.