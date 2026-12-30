# Flask 4045 - RepoPilot profile comparison

## Experiment setup

- **SWE-bench task:** `pallets__flask-4045`
- **Issue:** Raise error when blueprint name contains a dot.
- **Base commit:** `d8c37f43724cd9fb0870f77877b7c4c7e38a19e0`
- **Model:** `moonshotai/kimi-k2.7-code` via Vercel AI Gateway; temperature 0 (shared Kimi config).
- **Design:** one run per profile on the same task row; profile order: baseline, context-only, governance, full.

## Results

| Profile | Official SWE-bench resolved | RepoPilot verified | Tokens | Steps | Duration (s) | Governance violations | Governance blocks | Stagnation | Budget exhausted | Empty patch |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | false | false | 1,008,524 | 63 | 839.6 | 0 | 0 | false | true | true |
| context_only | false | true | 868,250 | 79 | 1055.8 | 0 | 0 | false | false | false |
| governance | false | true | 363,535 | 33 | 444.1 | 0 | 1 | false | false | false |
| full | false | true | 523,307 | 56 | 753.3 | 0 | 1 | false | false | false |

## Initial exploration

| Profile | First-call prompt tokens | First-call completion tokens | First tool | First tool arguments |
|---|---:|---:|---|---|
| baseline | 809 | 87 | `run_command` | `{"command":"ls -la"}` |
| context_only | 3,313 | 157 | `find_symbol` | `{"symbol":"Blueprint","path":"src"}` |
| governance | 3,313 | 92 | `grep_search` | `{"pattern":"Blueprint","path":"src/flask","include_glob":"*.py"}` |
| full | 3,187 | 108 | `find_symbol` | `{"symbol":"Blueprint","path":"src"}` |

## First-request comparability

Code inspection shows context-only and governance construct the same application-level first request when task state and repository contents are the same: both enable the repo map and observation masking, both disable the reproduction gate, and governance locks do not change the system prompt or offered tool schemas. Initial history is empty, so masking has no effect on the first call. Governance changes sandbox lock setup and router enforcement.

These saved traces predate initial-request capture, so they record token counts and returned tool calls but not the complete messages or serialized tool schemas sent to Vercel. We therefore cannot byte-compare the actual outbound requests for this historical run. New traces store the initial request and hashes. The first-call actions here can still differ even when the code constructs the same inputs; this is consistent with model/provider/backend variation, not a deliberate profile-specific prompt difference.

## Evaluation interpretation

Baseline ran out of token budget and produced no patch. Context-only, governance, and full produced patches and passed RepoPilot verification, but the official evaluator marked them unresolved. For each patch, `test_dotted_name_not_allowed` passed and `test_route_decorator_custom_endpoint_with_dots` failed; listed PASS_TO_PASS tests passed. The saved project finding (VERIFICATION_FINDINGS.md, F24) explains that the hidden evaluation additionally expects a ValueError for dotted custom endpoint names, while the visible base test expected AssertionError. That endpoint requirement is not clear in the issue statement.

## Limitations and provenance

The full-profile trace is dated 2026-11-30; baseline, context-only, and governance traces are dated 2026-12-04. Treat this as less tightly time-matched because provider/backend behavior may change. The baseline also exhausted its token budget, so it is an incomplete patch attempt.

The report is derived from the saved per-profile `results.json`, `trace.json`, and SWE-bench evaluation artifacts. No model calls were made while generating it.

## Artifact locations

- Results and evaluations: `benchmarks/results/flask_trial3_kimi/<profile>/results.json` and `<profile>/logs/`.
- Trace, patch, and PR description: `benchmarks/results/flask_trial3_kimi/<profile>/pallets__flask-4045/`.
