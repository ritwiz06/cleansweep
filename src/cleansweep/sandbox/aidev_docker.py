"""AIDev targets: an untrusted GitHub repository, run only inside a python:3.11 container.

The workspace folder (a git repo with a `base` commit, like a local workspace) is copied into
the container's own /repo, not mounted: Docker Desktop's file sharing can show a container a
deleted file or the old content of a file git or an atomic write replaced, for a moment, even
when idle. Before every command the workspace's changes are pushed in, and the hash of every
file changed since the start is checked inside the container; a file that still differs after
one retry fails the command as a stale workspace, never passes it. The container installs the
project with network access, then is cut off from the network before any of the project's
own code runs (tests, imports, probes). Static tools on the host only parse files.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from cleansweep.core.models import RunResult

from .local import WS_EXCLUDE, default_work_dir
from .workspace import (
    GIT_ID,
    Workspace,
    junit_statuses,
    own_cache,
    parse_junit,
    printed_json,
)

IMAGE = "python:3.11"
MOUNT = "/repo"
STALE_CODE = 75  # the exit code a command gets when the container's files could not be made fresh
JUNIT = "/tmp/cs_junit.xml"  # in the container
# Runs inside the container (python:3.11): install the project with whatever test/dev extras
# and dependency groups it declares, its requirements files, then pytest.
INSTALL_PY = r"""
import glob, os, subprocess, sys, tomllib
def pip(*args):
    return subprocess.run([sys.executable, "-m", "pip", "install", "-q", *args]).returncode
pip("--upgrade", "pip")
wanted = ("test", "tests", "testing", "dev", "develop")
ok = True
if os.path.exists("pyproject.toml") or os.path.exists("setup.py"):
    data = {}
    if os.path.exists("pyproject.toml"):
        with open("pyproject.toml", "rb") as f:
            data = tomllib.load(f)
    extras = [e for e in data.get("project", {}).get("optional-dependencies", {}) if e in wanted]
    target = ".[" + ",".join(extras) + "]" if extras else "."
    ok = pip("-e", target) == 0 or pip("-e", ".") == 0
    for group in data.get("dependency-groups", {}):
        if group in wanted:
            pip("--group", group)
for f in sorted(set(glob.glob("requirements*.txt") + glob.glob("*requirements*.txt")
                    + glob.glob("requirements/*.txt"))):
    if any(w in f for w in ("dev", "test", "requirements.txt")):
        pip("-r", f)
pip("pytest", "coverage")
sys.exit(0 if ok else 1)
"""
INSTALL = "python - <<'CS_EOF'\n" + INSTALL_PY + "\nCS_EOF"
# Runs inside the container: for each package, keep it when another installed distribution (not
# the project itself: installed from /repo or named like it) requires it, else move its installed
# files aside, the files pip uninstall would remove (the container has no network to reinstall
# them). Prints {name: state}.
HIDE_PY = r"""
import importlib.metadata as md, json, os, shutil, sys
from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.utils import canonicalize_name
STASH = "/tmp/cs_hidden"
try:
    import tomllib
    with open("/repo/pyproject.toml", "rb") as f:
        OWN = {canonicalize_name(tomllib.load(f).get("project", {}).get("name") or "")}
except Exception:
    OWN = set()
def project(d):
    if canonicalize_name(d.metadata["Name"] or "") in OWN - {""}:
        return True
    try:
        return "file:///repo" in (d.read_text("direct_url.json") or "")
    except Exception:
        return False
dists = {canonicalize_name(d.metadata["Name"]): d for d in md.distributions() if d.metadata["Name"]}
out = {}
for name in json.loads(sys.argv[1]):
    key = canonicalize_name(name)
    if key not in dists:
        out[name] = "not installed"
        continue
    users = []
    for other, d in dists.items():
        if other == key or project(d):
            continue
        for line in d.requires or []:
            try:
                req = Requirement(line)
            except Exception:
                continue
            if canonicalize_name(req.name) == key and (
                req.marker is None or req.marker.evaluate({"extra": ""})
            ):
                users.append(d.metadata["Name"])
                break
    if users:
        out[name] = "required by " + ", ".join(sorted(users)[:3])
        continue
    files = dists[key].files or []  # read once: the list is itself one of the moved files
    for f in files:
        src = str(dists[key].locate_file(f))
        if os.path.lexists(src):
            dst = STASH + os.path.abspath(src)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
    # a folder left without its files would still import, as an empty namespace package
    tops = {str(f).split("/")[0] for f in files if "/" in str(f)}
    for top in tops - {"..", "bin"}:
        root = str(dists[key].locate_file(top))
        for folder, _, files in os.walk(root, topdown=False):
            for f in files if all(f.endswith(".pyc") for f in files) else ():
                os.remove(os.path.join(folder, f))
            if not os.listdir(folder):
                os.rmdir(folder)
    out[name] = "hidden"
