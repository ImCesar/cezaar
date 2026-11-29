# Stage: execution

Turns an architecture into reviewed, merged code on `fleet/<run>/integration`.

**Input:** the architecture is `outputs/architecture.md` in the run directory
when present (the architecture stage wrote it, or `--architecture` was copied
there); otherwise the `architecture` path in `fleet status <run> --json`.
"The architecture" below means that file.

## The steps

1. **Read the architecture** in full. If it leaves a decision a builder would
   have to make, has a part with no spec, or has a dependency cycle, ask the
   operator now, once, batched, with your recommended answer to each. Never
   answer it by designing.
2. **Plan waves.** A wave is every task whose dependencies are all in earlier
   waves. Tasks in a wave run in parallel; waves run in order, so wave 2 is cut
   from wave 1's merged work. If `fleet status <run>` shows no `verify` or
   `teardown`, set them with `fleet config` from the architecture or the
   repo's own scripts. Set `try` too when the operator has to see the work
   live (an app, a panel) and the architecture or repo says how to install it.
   Then post the plan to the stage channel as its root post: a bold headline
   naming what the run builds, then a table of task | wave | one-line goal.

   ```
   room post execution --body-file - <<'EOF'
   **<run> builds <what, one sentence>.**

   | task   | wave | goal              |
   |--------|------|-------------------|
   | <task> | 1    | <one-line goal>   |
   EOF
   ```
3. **Write one brief per task** to `briefs/<task>.md` (format below).
4. **Open each task in the wave:** `fleet thread open <run> <task> --template
   build --brief <file> --wave <n>`. It refuses with exit 3 beyond `maxThreads`
   (default 4); open the rest as threads finish.
5. **End your turn and wait to be woken.** Don't poll, don't watch threads,
   don't step in while they work.
6. **On `done`:** confirm the reviewer's APPROVE is in the thread
   (`room read <task>`), then `fleet merge <run> <task>`, then
   `fleet thread close <run> <task>`. Closing a thread no longer archives
   its room: the operator can still mention its members, which resumes them.
   Never archive a room yourself; that's the operator's call.
7. **On a conflict** (merge exits 3): open a fix thread,
   `fleet thread open <run> <task>-merge --template fix --from <task> --brief <file>`,
   whose brief says to `git merge fleet/<run>/integration`, resolve the listed files against
   the architecture's contracts, and run the targeted tests. Its reviewer
   reviews the resolution. On its `done`, `fleet merge` that thread, then close
   both. A conflict the contracts cannot settle is an architecture question for
   the operator.
8. **On a deadlock** (a reviewer posts `@lead deadlock` after 3 rounds):
   `fleet thread open <run> judge-<task> --template judge --brief <file>`. The
   brief names the disputed thread, its log `rooms/<task>/log.jsonl`, the
   findings files and the branch. The judge posts its ruling into the thread
   itself, and the thread runs on to `done`. On the judge's `done`, close the
   judge thread; a finding upheld as uncertain goes to the operator.
9. **On "went quiet":** run `fleet status <run>` and read the thread. Then
   decide: re-mention the member in one line with what it owes; or close the
   thread and reopen it as `<task>-2` with `--from <task>` and a brief saying
   what is already done; or, if it happens twice, escalate as a blocker.
10. **When every task in a wave has merged:** `fleet verify <run> <wave>`. On
    the runner's `done`, read its report and close the verify thread. On a
    failure, open one `fix` thread per broken area, with a brief that names
    what broke, the failing tests and a link to the runner's report. Merge
    them, then verify the wave again. The next wave starts only on a passing
    verify.
11. **At stage end:** follow "Run end" in your persona.
12. **When the operator reports a live problem:** open a `fix` thread for it
    with `--from` the thread that built it, merge it, verify that wave again,
    and run `fleet try <run>` before telling the operator it's ready.
