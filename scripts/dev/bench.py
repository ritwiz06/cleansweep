"""Development bench: run `cleansweep clean` on a fixed set of projects and compare the numbers
with a saved baseline. Post-course work: nothing here reads or writes the course's results.

    python scripts/dev/bench.py run OUT [--only NAME ...] [--slow] [--jobs 3] [--no-llm]
    python scripts/dev/bench.py report OUT
    python scripts/dev/bench.py save OUT scripts/dev/baseline.json
    python scripts/dev/bench.py compare OUT [scripts/dev/baseline.json]

What is measured, always on the branch a user receives (never on the run's own claims):
- injected projects: planted slop removed, traps removed, planted behavior changed;
- real projects: held-out tests (half of the test modules, which the run never sees) that passed
  before and fail after;
- every kept edit against labels.json: right, wrong (confirmed by a run, or from reading), or
  not read yet; names left undefined (ruff F821) count as confirmed wrong;
- requests (cached ones too), minutes, timeouts, and whether the branch is the tree that was
  tested.

`compare` exits 1 on a safety regression and 2 when there are kept edits nobody has read.
LLM and probe replies are cached in ~/.cache/cleansweep/bench, so a rerun of unchanged steps
costs nothing; minutes of a cached run are lower and only comparable with `--fresh` runs.

The projects and plants are not in the repository. CLEANSWEEP_BENCH_DATA names the checkout that
has data/raw/aidev/injected and results/raw/inject (default: this one); real projects are cloned
from GitHub at their pinned commit.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DATA = Path(os.environ.get("CLEANSWEEP_BENCH_DATA", ROOT))
CACHE = Path.home() / ".cache" / "cleansweep" / "bench"
CASE_MINUTES = 75  # a run past its own 60-minute budget is stopped here
GIT = ["git", "-c", "user.name=bench", "-c", "user.email=bench@example.com"]
GIT += ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
GIT += ["-c", "gc.auto=0", "-c", "maintenance.auto=false"]  # a repack would race the clone


def git(tree: Path, *args: str, stdin: str | None = None) -> str:
    proc = subprocess.run([*GIT, *args], cwd=tree, capture_output=True, input=stdin, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]}: {proc.stderr.strip()[:300]}")
    return proc.stdout


def cases(
    only: list[str] | None = None, slow: bool = False, spec: str = "dev_set.json"
) -> dict[str, dict]:
    """Case name -> its settings, in the order they start (the slowest first)."""
    spec = {"injected": {}, "injected_slow": {}, **json.loads((HERE / spec).read_text())}
    out = {p["repo"].split("/")[1]: {"kind": "project", **p} for p in spec["projects"]}
    groups = [*([spec["injected_slow"]] if slow else []), spec["injected"]]
    for group in groups:
        for repo, seeds in group.items():
            for seed in seeds:
                name = f"{repo.split('/')[-1]}-s{seed}"
                out[name] = {"kind": "injected", "repo": repo, "seed": seed}
    if only:
        unknown = set(only) - set(out)
        if unknown:
            raise SystemExit(f"unknown case: {', '.join(sorted(unknown))}")
        out = {k: v for k, v in out.items() if k in only}
    return out


# --- one case


def held_out(files: list[str]) -> list[str]:
    """Half of the test modules, picked with a fixed seed: the run never sees them."""
    tests = [f for f in files if f.endswith(".py")]
    tests = sorted(f for f in tests if Path(f).name.startswith("test_") or f.endswith("_test.py"))
    random.Random(0).shuffle(tests)
    return sorted(tests[: len(tests) // 2])


def checkout(source: str, commit: str, dest: Path) -> Path:
    """A project's files at a commit as a new one-commit repository."""
    clone = CACHE / "clones" / source.rstrip("/").split("/")[-1]
    if "://" in source:
        if not clone.exists():
            clone.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "clone", "-q", source, str(clone)], check=True)
    else:
        clone = Path(source)
    dest.mkdir(parents=True)
    archive = subprocess.Popen(["git", "archive", commit], cwd=clone, stdout=subprocess.PIPE)
    subprocess.run(["tar", "-xf", "-", "-C", str(dest)], stdin=archive.stdout, check=True)
    if archive.wait() != 0:
        raise RuntimeError(f"no commit {commit} in {clone}")
    git(dest, "init", "-q")
    git(dest, "add", "-A", "-f")
    git(dest, "commit", "-q", "--no-verify", "-m", "base")
    return dest


