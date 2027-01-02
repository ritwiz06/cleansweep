"""`clean --sandbox docker`: the project's code runs only in a Python container.

The mechanics are the AIDev workspace's: the workspace folder stays on the host (the agents'
static tools only parse its files) and is copied into the container's /repo, its changes pushed
in and checked by hash before every command (see aidev_docker); the container installs the project
with network access, then is cut off from the network before any of the project's own code
runs (tests, imports, probes). Removing the container leaves the workspace folder, which holds
the delivered branch.

`auto` picks the sandbox: none (this machine) for a folder in a git repository you own, docker
for anything else. Owned means the repository has at least one commit whose author email is
your `git config --global user.email` (not the repository's own setting, which its owner
chose); a plain folder, a repository with no commits, or no user.email set count as not
owned."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import subprocess
import time
import tomllib
from pathlib import Path

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from .aidev_docker import IMAGE, JUNIT, MOUNT, AidevWorkspace, _docker
from .workspace import UNITTEST_PY, own_cache

SANDBOXES = ("auto", "docker", "none")
PREFIX = "cs-clean-"
OWNER_LABEL = "cleansweep.owner"  # the pid of the run that started the container
INSTALL_TIMEOUT = 900
TOOLS = ["pip", "install", "pytest", "coverage"]  # the test runner and the probes' coverage
PYTHONS = ("3.11", "3.12", "3.13", "3.14")  # the first one the project allows is used
NEWER = "3.13"  # tried when pip says a requirement needs a newer Python
WRONG_PYTHON = re.compile(r"requires a different python|Requires-Python", re.I)


class SandboxError(RuntimeError):
    """The sandbox cannot be set up: Docker is missing or not running, or the network stays on."""


def _git(path: Path, *args: str) -> str | None:
    proc = subprocess.run(["git", *args], cwd=path, capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else None


def owner(path: str | Path) -> tuple[bool, str]:
    """(is the folder in a git repository you own, why)."""
    path = Path(path)
    if not path.is_dir() or _git(path, "rev-parse", "--show-toplevel") is None:
        return False, "not a git repository"
    # your own setting, not the repository's: its .git/config could name its authors
    email = _git(Path.home(), "config", "--global", "user.email")
    if not email:
        return False, "a git repository, but your git config has no user.email to compare with"
    authors = (_git(path, "log", "--format=%ae") or "").lower().split()
    if email.lower() not in authors:
        return False, f"a git repository with no commit by you ({email})"
    return True, f"a git repository with commits by you ({email})"


def choose(path: str | Path, setting: str = "auto", untrusted: bool = False) -> tuple[str, str]:
    """("docker" or "none", why) for a project folder."""
    if setting not in SANDBOXES:
        raise ValueError(f"sandbox must be one of {', '.join(SANDBOXES)}, got {setting!r}")
    if untrusted:
        return "docker", "--untrusted"
    if setting != "auto":
        return setting, f"--sandbox {setting}"
    mine, why = owner(path)
    return ("none" if mine else "docker"), why


def check_docker() -> None:
    """Raise SandboxError unless the docker command works and its daemon answers."""
    try:
        proc = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise SandboxError("Docker is not installed; install it, or use --sandbox none") from None
    except subprocess.TimeoutExpired:
        proc = None
    if proc is None or proc.returncode != 0:
        raise SandboxError(
            "Docker is not running; start it, or use --sandbox none for a project you trust"
        )


def pip_error(out: str) -> str:
    """The line of pip's output that says what went wrong: its first error, not its last notice."""
    lines = [line.strip() for line in out.strip().splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("ERROR:")]
    return (errors or lines[-1:] or [""])[0][:200]


