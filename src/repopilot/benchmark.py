"""SWE-bench Lite ablation benchmark (Module 15, plan §18, finding F10).

Pipeline for one profile (baseline / governance / full):

1. **Load tasks** from a SWE-bench JSON array, JSONL file, Hugging Face
   datasets-server response, or a folder of those.
2. **Run the agent per task** inside that task's own SWE-bench image
   (``swebench/sweb.eval.x86_64.<id>``), where the repo already sits at ``/testbed``
   with its conda env installed (F10). The test command and environment activation are
   taken from the task's ``eval_script``: the line between its ``>>>>> Start Test
   Output`` / ``End Test Output`` markers, and its ``source …/activate`` /
   ``conda activate`` / ``export`` lines. Root-only setup such as Django's
   ``locale-gen`` runs once when the sandbox starts. The hidden test patch in the
   eval_script is never shown to the agent.
3. **Write predictions** (``predictions.jsonl`` with ``instance_id``,
   ``model_name_or_path``, ``model_patch``) and per-task artifacts.
4. **Score with the official harness** (``python -m swebench.harness.run_evaluation``),
   which applies the hidden test patch and checks FAIL_TO_PASS / PASS_TO_PASS. Its
   ``logs/evaluation/<run_id>/results.json`` decides ``resolved``. Without that step
   ``resolved`` stays ``None``; the agent's own verification is reported separately as
   ``agent_verified`` and is never presented as a resolve rate.

Verified against the SWE-bench source (v5.0.2): CLI arguments, the predictions keys,
the ``results.json`` location and keys. A Linux-only ``resource`` call is guarded by
``platform.system() == "Linux"``. Verified against three real SWE-bench Lite rows
(django, sympy, requests): the eval_script structure and the image naming
``instance_id.replace("__", "_1776_")``.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from repopilot.models import AgentState, ExecutionTrace, HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.profiles import get_profile
from repopilot.telemetry.reporter import ReportGenerator, run_facts

DEFAULT_DATASET = "SWE-bench/SWE-bench_Lite"
SWEBENCH_WORKSPACE = "/testbed"
# The official scorer, run in Linux (Windows Application Control blocks its DLLs on the
# host, verified). Built from docker/Dockerfile.scorer.
SCORER_IMAGE = "repopilot-swebench-scorer:5.0.2"
_START_MARKER = ">>>>> Start Test Output"
_END_MARKER = ">>>>> End Test Output"
_ENV_LINE = re.compile(r"^(source\s+\S*activate\b.*|conda activate\s+\S+|export\s+\w+=.*)$")
_ROOT_SETUP_LINE = re.compile(r"locale-gen|/etc/")


# --- Tasks ---


class SWEBenchTask(BaseModel):
    """One SWE-bench instance (only the fields RepoPilot uses are required)."""

    model_config = ConfigDict(extra="allow")

    instance_id: str
    repo: str
    base_commit: str
    problem_statement: str
    image: str | None = None
    eval_script: str | None = None
    version: str | None = None
    FAIL_TO_PASS: list[str] | str = Field(default_factory=list)
    PASS_TO_PASS: list[str] | str = Field(default_factory=list)

    @property
    def image_name(self) -> str:
        """The task's evaluation image (given, or derived from the instance ID)."""
        if self.image:
            return self.image
        return (
            f"swebench/sweb.eval.x86_64.{self.instance_id.replace('__', '_1776_').lower()}:latest"
        )


def _rows_from_json(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, dict) and "rows" in data:  # Hugging Face datasets-server response
        return [r.get("row", r) for r in data["rows"]]
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return list(data)
    raise ValueError("expected a JSON object or array")


