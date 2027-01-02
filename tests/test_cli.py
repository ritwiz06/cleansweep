import pytest

from cleansweep.cli import main

FILES = {
    "a.py": "import os\nimport sys\n\nprint(sys.argv)\n",
    "test_a.py": "def test_a():\n    pass\n",
}


@pytest.fixture
def project(tmp_path):
    for name, text in FILES.items():
        (tmp_path / name).write_text(text)
    return str(tmp_path)


def _help(argv: list[str], capsys) -> list[str]:
    with pytest.raises(SystemExit) as stop:
        main([*argv, "--help"])
    assert stop.value.code == 0
    lines = capsys.readouterr().out.splitlines()
    return [line.split()[0] for line in lines if line.startswith("    ") and line[4] != " "]


def test_help_lists_what_a_user_needs_and_groups_the_experiment_commands(capsys):
    assert _help([], capsys) == ["clean", "watch", "studio", "research"]
    assert _help(["research"], capsys) == ["sweep", "plan", "show"]


def test_the_old_names_run_the_same_commands(project, tmp_path, capsys):
    main(["research", "plan", "--target", project])
    plan = capsys.readouterr().out
    assert "a.py::os" in plan
    main(["plan", "--target", project])
    assert capsys.readouterr().out == plan

    report = str(tmp_path / "out.json")
    assert main(["sweep", "--target", project, "--method", "tools_only", "--out", report]) == 0
    shown = capsys.readouterr().out
    assert main(["show", report]) == 0 and capsys.readouterr().out == shown
    assert main(["research", "show", report]) == 0 and capsys.readouterr().out == shown


def test_research_needs_a_command(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["research"])
    assert stop.value.code == 2 and "COMMAND" in capsys.readouterr().err
