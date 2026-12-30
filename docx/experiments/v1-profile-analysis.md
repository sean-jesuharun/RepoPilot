# Where RepoPilot full loses progress

> Historical record. Commands and artifact names refer to the original runs. See the [archive guide](../guides/benchmarks.md) for current locations.

[Evidence from all 18 runs](v1-profile-evidence.md) · Existing environment note (`VERIFICATION_SETUP_GAP.md`) · [Shared configuration](../../configs/legacy/vercel-kimi.yaml)

**Recommendation — stabilize full before the next broad ablation.** Keep the existing runs as a frozen reference. Prioritize reliable execution, preserving evidence, and turning a diagnosis into a small, checkable edit. The five tasks show several independent failure modes. A larger token allowance or a stronger instruction to hurry would leave most of them intact.

## What actually worked

The 18 saved runs include 893 model responses, 910 regular tool calls and 11,024,156 reported tokens. Full accounts for 286 responses and 3,283,655 tokens. A step below means one recorded model response, including a response that signals a transition. Tools, hooks and deterministic checks are distinct events. The [evidence tables](v1-profile-evidence.md) link directly to the traces by step, submitted patches and official results.

| Task | EXPLORE / REPRODUCE / PATCH calls | First source edit | Full tokens | RepoPilot VERIFY | Official outcome | Main finding |
|---|---:|---:|---:|---|---|---|
| Flask 4045 | 20 / 5 / 31 | 26 | 523,307 | Accepted with existing failures | Unresolved | Requested name check passed. Endpoint exception type differed. |
| Django 11099 | 4 / 3 / 7 | 8 | 76,708 | Passed | Resolved | Correct change, misleading hook failure. |
| Xarray 4094 | 43 / 3 / 16 | 47 | 681,071 | Failed twice | Resolved | Runtime mismatch and a stray script in the patch. |
| Pytest 9359 | 63 / 8 / 3 | 73 | 1,015,600 | Never reached | Unresolved | Local example fixed, broader behavior wrong. |
| Matplotlib 23299 | 26 / 29 / 25 | None | 986,969 | Never reached | Empty, skipped | The agent demonstrated the bug but never tried a source edit. |

Full produced four nonempty patches. Two resolved officially, two passed RepoPilot verification, and **only Django did both**. Flask and Xarray account for opposite disagreements. The official score for full is 2/5. Separately, there is direct evidence of the requested behavior working in Flask. Keeping these distinctions matters when adjusting verification rules.

### What the comparison profiles tell us

| Task | Full minus governance calls | Difference in EXPLORE | Added REPRODUCE | Difference in PATCH | Full minus governance tokens |
|---|---:|---:|---:|---:|---:|
| Flask | +23 | +7 | +5 | +11 | +159,772 |
| Django | +9 | +1 | +3 | +5 | +54,869 |
| Xarray | +24 | +15 | +3 | +6 | +296,827 |
| Pytest | −4 | +4 | +8 | −16 | +12,900 |
| Matplotlib | 0 | −51 | +29 | +22 | −9,689 |

For the first three tasks, the 56 extra calls split into **23 exploring, 11 reproducing and 22 in PATCH**. The dedicated reproduction phase accounts for 11/56 of the gap by accounting, not a causal estimate. The trajectories differ before the gate. Verification can also send full back into PATCH. Across all five tasks, the formal reproduction phase took 3, 3, 5, 8 and 29 calls in ascending order. A universal ten-call cap would have cut off the Matplotlib run before confirmation.

The [profiles](../../src/repopilot/profiles.py) change several features together. Governance already has the repository map, observation masking and locks. Full adds reproduction, state-dependent tool access, hooks, verification retries and stagnation detection. Time spent checking a change can be worthwhile if it prevents defects. On these five paired tasks **full and governance resolved exactly the same two**. We observed no extra official resolutions for full, and have too little evidence to conclude that any one feature caused the difference in cost. A shorter failed attempt also does not establish efficiency.

## Where the runs diverged

### Pytest — two fixes for different interpretations of the bug

Full trace (`benchmarks/results/v1/kimi/pytest-9359/full/pytest-dev__pytest-9359/trace.json`) · Full patch (`benchmarks/results/v1/kimi/pytest-9359/full/pytest-dev__pytest-9359/patch.diff`) · Context-only patch (`benchmarks/results/v1/kimi/pytest-9359/context_only/pytest-dev__pytest-9359/patch.diff`)

