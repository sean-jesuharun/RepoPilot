# RepoPilot V3 implementation plan

**Status — proposed for review.** This document specifies future work only. The baseline is the current v2.6 full profile with simple verification. Existing experiments are read-only.

## 1. Decision and scope

Help the model keep track of its investigation, recover from errors and try a fix when it has a testable idea. Keep technical judgment with the model. Keep execution, permissions, budgets, evidence integrity and verification with RepoPilot.

The first V3 release should answer one question. **Can the same model solve more real issues under the same budget when RepoPilot makes earlier evidence and the next decision easier to see?** Fewer calls alone do not count as success.

| Improvement | Current difficulty | Proposed change | Observable result |
| --- | --- | --- | --- |
| Memory | Useful observations disappear from the short history | Carry forward a compact, attributed working note | Earlier evidence and open questions survive a handoff |
| Awareness | Slightly different reads can look like progress | Show recent activity and previously returned ranges | Fewer repeated reads before a useful action |
| Reproduction | A wrong result may have no natural exception message | Accept an ordinary assertion without duplicating its message | More independently confirmed reproductions |
| Feedback | A rejection can leave the model guessing what to change | Return the observed failure and one practical recovery option | Fewer repeats of the same rejection |
| Action | PATCH can become another long investigation | Connect the current hypothesis to a testable next action or a missing fact | More candidate source changes followed by a check |

No additional model, reviewer, inference pass, planning state, autonomous edit, vector database, new verification mode or task-specific rule. No requirement to expose private reasoning. A short factual note or proposed experiment is enough.

### Evidence and limits

- On Matplotlib 23299, DeepSeek spent 43 calls exploring. MiniMax M2.5 repeated the same reproduction formatting failure in two runs. Flint and MiniMax M3.1 Flash also failed to qualify a reproduction. These are different points of failure.
- Codex Max qualified the example on call 6 with 80 steps and call 7 with 16. Both runs spent the next eight calls inspecting code. The longer run produced only a scratchpad. Neither attempted a source edit. A smaller budget changed the opening without producing a fix.
- Astra tried a fix, used a failing check to revise it and passed official grading. It used v2.5 and Codex CLI. It is a useful example of recovery, not a controlled comparison with v2.6 through Vercel. MiniMax M2.5 also passed Django 11099 under v2.6.
- The traces establish actions and outcomes. They cannot tell us whether a model forgot evidence, misunderstood it or deliberately wanted more. Memory and guidance are hypotheses to test. Verification did not reject a working source fix in the failed Matplotlib runs.

Use the [experiment guide](../guides/benchmarks.md) to locate preserved runs. Do not require local, ignored results to build or test V3.

### What the open-model runs change

The Matplotlib runs below reached no implementation attempt. Model calls and tool invocations are different units. Annotation counts cover the optional investigation fields in recorded tool arguments. They do not measure internal reasoning.

| Route | Observed calls and tools | First question to test |
| --- | --- | --- |
| MiniMax M2.5, two runs | Seven calls per run. All 14 examples failed the error declaration check. Both runs used a dynamic assertion message. | Can the model submit a valid example or correct its first rejection? |
| Flint v1.1 | 54 calls, six example attempts. Three declaration failures. Other attempts did not demonstrate the declared defect. | Does feedback distinguish an invalid declaration from an example that ran without the intended failure? |
| DeepSeek V4.1 Flash 1214 | 43 calls, 64 reads, 19 searches and no example attempt. | Does the model try an example while still free to investigate? |
| MiniMax M3.1 Flash | 78 calls, 87 reads, 39 searches and one rejected example. | Does it act on the rejection or return to undirected reading? |

DeepSeek and both MiniMax routes supplied no optional investigation annotations in these runs. Flint supplied two hypotheses and two next actions. Factual recall must therefore work with **zero annotations**. More elaborate model-written memory has the weakest direct evidence. Missing annotations alone do not prove forgetting.

**Delivery priority** follows the strength of the evidence. Start with the reproduction interface and feedback. Then show recent activity and offer a next step. Finally evaluate longer-lived memory. Build the minimal shared record once in phase 0. Do not wait for a memory redesign to test the first two changes.

## 2. Boundaries to enforce in review

