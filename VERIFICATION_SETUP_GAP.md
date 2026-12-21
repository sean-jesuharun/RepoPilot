# SWE-bench task environment setup gap

**Status:** Documented for later; implementation intentionally unchanged while the ablation runs continue.

## Finding

For SWE-bench tasks without an `eval_script`, RepoPilot can discover a test command such as `python -m pytest` but may not activate the task image's project environment. In the xarray-4094 run, the task image had working dependencies in Conda's `testbed` environment, while bare `python` resolved to `/opt/miniconda3/bin/python`, which could not import xarray or pytest. The container uses `network_mode: none`, so installing missing packages from the network is not an available fallback.

RepoPilot recorded a failed baseline check and continued. The agents' manually invoked checks passed with the `testbed` interpreter, but RepoPilot's automatic verification reused the unactivated command and did not mark the runs complete. The official SWE-bench evaluator resolved the patch for all three tested profiles.

## Evidence

- Xarray traces: `benchmarks/results/xarray_4094_kimi_round1/{full,governance,baseline}/pydata__xarray-4094/trace.json`.
- Comparison report: `benchmarks/results/xarray_4094_kimi_round1/comparison.md`.
- Relevant implementation: `src/repopilot/benchmark.py`, `src/repopilot/orchestrator/agent_loop.py`, `src/repopilot/orchestrator/environment.py`, `src/repopilot/sandbox/docker_env.py`, and `src/repopilot/models.py`.

## Candidate fix for a later implementation pass

During INIT, preserve explicit task/config setup first. If a SWE-bench task provides no environment setup, preflight the task image for an already-installed interpreter/environment that can run its test command (for example, the image's `testbed` Conda environment). Apply the selected activation consistently to baseline tests, agent commands, hooks, reproduction scripts, and final verification. Do not install packages. If no suitable environment exists, fail before model calls with a clear setup error. Record the selected interpreter, activation source, and preflight result in the trace.

Add focused coverage for explicit setup taking precedence, automatic detection of an available task environment, consistent activation across command paths, and clear failure when no usable environment exists. Re-run xarray-4094 after the ablation experiments to confirm the fix.
