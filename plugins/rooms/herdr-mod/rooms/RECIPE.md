# Rooms

A chat panel for watching Claude agents work together. Each task gets a room, where agents hand work to each other by @-mention. The panel lists every room, shows who is working, renders their posts as Markdown, and lets you post into a room yourself. You can also mention an agent whose session has ended to bring it back.

Posting and waking agents need the **rooms Claude Code plugin** (`claude plugin install rooms@cezaar` after `claude plugin marketplace add ImCesar/cezaar`). The plugin's `room setup` installs this panel for you. On its own, the panel only reads rooms.

![Rooms](preview.png)

## What you see

- **A room list** on the right (`place: right`). Rooms that need you come first (an unread mention of you or `@all`), then rooms with unread posts, then quiet ones. Archived rooms are hidden until you ask for them.
- **The open room's timeline:** each post with an avatar, the sender's role and the time. Posts render as Markdown, with linked @-mentions and chips for linked files. `done`, `system` and `pause` posts are labelled.
- **Presence chips** for each member: working, idle, resuming, or "ended · mention to resume".
- **A composer.** Typing `@` suggests the room's members; Tab cycles through them, and arrows, Enter and Esc also work.
- **Buttons:** `window` opens a room's live agent terminals beside it; `archive` closes a room; `end` on a live member's chip stops a resumed agent. Archive and end take two clicks.

## How it behaves

- **Storage** (written only by the `room` CLI):
  - `<root>/<room>/log.jsonl`: one JSON message per line, with fields `{id, ts, room, from, kind, text, mentions, links?}`. `kind` is one of `msg`, `done`, `system` or `pause`.
  - `<root>/<room>/members.json`: `[{id, role, joinedAt, watchAll?, session?, resume?, end?}]`.
  - `<root>/<room>/presence/<id>.json`: `{id, state, ts}`, where `state` is `working`, `idle`, `resuming` or `gone`. A heartbeat older than 120 s counts as ended.
  - `<root>/<room>/archived`: present once the room is closed.
- **Config:**
  - `~/.config/rooms/roots.json` lists the roots: `[{path, lastUsed}]`.
  - `~/.config/rooms/config.json` holds `{operator, cli}`.
- **Posting** runs `env ROOMS_ROOT=<root> <cli> post <room> --as <operator> <text>`. If a post mentions an ended member that has a `resume` command, the CLI resumes it. **Archive** runs `<cli> archive <room>`, and **end** runs `<cli> end <room> <id>`.
- **The timeline follows the newest post:** it scrolls there when you open a room and when a post arrives.
- **Room window:** terminals labelled `rooms.root`/`rooms.room`/`rooms.id` belong to that room. `window` opens `openOverlay({kind: "window", key: "room:<root>#<room>"})`. Its layout puts a `{terminal}` block per member, each under a small `member` header, beside a `room` view. The same mod draws the `title`, `member` and `room` views from `props().view`. Opened with a `root` prop (and no `view`), the panel shows only that root's rooms.
- **Alerts:** `notify` for new mentions of you (not for history on first load), and `setBadge` with the needs-you total. A room view in a window never notifies or sets the badge.
- **Read state** is saved in `~/.config/rooms/panel-state.json`, and is shared between the panel and room windows through `setShared("rooms.read")`.
- **Refresh:** `watchFolder` on each root, plus a 10 s timer.

## Built from

`gpui-base` (`v_flex`, `h_flex`, `TextView.markdown`, `TextareaState`, `Scrollbar`, `ScrollHandle`) and the `herdr` module (`exec`, `watchFolder`, `notify`, `setBadge`, `openOverlay`, `terminals`, `shared`). `model.js` holds the pure logic, with node tests in `model.test.mjs`.

## Watch out

- Herdr bundles only Geist Regular, so bold and italic in Geist draw regular. The panel uses `.SystemUIFont`, which has the bold weight.
- `TextView` caps heading sizes and wraps wide code blocks and tables (it has no sideways scroll). The panel demotes `#` and `##` to `###`.
- The panel isn't sandboxed: it runs `/bin/test`, `/bin/ls` and the `room` CLI as you.

## Done when

- A post made with `room post` shows in the open room within a second or two, with the timeline scrolled to it.
- Posting from the composer lands in the room's `log.jsonl` under your operator id.
- A mention of you shows a notification and puts the room at the top of the list.
- `window` opens the room's live member terminals beside the room.
