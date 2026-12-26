# Simple verification for RepoPilot v2.5

## Release goal

Give the full v2 solver a fast, reproducible answer to three questions. Did the frozen example start working? Did the selected tests get worse? Is the exported change the one we checked? Local completion means the patch passed these checks. SWE-bench independently measures issue resolution. A locally complete patch can still miss an unspecified API or a case outside the example.

## 1. Preserve the reference

- Work on `codex/repopilot-v2`. Preserve historical outputs, task fixtures and configs. Record their SHA-256 digests before edits. Use a new result directory and evaluation ID.
- Keep v1 unchanged. Default full v2 runs with review off to the simple policy. Allow explicit strict mode for reproducing v2.2 and keep explicit proof, shadow and assisted configurations on their original path. Disallow contradictory settings. Record v2.5 in the run manifest. Keep older trace readers and replay tests.
- Leave prompts, tool schemas, protected paths, environment discovery, budgets, patch selection and official grading independent of this change.

## 2. Compare only observable test results

Use the existing runner parsers and INIT baseline. In `orchestrator/verification.py` share runner, stage and scope checks between policies. Require a complete, comparable run of the same test selection, including all previously executed IDs. Never infer success from matching counts alone. Detect collection errors, missing identities, unexpected skips, deselection changes, empty results, unsupported output, interruption and drift. Preserve existing bounded environment recovery. For multi-command runs check individual stages, including short circuits.

| Observation | Decision |
|---|---|
| Previously passing tests still pass, all failures cleared | Pass |
| Remaining failures are a subset of baseline failures with identical test IDs and reasons | Pass with a visible warning listing those tests |
| New failure, including a changed reason for the same test | Return to PATCH within existing limits |
| Missing required test or inadequate comparison data | Inconclusive |
| Explicitly required test fails, including an existing failure | Return to PATCH |

Keep operator-supplied `required_tests` and `case_tests` values. Never infer additional requirements from text, paths in a transcript, source snippets or diagnostic messages. Exclude traceback file and function changes from the simple decision. No manual baseline waiver is necessary. Report matching failures without claiming they are unrelated.

## 3. Keep the execution path small

1. Use the confirmed base reproduction from REPRODUCE. Apply the frozen candidate in a fresh replica of the pinned runtime. Audit identity and bytes before execution.
2. Run the same example, retaining the existing checkout and success marker checks. A failed example needs correction. A timeout or unavailable interpreter needs recovery or an inconclusive stop.
3. Check syntax on changed Python files and run lint only when required. A genuine code defect goes to PATCH. Missing mandatory tooling cannot yield success.
4. Run the locked suite and compare it to INIT. Bypass the issue evidence scanner and review controller entirely in simple mode. Never call an LLM inside VERIFY.
5. Recheck the patch and release the replica. Any integrity breach blocks export. Cleanup or infrastructure failures cannot produce a verified result.
6. Reuse COMPLETE with verdict `passed` or `known` (warnings). Retry fixable failures within existing limits. Preserve an unverified candidate when safe if there is insufficient evidence or the budget ends. Avoid repeated checks of an unchanged failed submission. Do not invent an exception for old tests that contradict the requested change.

## 4. Make the result understandable

Record the policy, candidate, example, test scope, new and unchanged failures, syntax and lint outcomes and reason for stopping. Show known failures prominently in the PR description. Keep internal verification and external resolution separate in the benchmark. Preserve trace redaction and size limits. Report unknown results explicitly.

## 5. Release checks

- Exercise clean, improved, unchanged, different failures at equal counts, changed reasons, traceback movement, lost tests, collection errors, explicit tests, stage changes, syntax, missing tools, cleanup, integrity and retry behavior. Demonstrate that issue text alone cannot impose a test. Preserve strict-mode tests.
- Run lint, formatting, the full test suite including Docker and archived replays. Run real public issues from the affected cohort with the previous model, per-task caps, images and commands, including the two earlier local environment adjustments. Use independent official grading. Keep these results separate from test doubles and historical replay.
- Confirm no reviewer requests or independent evidence scans on the simple path. Reconcile patch bytes, warning reports, local decisions and official outcomes. Inspect discrepancies including a potentially missed Flask interface. Check the pre-run inventory again.
- Block release for tampering, hidden regression, unreported baseline failures, silent test loss, or a failing regression suite. Document limitations even if the official score improves. To roll back, select `verification_policy: strict` with review off on full v2. Never overwrite the historical experiments.