print(json.dumps(out))
"""
RESTORE_PY = r"""
import os, shutil
STASH = "/tmp/cs_hidden"
for folder, _, files in os.walk(STASH):
    for f in files:
        src = os.path.join(folder, f)
        dst = src[len(STASH):]
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
shutil.rmtree(STASH, ignore_errors=True)
"""


def _docker(args: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return subprocess.CompletedProcess(exc.cmd, 124, out, f"timeout after {timeout}s")


# Runs inside the container: the sha256 of each path read from stdin, null when absent.
HASH_PY = r"""
import hashlib, json, sys
out = {}
for path in json.load(sys.stdin):
    try:
        with open(path, "rb") as f:
            out[path] = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        out[path] = None
print(json.dumps(out))
"""
# Runs inside the container: remove each path read from stdin.
REMOVE_PY = r"""
import json, os, shutil, sys
for path in json.load(sys.stdin):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.lexists(path):
        os.remove(path)
"""


class StaleWorkspace(RuntimeError):
    """The container's copy still differs from the workspace after a retry."""


def scan(root: str | Path) -> dict[str, tuple[int, int]]:
    """{path: (size, mtime in ns)} of every file under root but .git."""
    root = str(root)
    out = {}
    for folder, dirs, files in os.walk(root):
        if folder == root:
            dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            full = os.path.join(folder, name)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            out[os.path.relpath(full, root)] = (st.st_size, st.st_mtime_ns)
    return out


