# Roadmap

Planned work, most useful first. Nothing here is built yet. The course results stay frozen: each
item is measured as a new study with its own files and date. Effort is a rough guess in working days
for one person, without the time experiments take to run.

| # | Improvement | Why | How we'd measure it | Effort |
|---|---|---|---|---|
| 1 | **Record what frameworks register.** Start the project (or its tests) once and note every route, hook, `NodeVisitor` method and `forward` that gets registered or called by name; keep those out of the automatic edits. | Code called by name was 14 of the team's 18 wrong edits in Phase 2, and a fixed list of frameworks can't cover everything. | First, how many Phase 2 and 3 wrong edits it would have stopped, and how many good edits it would block (in-sample, so optimistic). Then wrong edits per kept edit on projects not used before. | 6–10 days |
| 2 | **Fewer timeouts.** Profile where minutes and requests go, then tune budgets and batching. | The team ran out of budget on 4 of 15 real projects in Phase 3. | Finished runs, requests and minutes per project on new projects, with wrong edits no higher. | 4–6 days |
| 3 | **A pull-request check.** A GitHub Action and a pre-commit hook that only suggest: they post the report as a comment and change nothing. | Cleanup is easiest while the change is fresh, and a suggestion is safe where an edit may not be. | Runs on our own pull requests: time per run, and the share of suggestions a maintainer accepts. | 4–6 days |
| 4 | **Human-checked labels.** Two people rate about 50 audited edits without seeing the recorded labels. | No human has checked the audit. | Agreement between the raters, and with the recorded labels (Cohen's κ with intervals). | 2–3 days |
| 5 | **A fair rerun of H2.** The resolver on and off, with separate LLM caches and several seeds. | In Phase 3 both versions shared a cache and made identical edits, so the test could not show a difference. | A new pre-registration, dated before the first run, on projects where the resolver can matter. | 3–5 days |