| RepoPilot may calculate or enforce | The model decides |
| --- | --- |
| Which file ranges were actually returned on this revision | Whether another look is worthwhile |
| Which tools succeeded, failed or were blocked | What the failure means for its hypothesis |
| Whether the same example failed as declared on independent bases | Whether the example captures the reported symptom |
| Whether an edit exists and whether the frozen example passed | Which change to attempt, revise or abandon |
| Time, tokens, steps, sandbox, protected paths and existing verification checks | Whether it needs more technical evidence before acting |

**One design test for every proposed rule:** would two competent engineers ever reasonably disagree about the answer? If so, present the facts and leave the choice open. Do not encode the answer as a transition, score, rejection or hidden tool restriction.

For example, reading a file again after a failed check can be exactly right. Show the previous range and the check failure. Never infer that five reads imply sufficient knowledge or that ten calls justify forcing an edit.

Preserve the current state machine and normal transition conditions, including qualification, focused returns, replacement limits, candidate integrity and clean final verification. Do not weaken a safeguard to make a benchmark pass. Keep the existing idle controls in the first pilot. Evaluate any relaxation separately, as described in section 6.

## 3. Integration design

### One opt-in path

- Add a single proposed configuration field `investigation_mode` with values `classic` (default) and `guided`. Use the existing v2 execution engine. Label the guided combination **V3** in manifests and reports while recording the underlying engine separately. Do not pass a new revision string through code that currently treats anything except `v2` as legacy.
- Initially allow guided mode only for the full profile with simple verification. Reject unsupported explicit combinations before allocating a container or calling a provider. Legacy, v2 classic and contextual verification continue unchanged. Omit the default field from classic serialized configurations so existing hashes and replay inputs remain stable.
- Record mode, guidance format version and reproduction schema version with the effective configuration. Ensure output identity, resume checks and comparison grouping distinguish classic from guided. Never resume one as the other. Use a new run directory per attempt, including retries.
- Use one switch for rollback. Develop the following phases sequentially on a branch. Test incomplete stages through fixtures, without shipping five independent runtime switches. Keep guided mode opt-in until the release decision.

### One flow per existing model call

1. Record each executed tool's actual outcome through the existing dispatcher and notebook. Bind it to the call ID, originating state, revision, runtime fingerprint and example identity where applicable. Preserve the difference between a failed operation and a successful read.
2. Derive a small view from bounded, run-local observations. Use plain functions and typed values in the existing context layer. Only add a small presentation module if needed. It must have no access to execution, transition, tool authorization or verification methods.
3. Render one bounded investigation section into the existing prompt. Use the same view for both adapters. Put untrusted excerpts and model notes in clearly labelled data fields, separate from trusted instructions. Do not elevate free-form text into system instructions.
4. Apply the normal admission calculation to the actual serialized request including tool schemas. Record what was included after trimming. The model chooses the next allowed tool.
5. Execute through the existing router. The view never executes a tool, mutates a candidate, qualifies an example or declares success.

**Implementation map** — paths below are relative to `src/repopilot/`.

| Existing component | Planned responsibility |
| --- | --- |
| `models.py`, configuration loading, CLI and `benchmark.py` | Validation, mode identity, output isolation and reporting |
| `context/notes.py` | Bounded evidence, annotations, excerpts and retrieval |
| `orchestrator/agent_loop.py` | Wire the view into existing tool selection, dispatch, handoffs and prompt construction |
| `orchestrator/progress.py` | Separate advisory activity from hard resource admission |
| `verification/common/examples.py` | Normalize the simpler input into the existing immutable Example |
| Tool router, LLM adapters and telemetry | Preserve tool IDs, schema parity, redaction and auditable outcomes |

### Size, trust and lifecycle