def host_hash(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


class AidevWorkspace(Workspace):
    """A git workspace whose commands run in a network-less python:3.11 container."""

    python = "python"
    probe_runner = True

    def __init__(self, path, repo_id: str, cfg: dict, container: str):
        super().__init__(path, repo_id, cfg)
        self.container = container
        self.install_log = ""
        self._files: dict[str, tuple[int, int]] = {}  # the copy the container holds
        self._touched: set[str] = set()  # paths changed since the first copy
        self.stale_retries = 0

    def copy_in(self) -> None:
        """Copy the whole workspace, .git included, into the container's /repo."""
        self._send(sorted(os.listdir(self.path)))
        self._files = scan(self.path)

    def _send(self, paths: list[str]) -> None:
        """Stream these workspace paths into the container as a tar archive."""
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for rel in paths:
                tar.add(os.path.join(self.path, rel), arcname=rel)
        proc = subprocess.run(
            ["docker", "exec", "-i", self.container, "tar", "-C", MOUNT, "-xf", "-"],
            input=buf.getvalue(),
            capture_output=True,
        )
        if proc.returncode != 0:
            raise StaleWorkspace(f"could not copy files into the container: {proc.stderr[-300:]}")

    def _container_py(self, script: str, paths: list[str]) -> str:
        proc = subprocess.run(
            ["docker", "exec", "-i", "-w", MOUNT, self.container, "python", "-c", script],
            input=json.dumps(paths),
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise StaleWorkspace(f"could not check the container's files: {proc.stderr[-300:]}")
        return proc.stdout

    def _push(self, changed: list[str], gone: list[str]) -> None:
        if gone:
            self._container_py(REMOVE_PY, gone)
        if changed:
            self._send(changed)

    def _mismatched(self) -> list[str]:
        """Changed paths whose content in the container differs from the workspace's."""
        paths = sorted(self._touched)
        inside = json.loads(self._container_py(HASH_PY, paths))
        root = Path(self.path)
        return [p for p in paths if inside.get(p) != host_hash(root / p)]

    def sync(self) -> None:
        """Push the workspace's changes into the container, then check the hash of every file
        changed since the first copy; push again once on a difference, then raise
        StaleWorkspace."""
        now = scan(self.path)
        changed = [p for p, st in now.items() if self._files.get(p) != st]
        gone = [p for p in self._files if p not in now]
        if changed or gone:
            self._push(changed, gone)
            self._touched.update(changed, gone)
        self._files = now
        if not self._touched:
            return
        bad = self._mismatched()
        if bad:
            self.stale_retries += 1
            self._push([p for p in bad if p in now], [p for p in bad if p not in now])
            bad = self._mismatched()
        if bad:
            raise StaleWorkspace(f"stale workspace: {len(bad)} file(s) differ, e.g. {bad[0]}")

    def fetch(self, rel_path: str) -> None:
        """Copy a file the container wrote under /repo back into the workspace."""
        dest = Path(self.path) / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        _docker(["cp", f"{self.container}:{MOUNT}/{rel_path}", str(dest)])

    def _exec(self, cmd: str, timeout: float) -> tuple[int, str]:
        try:
            self.sync()
        except StaleWorkspace as exc:
            return STALE_CODE, str(exc)
        args = ["exec", "-w", MOUNT, self.container, "timeout", "-s", "KILL", str(int(timeout))]
        proc = _docker([*args, "bash", "-c", cmd], timeout=timeout + 60)
        code = 124 if proc.returncode == 137 else proc.returncode
        return code, proc.stdout + proc.stderr

    def install(self, timeout: int = 600) -> bool:
        """Install the project and pytest (with network), then disconnect the network."""
        code, out = self._exec(INSTALL, timeout)
        self.install_log = out[-4000:]
        _docker(["network", "disconnect", "bridge", self.container])
        return code == 0

    def run(self, cmd: list[str], timeout: int = 300) -> tuple[int, str]:
        """Run a command in the container (the host Python maps to the container's)."""
        if cmd and cmd[0] == sys.executable:
            cmd = [self.python, *cmd[1:]]
        return self._exec(shlex.join(cmd), timeout)

    def hide_packages(self, names: list[str]) -> dict[str, str] | None:
        """See Workspace.hide_packages: a package another installed one requires stays."""
        cmd = f"python - {shlex.quote(json.dumps(names))} <<'CS_EOF'\n{HIDE_PY}\nCS_EOF"
        code, out = self._exec(cmd, 120)
        if code != 0:
            raise RuntimeError(f"could not hide {names}: {out[-300:]}")
        return printed_json(out)

    def restore_packages(self) -> None:
        self._exec(f"python - <<'CS_EOF'\n{RESTORE_PY}\nCS_EOF", 120)

    def run_tests(self, test_paths: list[str] | None = None, timeout: int = 900) -> RunResult:
        """pytest in the container with a JUnit report copied back to the host."""
        # an optional dependency missing in one module must not stop the whole run
        cmd = ["python", "-m", "pytest", "-q", *own_cache("/tmp"), f"--junitxml={JUNIT}"]
        cmd.append("--continue-on-collection-errors")
        return self._junit_run([*cmd, *(test_paths or [])], timeout)

    def _junit_run(self, cmd: list[str], timeout: int) -> RunResult:
        """Run a test command that writes JUNIT in the container; read the report back."""
        self.test_runs += 1
        xml = JUNIT
        start = time.time()
        code, out = self._exec(shlex.join(cmd), timeout)
        self.last_test_output = out
        self.last_statuses = {}
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "junit.xml"
            _docker(["cp", f"{self.container}:{xml}", str(local)])
            _docker(["exec", self.container, "rm", "-f", xml])
            if not local.exists():
                failed = {124: "<timeout>", STALE_CODE: "<stale workspace>"}.get(
                    code, f"<pytest exit {code}>"
                )
                return RunResult(
                    ok=False, errors=1, failed_ids=[failed], duration_s=time.time() - start
                )
            result = parse_junit(local, time.time() - start)
            self.last_statuses = junit_statuses(local)
        if code not in (0, 1, 5) and result.ok:
            result.ok, result.errors = False, result.errors + 1
        return result

    def probe_test_dir(self) -> str | None:
        for name in ("tests", "test"):
            if (Path(self.path) / name).is_dir():
                return name
        return "."

    def run_probe_test(
        self, rel_path: str, timeout: int = 900, with_directives: bool = True
    ) -> tuple[int, str]:
        """pytest on the generated file only (conftest.py files on its path load); a whole
        AIDev suite can take minutes, so its tests are not added."""
        cmd = ["python", "-m", "pytest", "-q", *own_cache("/tmp"), rel_path]
        return self._exec(shlex.join(cmd), timeout)

    def coverage_json(self, test_paths: list[str] | None = None) -> str | None:
        return None  # not collected for AIDev repositories

    def fork(self) -> Workspace:
        raise NotImplementedError("open a second AIDev workspace instead of forking")

    def close(self) -> None:
        _docker(["rm", "-f", self.container])
        shutil.rmtree(self.path, ignore_errors=True)


def write_scope(dest: Path, clone: str, full_name: str, sha: str) -> bool:
    """Store what agent pull requests wrote (blame on the clone's history) in dest/.git, where
    analysis.scope.agent_scope finds it. False when the repository has no cached history."""
    from cleansweep.analysis.scope import SCOPE_FILE, blame_scope
    from cleansweep.data.aidev import agent_history

    try:
        shas, start = agent_history(full_name, sha)
    except (OSError, KeyError, ValueError):
        return False
    if not shas:
        return False
    scope = blame_scope(clone, sha, shas, start)
    (dest / ".git" / SCOPE_FILE).write_text(json.dumps(scope))
    return True


def clone_dir(cfg: dict, full_name: str) -> Path:
    from cleansweep.data.swebench import data_path

    root = data_path(cfg.get("aidev_clones", "data/raw/aidev/repos"))
    return root / full_name.replace("/", "__")


def open_aidev(target: str, cfg: dict | None = None) -> AidevWorkspace:
    """Open "aidev:<owner>/<name>@<sha>" from its blobless clone (made by
    scripts/data/data_aidev_select.py): copy the tree at sha, start the container, install."""
    cfg = cfg or {}
    spec = target.removeprefix("aidev:")
    full_name, _, sha = spec.partition("@")
    clone = clone_dir(cfg, full_name)
    if not (clone / ".git").exists():
        raise FileNotFoundError(f"no clone for {full_name} in {clone}; run data_aidev_select.py")
    stamp = hashlib.sha1(f"{target}{time.time_ns()}".encode()).hexdigest()[:8]
    name = re.sub(r"[^a-zA-Z0-9_.-]", "-", f"cs-aidev-{full_name}-{stamp}").lower()
    dest = default_work_dir(cfg) / name
    dest.mkdir(parents=True)
    archive = subprocess.Popen(
        ["git", "archive", "--format=tar", sha or "HEAD"], cwd=clone, stdout=subprocess.PIPE
    )
    subprocess.run(["tar", "-xf", "-", "-C", str(dest)], stdin=archive.stdout, check=True)
    if archive.wait() != 0:
        shutil.rmtree(dest, ignore_errors=True)
        raise RuntimeError(f"git archive failed for {target}")
    subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
    (dest / ".git" / "info" / "exclude").write_text("\n".join(WS_EXCLUDE) + "\n")
    subprocess.run(["git", *GIT_ID, "add", "-A"], cwd=dest, check=True)
    subprocess.run(
        ["git", *GIT_ID, "commit", "-q", "--no-verify", "-m", "base"], cwd=dest, check=True
    )
    if cfg.get("agent_scope", True):
        write_scope(dest, str(clone), full_name, sha or "HEAD")
    run = ["run", "-d", "--name", name, "-w", MOUNT]
    proc = _docker([*run, cfg.get("aidev_image", IMAGE), "sleep", "infinity"], timeout=300)
    if proc.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        raise RuntimeError(f"could not start {IMAGE}: {proc.stderr.strip()[-300:]}")
    ws = AidevWorkspace(dest, target, cfg, name)
    ws.copy_in()
    if cfg.get("install", True) and not ws.install(int(cfg.get("install_timeout_s", 600))):
        ws.close()
        raise RuntimeError(f"install failed for {target}: {ws.install_log[-300:]}")
    return ws
