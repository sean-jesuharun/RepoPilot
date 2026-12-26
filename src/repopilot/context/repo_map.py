"""Python AST / tree-sitter repository mapper (Module 7).

Gives the LLM a compact outline of the codebase (files, classes, methods, functions
and their signatures, never bodies) so it can find the relevant code without reading
every file.

- Python's ``ast`` module is the primary parser.
- If ``ast`` rejects a file (syntax error), tree-sitter parses it instead. tree-sitter
  tolerates errors and recovers the definitions before the broken part. Verified: for a
  file with an unclosed ``(``, ``ast`` raised and tree-sitter still found the class and
  its methods above the error, but not the definitions after it.
- The map is capped at ``MAX_MAP_CHARS`` (8000). When it's over, files with more symbols
  are kept first and a ``... and N more files`` line is added.

Each symbol line ends with its line number (``[L42]``), so the agent can jump there
with ``read_file_lines``.
"""

from __future__ import annotations

import ast
import io
import posixpath
import tarfile
from typing import TYPE_CHECKING, Any

import tree_sitter_python
from tree_sitter import Language, Node, Parser

from repopilot.exceptions import SandboxError

if TYPE_CHECKING:
    from repopilot.tools.filesystem import SandboxLike

MAX_MAP_CHARS = 8000
MAX_SIGNATURE_CHARS = 200
INDENT = "  "

_TS_PARSER = Parser(Language(tree_sitter_python.language()))


def _clip(signature: str) -> str:
    """Collapse whitespace and cut very long signatures (e.g. huge default values)."""
    signature = " ".join(signature.split())
    if len(signature) > MAX_SIGNATURE_CHARS:
        signature = signature[: MAX_SIGNATURE_CHARS - 3] + "..."
    return signature


# --- ast-based parsing ---


def _function_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return _clip(f"{prefix} {node.name}({ast.unparse(node.args)}){returns}")


def _class_signature(node: ast.ClassDef) -> str:
    bases = [ast.unparse(b) for b in node.bases] + [ast.unparse(k) for k in node.keywords]
    return _clip(f"class {node.name}({', '.join(bases)})" if bases else f"class {node.name}")


def _walk_ast(body: list[ast.stmt], parent: str | None, out: list[dict[str, Any]]) -> None:
    """Collect classes, functions/methods and annotated class variables from a body."""
    for node in body:
        if isinstance(node, ast.ClassDef):
            out.append(
                {
                    "type": "class",
                    "name": node.name,
                    "line": node.lineno,
                    "signature": _class_signature(node),
                    "parent": parent,
                }
            )
            qualified = f"{parent}.{node.name}" if parent else node.name
            _walk_ast(node.body, qualified, out)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            out.append(
                {
                    "type": "method" if parent else "function",
                    "name": node.name,
                    "line": node.lineno,
                    "signature": _function_signature(node),
                    "parent": parent,
                }
            )
        elif parent and isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out.append(
                {
                    "type": "variable",
                    "name": node.target.id,
                    "line": node.lineno,
                    "signature": _clip(f"{node.target.id}: {ast.unparse(node.annotation)}"),
                    "parent": parent,
                }
            )


# --- tree-sitter fallback ---


def _ts_text(node: Node | None) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None and node.text else ""


def _walk_ts(node: Node, parent: str | None, out: list[dict[str, Any]]) -> None:
    """Collect classes and functions/methods from a (possibly broken) tree-sitter tree."""
    for child in node.children:
        target = child
        if child.type == "decorated_definition":
            target = child.child_by_field_name("definition") or child
        name = _ts_text(target.child_by_field_name("name"))
        if target.type == "class_definition" and name:
            bases = _ts_text(target.child_by_field_name("superclasses"))
            out.append(
                {
                    "type": "class",
                    "name": name,
                    "line": target.start_point[0] + 1,
                    "signature": _clip(f"class {name}{bases}"),
                    "parent": parent,
                }
            )
            body = target.child_by_field_name("body")
            if body is not None:
                _walk_ts(body, f"{parent}.{name}" if parent else name, out)
        elif target.type == "function_definition" and name:
            is_async = any(c.type == "async" for c in target.children)
            params = _ts_text(target.child_by_field_name("parameters")) or "()"
            returns = _ts_text(target.child_by_field_name("return_type"))
            prefix = "async def" if is_async else "def"
            out.append(
                {
                    "type": "method" if parent else "function",
                    "name": name,
                    "line": target.start_point[0] + 1,
                    "signature": _clip(
                        f"{prefix} {name}{params}" + (f" -> {returns}" if returns else "")
                    ),
                    "parent": parent,
                }
            )
        elif child.type in {"ERROR", "block", "module"}:
            _walk_ts(child, parent, out)


