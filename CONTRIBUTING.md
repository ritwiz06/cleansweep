# Contributing

Bug reports and small, focused pull requests are welcome. For anything larger, open an issue first.

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
bash scripts/tools/install_hooks.sh      # runs the three checks below before every push

ruff check .
pytest -q -m "not llm and not docker and not network and not slow"
python scripts/tools/check_contracts.py
```

The checks need no key, no Docker and no network, and CI runs the same three.

- **Style:** plain Python 3.11, type hints on public functions, short docstrings, one test file per
  module in the matching `tests/` folder. [docs/repo_layout.md](docs/repo_layout.md) says where
  files go; a test enforces it.
- **A new framework callback** (code that looks dead because a framework calls it by name) is the most
  useful contribution: add it to `src/cleansweep/analysis/frameworks.py` with a test.
- **Contracts** (`core/models.py`, `core/contracts.py`) only gain fields; nothing is removed or renamed.
- **Published results are frozen.** Don't edit `results/summary/`, `results/figures/`,
  `docs/results.md` or `docs/preregistration_v3.md`. New measurements are a new study with its own
  files, date and label.
- **Never commit** a key, a `.env` file or another project's code.

Behavior in this project's spaces follows the [code of conduct](CODE_OF_CONDUCT.md). Report security
problems as described in [SECURITY.md](SECURITY.md), not in an issue.
