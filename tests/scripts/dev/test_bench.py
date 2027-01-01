import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "dev"))
import bench  # noqa: E402


def result(**changes) -> dict:
    base = {
        "verdict": "everything runs",
        "stopped": None,
        "edits": [],
        "lines_removed": 0,
        "requests": 10,
        "minutes": 1.0,
        "test_runs": 5,
        "budget_exhausted": 0,
        "probes_not_run": 0,
        "undone_but_delivered": [],
        "undefined_names": [],
        "wrong_confirmed": [],
        "wrong_reading": [],
        "unread": [],
        "held_out": {"passing": 20, "changed": []},
        "plants": {"slop": 7, "slop_removed": 5, "traps": 2, "traps_removed": 0, "missed": []},
    }
    return base | changes


def test_held_out_is_half_the_test_modules_and_stable():
    files = [f"tests/test_{i}.py" for i in range(6)] + ["pkg/core.py", "tests/conftest.py"]
    held = bench.held_out(files)
    assert len(held) == 3 and held == bench.held_out(list(reversed(files)))
    assert all("test_" in f for f in held)


def test_in_modules_matches_classes_but_not_longer_names():
    assert bench.in_modules("tests.test_a.TestX::test_one", ["tests/test_a.py"])
    assert not bench.in_modules("tests.test_ab::test_one", ["tests/test_a.py"])


def test_broken_counts_only_tests_that_passed_before():
    before = {"a": "passed", "b": "failed", "c": "passed"}
    assert bench.broken(before, {"a": "passed", "b": "failed"}) == ["c"]


@pytest.mark.parametrize(
    "change",
    [
        {"undone_but_delivered": ["P9"]},
        {"wrong_confirmed": ["a.py::f::dead_code"]},
        {"wrong_reading": ["a.py::f::dead_code"]},
        {"held_out": {"passing": 20, "changed": ["tests.test_a::test_one"]}},
        {"plants": {**result()["plants"], "traps_removed": 1}},
    ],
)
def test_any_new_harm_is_a_regression(change):
    assert len(bench.regressions({"x": result()}, {"x": result(**change)})) == 1
    assert bench.regressions({"x": result(**change)}, {"x": result(**change)}) == []


def test_more_requests_or_less_yield_is_not_a_regression():
    assert bench.regressions({"x": result()}, {"x": result(requests=99, lines_removed=0)}) == []


def test_score_counts_plants_and_traps(tmp_path):
    (tmp_path / "a.py").write_text("def keep():\n    pass\n")
    plants = [
        {
            "category": "dead_code",
            "kind": "slop",
            "path": "a.py",
            "marker": "def gone(",
            "count": 1,
        },
        {
            "category": "dead_code",
            "kind": "trap",
            "path": "a.py",
            "marker": "def keep(",
            "count": 1,
        },
        {
            "category": "duplicate",
            "kind": "slop",
            "path": "a.py",
            "marker": "def keep(",
            "count": 1,
        },
    ]
    got = bench.score(tmp_path, {"plants": plants})
    assert (got["slop_removed"], got["traps_removed"], got["missed"]) == (1, 0, ["duplicate"])


def test_totals_and_unknown_case():
    got = bench.totals({"x": result(), "y": result(budget_exhausted=1, requests=30)})
    assert (got["cases"], got["median_requests"], got["out_of_budget"]) == (2, 20, 1)
    with pytest.raises(SystemExit):
        bench.cases(["no-such-case"])
