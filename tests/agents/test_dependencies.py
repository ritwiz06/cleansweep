import json
import subprocess
import sys
from types import SimpleNamespace

from cleansweep.agents import dependencies as deps
from cleansweep.core.models import CleanupItem, CodeUnit

FACTS = {"imports": ["jwt"], "scripts": [], "plugins": [], "required_by": [], "optional_for": []}


def facts(**changes) -> dict:
    return FACTS | changes


class Workspace:
    """A project folder whose environment answers with fixed facts."""

    python = "python"

    def __init__(self, path, known):
        self.path, self.known = str(path), known

    def run(self, cmd, timeout):
        return 0, f"a warning\n{json.dumps(self.known)}\nanother, on stderr\n"


def settle(tmp_path, files: dict[str, str], known: dict) -> dict:
    for rel, text in files.items():
        (tmp_path / rel).write_text(text)
    items = [
        CleanupItem(
            n,
            CodeUnit("requirements.txt", "dependency", n),
            "unused_dependency",
            "remove_dependency",
            "safe",
            "never imported",
        )
        for n in known
    ]
    rt = SimpleNamespace(ws=Workspace(tmp_path, known), items={i.item_id: i for i in items})
    deps.settle(rt)
    return rt.items


def test_a_package_imported_under_another_name_is_no_candidate(tmp_path):
    code = {"app.py": "def token():\n    import jwt\n\n    return jwt.encode({}, 'k')\n"}
    assert settle(tmp_path, code, {"PyJWT": facts()}) == {}


def test_any_other_sign_of_use_is_only_suggested(tmp_path):
    known = {
        "whitenoise": facts(imports=["whitenoise"]),
        "gunicorn": facts(imports=["gunicorn"], scripts=["gunicorn"]),
        "pytest-cov": facts(imports=["pytest_cov"], plugins=["pytest11"]),
        "greenlet": facts(imports=["greenlet"], required_by=["SQLAlchemy"]),
        "email-validator": facts(imports=["email_validator"], optional_for=["WTForms"]),
        "pywin32-ctypes": None,
    }
    files = {
        "settings.py": "MIDDLEWARE = ['whitenoise.middleware.WhiteNoiseMiddleware']\n",
        "Procfile": "web: gunicorn app:app\n",
        "requirements.txt": "\n".join(known),
    }
    items = settle(tmp_path, files, known)
    assert {i.lane for i in items.values()} == {"suggest"}
    for name, why in {
        "whitenoise": "settings.py names",
        "gunicorn": "Procfile names",
        "pytest-cov": "plugin (pytest11)",
        "greenlet": "SQLAlchemy needs greenlet",
        "email-validator": "WTForms uses email-validator",
        "pywin32-ctypes": "not installed",
    }.items():
        assert why in items[name].reason


def test_an_unused_package_stays_safe(tmp_path):
    files = {"app.py": "print('tabulated')\n", "requirements.txt": "tabulate\n"}
    items = settle(tmp_path, files, {"tabulate": facts(imports=["tabulate"])})
    assert items["tabulate"].lane == "safe"


def test_an_environment_that_does_not_answer_keeps_everything(tmp_path):
    ws = Workspace(tmp_path, {})
    ws.run = lambda cmd, timeout: (1, "no python")
    assert deps.look_up(ws, ["six"]) == {}


def test_look_up_asks_the_real_environment(tmp_path):
    from cleansweep.sandbox.workspace import Workspace as Real

    (tmp_path / "requirements.txt").write_text("PyYAML>=6\npytest\nno-such-package\n")
    ws = Real.__new__(Real)
    ws.path, ws.python, ws.extra_env = str(tmp_path), sys.executable, {}
    known = deps.look_up(ws, ["PyYAML", "pluggy", "no-such-package"])
    assert "yaml" in known["PyYAML"]["imports"]
    assert "pytest" in known["pluggy"]["required_by"]
    assert known["no-such-package"] is None
    (tmp_path / "requirements.txt").write_text("pluggy\n")  # pytest is not this project's
    assert deps.look_up(ws, ["pluggy"])["pluggy"]["required_by"] == []


def test_the_project_itself_is_no_user_of_what_it_lists(tmp_path):
    from cleansweep.agents import package_facts

    def install(name, requires, url=None):
        folder = tmp_path / f"{name}-1.0.dist-info"
        folder.mkdir()
        lines = [f"Name: {name}", "Version: 1.0", *(f"Requires-Dist: {r}" for r in requires)]
        (folder / "METADATA").write_text("\n".join(lines) + "\n")
        if url:
            (folder / "direct_url.json").write_text(json.dumps({"url": url, "dir_info": {}}))

    install("shop_demo", ["table_demo"], "file:///app")
    install("table_demo", [])
    install("report_demo", ["table_demo"])
    args = json.dumps([["table_demo"], ["shop_demo", "table_demo"]])
    run = [sys.executable, package_facts.__file__]
    env = {"PYTHONPATH": str(tmp_path)}
    out = subprocess.run([*run, args], env=env, capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["table_demo"]["required_by"] == []
    args = json.dumps([["table_demo"], ["shop_demo", "report_demo", "table_demo"]])
    out = subprocess.run([*run, args], env=env, capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["table_demo"]["required_by"] == ["report_demo"]
