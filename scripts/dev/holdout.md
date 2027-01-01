# Holdout rules

Written 2026-12-31, before any improvement to the product and before any holdout project was
chosen. Post-course work; the course's results are not touched.

**Purpose.** The dev set (`dev_set.json`) is looked at all the time, so gains on it can be luck or
tuning. Ten fresh projects check, once, that the gains are real.

**How the projects are chosen** (`holdout.py select`, no person or model picks):

1. GitHub search: Python, 300 to 5,000 stars, pushed since 2026-10-01, not a fork, not archived,
   at most 50 MB, one query per creation year from 2014 to 2025 (first 100 results each).
2. Dropped: every project in the AIDev tables, in SWE-bench Verified, in the dev set, and in the
   11-project dogfood round of 2026-12-31.
3. Shuffled with seed 20261231 and screened in that order. A project passes when it has 20 to 600
   Python files and at least 4 test modules, installs in the sandbox image that fits its
   `requires-python`, and, in two runs, at least 20 tests of the held-out half of its test
   modules pass and the whole suite takes at most 180 seconds.
4. The first ten that pass are the holdout, pinned to the commit they were screened at, and
   written to `holdout_set.json` with the reason every earlier one was dropped.

**What is not allowed before the final run.** Running CleanSweep on them, opening their code, or
changing the product, the prompts or the bench because of anything about them. Screening records
counts only.

**The final run.** Once, at the end, with two versions: the code before the improvements
(`rev/public-release`) and the code with every improvement in it. Same budgets, separate empty
caches. Every kept edit of both versions is read without knowing which version made it; labels
say whether a run confirmed them or they come from reading (LLM-judged).

**What is reported, whatever it shows.** For both versions: held-out tests that break, wrong kept
edits (confirmed, from reading), edits kept, requests, minutes, runs out of budget. A project that
fails to run stays in the table as a failure. No second run to get a better number. If a bug makes
the run invalid, the fix, the reason and both results are written down.
