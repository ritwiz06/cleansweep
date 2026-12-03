// Clip mode: one recorded run told as a short story for a talk. The story runs on a fixed
// timeline, so any moment can be drawn on its own (#/clip/<run>?t=seconds) and recorded frame
// by frame. Every name and number comes from the run's events, its report and its final diff.
import { categoryLabel } from "./annotate";
import { afterModel, isTestFile, type AfterModel } from "./beforeAfter";
import { parseDiff } from "./diff";
import { agentName, parseMismatch, PHASES, type StudioEvent } from "./fold";
import { splitUnit } from "./tree";

export type SceneId = "onboard" | "audit" | "investigate" | "execute" | "checks" | "report";

export interface Beat {
  start: number;
  end: number;
  scene: SceneId;
  phase: string;
  agent: string;
}

// One beat per step of the run and agent at work. The checks on one change took a second in the
// run; here they take nine, so they can be followed.
export const BEATS: Beat[] = [
  { start: 0, end: 3, scene: "onboard", phase: "ONBOARD", agent: "explorer" },
  { start: 3, end: 5, scene: "onboard", phase: "BASELINE", agent: "tester" },
  { start: 5, end: 9.5, scene: "audit", phase: "AUDIT", agent: "auditor" },
  { start: 9.5, end: 13.5, scene: "investigate", phase: "INVESTIGATE", agent: "investigator" },
  { start: 13.5, end: 15.5, scene: "investigate", phase: "PLAN", agent: "planner" },
  { start: 15.5, end: 22, scene: "execute", phase: "EXECUTE", agent: "engineer" },
  { start: 22, end: 24, scene: "checks", phase: "EXECUTE", agent: "tester" },
  { start: 24, end: 28.5, scene: "checks", phase: "EXECUTE", agent: "validator" },
  { start: 28.5, end: 31, scene: "checks", phase: "EXECUTE", agent: "fixer" },
  { start: 31, end: 33, scene: "report", phase: "FINAL_VERIFY", agent: "tester" },
  { start: 33, end: 38, scene: "report", phase: "REPORT", agent: "reporter" },
];

export const DURATION = BEATS[BEATS.length - 1].end;

export const SCENE_TITLES: Record<SceneId, string> = {
  onboard: "Reading the project",
  audit: "Finding junk",
  investigate: "Checking who uses it",
  execute: "Removing",
  checks: "Checking every change",
  report: "Before / after",
};

export interface Scene {
  id: SceneId;
  start: number;
  end: number;
}

export const SCENES: Scene[] = BEATS.reduce<Scene[]>((out, b) => {
  const last = out[out.length - 1];
  if (last && last.id === b.scene) last.end = b.end;
  else out.push({ id: b.scene, start: b.start, end: b.end });
  return out;
}, []);

export function beatAt(t: number): Beat {
  return BEATS.find((b) => t < b.end) ?? BEATS[BEATS.length - 1];
}

export function sceneAt(t: number): Scene {
  return SCENES.find((s) => t < s.end) ?? SCENES[SCENES.length - 1];
}

export type StepState = "done" | "current" | "todo";

// The run's steps at time t: the ones before the beat's step are done.
export function bandAt(t: number): { phase: string; state: StepState }[] {
  const at = PHASES.indexOf(beatAt(t).phase);
  return PHASES.filter((p) => p !== "DONE").map((phase, i) => ({ phase, state: i < at ? "done" : i === at ? "current" : "todo" }));
}

// 0 before `start`, 1 from `start + seconds` on, eased in between.
export function ramp(t: number, start: number, seconds = 0.25): number {
  const x = Math.min(Math.max((t - start) / seconds, 0), 1);
  return 1 - (1 - x) ** 3;
}

export interface Focus {
  name: string;
  path: string;
  agent: string;
  callers: string[];
  inTests: number | null;
  dynamic: string | null;
  decision: string;
  reason: string;
}

export interface Removal {
  pkg: string;
  path: string;
  name: string | null;
  lines: number;
  code: string[];
}

export interface ProbeCheck {
  pkg: string;
  goal: string;
  name: string;
  replacement: string;
  testsOk: boolean;
  cases: number;
  changed: number;
  call: string;
  before: string;
  after: string;
}

export interface ClipModel {
  after: AfterModel;
  files: string[];
  tests: string[];
  read: string[];
  baseline: { runs: number; passed: number } | null;
  candidates: { path: string; category: string }[];
  investigators: number;
  focus: Focus | null;
  planned: number;
  forPerson: number;
  removals: Removal[];
  check: ProbeCheck | null;
  packages: { id: string; status: string; label: string }[];
  changes: Record<string, { status: string; removed: number; added: number }>;
}

