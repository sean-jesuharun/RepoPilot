"""Link visible literal inputs to independent observations on the clean candidate.

Only scalar literals are recognized in prose. Issue strings are never compiled, evaluated
or interpolated into commands. More complex requirements can name reviewed test IDs.
"""

import ast
import re
from collections import defaultdict
from pathlib import PurePosixPath

from repopilot.exceptions import SandboxError
from repopilot.sandbox.governance import matches_protected_pattern

_LITERAL = r"""(?:-?\d+(?:\.\d+)?|True|False|None|'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")"""
_CALL = re.compile(
    rf"(?<![\w.])([A-Za-z_]\w*(?:\.\w+)*)\(\s*({_LITERAL}(?:\s*,\s*{_LITERAL}){{0,15}})\s*(?:,\s*)?\)"
)
_MAX_CASES = 32
_RAISE = re.compile(
    r"\b(?i:must|should|shall)\s+raise\s+(?:an?\s+)?\x60?([A-Z]\w*(?:Error|Exception))\b"
)


def visible_cases(issue):
    cases = set()
    for match in _CALL.finditer(issue):
        name, args = match.groups()
        if name.endswith(("Error", "Exception")):
            continue
        if len(args) > 1024:
            cases.add("<case limit exceeded>")
            break
        try:
            # Only the tokens admitted by _LITERAL, never an expression or callable.
            values = [ast.literal_eval(v) for v in re.findall(_LITERAL, args)]
        except (SyntaxError, ValueError):
            cases.add("<unrecognized literal>")
            continue
        cases.add(f"{name}({', '.join(map(repr, values))})")
        if len(cases) > _MAX_CASES:
            cases.add("<case limit exceeded>")
            break
    return cases


def _expected_errors(issue, required):
    """Scope explicit exception requirements to cases in the same sentence."""
    expected = defaultdict(set)
    for sentence in re.split(r"(?<=[.!?;])\s+|\n\s*\n", issue):
        errors = set(_RAISE.findall(sentence))
        if errors:
            for case in required.intersection(visible_cases(sentence)):
                expected[case].update(errors)
    return expected


def _name(node):
    return getattr(node, "id", getattr(node, "attr", ""))


def _call(node):
    if not isinstance(node, ast.Call) or node.keywords or not _name(node.func):
        return ""
    try:
        values = [ast.literal_eval(arg) for arg in node.args]
    except (ValueError, RecursionError):
        return ""
    if any(type(v) not in (int, float, str, bool, type(None)) for v in values):
        return ""
    if not isinstance(node.func, (ast.Name, ast.Attribute)):
        return ""
    try:
        return f"{ast.unparse(node.func)}({', '.join(map(repr, values))})"
    except RecursionError:
        return ""


def _round_trip(expr, bindings):
    """Trace a two-operation round trip back to the compared input, never sibling calls."""
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], ast.Eq):
        original, restored = expr.left, expr.comparators[0]
    elif (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr in {"identical", "equals"}
        and len(expr.args) == 1
        and not expr.keywords
    ):
        original, restored = expr.func.value, expr.args[0]
    else:
        return

    def operand(call):
        if isinstance(call, ast.Call):
            if isinstance(call.func, ast.Attribute):
                return call.func.value
            if len(call.args) == 1:
                return call.args[0]
        return None

    if not isinstance(original, ast.Name) or original.id not in bindings:
        return
    packed = operand(restored)
    if isinstance(packed, ast.Name):
        packed = bindings.get(packed.id)
    source = operand(packed)
    if not isinstance(source, ast.Name) or source.id != original.id:
        return
    yield _call(restored)
    yield _call(packed)
    # Only follow simple constructors and containers that built the reference value.
    pending = [original]
    seen = set()
    while pending and len(seen) < 128:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if isinstance(node, ast.Name) and node.id in bindings:
            pending.append(bindings[node.id])
        elif isinstance(node, ast.Call):
            yield _call(node)
            pending.extend(node.args)
        elif isinstance(node, ast.Dict):
            pending.extend(node.values)
        elif isinstance(node, (ast.Tuple, ast.List)):
            pending.extend(node.elts)