- **Full** displayed the extra decorator in the traceback at call 7, read the eventual target function at 17 and printed the distinction between the decorator’s line 16 and the function’s line 17 at 38. That was enough to try a focused hypothesis. It continued experimenting with tokenization, block detection, AST ranges and history through call 63. Finding a relevant line alone would not prove a fix.
- **The gate cost eight more calls.** The first two formal attempts missed the symptom. The final script looked for one exact output fragment, including indentation and the assertion values. The agent entered PATCH having spent 964,426 tokens. The edit at call 73 brought usage to 997,733, leaving 2,267. The next prompt alone was 17,825. The loop records usage and enforces the limit before dispatching the response’s tools. We cannot tell what action call 74 would have requested. VERIFY never ran.
- **The patch had a separate correctness problem.** Full used AST end positions to shorten the preceding statement. Its local reproduction passed and the hook reported 108 passes. The configured command already named the test file that the hook appended again, so that count is not evidence of 108 distinct tests. The official evaluator passed 54 existing checks but asking for the statement at the decorator returned the preceding `pass` instead of `@foo`. More calls could have allowed a revision, with no guarantee that the current checks would expose the defect.
- **Context-only** also spent 63 calls exploring. At call 61 it simulated using the first decorator as a statement boundary, then edited at 64. That addresses both sides of the boundary. It had 228,633 tokens left just after editing and finished on call 78 with 5,177 tokens left. Its advantage in this run was the hypothesis it tested, the cost per call and when it edited. Removing the gate alone does not explain its success.
- **Governance** used 59 calls exploring and 19 in PATCH, continuing diagnostics without a source edit. **Baseline** edited at 43 and 47 and reached the token cap at 50. Its official report flags patch application as false. The underlying application log says the source diff applied cleanly, and the test log shows a `TypeError` sorting tuples containing integers and `None` in the changed function. Tests ended with exit 3. The official unresolved score stands. The earlier summary’s application-failure diagnosis is unreliable.

Only Pytest’s context-only and governance runs here have matching captured initial requests. They chose different first tools despite matching JSON and temperature zero. Full received different instructions and tools. The logs cannot attribute the path differences to a specific provider mechanism or to a single feature.

### Matplotlib — the agent reproduced the bug twice and never edited

Full trace (`benchmarks/results/v1/kimi/matplotlib-23299/full/matplotlib__matplotlib-23299/trace.json`) · Evaluation log (`benchmarks/results/v1/kimi/matplotlib-23299/full/evaluation.log`)

Calls 4–7 exposed the settings restore, backend selection and `close("all")`. Calls 16–24 included missing imports, a blocked installation attempt and discovery of the working interpreter. The inline example at 25 showed a populated figure registry becoming empty. The formal script at 27 added an explicit backend choice absent from that example. The symptom disappeared. The first two runs exited successfully, and a version without that forced choice finally failed at 54. The gate accepted it. Reading backend settings can itself change the state, so the original minimal example was particularly valuable.

Full entered PATCH at 55 with **25 calls and 383,162 tokens still available**. All 612 numbered lines returned by successful file reads during PATCH had already appeared in earlier reads. This measures repeated exposure, not whether every reread was unnecessary. The runtime trace at 73 showed backend switching closing all figures. The remaining calls continued diagnostics. No source edit was attempted. A useful next experiment would have been a reversible change at the state restoration boundary, checked against both figure preservation and restoration of ordinary settings.

Governance spent 77 calls exploring and three in PATCH. Both hit 80 steps. Neither spent the full token allowance or reached VERIFY. Baseline ended in EXPLORE after 40 recorded calls with HTTP 402. Treat it as interrupted for comparative analysis. No context-only run exists. The scorer skipped all three empty predictions. There is no test verdict on a proposed Matplotlib fix.

### Xarray — valid solution, invalid verification path

Full trace (`benchmarks/results/v1/kimi/xarray-4094/full/pydata__xarray-4094/trace.json`) · Submitted patch (`benchmarks/results/v1/kimi/xarray-4094/full/pydata__xarray-4094/patch.diff`)

Full read the relevant operation at 2. Default Python failed at 4, and the task interpreter imported the checkout at 9. Call 11 produced the reported merge error. At 16, dropping the leftover coordinate already reconstructed the example dataset. Additional checks covered other shapes and were partly useful. The formal gate started after 43, confirmed at 45 and the source edit landed at 47.

