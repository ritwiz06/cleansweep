"""Check whether a model can drive the agent team: does it answer the JSON ReAct protocol?

Sends the 10 Investigator steps behind the table in docs/agentic_design.md (section 2), reasoning
off, one repair turn allowed, and counts valid replies and sensible tool choices.

    python scripts/tools/check_model.py                      # the configured model
    python scripts/tools/check_model.py --model NAME --workers 1 --out replies.jsonl
"""

# ruff: noqa: E501  (the prompts are word for word those of the recorded check)
from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jsonschema

from cleansweep.agents.protocol import REASONING_OFF
from cleansweep.core.config import load_config
from cleansweep.llm.client import LLMClient, LLMError, parse_json_text
from cleansweep.llm.env import setting


def tool(name, description, props, required):
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
    }


S = {"type": "string"}
INT = {"type": "integer"}
TOOLS = [
    tool(
        "find_references",
        "Find every reference to a name in the project (code, tests, configs, strings).",
        {"name": S, "include_tests": {"type": "boolean"}},
        ["name"],
    ),
    tool(
        "read_code",
        "Read lines of a file.",
        {"path": S, "start_line": INT, "end_line": INT},
        ["path", "start_line", "end_line"],
    ),
    tool(
        "check_dynamic_use",
        "Check getattr/importlib/registry/framework-callback use of a name.",
        {"name": S},
        ["name"],
    ),
    tool(
        "find_related_tests",
        "List the tests that import or call code in a file.",
        {"path": S},
        ["path"],
    ),
    tool(
        "check_dependency_usage",
        "Check imports, configs and CI files for uses of a declared package.",
        {"package": S},
        ["package"],
    ),
    tool(
        "compare_functions",
        "Compare two functions: AST equality and token similarity.",
        {"a": S, "b": S},
        ["a", "b"],
    ),
    tool(
        "query_lessons",
        "Search lessons written after earlier rollbacks.",
        {"pattern": S},
        ["pattern"],
    ),
    tool(
        "query_knowledge_base",
        "Query mined slop rules and framework conventions.",
        {"category": S, "framework": S},
        ["category"],
    ),
    tool(
        "final_decision",
        "Finish this candidate with a decision and the evidence it rests on.",
        {
            "decision": {"type": "string", "enum": ["safe", "suggest", "drop"]},
            "reason": S,
            "evidence": {"type": "array", "items": S, "minItems": 1},
        },
        ["decision", "reason", "evidence"],
    ),
]
BY_NAME = {t["name"]: t for t in TOOLS}

SYSTEM = (
    "You are the Investigator in a code-cleanup team. For one cleanup candidate you gather evidence "
    "with tools, one tool per reply, then finish with a decision: safe (apply the cleanup), suggest "
    "(leave it to a human) or drop (not slop). Every evidence entry cites a tool result id such as R1. "
    "Check the lessons when one may apply. Be brief."
)
JSON_FORMAT = (
    "\n\nTools (name: description; arguments as JSON schema):\n"
    + "\n".join(
        f"- {t['name']}: {t['description']} args={json.dumps(t['parameters']['properties'])} "
        f"required={t['parameters']['required']}"
        for t in TOOLS
        if t["name"] != "final_decision"
    )
    + "\n\nReply with ONE JSON object and nothing else, either\n"
    '{"thought": "<one line>", "tool": "<tool name>", "args": {...}}\nor, to finish,\n'
    '{"final": {"decision": "safe|suggest|drop", "reason": "<one line>", "evidence": ["R1", ...]}}'
)
REACT_SCHEMA = {
    "oneOf": [
        {
            "type": "object",
            "required": ["thought", "tool", "args"],
            "additionalProperties": False,
            "properties": {
                "thought": S,
                "tool": {
                    "type": "string",
                    "enum": [t["name"] for t in TOOLS if t["name"] != "final_decision"],
                },
                "args": {"type": "object"},
            },
        },
        {
            "type": "object",
            "required": ["final"],
            "additionalProperties": False,
            "properties": {"thought": S, "final": BY_NAME["final_decision"]["parameters"]},
        },
    ]
}

