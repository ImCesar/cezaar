---
name: lead
description: Use when the operator wants to start or resume an app-fleet run, the fleet on the Herdr app where agents work in rooms (a channel per stage, a thread per task). Invoked as /app-fleet:lead <run> --repo <path> (--problem "<text>" | --problem-file <f> | --solution-design <f> | --architecture <file.md>) [--stop-after <stage>] [--verify "<cmd>"] [--teardown "<cmd>"] [--try "<cmd>"], or /app-fleet:lead <run> to resume.
---

# Start or resume an app-fleet run

This skill only starts things. The lead is a separate Claude session that `fleet lead` opens in the Herdr app, in its own `lead` tab. The operator works with the lead there, not in this session.

1. **Check the prerequisites.**
   - The Herdr app must be open: `herdr-app status` exits 0.
   - The `rooms` plugin must be installed: `room --help` works.
   - `fleet` must be on PATH. If it isn't, run `<this plugin>/scripts/fleet install`, which links it into `~/.local/bin`.
2. **For a new run,** you need:
   - a run name (a-z, 0-9, `-`, `_`);
   - the repo path;
   - exactly one input, which sets where the run starts:
     - `--problem "<text>"` or `--problem-file <f>`: the problem; runs all four stages (solution-design, architecture, execution, validation);
     - `--solution-design <f>`: a chosen solution with numbered criteria; starts at architecture;
     - `--architecture <f>`: any markdown document that describes the work; runs execution only, as before (add `--solution-design <f>` to go on to validation);
   - optionally `--stop-after <stage>`, to have the lead pause after that stage until the operator says go in its channel;
   - optionally the full-suite command (`--verify`) and the cleanup command (`--teardown`);
   - optionally how the operator tries the merged work live before it merges (`--try`), for work they need to see in an app, such as the Rooms panel (`plugins/rooms/scripts/room herdr-install --panel-only`).

   Ask for whatever the operator hasn't given, then run:
   ```sh
   fleet lead <run> --repo <path> --problem "<text>" --verify "<cmd>" --teardown "<cmd>" [--try "<cmd>"] [--stop-after <stage>]
   # or --problem-file <f>, --solution-design <f>, or --architecture <file.md> in place of --problem
   ```
3. **For an existing run** (after a crash, a `/clear`, or a compacted lead), run `fleet lead <run>`. It selects a running lead, restarts a crashed one in its shell (resuming its session), or opens a new lead tab. The lead first reads `fleet status` and the channel. Nothing is reset.
4. **Tell the operator** where things are:
   - The `<run>` space has a `lead` tab, where they talk to the lead.
   - Thread members don't get tabs. They nest under the lead in the agents list, named `<task>-<persona>`. Click one to peek at it.
   - The `rooms` tab beside `lead` lists the run's rooms. A thread row's `window` button shows that thread's live terminals beside its room; it can be reopened any time.
   - Rooms appear in the Rooms panel, grouped by run. Open the panel with `herdr-app do tab.new --name Rooms --mod rooms` if it isn't showing.
   - The run's result is the branch `fleet/<run>/integration`, left for them to merge or open a PR from.

Do not lead the run from this session, and do not relay messages between rooms.

If the operator asks this session to look after the run for them (answer its questions, tell them when it's done), wait with `fleet wait <run>` in the background, never a watcher of your own. It returns as soon as anything in the run waits on the operator (exit 0, the questions printed) and exits 4 when the run stalls. Each time it returns, answer or report, then start it again. Never count posts to decide whether something is new.
