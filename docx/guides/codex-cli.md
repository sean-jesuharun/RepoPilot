# ChatGPT subscription inference for RepoPilot

Use [`configs/v2/codex-cli.yaml`](../../configs/v2/codex-cli.yaml) to opt in. The provider is `codex_cli`. Existing HTTP providers remain available. The bundled configuration selects the full v2 workflow. The provider does not relax the harness's profile restrictions.

## Setup

1. Install RepoPilot and Docker as usual. Use an already provisioned task image or your normal local project sandbox.
2. Install a trusted [Codex CLI](https://developers.openai.com/codex/cli/) on the host. RepoPilot looks for `codex` on Unix and `codex.exe` on Windows in absolute PATH entries. A Windows batch shim alone is insufficient. The tested version was `codex-cli 0.179.0`.
3. Run `codex login` and choose ChatGPT. Check `codex login status` for `Logged in using ChatGPT`. [OpenAI's authentication guide](https://developers.openai.com/codex/auth/) explains how plan allowances and API keys differ. Access and model availability depend on the signed-in workspace. The adapter never reads a token file or requires a RepoPilot API key.
4. Review the input repository and the scope of the run. The host-side CLI sends the original model-visible context to OpenAI, including code, paths and tool output. The target sandbox remains offline. Redaction is a safeguard and cannot identify all confidential information. Only use approved repositories, trusted task configurations and a trusted host installation. Protect trace files like source code.

## Running a task

Each command is a single line suitable for PowerShell or Bash.

```bash
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --profile full --config configs/v2/codex-cli.yaml --limit 1 --dry-run
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --profile full --config configs/v2/codex-cli.yaml --limit 1 --output-dir benchmarks/results/runs/codex-full
python -m repopilot solve --repo /path/to/repo --issue "Describe the issue here" --config configs/v2/codex-cli.yaml --profile full
```

The first command checks the task and its test environment without contacting Codex. The other commands use the account's allowance. The benchmark writes a new attempt directory under `<output-dir>/v2/<id>/full`. Local completion is distinct from an official SWE-bench grade. Keep test-only grading material out of model prompts.

Both commands support `--provider codex_cli` and `--model`. Select a GPT model available to your account. Prefer the bundled config for a first run because other configurations may leave too little room for Codex's own context. Do not set `model.api_key`. The adapter does not fall back to an HTTP provider. Leave `--max-workers` at one for a limited allowance. Parallel work already running may consume quota after another task stops.

## How the adapter works

RepoPilot constructs its normal ordered messages, role and tool-call history, tool results, JSON function schemas and tool choice. Its existing context limits, v2 state notes, compaction and redaction apply first. The adapter never reconstructs a task from a benchmark name, adds hints, or replaces tool results with status labels.

For each decision [the adapter](../../src/repopilot/llm/codex.py) serializes that request as UTF-8 JSON after a fixed transport instruction. It invokes [`codex exec`](https://developers.openai.com/codex/noninteractive/) over stdin in a fresh temporary directory. No shell command is constructed from model text. The CLI receives a small environment allowlist, forced ChatGPT login and OpenAI provider settings. The invocation is ephemeral and read-only with user configuration ignored, shell tools, subagents, web search, hooks, apps and plugins disabled. The adapter rejects unexpected native action events. The CLI still adds its own instructions and model context. The transport does not offer native Chat Completions roles or byte-identical cloud requests across providers.

The response schema asks for content and an ordered array of calls. Arguments are JSON-encoded strings to preserve optional fields in the original schemas. RepoPilot validates the whole batch, assigns call IDs and routes actions through its existing state machine and governance checks. Invalid batches execute no actions. Text is never reinterpreted as a tool call. Only RepoPilot runs project tools.

## Resource limits and failure behavior

| Setting | Bundled value | Behavior |
|---|---:|---|
| `model.codex_effort` | `low` | Select a reasoning effort supported by the requested GPT model |
| `model.codex_timeout_seconds` | 180 | Per-decision timeout including CLI authentication checks |
| `budget.max_steps` | 16 | Maximum model decisions, including batches |
| `budget.max_elapsed_seconds` | 1800 | Whole-run limit |
| `budget.max_total_tokens` | 250,000 | Admission and actual usage accounting |
| `budget.max_step_tokens` | 40,000 | Input and output admission with 10,000 tokens reserved for CLI overhead |
| `model.max_completion_tokens` | 8,192 | Requested maximum. Over-limit responses are discarded before tool execution |

CLI sampling uses Codex defaults. RepoPilot records a null effective temperature. The CLI cannot guarantee a provider-side token ceiling. Usage is charged after a turn, so a single call can exceed a projection. The adapter uses reported input and output counts. Cached input is already included. These counts include Codex overhead and are unsuitable for a direct token-efficiency comparison to the previous Kimi runs.

There is no application-level automatic retry after a Codex failure. Check CLI installation, ChatGPT login, model access and allowance before starting a new attempt. Missing usage, malformed events, timeouts, disallowed actions and exhausted quota interrupt inference. The v2 runner pauses pending tasks and saves a report. CLI diagnostics are deliberately summarized to avoid persisting raw stderr. An interruption may leave an ungraded local checkpoint. It is not a verified solution.

## Evidence and verification

- The trace's `initial_llm_request` and existing request hashes describe the prepared RepoPilot payload. A `codex_inference` event adds SHA-256 digests for the actual stdin, output schema and final response, the CLI version, login mode, effort and usage. It excludes CLI credentials and reasoning. The first input digest can be recomputed for an unredacted trace using the **same adapter revision**. This measures the CLI boundary, not OpenAI's internal wire representation.
- See [adapter tests](../../tests/llm/test_codex.py) and [offline Docker regression](../../tests/integration/test_codex_cli.py). These commands make no live model calls.

```bash
python -m pytest -q tests/llm/test_codex.py
python -m pytest -q tests/integration/test_codex_cli.py -rs
```

The Docker regression uses a real checkout, harness, trace, hooks and clean verification with scripted CLI events. It checks that a subsequent request contains the prior call ID and actual tool output. A skipped Docker test does not verify those behaviors.
