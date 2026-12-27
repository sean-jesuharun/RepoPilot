"""Fail closed on unsupported Python. No issue text is executed."""

import ast
import re
from pathlib import PurePosixPath

from repopilot.exceptions import SandboxError
from repopilot.sandbox.governance import matches_protected_pattern
from repopilot.verification.contextual.requirements import _call, _expected_errors, visible_cases


async def inventory(loop, missing, *, separate_collection=False):
    """Inspect the full pinned Git tree, never a model-supplied path or a subset."""
    if not missing or len(missing) > 4:
        return {}
    sha = loop.outcome.base_sha
    if not re.fullmatch("[a-f0-9]{40,64}", sha):
        return {}
    try:
        code, out, _ = await loop.sandbox.exec_as_agent(
            loop.container_id, f"git ls-tree -rz --name-only {sha} && printf END", timeout=5
        )
    except SandboxError:
        return {}
    if code or len(out) > 2_000_000 or not out.endswith("\0END") or "\ufffd" in out:
        return {}
    names = {PurePosixPath(path).name.casefold() for path in out.split("\0")[:-1]}
    configured = bool(
        {
            "conftest.py",
            "pytest_plugins.py",
            "pytest.ini",
            "setup.cfg",
            "tox.ini",
            "pyproject.toml",
        }
        & names
    )
    if configured and not separate_collection:
        return {}
    absent = "file_absent_collection_unknown" if configured else "absent"
    return {
        key: ("present" if PurePosixPath(key.split("::")[0]).name.casefold() in names else absent)
        for key in missing
    }


def spans(issue, subject, test=False):
    """Preserve every occurrence, including directives outside the transcript."""
    result = []
    for line_number, line in enumerate(issue.splitlines(), 1):
        if subject in line if test else subject in visible_cases(line):
            result.append((line_number, line.strip()))
    return result


def transcript(issue, name):
    if not re.fullmatch(r"test_\w+\.py::test_\w+", name):
        return False
    matches = spans(issue, name, True)
    if not matches:
        return False
    pattern = rf"(?:FAILED {re.escape(name)}(?: - .+)?|{re.escape(name)} FAILED(?:\s+\[\s*\d+%\])?)"
    fenced = False
    output = False
    for line in issue.splitlines():
        if line.strip().startswith("```"):
            if not re.fullmatch(r"`{3}" + ("" if fenced else r"\w*"), line.strip()):
                return False
            fenced = not fenced
            output = False
        if fenced and "test session starts" in line:
            output = True
        if name in line and (not output or not re.fullmatch(pattern, line.strip())):
            return False
        if (name.split("::")[1] in line or name.split("::")[0] in line) and not (
            name in line or line.strip() == f"def {name.split('::')[1]}():"
        ):
            return False
    return (
        not fenced
        and len(matches) == 1
        and not re.search(
            r"\b(must|shall|required|run|ensure|mandatory|collect|execute|include|retain|keep)\b",
            issue,
            re.I,
        )
    )


def session_reference(issue, name):
    """Recognize repeated reporter output for review. Never authorizes removing a test."""
    if not re.fullmatch(r"test_\w+\.py::test_\w+", name):
        return False
    path, func = name.split("::")
    session = fenced = seen = False
    row = rf"(?:FAILED {re.escape(name)}(?: - .+)?|{re.escape(name)} FAILED(?:\s+\[\s*\d+%\])?)"
    for original in issue.splitlines():
        line = original.strip()
        if re.fullmatch(r"\x60{3}\w*", line):
            session = False
            fenced = not fenced
        if fenced and re.fullmatch(r"=+\s*test session starts\s*=+", line):
            session = True
        if name in line:
            if not session or not re.fullmatch(row, line):
                return False
            seen = True
        elif path in line and not (session and re.match(rf"{re.escape(path)}:\d+:", line)):
            return False
        if func in line and re.search(
            r"\b(must|require\w*|run|execute|collect|keep|ensure)\b", line, re.I
        ):
            return False
    return seen and not fenced


def failure_site(output, path, node):
    """Use only runner coordinates inside this pinned test. Never copy log text."""
    path_rx = re.escape(path)
    frame = rf'^\s*File "(?:[^"\n]*/)?{path_rx}", line (\d{{1,8}}), in {re.escape(node.name)}\s*$'
    location = rf"^(?:[^\s:]+/)?{path_rx}:(\d{{1,8}}):"
    numbers = {
        int(i)
        for pattern in (frame, location)
        for i in re.findall(pattern, output, re.M)
        if node.lineno <= int(i) <= node.end_lineno
    }
    if len(numbers) != 1:
        return ""
    return f" (runner reported line {numbers.pop()})"


