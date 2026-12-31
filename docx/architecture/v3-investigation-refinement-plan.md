# RepoPilot V3 refinement plan for awareness, memory and action

**Status — proposed, pending review.** Baseline is guided V3 at `31f0f5a` on `codex/repopilot-v3`. This is a follow-up to the [original plan](v3-investigation-plan.md), [pilot findings](../experiments/v3-guided-pilot.md) and [current usage guide](../guides/guided-investigation.md). No runtime change is part of this document.

## 1. What success means

A model returning to the issue after any call should be able to tell what is known, what remains uncertain and what it could try next. A model with no annotations should still get a useful handoff. A model with a strong hypothesis should be able to test it without reconstructing the investigation.

| Pilot observation | Change to test | Evidence of benefit |
| --- | --- | --- |
| On Matplotlib, MiniMax M3.1 received a count of 474 repeated lines out of 897 in its recent window, yet never attempted reproduction. | Explain which ranges overlap, when and what remains untested. | Earlier meaningful reproduction attempts and more confirmed symptoms, without penalizing justified rereads. |
| DeepSeek described the likely cause on call 5. A second tool in the same response displaced it with a detail about figure creation. Both arms stayed in exploration. | Maintain one provisional issue-level explanation separately from local observations. | The explanation survives handoffs and informs a relevant test or revision. |
| A completed source read could still appear as the next action. MiniMax M2.5 confirmed Matplotlib on call 5 and spent ten more calls investigating. | Retire completed suggestions and connect the outstanding objective to one available action. | More source changes followed by checks, without more premature or incorrect submissions. |
| MiniMax M2.5 solved Django without annotations. Its pytest examples sometimes printed diagnostics or asserted a constant. | Preserve the factual path and existing recovery feedback. | Retain the Django success and distinguish meaningful examples from mere tool use. |

**Decision boundary.** RepoPilot measures observable activity and presents options. The model decides whether it has enough information, which explanation is plausible and whether to read, test or edit. A suggestion can be ignored without new penalties. No new state, reviewer, inference call, mandatory planning response, confidence score, fixed read threshold or task-specific rule. Keep existing reproduction qualification, error hints, verification, state permissions, protected paths, cancellation, budget reserves and stagnation controls unchanged.

## 2. One investigation summary per ordinary request

Use a single compact view instead of separate reminders and a JSON activity dump. Its three inputs are confirmed execution facts, optional model-authored interpretations and currently permitted actions. Build once per request, then shorten the same snapshot if admission requires it. Rendering must have no side effects.

**Illustrative handoff for a model after a history cut** (synthetic ranges and evidence labels).

> **Objective** — Demonstrate the disappearing figure on the original checkout.
> **Working hypothesis, untested** — Restoring the previous backend setting may cause the next lookup to close figures.
> **Evidence** — The model linked configuration restoration to E1 and backend switching to E2. Both reads are available.
> **Recent activity** — Of 400 numbered lines returned in four reads, 200 had already appeared in this window. The latest read of settings.py lines 1–100 repeated that entire range.
> **Still open** — No example has been attempted.
> **Suggested next step** — Try the reported sequence with `run_example`. If a fact is missing, inspect the specific operation that would change the test.

The example illustrates presentation. Do not invent a causal explanation or claim an issue supplies a working example. Use a generic objective when no reliable issue-specific text exists. If no hypothesis is recorded, say so briefly or omit it. When no counts are reliable, use the last confirmed result. Keep the original issue available once.

### Shared integration contract

| Component under `src/repopilot/` | Responsibility |
| --- | --- |
| `tools/filesystem.py`, `tools/router.py` | Emit trusted read and search metadata from the actual execution. Keep optional notes out of executable arguments. |
| `context/guidance.py` | Build a bounded activity view and one proposed action using factual state. Keep the structured measurements for telemetry. |
| `context/notes.py` | Own the primary hypothesis, separate observations and evidence references. Reuse the existing bounded notebook. |
| `orchestrator/agent_loop.py` | Apply outcomes once, respect tool order and history cuts, render one summary and suppress competing advice. |
| `orchestrator/progress.py` | Recalculate token admission for each candidate request and trace the accepted view. Keep progress and stop decisions independent of the summary. |
| `models.py`, `telemetry/storage.py`, `benchmark.py` | Distinguish trials, preserve classic and current guided defaults, report missing measurements honestly. |