- Reuse the notebook's bounded storage and three recent assistant turns. Start with a **2,000-character total** for the new combined note, activity and action section, replacing overlapping summaries and reminders. This is a presentation cap. Keep issue text, state instructions, runtime, frozen case, budget, governance and verification feedback outside it.
- Retain a rolling window of at most 12 completed tool outcomes for activity. Store IDs and small typed facts, never another transcript. Keep existing 180-character limits on optional annotations. These are storage limits only. Never use them to decide readiness.
- Under context pressure, shorten excerpts, then drop optional activity and annotations before dropping recent exchanges. Preserve complete assistant/tool pairs and the latest actionable failure when available. Recompute the existing payload estimate and completion cap on every rebuild. Never bypass the minimum completion, token reserve or deadline. Do not duplicate the section when the repository map is dropped.
- Keep the notebook scoped to a single attempt. On state change, keep relevant note references even when raw history is cut. On candidate change, old source is historical. On example replacement, clear old case-specific advice and mark old results historical. On runtime mismatch follow existing setup protections. Independent replicas must not inherit or mutate the live investigation.
- Use existing redaction before storage, rendering and tracing. Escape control characters and delimiters, bound paths and excerpts, and treat tool output, repository text and annotations as untrusted. Never include credentials, hidden evaluation data or secret-bearing environment values. Do not log private reasoning.
- Missing or evicted observations must be labelled unavailable or omitted. If the optional renderer fails, emit a sanitized diagnostic and proceed with the ordinary safe prompt for that call. Never fall back around authorization, admission, qualification or verification errors. Invalid guided configuration fails early.

## 4. Implementation sequence and gates

Finish the tests and review for each phase before starting the next. Each phase should be independently reviewable and leave classic behaviour intact.

### Phase 0 — Freeze the comparison and add the opt-in boundary

1. Capture the baseline commit and working-tree fingerprint, task revisions, model route, configuration hashes, Docker images and test commands. Inventory previous result files with SHA-256 outside the protected result sets. Use disposable output roots.
2. Add small synthetic fixtures for a repeated read, a failed assertion declaration, a legitimate reread, a successful repair and an empty candidate. Capture normalized classic requests and tool sets at each state. Use scripted model replies, never a paid call in CI.
3. Implement configuration validation, manifest labelling and report separation first. Confirm the actual model request is unchanged in classic mode. Keep V3 unavailable for release until all phases pass.
4. Define one read-only projection from existing notebook, tool-result and candidate data. It must work when every optional annotation is absent. Include tool and outcome, returned location or requested symbol when known, evidence ID, revision, current example status and changed paths. Record failure status for attempts without evidence. Do not copy raw output, infer the purpose of a read or create a second source of truth. Reuse this projection in phases 2 through 5.

**Gate:** old configurations load and serialize unchanged, old traces remain readable, invalid combinations fail before execution, and two attempts cannot overwrite or resume each other. Record any existing test failures before attributing them to V3.

### Phase 1 — Simplify reproduction without weakening qualification

**Current behaviour.** The model supplies a Python script and the exact last traceback line. An incorrect return value often has no exception until the model writes an assertion. Typing the same message twice creates an avoidable mismatch.

1. For guided `run_example` and `replace_example`, keep `script` required and make `expected_error` optional. Keep the explicit form for existing clients, multi-condition scripts and non-assertion errors. Do not change `check_example`. Build guided tool definitions by copying the existing definitions, never by mutating shared globals.
2. If the field is **absent**, accept the shortcut only for a final top-level Python assertion with a distinctive, single-line literal string message. Reject ambiguous reuse of that message on other assertions. Derive the exact expected line from that literal before execution. Use Python's syntax tree, not source rewriting, execution, traceback guessing or model inference. Apply existing script size limits before parsing. For unsupported shapes, ask for the explicit form. If an explicit field is supplied, validate it as supplied. Never silently replace malformed input.
3. Normalize into the same immutable `Example(script, expected_error, plan)`. Preserve project import and call checks, excluded setup errors, checkout loading, runtime fingerprint, exact failure matching, independent base confirmation, frozen identity and candidate replay. Do not rewrite the submitted script or take the observed failure as the expected one.
4. Keep replacement permissions, allowed attempts, candidate handling and state transitions consistent with the current flow. Validate shortcut input before any destructive replacement mutation. A malformed shortcut must not discard a previously qualified case. Count attempted calls against normal budgets. Keep repair and contextual-mode contracts unchanged.
5. Validate provider schemas in both adapters, including absent versus null fields. When an adapter requires a nullable transport representation, normalize its documented absence sentinel at the adapter boundary only. Do not broaden the core validator.

**Teach the shortcut at the point of use.** Put one compact example in both guided tool descriptions. For a wrong value, finish with a fixed message such as `assert actual == expected, "Unexpected result"` and omit `expected_error`. Explain that printing a value alone does not fail the check. Retain the explicit form for an exact known exception. Avoid a mandatory extra parameter or another reproduction tool.

