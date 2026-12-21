# RepoPilot full profile implementation plan

**Status — Proposed for review.** This document describes future work. Implementation, test execution, benchmark runs and default changes are outside this planning pass.

**Decision requested** — Review the execution model, verification rules and rollout gates below before development starts. The first proposed delivery is an opt-in revision of full. The existing four profiles remain available for comparison.

[Architecture review](FULL_PROFILE_REVIEW.md) · [18-run evidence and trace links](benchmarks/FULL_PROFILE_EVIDENCE.md) · [Environment investigation](VERIFICATION_SETUP_GAP.md) · [Original implementation plan](IMPLEMENTATION_PLAN.md)

## 1. What success means

A successful run produces an intentional patch that corrects the reported behavior, preserves relevant existing behavior and can be independently verified from a clean base within a bounded budget. RepoPilot must also explain partial outcomes accurately. A promising patch with unavailable verification is useful, but does not qualify as verified.

The first cohort contains one saved trajectory per included task and profile. Full resolved two of five tasks officially, verified two internally, and achieved both on Django alone. Across the five full runs, 3,251,710 of 3,283,655 reported tokens were prompt tokens. That makes context cost worth measuring. It does not establish how much context can be removed safely.

| Observed failure or success | Design response | What to measure |
|---|---|---|
| Django solved the issue, but its hook appended file paths to an already scoped runner command | Preserve the project’s invocation and its selector syntax | Distinct tests executed, valid hook commands, unnecessary retries |
| Xarray passed the official evaluator but failed internal verification twice. A copied diagnostic script entered the submission | One execution plan, separate recovery for setup faults, explicit patch contents | Runtime agreement, verification accuracy, unintended files |
| Flask satisfied the stated name check. The evaluator also expected a different endpoint exception. Local verification ignored 129 existing failure IDs | Compare failure causes, retain conflicting evidence, report scope | Changed failures under existing IDs, unresolved compatibility questions |
| Pytest edited at call 73 with 2,267 tokens left. Its local example passed while a nearby case failed | Reserve resources before dispatch, test both sides of the behavior | Remaining budget at first edit, boundary coverage, regressions |
| Matplotlib demonstrated the symptom at call 25, confirmed it at 54, and spent 25 PATCH calls without a source edit | Preserve early evidence and intervene when investigation stops advancing | Time to accepted reproduction, repeated work, empty patches |

**Scope.** Support local Python repositories and SWE-bench images through the existing Docker sandbox. Keep the current model/provider interface, offline sandbox policy, protected paths and external SWE-bench scoring. No per-task fixes, automatic dependency downloads, extra planning model or hidden evaluator input. The five known tasks are regression examples. Use fresh issues for claims about general improvement.

## 2. Delivery sequence

Each phase is a reviewable change with its own exit criteria. Numbers in the third column reference the 35 suggestions from the side-by-side review. Dependencies describe implementation order, not the relative importance of the problems.

| Phase | Deliverable | Suggestions | Depends on |
|---|---|---|---|
| 0 | Versioned configuration, evidence and reporting contracts | 33–35 | Existing harness |
| 1 | Validated execution plan and runner adapters | 1–5, 30 | 0 |
| 2 | Comparable baseline, check verdicts and failure routing | 26–30 | 1 |
| 3 | Enforced state capabilities and reusable reproduction | 6, 17–19 | 1–2 |
| 4 | Intentional candidate and clean verification | 25, 31–33 | 1–3 |
| 5 | State notes, evidence retrieval and targeted repository context | 11–16 | 0, 3–4 |
| 6 | Progress decisions, controlled backtracking and budget admission | 7–10, 16, 20–25 | 2–5 |
| 7 | Release validation, quota-limited evaluation and rollback | 1–35 | 0–6 |

**First milestone.** Deliver phases 0–2 behind the opt-in configuration and demonstrate the same working interpreter and runner from INIT through VERIFY. This isolates a known verification defect before changing how the model explores. Keep incomplete milestones internal until the release gates pass.

**Second milestone.** Deliver phases 3–4 and demonstrate that the same issue example fails against the base and passes against the exact exported candidate in a fresh sandbox.

**Third milestone.** Deliver phases 5–6 and demonstrate bounded investigation, recoverable context and budget-aware decisions. Phase 7 determines whether the revision should become the default.

## 3. Target architecture and boundaries

Keep [AgentLoop](src/repopilot/orchestrator/agent_loop.py) as the coordinator. Move individual decisions into small typed components with explicit inputs and outcomes. The harness owns permissions, resource accounting, observed facts and verdicts. The model proposes hypotheses, experiments and edits.