Keep trusted task instructions in the system message. Present tool-derived text and model annotations as quoted, untrusted observations in the existing user message. Never promote a note, repository comment or tool output into an instruction. The renderer cannot authorize tools or alter outcomes.

## 3. Phase 0 — Freeze a reproducible baseline

1. Snapshot the current guided request fixtures, effective settings, image identities, model routes, source hashes and previous result inventory. Use synthetic fixtures in CI. Keep archived runs read-only. Never require ignored local data for a clean clone.
2. Use a single opt-in guided format revision for the pilot. Keep existing `investigation_mode` semantics. Proposed `guidance_version: 2` requires guided, full and simple verification. Omission preserves version 1 including serialized defaults and request hashes. Reject incompatible explicit values before sandbox allocation. Record the effective version in the manifest, result grouping and replay identity. Keep unique output paths.
3. Build fixtures for multiple tools per response, missing annotations, state transitions, candidate edits, example replacement, a rejected tool and a stopped run. Capture model turn, tool call ID, original state, runtime, candidate and case identity separately. A tool skipped after an earlier transition is not an executed read.
4. Lock the comparison criteria in section 8 before changing prompts. Run each phase's tests and classic/version 1 parity checks before advancing. Use separate reviewable commits, with tests beside the affected behaviour.

**Exit gate:** replay the baseline fixtures and demonstrate that enabling the experimental version cannot overwrite an existing attempt. Old reports with no refinement fields must remain readable.

## 4. Phase 1 — Make awareness accurate before changing its wording

### Define exactly what is measured

- Keep a rolling window of the last 12 recorded investigation operations, including failed recorded attempts, in execution order. Preserve the existing set of observed tool types. Document exclusions such as skipped calls, signals and evidence retrieval. A turn can contain several operations. Show actual window size. Compute counts from the records that remain after eviction.
- Count numbered source lines returned by successful `read_file_lines` calls. This measures tool output. A separate indicator says whether the corresponding evidence remains retrievable. It does not establish that the model read, understood or remembers the content.
- Capture normalized checkout-relative path, runtime identity, file content identity and actual inclusive range from the same file snapshot used to render the output. The router currently hashes a separate read for strict-mode operations. Do not infer snapshot equality from that second read or alter integrity checks in this work. Use an internal identity before display truncation or redaction. Avoid grouping distinct paths under the same redaction placeholder.
- Use **file version** for overlap and **candidate revision** for claims about a patch. An edit to B must not erase valid counts for unchanged A. A changed A starts a different coverage group, even if its line numbers match. A renamed path is separate. Restoring identical content at the same path can reuse its earlier group within the same window. Do not imply that old observations describe the current checkout unless validated.
- Count only rows actually emitted after clipping to the file and tool limits. Empty successful reads contribute zero lines. Failed reads count as failures only. For partially shown long lines count the numbered row once and mark partial content. If the visible range cannot be established, exclude that read from both totals and report the missing measurement. Never infer coverage from requested line numbers, search snippets, arbitrary stdout or a missing end line.
- For repeated searches compare normalized executed arguments after defaults, tool identity, scope, query, options and workspace revision. Ignore IDs and model annotations. Preserve case and regex semantics. Count a repeat only after a successful equivalent search in the window, including valid zero-match searches. Label it a repeated request, with no claim about usefulness or identical results.

### Counting algorithm and independent validation

For each valid read in chronological order, identify the set of line numbers it returned. Count its intersection with the union of earlier sets for the same file version. Then update the union. A line read three times contributes two repeated occurrences. Across all groups, returned occurrences equal unique lines plus repeats. When the denominator is zero, omit the percentage. Use integer counts as the source of truth. The existing bounded set method is sufficient at current limits.

| Same file version | Returned | First appearances | Repeats |
| --- | ---: | ---: | ---: |
| 1–100 | 100 | 100 | 0 |
| 51–150 | 100 | 50 | 50 |
| 101–200 | 100 | 50 | 50 |
| 1–100 | 100 | 0 | 100 |
| **Total** | **400** | **200** | **200** |