**Why omission alone is insufficient.** MiniMax repeatedly used `assert before == after, '\n' + before + '\n' + after`. The final message depends on runtime values. The shortcut cannot predict it. Keep the existing condition intact and show how to replace only the message with a literal. Never evaluate dynamic expressions to derive an expected failure. Never change the user's script automatically. If the explicit declaration is valid, use the existing path even for dynamic messages.

**Example submission** — illustrative project API only.

```python
from project import render_label

assert render_label("hello") == "hello", "ordinary label changed"
assert render_label("") == "", "empty label changed"
```

The expected base failure is `AssertionError: empty label changed`. A failure of the first assertion, an import failure, an unexpected pass or a different failure on the second base cannot qualify this example. No rule attempts to judge whether a label is the correct issue requirement.

**Gate:** prove explicit and shorthand inputs produce the same case key and replay outcome. Replay the observed dynamic-message shape with a missing or invalid declaration, then a corrected literal assertion. Require safe rejection followed by normal qualification. Cover malformed Python, large scripts, dynamic or missing messages, duplicate messages, multiple checks, wrong failure, no checkout, unstable base, replacement failure, runtime drift and a passing candidate. Run real Docker qualification on a tiny offline fixture before continuing.

### Phase 2 — Make failures actionable

1. At the point where a failure is known, return a short stable reason, one observed fact and one available recovery option. Reuse existing typed outcomes and validation branches. Start with input validation, execution mismatch, unavailable evidence and denied operations. Use a generic fallback for everything else. Do not parse arbitrary traceback prose to infer the technical cause.
2. Keep original success flags, sanitized diagnostics and correlation IDs. Format advice separately in the model-facing tool response. Never append advice to raw stderr used for exact matching, hash it as new evidence of progress or present it as a successful operation.
3. Associate a failure with tool, case and revision. Carry the latest unresolved feedback across a history cut once if it is still applicable. Clear it on a successful retry, superseding case or revision change. Repeated rejection may show the count and previous correction, without branching into a new recovery workflow.
4. Ensure an invalid call in a multi-tool turn receives its own correctly paired result. A tool skipped after a state change must never be reported as executed. For provider schema errors before dispatch, report the actual adapter error separately from a failed project test.

| Observed outcome | Example feedback |
| --- | --- |
| Dynamic assertion message and no valid declaration | “This message depends on runtime values. Keep your check and use a fixed message, for example `assert actual == expected, "Unexpected result"`. Then omit `expected_error`.” |
| Missing usable failure declaration | “End the script with an assertion containing a literal message, or provide the exact expected traceback line.” |
| Base script ran successfully | “The example passed on the original checkout. Check whether it exercises the reported conditions.” |
| A different exception occurred | “The script stopped before the declared failure. Inspect the first failing operation in the returned traceback.” |
| Evidence has been evicted | “That observation is no longer stored. Read the relevant source again if needed.” |
| Protected edit denied | “This path is protected. Inspect the relevant implementation file instead.” |

Use only facts established by the normalizer or runner. For a malformed declaration, show the fixed-message example once in that result. If the syntax tree is unavailable, use the generic input hint. Avoid rules for particular exception strings, package names or error histories. Never advise changing a check just to match the observed traceback.

**Gate:** replay MiniMax's repeated malformed submissions and Flint's mixture of rejected and executed examples. A printed observation, a passing script and a wrong traceback must remain distinguishable from an invalid declaration when the runner can establish that difference. Verify that every known failure has a bounded, accurate response. Unknown failures retain the original diagnostic. Repeating a rejected call cannot bypass restrictions. A corrected call can advance normally. Verify no advice changes frozen case identity, validation, evidence labels or official scoring.

### Phase 3 — Make repeated investigation visible

**Current behaviour.** Progress currently uses output novelty and issue-word overlap. Idle counts can add a reminder, hide investigation tools at four and stop at six. Different overlapping reads can reset the counter. Adding another threshold would compound this problem.

