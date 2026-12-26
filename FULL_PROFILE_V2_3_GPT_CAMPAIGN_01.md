# RepoPilot full v2.3 · Nine live GPT issues

**Recommendation — keep assisted verification opt-in.** RepoPilot completed the entire benchmark workflow for all nine cases. SWE-bench resolved 7 of 9. RepoPilot verified 3 of 9. The same three, four and two cases fell into the same groups as [v2.2](FULL_PROFILE_V2_2_GPT_CAMPAIGN_01.md). The reviewer supplied useful explanations but did not change any final decision. We have evidence for supervised patch generation. We do not yet have evidence to rely on assisted verification as an autonomous release gate.

## Results at a glance

| Measure | v2.2 | v2.3 assist |
|---|---:|---:|
| Official resolutions | 7/9 | 7/9 |
| Locally verified | 3/9 | 3/9 |
| Local approvals that failed grading | 0/3 | 0/3 |
| Official passes withheld locally | 4/7 | 4/7 |
| Agent-requested clean verifications | 14 | 9 |
| Solver calls | 56 | 49 |
| Reviewer calls | 0 | 5 |
| Total calls | 56 | 54 |
| Reported tokens including reviewer | 657,246 | 632,151 |
| Sum of solve durations, excluding official grading | 2,064 s | 1,680 s |

**The observed token saving was concentrated in SymPy.** That single task used 85,831 fewer tokens. The other eight together used 60,736 more. Net consumption fell by 25,095 tokens (3.8%). Changes in the solver trajectory and execution speed prevent attributing those savings to the reviewer. Four of the nine final patches matched the earlier bytes exactly.

## What happened on each issue

Each issue links to its live trace. Local and official columns give the outcome in **both** runs. Calls include the reviewer. The two adjusted environments are identified below.

| Issue | Local | Official | Calls v2.2 → v2.3 | Tokens v2.2 → v2.3 | Official target tests passed | Official preservation tests passed |
|---|---|---|---:|---:|---:|---:|
| [Pylint 5859](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/pylint-dev__pylint-5859/trace.json) | Passed | Resolved | 4 → 4 | 47,034 → 47,405 | 1/1 | 10/10 |
| [SymPy 12481](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/sympy__sympy-12481/trace.json) | Regression | Resolved | 16 → 9 | 200,500 → 114,669 | 1/1 | 7/7 |
| [scikit-learn 13584](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/scikit-learn__scikit-learn-13584/trace.json) | Passed | Resolved | 4 → 4 | 43,490 → 44,852 | 6/6 | 3/3 |
| [Flask 4992](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/pallets__flask-4992/trace.json) | Inconclusive | Failed | 4 → 5 | 44,969 → 55,685 | 0/1 | 18/18 |
| [Flask 4045, adjusted](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/pallets__flask-4045/trace.json) | Regression | Failed | 10 → 10 | 112,748 → 114,745 | 1/2 | 50/50 |
| [Django 11099](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/django__django-11099/trace.json) | Passed | Resolved | 4 → 4 | 42,358 → 42,202 | 3/3 | 19/19 |
| [Pytest 9359](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/pytest-dev__pytest-9359/trace.json) | Inconclusive | Resolved | 4 → 5 | 48,183 → 58,352 | 1/1 | 54/54 |
| [Xarray 4094, adjusted](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/pydata__xarray-4094/trace.json) | Inconclusive | Resolved | 4 → 6 | 47,991 → 72,197 | 1/1 | 862/862 |
| [Matplotlib 23299](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/matplotlib__matplotlib-23299/trace.json) | Inconclusive | Resolved | 6 → 7 | 69,973 → 82,044 | 1/1 | 192/192 |

### Three locally verified fixes

- **Pylint** changed the note-tag pattern to recognize punctuation before whitespace, a colon or the end of the string. The patch was identical to v2.2. All 10 selected tests passed.
- **Scikit-learn** compared parameter representations to avoid treating an array of booleans as a single true-or-false answer. The patch differed from v2.2. All nine selected tests passed.
- **Django** required the username to match through the actual end of the string, so a trailing newline is rejected. The patch matched v2.2. All 22 selected tests passed.

