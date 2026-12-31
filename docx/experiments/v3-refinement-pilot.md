# V3.1 investigation refinement pilot

**Keep original guided V3 as the guided default.** In five matched comparisons the refinement recorded zero wins, one loss and four ties on official resolutions per assigned attempt. Nine empty patches were ungraded. Only original V3 on Django produced a patch, passing internal verification and all 3 target and 19 preservation tests. These were previously studied issues. This small panel cannot establish a model ranking or attribute the loss to one change.

## Live findings

Each cell gives model calls and reported tokens. V3 uses guidance version 1. V3.1 uses version 2.

| Task and model | V3 | V3.1 | What happened |
| --- | ---: | ---: | --- |
| Matplotlib 23299, MiniMax M2.5 | 15 / 58,046 | 15 / 54,191 | Reproduced on call 2 vs 3. Neither edited. |
| Django 11099, MiniMax M2.5 | 10 / 32,906 | 14 / 45,106 | Original resolved. Nine refined attempts failed qualification. |
| Matplotlib 23299, DeepSeek V4.1 Flash 1214 | 14 / 137,638 | 14 / 155,755 | Both stayed in exploration. Reads rose from 16 to 23. |
| Matplotlib 23299, MiniMax M3.1 Flash | 14 / 135,055 | 14 / 139,089 | Both stayed in exploration. Reads fell from 16 to 15. |
| pytest 9359, MiniMax M2.5 | 14 / 73,512 | 13 / 41,857 | First attempt moved from call 8 to call 1. Neither qualified. |
| **Total** | **67 / 437,157** | **70 / 435,998** | **Two confirmed symptoms vs one** |

### What the traces establish

- **Awareness.** Changes in file reads went in opposite directions. Both exploration-only models received the reproduction suggestion on all 14 calls. The models could investigate further and did. The overlap metric changed definition, so the two versions' raw counters are not directly comparable. File snapshot identity was unavailable in the original traces. No inference about unnecessary reading follows from line counts alone.
- **Memory.** The new optional issue_hypothesis field was available on all five refined initial requests. No model supplied a nonempty value. MiniMax M3.1 provided 11 local interpretations. The offline tests demonstrate that the primary explanation survives local updates. Live benefit from this feature remains untested because the models did not use it.
- **Action.** After MiniMax M2.5 confirmed Matplotlib, the refined harness offered an edit on 12 consecutive calls. No edit occurred. A clearer instruction did not reliably change the model's choice. The current design can still repeat advice.
- **Django.** On two refined attempts the model ended with a Unicode validator assertion. The shortcut derived the expected failure from that last line. The ASCII validator failed first. The bug was visible, but those examples did not meet the exact failure contract. Seven other attempts were invalid inputs. The original model qualified on call 5, edited on 7, checked on 9 and finished on 10. This case warrants better diagnostics for multiple assertions without relaxing qualification.
- **pytest.** Refined attempted 13 examples versus seven. Twelve refined submissions failed input checks, including Python syntax errors. Another tried to write a test file in the protected checkout. Both runs stopped for stagnation. An earlier attempt or fewer tokens alone does not indicate a better solution.

### Method and limits

Ten fresh benchmark runs through Vercel used full profile, simple verification, temperature zero, 16 steps, 250,000 total tokens, 40,000 per step and 1,800 seconds. One attempt per arm, alternating start order. Within each pair, source, issue, task, image, provider, model and budget matched. The manifest differences were revision, guidance version, configuration hash and tool schema hash. There were no renderer failures. Agent duration summed to 1,803.8 seconds original and 1,566.4 seconds refined. The Vercel account balance moved from $4.187256715 to $3.965471665, a decrease of about $0.22 against a $2 target.

The old pilot supplied 69 offline summary inputs. Historical metadata gaps remained unknown. Separately, scripted reuse of archived actions against three real local checkouts reproduced the earlier Django pass and two empty patches. These checks exercise execution plumbing only. They are excluded from the fresh results. The automated suite passed 852 non-integration and 138 integration tests. Lint and formatting checks passed.

See the [guide and rollback instructions](../guides/guided-investigation.md) and [refinement plan](../architecture/v3-investigation-refinement-plan.md). The local evidence index is at `benchmarks/results/runs/v3-refinement-01/index.md`. The 1,129 files present under the earlier results root matched their pre-run SHA-256 inventory. Raw traces remain local.

**Release decision.** Do not promote this refinement or proceed to a larger paid campaign on the strength of this panel. First isolate the Django failure, distinguish malformed scripts from multiple-assertion mismatches and evaluate whether repeating a suggestion adds value. Preserve hard safeguards. The evidence does not justify forcing edits or blaming raw model intelligence.