def _requires_python(path: Path) -> str:
    """The Python versions a project says it supports ("" when it does not say)."""
    try:
        data = tomllib.loads((path / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        data = {}
    poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {}).get("python", "")
    text = data.get("project", {}).get("requires-python") or poetry
    if not text:
        for name in ("setup.cfg", "setup.py"):
            file = path / name
            code = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
            found = re.search(r"^\s*python_requires\s*=\s*[\"']?([^\"'\n]+)", code, re.M)
            text = text or (found.group(1) if found else "")
    return re.sub(r"\^\s*3", ">=3", str(text))  # poetry's ^3.13


def python_image(path: str | Path) -> str:
    """The official image of the first Python in PYTHONS the project allows, else IMAGE."""
    try:
        allowed = SpecifierSet(_requires_python(Path(path)))
    except InvalidSpecifier:
        return IMAGE
    fits = [v for v in PYTHONS if allowed.contains(f"{v}.99")]
    return f"python:{fits[0]}" if fits else IMAGE


class ContainerWorkspace(AidevWorkspace):
    """A `clean` workspace whose commands run in a network-less Python container."""

    install_info = ""
    wrong_python = False  # pip refused a requirement because of the Python version

    def run_tests(self, test_paths: list[str] | None = None, timeout: int = 900):
        """The project's test command in the container (see Workspace.run_tests)."""
        runner = self.test_command.get("runner", "pytest")
        if runner == "command":
            self.test_runs += 1
            return self._run_command(timeout)
        if runner == "unittest":
            cmd = ["python", "-c", UNITTEST_PY, JUNIT, *self._unittest_args(test_paths)]
        else:
            cmd = ["python", "-m", "pytest", "-q", *own_cache("/tmp"), f"--junitxml={JUNIT}"]
            cmd += ["--continue-on-collection-errors", *self.pytest_args]
            cmd += test_paths or self.test_command.get("paths", [])
        return self._junit_run(cmd, timeout)

    def install(self, steps: list[list[str]]) -> str:
        """Run pip install steps ("pip install ...") while the network is on; a line for the
        report. One failing step does not stop the others, and the test tools always follow."""
        failed = [f for f in map(self._pip, [*steps, TOOLS]) if f]
        shown = " && ".join(shlex.join(s) for s in steps) or "nothing to install"
        what = "installed in the container"
        if failed:
            what = f"install failed in the container ({'; '.join(failed)})"
        return f"{what} ({shown}); network off after the install"

    def _pip(self, step: list[str]) -> str | None:
        """Run one pip step; why it failed, or None."""
        argv = ["python", "-m", "pip", "install", "-q", "--disable-pip-version-check", *step[2:]]
        code, out = self._exec(shlex.join(argv), INSTALL_TIMEOUT)
        if code == 0:
            return None
        self.wrong_python |= bool(WRONG_PYTHON.search(out))
        return f"{shlex.join(step)}: {pip_error(out) or f'exit {code}'}"

    def close(self) -> None:
        """Remove the container; the workspace folder stays."""
        _docker(["rm", "-f", self.container])


def open_container(
    path: str | Path, repo_id: str, cfg: dict | None, install: list[list[str]]
) -> ContainerWorkspace:
    """Start a container on a workspace folder, run the install steps, then cut the network.
    The image has a Python the project supports, unless the clean_image setting names one."""
    cfg = cfg or {}
    check_docker()
    path = Path(path).resolve()
    image = cfg.get("clean_image") or python_image(path)
    ws = _start(path, repo_id, cfg, image)
    ws.install_info = ws.install(install)
    if ws.wrong_python and "clean_image" not in cfg and image < f"python:{NEWER}":
        ws.close()
        image = f"python:{NEWER}"
        ws = _start(path, repo_id, cfg, image)
        ws.install_info = ws.install(install)
    ws.install_info = f"{image}: {ws.install_info}"
    cut = _docker(["network", "disconnect", "bridge", ws.container])
    if cut.returncode != 0:
        ws.close()
        raise SandboxError(f"could not turn the container's network off: {cut.stderr.strip()}")
    return ws


def _start(path: Path, repo_id: str, cfg: dict, image: str) -> ContainerWorkspace:
    """A running container of the image with the workspace copied in; its network is on."""
    stamp = hashlib.sha1(f"{path}{time.time_ns()}".encode()).hexdigest()[:8]
    name = re.sub(r"[^a-zA-Z0-9_.-]", "-", f"{PREFIX}{path.parent.name}-{stamp}").lower()
    env = ["--label", f"{OWNER_LABEL}={os.getpid()}", "-e", "PYTHONDONTWRITEBYTECODE=1"]
    if (path / "src").is_dir():
        env += ["-e", f"PYTHONPATH={MOUNT}/src"]
    run = ["run", "-d", "--name", name, *env, "-w", MOUNT]
    proc = _docker([*run, image, "sleep", "infinity"], timeout=900)
    if proc.returncode != 0:
        _docker(["rm", "-f", name])
        raise SandboxError(f"could not start the {image} container: {proc.stderr.strip()[-300:]}")
    ws = ContainerWorkspace(path, repo_id, cfg, name)
    ws.copy_in()
    return ws
