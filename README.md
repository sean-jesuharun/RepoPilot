# RepoPilot

RepoPilot combines an LLM with a state machine, sandbox, governance checks and telemetry
to work on GitHub issues in Python repositories. It supports HTTP model providers and
opt-in ChatGPT subscription inference through the [Codex CLI adapter](CODEX_CLI.md).

## Development setup

```bash
python -m venv .venv
.venv/Scripts/activate      # Windows; use `source .venv/bin/activate` elsewhere
pip install -e ".[dev]"
ruff check src/ tests/
pytest tests/ -m "not integration"
```

## Run with Codex

Use a trusted installation of Codex signed in with ChatGPT. This sends the issue, selected
repository content, tool definitions and model-visible tool results to OpenAI. Use only
repositories approved for that destination. The target checkout stays offline in Docker.

```bash
codex login status
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/codex.yaml --profile full --limit 1 --dry-run
```

Remove `--dry-run` for live inference. See [setup, budgets and trace verification](CODEX_CLI.md)
before starting a campaign.

## Design documents

- [Full profile v2.2 verification and audit fixes](FULL_PROFILE_V2_2_VALIDATION.md)
- `IMPLEMENTATION_PLAN.md`: module-by-module build plan.
- `VERIFICATION_FINDINGS.md`: verified corrections to the plan (these take precedence).
- `repopilot_project_specification.md`: original specification.


## Comparing initial model requests

New `trace.json` files include `initial_llm_request`, which stores the endpoint and the
first JSON request body (messages, tool schemas, model settings). They also include
`initial_messages_sha256` for comparing prompt messages and
`initial_llm_request_sha256` for comparing the complete request. Authorization headers
are excluded. Use `repopilot inspect-trace <trace.json>` to see the hashes, or
`repopilot inspect-trace <trace.json> --format json` to inspect the saved request.
Existing traces are not backfilled; rerun a task to capture this data.