async def assertions(loop, failures, output=""):
    """Only inspect protected test functions from the immutable revision."""
    sha = loop.outcome.base_sha
    result = {}
    if not re.fullmatch("[a-f0-9]{40,64}", sha) or len(failures) > 4:
        return result
    for key, _ in failures:
        path, sep, name = key.partition("::")
        name = name.split("[")[0]
        if not (
            sep
            and re.fullmatch(r"[\w/-]+\.py", path)
            and not path.startswith(("/", "-"))
            and not {
                "evaluator",
                "evaluation",
                "hidden_tests",
                "reference_patches",
                "swebench",
            }.intersection(PurePosixPath(path.casefold()).parts)
            and matches_protected_pattern(path)
            and re.fullmatch(r"(?:\w+::)?test_\w+", name)
        ):
            continue
        try:
            code, out, _ = await loop.sandbox.exec_as_agent(
                loop.container_id, f"git cat-file blob {sha}:{path}", timeout=5
            )
            if code or len(out) > 512000:
                continue
            tree = ast.parse(out)
            items = tree.body
            if "::" in name:
                cls, name = name.split("::")
                items = [
                    n
                    for c in items
                    if isinstance(c, ast.ClassDef) and c.name == cls
                    for n in c.body
                ]
            matches = [n for n in items if isinstance(n, ast.FunctionDef) and n.name == name]
            if len(matches) == 1:
                node = matches[0]
                source = ast.get_source_segment(out, node)
                if (
                    source
                    and len(source) <= 2048
                    and any(
                        isinstance(n, ast.Assert)
                        or (
                            isinstance(n, ast.Call)
                            and getattr(n.func, "attr", "") in ("raises", "assertRaises")
                        )
                        for n in ast.walk(node)
                    )
                ):
                    site = failure_site(output, path, node)
                    result[key] = f"{path}:{node.lineno}{site}\n{source}"
        except (SandboxError, SyntaxError, ValueError, RecursionError):
            continue
    return result


def diagnostic(issue, case):
    lines = spans(issue, case)
    return bool(lines) and all(re.match(r"^[\w.]+(?:Error|Exception): ", line) for _, line in lines)


def strengthened(original, arguments, missing):
    """A repair may only append explicit scalar assertions for the missing inputs."""
    source = arguments.get("script")
    if (
        not isinstance(source, str)
        or len(source) > 24000
        or arguments.get("expected_error") != original.expected_error
        or not source.startswith(original.script.rstrip() + "\n")
    ):
        return False
    try:
        prior = ast.parse(original.script).body
        body = ast.parse(source).body
    except (ValueError, SyntaxError, RecursionError):
        return False
    if ast.dump(ast.Module(body=prior, type_ignores=[])) != ast.dump(
        ast.Module(body=body[: len(prior)], type_ignores=[])
    ):
        return False
    checks = body[len(prior) :]
    cases = set()
    for stmt in checks:
        if not (
            isinstance(stmt, ast.Assert)
            and isinstance(stmt.test, ast.Compare)
            and len(stmt.test.ops) == 1
            and isinstance(stmt.test.ops[0], ast.Eq)
            and isinstance(stmt.test.comparators[0], ast.Constant)
            and (stmt.msg is None or isinstance(stmt.msg, ast.Constant))
        ):
            return False
        cases.add(_call(stmt.test.left))
    return len(checks) == len(missing) and cases == set(missing) and "" not in cases


