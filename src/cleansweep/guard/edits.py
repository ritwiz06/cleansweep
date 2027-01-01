from __future__ import annotations

import ast
import difflib
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from cleansweep.core.models import CleanupItem


def _load(path: Path) -> tuple[str, str]:
    """(text with \\n line ends, the file's own line end). A file that mixes line ends is
    returned as it is."""
    with path.open(encoding="utf-8", newline="") as f:
        text = f.read()
    if text.count("\r\n") == text.count("\n") > 0:
        return text.replace("\r\n", "\n"), "\r\n"
    return text, ""


def _save(path: Path, text: str, end: str) -> None:
    path.write_text(text, encoding="utf-8", newline=end)


def _original(ws, rel: str) -> list[str]:
    """The file's lines when the run started, which is what the items' line numbers mean."""
    cmd = ["git", "show", f"{getattr(ws, 'base', 'HEAD')}:{rel}"]
    shown = subprocess.run(cmd, cwd=ws.path, capture_output=True)
    text = shown.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
    if text and not text.endswith("\n"):
        text += "\n"
    return text.splitlines(keepends=True)


def _moved(old: list[str], new: list[str]) -> dict[int, int]:
    """Old line index -> new index, for the lines that are still there."""
    if old == new:
        return {i: i for i in range(len(old))}
    blocks = difflib.SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks()
    return {b.a + n: b.b + n for b in blocks for n in range(b.size)}


def _apply_moved(ws, item: CleanupItem) -> bool:
    """Apply a one-file patch whose surroundings earlier edits changed. Every line it removes
    must still be there (blank ones aside), otherwise nothing is written."""
    path = Path(ws.path) / item.unit.path
    if item.patch.count("\n+++ ") != 1 or not path.is_file():
        return False
    old = _original(ws, item.unit.path)
    text, end = _load(path)
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    now = _moved(old, lines)
    drop: set[int] = set()
    add: dict[int, list[str]] = {}
    at = None
    for line in item.patch.splitlines(keepends=True):
        hunk = HUNK.match(line)
        if hunk:
            at = int(hunk.group(1)) - (hunk.group(2) != "0")
        elif at is None:
            continue
        elif line.startswith("+"):
            above = next((now[i] for i in range(at - 1, -1, -1) if i in now), -1)
            add.setdefault(above + 1, []).append(line[1:])
        elif line[0] in " -":
            if at >= len(old) or old[at] != line[1:]:
                return False  # not made for this file
            if line[0] == "-" and at in now:
                drop.add(now[at])
            elif line[0] == "-" and line[1:].strip():
                return False
            at += 1
    new = []
    for i in range(len(lines) + 1):
        new += add.get(i, [])
        new += lines[i : i + 1] if i not in drop else []
    _save(path, "".join(new), end)
    return True


def _delete_file(ws, item: CleanupItem) -> bool:
    src = Path(ws.path) / item.unit.path
    if not src.exists():
        return False
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    dest = Path(ws.quarantine_dir) / stamp / item.unit.path
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    src.unlink()
    item.evidence.append(f"quarantined at {dest}")
    return True


def _find_def(tree: ast.Module, qualname: str, line: int | None):
    parts = qualname.split(".")
    body = tree.body
    node = None
    for part in parts:
        matches = [
            n
            for n in body
            if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and n.name == part
        ]
        if not matches:
            return None
        node = matches[0]
        if line is not None and len(matches) > 1:
            node = min(matches, key=lambda n: abs(n.lineno - line))
        body = node.body
    return node


def _delete_unit(ws, item: CleanupItem) -> bool:
    path = Path(ws.path) / item.unit.path
    if not path.exists() or not item.unit.name:
        return False
    text, end = _load(path)
    tree = ast.parse(text)
    node = _find_def(tree, item.unit.name, item.unit.start_line)
    if node is None:
        return False
    lines = text.splitlines(keepends=True)
    start = min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1
    while start > 0 and not lines[start - 1].strip():
        start -= 1
    new = lines[:start] + lines[node.end_lineno :]
    # a class body can't be empty
    parent_is_class = "." in item.unit.name
    if parent_is_class:
        cls = _find_def(tree, item.unit.name.rsplit(".", 1)[0], None)
        if cls is not None and len(cls.body) == 1:
            indent = " " * node.col_offset
            new = lines[:start] + [f"{indent}pass\n"] + lines[node.end_lineno :]
    _save(path, "".join(new), end)
    return True


