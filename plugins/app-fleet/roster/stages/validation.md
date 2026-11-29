# Stage: validation

Checks the merged work on `fleet/<run>/integration` against the solution
design's numbered criteria and the architecture, and traces each failure to
the stage it came from. The operator rules on traced failures.

`<roster>` below is the roster directory, the parent of this file's
`stages/` folder. Paths under `outputs/` are in the run directory.

## The steps

1. **If execution's last verify failed,** open nothing. Write
   `outputs/validation-report.md` with that failure (origin execution) and
   every criterion `not run`, then go to step 6.
2. **Otherwise open `accept` and `sysverify` in parallel.**
   - `accept` (template `accept`): the criteria in
     `outputs/solution-design.md`; it writes `outputs/acceptance-results.md`
     from `<roster>/artifacts/acceptance-results.md`.
   - `sysverify` (template `sysverify`): `outputs/architecture.md` and the
     integration branch; it writes `outputs/sysverify-findings.md` from
     `<roster>/artifacts/findings.md`.
3. **Decide security** from `git diff <base>...<integration>` against
   `<roster>/policy/triage-rules.md`. If it applies, open `security` (template
   `security`), writing `outputs/security-findings.md` from
   `<roster>/artifacts/findings.md`. Record the decision and its reason either
   way; it goes in the report.
4. **When the reviewers are done,** close their threads. If any finding is
   blocking, open `judge-sysverify` (or `judge-security`) with
   `--template judge` and every blocking finding in the brief, with
   `outputs/sysverify-findings.md` (or `outputs/security-findings.md`) linked.
   On the judge's `done`, close it.
5. **Write `outputs/validation-report.md`** from
   `<roster>/artifacts/validation-report.md`: a verdict for every numbered
   criterion, each failure traced to solution, architecture or execution, and
   the security decision.
6. **On failure:**
   - execution-origin: one round of `fix` threads (with `--from` the thread
     that built the part), merge them, `fleet verify`, then re-validate only
     the failing items;
   - anything else, or a second failure: HELD to the operator in the
     `validation` channel, with the new-run command (see "Re-running an
     earlier stage" in your persona).
