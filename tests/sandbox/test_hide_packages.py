import subprocess
import sys
from pathlib import Path

import pytest

from cleansweep.sandbox.workspace import GIT_ID, VENV, Workspace

TEST = """import importlib.metadata
import importlib.util


def test_uses_it():
    import tables_demo.core


def test_without_it():
    assert importlib.util.find_spec("tables_demo") is None
    names = {d.metadata["Name"] for d in importlib.metadata.distributions()}
    assert "tables-demo" not in names and "pytest" in names


def test_the_shared_folder_stays():
    import shared_demo.other
"""


def _install(site: Path, name: str, files: list[str], requires: str = "") -> None:
    info = site / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Name: {name}\nVersion: 1.0\n{requires}")
    for rel in files:
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text("")
    (info / "RECORD").write_text("".join(f"{rel},,\n" for rel in files))


@pytest.fixture
def ws(tmp_path):
    repo = tmp_path / "workspace"
    repo.mkdir()
    (repo / "test_demo.py").write_text(TEST)
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run(["git", *GIT_ID, *args], cwd=repo, check=True)
    ws = Workspace(repo, "local:t")
    venv = tmp_path / VENV
    subprocess.run([sys.executable, "-m", "venv", venv], check=True)
    (site,) = venv.glob("lib/python*/site-packages")
    host = [p for p in sys.path if p.endswith("site-packages")]
    host.append(str(tmp_path / "host"))
    (tmp_path / "host").mkdir()
    (site / "_host.pth").write_text("\n".join(host) + "\n")
    _install(site, "tables-demo", ["tables_demo/__init__.py", "tables_demo/core.py"])
    _install(tmp_path / "host", "host-tool", ["tool.py"], "Requires-Dist: tables-demo\n")
    _install(site, "shared-demo-a", ["shared_demo/one.py"])
    _install(site, "shared-demo-b", ["shared_demo/other.py"], "Requires-Dist: needed-demo\n")
    _install(site, "needed-demo", ["needed_demo.py"])
    ws.python = str(venv / "bin" / "python")
    return ws


def test_a_hidden_package_looks_uninstalled_until_it_is_restored(ws):
    def passed():
        ws.run_tests()
        return {name.split("::")[1] for name, s in ws.last_statuses.items() if s == "passed"}

    assert passed() == {"test_uses_it", "test_the_shared_folder_stays"}
    states = ws.hide_packages(["Tables_Demo", "shared-demo-a", "needed-demo", "no-such-demo"])
    assert states == {
        "Tables_Demo": "hidden",
        "shared-demo-a": "hidden",
        "needed-demo": "required by shared-demo-b",
        "no-such-demo": "not installed",
    }
    assert passed() == {"test_without_it", "test_the_shared_folder_stays"}
    code, out = ws.run([ws.python, "-c", "import shared_demo.one"])
    assert code != 0 and "shared_demo.one" in out
    ws.restore_packages()
    assert passed() == {"test_uses_it", "test_the_shared_folder_stays"}


def test_an_environment_that_is_not_the_runs_own_is_left_alone(ws):
    ws.python = sys.executable
    assert ws.hide_packages(["pytest"]) is None