def witness(script, expected):
    """One imported operation, one constant oracle and an unhandled base assertion.

    No helper functions, branching, aliases, attribute mutation or redefinition.
    The exact base error must originate from the final assertion.
    """
    try:
        body = ast.parse(script).body
    except (ValueError, SyntaxError, RecursionError):
        return None
    if len(body) != 3:
        return None
    imp, bind, check = body
    if not (
        isinstance(imp, ast.ImportFrom)
        and imp.module
        and not imp.level
        and len(imp.names) == 1
        and not imp.names[0].asname
        and isinstance(bind, ast.Assign)
        and len(bind.targets) == 1
        and isinstance(bind.targets[0], ast.Name)
        and isinstance(bind.value, ast.Call)
        and isinstance(bind.value.func, ast.Name)
        and bind.value.func.id == imp.names[0].name
        and bind.targets[0].id != imp.names[0].name
        and isinstance(check, ast.Assert)
        and isinstance(check.msg, ast.Constant)
        and isinstance(check.msg.value, str)
        and expected == "AssertionError: " + check.msg.value
    ):
        return None
    expr = check.test
    if not (
        isinstance(expr, ast.Compare)
        and len(expr.ops) == 1
        and isinstance(expr.ops[0], ast.Eq)
        and isinstance(expr.left, ast.Name)
        and expr.left.id == bind.targets[0].id
        and isinstance(expr.comparators[0], ast.Constant)
    ):
        return None
    case = _call(bind.value)
    if not case:
        return None
    return case, check.lineno, ast.unparse(check.test), repr(expr.comparators[0].value)


def links(loop, snapshot):
    """Return only confirmation candidates. An inference alone never clears an ID."""
    hit = witness(loop.example.script, loop.example.expected_error)
    if not hit or snapshot.passed or any(f.severity == "block" for f in snapshot.findings):
        return ()
    case, _, _, literal = hit
    issue = loop.issue_text
    if _expected_errors(issue, {case}) or re.search(r"\braise[sd]?\b", issue, re.I):
        return ()
    # Require an explicit public oracle, not merely the solver's expected value.
    statement = f"assert {case} == {literal}"
    if [s for _, s in spans(issue, case)] != [statement]:
        return ()
    if len(visible_cases(issue)) != 1 or any(
        f.reason not in ("missing_test", "missing_case") for f in snapshot.findings
    ):
        return ()
    proven = []
    for f in snapshot.findings:
        if f.reason == "missing_case" and f.subject == case:
            proven.append(f.id)
        if f.reason == "missing_test" and transcript(issue, f.subject):
            fn = f.subject.split("::")[1]
            if (
                loop.config.verification.mode == "contextual"
                and any(
                    x.kind == "inventory" and x.id in f.refs and x.text == "absent"
                    for x in snapshot.facts
                )
                and re.search(
                    rf"(?m)^\x60{{3}}(?:python|py)?\r?\ndef {fn}\(\):\r?\n +"
                    rf"{re.escape(statement)}\r?\n\x60{{3}}\r?$",
                    issue,
                )
                and issue.count(f"def {fn}(") == 1
                and not any(
                    fn in k for k in (*loop.base_check.executed_ids, *loop.base_check.skipped_ids)
                )
            ):
                proven.append(f.id)
    return tuple(proven)


async def confirm(loop, snapshot, *, chain=None):
    """Repeat the qualification and check the witness on separate clean replicas."""
    from repopilot.verification.common.candidates import IntegrityError, freeze

    from . import roundtrip
    from .facts import identity

    hit = witness(loop.example.script, loop.example.expected_error)
    if identity(loop) != snapshot.identity or (chain is None and not hit):
        return False
    if chain is not None and chain != roundtrip.match(snapshot):
        return False
    original = None
    for base in (True, False):
        replica = loop._replica()
        try:
            if not base:
                replica.pending = loop.candidate
            await replica._run_init_stage()
            if (
                replica.outcome.base_sha != snapshot.identity.base
                or replica.plan.fingerprint != snapshot.identity.plan
                or replica.plan.image_id != snapshot.identity.image
            ):
                return False
            ok, _, details = await loop.example.run(replica, base=base, observe=chain is None)
            if ok and chain is not None:
                value = await roundtrip.observe(replica, chain, base, loop.candidate.paths)
                ok = bool(value) and (base or value == original)
                original = value
            elif (
                ok
                and base
                and not re.search(
                    rf'File "repopilot_example.py", line {hit[1]}, in <module>\n'
                    rf"(?:[ \t]+[^\n]*\n)*{re.escape(loop.example.expected_error)}\s*$",
                    details,
                )
            ):
                ok = False
            if await freeze(replica, () if base else loop.candidate.paths, replica.preexisting) != (
                None if base else loop.candidate
            ):
                raise IntegrityError("Confirmation diff changed")
        finally:
            released = await replica._cleanup()
        if released is False or not ok:
            return False
    return identity(loop) == snapshot.identity