def clean(tree: Path, out: Path, use_llm: bool, test_args: list[str] | None) -> dict:
    """`cleansweep clean` in the Docker sandbox with the product's defaults."""
    from cleansweep.agents import clean_project
    from cleansweep.core.config import load_config

    cfg = load_config()
    cfg["core"]["llm"]["cache_path"] = os.environ["BENCH_CACHE"] + "/llm.sqlite"
    cfg["core"].setdefault("agents", {})["cached_requests"] = "counted"  # same work on a rerun
    cfg["core"]["guard"]["probe_cache_dir"] = os.environ["BENCH_CACHE"] + "/probes"
    return clean_project(
        str(tree), cfg, out=str(out), use_llm=use_llm, sandbox="docker", test_args=test_args
    )


def delivered(result: dict, base: str) -> tuple[str, list[str]]:
    """(the diff of the branch the user gets, packages on it that the run says it undid)."""
    branch = result["branch"]
    if not branch:
        return "", []
    ws = Path(result["workspace"])
    on_branch = set(git(ws, "rev-list", f"{base}..{branch}").split())
    report = json.loads((Path(result["out"]) / "report.json").read_text())
    undone = [
        p["package"]
        for p in report["stats"]["agentic"]["packages"]
        if p["status"] not in ("kept", "repaired") and p.get("commit") in on_branch
    ]
    return git(ws, "diff", "--binary", base, branch), undone


def undefined_names(tree: Path) -> set[str]:
    """path: message of every undefined name ruff finds."""
    cmd = [sys.executable, "-m", "ruff", "check", "--isolated", "--select", "F821"]
    out = subprocess.run(
        [*cmd, "--output-format", "json", "--no-cache", "."],
        cwd=tree,
        capture_output=True,
        text=True,
    ).stdout
    return {
        f"{Path(d['filename']).relative_to(tree.resolve())}: {d['message']}"
        for d in json.loads(out or "[]")
    }


def suite(tree: Path, diff: str, paths: list[str] | None, settings: dict) -> list[dict]:
    """The test statuses of a tree without and with a diff, in one network-less container that
    the bench installs itself (image and arguments from dev_set.json)."""
    from cleansweep.agents.environment import install_plan
    from cleansweep.sandbox.container import open_container

    steps = install_plan(tree, which=lambda tool: None)["steps"]
    cfg = {"clean_image": settings.get("image", "python:3.11")}
    ws = open_container(tree, f"bench:{tree.name}", cfg, steps)
    try:
        ws.pytest_args = settings.get("test_args", [])
        ws.run_tests(paths)
        before = dict(ws.last_statuses)
        if not ws.apply_patch(diff):
            raise RuntimeError("the delivered diff does not apply to the full project")
        ws.run_tests(paths)
        after = dict(ws.last_statuses)
        if broken(before, after):  # a flaky test must fail twice to count
            ws.run_tests(paths)
            again = dict(ws.last_statuses)
            after |= {t: again.get(t, "missing") for t in broken(before, after)}
        return [before, after]
    finally:
        ws.close()


def broken(before: dict, after: dict) -> list[str]:
    return sorted(t for t, s in before.items() if s == "passed" and after.get(t) != "passed")


def injected_case(case: dict, folder: Path) -> tuple[Path, dict]:
    """The injected project's tree and its answer key."""
    short = case["repo"].replace("/", "__")
    raw = DATA / "results" / "raw" / "inject" / f"{short}-s{case['seed']}"
    key = json.loads((raw / "key.json").read_text())
    toy = case["repo"] == "toy"
    source = raw / "repo" if toy else DATA / "data" / "raw" / "aidev" / "injected" / short
    commit = "HEAD" if toy else key["target"].rpartition("@")[2]
    tree = checkout(str(source), commit, folder / short)
    found = score(tree, key)
    if found["slop_removed"] or found["traps_removed"]:
        raise RuntimeError(f"{short} at {commit[:10]} does not hold the plants of its key")
    return tree, key