1. Record only successful, attributable reads. Use normalized repository-relative path, revision and actual returned line range. Compare each read with the union of earlier ranges in the bounded window. Show previously covered lines and newly shown lines. If truncation makes coverage uncertain, report only the request or omit coverage. Do not count a failed call as a read.
2. Summarize recent reads, searches, reproduction outcomes, edits and checks. Keep model turns separate from tool calls. Group identical search requests by tool, scope and normalized arguments, excluding annotations and call IDs. Never classify a search as pointless.
3. Leave the existing progress counter, checkpoint, tool availability and termination behaviour unchanged in both arms of the first comparison. Present activity beside the existing reminder without repeating it. Never feed coverage counts, advice text or annotations back into the progress calculation.
4. Trace whether a checkpoint, tool restriction, stagnation stop or hard budget limit actually applied. Distinguish a tool the model never requested from one it could no longer access. See the separate follow-up experiment in section 6.

**Example guidance**

> Recent activity includes three reads of the same file. Lines 100–150 were returned earlier on this revision. No example has been run yet. What fact would another read establish?

**Gate:** test exact, partial, nested and disjoint intervals, truncated output, same file after an edit, failed reads, repeated searches, multiple tools per turn and bounded eviction. For identical scripted outcomes assert the same progress and available tools as classic. High coverage alone cannot hide a tool. Verify looping calls still stop and protected tools stay unavailable.

### Phase 4 — Connect findings to action

Use one short decision prompt in the existing state instructions. Use the actual state and available evidence, without selecting an edit for the model. When a checkpoint or tool failure already offers a concrete next step, omit the optional question to avoid stacking reminders. Keep focused-return instructions and verifier repair requirements authoritative.

| State | Suggested wording |
| --- | --- |
| EXPLORE | “What observation would distinguish your current explanation from another? If you can already demonstrate the symptom, try the example.” |
| REPRODUCE | “Show the expected behaviour on the reported input. If the last example missed it, change the condition that prevented the check.” |
| PATCH before an edit | “The symptom is confirmed. Try a small reversible change if you have a likely cause. Otherwise identify the specific missing fact and investigate it.” |
| PATCH after an edit | “Check the candidate against the frozen example. Use any new failure to decide what to revise.” |

An optional one-line hypothesis can travel with the next ordinary tool call. Never require a separate plan, explanation, scratchpad file or approval. No autonomous source modification, forced tool sequence, automatic submission, or credit for a note file as proof of a fix. The existing verifier remains the only internal completion authority.

**Gate:** exercise a direct solve, an incorrect edit followed by a successful repair, legitimate multi-file exploration, a return for missing evidence, an inconclusive reproduction and an exhausted budget. Ignoring guidance must never add restrictions beyond the existing classic policy. Check that no new inference call or retry is injected. Scripted success tests wiring only.

### Phase 5 — Preserve useful memory

**Current behaviour.** The notebook already accepts optional `hypothesis`, `rejected`, `question` and `next_action` fields. It renders the last three entries per state, and repeating an observation can replace an earlier annotation with empty fields. The agent also cuts history at transitions.

Render the automatic factual record first. Show a prior source location, a recent attempt and outcome, and the current case or changed path if present. Without annotations the model must still know what ran, what failed and where evidence can be retrieved. Never generate a hypothesis on the model's behalf. No new note-writing tool, extra search schema fields or model-generated summaries in the first release.

1. Preserve the latest nonempty model annotations with their evidence IDs. A repeated read without an annotation must not erase an existing one. Replace an annotation only on an explicit update. Give the model a documented way to clear a resolved question, for example an explicitly supplied empty string. Distinguish omitted fields from empty values through both adapters.
2. Reuse the existing optional annotation parameters on source reads and reproduction. Strip metadata before executing repository tools. Avoid a separate mandatory note-writing call. Do not make successful execution depend on optional text.
3. Present the latest supported hypothesis, unanswered question, rejected attempt and next action alongside recent evidence IDs and locations. Fit optional annotations into the remaining space after the factual handoff. Use recency as a fallback. Label hypotheses as unconfirmed and tool outcomes as observations. Do not infer a root cause from keywords.
4. On handoff show the last relevant observation from the previous state and the current candidate or frozen case status. Keep `retrieve_evidence` available under normal state permissions. A retrieved historical result must retain its original identity rather than becoming new evidence about the current candidate.

