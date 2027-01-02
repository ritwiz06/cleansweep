from pathlib import Path

from cleansweep.core.models import CleanupItem, CodeUnit
from cleansweep.guard import apply_edit


def item(path, kind, action, name=None, line=None, patch=None):
    return CleanupItem(
        "x", CodeUnit(path, kind, name, line), "other", action, "safe", "r", patch=patch
    )


def read(ws, path):
    return (Path(ws.path) / path).read_text()


def test_delete_file_goes_to_quarantine(toy_ws):
    it = item("debug_cart.py", "file", "delete_file")
    assert apply_edit(toy_ws, it)
    assert not (Path(toy_ws.path) / "debug_cart.py").exists()
    assert list(Path(toy_ws.quarantine_dir).rglob("debug_cart.py"))


def test_delete_unit(toy_ws):
    assert apply_edit(
        toy_ws, item("shopcart/utils.py", "function", "delete_unit", "format_money_v2")
    )
    text = read(toy_ws, "shopcart/utils.py")
    assert "format_money_v2" not in text and "def slugify" in text


def test_remove_import(toy_ws):
    assert apply_edit(toy_ws, item("shopcart/cart.py", "import", "remove_import", "os", 1))
    assert not read(toy_ws, "shopcart/cart.py").startswith("import os")


def test_remove_dependency(toy_ws):
    assert apply_edit(
        toy_ws, item("requirements.txt", "dependency", "remove_dependency", "requests")
    )
    assert "requests" not in read(toy_ws, "requirements.txt")


def test_remove_dependency_keeps_a_multiline_pyproject_list(tmp_path):
    from types import SimpleNamespace

    text = (
        '[project]\nname = "x"\ndependencies = [\n    "colorama==0.4.6",\n'
        '    "numpy==1.26.4",\n    "pandas==2.2.0",\n]\n'
    )
    (tmp_path / "pyproject.toml").write_text(text)
    ws = SimpleNamespace(path=str(tmp_path))
    assert apply_edit(ws, item("pyproject.toml", "dependency", "remove_dependency", "NumPy"))
    assert read(ws, "pyproject.toml") == text.replace('    "numpy==1.26.4",\n', "")


def test_format(toy_ws):
    assert apply_edit(toy_ws, item("shopcart/pricing.py", "file", "format"))
    assert "TAX_RATE = 0.08" in read(toy_ws, "shopcart/pricing.py")


def test_report_only_does_nothing(toy_ws):
    assert not apply_edit(toy_ws, item("shopcart/storage.py", "function", "report_only"))


def test_format_uses_the_project_ruff_config(tmp_path):
    from types import SimpleNamespace

    long_call = "combined_result = compute(" + ", ".join(f"argument_{i}" for i in range(6)) + ")\n"
    (tmp_path / "mod.py").write_text(long_call)
    (tmp_path / "ruff.toml").write_text("line-length = 100\n")
    assert apply_edit(SimpleNamespace(path=str(tmp_path)), item("mod.py", "file", "format"))
    assert read(SimpleNamespace(path=str(tmp_path)), "mod.py") == long_call
    (tmp_path / "ruff.toml").unlink()
    assert apply_edit(SimpleNamespace(path=str(tmp_path)), item("mod.py", "file", "format"))
    assert read(SimpleNamespace(path=str(tmp_path)), "mod.py") != long_call


def test_a_windows_file_keeps_its_line_ends(toy_ws):
    path = Path(toy_ws.path) / "shopcart/cart.py"
    before = path.read_bytes().replace(b"\n", b"\r\n")
    path.write_bytes(before)
    assert apply_edit(toy_ws, item("shopcart/cart.py", "import", "remove_import", "os", 1))
    after = path.read_bytes()
    assert after.count(b"\n") == after.count(b"\r\n")
    assert len(before.splitlines()) - len(after.splitlines()) == 1


def test_line_edits_fit_a_windows_file(toy_ws):
    path = Path(toy_ws.path) / "win.py"
    path.write_bytes(b"x = 1\r\n# y = 2\r\nz = 3\r\n")
    patch = "@@ -2 +1,0 @@\n-# y = 2\n"
    assert apply_edit(toy_ws, item("win.py", "comment", "edit_lines", patch=patch))
    assert path.read_bytes() == b"x = 1\r\nz = 3\r\n"


def _project(tmp_path, text):
    import subprocess

    from cleansweep.sandbox import open_workspace

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "m.py").write_text(text)
    git = [
        "git",
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "-c",
        "commit.gpgsign=false",
    ]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run([*git, *args], cwd=repo, check=True)
    return open_workspace(str(repo))


def test_the_second_unused_import_of_a_file_is_found_after_the_first_is_gone(tmp_path):
    ws = _project(tmp_path, "import os\nimport re\n\n\ndef f():\n    import re\n\n    return re\n")
    assert apply_edit(ws, item("m.py", "import", "remove_import", "os", 1))
    assert apply_edit(ws, item("m.py", "import", "remove_import", "re", 2))
    assert read(ws, "m.py") == "\n\ndef f():\n    import re\n\n    return re\n"


def test_a_patch_still_fits_after_its_neighbour_was_removed(tmp_path):
    def function(name):
        return f"\n\ndef {name}():\n    return '{name}'\n"

    ws = _project(tmp_path, "import os\n" + function("one") + function("two") + "\n\nx = two()\n")
    patch = (
        "--- a/m.py\n+++ b/m.py\n@@ -1,3 +1,4 @@\n import os\n+from n import two\n \n \n"
        "@@ -5,8 +6,4 @@\n     return 'one'\n \n \n-def two():\n-    return 'two'\n-\n-\n"
        " x = two()\n"
    )
    assert apply_edit(ws, item("m.py", "function", "delete_unit", "one"))
    assert apply_edit(ws, item("m.py", "function", "replace_with", "two", patch=patch))
    assert read(ws, "m.py") == "import os\nfrom n import two\n\n\nx = two()\n"
    before = read(ws, "m.py")
    assert not apply_edit(ws, item("m.py", "function", "replace_with", "two", patch=patch))
    assert read(ws, "m.py") == before  # the lines to remove are gone: nothing is written
