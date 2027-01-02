from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from cleansweep.core.models import RunResult
from cleansweep.llm.env import without_keys

GIT_ID = [
    "-c",
    "user.name=cleansweep",
    "-c",
    "user.email=cleansweep@localhost",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "gc.auto=0",  # no background repacking in throwaway workspaces
    # a project's Git LFS filter never runs in a scratch workspace: files are stored as they are,
    # so a filter configured without git-lfs installed cannot stop a run (AUTONOMY, openpilot)
    "-c",
    "filter.lfs.required=false",
    "-c",
    "filter.lfs.clean=",
    "-c",
    "filter.lfs.smudge=",
    "-c",
    "filter.lfs.process=",
]
OWNER_FILE = "cleansweep_owner"  # in a workspace's .git: the pid of the process that opened it
# Runs a unittest suite with the project's interpreter and writes a JUnit file like pytest's:
# argv = junit path, start folder, top folder, pattern, then module names to run instead.
UNITTEST_PY = r"""
import os, re, sys, traceback, unittest, xml.etree.ElementTree as ET
out, start, top, pattern, *names = sys.argv[1:]
sys.path.insert(0, top)
prefix = "" if top in (".", "") else top.strip("/").replace("/", ".") + "."
root, seen = ET.Element("testsuite"), set()
class Result(unittest.TestResult):
    def case(self, test, tag=None, text=""):
        cls, _, name = test.id().rpartition(".")
        if (cls, name) in seen:
            return
        seen.add((cls, name))
        node = ET.SubElement(root, "testcase", classname=prefix + cls, name=name)
        if tag:
            ET.SubElement(node, tag).text = text
    def addSuccess(self, test): self.case(test)
    def addFailure(self, test, err): self.case(test, "failure", self._exc_info_to_string(err, test))
    def addError(self, test, err): self.case(test, "error", self._exc_info_to_string(err, test))
    def addSkip(self, test, reason): self.case(test, "skipped", reason)
    def addExpectedFailure(self, test, err): self.case(test)
    def addUnexpectedSuccess(self, test): self.case(test, "failure", "unexpected success")
    def addSubTest(self, test, sub, err):
        if err is not None:
            self.case(test, "failure", self._exc_info_to_string(err, test))
def django_tests():
    # the suite `manage.py test` runs, with Django set up and its test databases made
    manage = os.path.join(top, "manage.py")
    text = open(manage, encoding="utf-8").read() if os.path.isfile(manage) else ""
    found = re.search(r"DJANGO_SETTINGS_MODULE['\"]\s*[,\]]\s*=?\s*['\"]([\w.]+)", text)
    if not found:
        return None
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", found.group(1))
    try:
        import django
        from django.test.runner import DiscoverRunner
        django.setup()
        runner = DiscoverRunner(verbosity=0, interactive=False, pattern=pattern)
        runner.setup_test_environment()
        tests = runner.build_suite(names or [start])
        runner.setup_databases()  # in the sandbox; nothing needs them after this process
        return tests
    except Exception:
        traceback.print_exc()  # no database here: run what works without one
        return None
def plain_tests():
    loader = unittest.TestLoader()
    return loader.loadTestsFromNames(names) if names else loader.discover(start, pattern, top)
result = Result()
(django_tests() or plain_tests()).run(result)
ET.ElementTree(root).write(out)
sys.exit(int(any(len(case) and case[0].tag in ("failure", "error") for case in root)))
"""


def parse_junit(xml_path: str | Path, duration_s: float = 0.0) -> RunResult:
    """Read a pytest JUnit XML file into a RunResult."""
    root = ET.parse(xml_path).getroot()
    result = RunResult(ok=True, duration_s=duration_s)
    for case in root.iter("testcase"):
        test_id = f"{case.get('classname', '')}::{case.get('name', '')}"
        tags = {child.tag for child in case}
        if "failure" in tags:
            result.failed += 1
            result.failed_ids.append(test_id)
        elif "error" in tags:
            result.errors += 1
            result.failed_ids.append(test_id)
        elif "skipped" in tags:
            result.skipped += 1
        else:
            result.passed += 1
    for suite in root.iter("testsuite"):
        # collection errors show up as suite-level errors with no testcase
        extra = int(suite.get("errors", 0)) - sum(
            1 for c in suite.iter("testcase") if any(ch.tag == "error" for ch in c)
        )
        result.errors += max(extra, 0)
    result.ok = result.failed == 0 and result.errors == 0
    return result


def junit_statuses(xml_path: str | Path) -> dict[str, str]:
    """Test id -> passed / failed / error / skipped, from a pytest JUnit XML file."""
    out = {}
    for case in ET.parse(xml_path).getroot().iter("testcase"):
        tags = {child.tag for child in case}
        status = next((s for s in ("failure", "error", "skipped") if s in tags), "passed")
        out[f"{case.get('classname', '')}::{case.get('name', '')}"] = status.replace(
            "failure", "failed"
        )
    return out


