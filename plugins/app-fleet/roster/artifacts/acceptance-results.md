---
name: acceptance-results
description: One row per acceptance criterion, with evidence from running the system. Read by whoever writes the validation report.
File: outputs/acceptance-results.md
---

## Tested
The solution-design and the integrated change this run tested: its branch,
worktree and commit.

## Results
One row for every numbered criterion in the solution-design's "Acceptance
criteria", in its numbering, none skipped:

| # | Result | Evidence |
|---|---|---|

Result is one of:
- `pass` or `fail` — decided by running the system; the evidence is the
  commands and the output that decided it;
- `untestable` — the criterion can't be tested as written; the evidence is
  why. It points back to the solution design;
- `not run` — the test couldn't run; the evidence is the error;
- `needs a live check` — only the operator's live apps or environment can
  decide it; the evidence is what was checked in the worktree, and the
  steps for the operator, listed under "Live checks".

## Live checks
For each `needs a live check` row: its number, the exact steps for the
operator to run, and what they should see for a pass.

## Could not run
Anything that failed to build, start or execute, with the error.
