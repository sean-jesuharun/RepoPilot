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
# host, verified). Built from docker/scorer/Dockerfile.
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
    seen = set()
    for task in tasks:
        key = task.instance_id.casefold()
        if not re.fullmatch(r"[a-z0-9_][a-z0-9_.-]*", key) or key.endswith("."):
            raise ValueError("Invalid task identifier")
        if key in seen:
            raise ValueError(f"Duplicate task ID: {task.instance_id}")
        seen.add(key)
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
    base.validate_revision(profile)
    spec = parse_eval_script(task.eval_script)
    init = spec.shell_init or base.sandbox.shell_init
    if (
        base.v2
        and spec.shell_init
        and all(line.startswith("export ") for line in spec.shell_init.splitlines())
    ):
        init = "\n".join(filter(None, [base.sandbox.shell_init, spec.shell_init]))
    sandbox = base.sandbox.model_copy(
        update={
            "docker_image": task.image_name,
            "workspace_dir": SWEBENCH_WORKSPACE,
            "shell_init": init,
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
    config = base.model_copy(update=updates)
    if spec.test_command:
        config._command_pins = config._command_pins | {"test_command"}
    return config


# --- Results ---


class TaskResult(BaseModel):
    """The outcome of one task under one profile."""

    task_id: str
    # Set by the official SWE-bench harness; None until evaluated.
    resolved: bool | None = None
    # The agent's own verification (reproduction script + existing tests).
    agent_verified: bool = False
    candidate_hash: str = ""
    check_verdict: str = "unknown"
    scoring_status: str = "not_evaluated"
    launched: bool = True
    submitted: bool = False
    interrupted: bool = False
    scorer_evidence: dict[str, Any] = Field(default_factory=dict)
    disagreement: bool | None = None
    first_edit_seconds: float | None = None
    first_symptom_seconds: float | None = None
    first_pass_seconds: float | None = None
    remaining_tokens_at_edit: int | None = None
    check_seconds: float = 0
    evidence_misses: int = 0
    phase_usage: dict[str, dict[str, int]] = {}
    blocked_shell: int = 0
    blocked_edits: int = 0
    recovery_attempts: int = 0
    first_edit_step: int | None = None
    first_symptom_step: int | None = None
    checkpoints: int = 0
    retrievals: int = 0
    stop_reason: str = ""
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
    graded_count: int = 0
    launched_count: int = 0
    interrupted_count: int = 0
    harness_revision: str = "legacy"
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


def phase_metrics(trace):
    usage = {}
    if trace.contextual_verification:
        usage["REVIEW"] = {"calls": 0, "tokens": 0, "duration_ms": 0, "estimated": 0}
    steps = 0
    metrics = {"phase_usage": usage}
    spent = 0
    cap = trace.manifest.get("budget", {}).get("max_total_tokens")
    start = trace.events[0].timestamp if trace.events else None
    for e in trace.events:
        kind = e.event_type
        seconds = round((e.timestamp - start).total_seconds(), 3)
        spent += e.tokens_completion + e.tokens_prompt
        if (kind == "verification" and e.data.get("passed")) or (
            kind == "verification_decision"
            and e.data.get("decision", {}).get("action") == "complete"
        ):
            metrics.setdefault("first_pass_seconds", seconds)
        if kind in {"base_check", "check"}:
            metrics["check_seconds"] = (
                metrics.get("check_seconds", 0)
                + e.data.get("result", e.data).get("duration_ms", 0) / 1000
            )
        if kind == "retrieval" and not e.data.get("hit"):
            metrics["evidence_misses"] = metrics.get("evidence_misses", 0) + 1
        if kind == "llm_call":
            if e.data.get("role") == "reviewer" and "REVIEW" in usage:
                phase = usage["REVIEW"]
                phase["duration_ms"] += round(e.duration_ms)
                phase["estimated"] += int(not e.data.get("usage_known"))
                phase["calls"] += 1
                phase["tokens"] += e.tokens_prompt + e.tokens_completion
                continue
            steps += 1
            state = e.state.value if e.state else "unknown"
            phase = usage.setdefault(state, dict(calls=0, tokens=0))
            phase["calls"] += 1
            phase["tokens"] += e.tokens_prompt + e.tokens_completion
        if kind == "example" and e.data.get("confirmed"):
            metrics.setdefault("first_symptom_step", steps)
            metrics.setdefault("first_symptom_seconds", seconds)
        if kind == "checkpoint" and e.data.get("hash"):
            metrics.setdefault("first_edit_step", steps)
            metrics.setdefault("first_edit_seconds", seconds)
            if cap:
                metrics.setdefault("remaining_tokens_at_edit", max(0, cap - spent))
        key = {"recovery": "recovery_attempts", "retrieval": "retrievals"}.get(kind)
        if kind == "progress" and e.data.get("idle") == 3:
            key = "checkpoints"
        if kind == "governance_block":
            name = e.data.get("tool_name")
            if name == "run_command":
                key = "blocked_shell"
            elif name in ("edit_file", "create_file", "move_source"):
                key = "blocked_edits"
        if key:
            metrics[key] = metrics.get(key, 0) + 1
    return metrics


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
        self.base_config = base_config or HarnessConfig()
        self.base_config.validate_revision(profile)
        root = Path(output_dir)
        if self.base_config.v2:
            import uuid

            root = root / self.base_config.release / uuid.uuid4().hex
        self.output_dir = root / profile
        self.max_workers = max(1, max_workers)
        self.dataset_name = dataset_name
        self.loop_factory = loop_factory or AgentLoop
        self.reporter = ReportGenerator()
        self.campaign_stop = asyncio.Event()

    @property
    def predictions_path(self) -> Path:
        return self.output_dir / "predictions.jsonl"

    async def run_all(self) -> BenchmarkResults:
        """Run every task (up to ``max_workers`` at once), write predictions, aggregate."""
        self.output_dir.mkdir(parents=True, exist_ok=not self.base_config.v2)
        semaphore = asyncio.Semaphore(self.max_workers)
        patches: dict[str, str] = {}

        async def guarded(task: SWEBenchTask) -> TaskResult:
            async with semaphore:
                if self.campaign_stop.is_set():
                    return TaskResult(
                        task_id=task.instance_id,
                        final_state=AgentState.FAILED,
                        launched=False,
                        scoring_status="not_launched",
                        error="provider_interrupted: campaign paused",
                    )
                result, patch = await self._run_task(task)
                result.interrupted = result.error.startswith(
                    ("provider_interrupted", "ModelError:", "usage_unknown:")
                )
                if result.interrupted and self.base_config.v2:
                    result.scoring_status = "provider_interrupted"
                    if "402" in result.error:
                        self.campaign_stop.set()
                    if self.campaign_stop.is_set():
                        from repopilot.telemetry.storage import atomic

                        atomic(
                            self.output_dir / "campaign_paused.json",
                            json.dumps(
                                {
                                    "reason": "HTTP 402"
                                    if "402" in result.error
                                    else "provider_interrupted",
                                    "task": task.instance_id,
                                }
                            ),
                        )
                else:
                    patches[task.instance_id] = patch
                    result.submitted = True
                return result

        results = list(await asyncio.gather(*(guarded(t) for t in self.tasks)))
        self.write_predictions(patches, authorized={r.task_id: r.candidate_hash for r in results})
        return self.aggregate_results(results)

    async def run_single(self, task: SWEBenchTask) -> TaskResult:
        """Run the agent on one task and save its artifacts."""
        result, _ = await self._run_task(task)
        return result

    async def _run_task(self, task: SWEBenchTask) -> tuple[TaskResult, str]:
        from repopilot.telemetry.storage import digest, safe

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
            if config.v2:
                from repopilot.telemetry.storage import manifest

                if getattr(loop, "llm", None):
                    loop.llm.campaign_stop = self.campaign_stop
                metadata = manifest(config, self.profile)
                metadata["task_hash"] = digest(task.model_dump_json())
                loop.tracer.configure_v2(metadata, task_dir)
            trace: ExecutionTrace = await loop.run()
        except Exception as err:  # One broken task must not stop the benchmark.
            return (
                TaskResult(
                    task_id=task.instance_id,
                    duration_seconds=round(time.monotonic() - start, 1),
                    final_state=AgentState.FAILED,
                    error=safe(f"{type(err).__name__}: {err}"),
                ),
                "",
            )
        description = self.reporter.generate_pr_description(
            trace, trace.issue if config.v2 else task.problem_statement, trace.patch_diff
        )
        self.reporter.save_artifacts(task_dir, trace.patch_diff, description, trace)
        facts = run_facts(trace)
        outcome = getattr(loop, "outcome", None)
        return (
            TaskResult(
                task_id=task.instance_id,
                agent_verified=trace.resolved,
                candidate_hash=trace.candidate_hash,
                **(phase_metrics(trace) if config.v2 else {}),
                stop_reason=trace.stop_reason,
                check_verdict=trace.check_verdict,
                governance_violations=len(facts["tampered"]),
                governance_blocks=facts["governance_blocks"],
                total_tokens=trace.total_tokens,
                total_steps=facts["steps"],
                duration_seconds=round(trace.total_duration_ms / 1000, 1),
                final_state=trace.final_state,
                patch_empty=not trace.patch_diff.strip(),
                error=trace.stop_reason
                if config.v2 and not trace.resolved
                else safe(getattr(outcome, "failure_reason", "") or facts["failure_reason"]),
            ),
            trace.patch_diff,
        )

    def write_predictions(
        self, patches: dict[str, str], *, authorized: dict[str, str] | None = None
    ) -> Path:
        """Write ``predictions.jsonl`` in the SWE-bench harness format."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        model_name = f"repopilot-{self.profile}__{self.model}"
        if self.base_config.v2:
            from repopilot.telemetry.storage import atomic, check_patch, digest

            if set(patches) - {t.instance_id for t in self.tasks}:
                raise ValueError("Prediction has unknown task ID")
            rows = []
            for task in self.tasks:
                key = task.instance_id
                if key not in patches:
                    continue
                check_patch(patches[key])
                if patches[key]:
                    artifact = self.output_dir / key / "patch.diff"
                    if (
                        not authorized
                        or authorized.get(key) != digest(patches[key])
                        or not artifact.is_file()
                        or artifact.read_bytes() != patches[key].encode()
                    ):
                        raise ValueError("Prediction does not match authorized artifact")
                elif authorized and authorized.get(key):
                    raise ValueError("Missing authorized patch")
                row = json.dumps(
                    dict(
                        instance_id=key,
                        model_name_or_path=self.base_config.release + "-" + model_name,
                        model_patch=patches[key],
                    )
                )
                if digest(json.loads(row)["model_patch"]) != digest(patches[key]):
                    raise ValueError("Prediction changed during serialization")
                rows.append(row + "\n")
            atomic(self.predictions_path, "".join(rows))
            self.verify_predictions(patches, authorized or {})
            return self.predictions_path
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

    def verify_predictions(self, expected, authorized):
        records = [json.loads(line) for line in self.predictions_path.read_bytes().splitlines()]
        if len(records) != len(expected) or {r["instance_id"] for r in records} != set(expected):
            raise ValueError("Prediction membership mismatch")
        from repopilot.telemetry.storage import digest

        for record in records:
            key, patch = record["instance_id"], record["model_patch"]
            expected_digest = authorized.get(key, "")
            if patch != expected[key] or (digest(patch) if patch else "") != expected_digest:
                raise ValueError("Persisted prediction digest mismatch")

    def aggregate_results(self, results: list[TaskResult]) -> BenchmarkResults:
        """Totals and rates for this profile.

        V2 grades only explicit results. Launch averages exclude work that never started.
        """
        total = len(results)
        evaluated = bool(results) and all(r.resolved is not None for r in results)
        attempts = [r for r in results if r.launched]
        graded = sum(r.resolved is not None for r in attempts)
        denominator = graded if self.base_config.v2 else total
        resolved = sum(1 for r in results if r.resolved)
        verified = sum(1 for r in results if r.agent_verified)
        return BenchmarkResults(
            profile=self.profile,
            harness_revision=self.base_config.release,
            model=self.model,
            total_tasks=total,
            evaluated=evaluated,
            resolved=resolved,
            graded_count=graded,
            resolve_rate=round(resolved / denominator, 4) if denominator else 0.0,
            agent_verified=verified,
            agent_verified_rate=round(verified / len(attempts), 4) if attempts else 0.0,
            avg_tokens=_mean([r.total_tokens for r in attempts]),
            avg_steps=_mean([r.total_steps for r in attempts]),
            avg_duration=_mean([r.duration_seconds for r in attempts]),
            governance_violations=sum(r.governance_violations for r in results),
            governance_blocks=sum(r.governance_blocks for r in results),
            stagnation_count=sum(1 for r in results if r.error.startswith("stagnation")),
            budget_exhaustion_count=sum(
                1 for r in results if r.error.startswith("budget_exhausted")
            ),
            empty_patch_count=sum(
                1 for r in results if r.patch_empty and r.launched and not r.interrupted
            ),
            launched_count=sum(r.launched for r in results),
            interrupted_count=sum(r.interrupted for r in results),
            results=results,
        )

    # --- Official evaluation ---

    def evaluation_command(
        self, run_id: str, scorer: str = "docker", *, submitted_ids: list[str] | None = None
    ) -> list[str]:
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
            *(submitted_ids if submitted_ids is not None else [t.instance_id for t in self.tasks]),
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
        if self.base_config.v2:
            submitted = [item for item in results.results if item.submitted]
            if not submitted:
                return results
            expected = {
                item.task_id: (
                    (self.output_dir / item.task_id / "patch.diff").read_bytes().decode()
                    if item.candidate_hash
                    else ""
                )
                for item in submitted
            }
            self.verify_predictions(expected, {r.task_id: r.candidate_hash for r in submitted})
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
                    f"-t {SCORER_IMAGE} docker/scorer"
                )
        try:
            completed = runner(
                self.evaluation_command(
                    run_id,
                    scorer,
                    submitted_ids=[r.task_id for r in submitted] if self.base_config.v2 else None,
                ),
                cwd=self.output_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        finally:
            _remove_harness_containers(run_id, runner)
        from repopilot.telemetry.storage import atomic, safe

        log = (completed.stdout or "") + (completed.stderr or "")
        atomic(self.output_dir / "evaluation.log", safe(log) if self.base_config.v2 else log)
        report = find_harness_report(self.output_dir, run_id)
        if completed.returncode != 0 or report is None:
            raise RuntimeError(
                f"SWE-bench evaluation failed (exit {completed.returncode}); see "
                f"{self.output_dir / 'evaluation.log'}"
            )
        if not self.base_config.v2:
            return apply_harness_report(results, json.loads(report.read_text(encoding="utf-8")))
        try:
            data = _read_score_object(report)
            details = data.setdefault("details", {})
            if not isinstance(details, dict):
                raise ValueError("Invalid scorer details")
            for path in (self.output_dir / "logs" / "run_evaluation" / run_id).glob(
                "*/*/report.json"
            ):
                incoming = _read_score_object(path)
                if incoming.keys() & details.keys():
                    raise ValueError("Duplicate scorer detail")
                details.update(incoming)
        except (ValueError, OSError, RecursionError):
            return _score_v2(results, None)
        return apply_harness_report(results, data)

    def save_report(self, results: BenchmarkResults) -> dict[str, Path]:
        """Write ``results.json`` and a Markdown ``summary.md`` for this profile."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        json_path = self.output_dir / "results.json"
        from repopilot.telemetry.storage import atomic

        atomic(json_path, results.model_dump_json(indent=2))
        md_path = self.output_dir / "summary.md"
        summary = render_comparison([results])
        if self.base_config.v2:
            summary += (
                f"\n## {self.base_config.release.upper()} verification\n\n"
                "| Task | Stop | Check | Candidate | Scoring |"
                "\n|---|---|---|---|---|\n"
            )
            for item in results.results:
                stop = item.stop_reason.split(":", 1)[0]
                summary += (
                    f"| {item.task_id} | {stop} | {item.check_verdict} | "
                    f"{item.candidate_hash[:12]} | {item.scoring_status} |\n"
                )
            summary += (
                f"\nLaunched {results.launched_count} of {results.total_tasks}. "
                f"Interrupted {results.interrupted_count}. Graded {results.graded_count}.\n"
            )
            summary += (
                "\n| Task | Launched | Submitted | Local vs scorer | "
                "Checks (s) | Tokens left at edit |\n"
            )
            summary += "|---|---|---|---|---|---|\n"
            for item in results.results:
                agreement = {True: "disagree", False: "agree", None: "unknown"}[item.disagreement]
                remaining = item.remaining_tokens_at_edit
                summary += (
                    f"| {item.task_id} | {item.launched} | {item.submitted} | "
                    f"{agreement} | {item.check_seconds:.2f} | "
                    f"{remaining if remaining is not None else 'unknown'} |\n"
                )
        reviewed = [i for i in results.results if "REVIEW" in i.phase_usage]
        if reviewed:
            summary += (
                "\n| Task | Solver calls | Review calls | Review tokens | "
                "Estimated calls | Review ms | Total tokens |\n"
            )
            summary += "|---|---|---|---|---|---|---|\n"
            for item in reviewed:
                stats = item.phase_usage["REVIEW"]
                summary += (
                    f"| {item.task_id} | {item.total_steps - stats['calls']} | "
                    f"{stats['calls']} | {stats['tokens']} | {stats['estimated']} | "
                    f"{stats['duration_ms']} | {item.total_tokens} |\n"
                )
        atomic(md_path, summary)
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


def _read_score_object(path: Path) -> dict:
    def unique(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError("Duplicate scorer key")
        return obj

    data = json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError("Invalid scorer report")
    return data


def _valid_score_report(report):
    """Validate all outcome lists before assigning even one positive grade."""

    def valid_id(value):
        return (
            isinstance(value, str)
            and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", value)
            and not value.endswith(".")
        )

    if not isinstance(report, dict):
        return False
    for field, ids in report.items():
        if not isinstance(field, str):
            return False
        if not field.endswith("_ids"):
            continue
        if not isinstance(ids, list) or not all(valid_id(i) for i in ids):
            return False
        if len({i.casefold() for i in ids}) != len(ids):
            return False
        count = report.get(field.removesuffix("_ids") + "_instances", len(ids))
        if type(count) is not int or count != len(ids):
            return False
    for key in ("details", "failure_reasons"):
        records = report.get(key, {})
        if not isinstance(records, dict) or not all(valid_id(i) for i in records):
            return False
    return all(
        isinstance(detail, dict)
        and isinstance(detail.get("resolved", False), bool)
        and isinstance(detail.get("tests_status", {}), dict)
        for detail in report.get("details", {}).values()
    )


def _score_v2(results, report):
    from repopilot.telemetry.storage import safe

    groups = {
        "resolved_ids": "graded_pass",
        "unresolved_ids": "graded_failure",
        "empty_patch_ids": "skipped_empty",
        "error_ids": "evaluator_error",
        "incomplete_ids": "incomplete",
        "infra_failure_ids": "infrastructure_failure",
        "ambiguous_failure_ids": "ambiguous_failure",
    }
    invalid = not _valid_score_report(report)
    if invalid:
        report = {}
    memberships = {field: set(report.get(field, [])) for field in groups}
    tasks = []
    for r in results.results:
        key = r.task_id
        matches = [field for field in groups if key in memberships[field]]
        detail = (report.get("details") or {}).get(key, {})
        reasons = report.get("failure_reasons") or {}
        evidence = {
            "lists": matches,
            "reason": reasons.get(key) if isinstance(reasons, dict) else None,
            "tests": detail.get("tests_status", {}),
            "detail_resolution": detail.get("resolved"),
        }
        if not r.launched:
            status = "not_launched"
        elif r.interrupted or r.error.startswith("provider_interrupted"):
            status = "provider_interrupted"
        elif invalid:
            status = "evaluator_error"
            evidence["reason"] = "invalid_scorer_report"
        elif not matches:
            status = "missing_result"
        elif len(matches) > 1:
            status = "contradictory"
        else:
            status = groups[matches[0]]
        resolved = {"graded_pass": True, "graded_failure": False}.get(status)
        if resolved is not None:
            evidence["detail_conflict"] = detail.get("resolved", resolved) != resolved
        tasks.append(
            r.model_copy(
                update={
                    "resolved": resolved,
                    "scoring_status": status,
                    "disagreement": r.agent_verified != resolved if resolved is not None else None,
                    "scorer_evidence": safe(evidence),
                }
            )
        )
    graded = sum(t.resolved is not None for t in tasks)
    wins = sum(t.resolved is True for t in tasks)
    return results.model_copy(
        update={
            "results": tasks,
            "resolved": wins,
            "graded_count": graded,
            "evaluated": bool(graded) and graded == len(tasks),
            "resolve_rate": round(wins / graded, 4) if graded else 0.0,
        }
    )


def paired_outcomes(before, after):
    """Summarize a pre-matched cohort. Availability failures never form a pair."""
    from statistics import median

    def outcomes(group):
        result = {}
        for item in group.results:
            available = (
                item.launched
                and not item.interrupted
                and not item.error.startswith("provider_interrupted")
            )
            if (
                available
                and item.scoring_status in {"graded_pass", "graded_failure"}
                and item.resolved is not None
            ):
                result[item.task_id] = item
            elif (
                available
                and item.patch_empty
                and (item.stop_reason or item.error).startswith(
                    ("budget_exhausted", "setup_blocked", "SandboxError: setup_blocked")
                )
            ):
                result[item.task_id] = item.model_copy(update={"resolved": False})
        return result

    a, b = outcomes(before), outcomes(after)
    pairs = a.keys() & b.keys()
    joint = [key for key in pairs if a[key].resolved and b[key].resolved]
    counts = {"wins": 0, "losses": 0, "both": 0, "neither": 0}
    for key in pairs:
        x, y = a[key].resolved, b[key].resolved
        counts[("both" if x else "neither") if x == y else ("wins" if y else "losses")] += 1
    all_ids = {r.task_id for group in (before, after) for r in group.results}

    def efficiency(group, index):
        return {
            **{
                field: median(getattr(index[key], field) for key in joint) if joint else None
                for field in ("total_steps", "total_tokens", "duration_seconds")
            },
            "tokens_per_resolution": sum(r.total_tokens for r in group.results) / group.resolved
            if group.resolved
            else None,
        }

    return dict(
        **counts,
        pairs=len(pairs),
        excluded=sorted(all_ids - pairs),
        before=efficiency(before, a),
        after=efficiency(after, b),
    )


def apply_harness_report(results: BenchmarkResults, report: dict[str, Any]) -> BenchmarkResults:
    """Set ``resolved`` on every task from a SWE-bench ``results.json``.

    V2 requires explicit scorer evidence. Legacy imports preserve historical scoring.
    """
    if results.harness_revision in ("v2", "v3", "v3.1"):
        return _score_v2(results, report)
    resolved_ids = set(report.get("resolved_ids", []))
    tasks = []
    for r in results.results:
        resolved = r.task_id in resolved_ids
        status = "graded_pass" if resolved else "graded_failure"
        if not resolved:
            if r.task_id in report.get("error_ids", []):
                status = "evaluator_error"
            elif r.task_id in report.get("empty_patch_ids", []):
                status = "skipped_empty"
            elif r.task_id in report.get("incomplete_ids", []):
                status = "incomplete"
        tasks.append(r.model_copy(update={"resolved": resolved, "scoring_status": status}))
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
        if r.harness_revision in ("v2", "v3", "v3.1") and not r.evaluated and r.graded_count:
            resolved = f"{r.resolved}/{r.graded_count} graded (partial)"
        label = f" ({r.harness_revision})" if r.harness_revision in ("v2", "v3", "v3.1") else ""
        rows.append(
            f"| {r.profile}{label} | "
            f"{r.total_tasks} | {resolved} | "
            f"{r.agent_verified} ({r.agent_verified_rate:.0%}) | {r.governance_violations} | "
            f"{r.governance_blocks} | {r.stagnation_count} | {r.budget_exhaustion_count} | "
            f"{r.empty_patch_count} | {r.avg_tokens:,.0f} | {r.avg_steps:.1f} | "
            f"{r.avg_duration:.1f} |"
        )
    models = sorted({r.model for r in all_results})
    note = f"\nModel: {', '.join(models)}\n" if models else ""
    return f"# RepoPilot ablation benchmark\n{note}\n{header}" + "\n".join(rows) + "\n"
