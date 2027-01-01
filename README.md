# CleanSweep

**Coding agents leave junk behind. CleanSweep is a team of ten agents that removes it from Python
projects and keeps an edit only if the program still behaves the same.**

[![ci](https://github.com/ritwiz06/cleansweep/actions/workflows/ci.yml/badge.svg)](https://github.com/ritwiz06/cleansweep/actions/workflows/ci.yml)

![The agent team cleans a small bookstore app: it finds 16 candidates, keeps five changes, and rolls back a sixth because the new code rounds 0.125 differently](docs/images/demo.gif)

The junk is scratch scripts, old copies of files, dead functions, debug prints, and helpers that
duplicate ones you already have. Removing it is risky: in the clip, two rounding functions look
like duplicates and every test passes after merging them, but one turns 0.125 into 0.13 and the
other into 0.12. CleanSweep runs both on the same inputs, sees the difference and undoes the change.

## Quick start

You need Python 3.11 or later and git; Studio, the web UI, also needs Node 20 or later. No API key is needed here.

```bash
# 1. Install
git clone https://github.com/ritwiz06/cleansweep.git && cd cleansweep
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[studio]"

# 2. Clean the bundled toy project, offline
cleansweep clean tests/fixtures/toy_repo --no-llm --sandbox none --out ../toy-cleanup

# 3. Watch a recorded run of the full team: Runs, then Replay
cleansweep studio
```

Step 2 writes `CLEANUP_REPORT.md` and a git branch into `../toy-cleanup`. **Your original folder is
never changed**; you read the report and merge the branch yourself.

With Docker instead, and nothing else installed:

```bash
docker build -t cleansweep -f docker/Dockerfile .
docker run --rm -v "$PWD/tests/fixtures/toy_repo:/project:ro" -v "$PWD/../toy-docker:/out" cleansweep clean /project --out /out --no-llm
```

**On your own project,** start with a plan that changes nothing:

```bash
cleansweep clean path/to/project --dry-run
```

Without an LLM the agents decide by fixed rules, and the old-against-new comparison from the clip
is off. For the full team, copy `.env.example` to `.env` and point it at any
OpenAI-compatible endpoint or a local model: [LLM setup](docs/llm_setup.md). Cleaning runs the
project's own code, so use `--untrusted` (Docker only) for code you don't trust.

## How it works

![The Manager coordinates a research squad, which decides what can go, and a development squad, which applies one change at a time, checks it and rolls it back if behavior changed](docs/images/agent_team.svg)

A Manager runs two squads. The research squad reads the project, lists candidates with static tools,
and asks of each one: who uses this? The development squad applies the safe ones in small packages,
runs the tests and the old-against-new comparison, and rolls back what fails. The
agents share a message board, and a rollback leaves a lesson that later decisions must check. The
team structure adapts [AutoData](https://arxiv.org/abs/2505.15859) (NeurIPS 2025) from web data
collection to code cleanup. More in the [agentic design](docs/agentic_design.md).

## How we know whether it's safe

Passing tests is weak evidence, so the evaluation asks harder questions:

- **Hidden tests.** Tests the agents never see run before and after each cleanup.
- **Traps.** We plant junk in real projects, plus code that only *looks* like junk. One trap is a
  `visit_Name` method: nothing in the project calls it, but Python's `ast.NodeVisitor` does, by name.
- **Held-out tests.** On other projects, half of the project's own test modules are set aside first.
- **An audit of kept edits.** A different model reads each kept code edit without knowing which
  method made it. Flagged edits land in one of two tiers: **confirmed**, by a targeted test or a
  rule, or **LLM-judged**, by reading only. No human has checked the labels.

## Results

Three phases, mostly on real projects. Phase 3's hypotheses, metrics and thresholds were
[written down before its main runs](docs/preregistration_v3.md), with nine dated deviations.

| Question | CleanSweep | Compared with |
|---|---|---|
| Leftovers in 57 SWE-bench agent patches: hidden tests changed? (Phase 1 pipeline) | 0 of 57 | 9 of 57 for one LLM asked to clean up in one go (p = 0.004) |
| Planted junk removed, 9 real projects and a toy one × 3 seeds (Phase 2, agent team) | 170 of 210 | 114 of 210 for a single agent with the same tools |
| Traps removed in those 30 runs | 0 of 60 | 16 of 60 |
| Hidden test changed in those 30 runs | 0 of 30 | 16 of 30 |
| Wrong edits among those kept, *confirmed* | 12 of 804 | 50 of 489 |
| Wrong edits among those kept, *confirmed + LLM-judged* | 18 of 804 | 63 of 489 |

**Phase 3, as pre-registered: two of four hypotheses held.** New projects, a fixed budget per run,
and an outside agent, [Aider](https://github.com/Aider-AI/aider) 0.86.2 with the same model.

| | We predicted | What happened |
|---|---|---|
| H1 | Fewer wrong edits than Aider on real projects, and fewer held-out failures | **Not supported.** Fewer wrong edits (confirmed: 4 of 191 against 4 of 13; with LLM-judged: 13 of 191 against 5 of 13). But the team changed held-out tests on 4 of 10 projects and Aider, which kept only 13 edits, on none |
| H2 | Our dynamic-reference resolver lowers wrong edits | **Not supported,** and the test had no power: both versions made identical edits on 9 of 10 projects |
| H3 | Batching is as safe with at most 60% of the requests | **Supported, by a tie:** 41% of the requests, 16 against 16 wrong edits (confirmed + LLM-judged) on 20 projects |
| H4 | At least 90% of 30 projects run end to end | **Supported, exactly at the line:** 27 of 30 |

**The main limitation: code that a framework calls by name.** Web handlers, plugin hooks and
PyTorch's `forward` look unused, and often no test notices when they go. They were 14 of the 18
wrong edits above. A list of known frameworks now covers many, not all, of them, so
**read the diff before you merge it.** The team also ran out of its budget on 4 of the 15 real
projects in Phase 3. All limitations are in [the details](docs/details.md#known-limitations); every
table is in [the results](docs/results.md), and what's next is in the [roadmap](ROADMAP.md).

## Documentation

[User guide](docs/user_guide.md) · [LLM setup](docs/llm_setup.md) ·
[CleanSweep in detail](docs/details.md) · [Architecture](docs/architecture.md) ·
[Experiments and how to rerun them](docs/experiments.md) · [SlopBench, the planted-junk benchmark](docs/slopbench.md) ·
[All documents](docs/index.md)

## Credits

CleanSweep began as the course project of Group 30, a team of four, in CSE 572 (Data Mining) at
Arizona State University, Fall 2026. Ritik Agarwal built the system and ran the evaluation; much of
the code was written with an AI coding assistant under Ritik's direction. The course results are
frozen; later measurements are published as separate studies. This is not an official ASU product.

It builds on [AIDev](https://huggingface.co/datasets/hao-li/AIDev) (CC BY 4.0),
[SWE-bench Verified](https://huggingface.co/datasets/SWE-bench/SWE-bench_Verified),
[PatchDiff](https://github.com/ZJU-CTAG/PatchDiff) (results
[on Zenodo](https://zenodo.org/records/17074796), CC BY 4.0),
[LangGraph](https://github.com/langchain-ai/langgraph), [ruff](https://github.com/astral-sh/ruff),
[vulture](https://github.com/jendrikseipp/vulture), [deptry](https://github.com/osprey-oss/deptry) and
[bandit](https://github.com/PyCQA/bandit). One recording in `demo/replay/` quotes code from
[Skill_Seekers](https://github.com/yusufkaraaslan/Skill_Seekers) (MIT; its license is next to it).

To cite CleanSweep, use [CITATION.cff](CITATION.cff) or GitHub's "Cite this repository" button.
Contributions: [CONTRIBUTING.md](CONTRIBUTING.md). Security: [SECURITY.md](SECURITY.md).
License: [MIT](LICENSE).