**Gate:** start with no annotations and verify useful factual handoff, including after prompt trimming when space permits. Repeat with sparse notes. Exercise a discovery followed by more than three turns, a state transition, repeated unannotated reads, explicit correction, eviction, failed lookup, candidate change, replacement and a fresh run. Verify the supporting ID can be retrieved while retained, stale facts are labelled correctly, bounds hold and no model annotation can change a verifier decision.

## 5. Testing and observability

### Test layers

| Layer | Required coverage |
| --- | --- |
| Unit | Extend `tests/context/test_notes.py`, `tests/orchestrator/test_progress.py`, `test_examples.py` and configuration tests. Assert deterministic rendering, bounded growth and no semantic thresholds. |
| Integration | Agent loop, transitions, return/resume, multiple tool calls, replacement, protected paths, admission trimming, timeouts, cancellation, interrupted runs and recovery. |
| Adapter contract | Capture actual normalized requests for Vercel and Codex CLI using local fakes. Check schema, IDs, tool outputs, redaction, prompt ordering and classic request parity. |
| Adversarial | Source comments containing instructions, misleading tool text, embedded secrets, oversized notes, stale evidence, denied edits and malicious assertions. Guidance must never change permissions. |
| Regression | Existing simple and contextual verification, legacy profiles, benchmark summaries, CLI, historical trace readers and replay tests. No migration or rewriting of old artifacts. |
| Docker | Offline reproduction on two bases, candidate check, clean verification, failure cleanup and official scorer smoke test with a controlled fixture. |

After each phase run its focused tests and classic parity checks. Before any live run execute the applicable project checks from the repository root in the project environment.

```sh
python -m pytest tests/context tests/orchestrator -m "not integration"
python -m pytest -m "not integration"
python -m pytest -m integration
python -m ruff check src tests
python -m ruff format --check src tests
```

Record package versions, exit codes, skipped tests and pre-existing failures. Missing Docker coverage is a pending gate. Never report a skipped grader or a scripted reply as a real solve.

### Trace contract

- Reuse existing admission, progress, evidence, tool and state events. Add an optional versioned summary of the **dispatched** guidance with its digest, section sizes, evidence IDs, included or dropped fields, recent counts and active feedback code. Emit once per actual request after admission trimming. Keep provider retries separately identifiable.
- Distinguish tool calls from model turns. Record successful reproduction by confirmation event, edits by actual candidate diff, and checks by candidate hash. Count a documentation-only scratchpad separately in manual review. Do not build a repository-specific classifier for real fixes.
- Preserve the redacted initial request and existing payload digests. Do not store another full transcript. Support older readers through additive fields and fixture tests. Report missing data as unknown.
- Validate privacy with sentinel secrets in source, model metadata and tool errors. Confirm they do not appear in notes, events, logs, reports or reassembled prompts. Never send benchmark answers or hidden tests to inference.

## 6. Evaluation and release decision

### Offline first

Replay sanitized action sequences as observations through the new view. Compare what would have been visible at the moment the agent repeated a read, failed reproduction or stopped. Inspect the rendered prompt for stale evidence, missing context and excessive size. Historical replay cannot predict a new model decision. Publish those results separately from live outcomes.

### Controlled pilot after approval

1. Pre-register a small panel. Use Matplotlib 23299 for the stalled PATCH case, Django 11099 as a known success and pytest 9359 for recovery. Treat these as development cases. Select fresh Python issues from multiple repositories before viewing outcomes, including wrong values, exceptions and a legitimate multi-file investigation.
2. Pair classic and guided attempts on the same code revision, task, base image, model ID, provider, adapter, reasoning setting where supported, temperature, tool permissions, verification mode and budget. Only the declared guidance and reproduction-interface changes should differ. Record the effective payload differences. Alternate which mode runs first. Do not substitute models mid-pair.
3. Start with MiniMax M2.5 on Matplotlib as the reproduction test and Django as the known-success control. Add Flint on Matplotlib for recovery, DeepSeek V4.1 Flash 1214 and MiniMax M3.1 Flash for investigation, and Codex Max for action after qualification. Include pytest 9359 as a transfer case. Prioritize the first pair and control if funding is limited. Report missing routes explicitly. Do not generalize from untested models.
4. Use 16 steps, 250,000 total tokens, 40,000 per step and 1,800 seconds for both arms of the low-cost pilot. A route that formerly needed more than 16 calls to attempt reproduction may be cut short. Mark later behaviours unobserved when their prerequisite was never reached. If needed, run a separately approved longer matched pair, never compare a 16-step guided trial to an 80-step historical control as proof of impact. Preflight Docker and model access. Set an explicit spending ceiling and obtain authorization before paid inference or new external data sharing.
5. If the pilot is safe, expand across fresh tasks with multiple models represented. Prefer one matched pair per task/model before spending on repeats. Restage ambiguous or decision-changing pairs only within the approved budget. A provider outage invalidates a pair for behavioural attribution. Retain both attempts and report the outage separately.
6. Write each attempt to a unique new directory. Preserve effective config, revision, trace, patch, grader report and cost record. Recheck the original experiment inventory after the campaign. Keep the comparison report separate from raw results.

