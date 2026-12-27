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

## Verification in v2.6

Start from [configs/v2.yaml](configs/v2.yaml) or [configs/codex.yaml](configs/codex.yaml)
and use `--profile full`. Select the mode before starting a run.

```yaml
harness_revision: v2
verification:
  mode: simple
```

- **simple** is the v2 default. It checks the patch in a clean environment and
  compares the selected tests against the baseline. Identical pre-existing failures
  can pass with warnings unless a required test fails. No reviewer is called.
- **contextual** adds issue-specific evidence checks and can call a reviewer.
  Change only `mode` to `contextual` and explicitly pass `--profile full`.
  Optional reviewer limits under `verification` are `timeout_seconds` (60),
  `max_tokens` (20000) and `output_tokens` (1024). These defaults are also the maxima.

Both modes retain patch integrity checks. A local pass applies to the checks
that ran. SWE-bench grades the patch separately.

For old configs, replace `verification_policy: simple` with the section above.
For assisted review, remove `review` and `verification_policy`, select
`contextual` and move any reviewer limits under `verification`. Top-level
`verification_mode` is also rejected. Use a separate checkout of
`repopilot-v2.5` for historical strict, proof or shadow runs. Leave archived
configs and traces unchanged. To check saved contextual decisions offline, run
`python -m repopilot.verification.contextual.replay <trace.json>`.

## Design documents

- [v2.6 cleanup plan](V2_6_ARCHITECTURAL_CLEANUP_PLAN.md) and [validation](V2_6_ARCHITECTURAL_CLEANUP_VALIDATION.md)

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