The hook used bare Python and failed to import Xarray and pytest. The agent’s explicit task interpreter passed the reproduction at 48 and targeted tests at 49 and 51. VERIFY failed at 53 and 62, both times on reproduction and suite execution. The retry consumed **nine calls and 135,900 tokens** after the first rejection. At 58 the agent copied its script into the project root. It appears in the actual submission along with the source fix. All three profiles resolved officially, including the scored regression and 862 preservation checks each. The official verdict covers the scored tests. It does not certify a clean submission or every repository test.

This strongly supports the existing setup finding (`VERIFICATION_SETUP_GAP.md`). The traces record exit status for VERIFY, while the hook output provides the explicit missing-module diagnostics. A corrected environment should eliminate this mismatch. The saved data cannot establish whether an unfiltered project-wide suite would then pass within the timeout.

### Flask — an underspecified requirement and weak local evidence

[Issue](../../benchmarks/tasks/flask_4045.jsonl) · Full trace (`benchmarks/results/v1/kimi/flask-4045/full/pallets__flask-4045/trace.json`) · Patch (`benchmarks/results/v1/kimi/flask-4045/full/pallets__flask-4045/patch.diff`)

The issue asks for rejection of dotted blueprint names and says endpoint validation already exists. Full, governance and context-only passed the new name check and all 50 scored preservation checks. The other graded check required `ValueError` for dotted custom endpoints. The visible test read at call 12 explicitly expected `AssertionError`. That is a real conflict between the visible evidence and the evaluator’s expanded expectations. It is reasonable to credit the named behavior and still retain the official unresolved verdict.

Full edited at 26 and then spent 30 more calls. Its hook reported a failing suite. The model investigated existing test problems and tried to edit a protected test at 42, which governance blocked. VERIFY accepted exit 1 with 129 baseline failure IDs ignored. Two targeted reruns at 38 and 51 showed the new `ValueError` in legacy tests that constructed dotted names. An unchanged list of failed test IDs cannot establish unchanged causes. The baseline event lacks individual failure signatures, so we cannot reconstruct every cause change. A useful report would distinguish intended compatibility changes, existing failures and unverified cases.

### Django — correct outcome despite a misleading hook

Full trace (`benchmarks/results/v1/kimi/django-11099/full/django__django-11099/trace.json`) · Patch (`benchmarks/results/v1/kimi/django-11099/full/django__django-11099/patch.diff`)

All four patches were identical. The issue supplied the regex direction and both affected validators. Full reproduced the issue at 6, edited at 8, and verified at 14. The hook appended three filename matches to the configured Django runner, which already used a dotted test label. That invocation produced a loader error. Calls 9–11 tried other commands unsuccessfully. The project runner succeeded at 12. Governance used five calls. Only three of full’s nine extra calls were formal reproduction. The hook failure shows why setup must cover how a project runs tests as well as which Python it uses.

## What to change in full

### 1. Resolve and validate the execution environment in INIT

**Adopt idea 1 first.** [Benchmark configuration](../../src/repopilot/benchmark.py) extracts setup when an evaluation script exists. Flask, Django and Pytest supplied activation. Xarray and Matplotlib did not. [Command discovery](../../src/repopilot/orchestrator/environment.py) picks commands from configuration files. [INIT](../../src/repopilot/orchestrator/agent_loop.py) records the baseline and enters EXPLORE even after exit 1 with no identified tests. A command string is insufficient to select a functioning runtime.

- Build one immutable execution plan for the checkout. Include the interpreter, environment variables needed for execution, working directory, project runner, valid target format, network policy and a fingerprint. Honor trusted explicit setup first. Otherwise inspect the existing sandbox environments and project metadata. Validate as the same user that will run the checks. Confirm the project imports from the intended checkout, the configured runner starts and representative tests can be discovered. A project using a custom runner need not have pytest installed.
- Distinguish a runnable baseline with existing test failures from failed activation, import errors, broken collection, no applicable tests or timeout. If required setup fails, try a bounded set of approved local alternatives. Surface an environment-blocked outcome before paid calls if none work. Keep offline execution offline. Never hand hidden tests, arbitrary privileged setup commands or credentials to the model.
- Use the same plan for shell tools, scratch execution, syntax checks, hooks, baseline and VERIFY. Present the agent with the selected executable, safe invocation, available checks and baseline summary. Bind each check to the plan and checkout fingerprint. Detect drift and rerun the preflight before blaming an edit.
- Give each runner an adapter for targeted checks. Preserve an already scoped command, deduplicate selectors and validate their syntax. If target mapping is uncertain, use the known working command within the time allowance. Compare hooks with an equivalent baseline. [Current hooks](../../src/repopilot/tools/hooks.py) use bare Python and append filename matches. [VERIFY](../../src/repopilot/orchestrator/agent_loop.py) separately rebuilds the reproduction with bare Python.

