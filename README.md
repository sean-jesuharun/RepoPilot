# RepoPilot

Agent harness for autonomous software maintenance: an open-weight LLM plus a deterministic
harness (FSM workflow, sandbox, governance, telemetry) that resolves GitHub issues in Python
repositories.

## Development setup

```bash
python -m venv .venv
.venv/Scripts/activate      # Windows; use `source .venv/bin/activate` elsewhere
pip install -e ".[dev]"
ruff check src/ tests/
pytest tests/ -m "not integration"
```

## Design documents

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