All three passed the reproduction. Neither a reviewer nor an additional proof cycle was needed.

### Four official passes that RepoPilot withheld

- **SymPy** allowed overlapping permutation cycles. One of nine local tests still expected an exception. The reviewer noticed the likely conflict but abstained. The protected function contained multiple exception assertions and the failure evidence lacked the exact line. The solver spent four more calls investigating and resubmitted the unchanged candidate. Duplicate detection stopped a second clean run. The prior run had five clean verifications. The official target passed. This is evidence of reduced repeated work, with the conflict still unresolved locally.
- **Pytest** corrected the reported statement boundary when a decorated definition followed an assertion. All 54 local tests passed. The issue transcript names `test_statement.py::test_right_statement` four times. A separate read-only check of the pinned Git tree found zero files named `test_statement.py` among 622 paths and 16 `conftest.py` files. The [inventory and transcript rules](src/repopilot/orchestrator/review/proofs.py) return unknown for repositories with collection configuration and require a single tightly formatted transcript occurrence. A matching file was absent, but a dynamically collected alias cannot be excluded from the listing alone. The reviewer reply was rejected. The trace contains its digest and `invalid`, so the precise rejection cause is unknown.
- **Xarray** fixed the retained coordinate when restoring a dataset. The patch matched v2.2. All 18 selected tests and the reproduction passed. The reviewer correctly located both the array construction and the unstack operation. The example stored the restored dataset inside a `try` and compared it with the original using a library helper. That is outside the current scalar proof rules. Both suggestions requested `validate_link`. Neither triggered a new proof or repair.
- **Matplotlib** initially tried to remove the backend through a mapping operation that raised `KeyError`. The solver corrected the edit and the reproduction passed. The same two warning checks failed before and after among 206 local tests. The reviewer explained that they concern invalid figure sizes while the patch preserves the backend across a context manager. The operator had granted no exception. Keeping those failures open was appropriate under the current policy. Official grading passed the backend target and all 192 preservation checks.

### Two official failures