def _remove_import(ws, item: CleanupItem) -> bool:
    path = Path(ws.path) / item.unit.path
    if not path.exists():
        return False
    text, end = _load(path)
    tree = ast.parse(text)
    name = item.unit.name or ""
    line = item.unit.start_line
    if line:  # earlier edits may have moved it
        now = _moved(_original(ws, item.unit.path), text.splitlines(keepends=True))
        line = now.get(line - 1, line - 1) + 1
    for node in ast.walk(tree):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        if line and not (node.lineno <= line <= node.end_lineno):
            continue
        module = getattr(node, "module", None) or ""
        keep = [
            a
            for a in node.names
            if name not in (a.asname, a.name, f"{module}.{a.name}", a.name.split(".")[0])
        ]
        if len(keep) == len(node.names):
            continue
        lines = text.splitlines(keepends=True)
        indent = " " * node.col_offset
        if keep:
            node.names = keep
            replacement = [indent + ast.unparse(node) + "\n"]
        else:
            replacement = [f"{indent}pass\n"] if node.col_offset else []
        lines[node.lineno - 1 : node.end_lineno] = replacement
        _save(path, "".join(lines), end)
        return True
    return False


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _remove_dependency(ws, item: CleanupItem) -> bool:
    path = Path(ws.path) / item.unit.path
    target = _norm(item.unit.name or "")
    if not path.exists() or not target:
        return False
    text, end = _load(path)
    if path.name == "pyproject.toml":
        import tomlkit

        doc = tomlkit.parse(text)
        deps = doc.get("project", {}).get("dependencies")
        if deps is None:
            return False
        drop = [
            i
            for i, d in enumerate(deps)
            if _norm(re.split(r"[<>=!~;\[ ]", d, maxsplit=1)[0]) == target
        ]
        if not drop:
            return False
        for i in reversed(drop):  # in place, so a multi-line list keeps its layout
            del deps[i]
        _save(path, tomlkit.dumps(doc), end)
        return True
    lines = text.splitlines(keepends=True)
    keep = [
        ln for ln in lines if _norm(re.split(r"[<>=!~;\[ #]", ln.strip(), maxsplit=1)[0]) != target
    ]
    if len(keep) == len(lines):
        return False
    _save(path, "".join(keep), end)
    return True


def _format(ws, item: CleanupItem) -> bool:
    from cleansweep.analysis.graph import ruff_isolation

    # ruff runs on the host copy: a Docker workspace's container doesn't have it
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "format", *ruff_isolation(ws.path), item.unit.path],
        cwd=ws.path,
        capture_output=True,
    )
    return proc.returncode == 0


def apply_edit(workspace, item: CleanupItem) -> bool:
    """Apply one cleanup edit to the workspace with no checks. False if nothing was applied."""
    action = item.action
    if action == "delete_file":
        return _delete_file(workspace, item)
    if action == "delete_unit":
        return _delete_unit(workspace, item)
    if action == "remove_import":
        return _remove_import(workspace, item)
    if action == "remove_dependency":
        return _remove_dependency(workspace, item)
    if action == "format":
        return _format(workspace, item)
    if action in ("replace_with", "apply_patch"):
        patch = item.patch
        return bool(patch) and (workspace.apply_patch(patch) or _apply_moved(workspace, item))
    if action == "edit_lines":
        return _edit_lines(workspace, item)
    return False


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_hunks(patch: str) -> list[tuple[int, list[str], list[str]]]:
    """(old start line, old lines, new lines) of each hunk of a zero-context diff."""
    hunks: list[tuple[int, list[str], list[str]]] = []
    for line in patch.splitlines(keepends=True):
        m = HUNK.match(line)
        if m:
            hunks.append((int(m.group(1)), [], []))
        elif hunks and line.startswith("-") and not line.startswith("---"):
            hunks[-1][1].append(line[1:])
        elif hunks and line.startswith("+") and not line.startswith("+++"):
            hunks[-1][2].append(line[1:])
    return hunks


def _find(lines: list[str], block: list[str], near: int) -> int | None:
    for offset in range(len(lines) + 1):
        for pos in (near - offset, near + offset):
            if 0 <= pos <= len(lines) - len(block) and lines[pos : pos + len(block)] == block:
                return pos
    return None


def _edit_lines(ws, item: CleanupItem) -> bool:
    """Replace exact lines, found nearest their original position (so earlier edits that moved
    them, even right next to them, do not matter). Nothing is written unless every hunk fits."""
    path = Path(ws.path) / item.unit.path
    if not item.patch or not path.is_file():
        return False
    text, end = _load(path)
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    for start, old, new in sorted(parse_hunks(item.patch), key=lambda h: -h[0]):
        pos = _find(lines, old, start - 1) if old else None
        if pos is None:
            return False
        lines[pos : pos + len(old)] = new
    _save(path, "".join(lines), end)
    return True


def changed_py_files(workspace, since: str) -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=AM", since],
        cwd=workspace.path,
        capture_output=True,
        text=True,
    ).stdout
    return [p for p in out.splitlines() if p.endswith(".py")]
