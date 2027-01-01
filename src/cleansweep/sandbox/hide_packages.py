"""Make packages look uninstalled in the venv this file runs in, without moving a file:
python -c <this file> '["name", ...]' writes an import filter that the venv loads at start-up and
prints {name: "hidden" | "required by ..." | "not installed"}. Deleting the two FILTER files undoes
it. It also covers packages the venv borrows from the host. Standard library and pip only."""

import importlib.metadata as md
import json
import re
import sys
import sysconfig
from pathlib import Path

FILTER = ("_cleansweep_hidden.py", "_cleansweep_hidden.pth")
FINDER = """
import re, sys
from importlib.machinery import PathFinder
TOPS, MODULES, NAMES = {tops!r}, {modules!r}, {names!r}
class Finder(PathFinder):
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name.partition(".")[0] in TOPS or name in MODULES:
            return None
        return super().find_spec(name, path, target)
    @classmethod
    def find_distributions(cls, *args, **kwargs):
        for dist in PathFinder.find_distributions(*args, **kwargs):
            if re.sub(r"[-_.]+", "-", dist.metadata["Name"] or "").lower() not in NAMES:
                yield dist
sys.meta_path[:] = [Finder if f is PathFinder else f for f in sys.meta_path]
"""


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name or "").lower()


def modules_of(dist: md.Distribution) -> set[str]:
    """Dotted names of the modules a package installs."""
    found = set()
    for f in dist.files or []:
        if f.suffix in (".py", ".so", ".pyd") and not f.parts[0].startswith(".."):
            parts = [*f.parts[:-1], f.name.split(".")[0]]
            found.add(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    return found - {""}


def users_of(key: str, dists: dict) -> list[str]:
    """Packages of this venv that need this one. The project itself does not count, nor do
    packages borrowed from the host, such as CleanSweep's own tools."""
    from pip._vendor.packaging.requirements import InvalidRequirement, Requirement

    found = []
    for other, dist in dists.items():
        own = Path(str(dist.locate_file(""))).resolve().is_relative_to(Path(sys.prefix).resolve())
        if other == key or not own or '"file:' in (dist.read_text("direct_url.json") or ""):
            continue
        for line in dist.requires or []:
            try:
                need = Requirement(line)
            except InvalidRequirement:
                continue
            if norm(need.name) == key and (
                need.marker is None or need.marker.evaluate({"extra": ""})
            ):
                found.append(dist.metadata["Name"])
                break
    return sorted(found)


def main(names: list[str]) -> dict[str, str]:
    dists = {norm(d.metadata["Name"]): d for d in md.distributions() if d.metadata["Name"]}
    states, hidden = {}, set()
    for name in names:
        key = norm(name)
        if key not in dists:
            states[name] = "not installed"
        elif users := users_of(key, dists):
            states[name] = "required by " + ", ".join(users[:3])
        else:
            states[name] = "hidden"
            hidden.add(key)
    modules = {m for key in hidden for m in modules_of(dists[key])}
    shared = {  # top-level folders that other packages use too (google, zope): hide only modules
        m.partition(".")[0] for key, d in dists.items() if key not in hidden for m in modules_of(d)
    }
    tops = {m.partition(".")[0] for m in modules} - shared
    site = Path(sysconfig.get_paths()["purelib"])
    text = FINDER.format(tops=tops, modules=modules, names=hidden)
    (site / FILTER[0]).write_text(text, encoding="utf-8")
    (site / FILTER[1]).write_text("import _cleansweep_hidden\n", encoding="utf-8")
    return states


if __name__ == "__main__":
    print(json.dumps(main(json.loads(sys.argv[1]))))
