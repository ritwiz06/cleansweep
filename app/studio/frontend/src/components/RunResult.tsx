import { useMemo } from "react";
import { afterHash, api, useApi, type RunDetail } from "../api";
import { buildClip, storyReady, treeRows, type ClipModel, type TreeRow } from "../state/clip";
import type { StudioEvent } from "../state/fold";
import { Loading } from "./common";

function Rows({ rows, m, after }: { rows: TreeRow[]; m: ClipModel; after: boolean }) {
  return (
    <ul className="result-tree">
      {rows.map((r) => {
        const ch = after ? m.changes[r.path] : undefined;
        const gone = ch?.status === "removed";
        return (
          <li key={r.key} className={`${r.indent ? "indent" : ""} ${r.folder ? "folder" : ""} ${gone ? "gone" : ""}`}>
            <span className="result-name">{r.name}</span>
            {r.note && <span className="muted">{r.note}</span>}
            {gone && <span className="muted">removed</span>}
            {ch && !gone && <span className="good-text">−{ch.removed - ch.added}</span>}
          </li>
        );
      })}
    </ul>
  );
}

function storyHash(root: string, path: string): string {
  return root === "replay" ? `#/clip/${path}` : `#/clip?${new URLSearchParams({ root, path })}`;
}

// What a finished run did, the way the talk's clip ends: both file trees, four numbers and the
// result in one line, with the story and the full before / after one click away.
export function RunResult({ detail, events }: { detail: RunDetail; events: StudioEvent[] }) {
  const diff = useApi<{ text: string }>(`result-diff:${detail.root}/${detail.path}`, () => api("/api/run/diff", { root: detail.root, path: detail.path }));
  const m = useMemo(() => (diff.data ? buildClip(events, diff.data.text, detail) : null), [diff.data, events, detail]);
  if (!m) return <Loading what="Reading the result" />;
  const rows = treeRows(m);
  const { loc, pyFiles, tests, verdict } = m.after.m;
  const kept = m.packages.filter((p) => p.status === "kept" || p.status === "repaired").length;
  const back = m.packages.filter((p) => p.status === "rolled_back").length;
  return (
    <section className="run-result" aria-label="Result">
      <div className="result-trees">
        <div>
          <h3>Before</h3>
          <Rows rows={rows} m={m} after={false} />
        </div>
        <div>
          <h3>After</h3>
          <Rows rows={rows} m={m} after />
        </div>
      </div>
      <dl className="result-numbers">
        {loc.before !== null && (
          <div>
            <dt>Lines of code</dt>
            <dd>
              {loc.before} → {loc.after}
            </dd>
          </div>
        )}
        {pyFiles.before !== null && (
          <div>
            <dt>Python files</dt>
            <dd>
              {pyFiles.before} → {pyFiles.after}
            </dd>
          </div>
        )}
        {tests && tests.passed.before !== null && (
          <div>
            <dt>Tests passing</dt>
            <dd className="good-text">
              {tests.passed.before} → {tests.passed.after}
            </dd>
          </div>
        )}
        <div>
          <dt>Changes</dt>
          <dd>
            {kept} kept
            {back > 0 && <span className="result-back">↺ {back} rolled back</span>}
          </dd>
        </div>
      </dl>
      <div className="result-foot">
        {verdict && <p className={`result-line ${verdict === "everything runs" ? "good-text" : "warn-text"}`}>{verdict === "everything runs" ? "✓ " : ""}Result: {verdict}.</p>}
        <div className="result-actions">
          {storyReady(m) && (
            <a className="button primary" href={storyHash(detail.root, detail.path)}>
              ▶ Play the story
            </a>
          )}
          <a className="button" href={afterHash(detail)}>
            See every change
          </a>
        </div>
      </div>
    </section>
  );
}