**Release criterion:** all execution paths agree on the environment, working tree and runner semantics. For a missing environment, there is a specific diagnosis and zero model calls. For a runnable red baseline, record the failing tests and their causes and continue with that evidence.

### 2. Make a successful investigation reusable across states

**Adopt the intent of idea 2, with a narrower restriction.** In full, EXPLORE issued 44 shell calls on Pytest, 31 on Xarray and 10 on Matplotlib. Those counts include routine inspection. Calls 7, 11 and 25 respectively demonstrate the reported symptoms. Flask and Django used no EXPLORE shell calls. [The router](../../src/repopilot/tools/router.py) checks workspace changes and exempts the scratch directory. [The agent loop](../../src/repopilot/orchestrator/agent_loop.py) recognizes reproduction only in REPRODUCE through a command pattern. This permits useful evidence to be gathered and then discarded as gate evidence.

| State | Work it owns | Evidence needed to move on |
|---|---|---|
| EXPLORE | Read/search, locate a candidate, identify a falsifiable symptom. Route an issue execution request directly into REPRODUCE. | Candidate location or an executable issue example, expected behavior and the question to test. |
| REPRODUCE | Run the smallest faithful example on the base checkout. Reuse a captured probe when available. | A reproducible mismatch tied to the issue, with the original input and exact invocation preserved. |
| PATCH | Try one bounded, reversible change and test its prediction. Allow focused reads. | An intentional diff and check results, or a named missing fact that justifies stepping back. |
| VERIFY | Independently replay the approved example and applicable checks on the exact candidate. | A structured verdict and its evidence, including checks that could not run. |

Use separate inspection, scratch execution, source editing and test-running tools. Enforce write boundaries with read-only source access before PATCH and a separate writable scratch space. A general shell can execute arbitrary Python, so a prompt or textual command filter alone cannot enforce this division. Preserve low-cost probes by switching state as part of the action, without a separate model round trip.

Record the pre-change example, inputs, command, expected outcome, observed failure, working directory, environment and content hashes. Replay it on the base before accepting it. Bind it to that version and use the same artifact after editing. Changes to the example require a fresh base run. [The current gate](../../src/repopilot/orchestrator/state_machine.py) excludes some invalid runs but the loop does not supply its optional expected error. An unrelated import failure can qualify. Classify setup failures independently and check the symptom, including the expected exception or a positive observation proving the intended path ran. An issue about imports needs a matching issue-specific expectation.

**Release criterion:** an unchanged, already captured example can be promoted without reauthoring it. An unrelated crash or a skipped code path cannot satisfy the gate. This retains the benefit of formal reproduction while reducing duplicate work.

### 3. Intervene when investigation stops changing the decision

**Adopt idea 3 with explicit return conditions.** [Current prompts and transitions](../../src/repopilot/orchestrator/state_machine.py) ask the model to switch when it knows where the bug is. REPRODUCE can already return to EXPLORE, but none of the five full runs did. PATCH has no such return. [Stagnation detection](../../src/repopilot/orchestrator/agent_loop.py) runs after failed verification. It cannot see a long sequence of successful diagnostics with no edit.

Track the current hypothesis, evidence supporting and contradicting it, next discriminating check, changed source diff and remaining resources. Use the proposed rules below as initial settings to calibrate on held-out tasks.

