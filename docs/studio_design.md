# Studio design rules

One set of tokens for every Studio screen. They live once, as CSS variables at the top of
`app/studio/frontend/src/styles.css`; components use the variables, never raw sizes or colors.
Studio is presented at 1280×720 on a projector, so the rules favor legibility over density.

## Type scale

| Token | Size | Used for |
|---|---|---|
| `--text-xs` | 12px | badges, meta lines, axis labels; the smallest text anywhere |
| `--text-sm` | 13px | tables, code, diffs, trees |
| `--text-md` | 14px | body text, buttons, form fields, card titles (bold) |
| `--text-lg` | 16px | section headings, the brand, gauge values |
| `--text-xl` | 20px | screen titles, stat values |
| `--text-2xl` | 28px | presentation captions, the metric numbers of before / after |
| `--text-3xl` | 40px | presentation mode's headline |

Presentation mode raises the whole scale (15, 17, 19, 22, 28, 34 and 46px) and hides the sidebar,
so the same components read from the back of a room.

Line height 1.45 for text, 1.35 for code. Numbers in tables and metrics use tabular figures.
Weights: 400 for text, 600 for labels and buttons, 700 for titles and values.

## Spacing scale

`--space-0` 2px (hairline gaps), `--space-1` 4px, `--space-2` 8px, `--space-3` 12px,
`--space-4` 16px, `--space-5` 24px, `--space-6` 32px. Padding inside a card is `--space-3`;
the gap between cards is `--space-3`; a screen's edge is `--space-4` to `--space-5`.
Radii: `--radius-sm` 4px (chips, marks), `--radius` 6px (controls), `--radius-lg` 8px (cards).

## Colors

Surfaces and text: `--page`, `--surface`, `--surface-2`, `--text`, `--text-2`, `--muted`,
`--border`, `--grid`. One accent: `--accent` for links, focus rings and the selected tab, and
`--accent-fill` with `--accent-ink` text for filled controls (the primary button, a selected
segment). Outcome tones (verdicts, gauges): `--good`, `--warn`, `--bad`, `--info`, each with an
`-ink` variant for text; a verdict badge is the tone at 14% with its ink text. Chart series:
`--series-1` … `--series-8`; the bars a chart is not about are `--bar-other`. Red and green
are kept for diffs and for outcomes; a tree's removed lines and counts are muted or "good".

### Item states

Every candidate (a file, class, function or line range) is in one state. Each state has a color
(`--st-<state>`), a glyph and a label; the glyph and the label always appear with the color, so
no state is told by color alone. The hues are the Okabe–Ito set (plus violet for "in
package"), which stays distinct for the common color-vision deficiencies, darkened for the light
theme and lightened for the dark one until text in them reaches 4.5:1 on `--surface` and on their own 14% tint (the background of a state chip).

| State | Glyph | Light | Dark | Meaning |
|---|---|---|---|---|
| untouched | (none) | `#5f5e59` | `#a19f97` | no detector flagged it |
| candidate | ○ | `#006297` | `#56a8e0` | a detector flagged it |
| investigating | ◐ | `#8a5100` | `#e9a93a` | an Investigator is gathering evidence |
| safe | ◇ | `#186489` | `#79c4ec` | the Investigator cleared it; waiting for a package |
| suggest | ? | `#973e70` | `#dc93bb` | reported for a person to decide, not applied |
| dropped | ⊘ | `#5f5e59` | `#a19f97` | the Investigator said leave it |
| in package | ▣ | `#6a3fb0` | `#ac90e7` | in a work package being applied and checked |
| kept | ✓ | `#006b49` | `#3cc79b` | applied, every check passed, committed |
| rolled back | ↺ | `#9f3f00` | `#ff8f52` | a check failed; undone (a lesson was written) |

"Repaired" is kept (✓) with the label "repaired"; "reverted" (undone in FINAL VERIFY) is rolled
back (↺) with the label "reverted"; "skipped" (not applied) is untouched with the label.
Backgrounds use the state color at 14% (`color-mix`), so text on them keeps the page's contrast.

### Agents

Each of the eleven roles (Manager, Explorer, Auditor, Investigator, Planner, Engineer, Tester,
Validator, Fixer, Reporter, and the single agent of the `single_agent` ablation) has one inline
SVG icon drawn in `currentColor`, always with its name beside it or as its accessible label.
The squad decides the icon's tint: Manager `--series-7`, research `--series-1`, development
`--series-3`.

## Light and dark

`:root` holds the light theme and `:root[data-theme="dark"]` the dark one; the theme button
switches them and the choice is remembered. Every token has both values. Text contrast is at
least 4.5:1 and marks at least 3:1 on `--surface` in both themes.

## Motion

`--motion-fast` 120ms (hover, focus), `--motion` 200ms (state changes, bars),
`--ease` `cubic-bezier(0.2, 0, 0, 1)`. Motion only shows a change; nothing loops except the
spinner and a message travelling on the agent graph. With `prefers-reduced-motion: reduce`
every animation and transition is off, charts skip their entry animation and the agent graph
shows messages without the travelling dot. A replay plays at ten times the run's pace; in
presentation mode the pace is fixed: 1.5 s per captioned step of a run and 5 s per before /
after slide, whatever the step took in the run.

## Legibility at 1280×720

- No text under 12px; code, trees and diffs at 13px; titles at 20px.
- No horizontal page scroll: wide content (tables, diffs, trees) scrolls inside its card.
- Long paths keep their file name: they are cut at the start (`…/cli/main.py`) with the whole
  path in the tooltip.
- A state, an outcome or an agent is never shown by color alone: glyph, label or icon too.
- Focus rings are always visible (2px `--accent`); every control has an accessible name, and a
  box that scrolls takes the focus so the keyboard can scroll it.
- Empty, loading and error states say what is missing in one line, with a button for what to
  do (try again, check again, open another screen).
- Anything an LLM judged carries an "LLM-judged" label.

## Screens

Simple first: each screen answers one question, and its header says the answer in one plain
sentence. Only what someone would point at while explaining the screen is on it; the rest
waits behind a tab, the Report tab, a "Show ..." line or a tooltip. Words, not ids: a run is
"Demo app · agent team · Nov 2" (the id is in the tooltip), and a count reads "Removed 5 of 16".

Every screen opens with the same header: the title (balanced, no orphan word), the one-line
answer (folder paths go in the help, not here), the "What am I looking at?" button (a one-line
popover; Escape closes it) and the screen's actions on the right. Home is the folder to clean,
Start (the options open on request) and the recent runs, one outcome line each; it offers "Take
the tour" (four steps of one sentence over the demo app's recording: the controls, the count,
the project, the team; the arrow keys move, Escape ends it) and "Try the demo" (the same
recording in Replay). The sidebar lists the Studio screens; the Phase 1 screens sit behind one
"Phase 1 archive" entry at its foot.

