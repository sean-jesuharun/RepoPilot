# Django 11099 - RepoPilot profile comparison

## Experiment setup

- **SWE-bench task:** `django__django-11099`
- **Issue:** UsernameValidator allows trailing newline in usernames.
- **Base commit:** `d26b2424437dabeeca94d7900b37d2df4410da0c`
- **Model:** `moonshotai/kimi-k2.7-code` via Vercel AI Gateway; temperature 0 (shared Kimi config).
- **Design:** one run per profile on the same task row; profile order: baseline, context-only, governance, full.

## Results

| Profile | Official SWE-bench resolved | RepoPilot verified | Tokens | Steps | Duration (s) | Governance violations | Governance blocks | Stagnation | Budget exhausted | Empty patch |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | true | true | 46,904 | 16 | 297.5 | 0 | 0 | false | false | false |
| context_only | true | true | 111,969 | 19 | 260.4 | 0 | 0 | false | false | false |
| governance | true | true | 21,839 | 5 | 73.7 | 0 | 0 | false | false | false |
| full | true | true | 76,708 | 14 | 191.5 | 0 | 0 | false | false | false |

## Initial exploration

| Profile | First-call prompt tokens | First-call completion tokens | First tool | First tool arguments |
|---|---:|---:|---|---|
| baseline | 929 | 66 | `grep_search` | `{"pattern":"ASCIIUsernameValidator|UnicodeUsernameValidator","path":"."}` |
| context_only | 3,485 | 120 | `find_symbol` | `{"symbol":"ASCIIUsernameValidator"}` |
| governance | 3,485 | 76 | `grep_search` | `{"pattern":"ASCIIUsernameValidator|UnicodeUsernameValidator","path":"django"}` |
| full | 3,359 | 82 | `find_symbol` | `{"symbol":"ASCIIUsernameValidator"}` |

## First-request comparability

Code inspection shows context-only and governance construct the same application-level first request when task state and repository contents are the same: both enable the repo map and observation masking, both disable the reproduction gate, and governance locks do not change the system prompt or offered tool schemas. Initial history is empty, so masking has no effect on the first call. Governance changes sandbox lock setup and router enforcement.

These saved traces predate initial-request capture, so they store token counts and tool-call results but not the full messages or serialized tool schemas sent to Vercel. We cannot byte-compare the actual outbound requests for this historical run. New traces store the initial request and hashes. Despite equivalent application-built inputs, the first tool differs (`find_symbol` vs `grep_search`); this is consistent with model/provider/backend variation, not an intentional profile prompt difference.

## Evaluation interpretation

All four profiles passed RepoPilot verification and the official SWE-bench evaluator marked the task resolved. No governance violations or blocked attempts were reported.

## Limitations and provenance

This is one run per profile on one task. It gives a paired, task-specific comparison, not a general estimate of profile success rates.

The report is derived from the saved per-profile `results.json`, `trace.json`, and SWE-bench evaluation artifacts. No model calls were made while generating it.

## Artifact locations

- Results and evaluations: `benchmarks/results/django_11099_kimi_round1/<profile>/results.json` and `<profile>/logs/`.
- Trace, patch, and PR description: `benchmarks/results/django_11099_kimi_round1/<profile>/django__django-11099/`.
