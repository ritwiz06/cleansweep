"""Auditor: finds candidates with v1's detectors and policies, and gives each a prior from the
slop knowledge base. Nothing is judged here; the Investigator decides."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from cleansweep.core.io import to_dict
from cleansweep.core.models import CATEGORIES
from cleansweep.reviewer import build_plan
from cleansweep.reviewer.detectors import _settings, excluded, keep_dynamic_refs
from cleansweep.reviewer.lines import run_line_detectors
from cleansweep.reviewer.planner import review_scope

NAME = "auditor"
TEST_DATA = {"fixtures", "fixture", "data", "testdata", "test_data", "samples", "golden"}
TEXT_SUFFIXES = {".py", ".md", ".rst", ".txt", ".toml", ".cfg", ".ini", ".yml", ".yaml", ".sh"}
NOTEBOOK_SKIP = {".git", ".ipynb_checkpoints", ".venv", "venv", "node_modules"}


def run(rt) -> None:
    """AUDIT: detect candidates, cache them and send them to the Investigator."""
    budget = rt.budget(NAME)
    rt.log.emit(
        "tool_call", agent=NAME, payload={"tool": "run_detectors", "args": {"mode": rt.mode}}
    )
    items = detector_items(rt)
    counts = Counter(i.category for i in items)
    rt.log.emit(
        "tool_result", agent=NAME, payload={"tool": "run_detectors", "result": dict(counts)}
    )
    items += line_items(rt)
    hold_test_data(items)
    for item in items:
        prior = rt.kb.prior(item.category)
        if prior:
            item.evidence.append(
                f"knowledge base: {prior:.0%} of mined maintainer removal requests are "
                f"{item.category}"
            )
        rt.items[item.item_id] = item
    art = rt.artifact("candidates", to_dict(items))
    body = {
        "items": [
            {"item_id": i.item_id, "unit": i.unit.key, "category": i.category, "lane": i.lane}
            for i in items
        ]
    }
    rt.board.post("candidates", NAME, body, artifacts=[art])
    rt.record_usage(NAME, budget)


def detector_items(rt) -> list:
    """v1's detectors and policies (build_plan), then reviewer.dynamic_refs: dead code and
    duplicates on units something reaches by name go to the suggest lane."""
    plan = build_plan(rt.ws, rt.graph, llm=None, use_llm=False, cfg=rt.cfg)
    items = keep_dynamic_refs(plan.items, rt.graph, _settings(rt.cfg)["dynamic_refs"])
    hold_mentioned_files(Path(rt.ws.path), items)
    return sorted(items, key=lambda i: (i.lane != "safe", CATEGORIES.index(i.category), i.unit.key))


def line_items(rt, agent: str = f"{NAME}#lines") -> list:
    """The line-level detectors (a second Auditor instance), in the same scope as v1's."""
    scope = review_scope(rt.ws.repo_id, rt.ws.path, rt.graph, rt.cfg)
    paths = sorted(f for f in scope.files if f.endswith(".py")) if scope is not None else None
    rt.log.emit(
        "tool_call",
        agent=agent,
        payload={
            "tool": "run_line_detectors",
            "args": {"files": len(paths) if paths is not None else "all"},
        },
    )
    items = run_line_detectors(rt.ws.path, paths)
    skip = _settings(rt.cfg)["exclude"]
    items = [
        i
        for i in items
        if not excluded(i.unit.path, skip)
        and (scope is None or scope.covers_line(i.unit.path, i.unit.start_line))
    ]
    rt.log.emit(
        "tool_result",
        agent=agent,
        payload={"tool": "run_line_detectors", "result": dict(Counter(i.category for i in items))},
    )
    return items


def is_test_data(path: str) -> bool:
    """A file tests read as data: its flaws may be what the test is about."""
    folders = path.split("/")[:-1]
    under = next((i for i, f in enumerate(folders) if f in ("test", "tests")), None)
    return under is not None and bool(TEST_DATA & set(folders[under + 1 :]))


def hold_test_data(items: list) -> None:
    """Edits to test data stay suggestions."""
    for item in items:
        if item.lane == "safe" and is_test_data(item.unit.path):
            item.lane = "suggest"
            item.reason += " Held: it is test data, and its flaws may be what the test is about."


def hold_mentioned_files(root: Path, items: list) -> None:
    """A file that looks left over by its name stays a suggestion when something names it: a
    script can be documented, or run by hand, without being imported."""
    wanted = {i.unit.path: i for i in items if i.category == "leftover_file" and i.lane == "safe"}
    if not wanted:
        return
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if NOTEBOOK_SKIP & set(rel.parts) or not path.is_file():
            continue
        if path.suffix not in TEXT_SUFFIXES and path.name not in ("Makefile", "Dockerfile"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for target, item in wanted.items():
            named = rf"(?<![\w-]){re.escape(Path(target).stem)}(?![\w-])"
            if item.lane == "safe" and rel.as_posix() != target and re.search(named, text):
                item.lane = "suggest"
                item.reason += f" Held: {rel.as_posix()} names it."


def notebook_names(root: Path) -> dict[str, str]:
    """The names used in the code cells of the project's notebooks, each with the first
    notebook that uses it."""
    found: dict[str, str] = {}
    for path in sorted(root.rglob("*.ipynb")):
        rel = path.relative_to(root)
        if NOTEBOOK_SKIP & set(rel.parts):
            continue
        try:
            cells = json.loads(path.read_text(encoding="utf-8")).get("cells", [])
        except (OSError, ValueError, AttributeError):
            continue
        for cell in cells:
            source = cell.get("source", "") if cell.get("cell_type") == "code" else ""
            text = "".join(source) if isinstance(source, list) else str(source)
            for name in re.findall(r"[A-Za-z_]\w*", text):
                found.setdefault(name, rel.as_posix())
    return found


def hold_notebook_uses(rt) -> None:
    """Safe candidates a notebook names stay suggestions: no test runs the notebooks."""
    used = notebook_names(Path(rt.ws.path))
    for item in rt.safe_items() if used else []:
        unit = item.unit
        names = {unit.name.split(".")[-1]} if unit.name and unit.kind != "lines" else set()
        if unit.kind == "file":
            names.add(Path(unit.path).stem)
        elif unit.kind == "dependency" and unit.name:
            names.add(unit.name.lower().replace("-", "_"))
        elif unit.kind == "import":
            names = set()  # a notebook's own import of the same name is no use of this one
        hit = next((used[n] for n in sorted(names) if n in used), None)
        if hit:
            item.lane = "suggest"
            item.reason += f" Held: {hit} uses it, and no test runs the notebooks."