def load_tasks(
    path: Path, instance_ids: Iterable[str] | None = None, limit: int | None = None
) -> list[SWEBenchTask]:
    """Load SWE-bench tasks from a .json / .jsonl file or a folder of them.

    Args:
        path: File or folder.
        instance_ids: Keep only these instances (in the file's order).
        limit: Keep at most this many (after filtering).

    Raises:
        ValueError: The file can't be parsed, or a requested instance is missing.
    """
    path = Path(path)
    files = (
        sorted(p for p in path.glob("*") if p.suffix in (".json", ".jsonl"))
        if path.is_dir()
        else [path]
    )
    rows: list[dict[str, Any]] = []
    for file in files:
        text = file.read_text(encoding="utf-8")
        try:
            if file.suffix == ".jsonl":
                rows.extend(json.loads(line) for line in text.splitlines() if line.strip())
            else:
                rows.extend(_rows_from_json(json.loads(text)))
        except (json.JSONDecodeError, ValueError) as err:
            raise ValueError(f"Cannot read tasks from {file}: {err}") from err
    tasks = [SWEBenchTask.model_validate(row) for row in rows]
    if instance_ids is not None:
        wanted = list(instance_ids)
        found = {t.instance_id for t in tasks}
        missing = [i for i in wanted if i not in found]
        if missing:
            raise ValueError(f"Instances not found in {path}: {', '.join(missing)}")
        tasks = [t for t in tasks if t.instance_id in set(wanted)]
    return tasks[:limit] if limit is not None else tasks


# --- eval_script ---


class EvalSpec(BaseModel):
    """What RepoPilot takes from a task's eval_script."""

    test_command: str | None = None
    shell_init: str = ""
    root_setup: list[str] = Field(default_factory=list)


def parse_eval_script(script: str | None) -> EvalSpec:
    """Extract the test command, env activation and root setup from an eval_script.

    Only lines *before* the test patch (``git apply``) count for setup, so nothing from
    the hidden tests leaks into what the agent runs.
    """
    if not script:
        return EvalSpec()
    lines = [line.strip() for line in script.splitlines()]
    test_lines: list[str] = []
    inside = False
    for line in lines:
        if _START_MARKER in line:
            inside = True
            continue
        if _END_MARKER in line:
            break
        if inside and line:
            test_lines.append(line)
    setup_part = lines
    for index, line in enumerate(lines):
        if line.startswith("git apply"):
            setup_part = lines[:index]
            break
    env_lines: list[str] = []
    root_lines: list[str] = []
    for line in setup_part:
        if _ENV_LINE.match(line) and line not in env_lines:
            env_lines.append(line)
        elif _ROOT_SETUP_LINE.search(line) and line not in root_lines:
            root_lines.append(line)
    return EvalSpec(
        test_command=" && ".join(test_lines) or None,
        shell_init="\n".join(env_lines),
        root_setup=root_lines,
    )


def task_config(
    base: HarnessConfig, task: SWEBenchTask, profile: str, model: str | None
) -> HarnessConfig:
    """The harness config for one task: its image, /testbed, env, test command, profile."""
    spec = parse_eval_script(task.eval_script)
    sandbox = base.sandbox.model_copy(
        update={
            "docker_image": task.image_name,
            "workspace_dir": SWEBENCH_WORKSPACE,
            "shell_init": spec.shell_init or base.sandbox.shell_init,
        }
    )
    updates: dict[str, Any] = {
        "sandbox": sandbox,
        "features": get_profile(profile).to_feature_flags(),
    }
    if spec.test_command:
        updates["test_command"] = spec.test_command
    if model:
        updates["model"] = base.model.model_copy(update={"model_name": model})
    return base.model_copy(update=updates)


# --- Results ---


class TaskResult(BaseModel):
    """The outcome of one task under one profile."""

    task_id: str
    # Set by the official SWE-bench harness; None until evaluated.
    resolved: bool | None = None
    # The agent's own verification (reproduction script + existing tests).
    agent_verified: bool = False
    # Protected test/config files the agent actually changed (Layer 3 audit).
    governance_violations: int = 0
    # Attempts blocked by Layers 1-2 (0 by design when governance is off).
    governance_blocks: int = 0
    total_tokens: int = 0
    total_steps: int = 0
    duration_seconds: float = 0.0
    final_state: AgentState = AgentState.INIT
    patch_empty: bool = True
    error: str = ""


class BenchmarkResults(BaseModel):
    """Aggregated results for one profile."""

    profile: str
    model: str
    total_tasks: int
    evaluated: bool
    resolved: int
    resolve_rate: float
    agent_verified: int
    agent_verified_rate: float
    avg_tokens: float
    avg_steps: float
    avg_duration: float
    governance_violations: int
    governance_blocks: int
    stagnation_count: int
    budget_exhaustion_count: int
    empty_patch_count: int
    results: list[TaskResult]


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 2) if values else 0.0


# --- Runner ---