// "pkg/a.py::f" -> "f()", "pkg/a.py::L37-37" -> "line 37", "pkg/a.py" -> "a.py".
export function unitLabel(unit: string): string {
  const { path, rest } = splitUnit(unit);
  if (!rest) return path.split("/").pop() || path;
  const lines = /^L(\d+)(?:-(\d+))?$/.exec(rest);
  if (lines) return lines[2] && lines[2] !== lines[1] ? `lines ${lines[1]}-${lines[2]}` : `line ${lines[1]}`;
  return `${rest.split(".").pop()}()`;
}

// A probe case named after its input ("half_up_0125" is 0.125); null when the name has none.
export function caseInput(label: string): string | null {
  const m = /_(\d)(\d+)$/.exec(label);
  return m ? `${m[1]}.${m[2]}` : null;
}

function removedLines(diff: string): string[] {
  const lines = parseDiff(diff).flatMap((f) => f.hunks.flatMap((h) => h.lines.filter((l) => l.startsWith("-")).map((l) => l.slice(1))));
  while (lines.length && !lines[0].trim()) lines.shift();
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
  return lines;
}

function focusOf(events: StudioEvent[], name: string, path: string, verdict: { agent: string; decision: string; reason: string }): Focus {
  const results = events.filter((e) => e.kind === "tool_result" && e.agent === verdict.agent && typeof e.payload?.result === "string");
  const refs: string = results.find((e) => e.payload.tool === "find_references")?.payload.result ?? "";
  const dyn: string = results.find((e) => e.payload.tool === "check_dynamic_use")?.payload.result ?? "";
  const callers = (/graph callers: \[(.*?)\]/.exec(refs)?.[1] ?? "")
    .split(",")
    .map((s) => s.trim().replace(/^'|'$/g, ""))
    .filter(Boolean)
    .map(unitLabel);
  const inTests = /in tests: (\d+)/.exec(refs);
  return {
    name,
    path,
    agent: verdict.agent,
    callers,
    inTests: inTests ? Number(inTests[1]) : null,
    dynamic: /dynamic risk (\w+)/.exec(dyn)?.[1] ?? null,
    decision: verdict.decision,
    reason: verdict.reason,
  };
}

export function buildClip(events: StudioEvent[], diff: string, run: { target?: string | null; report?: any }): ClipModel {
  const after = afterModel(events, diff, null, run);
  const { state } = after;
  const py = after.list.map((f) => f.path).filter((p) => p.endsWith(".py"));
  const items = state.itemOrder.map((id) => state.items[id]);
  const resultDiff = (id: string): string => (run.report?.results || []).find((r: any) => r.item_id === id)?.diff || "";
  const packages = state.packageOrder.map((id) => state.packages[id]);
  const firstBack = packages.findIndex((p) => p.status === "rolled_back");
  const removals: Removal[] = [];
  for (const p of firstBack < 0 ? packages : packages.slice(0, firstBack)) {
    const item = state.items[p.items[0]];
    if (p.status !== "kept" || !item || removals.length === 3) continue;
    const file = parseDiff(resultDiff(item.id))[0];
    if (!file) continue;
    const { path, rest } = splitUnit(item.unit);
    removals.push({
      pkg: p.id,
      path,
      name: file.status === "removed" ? null : unitLabel(item.unit),
      lines: file.removed - file.added,
      code: file.status === "removed" || !rest ? [] : removedLines(resultDiff(item.id)),
    });
  }
  let check: ProbeCheck | null = null;
  let focusItem = items.find((i) => i.verdict?.decision === "safe") ?? null;
  const back = firstBack < 0 ? null : packages[firstBack];
  if (back) {
    focusItem = state.items[back.items[0]] ?? focusItem;
    const found = (back.validation?.probes?.mismatches || []).map((m: string) => parseMismatch(m));
    const shown = found.find((m: { case: string }) => caseInput(m.case) !== null) ?? found[0];
    if (shown) {
      const [unit, replacement = ""] = shown.target.split(" vs ");
      const name = unitLabel(unit).replace(/\(\)$/, "");
      check = {
        pkg: back.id,
        goal: back.goal.replace(new RegExp(`^Apply ${back.id}: `), ""),
        name,
        replacement: replacement.split(".").slice(-2).join("."),
        testsOk: back.tests.length > 0 && back.tests.every((r) => r.ok),
        cases: back.validation?.probes?.n_cases ?? 0,
        changed: found.length,
        call: `${name}(${caseInput(shown.case) ?? ""})`,
        before: shown.before,
        after: shown.after,
      };
    }
  }
  const verdict = focusItem?.verdict;
  const changes: ClipModel["changes"] = {};
  for (const f of after.parsed) changes[f.path] = { status: f.status, removed: f.removed, added: f.added };
  return {
    after,
    files: py.filter((p) => !isTestFile(p)),
    tests: py.filter(isTestFile),
    read: [...new Set(events.filter((e) => e.kind === "tool_call" && e.agent === "explorer" && e.payload?.tool === "read_file").map((e) => e.payload.args?.path as string))],
    baseline: state.baseline ? { runs: state.baseline.runs, passed: state.baseline.passed } : null,
    candidates: items.map((i) => ({ path: splitUnit(i.unit).path, category: i.category })),
    investigators: new Set(events.map((e) => e.agent || "").filter((a) => a.startsWith("investigator#"))).size,
    focus: focusItem && verdict ? focusOf(events, unitLabel(focusItem.unit), splitUnit(focusItem.unit).path, verdict) : null,
    planned: packages.reduce((n, p) => n + p.items.length, 0),
    forPerson: items.filter((i) => i.stage === "suggest" || i.stage === "skipped").length,
    removals,
    check,
    packages: packages.map((p) => ({ id: p.id, status: p.status, label: state.items[p.items[0]] ? unitLabel(state.items[p.items[0]].unit) : p.id })),
    changes,
  };
}