1. Once a candidate and observable mismatch are available, request the smallest experiment that could disprove the candidate. If execution can settle the question, advance. Do not demand a complete diagnosis before reproducing.
2. After three consecutive actions with no new evidence, flag the repeated work. Ask for one of three decisions in the next normal response — test a new explanation, try a reversible edit or identify a specific missing fact. Do not equate a new command string with progress. Compare read ranges, normalized results, changed predictions and actual diff hashes.
3. Allow PATCH to return to a focused search with a question, a bounded allowance and a return target. Preserve the current candidate, keep the base and edited revision separate, and invalidate evidence if its inputs change. Stop repeating the same question without a new observation. When the evidence is insufficient, retain an explicit incomplete result instead of forcing a speculative edit.
4. Before each inference request, forecast the next prompt plus response allowance. Reserve calls and tokens for editing, checking and one correction, using recent call costs. For an initial trial, reserve the larger of 20% of the total allowance or the estimated cost of a minimal remaining edit/check cycle. Trigger a checkpoint before either resource reaches the reserve. Compact context, narrow the question or start the best supported experiment. These thresholds are hypotheses, not universal limits.
5. Run bounded deterministic checks on the best saved candidate at shutdown when possible, outside the inference loop. Record those checks separately from normal completion. Empty or unchanged diffs cannot count as a completed code fix. [Current accounting](../../src/repopilot/orchestrator/agent_loop.py) only discovers token exhaustion after a response, and [finalization](../../src/repopilot/orchestrator/agent_loop.py) can export an unverified patch.

**Release criterion:** a trace like Pytest triggers an intervention well before 997,733 tokens. A trace like Matplotlib triggers one during PATCH even with ample tokens remaining. Check for premature edits and regressions alongside earlier first edits.

### 4. Carry a small, evidence-backed handoff across states

**Adopt idea 4 as the default context, with retrieval.** Of 3,283,655 full tokens, 3,251,710 were prompt tokens (99.0%). EXPLORE and REPRODUCE together used 2,273,897 tokens (69.2%). Repeated input is expensive. These ratios alone do not establish distraction, forgetfulness or how many tokens can be saved.

[Message construction](../../src/repopilot/orchestrator/agent_loop.py) resends the issue, repository map, budget and masked conversation. [Masking](../../src/repopilot/context/compaction.py) shortens stale tool results to their first nonempty line, which may only say `exit_code: 0`. It retains assistant calls and their arguments, including long scripts. The full Pytest run reduced recent results from ten to five at call 40 and to two at 53. Its final prompt was still 17,825 tokens. The 16,000 setting is a reactive threshold, not a hard context limit.

- Keep the issue, constraints, runnable commands, current diff and budget as durable facts. At each transition save the relevant source references, observed versus expected behavior, evidence IDs, rejected hypotheses, unanswered question and next action. Populate verifiable fields from tools. Ask the model only for the short interpretation and label uncertainty. Carry the latest relevant version of earlier evidence forward.
- Start the next state with that record and a small working set of exact source snippets, diagnostics and the accepted example. Keep the raw trajectory outside the model’s default prompt. Fetch prior evidence on demand by ID and invalidate stale excerpts after edits. A summary alone can lose a critical line, exception type or counterexample.
- Replace the static map with issue-directed search and short excerpts around relevant symbols, callers and tests. [The current map](../../src/repopilot/context/repo_map.py) ranks by symbol count and fit. In all three captured full prompts, it omitted the eventual target file or, for Matplotlib, the settings module implicated by the issue. For example, the Matplotlib map contained math text, quiver tests and a test launcher. Stop resending the broad map after localization.
- Count tokens separately for static instructions, issue, map, state record, retrieved evidence, recent dialogue and tool schemas. Estimate before dispatch and compare with provider usage afterward. Measure extra retrieval calls and any lost evidence alongside compression.

**Example handoff after a failing boundary case**

> Observed — the rendered failure includes a decorator belonging to the following definition. The syntax tree puts the decorator on line 16 and the definition on 17. The range calculation uses statement starts. Evidence comes from calls 7, 17 and 38. Hypothesis — the boundary should start at the decorator. Check both the previous statement and a lookup on the decorator itself. Keep the original failing output and source slice available.

This illustrates a possible next decision using visible evidence. It is a retrospective proposal, not a claim that the model had formed this conclusion.

### 5. Improve the quality of checks and the submitted patch

**Check the behavior on both sides of the change.** Before declaring success, derive a small set of observable requirements from the issue and the visible project contract. Include the original example, one nearby case that should still work and, when useful, a case that would distinguish competing fixes. For a parser, check both adjacent ranges. For a context manager, check what must persist and what must be restored. For validation, check allowed as well as rejected input. Use scratch checks with reliable assertions and the existing suite. Do not expose hidden benchmark material to the agent. When expectations conflict, report the conflict instead of inventing a requirement.