# (task, earlier steps as (tool, args, result), sensible next tools)
SCENARIOS = [
    (
        "Candidate C1: dead function `format_legacy_date` in shop/utils.py lines 40-58 (vulture 90%).",
        [],
        {"find_references", "check_dynamic_use", "read_code", "query_lessons"},
    ),
    (
        "Candidate C2: dead function `export_csv` in reports/export.py lines 12-30 (vulture 60%).",
        [
            (
                "find_references",
                {"name": "export_csv"},
                "R1: 0 references in code; 0 in tests; mentioned in docs/usage.md line 8.",
            )
        ],
        {"check_dynamic_use", "read_code", "query_lessons", "final_decision"},
    ),
    (
        "Candidate C3: unused import `os` in app/main.py line 3 (ruff F401).",
        [],
        {"find_references", "read_code", "final_decision"},
    ),
    (
        "Candidate C4: leftover file `scratch_test_api.py` at the project root (name matches scratch_*).",
        [],
        {
            "find_references",
            "read_code",
            "find_related_tests",
            "query_knowledge_base",
            "query_lessons",
        },
    ),
    (
        "Candidate C5: dead method `on_mount` of class Dashboard(App) in ui/screens.py lines 70-84. "
        "Lesson L2 exists: 'Textual calls on_* methods by name; deleting one broke the UI'.",
        [],
        {"query_lessons", "check_dynamic_use", "final_decision"},
    ),
    (
        "Candidate C6: the work package touches billing/tax.py; pick the tests to run before applying it.",
        [],
        {"find_related_tests"},
    ),
    (
        "Candidate C7: dead function `parse_row` in etl/load.py lines 5-22.",
        [
            (
                "find_references",
                {"name": "parse_row"},
                "R1: 0 references in code; 3 references in tests/test_load.py.",
            ),
            (
                "read_code",
                {"path": "tests/test_load.py", "start_line": 1, "end_line": 30},
                "R2: tests call parse_row directly with sample rows.",
            ),
        ],
        {"final_decision", "check_dynamic_use", "query_lessons"},
    ),
    (
        "Candidate C8: declared dependency `requests` in pyproject.toml looks unused (deptry DEP002).",
        [],
        {"check_dependency_usage", "find_references"},
    ),
    (
        "Candidate C9: commented-out code block in shop/cart.py lines 88-97.",
        [],
        {"read_code", "query_lessons", "query_knowledge_base"},
    ),
    (
        "Candidate C10: near-duplicate functions `total_price` (shop/cart.py) and `cart_total` (shop/checkout.py), similarity 0.86.",
        [],
        {"compare_functions", "find_references", "read_code"},
    ),
]


def step_messages(task: str, steps: list) -> list[dict]:
    """The conversation up to this step: the task and the tool results gathered so far."""
    messages = [
        {"role": "system", "content": SYSTEM + JSON_FORMAT},
        {"role": "user", "content": task},
    ]
    for name, args, result in steps:
        call = json.dumps({"thought": "check", "tool": name, "args": args})
        messages.append({"role": "assistant", "content": call})
        messages.append({"role": "user", "content": f"Observation {result}"})
    return messages


def check_reply(text: str) -> tuple[str | None, str | None]:
    """(tool name, problem); problem is None for a valid reply."""
    try:
        reply = parse_json_text(text)
        jsonschema.validate(reply, REACT_SCHEMA)
        if "final" in reply:
            return "final_decision", None
        jsonschema.validate(reply["args"], BY_NAME[reply["tool"]]["parameters"])
        return reply["tool"], None
    except jsonschema.ValidationError as exc:
        return None, f"schema: {exc.message[:120]}"
    except ValueError as exc:
        return None, f"not JSON: {str(exc)[:80]}"


def run_step(llm, index: int) -> dict:
    """One scenario: the first reply and, if it is invalid, one repair turn."""
    task, steps, sensible = SCENARIOS[index]
    messages = step_messages(task, steps)
    row = {"scenario": index + 1, "valid": False, "first_try": False, "sensible": False}
    start = time.time()
    for attempt in (1, 2):
        try:
            text = llm.chat(messages, extra_body=REASONING_OFF)
        except LLMError as exc:
            row["problem"] = str(exc)
            break
        name, problem = check_reply(text)
        row.update(tool=name, problem=problem, reply=text[:300])
        if problem is None:
            row.update(valid=True, first_try=attempt == 1, sensible=name in sensible)
            break
        messages += [
            {"role": "assistant", "content": text},
            {
                "role": "user",
                "content": f"That reply was invalid ({problem}). Reply with ONE valid JSON object "
                "only.",
            },
        ]
    row["seconds"] = round(time.time() - start, 1)
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", help="default: CLEANSWEEP_LLM_MODEL")
    parser.add_argument("--workers", type=int, default=3, help="requests at once (local: 1)")
    parser.add_argument("--out", help="also write one JSON line per scenario here")
    args = parser.parse_args()
    load_config()
    model, key = args.model or setting("VOYAGER_MODEL"), setting("VOYAGER_API_KEY")
    if not model or not key:
        parser.error("set CLEANSWEEP_LLM_API_KEY and CLEANSWEEP_LLM_MODEL")
    llm = LLMClient(model, base_url=setting("VOYAGER_BASE_URL"), api_key=key)
    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(lambda i: run_step(llm, i), range(len(SCENARIOS))))
    if args.out:
        Path(args.out).write_text("".join(json.dumps({"model": model, **r}) + "\n" for r in rows))
    for row in rows:
        problem = f"  {row['problem']}" if row.get("problem") else ""
        print(f"{row['scenario']:>2} {row.get('tool') or '-':<24} {row['seconds']:>6}s{problem}")
    n, valid = len(rows), sum(r["valid"] for r in rows)
    print(
        f"{model}: valid {valid}/{n} ({sum(r['first_try'] for r in rows)} on the first try), "
        f"sensible tool {sum(r['sensible'] for r in rows)}/{n}, "
        f"median {statistics.median(r['seconds'] for r in rows)} s"
    )
    return 0 if valid == n else 1


if __name__ == "__main__":
    raise SystemExit(main())