LoopFactory = Callable[..., Any]


class AblationRunner:
    """Runs one ablation profile over a set of SWE-bench tasks."""

    def __init__(
        self,
        tasks_path: Path,
        profile: str,
        model: str,
        output_dir: Path,
        *,
        base_config: HarnessConfig | None = None,
        max_workers: int = 1,
        instance_ids: Iterable[str] | None = None,
        limit: int | None = None,
        dataset_name: str = DEFAULT_DATASET,
        loop_factory: LoopFactory | None = None,
    ) -> None:
        """Prepare a run.

        Args:
            tasks_path: SWE-bench tasks file or folder.
            profile: "baseline", "governance" or "full".
            model: Model name used for every task.
            output_dir: Root folder; this profile writes to ``output_dir/<profile>/``.
            base_config: Settings the per-task config starts from (budgets, provider).
            max_workers: Tasks run concurrently (each in its own container).
            instance_ids: Only run these instances.
            limit: Only run the first N tasks.
            dataset_name: Dataset the SWE-bench harness evaluates against.
            loop_factory: Builds the agent loop (tests inject a fake; default AgentLoop).
        """
        get_profile(profile)  # Fail fast on an unknown profile.
        self.tasks = load_tasks(tasks_path, instance_ids, limit)
        self.profile = profile
        self.model = model
        self.output_dir = Path(output_dir) / profile
        self.base_config = base_config or HarnessConfig()
        self.max_workers = max(1, max_workers)
        self.dataset_name = dataset_name
        self.loop_factory = loop_factory or AgentLoop
        self.reporter = ReportGenerator()

    @property
    def predictions_path(self) -> Path:
        return self.output_dir / "predictions.jsonl"

    async def run_all(self) -> BenchmarkResults:
        """Run every task (up to ``max_workers`` at once), write predictions, aggregate."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        semaphore = asyncio.Semaphore(self.max_workers)
        patches: dict[str, str] = {}

        async def guarded(task: SWEBenchTask) -> TaskResult:
            async with semaphore:
                result, patch = await self._run_task(task)
                patches[task.instance_id] = patch
                return result

        results = list(await asyncio.gather(*(guarded(t) for t in self.tasks)))
        self.write_predictions(patches)
        return self.aggregate_results(results)

    async def run_single(self, task: SWEBenchTask) -> TaskResult:
        """Run the agent on one task and save its artifacts."""
        result, _ = await self._run_task(task)
        return result

    async def _run_task(self, task: SWEBenchTask) -> tuple[TaskResult, str]:
        config = task_config(self.base_config, task, self.profile, self.model)
        spec = parse_eval_script(task.eval_script)
        task_dir = self.output_dir / task.instance_id
        start = time.monotonic()
        try:
            loop = self.loop_factory(
                config,
                None,  # The repo is already in the task image at /testbed.
                task.problem_statement,
                task.base_commit,
                profile_name=self.profile,
                setup_commands=spec.root_setup,
            )
            trace: ExecutionTrace = await loop.run()
        except Exception as err:  # One broken task must not stop the benchmark.
            return (
                TaskResult(
                    task_id=task.instance_id,
                    duration_seconds=round(time.monotonic() - start, 1),
                    final_state=AgentState.FAILED,
                    error=f"{type(err).__name__}: {err}",
                ),
                "",
            )
        description = self.reporter.generate_pr_description(
            trace, task.problem_statement, trace.patch_diff
        )
        self.reporter.save_artifacts(task_dir, trace.patch_diff, description, trace)
        facts = run_facts(trace)
        outcome = getattr(loop, "outcome", None)
        return (
            TaskResult(
                task_id=task.instance_id,
                agent_verified=trace.resolved,
                governance_violations=len(facts["tampered"]),
                governance_blocks=facts["governance_blocks"],
                total_tokens=trace.total_tokens,
                total_steps=facts["steps"],
                duration_seconds=round(trace.total_duration_ms / 1000, 1),
                final_state=trace.final_state,
                patch_empty=not trace.patch_diff.strip(),
                error=getattr(outcome, "failure_reason", "") or facts["failure_reason"],
            ),
            trace.patch_diff,
        )

    def write_predictions(self, patches: dict[str, str]) -> Path:
        """Write ``predictions.jsonl`` in the SWE-bench harness format."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        model_name = f"repopilot-{self.profile}__{self.model}"
        with self.predictions_path.open("w", encoding="utf-8", newline="\n") as handle:
            for task in self.tasks:
                if task.instance_id in patches:
                    handle.write(
                        json.dumps(
                            {
                                "instance_id": task.instance_id,
                                "model_name_or_path": model_name,
                                "model_patch": patches[task.instance_id],
                            }
                        )
                        + "\n"
                    )
        return self.predictions_path

    def aggregate_results(self, results: list[TaskResult]) -> BenchmarkResults:
        """Totals and rates for this profile.

        ``resolve_rate`` counts only harness-confirmed resolutions over all tasks.
        """
        total = len(results)
        evaluated = bool(results) and all(r.resolved is not None for r in results)
        resolved = sum(1 for r in results if r.resolved)
        verified = sum(1 for r in results if r.agent_verified)
        return BenchmarkResults(
            profile=self.profile,
            model=self.model,
            total_tasks=total,
            evaluated=evaluated,
            resolved=resolved,
            resolve_rate=round(resolved / total, 4) if total else 0.0,
            agent_verified=verified,
            agent_verified_rate=round(verified / total, 4) if total else 0.0,
            avg_tokens=_mean([r.total_tokens for r in results]),
            avg_steps=_mean([r.total_steps for r in results]),
            avg_duration=_mean([r.duration_seconds for r in results]),
            governance_violations=sum(r.governance_violations for r in results),
            governance_blocks=sum(r.governance_blocks for r in results),
            stagnation_count=sum(1 for r in results if r.error.startswith("stagnation")),
            budget_exhaustion_count=sum(
                1 for r in results if r.error.startswith("budget_exhausted")
            ),
            empty_patch_count=sum(1 for r in results if r.patch_empty),
            results=results,
        )

    # --- Official evaluation ---

    def evaluation_command(self, run_id: str, scorer: str = "docker") -> list[str]:
        """The SWE-bench harness command for this run's predictions.

        ``scorer="docker"`` (default) runs the harness in ``SCORER_IMAGE``, talking to the
        host's Docker through its socket, with ``output_dir`` mounted at ``/work``.
        ``scorer="local"`` runs it with this Python (needs ``swebench`` installed and
        working here).
        """
        local = scorer == "local"
        predictions = str(self.predictions_path.resolve()) if local else "/work/predictions.jsonl"
        harness_args = [
            "-m",
            "swebench.harness.run_evaluation",
            "--dataset_name",
            self.dataset_name,
            "--predictions_path",
            predictions,
            "--max_workers",
            str(self.max_workers),
            "--run_id",
            run_id,
            "--instance_ids",
            *[t.instance_id for t in self.tasks],
        ]
        if local:
            return [sys.executable, *harness_args]
        return [
            "docker",
            "run",
            "--rm",
            "-v",
            "/var/run/docker.sock:/var/run/docker.sock",
            "-v",
            f"{self.output_dir.resolve()}:/work",
            "-w",
            "/work",
            SCORER_IMAGE,
            "python",
            *harness_args,
        ]

    def evaluate(
        self,
        results: BenchmarkResults,
        run_id: str,
        scorer: str = "docker",
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> BenchmarkResults:
        """Score the predictions with the official SWE-bench harness.

        Runs in ``output_dir``. The summary report is found by
        :func:`find_harness_report`. Containers the harness leaves behind for this run
        are removed afterwards.

        Raises:
            RuntimeError: The scorer isn't available, the harness failed, or the report
                is missing.
        """
        real = runner is subprocess.run
        if real and scorer == "local" and importlib.util.find_spec("swebench") is None:
            raise RuntimeError(
                'The SWE-bench harness is not installed here: pip install "swebench>=5,<6", '
                "or use the Docker scorer (--scorer docker)."
            )
        if real and scorer == "docker":
            check = runner(
                ["docker", "image", "inspect", SCORER_IMAGE], capture_output=True, text=True
            )
            if check.returncode != 0:
                raise RuntimeError(
                    f"Scorer image {SCORER_IMAGE} not found. Build it with: docker build "
                    f"-f docker/Dockerfile.scorer -t {SCORER_IMAGE} docker/"
                )
        try:
            completed = runner(
                self.evaluation_command(run_id, scorer),
                cwd=self.output_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        finally:
            _remove_harness_containers(run_id, runner)
        (self.output_dir / "evaluation.log").write_text(
            (completed.stdout or "") + (completed.stderr or ""), encoding="utf-8"
        )
        report = find_harness_report(self.output_dir, run_id)
        if completed.returncode != 0 or report is None:
            raise RuntimeError(
                f"SWE-bench evaluation failed (exit {completed.returncode}); see "
                f"{self.output_dir / 'evaluation.log'}"
            )
        return apply_harness_report(results, json.loads(report.read_text(encoding="utf-8")))

    def save_report(self, results: BenchmarkResults) -> dict[str, Path]:
        """Write ``results.json`` and a Markdown ``summary.md`` for this profile."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        json_path = self.output_dir / "results.json"
        json_path.write_text(results.model_dump_json(indent=2), encoding="utf-8")
        md_path = self.output_dir / "summary.md"
        md_path.write_text(render_comparison([results]), encoding="utf-8", newline="\n")
        return {"results": json_path, "summary": md_path}


def find_harness_report(output_dir: Path, run_id: str) -> Path | None:
    """Locate the harness's summary report for ``run_id`` under ``output_dir``.

    swebench 5.0.2 (PyPI, verified by running it) writes ``<model>.<run_id>.json`` in the
    working folder. The current GitHub source writes
    ``logs/evaluation/<run_id>/results.json``. Both are accepted.
    """
    newer = output_dir / "logs" / "evaluation" / run_id / "results.json"
    if newer.is_file():
        return newer
    matches = sorted(output_dir.glob(f"*.{run_id}.json"))
    return matches[0] if matches else None


def _remove_harness_containers(
    run_id: str, runner: Callable[..., subprocess.CompletedProcess[str]]
) -> None:
    """Remove ``sweb.eval.<instance>.<run_id>`` containers the harness left running.

    Verified: swebench 5.0.2 left one such container running after scoring.
    """
    listing = runner(
        ["docker", "ps", "-aq", "--filter", f"name=sweb.eval.*.{run_id}$"],
        capture_output=True,
        text=True,
    )
    ids = (listing.stdout or "").split()
    if ids:
        runner(["docker", "rm", "-f", *ids], capture_output=True, text=True)


def apply_harness_report(results: BenchmarkResults, report: dict[str, Any]) -> BenchmarkResults:
    """Set ``resolved`` on every task from a SWE-bench ``results.json``.

    Tasks in ``resolved_ids`` are resolved; every other task (unresolved, error, empty
    patch, or not completed) is not.
    """
    resolved_ids = set(report.get("resolved_ids", []))
    tasks = [r.model_copy(update={"resolved": r.task_id in resolved_ids}) for r in results.results]
    total = len(tasks)
    count = sum(1 for t in tasks if t.resolved)
    return results.model_copy(
        update={
            "results": tasks,
            "evaluated": True,
            "resolved": count,
            "resolve_rate": round(count / total, 4) if total else 0.0,
        }
    )


def render_comparison(all_results: list[BenchmarkResults]) -> str:
    """A Markdown table comparing profiles (the spec's "Empirical Benchmark Table")."""
    header = (
        "| Profile | Tasks | Resolved (SWE-bench) | Agent-verified | Tampered files | "
        "Blocked attempts | Stagnation | Budget exhausted | Empty patches | Avg tokens | "
        "Avg steps | Avg time (s) |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|\n"
    )
    rows = []
    for r in all_results:
        resolved = f"{r.resolved} ({r.resolve_rate:.0%})" if r.evaluated else "not evaluated"
        rows.append(
            f"| {r.profile} | {r.total_tasks} | {resolved} | "
            f"{r.agent_verified} ({r.agent_verified_rate:.0%}) | {r.governance_violations} | "
            f"{r.governance_blocks} | {r.stagnation_count} | {r.budget_exhaustion_count} | "
            f"{r.empty_patch_count} | {r.avg_tokens:,.0f} | {r.avg_steps:.1f} | "
            f"{r.avg_duration:.1f} |"
        )
    models = sorted({r.model for r in all_results})
    note = f"\nModel: {', '.join(models)}\n" if models else ""
    return f"# RepoPilot ablation benchmark\n{note}\n{header}" + "\n".join(rows) + "\n"
