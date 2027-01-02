"""Is a dependency that no code seems to import really unused? Asks the environment the project is
installed in: a package's import names (PyJWT is imported as jwt), its commands and plugins, and
the installed packages that use it. A package with any sign of use, or that cannot be looked up,
is never removed."""

from __future__ import annotations

import json
import re
from pathlib import Path

from cleansweep.analysis.graph import SKIP_DIRS
from cleansweep.sandbox.workspace import printed_json

FACTS = Path(__file__).with_name("package_facts.py")  # runs in the project's environment
LOOK_UP_SECONDS = 180
# where a package is used without an import: commands, settings and container files
CONFIG_SUFFIXES = {".sh", ".cfg", ".ini", ".toml", ".yml", ".yaml", ".json", ".conf", ".env"}
CONFIG_NAMES = ("procfile", "dockerfile", "makefile", "justfile", "containerfile")


def declared_packages(root: Path) -> list[str]:
    """Names of the packages the project declares: pyproject.toml, setup.cfg and requirements
    files. Words that are no package do no harm: they are not installed."""
    found: set[str] = set()
    for path in [root / "pyproject.toml", root / "setup.cfg", root / "setup.py"]:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            found |= set(re.findall(r"""^\s*["']?([A-Za-z0-9][\w.-]*)""", text, re.MULTILINE))
            found |= set(re.findall(r"""["']([A-Za-z0-9][\w.-]*)""", text))
    for path in [*root.glob("*requirements*.txt"), *root.glob("requirements/*.txt")]:
        text = path.read_text(encoding="utf-8", errors="replace")
        found |= set(re.findall(r"^\s*([A-Za-z0-9][\w.-]*)", text, re.MULTILINE))
    return sorted(found)


def look_up(ws, names: list[str]) -> dict[str, dict | None]:
    """What the project's environment knows about each package; {} when it can't be asked."""
    args = json.dumps([names, declared_packages(Path(ws.path))])
    code, out = ws.run([ws.python, "-c", FACTS.read_text(), args], timeout=LOOK_UP_SECONDS)
    try:
        return printed_json(out) if code == 0 else {}
    except ValueError:
        return {}


def project_uses(root: Path, declared_in: str, package: str, facts: dict) -> tuple[str, str]:
    """(how the project uses the package: "import", "name" or "", the file that does)."""
    modules = "|".join(map(re.escape, facts["imports"])) or r"(?!)"
    imported = re.compile(rf"^\s*(?:from|import)\s+(?:{modules})\b", re.MULTILINE)
    dynamic = re.compile(rf"""["'](?:{modules})(?:[."':]|$)""")
    words = [package, *facts["imports"], *facts["scripts"]]
    named = re.compile(rf"(?<![\w-])(?:{'|'.join(map(re.escape, words))})(?![\w-])", re.IGNORECASE)
    first = ("", "")
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if SKIP_DIRS & set(rel.parts) or not path.is_file():
            continue
        name = path.name.lower()
        config = path.suffix in CONFIG_SUFFIXES or name.startswith(CONFIG_NAMES)
        if path.suffix not in (".py", ".pyi", ".ipynb") and not config:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix == ".ipynb":
            text = text.replace('"', "\n")
        if not config and imported.search(text):
            return "import", rel.as_posix()
        if rel.as_posix() == declared_in or "lock" in name or first[0]:
            continue
        if (named if config else dynamic).search(text):
            first = ("name", rel.as_posix())
    return first


def why_kept(package: str, facts: dict | None, use: tuple[str, str]) -> str:
    """Why a package that no code imports may still be needed, or ""."""
    if facts is None:
        return f"{package} is not installed in the test environment, so its use can't be checked"
    if use[0]:
        return f"{use[1]} names {package} or one of its modules or commands"
    if facts["plugins"]:
        return f"{package} is loaded as a plugin ({', '.join(facts['plugins'][:2])})"
    if facts["required_by"]:
        users = ", ".join(facts["required_by"][:3])
        return f"{users} needs {package}; the entry here only sets its version"
    if facts["optional_for"]:
        return f"{', '.join(facts['optional_for'][:3])} uses {package} when it is installed"
    return ""


def settle(rt) -> None:
    """AUDIT: drop candidates the project imports under another name; what may be needed in
    another way is only suggested."""
    items = [i for i in rt.items.values() if i.category == "unused_dependency" and i.unit.name]
    if not items:
        return
    known = look_up(rt.ws, sorted({i.unit.name for i in items}))
    for item in items:
        package = item.unit.name
        facts = known.get(package)
        use = project_uses(Path(rt.ws.path), item.unit.path, package, facts) if facts else ("", "")
        if use[0] == "import":
            del rt.items[item.item_id]
            continue
        why = why_kept(package, facts, use)
        if why:
            item.lane = "suggest"
            item.reason = f"No code imports {package}, but it may be needed: {why}."
        else:
            modules = ", ".join(facts["imports"]) or "nothing"
            item.evidence.append(
                f"installed here: provides {modules}; no installed package uses it"
            )
