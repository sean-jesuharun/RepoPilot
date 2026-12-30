# RepoPilot v2.6 verification cleanup

## Scope and acceptance criteria

Freeze the reference at `repopilot-v2.5` (7df5244405cb909abbc5be37fef45755035ed7d0). Keep the existing v2 full-profile feature gates, solver, tools, budgets, sandbox, baseline scope, scoring, and legacy harness. Make simple and contextual the only selectable v2 verification modes. Default to simple. No new inference, grading rules, or benchmark-specific behavior is needed for this refactor.

The simple path must keep v2.5 acceptance behavior and avoid importing the contextual implementation during a solve. The contextual path must keep v2.4 assisted decisions, including restrictions on model authority. The solver must receive one decision through a common interface. Archived runs remain readable. Do not modify, regenerate in place or commit raw experiment files.

## 1. Establish a reference

- Check the branch and tag. Inventory every existing experiment by relative path and SHA-256 before edits. Keep validation outputs under a separate ignored directory.
- Capture the old comparison behavior from the tag, including incomplete runner data, changed failure reasons, changed frames, required tests, improved baselines, stage drift, skipped IDs and identical failures. Compare the new policies against their own predecessors.
- Keep protected-file, clean checkout, integrity, cleanup, timeout, budget, resume, duplicate and diagnostic checks in the test matrix.

## 2. Replace the configuration switches

Use one validated `verification` section. Values are `mode: simple` and `mode: contextual`. Provide bounded reviewer budgets only for contextual use. Explicit contextual requests require v2 full. Reject incompatible or retired switches before Docker or model work. Preserve default v1 behavior. Update shipped v2 examples and document migration.

| Previous configuration | Destination |
|---|---|
| v2 with review off, default or explicitly simple | simple |
| v2 with assist | contextual |
| Strict only, proof only, live shadow | No live equivalent. Use the v2.5 tag for exact reproduction |
| Previously saved reviewer records | Read-only decision replay without model calls |

## 3. Establish module boundaries

- Move execution plans, runner parsing, multi-stage reconciliation, examples, candidate freezing and the shared test comparison into `verification/common`. Keep one parser and one path for comparing runner identity, scope, command, coverage and skips.
- Keep simple acceptance and duplicate policy in `verification/simple.py`. Compare test IDs and reasons, honour explicit requirements, allow matching existing failures with warnings and reject incomplete results. No automatic issue extraction.
- Put issue obligations, failure location analysis, additional comparisons, baseline exceptions, evidence, proofs and reviewer orchestration under `verification/contextual`. Preserve that policy's checks for tracebacks and explicit exemptions. Internal evidence checks must not be exposed as a third strategy. No separately selectable proof or shadow controllers.
- Let `verification/engine.py` own the clean verification lifecycle, recovery, failure handling and decision delivery. Delegate policy-specific assessment and follow-up to the selected strategy. Keep one execution path for clean patch application, example replay, syntax, lint, tests, before/after integrity audits and cleanup. Run provider review only after replica release.
- The agent loop owns FSM transitions and budgets. It supplies the execution context to the engine and consumes completion, retry, repair or stop instructions. It must not inspect mode strings, call contextual proofs or switch between acceptance algorithms. Use the selected comparison for post-edit checks and recovery too.

## 4. Reporting and compatibility

Record v2.6 and the selected mode in new manifests. Keep the distinction between the harness version and historical evidence formats. Preserve old reports, token accounting and replay for v2.3–v2.5. Retire live shadow dispatch. Keep archived shadow records inspectable without dispatching provider requests. Never infer local approval from an official grade. Keep a missing, incomplete or stale evidence record from becoming an approval.

## 5. Validate and release

1. Run configuration, constructor and import-isolation tests. Cover both positive selections, default behavior and retired settings.
2. Test comparison equivalence on controlled outcomes and previous experiments. Test the simple path against missing, failing and known cases and the contextual path against unsafe or ambiguous evidence, failed confirmation, repair and replay.
3. Run integration tests against real Docker checkouts using scripted solver responses, including historical real repositories. No new subscription spend. Verify artifacts, warnings, terminal states, release of resources and zero reviewer calls for simple.
4. Run the complete unit, integration and optional historical replay suite with coverage. Check formatting, lint and whitespace. Inspect source for obsolete selectors and stale imports.
5. Recompute prior experiment hashes, verify the original tag and write the validation report. Keep changes uncommitted for review. If behavior changes unexpectedly, fix the new implementation and rerun relevant checks. Use the frozen tag in a separate checkout for rollback or exact historical execution.