def own_cache(folder: str | Path) -> list[str]:
    """pytest options that keep its cache in a new folder, out of the project. Turning the cache
    plugin off instead breaks projects that set cache_dir or pass --lf or --ff."""
    return ["-o", f"cache_dir={folder}/cs_pytest_{uuid.uuid4().hex[:8]}"]


def printed_json(out: str) -> dict:
    """The JSON object a script printed last; warnings on stderr may come after it."""
    lines = [line for line in out.splitlines() if line.startswith("{")]
    if not lines:
        raise ValueError(f"no answer from the script: {out[-300:]}")
    return json.loads(lines[-1])


class Workspace:
    """A scratch git repo holding the code under cleanup. Every edit can be rolled back."""

    # the project's interpreter: a class attribute, so the Docker workspaces' own value stands;
    # an agentic run may set a venv's python on one workspace
    python = sys.executable

    def __init__(self, path: str | Path, repo_id: str, cfg: dict | None = None):
        self.path = str(path)
        self.repo_id = repo_id
        self.cfg = cfg or {}
        self.test_runs = 0
        self.last_statuses: dict[str, str] = {}  # test id -> status, from the last run_tests
        self.extra_env: dict[str, str] = {}  # added to every command's environment
        self.pytest_args: list[str] = []  # e.g. a marker selection for the project's tests
        self.test_command: dict = {}  # agents.runners.detect(); empty: pytest
        self.base = self._git("rev-parse", "HEAD").strip()
        (Path(self.path) / ".git" / OWNER_FILE).write_text(str(os.getpid()))
        qdir = Path(self.cfg.get("quarantine_dir") or ".cleansweep/quarantine")
        self.quarantine_dir = str(qdir.resolve() / repo_id.replace("/", "_").replace(":", "_"))

    def _git(self, *args: str, check: bool = True) -> str:
        proc = subprocess.run(
            ["git", *GIT_ID, *args], cwd=self.path, capture_output=True, text=True
        )
        if check and proc.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {proc.stderr.strip()}")
        return proc.stdout

    def run(self, cmd: list[str], timeout: int = 300) -> tuple[int, str]:
        """Run a command inside the workspace; return (exit code, stdout+stderr)."""
        try:
            env = {**without_keys(os.environ), "PYTHONDONTWRITEBYTECODE": "1", **self.extra_env}
            proc = subprocess.run(
                cmd, cwd=self.path, capture_output=True, text=True, timeout=timeout, env=env
            )
            return proc.returncode, proc.stdout + proc.stderr
        except subprocess.TimeoutExpired as exc:
            return 124, f"timeout after {timeout}s\n{exc.stdout or ''}"

    def run_tests(self, test_paths: list[str] | None = None, timeout: int = 900) -> RunResult:
        """Run the project's tests (pytest unless test_command says otherwise) and parse the
        JUnit report."""
        self.test_runs += 1
        runner = self.test_command.get("runner", "pytest")
        if runner == "command":
            return self._run_command(timeout)
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "junit.xml"
            if runner == "unittest":
                cmd = [self.python, "-c", UNITTEST_PY, str(xml), *self._unittest_args(test_paths)]
            else:
                cmd = [
                    self.python,
                    "-m",
                    "pytest",
                    "-q",
                    *own_cache(tmp),
                    f"--junitxml={xml}",
                    *self.pytest_args,
                    *(test_paths or self.test_command.get("paths", [])),
                ]
            start = time.time()
            code, out = self.run(cmd, timeout=timeout)
            self.last_statuses = {}
            if not xml.exists():
                return RunResult(
                    ok=False,
                    errors=1,
                    failed_ids=[f"<pytest exit {code}>"],
                    duration_s=time.time() - start,
                )
            result = parse_junit(xml, time.time() - start)
            self.last_statuses = junit_statuses(xml)
            if code not in (0, 1, 5) and result.ok:
                result.ok, result.errors = False, result.errors + 1
            self.last_test_output = out
            return result

    def _unittest_args(self, test_paths: list[str] | None) -> list[str]:
        """UNITTEST_PY's arguments; test files become module names under the top folder."""
        cmd = self.test_command
        top = cmd.get("top", ".")
        names = []
        for path in test_paths or []:
            rel = os.path.relpath(path, top) if top != "." else path
            if path.endswith(".py") and not rel.startswith(".."):
                names.append(rel[:-3].replace("/", "."))
        return [cmd.get("start", "."), top, cmd.get("pattern", "test*.py"), *names]

    def _run_command(self, timeout: int) -> RunResult:
        """A test command with no per-test report (`make test`): one result, its exit code."""
        argv = self.test_command["argv"]
        start = time.time()
        code, out = self.run(argv, timeout=timeout)
        self.last_test_output = out
        name = f"<command>::{' '.join(argv)}"
        self.last_statuses = {name: "passed" if code == 0 else "failed"}
        failed = [] if code == 0 else [name]
        return RunResult(
            code == 0, int(code == 0), int(code != 0), 0, 0, failed, time.time() - start
        )

    probe_runner = False  # probes run as a script here unless core.guard.probe_mode says runner

    def probe_test_dir(self) -> str | None:
        """Folder where a generated probe test file is collected by the test command."""
        return "tests" if (Path(self.path) / "tests").is_dir() else "."

    def run_probe_test(
        self, rel_path: str, timeout: int = 900, with_directives: bool = True
    ) -> tuple[int, str]:
        """Run the project's test command on a generated probe test file (pytest here)."""
        cmd = [self.python, "-m", "pytest", "-q", *own_cache(Path(self.path) / ".git"), rel_path]
        return self.run(cmd, timeout=timeout)

    def coverage_json(self, test_paths: list[str] | None = None) -> str | None:
        """Run the tests under coverage with per-test contexts; return the JSON path (inside
        .git, so it goes with the workspace)."""
        out_dir = Path(self.path) / ".git" / "cs_coverage"
        out_dir.mkdir(exist_ok=True)
        rc = out_dir / ".coveragerc"
        rc.write_text(f"[run]\ndynamic_context = test_function\ndata_file = {out_dir}/.coverage\n")
        code, _ = self.run(
            [
                self.python,
                "-m",
                "coverage",
                "run",
                f"--rcfile={rc}",
                "-m",
                "pytest",
                "-q",
                *own_cache(out_dir),
                *self.pytest_args,
                *(test_paths or []),
            ]
        )
        self.test_runs += 1
        json_path = out_dir / "coverage.json"
        code, _ = self.run(
            [
                self.python,
                "-m",
                "coverage",
                "json",
                f"--rcfile={rc}",
                "--show-contexts",
                "-o",
                str(json_path),
            ]
        )
        return str(json_path) if code == 0 and json_path.exists() else None

    def apply_patch(self, patch: str) -> bool:
        """Apply a unified diff with git apply; return False if it does not apply."""
        if not patch.strip():
            return False
        if not patch.endswith("\n"):
            patch += "\n"
        with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False) as f:
            f.write(patch)
        for extra in ([], ["--3way"]):
            proc = subprocess.run(
                ["git", *GIT_ID, "apply", "--check", *extra, f.name],
                cwd=self.path,
                capture_output=True,
            )
            if proc.returncode == 0:
                proc = subprocess.run(
                    ["git", *GIT_ID, "apply", *extra, f.name], cwd=self.path, capture_output=True
                )
                Path(f.name).unlink(missing_ok=True)
                return proc.returncode == 0
        Path(f.name).unlink(missing_ok=True)
        return False

    def checkpoint(self, label: str) -> str:
        """Commit everything and return the commit sha."""
        self._git("add", "-A")
        self._git("commit", "-q", "--allow-empty", "--no-verify", "-m", label)
        return self._git("rev-parse", "HEAD").strip()

    def rollback(self, to: str) -> None:
        """Reset the tree to a checkpoint, removing untracked files."""
        self._git("reset", "-q", "--hard", to)
        self._git("clean", "-q", "-fd")

    def diff(self, since: str) -> str:
        """Diff of the working tree (including new files) against a checkpoint."""
        self._git("add", "-A")
        out = self._git("diff", "--binary", "--cached", since)
        self._git("reset", "-q")
        return out

    def diff_stats(self, since: str) -> dict:
        """Lines added/removed and files deleted since a checkpoint."""
        self._git("add", "-A")
        numstat = self._git("diff", "--cached", "--numstat", since)
        deleted = self._git("diff", "--cached", "--name-only", "--diff-filter=D", since)
        self._git("reset", "-q")
        added = removed = 0
        for line in numstat.splitlines():
            a, r, _ = line.split("\t", 2)
            if a != "-":
                added, removed = added + int(a), removed + int(r)
        return {
            "lines_added": added,
            "lines_deleted": removed,
            "lines_removed": max(removed - added, 0),
            "files_removed": len(deleted.split()),
        }

    def hide_packages(self, names: list[str]) -> dict[str, str] | None:
        """Make installed packages unavailable for the next test run, as an environment built
        from the edited requirements would be: {name: "hidden" | "required by ..." |
        "not installed"}. None when this workspace can't (local runs, SWE-bench conda
        environments); dependency removals there are checked statically only."""
        return None

    def restore_packages(self) -> None:
        """Undo hide_packages."""

    def fork(self) -> Workspace:
        """Copy this workspace into an independent one at the same state."""
        new_path = Path(tempfile.mkdtemp(prefix="cs_fork_", dir=Path(self.path).parent))
        shutil.copytree(self.path, new_path, symlinks=True, dirs_exist_ok=True)
        clone = type(self).__new__(type(self))
        clone.__dict__.update(self.__dict__)
        clone.path = str(new_path)
        clone.test_runs = 0
        return clone

    def close(self) -> None:
        """Delete the workspace folder."""
        shutil.rmtree(self.path, ignore_errors=True)

    def __enter__(self) -> Workspace:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