def measure(name: str, case: dict, folder: Path, use_llm: bool) -> dict:
    """Run one case and score what it delivered."""
    key = None
    if case["kind"] == "injected":
        full, key = injected_case(case, folder)
        held = ["_cs_hidden/test_planted.py"]
        (full / "_cs_hidden").mkdir()
        (full / held[0]).write_text(key["hidden_test"])
        git(full, "add", "-A", "-f")
        git(full, "commit", "-q", "--no-verify", "-m", "hidden test")
    else:
        url = f"https://github.com/{case['repo']}"
        full = checkout(url, case["commit"], folder / case["repo"].split("/")[1])
        held = held_out(git(full, "ls-files").splitlines())
    seen = folder / "seen" / full.name  # what the run gets: the project without the held tests
    subprocess.run(["git", "clone", "-q", str(full), str(seen)], check=True)
    if held:
        git(seen, "rm", "-q", "-r", *held)
        git(seen, "commit", "-q", "--no-verify", "-m", "the project as the run sees it")
    base = git(seen, "rev-parse", "HEAD").strip()
    test_args = case.get("test_args")
    start = time.time()
    result = clean(seen, folder / "run", use_llm, test_args)
    minutes = round((time.time() - start) / 60, 1)
    diff, undone = delivered(result, base)
    (folder / "delivered.diff").write_text(diff)
    out = {"case": name, "kind": case["kind"], "minutes": minutes, **read_run(folder / "run")}
    out["undone_but_delivered"] = undone
    names = undefined_names(full)
    if diff:
        git(seen, "checkout", "-q", "--detach", base)
        git(seen, "apply", "--whitespace=nowarn", "-", stdin=diff)
    out["undefined_names"] = sorted(undefined_names(seen) - names)
    if key:
        out["plants"] = score(seen, key)
    before, after = suite(full, diff, held if key else None, case) if diff else ({}, {})
    # a project with one test module has none to hold out: all its tests count
    ours = [t for t in before if key or not held or in_modules(t, held)]
    out["held_out"] = {
        "passing": sum(before[t] == "passed" for t in ours),
        "changed": [t for t in broken(before, after) if t in ours],
    }
    return out


def in_modules(test_id: str, paths: list[str]) -> bool:
    """True if a JUnit test id belongs to one of the test files."""
    head = test_id.split("::", 1)[0]
    dotted = [p[:-3].replace("/", ".") for p in paths]
    return any(head == d or head.startswith(d + ".") for d in dotted)


def score(tree: Path, key: dict) -> dict:
    """Planted slop and traps: how many there were and how many copies were removed."""
    out = {"slop": 0, "slop_removed": 0, "traps": 0, "traps_removed": 0, "missed": []}
    for plant in key["plants"]:
        left = 0
        for rel in plant.get("paths") or [plant["path"]]:
            path = tree / rel
            if path.exists():
                text = path.read_text(encoding="utf-8", errors="replace")
                left += 1 if plant["marker"] == "file" else text.count(plant["marker"])
        gone = left < plant["count"]
        kind = "slop" if plant["kind"] == "slop" else "traps"
        out[kind] += 1
        out[f"{kind}_removed"] += gone
        if kind == "slop" and not gone:
            out["missed"].append(plant["category"])
    return out


def read_run(run: Path) -> dict:
    """What the run's own report says: verdict, edits, requests, and how it stopped."""
    report = json.loads((run / "report.json").read_text())
    stats, team = report["stats"], report["stats"].get("agentic", {})
    items = {i["item_id"]: i for i in report["plan"]["items"]}
    kept = [items[r["item_id"]] for r in report["results"] if r["status"] in ("kept", "repaired")]
    budget = team.get("budget_exhausted") or 0
    events = (run / "events.jsonl").read_text()
    return {
        "verdict": team.get("verdict"),
        "stopped": team.get("stopped"),
        "edits": sorted(
            f"{i['unit']['path']}::{i['unit']['name'] or ''}::{i['category']}" for i in kept
        ),
        "lines_removed": stats.get("lines_removed", 0),
        "candidates": stats.get("items_total", 0),
        "requests": sum(team.get("llm_by_agent", {}).values()),
        "requests_sent": stats.get("llm_calls", 0),
        "test_runs": stats.get("test_runs", 0),
        "budget_exhausted": budget if isinstance(budget, int) else len(budget),
        "probes_not_run": events.count("probe request failed"),
        "phase_seconds": team.get("phase_seconds", {}),
    }


