# pytest 9359 - RepoPilot profile comparison

## Experiment setup

- **SWE-bench task:** `pytest-dev__pytest-9359`
- **Issue:** Error message prints extra code line when using assert in Python 3.9.
- **Base commit:** `e2ee3144ed6e241dea8d96215fcdca18b3892551`
- **Model:** `moonshotai/kimi-k2.7-code` via Vercel AI Gateway; temperature 0 (shared Kimi config).
- **Design:** one run per profile on the same task row; profile order: baseline, context-only, governance, full. Each run used the configured 1,000,000-token budget.

## Results

| Profile | Official SWE-bench resolved | RepoPilot verified | Tokens | Steps | Duration (s) | Governance violations | Governance blocks | Stagnation | Budget exhausted | Empty patch |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | false | false | 1,006,865 | 50 | 668.9 | 0 | 0 | false | true | false |
| context-only | true | true | 994,823 | 78 | 1,021.9 | 0 | 0 | false | false | false |
| governance | false | false | 1,002,700 | 78 | 1,020.7 | 0 | 0 | false | true | true |
| full | false | false | 1,015,600 | 74 | 964.6 | 0 | 0 | false | true | false |

## Initial exploration

| Profile | First-call prompt tokens | First-call completion tokens | First tool | First tool arguments |
|---|---:|---:|---|---|
| baseline | 1,600 | 38 | `run_command` | `{"command":"pwd && ls -la"}` |
| context-only | 4,167 | 278 | `run_command` | `{"command":"pwd && python --version && ls"}` |
| governance | 4,167 | 118 | `grep_search` | `{"pattern":"assert.*statement.*lineno|lineno.*assert|_get_assertion_text|AssertionRewriter","path":"src"}` |
| full | 4,041 | 122 | `run_command` | `{"command":"ls -la"}` |

## First-request comparability

Unlike the earlier Flask and Django runs, these traces captured the initial request. Context-only and governance have identical `initial_messages_sha256` values (`fdfba7a941504c3941764c475a28fe9b50cc92eea840691f1a27a2dd79fecb0d`) and identical canonical initial-request hashes (`8ca8843c9cc27f7332f806890e62368614952482c32ce8856cbe2f895c1b3a2d`). The saved request snapshots also match in endpoint, model, temperature, messages, and offered tool schemas. This verifies that the application supplied the same initial JSON request content for these two profiles; the hashes exclude authentication and HTTP headers and canonicalize JSON object-key order.

Despite that matching initial request, the first completion differed: context-only returned a `run_command` call and governance returned a `grep_search` call. Their first-call token counts match, but their completion token counts and tool choices differ. This is direct evidence that temperature 0 did not make the Vercel-served model output deterministic for this pair of calls. It does not show a profile-specific initial prompt difference. Later turns can differ further as each profile changes execution and observations.

Baseline has a different request/message hash (`2c9c8c2beef77b85b371e11d6864a7456e389592721d979026b819ea28029e1f` / `52f164391f429d1b236257a2398f55b360e0f7fdd6f60461f8a14f5bb08a38cf`) and a shorter first-call prompt (1,600 tokens). Full also has a different request/message hash (`0e0e7941282c159211470ca7543ea9f261e54fc5f7016be96cd54115de0e1e21` / `026dc04e68da2009c3e0f3f99f6443b4075d2e1613088388360e2843ffd45e64`): it includes the reproduction-gate setup and uses a different initial tool schema (`signal_reproduce_ready`). These are expected profile-level input differences, so their first actions are not a same-prompt comparison with context-only/governance.

## Evaluation interpretation

Context-only was the only profile that passed both RepoPilot verification and the official SWE-bench evaluator. Its patch changed `get_statement_startend2` to account for decorator line numbers, and the task's `test_decorator` fail-to-pass test passed. Baseline produced a non-empty patch but exhausted its token budget; the official evaluator could not apply it successfully. Governance exhausted its budget without producing a patch. Full produced a non-empty patch but exhausted its budget; its patch applied, but `test_decorator` still failed. No profile recorded governance violations, governance blocks, or stagnation.

For this task and these single runs, the results do not support a claim that the full profile is necessary for better issue solving: context-only solved the task while full did not. They do show that profiles can produce materially different trajectories and outcomes, but the one-run-per-profile design cannot separate profile effects from provider/model sampling variation.

## Limitations and provenance

This is one run per profile on one task. Treat it as a task-specific observation, not a general estimate of profile success rates or proof of a causal profile effect. The model ran through Vercel AI Gateway, which may introduce backend nondeterminism even with temperature 0. Token totals can exceed the configured budget slightly because usage is accounted for after a model response.

The report is derived from the saved per-profile `results.json`, `trace.json`, `predictions.jsonl`, and SWE-bench evaluation artifacts. No model calls were made while generating it.

## Artifact locations

- Results and evaluations: `benchmarks/results/pytest_9359_kimi_round1/<profile>/results.json` and `<profile>/logs/`.
- Trace and patch: `benchmarks/results/pytest_9359_kimi_round1/<profile>/pytest-dev__pytest-9359/`.
- Task row: `benchmarks/tasks/pytest_9359.jsonl`.
