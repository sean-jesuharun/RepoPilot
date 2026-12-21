"""Test and lint command discovery (plan Appendix A, gap G5, suggestion S1).

Priority chain for the test command:

1. ``repopilot.yaml`` (validated by :class:`RepoManifest`)
2. ``pyproject.toml`` with ``[tool.pytest.ini_options]`` -> ``python -m pytest``
3. ``pytest.ini`` -> ``python -m pytest``
4. ``setup.cfg`` with ``[tool:pytest]`` -> ``python -m pytest``
5. ``Makefile`` with a ``test:`` target -> ``make test``
6. Fallback -> ``python -m pytest``

pytest reads ``testpaths`` and ``addopts`` from those files itself, so they're not
copied into the command. A ``repopilot.yaml`` that doesn't validate is reported and
ignored, so a typo can't silently change commands.
"""

from __future__ import annotations

import configparser
import re
import tomllib
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

DEFAULT_TEST_COMMAND = "python -m pytest"
DISCOVERY_FILES = ("repopilot.yaml", "pyproject.toml", "pytest.ini", "setup.cfg", "Makefile")
_MAKE_TEST_TARGET = re.compile(r"^test\s*:", re.MULTILINE)


class RepoManifest(BaseModel):
    """Schema of the optional ``repopilot.yaml`` manifest (plan Appendix A)."""

    model_config = ConfigDict(extra="forbid")

    test_command: str | None = None
    lint_command: str | None = None
    install_command: str | None = None  # Recorded only: the sandbox has no network.
    python_version: str | None = None


class DiscoveredEnvironment(BaseModel):
    """What discovery found."""

    test_command: str
    lint_command: str | None  # None: keep the harness default.
    source: str  # Which file decided, e.g. "pyproject.toml" or "default".
    notes: list[str] = []


def discover_commands(files: dict[str, str | None]) -> DiscoveredEnvironment:
    """Pick test and lint commands from the contents of the discovery files.

    Args:
        files: ``{name: content}`` for the names in ``DISCOVERY_FILES``; a missing file
            maps to None (or is absent).
    """
    notes: list[str] = []
    manifest_text = files.get("repopilot.yaml")
    if manifest_text is not None:
        try:
            data: Any = yaml.safe_load(manifest_text) or {}
            manifest = RepoManifest.model_validate(data)
        except (yaml.YAMLError, ValidationError) as err:
            notes.append(f"repopilot.yaml ignored: {str(err).splitlines()[0]}")
        else:
            if manifest.install_command:
                notes.append("repopilot.yaml install_command not run (the sandbox has no network)")
            if manifest.test_command:
                return DiscoveredEnvironment(
                    test_command=manifest.test_command,
                    lint_command=manifest.lint_command,
                    source="repopilot.yaml",
                    notes=notes,
                )
            lint_override = manifest.lint_command
            if lint_override:
                notes.append("repopilot.yaml sets lint_command only")
                return DiscoveredEnvironment(
                    test_command=_discover_test_command(files, notes)[0],
                    lint_command=lint_override,
                    source="repopilot.yaml",
                    notes=notes,
                )

    test_command, source = _discover_test_command(files, notes)
    return DiscoveredEnvironment(
        test_command=test_command, lint_command=None, source=source, notes=notes
    )


def _discover_test_command(files: dict[str, str | None], notes: list[str]) -> tuple[str, str]:
    pyproject = files.get("pyproject.toml")
    if pyproject is not None:
        try:
            parsed = tomllib.loads(pyproject)
        except tomllib.TOMLDecodeError as err:
            notes.append(f"pyproject.toml not parsed: {err}")
        else:
            if "ini_options" in parsed.get("tool", {}).get("pytest", {}):
                return DEFAULT_TEST_COMMAND, "pyproject.toml"
    if files.get("pytest.ini") is not None:
        return DEFAULT_TEST_COMMAND, "pytest.ini"
    setup_cfg = files.get("setup.cfg")
    if setup_cfg is not None:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read_string(setup_cfg)
        except configparser.Error as err:
            notes.append(f"setup.cfg not parsed: {err}")
        else:
            if parser.has_section("tool:pytest"):
                return DEFAULT_TEST_COMMAND, "setup.cfg"
    makefile = files.get("Makefile")
    if makefile is not None and _MAKE_TEST_TARGET.search(makefile):
        return "make test", "Makefile"
    return DEFAULT_TEST_COMMAND, "default"
