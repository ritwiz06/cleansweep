"""Build hook: the files outside src/ that an installed package reads, copied into the wheel.

An editable install reads them from the checkout, so it gets no copy."""

from __future__ import annotations

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

BUNDLED = "cleansweep/_bundled"
FILES = [
    "configs",
    "results/data_summary",
    "tests/fixtures/toy_repo",
    "demo/shop_app",
    "demo/replay/20261101_toy_clean_offline",
    "demo/replay/20261101_manager_conflict_step_back",
    "demo/replay/20261102_demo_feature_agentic",
    "app/__init__.py",
    "app/studio/__init__.py",
    "app/studio/data.py",
    "app/studio/files.py",
    "app/studio/jobs.py",
    "app/studio/runs.py",
    "app/studio/server.py",
    "app/studio/worker.py",
    "app/studio/frontend/dist",
]


class WheelFiles(BuildHookInterface):
    def initialize(self, version, build_data):
        if version == "editable":
            return
        root = Path(self.root)
        if not (root / "app/studio/frontend/dist/index.html").is_file():
            raise RuntimeError(
                "build the Studio frontend first: "
                "cd app/studio/frontend && npm ci && npm run build "
                "(or use an editable install: pip install -e .)"
            )
        for name in FILES:
            build_data["force_include"][str(root / name)] = f"{BUNDLED}/{name}"