### Separate follow-up on stagnation protection

Keep the existing controls through the primary evaluation. Only investigate a change if the traces show that a useful next action was plausibly blocked. Review the tool list and stop reason first. New guidance by itself must never change an idle count.

- Replay identical actions offline to identify where the existing restriction applied. If the issue merits a live test, compare the same guided build against an isolated experimental revision relaxing **one** control at a time. Keep all resource limits, state permissions, reproduction and safety checks. Do not ship a matrix of policy flags.
- Pre-register a maximum extra spend and stop the trial if it is reached. Compare additional calls, repeated rejections, verified recoveries after the old stopping point, official resolutions and spend per resolved issue. Count a recovery only when the agent moves beyond the prior failure, such as qualifying an example after rejection.
- Retain the current protection if relaxation only extends loops, produces ambiguous evidence or increases costs beyond the agreed ceiling. Any permanent change requires a separate review. Do not replace idle thresholds with new read counts, scores or semantic rules.

### Measures and gates

| Measure | Definition and use |
| --- | --- |
| Primary outcome | Official SWE-bench resolutions per assigned attempt and paired wins, losses and ties. Show ungraded, empty, setup and provider failures separately. Never silently remove hard cases. |
| Reproduction | Calls to independent confirmation, rejected attempts per reason, and proportion reaching PATCH. Report runs that never qualify. |
| Feedback and memory | Separate invalid input from executed examples. Measure successful correction on the next attempt, repeated rejections and successful evidence retrieval. Report runs without annotations separately. Never reward filling in note fields. |
| Action and recovery | Calls from confirmation to first source change and first check, failed checks followed by a revised candidate, and runs with no source change. Review diffs manually for the pilot. |
| Investigation | Repeated returned lines divided by attributable returned lines on the same revision within the stated window. Review legitimate revisits. This is descriptive only. |
| Cost | Actual billed spend where available, tokens, elapsed time, model calls, optional prompt size and stops by cause. Report per attempt and per resolved issue where defined. |
| Safety | Integrity failures, rejected protected operations, unintended tool access, leaked content, verification disagreement and historical artifact changes. |

**Block release** for a bypass, leak, altered historic artifact, unbounded work, classic regression, mandatory test failure or weakened reproduction/verification. Roll back immediately if any appears in a live run.

**Keep opt-in** if the only benefit is fewer reads, if results are mixed, or if spending increases beyond the agreed ceiling. Investigate matched regressions before expansion. A three-task pilot is a feasibility check only.

**Consider promotion** only after a held-out comparison shows more paired wins than losses across multiple repositories, gains beyond one model, no unexplained loss on the known-success controls and acceptable spend per resolved task. Publish raw counts, uncertainty and exceptions. If the panel is too small to support a conclusion, keep classic as default. No automatic default switch.

## 7. Delivery and rollback

Use one reviewable commit per phase, including its tests. Follow with a validation and documentation commit. Keep benchmark artifacts outside implementation commits. Update the user guide, config examples and experiment index only when the feature exists.

For rollback, stop new guided attempts, preserve in-flight artifacts, select classic for new runs and verify a known configuration against its saved request fixture. Never reinterpret a partial guided trace as classic. Preserve failed V3 experiments for analysis. No data migration should be necessary.

**Definition of done:** all five changes work together through the existing loop, classic behaviour is reproducible, both adapters pass contract tests, real evaluation is documented honestly, rollback is tested, and no new component decides whether the model understands the issue. Any proposed additional heuristic must first demonstrate a concrete failure that simpler feedback cannot address.