Use a separate test oracle that counts frequencies of individual file-version/line pairs. Compare its sum of occurrences beyond the first with production results for generated sequences, including window eviction. Assert both the counts and the actual text shown. Include disjoint, nested, reversed, adjacent, exact, partial and triple reads, overlapping batches, clipped output, empty files, invalid metadata, unchanged files after edits, changed content, restored content and fresh attempts. Check search normalization independently.

**Exit gate:** zero mismatch against the oracle and hand-worked cases. Verify the range metadata against actual Docker tool output. Record unavailable historical metadata as unknown. Confirm the same scripted calls produce identical permissions, idle counts and stop reasons in both guided versions.
## 5. Phase 2 — Preserve the issue-level explanation

**Purpose.** After a history cut, the model should know the best current explanation, what supports or challenges it, which attempts failed and what remains open. A primary hypothesis is optional and can cover several contributing causes. It is a working explanation of the reported symptom, never a verified fact.

### Minimal memory contract

| Information | Owner and update policy |
| --- | --- |
| Original goal and state | Existing issue and state machine. Do not rewrite the issue with heuristics. |
| Confirmed actions | RepoPilot records executed reads, reproduction status, changed paths, checks, failed attempts and available IDs. Use authoritative case and candidate status even after the activity window rolls over. |
| Primary explanation | At most one active model-authored statement per issue and attempt. Start empty. Retain its source turn, revision, case and optional evidence references. |
| Local findings | Keep current per-tool `hypothesis` values as local interpretations linked to their observations. They cannot overwrite the primary explanation. |
| Evidence and open questions | The model may identify supporting or contradictory evidence and one open question. RepoPilot validates references and records provenance. It cannot determine whether a fact proves a claim. |
| Previous attempts | Keep a short factual record of the last failed example or check, what was tried and the observed result. Mark stale attempts as historical and clear their active advice. |

### How updates work

1. In the refined tool descriptions, clearly distinguish local observations from an optional issue-level update. Reuse existing annotation-capable tools. Add one optional `issue_hypothesis` string for deliberate updates, initially capped at 320 characters. Ask for a short cause-and-symptom explanation only when the model forms or revises it. No extra call, required note or private reasoning.
2. Treat omission as unchanged, an explicit empty string as withdrawal and a valid nonempty statement as replacement. Reject malformed metadata independently of the tool's valid executable arguments. Preserve the prior explanation on invalid input. Bind updates to the originating request and evidence known at that time. Never label the result of a just-requested tool as supporting evidence automatically.
3. Apply at most one distinct primary update per assistant turn. Collapse identical updates. If conflicting explicit updates occur, keep the prior primary, retain the separate observations and mark the disagreement once. Do not select a winner by call order, number of references, keywords or recency. Ignore skipped calls. A failed operation cannot create a confirmed observation of success.
4. Preserve supporting and conflicting observations as bounded, attributed notes. Reuse existing evidence IDs and optional annotations before introducing more fields. Only display a support or contradiction label if explicitly supplied. Otherwise show the observed fact and its source. Store a short superseded record for audit. Never silently revive an old hypothesis on eviction.
5. Preserve the original-bug explanation across state changes, including focused returns. Following an edit, label it as an explanation of the base symptom. A passing check is evidence about that candidate only. A failed check invites revision without automatically invalidating the explanation. Invalidate case-specific links on replacement and separate runtime changes. Clear all working state on a new attempt. Do not share working notes with clean verification replicas.
6. With zero annotations, present confirmed progress, last relevant locations, latest failure and outstanding workflow objective. Never manufacture a technical conclusion. An evicted observation may be described as historical, but cannot be advertised as retrievable.

**Exit gate:** replay the DeepSeek two-read pattern with an existing primary and with no primary. Confirm a later file observation cannot replace the main explanation. Test deliberate correction, withdrawal, contradictory notes, multiple tools, more than three intervening turns, eviction, stale IDs, edits, replacement, resumption and no annotations. A model that never uses the new field must still receive a useful summary.

## 6. Phase 3 — Make the next step current and useful