const CAPTIONS: Record<string, (m: ClipModel) => string> = {
  "ONBOARD:explorer": () => "reads the project",
  "BASELINE:tester": (m) => (m.baseline ? `runs the tests ${m.baseline.runs} times: ${m.baseline.passed} pass` : "runs the tests"),
  "AUDIT:auditor": (m) => `finds ${m.candidates.length} candidates`,
  "INVESTIGATE:investigator": () => "checks who uses each candidate",
  "PLAN:planner": (m) => `plans ${m.planned} changes; ${m.forPerson} are left for a person`,
  "EXECUTE:engineer": () => "removes them, one change at a time",
  "EXECUTE:tester": () => "runs the tests after each change",
  "EXECUTE:validator": () => "runs the old and the new code on the same inputs",
  "EXECUTE:fixer": () => "rolls back that one change",
  "FINAL_VERIFY:tester": (m) => {
    const passed = m.after.m.tests?.passed;
    return passed?.after != null ? `runs every test once more: ${passed.after} pass` : "runs every test once more";
  },
  "REPORT:reporter": () => "writes the before / after",
};

// The band's line at time t: the agent at work and what it is doing, in plain words.
export function captionAt(m: ClipModel, t: number): { agent: string; who: string; text: string } {
  const b = beatAt(t);
  const who = b.agent === "investigator" && m.investigators > 1 ? `Investigator ×${m.investigators}` : agentName(b.agent);
  return { agent: b.agent, who, text: CAPTIONS[`${b.phase}:${b.agent}`]?.(m) ?? "" };
}

export interface TreeRow {
  key: string;
  name: string;
  path: string;
  folder: boolean;
  indent: boolean;
  note?: string;
}

// The project as rows: each folder with its files under it, then the files at the top, then the
// tests as one row.
export function treeRows(m: { files: string[]; tests: string[] }): TreeRow[] {
  const rows: TreeRow[] = [];
  const dirOf = (p: string) => p.slice(0, p.lastIndexOf("/"));
  for (const dir of [...new Set(m.files.filter((p) => p.includes("/")).map(dirOf))].sort()) {
    rows.push({ key: `dir:${dir}`, name: `${dir}/`, path: dir, folder: true, indent: false });
    for (const p of m.files.filter((f) => dirOf(f) === dir)) rows.push({ key: p, name: p.split("/").pop()!, path: p, folder: false, indent: true });
  }
  for (const p of m.files.filter((f) => !f.includes("/"))) rows.push({ key: p, name: p, path: p, folder: false, indent: false });
  if (m.tests.length) rows.push({ key: "tests", name: "tests/", path: "tests", folder: true, indent: false, note: `${m.tests.length} test files` });
  return rows;
}

// The story needs a change the checks caught and the investigation behind it.
export function storyReady(m: ClipModel): boolean {
  return m.check !== null && m.focus !== null && m.removals.length > 0;
}

// "debug_leftover" -> "debug print": the category names every Studio screen uses.
export const kindLabel = categoryLabel;
