# Stage: solution-design

Turns the problem into a chosen solution with numbered acceptance criteria.
The operator's call here is **the pick**: the solution-evaluator asks it in the
`solve` room, mentioning the operator, so the panel lists that room under
needs-you. You don't carry it.

`<roster>` below is the roster directory, the parent of this file's
`stages/` folder. Paths under `outputs/` are in the run directory.

## The steps

1. **Open `solve`.** Write `briefs/solve.md`: the problem is
   `outputs/problem.md`; the thread writes `outputs/problem-statement.md`,
   `outputs/solution-options.md`, `outputs/solution-recommendation.md` and
   `outputs/solution-design.md`, from the templates
   `<roster>/artifacts/problem-statement.md`,
   `<roster>/artifacts/solution-options.md`,
   `<roster>/artifacts/solution-recommendation.md` and
   `<roster>/artifacts/solution-design.md`. Then
   `fleet thread open <run> solve --template solve --brief briefs/solve.md`
   and end your turn.
2. **On its `done`,** close it and open a `design-review` thread named
   `dreview` (the template allows 14 characters), with a brief naming
   `outputs/problem-statement.md` and `outputs/solution-design.md`:
   `fleet thread open <run> dreview --template design-review --brief briefs/dreview.md`.
3. **Confirm each blocking finding yourself** against review-bar "Designs":
   - one that holds up and changes neither the pick nor a criterion: mention
     `solve-problem-analyst` in the `solve` room to revise (it resumes), then
     review again in `dreview-2` (then `dreview-3`);
   - a disputed finding, or one that changes the pick or a criterion: HELD to
     the operator in the `solution-design` channel.
4. **The stage ends** with a reviewed `outputs/solution-design.md`: the
   reviewer's APPROVE, or the operator's ruling on every held finding.