Remove free-form `next_action` from the active recommendation in the refined format. Current models often use it to describe the tool they are already invoking. Treat legacy text as a historical intention only. Omit that optional property from new guided schemas if adapter tests permit. Do not attempt to parse natural language to decide whether an action was completed.

Derive one suggestion from current state, the latest applicable execution result and tools available **now**. Bind suggestions to their originating turn, case and revision. Rebuild after every batch. A completed operation retires its pending suggestion. A failed operation may warrant a corrected retry. A skipped operation is never marked complete. Do not infer that a search answered a technical question.

Use a single short priority order. Respect mandatory repair or focused-return instructions first. Otherwise preserve specific applicable recovery feedback. If neither applies, offer the current workflow objective with one possible action. Merge overlapping reminders and do not inject the same hint in both the tool message and summary. Leave existing enforcement independent.

| Observed situation | Example guidance |
| --- | --- |
| Investigation started, no example yet | “If you can demonstrate the symptom, try run_example. Otherwise inspect the operation that would determine the check.” |
| Hypothesis present, no example yet | “The explanation is untested. What observable result would distinguish it? Try that check if possible.” |
| Example passed on the base | “The original checkout did not show the defect. Check the triggering conditions before trying again.” |
| Reproduction confirmed, no source edit | “The symptom is confirmed. Try a small reversible source change, or investigate the one fact blocking it.” |
| Candidate changed, no current check | “Check the current change against the frozen example.” |
| Check failed | “Use the latest failure to decide whether the change or the explanation needs revision.” |
| Candidate passed its example | “Consider submitting this candidate for clean verification.” |

These are examples of presentation, not new routing rules. A legitimate reread, a multi-file problem or a failed experiment may require further investigation. Never require the model to write a justification before continuing. Do not show an unavailable tool. Verify the displayed objective distinguishes a scratchpad-only change from a confirmed application edit when reliable metadata exists. Otherwise describe the change neutrally.

### Rendering and failure handling

- Keep the current 1,720-character full and 520-character compact limits as starting caps. Use plain language, short headings and at most one relevant range example. Keep counts structured in telemetry. Replace the current JSON block and duplicated suggestions rather than adding another section.
- Keep a typed snapshot separate from rendered prose. Today `View.metadata()` parses the rendered body as JSON. Remove that dependency for the refined format before changing the text. Derive counters and display from the same snapshot. Hash the exact redacted section selected after admission and record version, level, visible IDs, dropped fields, feedback category and suggestion category once per dispatch.
- Preserve the objective, latest blocking outcome and next option first, then the primary hypothesis, evidence references and activity. Trim excerpts and secondary details first. Drop whole optional fields instead of cutting claims into misleading fragments. Preserve tool-call/result pairing and recompute the provider payload cap. If even the compact version cannot fit, use the established safe fallback and record the omission.
- Escape untrusted text, cap model input before rendering, redact before storage and dispatch, and test secrets in source, paths, errors and notes. Never duplicate raw transcripts. If rendering fails, record a sanitized event and fall back to the ordinary safe request. Never bypass validation or admission.

**Exit gate:** inspect full, compact and omitted requests through both Vercel and Codex CLI fixtures. Reproduce a completed read carried forward in the old view and confirm it disappears as a pending action. Cover a failed retry, stale batch, simultaneous calls, changed tool permissions, candidate replacement and an ignored suggestion. No extra inference, tool execution, transition or penalty may result from rendering.

## 7. Phase 4 — Validate correctness end to end

- Extend `tests/context/test_notes.py`, `tests/orchestrator/test_guided.py`, progress and filesystem/router tests. Use an independent coverage oracle, deterministic replay and negative tests for incorrect claims.
- Extend `tests/integration/test_guided.py` and adapter contract tests. Exercise a legitimate reread after a failed patch, a successful correction, a model with no notes, an investigation loop and a multi-file issue. Verify the original hard limits and sandbox restrictions still apply.
- Replay the archived pilot locally where available. Compare old and proposed displays at DeepSeek call 5, MiniMax M3.1 call 6, MiniMax M2.5's confirmed reproduction and Django's recovery. Label missing historical metadata. Replaying an observation cannot establish what a model would have chosen.
- After each phase run focused tests and compatibility checks. Before paid inference run the full suites from the repository root and retain test reports in a fresh output directory.

