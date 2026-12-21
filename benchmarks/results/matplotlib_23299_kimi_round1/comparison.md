# Matplotlib 23299 - RepoPilot profile comparison

## Experiment setup

- **SWE-bench task:** `matplotlib__matplotlib-23299`
- **Issue:** `get_backend()` can clear figures created inside `rc_context`.
- **Base commit:** `3eadeacc06c9f2ddcdac6ae39819faa9fbee9e39`
- **Model:** `moonshotai/kimi-k2.7-code` via Vercel AI Gateway; temperature 0 (shared Kimi config).
- **Design:** one run per requested profile on the same task row; run order: full, governance, baseline. Context-only was intentionally omitted. Each run used the configured 80-step and 1,000,000-token limits. The baseline run stopped early when the provider returned HTTP 402 for insufficient gateway credit.

## Results

| Profile | Official SWE-bench resolved | RepoPilot verified | Tokens | Steps | Duration (s) | Governance violations | Governance blocks | Stagnation | Budget exhausted | Empty patch |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| full | false | false | 986,969 | 80 | 1045.1 | 5 | 0 | false | true | true |
| governance | false | false | 996,658 | 80 | 1046.6 | 5 | 0 | false | true | true |
| baseline | false | false | 678,410 | 40 | 572.3 | 5 | 0 | false | false | true |

## Initial exploration

| Profile | First-call prompt tokens | First-call completion tokens | First tool | First tool arguments |
|---|---:|---:|---|---|
| full | 4,004 | 149 | `grep_search` | `{"pattern":"def get_backend","path":"lib/matplotlib"}` |
| governance | 4,130 | 148 | `find_symbol` | `{"symbol":"get_backend"}` |
| baseline | 1,237 | 114 | `run_command` | `{"command":"ls -la"}` |

## First-request comparability

The saved initial request payloads are different across all three profiles. This is not a controlled same-prompt comparison: the initial message text and tool schemas differ by profile before the model makes its first choice. All three use the same model, endpoint, and temperature 0, but temperature cannot make outputs comparable when the model inputs differ.

- **Full:** request `4c95c132248a0e4e839882718e9f8185462fadf3236734d6128a3a892c3cfc2e`; messages `794b1e877cafe62b76968035e96391d33160c136cee18ac4e34d00617f8b7535`. Its first system prompt gives the reproduction-gated EXPLORE instructions and offers `signal_reproduce_ready` among five tools.
- **Governance:** request `984cb7bb1061da886278f577f8ac36cbb6eff9d319f62e09c8252117b991e81a`; messages `fc38df7fa27af5e5ab9d6dc815824f23b627de4385807c7d7741d4aff774795e`. It instead offers a direct EXPLORE-to-PATCH transition through `signal_ready_to_patch`, plus edit tools; its initial tool list has seven entries.
- **Baseline:** request `b6c522d8e63aaad9593a99f2e02f2088847de2ac4a0320eb5c5d5ce511757fb6`; messages `6fb9bdcd96d2c018c6a5769e9cc6eb6e37a313e4bea81bd3de0c5b83c4cfda98`. Its system prompt is much shorter (2,877 characters, versus 10,896 for full and governance) and does not include the repository map.

The trace stores the application-generated endpoint and JSON payload, and hashes that canonical request representation; it does not capture authentication headers or prove the exact bytes sent over HTTP. Here, however, the recorded JSON payloads themselves are unequal, so the profiles were already given materially different first-call inputs. Full and governance both received 10,896-character system messages, but their instructions and tool schemas differ. Their different first tools therefore cannot be used as evidence that temperature 0 produced different answers to an identical prompt.

## Evaluation interpretation

None of the three runs solved the issue. All produced an empty final patch, RepoPilot marked the runs unverified, and the official SWE-bench harness reported one empty patch and zero resolved tasks. The harness log says “No instances to run” because there was no patch to apply and test; these results do not establish that a submitted fix failed its tests.

Full reached the reproduction-gated PATCH state after two reproduction scripts exited successfully without demonstrating the bug, then a third reproduction failed as expected and confirmed it. It spent the rest of its 80 steps investigating backend internals and producing temporary diagnostic scripts; its only file edits were to `.repopilot_tmp/reproduce.py`, not the Matplotlib implementation. It exhausted its step budget with an empty patch.

Governance spent most of its 80 steps exploring, trimmed context twice, and only transitioned to PATCH near the end. It made no source-file edit before exhausting its step budget. Its patch was empty.

Baseline stayed in EXPLORE for 40 steps and then stopped when Vercel returned HTTP 402: the AI Gateway required a positive credit balance. It did not reach a step or token budget limit and had no patch. This is a provider-credit interruption, not evidence that baseline had finished exploring or failed a code change.

The automatic baseline test check exited with code 1 and reported no collected failing tests for all three runs. The profile outcomes are primarily limited by agent budget (full and governance) and provider credits (baseline), rather than an official test verdict on a patch. Governance audits also listed five generated `build/freetype`/`build/qhull` Makefiles as tampered; governance blocks remained zero, and those files are not a submitted fix (the final patches are empty).

For this task, no profile completed an issue fix. Full demonstrated the bug, but did not translate the diagnosis into an implementation patch within budget. Governance reached the patch state too late to implement one. Baseline stopped earlier due provider credit exhaustion. These results do not support a claim that the full profile is necessary or better; one run per profile, different initial prompts, and the baseline provider interruption prevent that conclusion.

## Limitations and provenance

This is one run per included profile on one task; context-only was not run at the user's direction. Treat this as a task-specific trace analysis, not a general profile success-rate estimate or a causal ablation result. The model ran through Vercel AI Gateway at temperature 0, but all three initial request payloads differ and baseline encountered an insufficient-credit error.

The report is derived from the saved per-profile `results.json`, `trace.json`, `predictions.jsonl`, and SWE-bench evaluation artifacts. No model calls were made while generating it. No RepoPilot source implementation was changed; the separate verification setup note remains in [VERIFICATION_SETUP_GAP.md](../../../VERIFICATION_SETUP_GAP.md).

## Artifact locations

- Results and evaluations: `benchmarks/results/matplotlib_23299_kimi_round1/<profile>/results.json` and `<profile>/logs/`.
- Trace and patch: `benchmarks/results/matplotlib_23299_kimi_round1/<profile>/matplotlib__matplotlib-23299/`.
- Task row: `benchmarks/tasks/matplotlib_23299.jsonl`.