def _direct_checks(body):
    """Conservative straight-line evidence. Do not credit bare calls or conditional tests."""
    bindings = {}
    for stmt in body:
        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                bindings.clear()
                continue
            name = stmt.targets[0].id
            if name in bindings:
                bindings.clear()
            bindings[name] = stmt.value
        elif isinstance(stmt, ast.Assert):
            expr = stmt.test
            for case in _round_trip(expr, bindings):
                if case:
                    yield case, stmt.lineno, None
            if isinstance(expr, ast.Compare) and len(expr.ops) == 1:
                left, right = expr.left, expr.comparators[0]
                for actual, expected in ((left, right), (right, left)):
                    if isinstance(expected, ast.Constant):
                        yield _call(actual), stmt.lineno, None
            elif isinstance(expr, ast.Call):
                yield _call(expr), stmt.lineno, None
        elif isinstance(stmt, ast.With) and len(stmt.items) == 1:
            guard = stmt.items[0].context_expr
            if (
                isinstance(guard, ast.Call)
                and _name(guard.func) in ("raises", "assertRaises")
                and guard.args
                and len(stmt.body) == 1
                and isinstance(stmt.body[0], ast.Expr)
            ):
                yield _call(stmt.body[0].value), stmt.body[0].lineno, _name(guard.args[0])
        elif isinstance(stmt, ast.Try):
            if (
                len(stmt.body) == 1
                and isinstance(stmt.body[0], ast.Expr)
                and len(stmt.handlers) == 1
                and stmt.orelse
                and isinstance(stmt.orelse[0], ast.Raise)
                and not stmt.finalbody
            ):
                yield _call(stmt.body[0].value), stmt.body[0].lineno, _name(stmt.handlers[0].type)
        elif not isinstance(
            stmt,
            (
                ast.Import,
                ast.ImportFrom,
                ast.Expr,
                ast.FunctionDef,
                ast.ClassDef,
                ast.Pass,
            ),
        ):
            break


def circular_checks(tree):
    """Detect comparisons that use the same producer as both result and oracle."""
    assigned = {}

    def producer(expr):
        if isinstance(expr, ast.Call):
            return _name(expr.func)
        if isinstance(expr, ast.Name):
            return assigned.get(expr.id)
        return None

    for node in sorted(ast.walk(tree), key=lambda n: getattr(n, "lineno", 0)):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned[target.id] = producer(node.value)
        if isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare):
            comparison = node.test
            left = producer(comparison.left)
            if left and any(left == producer(rhs) for rhs in comparison.comparators):
                yield node.lineno


def _test_checks(source, names):
    if len(source) > 512_000:
        return
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names and not node.decorator_list:
            for case, _, error in _direct_checks(node.body):
                yield case, names[node.name], error


async def assess(loop, fresh, symptom, current):
    """Bind obligations to this candidate, never a failed, skipped or waived test."""
    required = visible_cases(loop.issue_text)
    links = loop.config.case_tests
    required.update(links)
    expected = _expected_errors(loop.issue_text, required)
    mentioned = set(re.findall(r"\b[A-Z]\w*(?:Error|Exception)\b", loop.issue_text))

    def matches(case, error):
        if case not in required or case in links:
            return False
        if case in expected:
            return expected[case] == {error}
        return error is None or error in mentioned

    example = loop.example
    covered = {}
    circular = []
    script = getattr(example, "script", None)
    if symptom and isinstance(script, str):
        tree = ast.parse(script)
        circular = list(circular_checks(tree))
        for case, line, error in _direct_checks(tree.body):
            if matches(case, error):
                covered[case] = f"example:{line}"
    if required:
        passed = set(current.executed_ids) - dict(current.failures).keys()
        passed.difference_update(getattr(current, "xpassed_ids", ()))
        for case, test in links.items():
            if test in passed:
                covered[case] = test
        files = defaultdict(dict)
        for test in sorted(passed):
            parts = test.split("::")
            if len(parts) != 2:
                continue
            path, name = parts
            if (
                re.fullmatch(r"[\w./-]+\.py", path)
                and not path.startswith(("/", "."))
                and ".." not in PurePosixPath(path).parts
                and matches_protected_pattern(path)
            ):
                files[path][name] = test
        for path, names in list(files.items())[:32]:
            if not required.difference(covered, links):
                break
            try:
                source = await fresh.sandbox.get_file_content(fresh.container_id, path)
            except SandboxError:
                continue
            for case, test, error in _test_checks(source, names):
                if matches(case, error):
                    covered.setdefault(case, test)
    missing = sorted(required.difference(covered))
    return dict(
        required=sorted(required),
        covered=covered,
        missing=missing,
        circular_assertions=circular,
        complete=not missing and not circular,
    )
