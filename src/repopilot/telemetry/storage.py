"""Run-local output policy and atomic artifact writes."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote

_SECRET = re.compile(
    r"(?i)(?:bearer\s+|(?:api[_-]?key|token|password|secret)[\"']?\s*[:=]\s*[\"']?|(?:sk-|vck_|ghp_)(?=\w{12}))[^'\"\s,;&]+"
)


_KEY = r"(?:authorization|cookie|api[_-]?key|password|passwd|secret|token|private_key|credentials?)"
_PRIVATE_KEY = re.compile(rf"(?i)(?:^|[_-]){_KEY}$")
_URI = re.compile(r"(?i)\b([a-z][\w+.-]{0,31}://)[^\s/'\"<>]+@")
_ASSIGNMENT = re.compile(
    r"""(?i)\b([\w-]*(?:PASSWORD|PASSWD|TOKEN|SECRET|API_KEY|PRIVATE_KEY|CREDENTIALS?)\s*[:=]\s*)"""
    r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s,;&]+)"""
)
_HEADER = re.compile(r"(?im)((?:proxy-)?authorization|set-cookie|cookie)\s*:\s*[^\r\n]+")
_STRUCTURED_KEY = re.compile(rf"""(?i)["'](?:[\w.-]*[_-])?{_KEY}["']\s*:""")
_ESCAPE = re.compile(r"""\\(?:u([a-fA-F0-9]{4})|x([a-fA-F0-9]{2})|(["'\\/nrt]))""")
_FOLDED = re.compile(
    r"(?im)\b(?:authorization|cookie)\s*:(?:[ \t]*(?:basic|bearer)?[ \t]*\r?\n|"
    r"[^\r\n]*\r?\n(?:[ \t+]|\S+\s*$))"
)
_PEM = re.compile(
    r"-----BEGIN [\w ]*PRIVATE KEY-----.*?(?:-----END [\w ]*PRIVATE KEY-----|\Z)", re.S
)


def _structured_secret(text: str, *, key=False) -> bool:
    """Use a bounded detection copy, never serialize a decoded value back to source."""

    def decode(match):
        if char := match[3]:
            return {"n": "\n", "r": "\r", "t": "\t"}.get(char, char)
        return chr(int(match[1] or match[2], 16))

    for depth in range(5):
        if key:
            if _PRIVATE_KEY.search(text.strip()):
                return True
        elif (
            _STRUCTURED_KEY.search(text) or _FOLDED.search(text) or (depth and _HEADER.search(text))
        ):
            return True
        if "\\" not in text and "%" not in text:
            return False
        if depth == 4:
            # Do not expose a credential hidden behind further layers of encoding.
            return bool(_ESCAPE.search(text) or re.search(r"%[0-9a-fA-F]{2}", text))
        decoded = _ESCAPE.sub(decode, unquote(text) if "%" in text else text)
        if decoded == text:
            return False
        text = decoded
    return False


def scrub(text: str) -> str:
    # Serialized headers can contain arrays, nested objects, or escaped JSON. Mask the
    # whole field rather than guessing the end of a possibly multiline credential.
    if _structured_secret(text):
        return "[redacted]"
    text = _PEM.sub("[redacted]", text)
    text = _HEADER.sub(r"\1: [redacted]", text)
    text = _URI.sub(r"\1", text)
    text = _ASSIGNMENT.sub(r"\1[redacted]", text)
    return _SECRET.sub("[redacted]", text)


def configured_secrets(config) -> tuple[str, ...]:
    """Match configured credentials even when a subprocess echoes just the value."""
    import shlex

    from repopilot.llm.client import api_key_env_var

    secrets = {config.model.api_key, os.environ.get(api_key_env_var(config.model.provider), "")}
    for line in config.sandbox.shell_init.splitlines():
        try:
            words = shlex.split(line)
        except ValueError:
            continue
        for word in words:
            name, sep, value = word.partition("=")
            if sep and _PRIVATE_KEY.search(name):
                secrets.add(value)
    return tuple(sorted((s for s in secrets if len(s) >= 6), key=len, reverse=True))


def safe(value: Any, key: str = "", *, secrets=()) -> Any:
    if key and _structured_secret(key, key=True) and value is not None and value != "":
        return "[redacted]"
    if isinstance(value, dict):
        return {
            safe(k, secrets=secrets): safe(v, str(k).strip(), secrets=secrets)
            for k, v in value.items()
        }
    if isinstance(value, tuple):
        return tuple(safe(v, secrets=secrets) for v in value)
    if isinstance(value, list):
        return [safe(v, secrets=secrets) for v in value]
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[redacted]")
        cleaned = scrub(value)
        if "%" in value:

            def mask_encoded(match):
                part = match[0]
                decoded = unquote(unquote(part))
                return (
                    "[redacted]"
                    if scrub(decoded) != decoded or any(s in decoded for s in secrets)
                    else part
                )

            cleaned = re.sub(r"\S+", mask_encoded, cleaned)
        return cleaned
    return value


