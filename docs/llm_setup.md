# LLM setup

CleanSweep works without a model (`--no-llm`: the agents decide by rules, and Studio's recordings
replay). With one, the agents reason about each candidate and write the calls that compare old and
new code.

## Settings

Copy `.env.example` to `.env` in the checkout, or set these in your shell. Never commit `.env`.

| Variable | Meaning |
|---|---|
| `CLEANSWEEP_LLM_API_KEY` | the endpoint's key; any text for a local server that needs none |
| `CLEANSWEEP_LLM_BASE_URL` | the endpoint's URL, usually ending in `/v1` |
| `CLEANSWEEP_LLM_MODEL` | the agents' model |
| `CLEANSWEEP_LLM_MODEL_ALT` | only for the experiments: a second model that writes hidden tests and audits edits |

The recorded experiments used the names `VOYAGER_API_KEY`, `VOYAGER_BASE_URL`, `VOYAGER_MODEL` and
`VOYAGER_MODEL_ALT`. They still work. Once a `CLEANSWEEP_LLM_*` key or URL is set, the old names are
ignored, so a key never goes to the other endpoint. The scripts in `scripts/experiments/` keep the
old names, so that a past run is repeated exactly.

**What leaves your machine:** `cleansweep clean` sends parts of the project's code to the endpoint, with
secret-looking text masked first. A local model keeps everything on your machine.

## A local model with Ollama

```bash
ollama pull qwen3-vl:4b-instruct
export CLEANSWEEP_LLM_API_KEY=ollama
export CLEANSWEEP_LLM_BASE_URL=http://127.0.0.1:11434/v1
export CLEANSWEEP_LLM_MODEL=qwen3-vl:4b-instruct
cleansweep clean tests/fixtures/toy_repo --sandbox none --out ../toy-local
```

## What we measured

The agents need a model that answers in a fixed JSON format, one tool per reply. The **check** sends
the 10 steps described in [agentic_design.md, section 2](agentic_design.md#2-tool-calling-protocol-measured-in-build-stage-0),
with reasoning off where the server allows it. The **toy clean** is one full run on
`tests/fixtures/toy_repo`, which has 9 edits to make and a rounding trap to leave alone.

| Model | Where | Valid replies | Sensible tool | Median s | Toy clean |
|---|---|---|---|---|---|
| `qwen36-35b-a3b` | hosted, OpenAI-compatible | 10/10 | 9/10 | 13.1 | **works:** 9 of 9 edits, trap left alone, hidden tests unchanged, 111 s; the model of every main experiment |
| `qwen3-vl:4b-instruct` | Ollama 0.34.0, M3 Pro, 18 GB | 10/10 (9 at first try) | 9/10 | 1.1 | **works:** 9 of 9 edits, trap rolled back, hidden tests unchanged, 148 s |
| `qwen2.5-coder:7b` | same | 10/10 | 9/10 | 1.8 | **does not work:** its later replies broke the format, so nothing was applied |
| `qwen3:8b` | same | 10/10 | 9/10 | 24.2 | **works, slowly:** 8 of 9 edits, trap left alone, hidden tests unchanged, 524 s |

Measured on 2026-12-31, one run each on a small project, so this says what can work, not how good
the edits are. Speed depends on the machine and its load. No other model or server was tested: other
OpenAI-compatible endpoints should work, but check yours first. The published results hold only for
the models named in them.

## Check your own model

```bash
python scripts/tools/check_model.py --workers 1
```

Then run the toy clean above: as the table shows, passing the check is necessary, not sufficient. When
a model fails, CleanSweep applies less, and leaves the rest as suggestions.
