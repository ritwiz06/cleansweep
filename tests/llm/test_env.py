import pytest

from cleansweep.llm.env import ALIASES, setting, without_keys


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for old, new in ALIASES.items():
        monkeypatch.delenv(old, raising=False)
        monkeypatch.delenv(new, raising=False)


def test_the_old_names_still_work(monkeypatch):
    for name in ALIASES:
        monkeypatch.setenv(name, f"old {name}")
        assert setting(name) == f"old {name}"


def test_the_new_name_wins(monkeypatch):
    monkeypatch.setenv("VOYAGER_MODEL", "old")
    monkeypatch.setenv("CLEANSWEEP_LLM_MODEL", "new")
    assert setting("VOYAGER_MODEL") == "new"


def test_a_new_key_is_never_paired_with_the_old_endpoint(monkeypatch):
    monkeypatch.setenv("VOYAGER_API_KEY", "old key")
    monkeypatch.setenv("VOYAGER_BASE_URL", "https://old")
    monkeypatch.setenv("CLEANSWEEP_LLM_API_KEY", "new key")
    assert setting("VOYAGER_BASE_URL") is None
    monkeypatch.delenv("CLEANSWEEP_LLM_API_KEY")
    monkeypatch.setenv("CLEANSWEEP_LLM_BASE_URL", "http://new")
    assert setting("VOYAGER_API_KEY") is None


def test_a_name_from_a_custom_config_is_read_as_it_is(monkeypatch):
    monkeypatch.setenv("MY_MODEL", "m")
    assert setting("MY_MODEL") == "m"


def test_keys_are_left_out_of_a_projects_environment():
    env = {"PATH": "/bin", "VOYAGER_API_KEY": "a", "CLEANSWEEP_LLM_API_KEY": "b"}
    assert without_keys(env) == {"PATH": "/bin"}