```sh
python -m pytest -q -m "not integration"
python -m pytest -q -m integration
python -m ruff check src tests
python -m ruff format --check src tests
```

**Stop the rollout** for a measurement mismatch, fabricated or stale claim, unsafe disclosure, unauthorized action, cross-attempt leakage, broken classic or guided v1 compatibility, changed verification verdict for identical evidence, or an untested critical Docker path.

## 8. Phase 5 — Establish whether models benefit

### Paired live pilot

The primary comparison is **current guided V3 versus refined guided V3**. A classic V2 comparison cannot isolate the refinement. Freeze task revisions, images, model IDs, provider route where selectable, temperature, reasoning settings, tool permissions, verification, timeouts and budgets. Record any unavoidable routing differences. Alternate which version runs first and use isolated attempts.

| Pair | Diagnostic question |
| --- | --- |
| DeepSeek V4.1 Flash 1214 on Matplotlib 23299 | Does a plausible cause lead to a reproduction attempt? |
| MiniMax M3.1 Flash on Matplotlib 23299 | Does aware rereading turn into a meaningful check? |
| MiniMax M2.5 on Matplotlib 23299 | After reproduction, does it try and check a source change? |
| MiniMax M2.5 on Django 11099 | Does a model using no notes still solve the known success case? |
| MiniMax M2.5 on pytest 9359 | Does the model test the symptom instead of printing diagnostics or asserting a constant? |

Start with 16 calls, 250,000 total tokens, 40,000 per step and 1,800 seconds per arm. Preflight routes, data-sharing permissions, Docker and an agreed spending ceiling. If constrained, prioritize one exploration case, one post-reproduction case and Django. Record unavailable routes. Do not silently substitute a provider or pool longer-budget trials. Keep all previous runs intact.

### What to measure

| Question | Measurement and interpretation |
| --- | --- |
| Did it solve more issues? | Official resolutions per assigned attempt, paired wins/losses/ties, local verdicts, missing patches and infrastructure interruptions shown separately. |
| Did awareness help? | Compare repeated line occurrences, total returned lines and calls before the first meaningful example. Recompute both arms using the same offline definition. Review revisits after new evidence before calling them wasteful. |
| Did memory help? | Inspect handoffs where a discovery could be used. Did the next test or edit use it, legitimately challenge it or unnecessarily rediscover it? Separate missing notes, unavailable evidence and unobservable intent. |
| Did guidance help? | Measure calls to first example, independent confirmation, first source diff and candidate check. Count how often each milestone is reached. Report attempts ending before a milestone instead of averaging only survivors. |
| Did it recover? | Track repeated rejection reasons and successful correction after a failed operation. A different tool call alone is insufficient. |
| What did it cost? | Report tokens, elapsed time, calls, summary size, omitted summaries and billed cost where available. Keep per-run and per-solved-issue figures separate. |

For a small pilot, review the tool action and outcome immediately following each distinct suggestion. Classify it as followed, a reasonable alternative, unrelated or indeterminate. Prefer blinded review of the paired attempts. A sensible alternative is acceptable. Do not score obedience, infer causation from chronology or turn these evaluation labels into runtime rules.

**Release decision.** Keep the refinement experimental if it only reduces reads or increases annotation counts. Before changing defaults, require successful safety and compatibility checks, improved verified outcomes across multiple repositories and models on a preselected held-out panel, no unexplained loss of known successes and acceptable cost under the agreed ceiling. Repeat promising or conflicting pairs when affordable. If improvements are unclear, compare intermediate commits on matched cases before retaining extra machinery. A single run per arm cannot establish causality.

## 9. Delivery and rollback

Deliver the baseline fixtures and opt-in boundary, accurate measurements, issue memory, unified guidance, and validation report as separate reviewable changes. Each change includes tests. Document version selection and one matched rollback example when implemented. Keep raw traces and billing data local. Publish a redacted summary with per-case outcomes and known limitations.

Rollback selects the previous guided version for a new attempt. Preserve the failed attempt and its versioned evidence. Verify a baseline fixture after rollback. No data migration, historical artifact rewrite or switch of the default verification policy is required.
