import type { CSSProperties } from "react";
import type { StepState } from "../state/clip";

// The run's steps in plain words, in order; a step back revisits one of them.
export const STEPS: [string, string][] = [
  ["ONBOARD", "Onboard"],
  ["BASELINE", "Baseline"],
  ["AUDIT", "Audit"],
  ["INVESTIGATE", "Investigate"],
  ["PLAN", "Plan"],
  ["EXECUTE", "Execute"],
  ["FINAL_VERIFY", "Verify"],
  ["REPORT", "Report"],
];

const LABELS = Object.fromEntries(STEPS);

// The run's steps as chips, as the run screens and clip mode show them: the done ones ticked, the
// current one filled with the accent (`fill` from 0 to 1 while it changes).
export function StepChips({ steps, fill = 1, back = 0 }: { steps: { phase: string; state: StepState }[]; fill?: number; back?: number }) {
  const current = (k: number): CSSProperties => ({
    background: `color-mix(in srgb, var(--accent-fill) ${Math.round(k * 100)}%, var(--surface))`,
    color: k > 0.5 ? "var(--accent-ink)" : "var(--text)",
  });
  return (
    <ol className="step-chips" aria-label="Steps">
      {steps.map((s, i) => (
        <li key={s.phase}>
          {i > 0 && (
            <span className="step-sep" aria-hidden>
              ›
            </span>
          )}
          <span
            className={`step-chip ${s.state}`}
            data-step={s.phase}
            data-state={s.state}
            aria-current={s.state === "current" ? "step" : undefined}
            style={s.state === "current" ? current(fill) : undefined}
          >
            {s.state === "done" && <span aria-hidden>✓ </span>}
            {LABELS[s.phase]}
          </span>
        </li>
      ))}
      {back > 0 && (
        <li className="step-back">
          ↩ {back} step back{back > 1 ? "s" : ""}
        </li>
      )}
    </ol>
  );
}
