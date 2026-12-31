# Guided investigation in V3

Guided investigation is opt-in. It uses the v2 engine, full profile and simple verification. The [plan](../architecture/v3-investigation-plan.md) explains the design and evaluation criteria.

## Run a case

Follow the [Docker and provider setup](../../README.md#first-run). Choose the [Codex CLI](../../configs/v3/codex-cli.yaml) or [Vercel MiniMax](../../configs/v3/vercel-minimax-m2.5.yaml) preset. Use an explicit full profile. Both ship with 16 steps, 250,000 total tokens, 40,000 tokens per step and 1,800 seconds. Real inference uses the selected account and sends the visible issue, instructions and tool context to its provider. Confirm the route and spending limits first.

```sh
python -m repopilot benchmark --tasks benchmarks/tasks/django_11099.jsonl --config configs/v3/vercel-minimax-m2.5.yaml --profile full --dry-run
```

For a real benchmark, replace `--dry-run` with `--evaluate --scorer docker`. See the [benchmark guide](benchmarks.md) for prerequisites. Keep the entire output directory. Guided attempts have a separate `v3/<run-id>/full` path. The run manifest identifies the v2 engine, v2.6 verification policy, investigation mode and schema versions.

## What the model receives

- Recent tool outcomes, returned ranges, evidence IDs and an optional source excerpt. Overlap counts refer to numbered lines returned more than once on the same revision in the last 12 recorded operations. They do not measure comprehension.
- Optional model annotations kept separate from observed outcomes. Empty text explicitly clears an annotation. Prior source revisions are historical. Evidence IDs can be looked up using the existing retrieval tool while retained.
- State-specific suggestions and recovery messages. The model still decides what to read or edit. Guidance has no authority to skip a check, change permissions or alter the idle counter. The original stagnation limits remain active.

For a wrong result the model can omit `expected_error` if the script ends in a top-level assertion with a unique, fixed, single-line message. For example, `assert result == expected, "Unexpected result"`. The harness constructs the exact expected assertion line before execution. The explicit form remains available. The original check must still fail as declared on independent bases and pass on the candidate. An unrelated exception does not qualify.

## Inspect or roll back

Look at `admission.guidance` in trace event data for the selected detail level, digest, included evidence and recent activity. `guidance_feedback` gives the failure category. `guidance_unavailable` records a rendering fallback. Under budget pressure the harness can shorten or omit optional context. Compare official grading with the internal verdict and check for a missing patch before interpreting either.

For a matched control change only `investigation_mode: guided` to `investigation_mode: classic` in a copy of the same preset. Omitting the field also selects classic. Do not use an older preset with a different budget as a paired control. Roll back by starting a new classic attempt. Keep interrupted and failed attempts intact.

## V3.1 refinement pilot

Use the [refined MiniMax preset](../../configs/v3/refined-minimax-m2.5.yaml) with the explicit full profile. For Codex CLI, copy the V3 preset and add the same top-level field `guidance_version: 2`. Its value selects the guidance format. The engine stays v2 and simple verification remains in force. To roll back to original guided V3 remove that field and start a fresh attempt. Use the same budgets for both arms. Results use separate `v3.1/<run-id>/full` paths.

The summary presents the current objective, one option, a provisional issue explanation if supplied, recent activity and evidence references. The optional `issue_hypothesis` field updates the explanation once per turn. An empty string withdraws it. Multiple conflicting updates leave it unchanged. Local interpretations remain attached to their observations. A proposed action from a previous read is never replayed as a pending instruction.

Line counts cover the most recent 12 recorded investigation operations, including failed operations in the window. Only successful numbered reads with trusted file and range metadata contribute rows. Numbered lines with shortened contents still count once. Coverage groups use the normalized path, file snapshot and execution plan. An unrelated edit does not reset unchanged files. Unknown reads are excluded, and skipped calls, retrievals and signals are outside the window. An overlap is a measurement, never a reason to stop. Searches count equivalent executed requests within the same revision.

The admission event records the selected level, digest, action category, omitted fields and activity. A compact view may omit activity from the prompt even when measured. Old traces without file identities cannot establish version-aware overlap. See the [refinement plan](../architecture/v3-investigation-refinement-plan.md).