class RepoMapper:
    """Generates concise structural maps of Python repositories using AST parsing."""

    def __init__(self, max_chars: int = MAX_MAP_CHARS) -> None:
        """Create a mapper whose maps are at most ``max_chars`` long."""
        self.max_chars = max_chars

    def parse_file(self, file_path: str, content: str) -> list[dict[str, Any]]:
        """Parse a single Python file and return a list of symbol entries.

        Each entry: ``{"type": "class"|"function"|"method"|"variable", "name": str,
        "line": int, "signature": str, "parent": str | None}``. ``parent`` is the
        enclosing class (dotted for nested classes). Functions nested inside functions
        are skipped. A file neither parser can make sense of gives ``[]``.
        """
        symbols: list[dict[str, Any]] = []
        try:
            tree = ast.parse(content, filename=file_path)
        except (SyntaxError, ValueError):
            root = _TS_PARSER.parse(content.encode("utf-8", errors="replace")).root_node
            _walk_ts(root, None, symbols)
            return symbols
        _walk_ast(tree.body, None, symbols)
        return symbols

    def format_map(self, symbols_by_file: dict[str, list[dict[str, Any]]]) -> str:
        """Format parsed symbols into a readable tree, files in alphabetical order."""
        return "\n".join(
            self._format_file(path, symbols_by_file[path]) for path in sorted(symbols_by_file)
        )

    @staticmethod
    def _format_file(path: str, symbols: list[dict[str, Any]]) -> str:
        lines = [path]
        for sym in symbols:
            depth = 1 + (sym["parent"].count(".") + 1 if sym["parent"] else 0)
            lines.append(f"{INDENT * depth}{sym['signature']}  [L{sym['line']}]")
        return "\n".join(lines)

    def generate_map(self, workspace_root: str, file_contents: dict[str, str]) -> str:
        """Generate a repo map from Python source files.

        Args:
            workspace_root: Root path, used only to turn absolute keys into relative
                paths for display.
            file_contents: ``{path: source}``. Non-``.py`` entries are ignored.

        Returns:
            The map, at most ``max_chars`` long. When everything doesn't fit, files with
            the most symbols are kept, shown alphabetically, followed by
            ``... and N more files``.
        """
        root = posixpath.normpath(workspace_root.replace("\\", "/")) if workspace_root else ""
        symbols_by_file: dict[str, list[dict[str, Any]]] = {}
        for raw_path, content in file_contents.items():
            path = raw_path.replace("\\", "/")
            if not path.endswith(".py"):
                continue
            if root and root != "." and path.startswith(root + "/"):
                path = path[len(root) + 1 :]
            symbols_by_file[path] = self.parse_file(path, content)

        full = self.format_map(symbols_by_file)
        if len(full) <= self.max_chars:
            return full
        return self._fit(symbols_by_file)

    def _fit(self, symbols_by_file: dict[str, list[dict[str, Any]]]) -> str:
        """Keep the most symbol-rich files that fit in the budget."""
        blocks = {path: self._format_file(path, syms) for path, syms in symbols_by_file.items()}
        ranked = sorted(blocks, key=lambda p: (-len(symbols_by_file[p]), p))
        total = len(blocks)
        # Reserve room for the footer, sized for the worst case.
        footer_room = len(f"\n... and {total} more files")
        budget = self.max_chars - footer_room
        chosen: list[str] = []
        used = 0
        for path in ranked:
            cost = len(blocks[path]) + (1 if chosen else 0)
            if used + cost <= budget:
                chosen.append(path)
                used += cost
        if not chosen:  # Even the top file is too big: cut its block.
            top = ranked[0]
            blocks[top] = blocks[top][:budget].rsplit("\n", 1)[0]
            chosen = [top]
        body = "\n".join(blocks[p] for p in sorted(chosen))
        omitted = total - len(chosen)
        return f"{body}\n... and {omitted} more files" if omitted else body


async def load_python_sources(
    sandbox: SandboxLike, container_id: str, max_file_bytes: int = 1_000_000
) -> dict[str, str]:
    """Read every git-tracked ``.py`` file from the container's workspace.

    The files are packed into one tar inside the container and fetched in a single
    transfer. Files over ``max_file_bytes`` (generated code, vendored bundles) and
    non-UTF-8 files are skipped.

    Returns:
        ``{workspace-relative path: source}``.
    """
    tar_path = "/tmp/.repopilot_py_sources.tar"
    run = (
        sandbox.exec_as_agent
        if getattr(sandbox, "agent_only_init", False)
        else sandbox.exec_as_root
    )
    code, _, err = await run(
        container_id,
        f"git ls-files -z -- '*.py' | tar --null -T - -cf {tar_path} 2>/dev/null; "
        f"test -f {tar_path}",
    )
    if code != 0:
        raise SandboxError(f"Collecting Python sources failed: {err.strip()}")
    try:
        data = await sandbox.get_file_bytes(container_id, tar_path)
    finally:
        await run(container_id, f"rm -f {tar_path}")
    sources: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for member in tar:
            if not member.isfile() or member.size > max_file_bytes:
                continue
            handle = tar.extractfile(member)
            if handle is None:
                continue
            try:
                sources[member.name] = handle.read().decode("utf-8")
            except UnicodeDecodeError:
                continue
    return sources