| Component | Proposed location under `src/repopilot/` | Responsibility |
|---|---|---|
| Run policy and domain records | `models.py`, with phase-specific records near their owners | Validate configuration and version serialized results |
| Execution resolver and runners | `orchestrator/environment.py`, new `orchestrator/runners.py` | Produce the same invocation for equivalent checks everywhere |
| Verification | New `orchestrator/verification.py` | Parse results, compare baseline, classify conflicts and determine recovery |
| Reproduction and state control | New `orchestrator/reproduction.py`, existing `state_machine.py` and `tools/router.py` | Enforce capabilities and validate the accepted example |
| Candidate management | New `orchestrator/candidates.py`, `sandbox/docker_env.py`, `sandbox/governance.py` | Isolate changes, retain checkpoints and verify a clean reconstruction |
| Context | New `context/memory.py`, existing `context/compaction.py` and `context/repo_map.py` | Build a bounded prompt from versioned evidence |
| Progress and resources | New `orchestrator/progress.py`, existing `orchestrator/budget.py` and `llm/client.py` | Evaluate progress and admit affordable requests |
| Results | `telemetry/tracer.py`, `telemetry/reporter.py`, `benchmark.py`, `cli.py` | Preserve traceability and distinguish local verification from external grading |

### Records shared between components

Use immutable, validated Pydantic records for facts that cross module boundaries. Keep run-specific mutable state inside one coordinator per task. The proposed names are illustrative.

| Record | Required contents | Invalidated when |
|---|---|---|
| `ExecutionPlan` | Base revision, image identity, user, working directory, Python executable and version, activation reference, runner, selectors, timeouts, safe environment fingerprint | Runtime, checkout identity or setup changes |
| `CheckResult` | Check ID, plan ID, source revision or candidate ID, target scope, status, exit, counts, normalized failures, duration, diagnostic reference | Its scope, input or runtime changes |
| `ReproductionCase` | Input files, runnable invocation, expected outcome, observed mismatch, positive execution evidence, base and plan IDs, content digest | Example, expectation, inputs, base or plan changes |
| `Candidate` | Base ID, eligible paths with provenance, exact diff bytes and digest, parent candidate, checks and selection reason | Any further edit creates a new candidate |
| `StateNote` | State, revision, evidence references, hypothesis, rejected alternatives, open question, proposed next action | Superseded by a new version. Stale references are marked explicitly |
| `RunDecision` | State, step, resource estimates and actuals, evidence delta, action, reason, counters and next state | Append-only history |

A check may be reused only for matching inputs. Evidence from the base stays available as historical evidence after an edit. It cannot serve as the post-edit result. Store large outputs separately from compact trace events and reference them by run-local ID.

## 4. Phase 0 — Preserve the baseline and make outcomes observable

