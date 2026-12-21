# xarray 4094 - RepoPilot profile comparison

## Experiment setup

- **SWE-bench task:** `pydata__xarray-4094`
- **Issue:** `to_unstacked_dataset` broken for single-dim variables.
- **Base commit:** `a64cf2d5476e7bbda099b34c40b7be1880dbd39a`
- **Model:** `moonshotai/kimi-k2.7-code` via Vercel AI Gateway; temperature 0 (shared Kimi config).
- **Design:** one run per requested profile on the same task row; run order: full, governance, baseline. Context-only was intentionally omitted. Each run used the configured 1,000,000-token budget.

## Results

| Profile | Official SWE-bench resolved | RepoPilot verified | Tokens | Steps | Duration (s) | Governance violations | Governance blocks | Stagnation | Budget exhausted | Empty patch |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| full | true | false | 681,071 | 62 | 815.7 | 1 | 0 | true | false | false |
| governance | true | false | 384,244 | 38 | 509.0 | 1 | 0 | false | false | false |
| baseline | true | false | 255,780 | 28 | 359.6 | 1 | 0 | false | false | false |

## Initial exploration

| Profile | First-call prompt tokens | First-call completion tokens | First tool | First tool arguments |
|---|---:|---:|---|---|
| full | 3,806 | 97 | `grep_search` | `{"pattern":"to_unstacked_dataset","path":"."}` |
| governance | 3,932 | 163 | `grep_search` | `{"pattern":"def to_unstacked_dataset","path":".","include_glob":"*.py"}` |
| baseline | 1,323 | 95 | `run_command` | `{"command":"ls -la"}` |

## First-request comparability

The captured initial request and message hashes differ across these runs, so their first actions are not a same-prompt comparison. Full starts with the reproduction-gate tool and prompt. Governance includes the repository map and governance setup. Baseline has a shorter initial prompt without the repository map. The saved request hashes are full `initial_llm_request_sha256` values; they cover the canonical endpoint and JSON payload, excluding authentication and HTTP headers.

- **Full:** request `bb5d51b0acdb05498029adef6b29ee32030d1379bfca288761610b676bbfe1a8`; messages `288f6563668ca3374f5d34aefd092cdef17d8129a426a9257d530e300c572c5b`.
- **Governance:** request `26e85d4875e472592b9da8b0f9975f707d246d20cd9d52b71470473e99188d2c`; messages `21d32a95e3f10917c1209e24b840290ace22ed7f8f463cb4debd79c4e379fc84`.
- **Baseline:** request `adcdc9bf72e31b1fcf9ea2e3235e6df2d085e3f319310fae247dd671a83ea737`; messages `4c6ce8bf95340788a6229141105445b5e7b8af33834cf2a885d2c56dec9c6965`.

## Evaluation interpretation

All three generated patches applied successfully and all three official SWE-bench reports mark the task resolved; the fail-to-pass test `xarray/tests/test_dataset.py::TestDataset::test_to_stacked_array_to_unstacked_dataset` passed for each. The patches all remove the leftover stacked-dimension coordinate after selecting and squeezing each variable, with slightly different guards.

RepoPilot's own verification failed for every profile. The traces show the configured `python -m pytest` baseline check exits with code 1 and no failing-test list. Full's post-edit hooks make the environment issue explicit: they ran `/opt/miniconda3/bin/python`, which could not import xarray and had no pytest installed. The agent then used the task environment's `/opt/miniconda3/envs/testbed/bin/python`; its reproduction and targeted tests passed, but the earlier failed hook remained recorded and verification did not pass. Governance and baseline likewise manually used the `testbed` interpreter for test commands, while their final verification reports test exit code 1. This points to an environment/interpreter mismatch in RepoPilot's internal verification path, rather than a patch failure under the official evaluator.

Full ended after two identical verification failures triggered stagnation. Governance and baseline ended with `verification_failed`. All three governance audits recorded the same file under the task image's `.eggs/vcs_versioning-2.2.4-py3.10.egg/vcs_versioning/test_api.py`; that file is absent from all three submitted patches. Treat this repeated audit entry as an environment finding, not evidence that the issue fix modified that file. No governance blocks were reported.

For this task, the official evaluator says all three profiles solved the issue, while RepoPilot's internal verifier incorrectly failed to confirm them in the provided image setup. This single run per profile does not establish a general profile effect. It does expose a likely task-environment integration problem worth addressing before using RepoPilot verification status as an outcome metric across these SWE-bench images.

## Limitations and provenance

This is one run per included profile on one task; context-only was not run at the user's direction. Treat the results as a task-specific comparison, not a general estimate of profile success rates or a causal ablation result. The model ran through Vercel AI Gateway at temperature 0, and separate calls can still produce different trajectories.

The report is derived from the saved per-profile `results.json`, `trace.json`, `predictions.jsonl`, and SWE-bench evaluation artifacts. No model calls were made while generating it.

## Artifact locations

- Results and evaluations: `benchmarks/results/xarray_4094_kimi_round1/<profile>/results.json` and `<profile>/logs/`.
- Trace and patch: `benchmarks/results/xarray_4094_kimi_round1/<profile>/pydata__xarray-4094/`.
- Task row: `benchmarks/tasks/xarray_4094.jsonl`.
