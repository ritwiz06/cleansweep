"""The LLM settings in the environment: CLEANSWEEP_LLM_* first, then the VOYAGER_* names that
every recorded experiment used."""

from __future__ import annotations

import os

ALIASES = {
    "VOYAGER_API_KEY": "CLEANSWEEP_LLM_API_KEY",
    "VOYAGER_BASE_URL": "CLEANSWEEP_LLM_BASE_URL",
    "VOYAGER_MODEL": "CLEANSWEEP_LLM_MODEL",
    "VOYAGER_MODEL_ALT": "CLEANSWEEP_LLM_MODEL_ALT",
}
KEY_NAMES = ("CLEANSWEEP_LLM_API_KEY", "VOYAGER_API_KEY")
ENDPOINT = ("CLEANSWEEP_LLM_API_KEY", "CLEANSWEEP_LLM_BASE_URL")


def setting(name: str) -> str | None:
    """The value of a setting named in configs/base.yaml, through its CLEANSWEEP_LLM_* name.

    Once a CLEANSWEEP_LLM_* key or URL is set, no VOYAGER_* value is used, so a key is never
    sent to the other endpoint."""
    generic = ALIASES.get(name)
    if generic is None:
        return os.environ.get(name)
    if os.environ.get(generic):
        return os.environ[generic]
    if any(os.environ.get(n) for n in ENDPOINT):
        return None
    return os.environ.get(name)


def without_keys(env: dict[str, str]) -> dict[str, str]:
    """env without the LLM keys, for commands that run a project's own code."""
    return {k: v for k, v in env.items() if k not in KEY_NAMES}
