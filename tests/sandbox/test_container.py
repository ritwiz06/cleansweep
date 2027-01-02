import shutil
import subprocess

import pytest

from cleansweep.sandbox import container
from cleansweep.sandbox.workspace import GIT_ID

needs_docker = pytest.mark.skipif(shutil.which("docker") is None, reason="docker not installed")


def _repo(root, author: str):
    root.mkdir(parents=True)
    (root / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    who = ["-c", "user.name=agent_a", "-c", f"user.email={author}"]
    subprocess.run(["git", *GIT_ID[4:], *who, "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", *GIT_ID[4:], *who, "commit", "-qm", "start"], cwd=root, check=True)
    return root


def _my_email(tmp_path, monkeypatch, email: str | None) -> None:
    config = tmp_path / "gitconfig"
    config.write_text(f"[user]\n\temail = {email}\n" if email else "")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))


def test_auto_runs_on_this_machine_only_in_a_repository_you_own(tmp_path, monkeypatch):
    _my_email(tmp_path, monkeypatch, "agent_a@example.com")
    mine = _repo(tmp_path / "mine", "agent_a@example.com")
    assert container.choose(mine) == (
        "none",
        "a git repository with commits by you (agent_a@example.com)",
    )
    (mine / "sub").mkdir()
    assert container.choose(mine / "sub")[0] == "none"  # a folder inside it
    assert container.choose(mine, untrusted=True) == ("docker", "--untrusted")
    theirs = _repo(tmp_path / "theirs", "agent_b@example.com")
    # the repository's own config cannot make it yours
    subprocess.run(["git", "config", "user.email", "agent_b@example.com"], cwd=theirs, check=True)
    mode, why = container.choose(theirs)
    assert mode == "docker" and why.endswith("no commit by you (agent_a@example.com)")
    plain = tmp_path / "plain"
    plain.mkdir()
    assert container.choose(plain) == ("docker", "not a git repository")
    assert container.choose(plain, "none") == ("none", "--sandbox none")
    _my_email(tmp_path, monkeypatch, None)
    assert container.choose(mine)[0] == "docker"
    with pytest.raises(ValueError, match="sandbox must be one of"):
        container.choose(plain, "vm")


def test_docker_missing_or_not_running_is_a_sandbox_error(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(container.subprocess, "run", missing)
    with pytest.raises(container.SandboxError, match="Docker is not installed"):
        container.check_docker()
    down = subprocess.CompletedProcess(["docker", "info"], 1, "", "Cannot connect")
    monkeypatch.setattr(container.subprocess, "run", lambda *a, **k: down)
    with pytest.raises(container.SandboxError, match="Docker is not running"):
        container.check_docker()


@pytest.mark.parametrize(
    "name, text, image",
    [
        ("pyproject.toml", '[project]\nname = "a"\nrequires-python = ">=3.13"\n', "python:3.13"),
        ("pyproject.toml", '[project]\nname = "a"\nrequires-python = ">=3.8"\n', "python:3.11"),
        ("pyproject.toml", '[project]\nname = "a"\nrequires-python = "<3.9"\n', "python:3.11"),
        ("pyproject.toml", '[tool.poetry.dependencies]\npython = "^3.12"\n', "python:3.12"),
        ("setup.cfg", "[options]\npython_requires = >=3.12\n", "python:3.12"),
        ("setup.py", "setup(\n    python_requires='>=3.12',\n)\n", "python:3.12"),
        ("a.py", "x = 1\n", "python:3.11"),
    ],
)
def test_the_image_has_a_python_the_project_allows(tmp_path, name, text, image):
    (tmp_path / name).write_text(text)
    assert container.python_image(tmp_path) == image


def test_the_first_pip_error_is_shown_not_the_last_notice():
    out = "ERROR: Package 'a' requires a different Python: 3.11 not in '>=3.13'\n[notice] upgrade"
    assert container.pip_error(out).startswith("ERROR: Package 'a' requires")
    assert container.pip_error("something broke\n") == "something broke"
    assert container.pip_error("") == ""


def test_a_failed_install_still_installs_the_test_tools(tmp_path, monkeypatch):
    ran = []
    ws = object.__new__(container.ContainerWorkspace)

    def run(command, timeout):
        ran.append(command)
        bad = "-e" in command
        return int(bad), "ERROR: a requires a different Python" if bad else ""

    monkeypatch.setattr(ws, "_exec", run)
    line = ws.install([["pip", "install", "-e", "."], ["pip", "install", "-r", "dev.txt"]])
    assert line.startswith("install failed in the container (pip install -e .: ERROR: a requires")
    assert len(ran) == 3 and ran[-1].endswith("pytest coverage")
    assert ws.wrong_python


@pytest.mark.docker
@needs_docker
def test_project_code_has_no_network_after_the_install(tmp_path):
    root = _repo(tmp_path / "ws", "agent_a@example.com")
    ws = container.open_container(root, "local:ws", {}, install=[])
    try:
        assert "installed in the container" in ws.install_info  # pytest came over it
        probe = "import pytest, socket; socket.create_connection(('1.1.1.1', 53), timeout=5)"
        code, out = ws.run(["python", "-c", probe])
        assert code != 0 and ("OSError" in out or "unreachable" in out), out
    finally:
        ws.close()
    assert root.is_dir()  # the container goes, the workspace stays