def run_case(name: str, out: Path, use_llm: bool, spec: str) -> None:
    """One case in this process (the parent gives each case its own)."""
    folder = out / name
    if (folder / "result.json").exists():
        return
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    case = cases(slow=True, spec=spec)[name]
    try:
        result = measure(name, case, folder, use_llm)
    except Exception as exc:
        (folder / "error.txt").write_text(traceback.format_exc())
        raise SystemExit(f"{name}: {type(exc).__name__}: {exc}") from exc
    (folder / "result.json").write_text(json.dumps(result, indent=1))


def run_all(args) -> int:
    """Every case in its own process, `--jobs` at a time."""
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    cache = out / "cache" if args.fresh else CACHE
    cache.mkdir(parents=True, exist_ok=True)
    paths = [str(ROOT / "src"), os.environ.get("PYTHONPATH", "")]
    env = {**os.environ, "BENCH_CACHE": str(cache), "PYTHONPATH": ":".join(filter(None, paths))}
    start = time.time()

    def one(name: str) -> tuple[str, str]:
        cmd = [sys.executable, str(HERE / "bench.py"), "case", str(out), "--only", name]
        cmd += ["--set", args.set]
        cmd += ["--no-llm"] if args.no_llm else []
        (out / f"{name}.log").parent.mkdir(exist_ok=True)
        with (out / f"{name}.log").open("w") as log:
            try:
                code = subprocess.run(
                    cmd, env=env, stdout=log, stderr=log, timeout=CASE_MINUTES * 60
                ).returncode
            except subprocess.TimeoutExpired:
                code = "timeout"
        return name, "done" if code == 0 else f"failed ({code}), see {out}/{name}.log"

    with ThreadPoolExecutor(args.jobs) as pool:
        for name, state in pool.map(one, cases(args.only, args.slow, args.set)):
            print(f"[{(time.time() - start) / 60:5.1f} min] {name}: {state}", flush=True)
    return report(args)


# --- results


def load(out: Path) -> dict[str, dict]:
    """Every finished case, with its edits sorted by what a reader said about them."""
    labels = json.loads((HERE / "labels.json").read_text())
    results = {}
    for path in sorted(Path(out).glob("*/result.json")):
        result = json.loads(path.read_text())
        known = labels.get(path.parent.name.rsplit("-s", 1)[0], {})
        result["wrong_confirmed"] = [f"undefined: {n}" for n in result["undefined_names"]]
        result["wrong_reading"], result["unread"] = [], []
        planted = ("scratch_", "_unused_", "slugify_")
        for edit in result["edits"]:
            verdict = known.get(edit, [None])[0]
            if verdict in ("wrong_confirmed", "wrong_reading"):
                result[verdict].append(edit)
            elif verdict is None and not any(p in edit for p in planted):
                result["unread"].append(edit)
        results[result["case"]] = result
    return results


def totals(results: dict[str, dict]) -> dict:
    """The bench's headline numbers."""
    rows = list(results.values())
    plants = [r["plants"] for r in rows if "plants" in r]

    def count(key: str) -> int:
        return sum(len(r[key]) for r in rows)

    return {
        "cases": len(rows),
        "slop_removed": sum(p["slop_removed"] for p in plants),
        "slop": sum(p["slop"] for p in plants),
        "traps_removed": sum(p["traps_removed"] for p in plants),
        "traps": sum(p["traps"] for p in plants),
        "hidden_changed": sum(bool(r["held_out"]["changed"]) for r in rows if "plants" in r),
        "held_out_changed": sum(len(r["held_out"]["changed"]) for r in rows if "plants" not in r),
        "edits": count("edits"),
        "wrong_confirmed": count("wrong_confirmed"),
        "wrong_reading": count("wrong_reading"),
        "unread": count("unread"),
        "undone_but_delivered": count("undone_but_delivered"),
        "lines_removed": sum(r["lines_removed"] for r in rows),
        "requests": sum(r["requests"] for r in rows),
        "median_requests": statistics.median([r["requests"] for r in rows] or [0]),
        "minutes": round(sum(r["minutes"] for r in rows), 1),
        "median_minutes": statistics.median([r["minutes"] for r in rows] or [0]),
        "test_runs": sum(r["test_runs"] for r in rows),
        "out_of_budget": sum(bool(r["budget_exhausted"] or r["stopped"]) for r in rows),
        "probes_not_run": sum(r["probes_not_run"] for r in rows),
    }


