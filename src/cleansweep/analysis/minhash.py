from __future__ import annotations

import ast
import io
import keyword
import math
import tokenize
from collections import Counter, defaultdict
from pathlib import Path

from cleansweep.core.models import CodeUnit

from .graph import is_test_file, iter_py_files

SHINGLE = 5
MIN_STATEMENTS = 4


def _normalized_tokens(source: str) -> list[str]:
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.NAME:
                out.append(tok.string if keyword.iskeyword(tok.string) else "ID")
            elif tok.type == tokenize.STRING:
                out.append("STR")
            elif tok.type == tokenize.NUMBER:
                out.append("NUM")
            elif tok.type == tokenize.OP:
                out.append(tok.string)
    except (tokenize.TokenError, IndentationError):
        pass
    return out


def _body_source(node: ast.FunctionDef, lines: list[str]) -> str:
    body = node.body
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(getattr(body[0], "value", None), ast.Constant)
    ):
        body = body[1:]  # drop the docstring
    if not body:
        return ""
    import textwrap

    return textwrap.dedent("\n".join(lines[body[0].lineno - 1 : body[-1].end_lineno]))


def _functions(repo_dir: str):
    root = Path(repo_dir)
    for path in iter_py_files(root):
        if is_test_file(path):
            continue
        text = (root / path).read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        lines = text.splitlines()
        for node, qual in _walk_defs(tree):
            n_stmts = sum(isinstance(s, ast.stmt) for s in ast.walk(node)) - 1
            if n_stmts < MIN_STATEMENTS:
                continue
            src = _body_source(node, lines)
            unit = CodeUnit(path, "function", qual, node.lineno, node.end_lineno)
            yield unit, src


def _walk_defs(tree: ast.Module):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node, node.name
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, ast.FunctionDef | ast.AsyncFunctionDef):
                    yield sub, f"{node.name}.{sub.name}"


def _shingles(tokens: list[str]) -> set[tuple]:
    if len(tokens) < SHINGLE:
        return {tuple(tokens)} if tokens else set()
    return {tuple(tokens[i : i + SHINGLE]) for i in range(len(tokens) - SHINGLE + 1)}


def _candidates(sets: list[set[tuple]], threshold: float) -> list[tuple[int, int]]:
    """Every pair that can reach the threshold, in order. Two sets with Jaccard >= t share one
    of their first |s| - ceil(t|s|) + 1 members when all sets list the rarest members first."""
    counts = Counter(x for s in sets for x in s)
    holders: dict[tuple, list[int]] = defaultdict(list)
    found = set()
    for i, s in enumerate(sets):
        ordered = sorted(s, key=lambda x: (counts[x], x))
        for shingle in ordered[: len(s) - math.ceil(threshold * len(s) - 1e-9) + 1]:
            for j in holders[shingle]:
                small, big = sorted((len(s), len(sets[j])))
                if small >= threshold * big - 1e-9:
                    found.add((j, i))
            holders[shingle].append(i)
    return sorted(found)


def find_duplicates(
    repo_dir: str, threshold: float = 0.8, only: set[str] | None = None
) -> list[tuple[CodeUnit, CodeUnit, float]]:
    """Pairs of functions whose normalized token shingles have Jaccard >= threshold (an exact
    comparison of the candidate pairs). With `only` (unit keys), pairs with one of those."""
    funcs = [(u, _shingles(_normalized_tokens(src))) for u, src in _functions(repo_dir)]
    pairs = []
    for i, j in _candidates([s for _, s in funcs], threshold):
        (ua, sa), (ub, sb) = funcs[i], funcs[j]
        if ua.key == ub.key or (only is not None and ua.key not in only and ub.key not in only):
            continue
        if only is not None and (ua.key not in only or (ub.key in only and ub.key < ua.key)):
            ua, sa, ub, sb = ub, sb, ua, sa  # the one asked about comes first
        sim = len(sa & sb) / len(sa | sb)
        if sim >= threshold:
            pairs.append((ua, ub, round(sim, 4)))
    return sorted(pairs, key=lambda p: -p[2])


def body_texts(repo_dir: str) -> dict[str, str]:
    """Docstring-free body of every function compared, by unit key."""
    bodies: dict[str, str] = {}
    for unit, src in _functions(repo_dir):
        bodies.setdefault(unit.key, src)
    return bodies


def body_text(repo_dir: str, unit: CodeUnit) -> str:
    """Docstring-free body of a function, used to tell exact from near duplicates."""
    for u, src in _functions(repo_dir):
        if u.key == unit.key:
            return src
    return ""
