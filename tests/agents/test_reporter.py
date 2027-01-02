from types import SimpleNamespace

from cleansweep.agents.manager import _why
from cleansweep.agents.reporter import SHOWN, suggestions
from cleansweep.core.models import CleanupItem, CodeUnit


def _item(name: str, category: str) -> CleanupItem:
    return CleanupItem(name, CodeUnit("a.py", "function", name), category, "x", "suggest", "why")


def test_suggestions_are_grouped_and_long_lists_folded():
    items = [_item(f"f{n}", "dead_code") for n in range(SHOWN + 3)] + [_item("g", "wrapper")]
    lines = suggestions(items)
    assert lines[0] == "### Wrapper (1)" and f"### Dead code ({SHOWN + 3})" in lines
    fold = lines.index("<details><summary>3 more</summary>")
    assert sum(line.startswith("- `a.py::f") for line in lines[:fold]) == SHOWN
    assert sum(line.startswith("- ") for line in lines) == len(items)
    assert suggestions([]) == []


def test_a_rolled_back_package_says_which_check_failed():
    failure = {"stage": "probes", "log": "probes found a behavior change:\nx"}
    pkg = SimpleNamespace(status="rolled_back", failure=failure)
    assert _why(pkg) == ": probes check: probes found a behavior change:"
    assert _why(SimpleNamespace(status="kept", failure=None)) == ""