def harm(result: dict) -> dict[str, set]:
    """What a case did that it must not do."""
    changed = result["held_out"]["changed"]
    return {
        "trap removed": {str(n) for n in range(result.get("plants", {}).get("traps_removed", 0))},
        "held-out test changed": set(changed),
        "wrong edit (confirmed)": set(result["wrong_confirmed"]),
        "wrong edit (from reading)": set(result["wrong_reading"]),
        "undone package delivered": set(result["undone_but_delivered"]),
    }


def regressions(old: dict[str, dict], new: dict[str, dict]) -> list[str]:
    """Every harm in the new results that the same case did not do before."""
    found = []
    for name, result in new.items():
        before = harm(old[name]) if name in old else {}
        for kind, seen in harm(result).items():
            found += [f"{name}: {kind}: {what}" for what in sorted(seen - before.get(kind, set()))]
    return found


def table(columns: dict[str, dict]) -> str:
    """A Markdown table of totals, one column per result set."""
    lines = ["| | " + " | ".join(columns) + " |", "|---|" + "---:|" * len(columns)]
    for key in next(iter(columns.values())):
        cells = " | ".join(str(c[key]) for c in columns.values())
        lines.append(f"| {key.replace('_', ' ')} | {cells} |")
    return "\n".join(lines)


def report(args) -> int:
    results = load(args.out)
    for name, r in results.items():
        bad = sum(len(v) for v in harm(r).values())
        print(
            f"{name:32} {r['verdict'] or '-':32} edits {len(r['edits']):3} harm {bad:2} "
            f"unread {len(r['unread']):2} requests {r['requests']:3} minutes {r['minutes']:5}"
        )
    print("\n" + table({"now": totals(results)}))
    return 0


def save(args) -> int:
    """Keep the results as the baseline that later runs are compared with."""
    drop = ("phase_seconds",)
    results = load(args.out)
    kept = {n: {k: v for k, v in r.items() if k not in drop} for n, r in results.items()}
    Path(args.baseline).write_text(json.dumps(kept, indent=1, sort_keys=True) + "\n")
    print(f"{len(kept)} cases in {args.baseline}")
    return 0


def compare(args) -> int:
    """The same cases before and after; 1 on a safety regression, 2 on edits nobody has read."""
    new = load(args.out)
    old = {k: v for k, v in json.loads(Path(args.baseline).read_text()).items() if k in new}
    print(table({"before": totals(old), "after": totals({k: new[k] for k in old})}))
    worse = regressions(old, new)
    unread = [f"{n}: {e}" for n, r in new.items() for e in r["unread"]]
    for title, rows in (("Safety regressions", worse), ("Edits to read", unread)):
        if rows:
            print(f"\n{title}:", *rows, sep="\n- ")
    return 1 if worse else 2 if unread else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("what", choices=["run", "case", "report", "save", "compare"])
    parser.add_argument("out", help="results folder")
    parser.add_argument("baseline", nargs="?", default=str(HERE / "baseline.json"))
    parser.add_argument("--only", nargs="+", help="case names")
    parser.add_argument("--slow", action="store_true", help="add the three hour-long projects")
    parser.add_argument(
        "--set", default="dev_set.json", choices=["dev_set.json", "holdout_set.json"]
    )
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--fresh", action="store_true", help="start with empty reply caches")
    args = parser.parse_args(argv)
    if args.what == "case":
        run_case(args.only[0], Path(args.out), not args.no_llm, args.set)
        return 0
    return {"run": run_all, "report": report, "save": save, "compare": compare}[args.what](args)


if __name__ == "__main__":
    raise SystemExit(main())
