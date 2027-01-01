"""Choose the holdout projects by the rules in holdout.md. Nothing here runs CleanSweep on them.

python scripts/dev/holdout.py select
"""

from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "src")]
import bench  # noqa: E402

OUT = HERE / "holdout_set.json"
SEED, WANTED, AT_ONCE = 20261231, 10, 3
DOGFOOD = {
    "healthchecks/healthchecks",
    "rednafi/fastapi-nano",
    "miguelgrinberg/microblog",
    "lucidrains/vit-pytorch",
    "simonw/sqlite-utils",
    "jaraco/keyring",
    "darrenburns/posting",
    "rlabbe/Kalman-and-Bayesian-Filters-in-Python",
    "beetbox/beets",
    "s0md3v/Photon",
    "ritwiz06/cleansweep",
}


def search() -> list[str]:
    """Names of the projects the GitHub queries return."""
    found = []
    for year in range(2014, 2026):
        query = (
            "language:python stars:300..5000 pushed:>=2026-10-01 size:<=50000 archived:false "
            f"fork:false created:{year}-01-01..{year}-12-31"
        )
        cmd = ["gh", "api", "-X", "GET", "search/repositories", "-f", f"q={query}"]
        out = subprocess.run(
            [*cmd, "-F", "per_page=100"], capture_output=True, text=True, check=True
        ).stdout
        found += [item["full_name"] for item in json.loads(out)["items"]]
    return sorted(set(found))


def seen_before() -> set[str]:
    """Projects that already appear in the course data, lower case."""
    import pandas as pd

    raw = bench.DATA / "data" / "raw"
    names = set(pd.read_parquet(raw / "aidev" / "repository.parquet")["full_name"])
    names |= set(pd.read_parquet(raw / "swebench_verified.parquet")["repo"])
    dev = json.loads((HERE / "dev_set.json").read_text())
    names |= set(dev["injected"]) | set(dev["injected_slow"]) | DOGFOOD
    return {n.lower() for n in names}


def image_for(tree: Path) -> str:
    """The oldest image from Python 3.11 up that the project's requires-python accepts."""
    try:
        project = tomllib.loads((tree / "pyproject.toml").read_text()).get("project", {})
    except (OSError, tomllib.TOMLDecodeError):
        project = {}
    low = re.search(r">=?\s*3\.(\d+)", str(project.get("requires-python", "")))
    return f"python:3.{max(11, int(low.group(1)) if low else 0)}"


def screen(name: str) -> dict:
    """{"repo", "commit", "image", counts} for a project that fits the rules, else "dropped"."""
    folder = Path(tempfile.mkdtemp(prefix="cs_holdout_"))
    row: dict = {"repo": name}
    try:
        clone = folder / name.split("/")[1]
        cmd = ["git", "clone", "-q", "--depth", "1", f"https://github.com/{name}", str(clone)]
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
        row["commit"] = bench.git(clone, "rev-parse", "HEAD").strip()
        files = [f for f in bench.git(clone, "ls-files").splitlines() if f.endswith(".py")]
        held = bench.held_out(files)
        row |= {"python_files": len(files), "held_modules": len(held), "image": image_for(clone)}
        if not 20 <= len(files) <= 600:
            return row | {"dropped": "not 20 to 600 Python files"}
        if len(held) < 2:
            return row | {"dropped": "fewer than 4 test modules"}
        runs = baseline(clone, row["image"])
        seconds = max(r["seconds"] for r in runs)
        stable = [t for t, s in runs[0]["statuses"].items() if s == "passed"]
        stable = [t for t in stable if runs[1]["statuses"].get(t) == "passed"]
        row["suite_seconds"] = round(seconds)
        row["held_passing"] = sum(bench.in_modules(t, held) for t in stable)
        if seconds > 180:
            return row | {"dropped": "the suite takes more than 180 seconds"}
        if row["held_passing"] < 20:
            return row | {"dropped": "fewer than 20 held-out tests pass twice"}
        return row
    except Exception as exc:
        return row | {"dropped": f"{type(exc).__name__}: {str(exc)[:120]}"}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def baseline(tree: Path, image: str) -> list[dict]:
    """Two runs of the suite in the sandbox."""
    from cleansweep.agents.environment import install_plan
    from cleansweep.sandbox.container import open_container

    steps = install_plan(tree, which=lambda tool: None)["steps"]
    ws = open_container(tree, "holdout", {"clean_image": image}, steps)
    try:
        runs = []
        for _ in range(2):
            result = ws.run_tests(None, timeout=240)
            runs.append({"seconds": result.duration_s, "statuses": dict(ws.last_statuses)})
        return runs
    finally:
        ws.close()


def select() -> None:
    """Screen candidates in their seeded order until ten pass."""
    old = seen_before()
    names = [n for n in search() if n.lower() not in old]
    random.Random(SEED).shuffle(names)
    print(f"{len(names)} candidates", flush=True)
    rows: list[dict] = []
    with ThreadPoolExecutor(AT_ONCE) as pool:
        for start in range(0, len(names), AT_ONCE):
            for row in pool.map(screen, names[start : start + AT_ONCE]):
                rows.append(row)
                print(json.dumps(row), flush=True)
            if sum("dropped" not in r for r in rows) >= WANTED:
                break
    chosen = [r for r in rows if "dropped" not in r][:WANTED]
    data = {
        "chosen": "2026-12-31",
        "seed": SEED,
        "candidates": len(names),
        "projects": chosen,
        "dropped": [r for r in rows if "dropped" in r],
    }
    OUT.write_text(json.dumps(data, indent=1) + "\n")


if __name__ == "__main__":
    if sys.argv[1:] != ["select"]:
        raise SystemExit(__doc__)
    select()