def check_patch(patch: str) -> None:
    if safe(patch) != patch or "[redacted]" in patch:
        raise ValueError("Refusing to persist a sensitive or masked patch")


def atomic(path: Path, content: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(content.encode())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def dependencies():
    from importlib.metadata import PackageNotFoundError, version

    versions = {}
    for package in (
        "docker",
        "packaging",
        "pydantic",
        "httpx",
        "pyyaml",
        "click",
        "tree-sitter",
        "tree-sitter-python",
        "rich",
        "tenacity",
    ):
        try:
            versions[package] = version(package)
        except PackageNotFoundError:
            versions[package] = "unknown"
    return versions


def manifest(config, profile):
    root = Path(__file__).resolve().parents[1]
    verification = {}
    if config.guided:
        verification.update(
            investigation_mode="guided",
            guidance_version=config.guidance_version,
            example_schema_version=1,
            engine="v2",
        )
    if config.v2:
        verification["verification_mode"] = config.verification.mode
        if config.verification.mode == "contextual":
            verification["reviewer_limits"] = config.verification.model_dump(exclude={"mode"})
    return safe(
        dict(
            revision=config.release if config.guided else "v2",
            policy_revision="v2.6" if config.v2 else "v2.2",
            **verification,
            attempt=config.attempt,
            dependencies=dependencies(),
            configuration_hash=digest(config.model_dump_json(exclude={"model": {"api_key"}})),
            profile=profile,
            model=config.model.model_name,
            provider=config.model.provider,
            temperature=None if config.model.provider == "codex_cli" else config.model.temperature,
            budget=config.budget.model_dump(),
            image=config.sandbox.docker_image,
            features=config.features.model_dump(),
            source={
                p.relative_to(root).as_posix(): digest(p.read_text(encoding="utf8"))
                for p in sorted(root.rglob("*.py"))
            },
        )
    )


JOURNAL_LIMIT = 4_000_000


def journal(path: Path, event) -> None:
    used = path.stat().st_size if path.exists() else 0
    if used >= JOURNAL_LIMIT:
        return
    record = event.model_dump(mode="json")
    if len(json.dumps(record)) > 16384:
        record["data"] = {"truncated": True}
    line = json.dumps(safe(record)).encode() + b"\n"
    if used + len(line) > JOURNAL_LIMIT - 256:
        with path.open("a+b") as out:
            offset = max(0, used - 256)
            out.seek(offset)
            if b'"event_type": "journal_full"' in out.read():
                return
            line = (
                json.dumps({"event_type": "journal_full", "data": {"truncated": True}}).encode()
                + b"\n"
            )
            if used + len(line) <= JOURNAL_LIMIT:
                out.write(line)
        return
    with path.open("ab") as out:
        out.write(line)


def load_partial(path):
    """Read only complete event records. An interrupted attempt never grants a verdict."""
    from repopilot.models import AgentState, ExecutionTrace, TraceEvent

    with path.open("rb") as handle:
        raw = handle.read(JOURNAL_LIMIT + 1)
    if len(raw) > JOURNAL_LIMIT:
        raise ValueError("Oversized journal")
    events = []
    truncated = False
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            truncated = True
            break
        event = TraceEvent.model_validate(safe(json.loads(line)))
        events.append(event)
        truncated |= bool(event.data.get("truncated"))
    if not events or events[0].event_type != "attempt_started":
        raise ValueError("Missing attempt record")
    checkpoint = path.parent / "checkpoint.diff"
    checkpoint_hash = ""
    if (
        checkpoint.is_file()
        and not checkpoint.is_symlink()
        and checkpoint.stat().st_size <= 2_000_000
    ):
        checkpoint_hash = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    return ExecutionTrace(
        run_id=events[0].data["run_id"],
        schema_version=2,
        repo="unknown",
        issue="unknown",
        model="unknown",
        base_sha="",
        harness_config="full",
        final_state=AgentState.FAILED,
        stop_reason="incomplete_attempt",
        events=events,
        total_tokens=sum(e.tokens_prompt + e.tokens_completion for e in events),
        manifest={"incomplete": True, "truncated": truncated, "checkpoint_sha256": checkpoint_hash},
    )
