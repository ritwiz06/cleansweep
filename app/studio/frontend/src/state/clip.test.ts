import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { bandAt, beatAt, BEATS, buildClip, captionAt, caseInput, DURATION, kindLabel, ramp, sceneAt, SCENES, storyReady, treeRows, unitLabel } from "./clip";
import type { StudioEvent } from "./fold";

function recording(name: string) {
  const base = new URL(`../../../../../demo/replay/${name}/`, import.meta.url);
  const events: StudioEvent[] = readFileSync(new URL("events.jsonl", base), "utf8").trim().split("\n").map((l) => JSON.parse(l));
  const report = JSON.parse(readFileSync(new URL("report.json", base), "utf8"));
  return buildClip(events, readFileSync(new URL("final.diff", base), "utf8"), { target: report.repo_id, report });
}

const states = (t: number) => Object.fromEntries(bandAt(t).map((s) => [s.phase, s.state]));

describe("clip timeline", () => {
  it("covers the clip without gaps, and holds every scene for at least 3 s", () => {
    expect(BEATS[0].start).toBe(0);
    BEATS.slice(1).forEach((b, i) => expect(b.start).toBe(BEATS[i].end));
    expect(DURATION).toBeGreaterThanOrEqual(30);
    expect(DURATION).toBeLessThanOrEqual(40);
    for (const s of SCENES) expect(s.end - s.start).toBeGreaterThanOrEqual(3);
  });

  it("finds the scene and the beat at a time, clamped at both ends", () => {
    expect(sceneAt(-1).id).toBe("onboard");
    expect(beatAt(4).phase).toBe("BASELINE");
    expect(sceneAt(7).id).toBe("audit");
    expect(beatAt(26)).toMatchObject({ scene: "checks", phase: "EXECUTE", agent: "validator" });
    expect(sceneAt(DURATION + 5).id).toBe("report");
  });

  it("ticks the steps before the current one", () => {
    expect(states(1)).toMatchObject({ ONBOARD: "current", BASELINE: "todo", REPORT: "todo" });
    expect(states(26)).toEqual({
      ONBOARD: "done",
      BASELINE: "done",
      AUDIT: "done",
      INVESTIGATE: "done",
      PLAN: "done",
      EXECUTE: "current",
      FINAL_VERIFY: "todo",
      REPORT: "todo",
    });
    expect(states(37).REPORT).toBe("current");
    expect(bandAt(37).filter((s) => s.state === "done")).toHaveLength(7);
  });

  it("eases from 0 to 1 over the given seconds", () => {
    expect(ramp(0.9, 1)).toBe(0);
    expect(ramp(1.25, 1)).toBe(1);
    expect(ramp(1.1, 1)).toBeGreaterThan(0.4);
  });
});

describe("clip model", () => {
  it("reads names from units and inputs from probe case names", () => {
    expect(unitLabel("pkg/a.py::f")).toBe("f()");
    expect(unitLabel("pkg/a.py::L37-37")).toBe("line 37");
    expect(unitLabel("pkg/a.py")).toBe("a.py");
    expect(caseInput("half_up_0125")).toBe("0.125");
    expect(caseInput("normal")).toBeNull();
  });

  it("tells the demo recording with its own names and numbers", () => {
    const m = recording("20261102_demo_feature_agentic");
    expect(m.files).toHaveLength(10);
    expect(m.tests).toHaveLength(5);
    expect(m.read).toEqual(["bookshelf/__main__.py", "bookshelf/cli.py", "bookshelf/commands.py", "bookshelf/inventory.py"]);
    expect(m.after.state.facts?.python_files).toBe(16);
    expect(m.baseline).toEqual({ runs: 3, passed: 12 });
    expect(m.candidates).toHaveLength(16);
    expect(m.after.m.slop.map((s) => [s.category, s.before])).toEqual([
      ["dead_code", 9],
      ["debug_leftover", 2],
      ["duplicate", 2],
      ["leftover_file", 2],
      ["security", 1],
    ]);
    expect(m.investigators).toBe(13);
    expect(m.focus).toMatchObject({ name: "_round_money()", agent: "investigator#5", callers: ["order_total()"], inTests: 0, dynamic: "no", decision: "safe" });
    expect([m.planned, m.forPerson]).toEqual([6, 10]);
    expect(m.removals.map((r) => [r.pkg, r.name ?? r.path, r.lines])).toEqual([
      ["P1", "bookshelf/inventory_old.py", 17],
      ["P2", "scratch_restock.py", 8],
      ["P3", "_print_low_stock()", 6],
    ]);
    expect(m.removals[2].code[0]).toBe("def _print_low_stock(inventory, threshold=2):");
    expect(m.check).toMatchObject({ pkg: "P4", goal: "Remove 1 duplicate in bookshelf/orders.py", call: "_round_money(0.125)", before: "0.13", after: "0.12", cases: 20, changed: 4, testsOk: true, replacement: "utils.round_money" });
    expect(m.packages.map((p) => p.status)).toEqual(["kept", "kept", "kept", "rolled_back", "kept", "kept"]);
    expect(m.after.m.loc).toMatchObject({ before: 229, after: 182 });
    expect(m.after.m.pyFiles).toEqual({ before: 16, after: 14 });
    expect(m.changes["bookshelf/reports.py"]).toMatchObject({ removed: 11, added: 2 });
  });

  it("draws the project as folder rows, top files, then the tests as one row", () => {
    const m = recording("20261102_demo_feature_agentic");
    const rows = treeRows(m);
    expect(rows.map((r) => r.name)).toEqual([
      "bookshelf/",
      "__main__.py",
      "cli.py",
      "commands.py",
      "inventory.py",
      "inventory_old.py",
      "orders.py",
      "reports.py",
      "storage.py",
      "utils.py",
      "scratch_restock.py",
      "tests/",
    ]);
    expect(rows[rows.length - 1].note).toBe("5 test files");
    expect(storyReady(m)).toBe(true);
    expect(kindLabel("debug_leftover")).toBe("debug print");
  });

  it("has no story without a change the checks caught", () => {
    const m = recording("20261102_demo_feature_agentic");
    expect(storyReady({ ...m, check: null })).toBe(false);
  });

  it("captions each beat with the agent at work", () => {
    const m = recording("20261102_demo_feature_agentic");
    expect(captionAt(m, 6)).toEqual({ agent: "auditor", who: "Auditor", text: "finds 16 candidates" });
    expect(captionAt(m, 4).text).toBe("runs the tests 3 times: 12 pass");
    expect(captionAt(m, 10).who).toBe("Investigator ×13");
    expect(captionAt(m, 14).text).toBe("plans 6 changes; 10 are left for a person");
    expect(captionAt(m, 32).text).toBe("runs every test once more: 12 pass");
  });
});