- **Flask 4992** passed the reproduction and all 18 local tests. The reviewer recognized the example file-open call as part of an error message and asked to validate that interpretation. The verifier left it unresolved. Separately, the patch exposed `mode="b"` while the [official target](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/logs/run_evaluation/repopilot-v23-gpt-01/v2-repopilot-full__gpt-6.3-astra/pallets__flask-4992/test_output.txt) passed `text=False` and received an unexpected-keyword error. Clearing the local diagnostic alone would risk approving a patch that still misses the expected interface.
- **Flask 4045** produced the same patch as v2.2. The official test for rejecting dots in a blueprint name passed. Two local tests still used dotted names and raised `ValueError`. The [failure classifier](src/repopilot/orchestrator/review/facts.py#L139) treated these as blocking failures and did not request review. Duplicate detection stopped a repeat. The [second official target](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/logs/run_evaluation/repopilot-v23-gpt-01/v2-repopilot-full__gpt-6.3-astra/pallets__flask-4045/test_output.txt) required a dotted custom endpoint to raise `ValueError`. The existing endpoint check still raised `AssertionError`. The issue mentioned endpoint validation as already present. The narrower fix addressed the named defect, while official resolution required both behaviors. The 50/50 figure covers the scorer's preservation list only. Additional failures including dependency deprecation warnings appear in the raw grader log.

## What contextual review contributed

| Issue | Reviewer outcome | Charged tokens | Seconds | Actual policy effect |
|---|---|---:|---:|---|
| SymPy | Valid abstention | 10,854 | 8.0 | Ordinary regression path, later duplicate stop |
| Flask 4992 | Valid diagnostic interpretation | 10,573 | 8.7 | Original blocker retained |
| Pytest | Rejected response | 11,054 | 8.0 | Original blocker retained |
| Xarray | Two valid proposed links | 10,858 | 9.3 | Both blockers retained |
| Matplotlib | Two plausible unrelated failures | 11,226 | 11.1 | Operator exception still required |

The five reviews used 54,565 tokens (8.6% of the total) and 45.1 seconds. Four replies passed validation, including one abstention. No response changed a decision, triggered example replacement or authorized completion. The solver used 577,586 tokens. All nine frozen examples passed their final candidate replay. No budget was exhausted, no attempt was interrupted, and no protected file was changed. One stale SymPy search was blocked.

## Production priorities

1. **Connect review advice to a check that can settle the question.** The [controller](src/repopilot/orchestrator/review/controller.py#L120) runs local proof checks before inference. The [response protocol](src/repopilot/orchestrator/review/packet.py#L29) permits `validate_link`. The [decision policy](src/repopilot/orchestrator/review/policy.py#L34) has no post-response path that tests that link or requests stronger evidence if unsupported. Add a bounded, typed link for an operation, input, expected result and executed assertion. Preserve the one-extra-cycle cap. Test correct and broken round trips, overwritten variables and misleading diagnostics. No unsupported link should turn green. Suppress requests when no possible response can improve the decision or provide explicitly requested diagnostics.
2. **Make rejected and uncertain evidence actionable.** Record a safe, enumerated parser error and field location [at rejection](src/repopilot/orchestrator/review/reviewer.py#L130). Preserve the exact failure location when available. Keep static file presence separate from dynamic collection uncertainty and group repeated transcript sections. Preserve operator requirements. A malicious or malformed response must still fail closed without exposing raw output.
3. **Separate public contract conflicts from unrelated damage.** Help maintainers inspect the exact issue clause, protected expectation and observed exception. Never clear all neighboring failures on the strength of a single conflict. Keep the Matplotlib waiver under operator control. For ambiguous public APIs, check existing conventions and expose the chosen interface and assumptions. Keep evaluation-only expectations out of solver and reviewer inputs.
4. **Measure value on fresh work before promotion.** Compare proof-only and assisted verification on the same sealed public evidence, then run a separately budgeted paired trial with human judgments and fresh tasks. Track correct approvals, false approvals, avoided retries, cost and latency. These nine development cases cannot establish a general production success rate.

## Method and integrity

One fresh solve per issue, one worker, ChatGPT-backed Codex CLI, `gpt-6.3-astra` at low effort, v2 full profile with `review.mode: assist`. Each attempt allowed 16 calls, 250,000 tokens and 1,800 seconds. We matched the nine **model-backed** v2.2 attempts. The previous zero-call setup blocks were excluded. Flask 4045 reused the compatible offline image and the same two test files. Xarray reused the focused stacking tests. These runs do not establish that the original environment problems have gone away. The official Docker grader used the standard task definitions.

All nine original request hashes, task hashes, base commits, image IDs, execution plans, models, budgets and tool schema hashes matched v2.2. The recorded Codex CLI version changed from `0.179.0` to `0.180.0-alpha.5.1`. Matching initial payloads do not guarantee identical generated tokens. This comparison is descriptive. It does not isolate the causal effect of review.

The implementation matched the [validated snapshot](CONTEXTUAL_VERIFICATION_VALIDATION.md). Every candidate digest matched the trace, exported patch, serialized prediction and official grader's patch. All nine saved decisions replayed. The 624 inventoried files, including previous experiments and source, retained their original SHA-256 hashes. No implementation or tracked configuration changed during the campaign.

[Results](benchmarks/results/v23_gpt_campaign_01/v2/2d075ec5df4442978cbd60dde987b16b/full/results.json) · [Comparison CSV](benchmarks/results/v23_gpt_campaign_01/comparison.csv) · [Integrity checks](benchmarks/results/v23_gpt_campaign_01/integrity.json) · [Run config](benchmarks/results/v23_gpt_campaign_01/assist.yaml) · [Public task rows](benchmarks/results/v23_gpt_campaign_01/matched.jsonl) · [Pre-run inventory](benchmarks/results/v23_gpt_campaign_01/before.json)

Experiment artifacts under `benchmarks/results` are local and ignored by Git.