**Separate test evidence from execution failures.** [The suite comparator](../../src/repopilot/orchestrator/agent_loop.py) accepts exit 5 and can accept nonzero exits when the parsed IDs were already failing. Record the runner, selection, collection count, exit semantics, failure type and normalized cause per test. Classify changed causes, lost coverage, no tests, collection failure, timeout, tool unavailable and infrastructure error separately. A skipped linter must remain skipped. The full traces with hooks all reported missing Ruff as a passed hook with “skipped” in the text. Return application failures to PATCH, runtime faults to a bounded setup recovery and ambiguous evidence to an explicit inconclusive outcome. Avoid reissuing a failed check with identical inputs unless a transient failure is plausible.

**Verify what will be submitted.** Isolate diagnostics from the checkout and maintain a list of intentional source changes with provenance. Review new files against the proposed change, including shell-created files. Preserve valid new modules. [Patch export](../../src/repopilot/telemetry/reporter.py) stages the workspace and excludes the scratch directory, which did not protect against the copied Xarray script. Apply the exact candidate to a clean base and run final checks there. Tie the verdict to the diff hash. Any later change needs a new verdict. Snapshot preexisting workspace differences before the agent runs so build artifacts can be attributed correctly.

**Report what the controls actually did.** All three Matplotlib audits listed the same five build Makefiles, and all three Xarray audits listed the same packaged test file. A final audit alone cannot establish who produced them. Matplotlib full’s package installation was blocked at call 19 even though the reported block count was zero. [Shell policy](../../src/repopilot/tools/shell.py) flags the tool result while [reporting](../../src/repopilot/telemetry/reporter.py) counts separate governance events. Track denied commands, denied path writes, preexisting artifacts and actual post-run changes separately. Generate state instructions from enabled capabilities so profiles without hooks do not promise automatic testing or advertise editing while describing EXPLORE as read-only.

## How to validate the redesign on a limited quota

| Order | Change | Evidence to collect before widening the rollout |
|---|---|---|
| 1 | Execution plan, runner adapters, failure classification, clean patch export | Replay recorded setup and check outcomes without inference. Confirm missing dependencies, empty collection, changed failure causes, duplicate test targets, skipped lint and scratch leakage are classified correctly. |
| 2 | Reusable reproduction and progress checkpoints | Replay existing action sequences to locate interventions and estimate remaining budgets. Record first observed symptom, gate acceptance, first source edit, first passing candidate, calls without new evidence, and whether VERIFY was reachable. Replay cannot predict a new model choice. |
| 3 | State notes and targeted context | Reconstruct proposed prompts offline. Measure size, missing facts and retrieval needs. Check that the evidence required to reproduce the issue survives each transition. Do not claim token savings until measured on live runs. |
| 4 | Prospective evaluation | Freeze the revised full configuration and compare it with the frozen original full on fresh tasks, one run per version per task when affordable. Use the five known tasks for regression checks, keeping them separate from new evidence. Resume component ablations once the basic controls work. |

For fresh tasks, include different project sizes, runners, environment types and bug classes. Match task revision, image, provider/model settings and caps. Alternate which version runs first, and record date, version, seed if supported, run interruption and provider metadata. Keep every attempt in a reliability ledger. Report provider-interrupted pairs separately and show end-to-end availability as well. A harness setup failure remains a product outcome.

Use official paired wins, losses and ties as the primary benchmark result. Separately record issue-level acceptance, VERIFY agreement with the scorer, skipped or inconclusive checks, empty diffs, new regressions and unintended files. Report median cost on jointly solved tasks and total tokens per official resolution including unsuccessful attempts. A lower step count is useful only alongside maintained correctness. If there is funding for only one version, use fresh tasks to estimate operational performance and defer claims that the redesign beat the original.

## Limits of this review

The sample contains one saved trajectory per included task and profile, with no context-only run for Xarray or Matplotlib. Flask full was captured earlier than its peers. The current source explains mechanisms consistent with the logs, but the historical traces do not pin every implementation revision or later request payload. We can identify decisions, repeated work and failing checks. We cannot infer private reasoning, isolate sampling effects or guarantee alternate outcomes. The proposed changes are design recommendations. No experiment, implementation or historical result was changed by this review.