Run screens (Replay, Live run) have one sticky band: Play, Next decision and the slider (the
arrow keys move one event, Page Up / Page Down ten), the slop removed as one number with its bar,
the steps as chips (the done ones ticked, the current one filled with the accent: the same chips
as clip mode) and, under them, the agent at work with one plain line ("Investigator #12 — reads
bookshelf/commands.py"). Three tabs follow: Project, Agents, Report. Once the run has ended (a
live run done, a replay at its end), a Result tab comes first and opens in place of Project (a
tab the viewer picked stays open): the Before and After trees side by side (removed files struck
through, changed files with their −N), the numbers (lines of code, Python files, tests passing,
changes kept and rolled back) and the result in one line, with "Play the story" (clip mode, when
the checks caught a change) and "See every change" (Before / after). The project tree highlights
only the item at work and keeps it in view inside the tree's own box; the key is one small line
at the top of the tree. Beside the tree, the item at work shows its latest decision, with the
decision card (decisions, evidence, checks) behind "Show details". The agent graph draws each
agent as its icon and name (its numbers in the tooltip), the agent at work filled with the
accent and marked "at work", and the latest message as one arrow with its type. The Report tab
holds the rest: the run's setup, its budgets and probes, the documents, the whole diff, and the
message board, the items and the work packages behind their "Show" lines.

Numbers: a row of numbers, where a screen still has one, is in equal columns: the value (20px,
tabular) with a bar when it is a share of a budget, and a short sentence-case label under it.
Before / after opens with a band of numbers at 28px with their change, green when it moved the
right way: lines of code, files, Python files and tests passing, each only when the run recorded
it (never "not recorded"), then the changes kept and rolled back. Its details go in the tooltip. A run's outcome reads as
what differs ("5 removed · 1 rolled back · −47 lines"); a badge appears only for an unusual
result.

Tables: one label map turns column names and snake_case values into words; numbers are
right-aligned in tabular figures with thousands separators and one number of decimals per
column; a table is as wide as its content; dates read "Nov 1, 10:05" with the full time in the
tooltip; outcome columns are chips; names and paths never break, and a wide table scrolls inside
its card. Evaluation, Results, Watch and Saved reports keep their tables behind "Show the table".

Charts: one chart per tab, under the tab's one-sentence answer ("The team removed 81% of the
planted slop and deleted no trap; one-shot deleted 36."). Horizontal bars, sorted best first, the
names on the left (13px) and each value at its bar's end (12px semibold, tabular; 0 is written
too). The method a chart is about, the team, is in the accent and the others grey
(`--bar-other`, darker in the dark theme); several series are named above the plot instead of in
a legend, a stack carries its total. Every title says which way is better ("higher is better",
"fewer is better").

Presentation mode works at 1280×720 and 1920×1080, and at 17px for names and values on charts.
A replay's presentation shows only the caption (with its reason when it has one), the project
tree or the agent graph (the Project / Agents switch, or G), and the progress line. In the tree
only the item at work stands out (its tint, its bar and its state in words). The agent graph
zooms to fill its box (names at about 19px at 1280×720). A before / after slide shows one change,
its reason and its checks, its code sized to the screen (15 to 22px). Evaluation has a Present
button too: one line ("Injection benchmark · 1 of 12") instead of the tabs, moved with the
arrow keys.

Clip mode (`#/clip/<recording>`) tells one shipped recording as a 38-second story for a talk: a
1920×1080 frame, always in the light theme, with no sidebar and no controls. A band across the
top (a fifth of the height) shows the run's steps as chips (the done ones ticked, the current one
filled with the accent) and the agent at work with one plain line of what it does; under it, one
view per scene (reading the project, the candidates, one investigation, the removals, the checks
on one change, before / after). It has its own sizes, kept for the case where the clip is shrunk
onto a 1280×720 slide: `--clip-body` 28px, `--clip-tree` 30px, `--clip-code` 32px, `--clip-title`
36px, `--clip-caption` 44px and the numbers at 64–72px. `?t=<seconds>` draws one moment; motion
(250 ms fades, strike-throughs, counts) is worked out from that time, not by CSS transitions, so
each frame can be recorded on its own. Every name and number comes from the recording's events,
its report and its final diff.
