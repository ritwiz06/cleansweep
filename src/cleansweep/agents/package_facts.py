"""What the Python environment running this file knows about some packages. dependencies.py runs
it with the project's interpreter: python -c <this file> '[[candidates], [declared packages]]'.

Prints {name: facts} as JSON; a package that is not installed is null. Only packages the declared
ones bring in count as users, because the environment can hold others (a test runner, CleanSweep's
own). Standard library only."""

import importlib.metadata as md
import json
import re
import sys

SCRIPTS = {"console_scripts", "gui_scripts"}
DEVELOPERS = re.compile(r"dev|test|doc|lint|typ|build")  # extras that say nothing about use


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name or "").lower()


def imports_of(dist: md.Distribution) -> list[str]:
    """The top-level modules a package installs."""
    names = set((dist.read_text("top_level.txt") or "").split())
    for f in dist.files or []:
        first = f.parts[0]
        if first.startswith("..") or first.endswith((".dist-info", ".egg-info", ".data")):
            continue
        if f.suffix in (".py", ".so", ".pyd", ".pyi"):
            names.add(first.split(".")[0])
    return sorted(n for n in names if n.isidentifier() and n != "__pycache__")


def needs_of(dist: md.Distribution) -> list[tuple[str, bool]]:
    """(package, whether an extra needs it) for everything a package requires."""
    found = []
    for line in dist.requires or []:
        extra = re.search(r"extra\s*==\s*[\"']([^\"']+)", line)
        if extra is None or not DEVELOPERS.match(extra.group(1)):
            name = re.match(r"[A-Za-z0-9_.-]+", line)
            found.append((norm(name.group(0) if name else ""), extra is not None))
    return found


def from_a_folder(dist: md.Distribution) -> bool:
    """Whether it was installed from a local folder: that is the project itself, and its own
    list is what is being checked."""
    return '"file:' in (dist.read_text("direct_url.json") or "")


def importers(dists: list[md.Distribution], modules: list[str]) -> list[tuple[str, str]]:
    """(package, module) for each module that another package's code imports."""
    names = "|".join(map(re.escape, modules)).encode()
    pattern = re.compile(rb"^[ \t]*(?:from|import)[ \t]+(" + names + rb")\b", re.MULTILINE)
    found = set()
    for dist in dists if modules else []:
        for f in dist.files or []:
            if f.suffix == ".py" and not {"test", "tests"} & set(f.parts):
                try:
                    with open(dist.locate_file(f), "rb") as handle:
                        hits = pattern.findall(handle.read())
                except OSError:
                    continue
                found |= {(dist.metadata["Name"], hit.decode()) for hit in hits}
    return sorted(found)


def main(candidates: list[str], declared: list[str]) -> dict[str, dict | None]:
    dists = {norm(d.metadata["Name"]): d for d in md.distributions() if d.metadata["Name"]}
    queue, project = [norm(n) for n in declared], set()
    while queue:
        key = queue.pop()
        if key in dists and key not in project:
            project.add(key)
            queue += [need for need, extra in needs_of(dists[key]) if not extra]
    project = {key for key in project if not from_a_folder(dists[key])}
    facts: dict[str, dict | None] = dict.fromkeys(candidates)
    for name in candidates:
        dist = dists.get(norm(name))
        if dist is None:
            continue
        points = list(dist.entry_points)
        facts[name] = {
            "imports": imports_of(dist),
            "scripts": [p.name for p in points if p.group in SCRIPTS],
            "plugins": sorted({p.group for p in points} - SCRIPTS),
            "required_by": [],
            "optional_for": [],
        }
    found = {n: f for n, f in facts.items() if f}
    for key in sorted(project):
        for need, extra in needs_of(dists[key]):
            for name, fact in found.items():
                users = fact["optional_for" if extra else "required_by"]
                user = dists[key].metadata["Name"]
                if norm(name) == need != key and user not in users:
                    users.append(user)
    others = [dists[k] for k in sorted(project - {"pip", "setuptools"})]
    for user, module in importers(
        others, sorted({m for f in found.values() for m in f["imports"]})
    ):
        for name, fact in found.items():
            known = fact["required_by"] + fact["optional_for"]
            if module in fact["imports"] and user not in known and norm(user) != norm(name):
                fact["optional_for"].append(user)
    return facts


if __name__ == "__main__":
    print(json.dumps(main(*json.loads(sys.argv[1]))))