**Current behavior.** [Benchmark configuration](src/repopilot/benchmark.py#L188) replaces feature flags from the selected profile. [The CLI](src/repopilot/cli.py#L117) also supports a custom configuration. The two entry points need one explicit rule for selecting the revised behavior.

1. Capture the current code identity, including a content manifest for source files absent from Git, configuration, dependencies, task row hashes, image identities where available and existing result paths. Mark unrecoverable historical details unknown. Never manufacture a commit or image identity for an earlier run.
2. Add a top-level `harness_revision` setting with `legacy` as the initial default and `v2` as an explicit opt-in. Keep it outside the profile feature replacement. Use the same resolver in solve, dry-run and benchmark. Initially support v2 only with the full capability set. Reject contradictory flags or unsupported combinations before allocating a sandbox. Keep existing profile names and legacy YAML valid.
3. Give new benchmark outputs a unique experiment root containing revision, run ID and profile. Refuse accidental reuse of an existing run directory. Preserve prior comparisons and their current section order. Never merge legacy and v2 results under one label.
4. Add a trace schema version and an effective run manifest. Keep the existing initial request snapshot and canonical hashes where safe. Record the effective model, temperature, tool schema hash, provider endpoint without secrets, policy, budget, image, base and attempt number. Treat missing fields on historical traces as unknown.
5. Add a single event per policy decision with a stable correlation ID. Count denied shell commands, refused file edits, reverted changes and final unauthorized changes separately. Snapshot preexisting paths before setup, after setup and after baseline checks. Attribute later differences to the appropriate stage. Do not count one refusal twice.
6. Redact credentials, authorization headers, secret environment values and sensitive command output before persistence. Record redaction and truncation explicitly. Keep raw diagnostic access scoped to the run. Persist a bounded event journal during execution and finalize reports atomically so interruption leaves a recognizable partial attempt.

**Acceptance.** Existing traces remain readable by `inspect-trace`. Legacy and v2 can share a task ID without sharing output files. A denied installation appears once in policy metrics. Preexisting build files are distinguishable from agent changes. An interrupted run cannot be mistaken for a zero-step successful run. Redaction fixtures contain no test secrets in any output.

## 5. Phase 1 — Resolve the project once during INIT

**Current behavior.** [Discovery](src/repopilot/orchestrator/environment.py) selects a test command. [Sandbox execution](src/repopilot/sandbox/docker_env.py#L426) prepends shell initialization when provided. This leaves a gap when the image contains several interpreters and the task omits activation.

### Resolution procedure

1. Start the isolated checkout and record its base. Separate privileged sandbox provisioning from project execution. Only trusted harness setup may run as root. Check every setup exit and stop on failed required setup. Never pass a repository command, model output or arbitrary evaluation script to privileged execution.
2. Resolve the runtime and test command independently, preserving provenance for each. For benchmark tasks prefer trusted task setup and scoped test directives, then explicit harness configuration, project metadata and bounded discovery. For local runs start with explicit harness configuration. Preserve explicitly pinned choices even if their text matches a built-in default. Distinguish shipped fallback values from deliberate overrides.
3. When discovery is allowed, enumerate installed project environments, virtual environments, Conda environments and the current interpreter in a stable order. Deduplicate resolved paths. Validate inside the sandbox as the agent user. Do not assume a specific environment name or blindly select the first Python found.
4. Probe executable identity, Python compatibility, runner startup, project import origin when applicable and representative test discovery. Support source layouts, namespace packages, project-specific launchers and packages whose imports require initialization. An import failure under investigation needs independent runner checks so a real project defect is not dismissed as bad setup.
5. Choose a working plan by declared constraints, test discoverability and checkout provenance. Avoid selecting a runtime just because it makes existing tests green. If a required pin fails, report it. If discovered options are equally plausible and materially different, return an explicit setup ambiguity. Bound probes by count and elapsed time.
6. Use the plan for agent commands, scratch scripts, syntax checks, lint, hooks, baseline, retries and final verification. Activation must survive separate shell invocations. Keep the privileged control path free of agent-controlled initialization. Provide the model with safe commands, available tools, intended test scope, baseline summary and offline restrictions.
7. Make `solve --dry-run` show the selected plan, evidence, rejected alternatives and setup status without issuing model requests. Make the same preflight available to the benchmark runner before a paid campaign.

### Runner adapters

| Runner | Target selection | Safe fallback |
|---|---|---|
| pytest | Preserve explicit paths, node IDs, markers and options. Deduplicate equivalent selectors. Validate collection | Use the configured valid scope when narrowing is uncertain |
| Project launcher or unittest | Respect dotted labels, settings, working directory and launcher-specific syntax | Retain the successful invocation without appending file paths |
| Opaque command, Make or compound script | Treat the configured command as an indivisible operation unless a supported adapter understands it | Run unchanged within limits. Mark unknown coverage explicitly |

**Acceptance.** A multi-interpreter fixture selects the environment that imports the checkout and runs the intended tests. A project launcher works without pytest installed. An already scoped target executes once. Missing mandatory prerequisites yield a specific setup outcome before inference. A runnable baseline with known product failures can proceed. No network installation is attempted.

## 6. Phase 2 — Make every verification result explainable

Replace separate verdict logic in [hooks](src/repopilot/tools/hooks.py#L273) and [the agent loop](src/repopilot/orchestrator/agent_loop.py#L600) with one execution and comparison service. Hooks provide fast feedback. VERIFY independently evaluates release criteria.

1. Capture the baseline against the untouched base using the selected plan. Record collected and executed tests, skips, failures, collection issues, timeout and parse confidence. Use structured runner output when available. Keep a bounded raw excerpt for unexplained errors.
2. Identify a failure by test ID, execution phase, exception class, normalized message and relevant project frame. Normalize variable paths, timestamps and addresses while retaining meaningful values. A previously failing ID with a different cause is a changed failure requiring review.
3. Compare like scopes. If a hook selects a subset, obtain the matching base subset or explicitly mark comparison unavailable. Cache by base, image, plan and scope. Preserve a working scoped command. Never extend arbitrary shell text with guessed filenames.
4. Derive acceptance checks from the visible issue and repository contract. Require a direct symptom check and, where the change affects a boundary, a nearby preservation case. Document any untestable expectation. Keep diagnostic checks in isolated scratch space. Hidden tests and gold patches remain exclusive to scoring.
5. Make every required check affirmative before completion. An optional missing linter is skipped. A missing required tool blocks verification. Existing unrelated baseline failures can be accepted only when the comparable scope and causes are unchanged, required behavior checks pass and affected coverage is intact.

| Observation | Recorded outcome | Next action |
|---|---|---|
| New or changed application failure | Regression | Return to PATCH with the discriminating evidence if retry budget permits |
| Previously failing test with identical cause and scope | Known failure | Show it in the result. Do not mask an affected acceptance check |
| Missing imports, invalid runner or changed runtime | Suspected setup fault | Compare with the untouched base. If confirmed, recover once and rebuild dependent evidence |
| Empty selection, exit 5 for pytest, collection loss, incomplete output or unknown runner semantics | Inconclusive | Correct selection or gather missing evidence. Never infer success from silence |
| Timeout or transient sandbox error | Interrupted check | Retry once only if the failure is plausibly transient and time remains |
| Required checks pass with valid evidence | Eligible for clean verification | Advance the candidate to phase 4’s final check |

**Recovery rule.** When the same check fails only on the candidate, investigate the change before replacing the environment. A changed runtime requires a new baseline and replay of the accepted example on the base. Preserve the candidate separately. A repeated setup fault ends with an explicit blocked outcome and consumes no further implementation retries.

**Acceptance.** Synthetic cases distinguish unchanged failures from changed causes, collected zero tests from passing tests, skipped lint from successful lint, a broken runner from a product bug and an unrelated scratch crash from a valid symptom. A failed hook cannot permanently veto a later independently verified revision.

## 7. Phase 3 — Enforce state responsibilities and reuse evidence

[The current router](src/repopilot/tools/router.py#L276) watches workspace changes, while [the current gate](src/repopilot/orchestrator/agent_loop.py#L526) recognizes certain command strings only during REPRODUCE. Replace this split with one capability policy used by tool registration, dispatch, sandbox permissions and prompt generation. A state change takes effect before executing any subsequent action. Reject stale calls from a multi-tool response with a recorded reason.

| State | Permitted work | Exit condition |
|---|---|---|
| INIT | Harness provisions, preflights and records the base | A usable plan and a classified baseline exist |
| EXPLORE | Search symbols, inspect files and retrieve evidence. An issue execution request enters REPRODUCE atomically | A candidate location or executable example, the expected behavior and a concrete question |
| REPRODUCE | Run existing tests or isolated scratch examples against the base. Inspect relevant source | Confirmed issue-specific mismatch, or an explicit missing fact for EXPLORE |
| PATCH | Make scoped reversible source edits, run focused experiments and inspect evidence | A candidate ready for VERIFY, or a specific question requiring a bounded return |
| VERIFY | Harness applies and evaluates the frozen candidate in isolation | Verified, recoverable failure or classified stop |
| COMPLETE / FAILED | Persist artifacts and release resources | Terminal. No further model calls |

### Execution boundaries

- Offer typed inspection, issue execution, scratch editing, candidate editing and check tools. Replace unrestricted model shell access in v2 EXPLORE with inspection operations. Treat arbitrary Python or project execution as execution even if it leaves no files behind. Keep supported runtime diagnostics available through the harness.
- Keep the base checkout read-only to the execution user, including parent directories and Git metadata. Give tests isolated writable cache and temporary directories. Use a separate disposable copy for runners that require generated files inside the tree. Ensure generated files cannot change the canonical base or candidate.
- Route source mutations through validated edit operations during PATCH. Check path containment, symlinks, protected paths and expected content hashes. Run free-form diagnostic code against an isolated copy where its writes cannot become source edits. Preserve existing policy enforcement as a second check. A command-string filter alone cannot enforce a read-only workspace.
- Apply the same permissions after every backward transition. Make the active revision visible in the prompt. A retry cannot inherit edit privileges from the previous state.

### Reproduction protocol

1. Accept a proposed example, including a previous probe by ID, and the claimed symptom. When requested from EXPLORE, transition and execute in the same turn. A successful early example should never require the model to rewrite it just to cross the gate.
2. Preserve the original issue conditions and capture the files, inputs, working directory, invocation, relevant environment and output. Store diagnostics as separate variants. Changes such as forcing a backend must be explicit and cannot silently replace the reference case.
3. Confirm the intended path actually ran. Use observable criteria such as an expected exception at the relevant operation, a failed value comparison or an output invariant. For an issue about error rendering, the underlying program may still fail after the fix. Judge the rendered behavior separately from the subprocess exit.
4. Independently replay the case against the pristine base. Distinguish an unrelated crash, syntax failure, absent dependency, timeout, skipped code path and inconsistent repeat from the target symptom. Allow import-related defects when the environment is independently healthy and the reported symptom matches.
5. Freeze the accepted case outside the model-writable workspace. Reuse it for the candidate. Any modification creates a version that must qualify again on the base. Do not allow a weakened assertion to inherit earlier evidence. End as unconfirmed or inconclusive if the issue cannot be established within limits.

**Acceptance.** An early probe is reused with its exact inputs. A changed probe must requalify. A script that exits nonzero for the wrong reason cannot unlock source edits. A valid symptom embedded in an expected failing subprocess can qualify. Protected source writes through shell, aliases, replacement paths and stale calls fail safely.

## 8. Phase 4 — Verify the exact patch that leaves the sandbox

[The existing reporter](src/repopilot/telemetry/reporter.py#L201) stages the workspace and filters known scratch paths. Replace that role in v2 with a candidate builder. The reporter should serialize a chosen artifact without regenerating it.

1. Establish a base identity from the original revision or the sandbox’s committed snapshot for non-Git inputs. Record preexisting differences, generated files and setup side effects separately. If setup changes tracked source unexpectedly, stop and resolve the mismatch before allowing edits.
2. Track the originating action and purpose for every changed path. Include intentional new modules, deletions and renames. Exclude scratch outputs by provenance. Reject protected changes and unexplained differences until reconciled. Avoid blanket exclusions based on common names such as `reproduce.py`.
3. Checkpoint after coherent edits. Keep a bounded number of candidate diffs plus the best eligible candidate. Rank by independently verified status, confirmed symptom improvement, no known new regressions, applicable check coverage and then smaller scope. Never promote a known regression over a candidate with stronger evidence. If none qualifies, retain diagnostic artifacts with their failure status.
4. Materialize one canonical diff, freeze its digest and apply it to a new container built from the same base and image. Recreate trusted setup, confirm the runtime fingerprint, check the applied file manifest and then replay the accepted reproduction, required checks and comparable suite. Run the final audit before granting COMPLETE. Reject any unexplained source drift during checks.
5. Persist the same diff bytes to the patch artifact and benchmark prediction. Compare the digest after JSON decoding. A subsequent edit, audit revert or environment change invalidates the matching verdict. On the next attempt, verify the replacement from a clean base.
6. On a normal step or token stop, allow a bounded final check of a saved candidate without new model calls. Keep the original stop reason and a separate post-stop verdict. On user cancellation, persist the latest safe checkpoint and clean up without launching further work. On forced termination, classify the journal as incomplete on next inspection.

**Outcome contract**

| Condition | RepoPilot result | Export and grading |
|---|---|---|
| Nonempty intentional candidate passes all required clean checks during normal execution | COMPLETE and locally verified | Export the exact verified bytes |
| Eligible candidate exists but a budget, provider or verification failure ended execution | FAILED with specific reason and any independent final-check verdict | Retain clearly labeled candidate. Apply the same predeclared benchmark submission rule across versions |
| No intentional candidate or integrity violation | FAILED with reason | Preserve diagnostics. Emit an empty benchmark prediction when required, never an unsafe patch |
| Official grading disagrees with internal evidence | Preserve both results | Record graded tests, scorer status and any contradiction with raw logs |

Keep `ExecutionTrace.resolved` and `TaskResult.agent_verified` as legacy-compatible local indicators of normal verified completion. Keep `TaskResult.resolved` tied to the official report. Add explicit fields for check verdict, completion reason, candidate hash and scoring status. Distinguish no evaluation, skipped empty prediction, evaluator error and graded failure. Preserve the official score even when raw logs suggest a different diagnosis.

**Acceptance.** An isolated fixture copies scratch code into the checkout and also creates a legitimate new module. The candidate includes only the intended source changes. A dirty-tree-only success, empty patch, stale digest or failed clean application cannot become COMPLETE. A post-stop pass cannot erase the original stop reason. Cleanup covers all containers even during exceptions.

## 9. Phase 5 — Replace replayed history with retrievable state notes

[Current prompt assembly](src/repopilot/orchestrator/agent_loop.py#L421) resends the issue, map and masked history. [Current masking](src/repopilot/context/compaction.py#L330) can retain long commands and reduce an important result to its exit code. Preserve the forensic trace while reducing what enters the next request.

### What each state passes forward

| Owner | Persisted facts | Short interpretation |
|---|---|---|
| INIT | Plan ID, runnable commands, baseline scope and health | Constraints and unavailable capabilities |
| EXPLORE | Relevant symbols, paths, source ranges and evidence IDs | Candidate explanation and the next discriminating question |
| REPRODUCE | Approved case ID, actual versus expected result, base fingerprint | Conditions that must remain stable |
| PATCH | Diff ID, touched paths, observations before and after, check results | What changed, rejected alternatives and remaining uncertainty |
| VERIFY | Exact candidate ID, comparable failures, coverage and verdict | Required correction or reason for stopping |

- Populate facts from tool results. Let the model supply short interpretation fields as part of normal actions or transition signals. Avoid an extra summarization request per state. Accept only references that exist and belong to this run. Represent uncertainty explicitly and rebuild a minimal record from observed facts when the proposed note is invalid.
- Each new state starts with the issue, safety constraints, allowed tools, current plan, remaining budget, applicable handoff and a bounded set of exact excerpts. Keep raw prior tool messages outside the default prompt. Keep recent dialogue within the current state as complete assistant/tool exchanges. Never send orphaned tool results after compaction.
- Store immutable evidence IDs with content hashes, source location, revision and observation type. Retrieve a narrow range on demand. A changed file invalidates cached current-source excerpts. Preserve the old version as historical context. Keep separate notes for base and candidate when backtracking.
- Reuse [the AST index](src/repopilot/context/repo_map.py#L188) and rank exact issue names, traceback paths, symbol matches, nearby callers and relevant tests before generic symbol count. Prefer short excerpts over entire dense files. Use deterministic tie-breaking, provide lexical fallback for parse failures and omit the broad map after localization. Do not rank using hidden or gold files.
- Record estimated token use by instructions, issue, map, notes, retrieved snippets, history and tools. Keep evidence outside the prompt recoverable within per-run storage limits. Limit output size, mark truncation and retain the error location and relevant comparison values.

**Acceptance.** A long command from the previous state is absent from the normal next prompt, while its result can be retrieved by ID. A stale excerpt cannot be presented as current code. A fixture containing a large unrelated module and a small issue-matching module ranks the latter first. With the same input evidence and policy, context selection is reproducible. Measure retrieval overhead and missed facts alongside token reduction.

## 10. Phase 6 — Decide when to advance and when to stop

### Progress policy

The [existing stagnation detector](src/repopilot/orchestrator/state_machine.py#L279) sees repeated verification errors. Add a separate progress evaluation throughout EXPLORE, REPRODUCE and PATCH. Preserve the verification error detector for its existing purpose.

1. Record the current question, candidate location, expected observation and evidence that would disprove the hypothesis. After a tool batch, compare its results with previously observed ranges, normalized outcomes, active candidate digest and confirmed or rejected hypotheses.
2. A new command string or a successful exit alone does not count as progress. New relevant evidence, a discriminating negative result, a new candidate with an explicit prediction or a resolved check does. Track repeated equivalent probes even when names or temporary paths change. A new irrelevant file or a changed comment cannot reset the intervention indefinitely.
3. When there is an executable example or a plausible location and a testable mismatch, offer the next experiment immediately. When the gate is satisfied, encourage a minimal reversible edit or a specific explanation of what evidence is still missing. Never force a blind edit to improve the first-edit metric.
4. At the first stall threshold, include a checkpoint in the next ordinary prompt. Require a choice among a discriminating experiment, a reversible edit or a focused return. At a second unchanged checkpoint, use an available bounded return or stop with the unresolved question. Do not repeatedly ask the same question.
5. Track step, token, elapsed-time, transport retry, verification retry, environment recovery and backward-transition counters separately. No state transition resets the global counters.

### Backward transitions

| Trigger | Route | Constraint |
|---|---|---|
| Missing source fact during reproduction | REPRODUCE → EXPLORE → REPRODUCE | Carry a question and return target. Reuse the original example |
| Missing source fact after editing | PATCH → EXPLORE → PATCH | Save the candidate. Read the labeled revision. Direct return requires valid base evidence and an active return ticket |
| Reproduction no longer distinguishes the defect | PATCH → REPRODUCE | Requalify any replacement on the unedited base before restoring edit privileges |
| Candidate regression | VERIFY → PATCH | Consume one verification retry. Provide only relevant failing evidence |
| Confirmed runtime drift | Pause the current state for harness-controlled recovery | Rebuild the plan and base checks once. Never reinitialize over the working candidate |

On every return, record the originating state, evidence IDs, missing fact, remaining allowance and resume location. Reject identical returns with unchanged evidence. The direct return to PATCH must never create an initial EXPLORE-to-PATCH bypass.

### Budget admission

- Build the actual proposed messages and tool schemas first. Estimate request tokens using a compatible counter when available, otherwise a conservative local estimate calibrated against provider-reported usage. Include a safety margin, expected completion and remaining work. Record the estimation error.
- Before dispatch, compare the forecast with the remaining model context, per-call target, total tokens, steps and deadline. If necessary, remove superseded dialogue, reduce excerpts and rerank retrieval. Retain the issue, hard rules, necessary evidence, valid tool exchanges and current objective. Do not silently truncate mandatory content.
- During early investigation preserve a reserve for the first edit, validation and a possible correction. Release that reserve as work enters those phases. Estimate the minimum remaining cycle from recent calls and make the reserve shrink as required actions complete. If the normal request is still unaffordable, allow only a smaller safe action or begin bounded finalization.
- Apply a per-request completion limit through [the provider client](src/repopilot/llm/client.py#L262), preserving the provider-specific field. Use the same final payload for estimation, trace hashing and dispatch. Reconcile reported usage before further inference. Record unknown usage conservatively and stop if affordability cannot be established. A forecast reduces overruns but cannot guarantee exact provider billing.
- Keep deterministic command time separate from model steps. Bound total elapsed time, including retry delays and final checks. Mark HTTP 402 as a provider interruption and stop further paid dispatch for the affected campaign until explicitly resumed. Bound transient retries by the run deadline. Never transparently restart a paid task.

### Proposed initial tuning values

These are reviewable starting points for offline calibration. They do not change the existing configuration or claim that the thresholds are optimal.

| Control | Initial proposal | Safeguard |
|---|---|---|
| Runtime discovery | At most four distinct candidates, 60 seconds total for probes | Full baseline execution has its own command timeout |
| Progress checkpoint | Three consecutive model turns without decision-relevant evidence | Evaluate the full tool batch and allow one distinct experiment before escalation |
| Backtracking | At most two focused returns per run, up to three model calls each | Existing global caps still win. No duplicate return without new evidence |
| Setup recovery | One confirmed recovery per run | A changed plan invalidates dependent checks |
| Early budget reserve | Larger of 20% of total steps and tokens, calculated independently, or forecast minimal remaining work | Advisory intervention during exploration. Release for actual editing and checking. Handle very small budgets explicitly |
| Prompt management | Use the configured per-step target and a provisional 10% estimation margin | Measure provider error. Keep context window and completion cap separate |
| Final checks | Reserve one bounded clean verification within the run deadline | If time is insufficient, label verification incomplete |

The [general defaults](configs/default_harness.yaml) are 40 steps and 200,000 tokens. The [Kimi experiment configuration](configs/vercel_flask_kimi.yaml) uses 80 and 1,000,000. Exercise both. Avoid hard-coding either experiment budget into the controller.

**Acceptance.** Replaying the Pytest usage series flags risk before call 73. Repeated Matplotlib-style checks without a candidate cause a PATCH intervention despite remaining tokens. A new useful observation prevents a false stall. No path allows unbounded returns. An unaffordable request is reduced or declined before dispatch. Tiny budgets terminate explicitly without a loop.

## 11. Phase 7 — Validate and release within the available quota

All validation below is future work. Proceed in order so defects in the harness are found before spending provider credit.

### A. Engineering checks without paid inference

| Layer | Extend or add | Mandatory cases |
|---|---|---|
| Configuration and reporting | `tests/test_models.py`, `test_cli.py`, `test_benchmark.py`, `tests/telemetry/` | Legacy compatibility, effective policy selection, unique artifact paths, redaction, interrupted attempts, skipped grading and score disagreements |
| Environment and checks | `tests/orchestrator/test_environment.py`, new runner and verification tests, `tests/tools/test_hooks.py` | Competing interpreters, failed pins, custom runner, nonzero red baseline, duplicate selectors, changed cause under the same ID, zero collection |
| State and evidence | `tests/orchestrator/test_state_machine.py`, `test_agent_loop.py`, `tests/tools/test_router.py`, `tests/sandbox/` | False reproduction, mutated case, guarded returns, simultaneous tool calls, shell write isolation and runtime recovery |
| Candidates and cleanup | New candidate tests, `tests/telemetry/test_reporter.py`, `tests/integration/test_end_to_end.py` | Legitimate new file, stray diagnostic, protected edit, dirty-only pass, clean apply failure, interruption and resource cleanup |
| Context and budget | `tests/context/`, `tests/orchestrator/test_budget.py`, new progress tests, `tests/llm/test_client.py` | Retrieval, compaction integrity, oversized inputs, repeated probes, tiny and normal caps, provider usage drift, missing usage, 402 and bounded retries |

Reuse [ScriptedLLM](tests/_support.py) and the [Docker integration fixture](tests/integration/test_end_to_end.py). Run real policies and sandbox operations with scripted model responses. Include a complete local solve and a benchmark-style image with the checkout already present. Exercise two concurrent tasks to detect shared state, stale caches or output collisions. Verify that no credentials or hidden evaluation material enter model-visible evidence.

For each phase, follow the [existing quality gates](IMPLEMENTATION_PLAN.md#19-regression-testing-strategy). Run targeted checks, the non-integration regression suite, Ruff and coverage. Run Docker-dependent scenarios for every sandbox or execution change before release. Retain the existing 80% line coverage target and explicit assertions for every critical failure route. A skipped Docker suite leaves the release gate open.

### B. Historical replay and deterministic regression checks

| Known task | Offline exercise | Limitation |
|---|---|---|
| Flask | Reconstruct the visible versus graded expectation conflict. Use a synthetic same-ID changed-cause case to exercise the comparator | Original baseline lacks every failure signature. Do not invent missing causes |
| Django | Feed the recorded scoped invocation to the adapter and compare the resulting selection | A replay cannot prove the model would have skipped its extra commands |
| Xarray | Exercise preflight and clean application of the saved source change with the stray file excluded in a disposable copy | Preserve the original submission. A project-wide suite may still have unrelated failures |
| Pytest | Replay step usage to identify the first budget intervention. Compare candidate behavior on both sides of a statement boundary | A hypothetical earlier intervention cannot establish a different model choice |
| Matplotlib | Preserve the initial example, classify the altered variant, and replay repeated reads and diagnostics through the progress policy | No historical patch exists to verify. A new solution requires a new run |

Replay traces as data. Do not execute arbitrary saved shell strings. Use reviewed fixtures in isolated sandboxes for checks that require execution. Preserve missing data as unknown. Historical traces contain only some initial payloads and do not include every later prompt. Report projected prompt cost separately from measured usage.

### C. Prospective evaluation after review

1. Freeze the candidate revision, controller settings, allowed quota, task selection and stopping rules. Start with one opt-in full run after an inference-free preflight. Inspect its artifact integrity, estimate errors, elapsed time and verification path before expanding.
2. Use familiar tasks to check engineering regressions when affordable. Hold out fresh Python issues spanning repository sizes, runtime setups, runners and behavioral complexity. Never tune on the held-out results and present them as untouched evidence.
3. Prefer one legacy-full and one revised-full run per fresh task with the same image digest, base revision, provider/model, temperature, time and resource caps, scoring method and patch submission policy. Alternate run order. Use one worker initially to control quota. If only one run per task is affordable, report revised-full operational results and leave comparative superiority undecided.
4. Record all launches and interruptions. A provider failure remains an availability outcome. Exclude incomplete pairs from the paired performance comparison and disclose their count. A solver setup failure or a budget stop remains a product outcome. Never rerun only failures and then replace the earlier results.
5. Extend the existing comparison format with revision, phase calls and tokens, time to evidence, budget at first edit, repeated diagnostics, recovery attempts, patch integrity, internal verdict and scorer status. Record interrupted attempts alongside completed runs. Include deterministic runtime and clean verification overhead.

| Decision metric | Calculation or interpretation |
|---|---|
| Primary effectiveness | Paired official wins, losses, both solved and neither solved. Give raw counts and denominators |
| Reliability | Setup blocks, provider interruptions, empty predictions and unverified candidates per launch, reported separately |
| Verification quality | Internal acceptance versus official verdict for graded patches. Review disagreements against visible requirements. Keep skipped cases separate |
| Efficiency | Median calls, tokens and elapsed time on jointly solved tasks. Also report total tokens across attempts divided by official resolutions, undefined when zero |
| Progress and context | First symptom, first source edit, first passing candidate, remaining budget, retrieval frequency, evidence loss and actual prompt tokens by phase |
| Integrity | Unintended files, protected changes, digest mismatches and unverifiable clean applications |

### D. Release, stop and rollback rules

**Block release** on any confirmed protected-file escape, secret exposure, hidden-test leakage, incorrect verified status in a deterministic fixture, mismatched exported bytes, loss of historical artifacts or unbounded retries. All mandatory fixtures must pass. No required check may be reported as a pass when skipped.

**Keep v2 opt-in** while evidence is incomplete. For a default-change proposal, require a predeclared fresh paired cohort, no unresolved integrity or correctness regressions, and a clear improvement in paired resolutions or an equal observed resolution count with lower cost and no deterioration in verification quality. Publish the denominator, losses and uncertainty. A small pilot demonstrates feasibility only. Set the minimum cohort size and acceptable cost and latency limits against available quota before the first fresh comparison.

**Rollback** by selecting the legacy revision for subsequent runs. Stop new v2 dispatches on a release-blocking incident. Retain the failed attempt, manifest and diagnostic record. Do not switch policy mid-run or overwrite earlier predictions. After correcting the defect, replay the failing fixture, repeat the affected integration gate and issue a new revision identifier.

**Resume ablations** after the revised full workflow is stable. First standardize reliable setup, artifact integrity and outcome accounting across the new comparison cohort. Then explicitly vary the component under study. A change to the shared harness requires a new cohort label. Keep all original full, governance, context-only and baseline results intact.

## 12. Review checklist

- [ ] Keep the first revision opt-in and retain the four current profiles as the historical reference.
- [ ] Approve one execution plan across all states, with explicit blocked and inconclusive outcomes.
- [ ] Approve restricted inspection before editing and replayable, versioned reproduction evidence.
- [ ] Approve independent verification of the exact candidate and separate reporting of post-stop checks.
- [ ] Review the provisional reserve, intervention and backtracking limits in phase 6.
- [ ] Review the offline release gates before deciding the size and budget of a fresh paired campaign.

The first implementation change after approval would establish revision selection, trace compatibility and the frozen reference manifest. No model run is required for that change.
