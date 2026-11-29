# Stage: architecture

Turns the solution design into a system architecture plus a build spec per
part. The operator's call here is **the hard-to-change decisions**: the system
architect asks them in the `system` room, mentioning the operator, so the
panel lists that room under needs-you. You don't carry them.

`<roster>` below is the roster directory, the parent of this file's
`stages/` folder. Paths under `outputs/` are in the run directory.

## The steps

1. **Open `system`.** Write `briefs/system.md`: the input is
   `outputs/solution-design.md`; the thread writes
   `outputs/system-architecture.md` from `<roster>/artifacts/system-architecture.md`.
   Then `fleet thread open <run> system --template system --brief briefs/system.md`
   and end your turn.
2. **On its `done`,** open one `component` thread per part, named `c-<part>`
   (at most 10 characters, as `thread open` enforces), in waves under
   `maxThreads`. Each brief names the part, `outputs/system-architecture.md`,
   the contracts touching the part, and the file it writes,
   `outputs/build-spec-<part>.md`, from `<roster>/artifacts/build-spec.md`.
   Open the rest as threads finish.
3. **On `@lead contract:`** from a component architect: mention
   `system-system-architect` in the `system` room with the problem (it
   resumes). Component architects never settle contracts with each other.
4. **When all are done,** mention `system-system-architect` in `system` to
   reconcile the build specs against the system architecture:
   - part-level problems: mention that part's component architect in its room;
   - system-level problems: back to step 1's thread, and to the operator
     again only if a decision moved.
5. **Write `outputs/architecture.md`** from `<roster>/artifacts/architecture.md`:
   the system architecture linked, the build specs in build order, the
   operator's decisions, and how reconciliation went. Close the threads. That
   file is execution's input.
