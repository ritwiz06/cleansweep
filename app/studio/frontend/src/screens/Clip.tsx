import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from "react";
import { api, useApi, type RunDetail } from "../api";
import { AgentIcon } from "../components/AgentIcon";
import { STEPS } from "../components/RunBand";
import { bandAt, beatAt, BEATS, buildClip, captionAt, DURATION, ramp, sceneAt, SCENES, SCENE_TITLES, type ClipModel, type SceneId } from "../state/clip";
import { agentName, type StudioEvent } from "../state/fold";
import { valueLabel } from "../state/labels";

const W = 1920;
const H = 1080;
const LABELS = Object.fromEntries(STEPS);

function fit(): number {
  return Math.min(window.innerWidth / W, window.innerHeight / H);
}

// The clip's time: the fixed ?t= moment, or seconds since the recording loaded.
function useClock(fixed: number | null, ready: boolean): number {
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (fixed !== null || !ready) return;
    const start = performance.now();
    let id = requestAnimationFrame(function tick(at) {
      const s = Math.min((at - start) / 1000, DURATION);
      setNow(s);
      if (s < DURATION) id = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(id);
  }, [fixed, ready]);
  return fixed ?? now;
}

function useScale(): number {
  const [scale, setScale] = useState(fit);
  useEffect(() => {
    const onResize = () => setScale(fit());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return scale;
}

const fade = (k: number, lift = 16): CSSProperties => ({ opacity: k, transform: `translateY(${(1 - k) * lift}px)` });

function Band({ t, m }: { t: number; m: ClipModel }) {
  const beat = beatAt(t);
  const phaseStart = BEATS.find((b) => b.phase === beat.phase)!.start;
  const fill = ramp(t, phaseStart);
  const caption = captionAt(m, t);
  return (
    <header className="clip-band">
      <ol className="clip-steps" aria-label="Steps">
        {bandAt(t).map((s, i) => (
          <li key={s.phase} className="clip-step-wrap">
            {i > 0 && (
              <span className="clip-sep" aria-hidden>
                ›
              </span>
            )}
            <span
              className={`clip-step ${s.state}`}
              data-step={s.phase}
              data-state={s.state}
              style={s.state === "current" ? { background: `color-mix(in srgb, var(--accent-fill) ${Math.round(fill * 100)}%, var(--surface))`, color: fill > 0.5 ? "var(--accent-ink)" : "var(--text)" } : undefined}
            >
              {s.state === "done" && <span aria-hidden>✓ </span>}
              {LABELS[s.phase]}
            </span>
          </li>
        ))}
      </ol>
      <p className="clip-caption" key={`${beat.start}`} style={fade(ramp(t, beat.start), 8)}>
        <AgentIcon agent={caption.agent} />
        <b>{caption.who}</b> <span>— {caption.text}</span>
      </p>
    </header>
  );
}

interface Row {
  key: string;
  name: string;
  path: string;
  folder: boolean;
  indent: boolean;
  note?: string;
}

// The project as rows: each folder with its files under it, then the files at the top, then the
// tests as one row.
function treeRows(m: ClipModel): Row[] {
  const rows: Row[] = [];
  const dirs = [...new Set(m.files.filter((p) => p.includes("/")).map((p) => p.slice(0, p.lastIndexOf("/"))))].sort();
  for (const dir of dirs) {
    rows.push({ key: `dir:${dir}`, name: `${dir}/`, path: dir, folder: true, indent: false });
    for (const p of m.files.filter((f) => f.slice(0, f.lastIndexOf("/")) === dir)) rows.push({ key: p, name: p.split("/").pop()!, path: p, folder: false, indent: true });
  }
  for (const p of m.files.filter((f) => !f.includes("/"))) rows.push({ key: p, name: p, path: p, folder: false, indent: false });
  if (m.tests.length) rows.push({ key: "tests", name: "tests/", path: "tests", folder: true, indent: false, note: `${m.tests.length} test files` });
  return rows;
}

function Tree({ rows, render }: { rows: Row[]; render: (r: Row, i: number) => { style?: CSSProperties; className?: string; strike?: number; tail?: ReactNode } }) {
  return (
    <ul className="clip-tree">
      {rows.map((r, i) => {
        const look = render(r, i);
        return (
          <li key={r.key} className={`clip-row ${r.indent ? "indent" : ""} ${r.folder ? "folder" : ""} ${look.className || ""}`} style={look.style}>
            <span className="clip-name" style={{ "--strike": look.strike ?? 0 } as CSSProperties}>
              {r.name}
            </span>
            {r.note && <span className="clip-note">{r.note}</span>}
            {look.tail}
          </li>
        );
      })}
    </ul>
  );
}

function Stat({ value, label, k, tone }: { value: ReactNode; label: string; k: number; tone?: string }) {
  return (
    <div className="clip-stat" style={fade(k)}>
      <span className={`clip-number ${tone || ""}`}>{value}</span>
      <span className="clip-label">{label}</span>
    </div>
  );
}

function Onboard({ t, m }: { t: number; m: ClipModel }) {
  const rows = treeRows(m);
  const reading = Math.floor((t - 0.5) / 0.6);
  const facts = m.after.state.facts;
  return (
    <div className="clip-split">
      <Tree
        rows={rows}
        render={(r, i) => {
          const now = reading >= 0 && m.read[reading] === r.path;
          return {
            style: fade(ramp(t, 0.1 + i * 0.05), 8),
            className: now ? "reading" : "",
            tail: now ? (
              <span className="clip-tag">
                <AgentIcon agent="explorer" /> reading
              </span>
            ) : null,
          };
        }}
      />
      <div className="clip-stats">
        <Stat value={facts?.python_files} label="Python files" k={ramp(t, 0.3)} />
        <Stat value={facts?.test_files} label="test files" k={ramp(t, 0.6)} />
        {m.baseline && <Stat value={<>✓ {m.baseline.passed}</>} label="tests pass" tone="good" k={ramp(t, 3.2)} />}
      </div>
    </div>
  );
}

function Audit({ t, m }: { t: number; m: ClipModel }) {
  const seen = m.candidates.filter((_, i) => t >= 5.4 + i * 0.15);
  const chips = (path: string) => {
    const counts: Record<string, number> = {};
    for (const c of seen) if (c.path === path) counts[c.category] = (counts[c.category] || 0) + 1;
    return Object.entries(counts);
  };
  return (
    <div className="clip-split">
      <Tree
        rows={treeRows(m)}
        render={(r) => {
          const found = chips(r.path);
          return {
            className: found.length ? "flagged" : "",
            tail: found.map(([cat, n]) => (
              <span key={cat} className="clip-chip">
                {valueLabel(cat)}
                {n > 1 ? ` ×${n}` : ""}
              </span>
            )),
          };
        }}
      />
      <div className="clip-stats">
        <Stat value={seen.length} label="candidates" k={ramp(t, 5.3)} tone="candidate" />
        <ul className="clip-breakdown">
          {m.after.m.slop.map((s) => {
            const n = seen.filter((c) => c.category === s.category).length;
            return (
              <li key={s.category} style={{ opacity: n ? 1 : 0.3 }}>
                <span>{valueLabel(s.category)}</span>
                <b>{n}</b>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}

function Investigate({ t, m }: { t: number; m: ClipModel }) {
  const f = m.focus;
  if (!f) return null;
  const evidence = [
    `Called by: ${f.callers.length ? f.callers.join(", ") : "nothing"}`,
    `Used in tests: ${f.inTests === 0 ? "no" : f.inTests ?? "unknown"}`,
    `Used dynamically: ${f.dynamic === "no" ? "no" : "possibly"}`,
  ];
  return (
    <div className="clip-investigate">
      <div className="clip-card">
        <p className="clip-question" style={fade(ramp(t, 9.7))}>
          Who calls <code>{f.name}</code>?<span className="clip-path"> {f.path}</span>
        </p>
        <ul className="clip-evidence">
          {evidence.map((line, i) => (
            <li key={line} style={fade(ramp(t, 10.3 + i * 0.6), 10)}>
              {line}
            </li>
          ))}
        </ul>
        <div className="clip-verdict" style={fade(ramp(t, 12.2), 10)}>
          <span className="clip-state safe">◇ {valueLabel(f.decision)}</span>
          <span className="clip-who">{agentName(f.agent)} · LLM-judged</span>
          <q>{f.reason}</q>
        </div>
      </div>
      <div className="clip-plan" style={fade(ramp(t, 13.6))}>
        <Stat value={m.planned} label="changes planned" tone="in-package" k={1} />
        <Stat value={m.forPerson} label="left for a person to decide" tone="suggest" k={1} />
      </div>
    </div>
  );
}

// When each removal happens, one after another: a file is struck out, a function's code is shown
// and then taken out.
function removalTimes(m: ClipModel, s0: number): { start: number; counted: number }[] {
  let at = s0 + 0.3;
  return m.removals.map((r) => {
    const start = at;
    at += r.code.length ? 3.3 : 1.4;
    return { start, counted: start + (r.code.length ? 2.0 : 0.5) };
  });
}

function Execute({ t, m }: { t: number; m: ClipModel }) {
  const s0 = SCENES.find((s) => s.id === "execute")!.start;
  const times = removalTimes(m, s0);
  const total = m.removals.reduce((n, r, i) => n + r.lines * ramp(t, times[i].counted, 0.4), 0);
  const fn = m.removals.findIndex((r) => r.code.length);
  const out = fn < 0 ? 0 : ramp(t, times[fn].start + 1.6, 0.4);
  return (
    <div className="clip-split code-right">
      <Tree
        rows={treeRows(m)}
        render={(r) => {
          const i = m.removals.findIndex((x) => x.path === r.path);
          if (i < 0) return {};
          const x = m.removals[i];
          const done = ramp(t, times[i].counted, 0.3);
          if (x.name === null) {
            const strike = ramp(t, times[i].start, 0.4);
            return {
              strike,
              style: { opacity: 1 - 0.6 * ramp(t, times[i].start + 0.4, 0.3) },
              className: strike > 0 ? "removing" : "",
              tail: done > 0 ? <span className="clip-delta" style={{ opacity: done }}>−{x.lines}</span> : null,
            };
          }
          return { className: t >= times[i].start && done < 1 ? "removing" : "", tail: done > 0 ? <span className="clip-delta" style={{ opacity: done }}>−{x.lines}</span> : null };
        }}
      />
      <div className="clip-stats">
        <Stat value={Math.round(total)} label="lines removed so far" tone="good" k={ramp(t, s0 + 0.2)} />
        {fn >= 0 && (
          <div className="clip-fn" style={fade(ramp(t, times[fn].start))}>
            <p className="clip-path">
              {m.removals[fn].path} · <code>{m.removals[fn].name}</code>
            </p>
            <pre className="clip-code" style={{ maxHeight: `${(1 - out) * 420}px`, opacity: 1 - out }}>
              {m.removals[fn].code.map((line, i) => (
                <div key={i} className={ramp(t, times[fn].start + 1.2, 0.4) > 0.5 ? "gone" : ""}>
                  <span aria-hidden>−</span> {line}
                </div>
              ))}
            </pre>
            <p className="clip-done" style={{ opacity: out }}>
              ✓ removed · −{m.removals[fn].lines} lines
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

function Checks({ t, m }: { t: number; m: ClipModel }) {
  const c = m.check;
  if (!c) return null;
  const s0 = SCENES.find((s) => s.id === "checks")!.start;
  const fixer = BEATS.find((b) => b.scene === "checks" && b.agent === "fixer")!.start;
  const probe = 1 - ramp(t, fixer);
  const backAt = m.packages.findIndex((p) => p.id === c.pkg);
  return (
    <div className="clip-checks">
      <p className="clip-change" style={fade(ramp(t, s0))}>
        <b>Change {c.pkg}:</b> {c.goal}
        <code>
          {c.name}() → {c.replacement}()
        </code>
      </p>
      {probe > 0 && (
        <div style={{ opacity: probe }}>
          <p className="clip-result good" style={fade(ramp(t, s0 + 0.3))}>
            {c.testsOk ? "✓ Tests: no new failures" : "✗ Tests failed"}
          </p>
          <div className="clip-probe" style={fade(ramp(t, s0 + 2.2), 20)}>
            <p className="clip-label">Probe: the same input, through the old code and the new code</p>
            <p className="clip-call" style={fade(ramp(t, s0 + 2.4))}>
              <code>{c.call}</code>
            </p>
            <p className="clip-values">
              <span style={fade(ramp(t, s0 + 2.9))}>
                {c.before} <small>before</small>
              </span>
              <span className="clip-arrow" style={fade(ramp(t, s0 + 3.5))}>
                →
              </span>
              <span className="bad" style={fade(ramp(t, s0 + 3.5))}>
                {c.after} <small>after</small>
              </span>
            </p>
            <p className="clip-changed" style={fade(ramp(t, s0 + 4.2))}>
              ≠ Behavior changed
            </p>
            <p className="clip-label" style={fade(ramp(t, s0 + 4.8))}>
              {c.changed} of {c.cases} probe cases changed
            </p>
          </div>
        </div>
      )}
      {probe < 1 && (
        <ul className="clip-packages" style={{ opacity: 1 - probe }}>
          {m.packages.map((p, i) => (
            <li key={p.id} className={p.status === "rolled_back" ? "back" : ""} style={fade(ramp(t, i <= backAt ? fixer + 0.1 + i * 0.08 : fixer + 1.3 + (i - backAt) * 0.2), 10)}>
              <b>{p.id}</b>
              <code>{p.label}</code>
              {p.status === "rolled_back" ? <span className="clip-state rolled-back">↺ rolled back</span> : <span className="clip-state kept">✓ kept</span>}
              {p.status === "rolled_back" && (
                <span className="clip-why">
                  {c.before} → {c.after}: behavior changed
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Report({ t, m }: { t: number; m: ClipModel }) {
  const s0 = SCENES.find((s) => s.id === "report")!.start;
  const report = BEATS.find((b) => b.phase === "REPORT")!.start;
  const rows = treeRows(m);
  const { loc, pyFiles, tests, verdict } = m.after.m;
  const kept = m.packages.filter((p) => p.status === "kept").length;
  const back = m.packages.filter((p) => p.status === "rolled_back").length;
  return (
    <div className="clip-report">
      <div className="clip-trees" style={fade(ramp(t, s0 + 0.1))}>
        <div>
          <p className="clip-tree-title">Before</p>
          <Tree rows={rows} render={() => ({})} />
        </div>
        <div>
          <p className="clip-tree-title">After</p>
          <Tree
            rows={rows}
            render={(r) => {
              const ch = m.changes[r.path];
              if (!ch) return {};
              if (ch.status === "removed") return { strike: 1, className: "gone", tail: <span className="clip-note">removed</span> };
              return { tail: <span className="clip-delta">−{ch.removed - ch.added}</span> };
            }}
          />
        </div>
      </div>
      <div className="clip-stats">
        {loc.before !== null && <Stat value={`${loc.before} → ${loc.after}`} label="lines of code" k={ramp(t, report + 0.2)} />}
        {pyFiles.before !== null && <Stat value={`${pyFiles.before} → ${pyFiles.after}`} label="Python files" k={ramp(t, report + 0.5)} />}
        {tests && <Stat value={`${tests.passed.before} → ${tests.passed.after}`} label="tests passing" tone="good" k={ramp(t, s0 + 0.3)} />}
        <div className="clip-stat" style={fade(ramp(t, report + 0.8))}>
          <span className="clip-number">{kept} kept</span>
          <span className="clip-number-2 rolled-back">↺ {back} rolled back</span>
          <span className="clip-label">changes</span>
        </div>
      </div>
      {verdict && (
        <p className="clip-final" style={fade(ramp(t, report + 1.6))}>
          ✓ Result: {verdict}.
        </p>
      )}
    </div>
  );
}

const VIEWS: Record<SceneId, (p: { t: number; m: ClipModel }) => ReactNode> = {
  onboard: Onboard,
  audit: Audit,
  investigate: Investigate,
  execute: Execute,
  checks: Checks,
  report: Report,
};

function SceneView({ id, t, m, k }: { id: SceneId; t: number; m: ClipModel; k: number }) {
  const View = VIEWS[id];
  return (
    <section className="clip-scene" data-scene={id} style={fade(k, 12)} aria-hidden={k < 0.5 || undefined}>
      <h2 className="clip-title">{SCENE_TITLES[id]}</h2>
      <View t={t} m={m} />
    </section>
  );
}

// The talk's demo: a recorded run as a 1920x1080 story with the steps on top, drawn at one moment
// (?t=) or played once from the start.
export function Clip({ root, path, t }: { root: string; path: string; t: number | null }) {
  const events = useApi<StudioEvent[]>(`clip-events:${root}/${path}`, () => api("/api/run/events", { root, path }));
  const run = useApi<RunDetail>(`clip-run:${root}/${path}`, () => api("/api/run", { root, path }));
  const diff = useApi<{ text: string }>(`clip-diff:${root}/${path}`, () => api("/api/run/diff", { root, path }));
  const model = useMemo(
    () => (events.data && run.data && diff.data ? buildClip(events.data, diff.data.text, run.data) : null),
    [events.data, run.data, diff.data],
  );
  const now = useClock(t, model !== null);
  const scale = useScale();
  const error = events.error || run.error || diff.error;
  const scene = sceneAt(now);
  const prev = SCENES[SCENES.indexOf(scene) - 1];
  const k = ramp(now, scene.start);
  return (
    <div className="clip-viewport">
      <div style={{ width: W * scale, height: H * scale }}>
        <div className="clip-stage" style={{ transform: `scale(${scale})` }} data-ready={model ? "1" : "0"} data-t={now} aria-label="Demo clip">
          {model ? (
            <>
              <Band t={now} m={model} />
              <div className="clip-main">
                {prev && k < 1 && <SceneView id={prev.id} t={now} m={model} k={1 - k} />}
                <SceneView id={scene.id} t={now} m={model} k={k} />
              </div>
            </>
          ) : (
            <p className="clip-wait">{error ? `The recording could not be read: ${error}` : "Loading the recording…"}</p>
          )}
        </div>
      </div>
    </div>
  );
}
